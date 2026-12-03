"""HTML salvo (página, relatório exportado, e-mail em HTML): Markdown pelo html-to-markdown. Texto escondido sem
ambiguidade (atributo hidden; display:none, opacity:0, visibility:hidden e fonte zero no estilo da própria tag, nas
regras da folha <style> que a selecionam ou nos atributos de apresentação do SVG) sai do corpo e vira alerta, assim
como o conteúdo que o navegador não desenha (<datalist>, <noembed>, <noframes>, <dialog> fechado), a não ser que o
display do autor o mostre. O CSS é lido pelo tinycss2 e os seletores pelo cssselect, com a cascata (especificidade,
ordem, !important acima do normal, style da tag acima da folha, valor inválido descartado) e herança de visibility e
font-size.

Limites (a página não é renderizada): cor do texto contra o fundo (branco sobre azul é visível, e a cor transparente
também fica de fora), folha externa (<link>, @import), valor com função (calc, var, min, max, clamp), opacidade
quase zero, layout (fora da tela, text-indent negativo, tamanho zero com overflow, clip, zoom), font-size sem unidade
do modo quirks, popover fechado e rp/title no corpo (ficam no corpo), hidden="until-found" e dialog fechado (vão para
o alerta, embora a pessoa possa abri-los), altura de linha em unidade de tela e oblique com ângulo no atalho font
(recusados), HTML dentro de <foreignObject> tratado como SVG e conteúdo de <symbol>/<defs> desenhado por <use> e o
texto alternativo de <canvas>, <video> e <audio> (vai para o alerta, que guarda até 500 caracteres; a mídia fica no
corpo), e técnicas que o Lince não avalia: content-visibility, transform:scale(0), filter e clip-path. Imagem
embutida (data:) e desenho SVG (pelo resvg, a partir da árvore já sem o texto escondido, então o desenho só mostra
texto que ficou no corpo; ícone abaixo de 48 px e SVG em trecho invisível não) são lidos pela IA; imagem externa
nunca é baixada (o Lince não busca nada na rede por causa de um documento)."""

import base64
import binascii
import io
import re
import secrets
from collections import defaultdict

import html_to_markdown
import tinycss2
from lxml import etree
from lxml import html as lxml_html

from .desenho_svg import de_html, desenhar_lote, tamanho

IMAGEM_MAX = 20 * 1024 * 1024  # bytes de uma imagem embutida; maior que isso fica marcada, sem leitura
PROFUNDIDADE_MAX = 2048  # o libxml2 com huge_tree corta aí; o html-to-markdown recebe o mesmo teto
DESENHOS_MAX = 50  # SVGs inline desenhados por página: cada um é uma leitura da IA; o resto fica no texto
_SEM_CONTEUDO = {"script", "style", "noscript", "template", "iframe", "object", "embed", "head"}
# Estilo da própria tag lido pelo tinycss2 (a sintaxe do CSS: comentário, escape, string, url(), !important), com a
# cascata do CSS: vale a última declaração válida, e !important vence; valor inválido é descartado. O atributo de
# apresentação do SVG (display="none", font-size="0"...) só vale se o style não declara a mesma propriedade.
_PROPRIEDADES = ("display", "opacity", "visibility", "font-size", "font")
_MANTEM = {"inherit", "unset", "revert", "revert-layer"}  # em propriedade herdada, é o valor do pai
FONTE_INVISIVEL_PX = 1  # até 1px a letra não se lê: conta como escondida (como fonte minúscula no Word e no PDF)
_PX = {"px": 1, "pt": 96 / 72, "pc": 16, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4, "q": 96 / 101.6}
_DO_PAI = {"em": 1, "ex": 0.5, "ch": 0.5, "cap": 0.7, "ic": 1, "lh": 1.2}  # múltiplos aproximados da fonte do pai
_DA_RAIZ = {"rem": 1, "rex": 0.5, "rch": 0.5, "rcap": 0.7, "ric": 1, "rlh": 1.2}
_TELA = {"vw", "vh", "vi", "vb", "vmin", "vmax", "svw", "svh", "lvw", "lvh", "dvw", "dvh", "svmin", "svmax", "lvmin",
         "lvmax", "dvmin", "dvmax", "cqw", "cqh", "cqi", "cqb", "cqmin", "cqmax"}  # fmt: skip
_TELA_PX = 10  # 1vw numa tela de 1000px: só importa saber que não é zero
_TAMANHOS = {"xx-small": 9, "x-small": 10, "small": 13, "medium": 16, "large": 18, "x-large": 24, "xx-large": 32,
             "xxx-large": 48}  # fmt: skip
_FONTES_DO_SISTEMA = {"caption", "icon", "menu", "message-box", "small-caption", "status-bar"}
_PREFIXO_FONT = {"normal": "normal", "italic": "estilo", "oblique": "estilo", "small-caps": "variante",
                 "bold": "peso", "bolder": "peso", "lighter": "peso",
                 **dict.fromkeys(["ultra-condensed", "extra-condensed", "condensed", "semi-condensed", "semi-expanded",
                                  "expanded", "extra-expanded", "ultra-expanded"], "largura")}  # fmt: skip
_GLOBAIS = _MANTEM | {"initial"}  # "default" é reservado, mas não é global: o navegador descarta a declaração
_NAO_FAMILIA = _GLOBAIS | {"default"}
# o navegador não desenha: listas de sugestão, alternativos de plugin e frame (e o dialog fechado, à parte)
_NAO_MOSTRA = {"datalist", "noembed", "noframes"}
_COM_ALTERNATIVO = {"canvas", "video", "audio"}  # a mídia fica; o texto alternativo (para navegador antigo) não
_DISPLAY = {"none", "block", "inline", "inline-block", "flex", "inline-flex", "grid", "inline-grid", "flow-root",
            "table", "inline-table", "table-row", "table-cell", "table-column", "table-row-group", "table-column-group",
            "table-header-group", "table-footer-group", "table-caption", "list-item", "contents", "run-in", "ruby",
            "ruby-base", "ruby-text", "ruby-base-container", "ruby-text-container", "math", "-webkit-box",
            "-webkit-inline-box", "-ms-flexbox", "-ms-inline-flexbox"}  # fmt: skip
# partes do SVG que nunca são desenhadas: o texto delas não aparece
_SVG_NAO_DESENHA = {"defs", "symbol", "clippath", "mask", "pattern", "marker", "metadata", "desc", "lineargradient",
                    "radialgradient", "filter"}  # fmt: skip
_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w.:-]+)""", re.I)
_PROLOGO = re.compile(r"^\s*<\?xml[^>]*\?>", re.I)  # XHTML: o lxml recusa str com declaração de encoding
# o que os navegadores fazem com o charset declarado (WHATWG Encoding): latin-1 e ASCII são windows-1252, e UTF-16
# declarado sem BOM é lido como UTF-8 (o próprio <meta> só é legível se o arquivo não for UTF-16)
# rótulos do WHATWG Encoding que o <meta> pode declarar (só codificações compatíveis com ASCII, as únicas em que o
# próprio <meta> é legível), com o codec que o navegador usa. Fora daqui, o rótulo é ignorado: é o que o navegador
# faz com rótulo desconhecido (x-user-defined e iso-2022-kr, raros, também caem aqui)
_COMO_NAVEGADOR = {
    **dict.fromkeys(["utf-8", "utf8", "unicode-1-1-utf-8", "unicode11utf8", "unicode20utf8", "x-unicode20utf8",
                     "utf-16", "utf-16le", "utf-16be", "unicode", "unicodefeff", "unicodefffe", "csunicode",
                     "iso-10646-ucs-2", "ucs-2"], "utf-8"),
    **dict.fromkeys(["iso-8859-1", "iso8859-1", "iso88591", "iso_8859-1", "iso_8859-1:1987", "iso-ir-100", "latin1",
                     "latin-1", "l1", "cp819", "ibm819", "csisolatin1", "ascii", "us-ascii", "ansi_x3.4-1968",
                     "windows-1252", "cp1252", "x-cp1252"], "cp1252"),
    **dict.fromkeys(["iso-8859-9", "iso8859-9", "iso88599", "iso_8859-9", "iso-ir-148", "latin5", "l5",
                     "csisolatin5"], "cp1254"),
    **dict.fromkeys(["iso-8859-11", "iso8859-11", "iso885911", "tis-620", "dos-874", "windows-874"], "cp874"),
    **{k: f"cp125{n}" for n in range(9) for k in (f"windows-125{n}", f"cp125{n}", f"x-cp125{n}")},
    **{k: f"iso8859-{n}" for n in (2, 3, 4, 5, 6, 7, 8, 10, 13, 14, 15, 16)
       for k in (f"iso-8859-{n}", f"iso8859-{n}", f"iso8859{n}", f"iso_8859-{n}")},
    **dict.fromkeys(["latin2", "l2", "csisolatin2"], "iso8859-2"), **dict.fromkeys(["latin3", "l3"], "iso8859-3"),
    **dict.fromkeys(["latin4", "l4"], "iso8859-4"), **dict.fromkeys(["latin6", "l6"], "iso8859-10"),
    **dict.fromkeys(["cyrillic", "csisolatincyrillic"], "iso8859-5"), **dict.fromkeys(["arabic"], "iso8859-6"),
    **dict.fromkeys(["greek", "greek8"], "iso8859-7"),
    **dict.fromkeys(["hebrew", "visual", "iso-8859-8-i", "logical", "csiso88598i"], "iso8859-8"),
    **dict.fromkeys(["latin9", "l9"], "iso8859-15"),
    **dict.fromkeys(["gbk", "gb2312", "gb_2312", "gb_2312-80", "csgb2312", "iso-ir-58", "gb18030", "x-gbk",
                     "chinese"], "gb18030"),
    **dict.fromkeys(["big5", "big5-hkscs", "x-x-big5", "cn-big5", "csbig5"], "big5hkscs"),
    **dict.fromkeys(["shift_jis", "shift-jis", "sjis", "windows-31j", "ms_kanji", "ms932", "x-sjis",
                     "csshiftjis"], "cp932"),
    **dict.fromkeys(["euc-jp", "x-euc-jp", "cseucpkdfmtjapanese"], "euc_jp"),
    **dict.fromkeys(["euc-kr", "ks_c_5601-1987", "ks_c_5601-1989", "ksc5601", "ksc_5601", "windows-949",
                     "cseuckr", "korean"], "cp949"),
    **dict.fromkeys(["iso-2022-jp", "csiso2022jp"], "iso2022_jp"),
    **dict.fromkeys(["koi8-r", "koi8_r", "koi", "koi8", "cskoi8r"], "koi8_r"),
    **dict.fromkeys(["koi8-u", "koi8-ru"], "koi8_u"),
    **dict.fromkeys(["macintosh", "mac", "x-mac-roman", "csmacintosh"], "mac_roman"),
    "ibm866": "cp866", "866": "cp866", "cp866": "cp866",
}  # fmt: skip


def decodificar(dados: bytes) -> str:
    """BOM, depois o charset declarado no <meta> (como o navegador entende), depois UTF-8; sem nada disso, cp1252."""
    for bom, cod in ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be")):
        if dados.startswith(bom):
            return dados[len(bom) :].decode(cod, "replace")
    if (m := _CHARSET.search(dados[:4096])) and (cod := _COMO_NAVEGADOR.get(m.group(1).decode("ascii").lower())):
        return dados.decode(cod, "replace")
    try:
        return dados.decode("utf-8")
    except UnicodeDecodeError:
        return dados.decode("cp1252", "replace")


def _ancoras_do_documento(raiz, prefixo):
    """Conserva a posição dos destinos de links locais que o conversor não leva ao Markdown."""
    from html import escape
    from urllib.parse import unquote

    fragmentos = {href[1:] for el in raiz.iter("a") if (href := el.get("href", "")).startswith("#") and len(href) > 1}
    marcas = {}
    if not fragmentos:
        return marcas
    candidatos = fragmentos | {unquote(f) for f in fragmentos}
    ids = {el.get("id") for el in raiz.iter() if el.get("id") in candidatos}
    destinos_existentes = ids | {el.get("name") for el in raiz.iter("a") if el.get("name") in candidatos}
    alvos = {f if f in destinos_existentes else unquote(f) for f in fragmentos} & destinos_existentes
    for el in list(raiz.iter()):
        ident, nome = el.get("id"), el.get("name") if el.tag == "a" else None
        # Na navegação HTML um id existente tem prioridade sobre o name de qualquer âncora.
        destinos = [v for v in (ident, nome if nome not in ids else None) if v in alvos]
        if not destinos:
            continue
        alvos.difference_update(destinos)
        marca = f"{prefixo}A{len(marcas)}X"
        marcas[marca] = "".join(f'<a id="{escape(v, quote=True)}"></a>' for v in destinos)
        pre = next(el.iterancestors("pre", "code"), None)
        if pre is not None:
            pre = next(pre.iterancestors("pre"), pre)
            pos = etree.Element("p" if pre.tag == "pre" else "span")
            pos.text = marca
            pre.addprevious(pos)
        elif el.tag in ("td", "th", "li", "body"):
            el.text = marca + (el.text or "")
        elif el.tag in ("tr", "tbody", "thead", "tfoot", "col", "colgroup"):
            # Não inserir um pseudo-elemento entre linhas ou células da grade.
            celula = next(el.iter("td", "th"), None)
            if celula is not None:
                celula.text = marca + (celula.text or "")
            elif (tabela := next(el.iterancestors("table"), None)) is not None:
                pos = etree.Element("p")
                pos.text = marca
                tabela.addprevious(pos)
        elif el.getparent() is not None:
            bloco = el.tag in (
                "section",
                "article",
                "nav",
                "div",
                "table",
                "pre",
                "p",
                "h1",
                "h2",
                "h3",
                "h4",
                "h5",
                "h6",
            )
            pos = etree.Element("p" if bloco else "span")
            pos.text = marca
            el.addprevious(pos)
        else:
            corpo = raiz.find("body")
            if corpo is not None:
                corpo.text = marca + (corpo.text or "")
    return marcas


def planejar_html(path, pasta) -> dict:
    """Plano no formato do Office: Markdown com marcas {{IA:id}} onde vai a leitura de cada imagem embutida, e as
    propriedades do <head> (lidas no mesmo parse)."""
    texto = _PROLOGO.sub("", decodificar(open(path, "rb").read()))
    plano = {"tipo": "office", "md": "", "extras": [], "tarefas": [], "texto_oculto": [], "ilegiveis": []}
    if not texto.strip():
        return plano
    parser = lxml_html.HTMLParser(huge_tree=True)  # sem huge_tree, texto acima de 10 MB some e o fundo é cortado
    try:
        raiz = lxml_html.document_fromstring(texto, parser=parser)
    except etree.ParserError:  # só comentário, ou nada que vire elemento
        return plano
    if any(e.type_name == "ERR_RESOURCE_LIMIT" for e in parser.error_log):
        plano["ilegiveis"].append(f"html: aninhado além de {PROFUNDIDADE_MAX} níveis; o resto ficou de fora")
    plano["propriedades"] = _propriedades(raiz)
    herdado = {}
    ocultos = _tirar_oculto(raiz, herdado, _folha(raiz, plano["ilegiveis"]), plano["ilegiveis"])
    prefixo = _prefixo_livre(texto)
    ancoras = _ancoras_do_documento(raiz, prefixo)
    # o desenho sai da árvore já limpa: só mostra texto que ficou no corpo; SVG que herda o invisível não é desenhado
    externos = [s for s in raiz.iter("svg") if next(s.iterancestors("svg"), None) is None]  # só o mais externo
    copias = {svg: de_html(svg) if herdado.get(svg) is False else None for svg in externos}
    for svg in externos:  # o CSS do <style> do SVG não é texto do corpo
        for estilo in list(svg.iter("style")):
            _esvaziar(estilo)
    # ícone (abaixo de 48 px) não vai para a IA; acima do teto, o desenho fica só no texto
    grandes = [s for s in externos if copias[s] is not None and (lado := tamanho(copias[s])) and min(lado) >= 48]
    if len(grandes) > DESENHOS_MAX:
        plano["ilegiveis"].append(f"svg: {len(grandes) - DESENHOS_MAX} desenhos além do teto de {DESENHOS_MAX}")
    lote = grandes[:DESENHOS_MAX]
    feitos = desenhar_lote([(copias[s], f"{pasta}/ia/svg{k + 1:02d}.png") for k, s in enumerate(lote)])
    if (cortados := feitos.count("tempo")) or feitos.count("ilegivel"):
        plano["ilegiveis"].append(
            f"svg: desenhos não lidos: {cortados} por tempo esgotado, {feitos.count('ilegivel')} fora do padrão"
        )
    resultado = {svg: (k, feito) for k, (svg, feito) in enumerate(zip(lote, feitos, strict=True))}
    # o conversor descarta SVG inline: o texto que ele desenha (rótulos de gráfico) fica, no lugar e na mesma
    # linha, para valer mesmo sem a IA; o desenho lido entra antes dele
    desenhos = {}
    for k, svg in enumerate(externos):
        rotulos = " ".join(" ".join(svg.itertext()).split())
        troca = etree.Element("span")
        troca.text, troca.tail = f" {rotulos} " if rotulos else "", svg.tail
        if (n := resultado.get(svg, (0, ""))) and n[1] == "lido":
            tid = f"svg{n[0] + 1:02d}"
            plano["tarefas"].append({"id": tid, "modo": "imagem", "ancora": f"desenho {len(desenhos) + 1}"})
            desenhos[marca := f"{prefixo}S{k}X"] = f"{{{{IA:{tid}}}}}"
            troca.text = marca + troca.text
        svg.getparent().replace(svg, troca)
    marcas = _imagens(raiz, pasta, plano["tarefas"], prefixo) | desenhos | ancoras
    for a in raiz.iter("a"):  # link para data: carregaria o arquivo inteiro em base64 para o texto
        if (a.get("href") or "").strip().lower().startswith("data:"):
            del a.attrib["href"]
    opcoes = html_to_markdown.ConversionOptions(
        skip_images=True,
        inline_data_media="alt_text_only",  # <video>/<audio>/<source> com data: não viram base64 no texto
        hidden_content="reachable",  # <details> fechado e aba inativa: a pessoa chega a ver, então entram
        extract_metadata=False,
        max_depth=PROFUNDIDADE_MAX,
    )
    r = html_to_markdown.convert(lxml_html.tostring(raiz, encoding="unicode"), opcoes)
    md = (r.content or "").strip()
    if marcas:  # uma passada só: um replace por marca seria quadrático com milhares de imagens
        md = re.sub(prefixo + r"[AS]?\d+X", lambda m: marcas.get(m.group(0), m.group(0)), md)
    plano["md"] = md
    if r.warnings:
        plano["ilegiveis"] += sorted({f"html: {w.message}"[:200] for w in r.warnings})
    if ocultos:
        plano["texto_oculto"].append(
            {"tecnicas": sorted({t for t, _ in ocultos}), "texto": " ".join(t for _, t in ocultos)[:500]}
        )
    return plano


def _tokens(valor) -> list:
    return [t for t in valor if t.type not in ("whitespace", "comment")]


def _classificar(nome, tokens, pai_px, raiz_px, atributo_svg=False):
    """O que a declaração diz, ou None se o navegador a descarta (aí vale a anterior).
    display: "none"/"outro"; opacity: número; visibility: "esconde"/"mostra"/"herda"; font-size: px calculado."""
    unico = tokens[0] if len(tokens) == 1 else None
    global_ = (
        unico.lower_value if unico is not None and unico.type == "ident" and unico.lower_value in _GLOBAIS else None
    )
    if nome == "display":  # uma palavra só: combinações de duas palavras raras inline ficam como inválidas
        if global_ in ("revert", "revert-layer"):
            return "revert"  # volta à folha do navegador, onde [hidden] é display:none
        if global_:
            return "outro"  # o valor do pai ou o inicial (inline): o pai está à mostra
        ok = unico is not None and unico.type == "ident" and unico.lower_value in _DISPLAY
        return ("none" if unico.lower_value == "none" else "outro") if ok else None
    if nome == "opacity":
        if global_:
            return 1.0
        if unico is not None and unico.type in ("number", "percentage"):
            return unico.value / (100 if unico.type == "percentage" else 1)
        return None
    if nome == "visibility":
        if global_:
            return "mostra" if global_ == "initial" else "herda"
        v = unico.lower_value if unico is not None and unico.type == "ident" else None
        return "esconde" if v in ("hidden", "collapse") else ("mostra" if v == "visible" else None)
    if global_:  # font-size e font
        return 16.0 if global_ == "initial" else pai_px
    if nome == "font-size":
        return _px(unico, pai_px, raiz_px, atributo_svg) if unico is not None else None
    return _px_do_atalho(tokens, pai_px, raiz_px)


def _px(t, pai_px, raiz_px, atributo_svg=False):
    """Tamanho da fonte em px como o navegador calcula; None se o valor é inválido."""
    if t.type in ("dimension", "percentage", "number") and t.value < 0:
        return None
    if t.type == "number":  # sem unidade: só o 0, a não ser no atributo de apresentação do SVG (px)
        return float(t.value) if atributo_svg or t.value == 0 else None
    if t.type == "percentage":
        return pai_px * t.value / 100
    if t.type == "dimension":
        u = t.lower_unit
        if u in _PX:
            return t.value * _PX[u]
        if u in _DO_PAI:
            return t.value * pai_px * _DO_PAI[u]
        if u in _DA_RAIZ:
            return t.value * raiz_px * _DA_RAIZ[u]
        if u in _TELA:
            return t.value * _TELA_PX
        return None
    if t.type == "ident":
        v = t.lower_value
        if v in _TAMANHOS:
            return float(_TAMANHOS[v])
        return {"smaller": pai_px / 1.2, "larger": pai_px * 1.2}.get(v)
    return None


def _px_do_atalho(tokens, pai_px, raiz_px):
    """font: [estilo, variante, peso, largura] tamanho[/altura] família[, família…], ou uma fonte do sistema. Fora
    dessa gramática, o navegador descarta a declaração."""
    if len(tokens) == 1 and tokens[0].type == "ident" and tokens[0].lower_value in _FONTES_DO_SISTEMA:
        return 13.0
    k, vistos = 0, set()
    while k < len(tokens) and k < 4:  # prefixo: estilo, variante, peso e largura, cada um no máximo uma vez
        t = tokens[k]
        chave = _PREFIXO_FONT.get(t.lower_value) if t.type == "ident" else None
        if chave is None and t.type == "number" and 1 <= t.value <= 1000:
            chave = "peso"
        if chave is None or (chave in vistos and chave != "normal"):
            break
        vistos.add(chave)
        k += 1
    if k >= len(tokens) or (tamanho := _px(tokens[k], pai_px, raiz_px)) is None:
        return None
    resto = tokens[k + 1 :]
    if resto and resto[0].type == "literal" and resto[0].value == "/":
        altura = resto[1] if len(resto) > 1 else None
        valida = (
            altura is not None
            and (altura.type not in ("number", "percentage", "dimension") or altura.value >= 0)
            and (
                altura.type in ("number", "percentage")
                or (altura.type == "dimension" and altura.lower_unit in _PX | _DO_PAI | _DA_RAIZ)
                or (altura.type == "ident" and altura.lower_value == "normal")
            )
        )
        if not valida:
            return None
        resto = resto[2:]
    itens, atual = [], []
    for r in resto + [None]:  # família: lista separada por vírgula; cada item é uma string ou idents seguidos
        if r is None or (r.type == "literal" and r.value == ","):
            itens.append(atual)
            atual = []
        else:
            atual.append(r)
    for item in itens:
        so_string = len(item) == 1 and item[0].type == "string"
        so_idents = item and all(x.type == "ident" and x.lower_value not in _NAO_FAMILIA for x in item)
        if not (so_string or so_idents):
            return None
    return tamanho


def _efetivas(el, em_svg, pai_px, raiz_px, da_folha=()) -> dict:
    """Valor que vale para cada propriedade no próprio elemento, pela cascata do CSS: as regras da folha <style> que
    o selecionam (`da_folha`: (importante, especificidade, ordem, nome, tokens)) e, acima delas, o style da tag; o
    !important de cada camada vence o normal das duas."""
    camadas = [(2 if imp else 0, espec, ordem, nome, tokens) for imp, espec, ordem, nome, tokens in da_folha]
    declaracoes = tinycss2.parse_blocks_contents(el.get("style") or "", skip_comments=True, skip_whitespace=True)
    for ordem, d in enumerate(declaracoes):
        if d.type == "declaration" and d.lower_name in _PROPRIEDADES and (tokens := _tokens(d.value)):
            camadas.append((3 if d.important else 1, (0, 0, 0), ordem, d.lower_name, tokens))
    efetivas = {}
    for _, _, _, nome_css, tokens in sorted(camadas, key=lambda c: c[:3]):  # o que vem depois vence
        if (valor := _classificar(nome_css, tokens, pai_px, raiz_px)) is not None:
            efetivas["font-size" if nome_css == "font" else nome_css] = valor
    if em_svg:  # atributo de apresentação: abaixo de qualquer declaração do style
        for nome in ("display", "opacity", "visibility", "font-size"):
            if nome not in efetivas and (atributo := el.get(nome)) is not None:
                tokens = _tokens(tinycss2.parse_component_value_list(atributo))
                if tokens and (valor := _classificar(nome, tokens, pai_px, raiz_px, atributo_svg=True)) is not None:
                    efetivas[nome] = valor
    return efetivas


FOLHA_REGRAS_MAX = 5000  # regras da folha <style> com propriedade que esconde, avaliadas por documento
FOLHA_ELEMENTOS_MAX = 200_000  # elementos selecionados por essas regras, somados: acima disso a folha não é conferida
# Trabalho do casamento dos seletores, em elementos visitados: cada parte de um seletor confere os candidatos (pelo id,
# classe ou tag dela; mais os irmãos de cada um no :nth-child), e cada combinador sobe pelos pais ou irmãos. Uma página
# grande da Wikipédia com o Bootstrap 3 e o 5 inteiros embutidos gasta menos de 1 milhão; a hostil (milhares de níveis
# aninhados e regras "x div div div") passaria de bilhões e prenderia o worker. Passou dele, a folha inteira fica
# registrada como não conferida.
FOLHA_TRABALHO_MAX = 3_000_000
_DINAMICAS = re.compile(  # estado que a página aberta não tem
    r":(hover|focus|focus-within|focus-visible|active|visited|target|checked|invalid)\b", re.I
)
# A página é lida como aberta numa tela de computador: a @media vale ou não para ela. A condição que não dá para
# avaliar (outra propriedade, "or", "not" dentro da condição) fica registrada, e as regras dela não entram.
_TELA_NOMINAL = {"width": 1280, "height": 800, "device-width": 1280, "device-height": 800}
_TELA_ESTADO = {"orientation": "landscape", "prefers-color-scheme": "light", "hover": "hover", "any-hover": "hover",
                "pointer": "fine", "any-pointer": "fine", "prefers-reduced-motion": "no-preference"}  # fmt: skip
_TIPOS_DE_MIDIA = {"all", "screen", "print", "speech", "tv", "handheld", "projection", "tty", "braille", "embossed",
                   "aural"}  # fmt: skip
_SEM_REGRAS_DE_ELEMENTO = {"font-face", "page", "counter-style", "property", "font-feature-values",
                           "font-palette-values", "starting-style", "view-transition", "position-try", "viewport",
                           "-ms-viewport"}  # fmt: skip
_COMPARA = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
            "=": lambda a, b: a == b}  # fmt: skip


# o número de uma consulta de mídia, sem dois jeitos de casar os mesmos algarismos (o "\d*\.?\d+" volta atrás de
# forma quadrática num número longo que não fecha), e o tamanho do valor: "1280px" tem 6 caracteres
_NUMERO_CSS = r"(-?(?:\d+(?:\.\d+)?|\.\d+))"
VALOR_MIDIA_MAX = 32


def _comprimento(valor):
    """Valor em px de um comprimento da consulta de mídia (px, em, rem; em e rem com a fonte padrão), ou None."""
    if valor in _TELA_NOMINAL:
        return _TELA_NOMINAL[valor]
    m = re.fullmatch(_NUMERO_CSS + r"(px|em|rem)?", valor) if len(valor) <= VALOR_MIDIA_MAX else None
    if not m or (m[2] is None and float(m[1])):
        return None
    return float(m[1]) * (16 if m[2] in ("em", "rem") else 1)


def _densidade(valor, sem_unidade):
    """Pixels por px de uma resolução (dppx, x, dpi, dpcm; número sem unidade na razão de pixels), ou None."""
    m = re.fullmatch(_NUMERO_CSS + r"(dppx|x|dpi|dpcm)?", valor) if len(valor) <= VALOR_MIDIA_MAX else None
    if not m or (m[2] is None and not sem_unidade):
        return None
    return float(m[1]) / {"dpi": 96, "dpcm": 96 / 2.54}.get(m[2], 1)


def _condicao_de_midia(c):
    """A condição entre parênteses de uma consulta de mídia vale na tela nominal? None quando não dá para dizer."""
    if m := re.fullmatch(r"(?:-webkit-)?(min-|max-)?([a-z-]+)\s*:\s*(.+)", c):
        prefixo, nome, valor = m[1], m[2], m[3].strip()
        if nome in ("resolution", "device-pixel-ratio"):  # tela comum, 1 pixel por px
            if (dppx := _densidade(valor, nome == "device-pixel-ratio")) is None:
                return None
            return _COMPARA[{"min-": ">=", "max-": "<="}.get(prefixo, "=")](1, dppx)
        if nome in _TELA_NOMINAL:
            if (px := _comprimento(valor)) is None:
                return None
            return _COMPARA[{"min-": ">=", "max-": "<="}.get(prefixo, "=")](_TELA_NOMINAL[nome], px)
        return valor == _TELA_ESTADO[nome] if prefixo is None and nome in _TELA_ESTADO else None
    if c in _TELA_NOMINAL or c in _TELA_ESTADO or c == "color":
        return True  # "(hover)", "(color)": a tela tem
    partes = re.split(r"\s*(<=|>=|<|>|=)\s*", c)  # (width >= 600px), (400px < width <= 900px)
    if len(partes) not in (3, 5) or not any(p in _TELA_NOMINAL for p in partes[::2]):
        return None
    valores = [_comprimento(p) for p in partes[::2]]
    if None in valores:
        return None
    return all(_COMPARA[op](valores[k], valores[k + 1]) for k, op in enumerate(partes[1::2]))


def _midia_vale(texto):
    """A lista de consultas de mídia ("screen and (max-width: 600px), print") vale na tela nominal? None quando alguma
    consulta não dá para avaliar."""
    texto = " ".join(texto.lower().split())
    if not texto:
        return True
    vale = False
    for consulta in texto.split(","):
        partes, negar, resultado = re.split(r"\s+and\s+", consulta.strip()), False, True
        if not partes[0].startswith("("):
            m = re.fullmatch(r"(?:(not|only)\s+)?([a-z-]+)", partes[0])
            if not m or m[2] not in _TIPOS_DE_MIDIA:
                return None
            negar, resultado, partes = m[1] == "not", m[2] in ("all", "screen"), partes[1:]
        for p in partes:
            if not (p.startswith("(") and p.endswith(")")) or re.search(r"[()]| or |^not ", p[1:-1]):
                return None
            if (cond := _condicao_de_midia(p[1:-1].strip())) is None:
                return None
            resultado = resultado and cond
        vale = vale or (resultado != negar)
    return vale


class _FolhaCara(Exception):
    """O casamento dos seletores passou de FOLHA_TRABALHO_MAX."""


def _folha(raiz, ilegiveis) -> dict:
    """As declarações da folha <style> (fora do SVG e das mídias que não valem na tela) que podem esconder texto, por
    elemento selecionado: id(elemento) -> (elemento, [(importante, especificidade, ordem, nome, tokens)]). Cada parte
    do seletor (o composto entre combinadores) vira XPath pelo cssselect, conferido nos candidatos pelo id, classe ou
    tag; os combinadores são conferidos da direita para a esquerda, subindo pelos pais e irmãos, com o trabalho
    contado. O estado dinâmico (:hover, :focus...) e o pseudo-elemento não valem para o texto da página como aberta;
    o seletor que o cssselect não traduz, e a regra dentro de condição que não dá para avaliar, ficam registrados.
    Acima dos tetos, a folha inteira fica registrada como não conferida, em vez de pela metade."""
    import cssselect
    from cssselect.parser import Class, CombinedSelector, Element, Hash, Selector

    regras, ordem, avisos = [], 0, []

    def avisar(texto):
        if texto not in avisos:
            avisos.append(texto)

    def percorrer(conteudo):
        nonlocal ordem
        for r in conteudo:
            if r.type == "at-rule" and r.content is not None:
                nome, condicao = r.lower_at_keyword, tinycss2.serialize(r.prelude).strip()
                if nome == "media":
                    vale = _midia_vale(condicao)
                elif nome == "layer":
                    vale = True
                elif nome == "supports":  # o recurso perguntado existe; a negação, não dá para dizer
                    vale = None if re.search(r"\bnot\b", condicao, re.I) else True
                else:
                    vale = False if nome in _SEM_REGRAS_DE_ELEMENTO or nome.endswith("keyframes") else None
                if vale:
                    percorrer(tinycss2.parse_rule_list(r.content, skip_comments=True, skip_whitespace=True))
                elif vale is None:
                    avisar(f"html: regras de estilo em @{nome} {condicao[:60]} não avaliadas")
                continue
            if r.type != "qualified-rule":
                continue
            corpo = tinycss2.parse_blocks_contents(r.content, skip_comments=True, skip_whitespace=True)
            decl = [
                (d.important, d.lower_name, tokens)
                for d in corpo
                if d.type == "declaration" and d.lower_name in _PROPRIEDADES and (tokens := _tokens(d.value))
            ]
            if decl:
                regras.append((tinycss2.serialize(r.prelude).strip(), decl, ordem))
            ordem += 1

    for estilo in raiz.iter("style"):
        if next(estilo.iterancestors("svg", "noscript", "template"), None) is not None:
            continue  # o CSS do SVG é do desenho; o do <noscript> e do <template> a página aberta não aplica
        if not (vale := _midia_vale(estilo.get("media") or "")):
            if vale is None:
                avisar(f'html: <style media="{(estilo.get("media") or "")[:60]}"> não avaliado')
            continue
        antes = len(regras)
        try:
            percorrer(tinycss2.parse_stylesheet(estilo.text or "", skip_comments=True, skip_whitespace=True))
        except ValueError:  # número com mais algarismos do que o Python converte: a folha fica de fora, inteira
            del regras[antes:]
            avisar("html: folha <style> com número que o leitor de CSS recusa: não conferida")
    ilegiveis.extend(avisos)
    if len(regras) > FOLHA_REGRAS_MAX:
        ilegiveis.append(f"html: folha de estilo com mais de {FOLHA_REGRAS_MAX} regras que escondem: não conferida")
        return {}
    if not regras:
        return {}
    # cada parte do seletor confere só os candidatos pelo id, pela classe ou pela tag que ela exige: o XPath dela na
    # página inteira, regra por regra, levaria segundos numa página grande com um framework de CSS inteiro
    todos, por_id, por_classe, por_tag = [], defaultdict(list), defaultdict(list), defaultdict(list)
    for el in raiz.iter():
        if isinstance(el.tag, str):
            todos.append(el)
            por_tag[el.tag.lower()].append(el)
            if (ident := el.get("id")) is not None:
                por_id[ident].append(el)
            for c in set((el.get("class") or "").split()):
                por_classe[c].append(el)
    tradutor, saida, selecionados, gasto, casados = cssselect.HTMLTranslator(), {}, 0, len(todos), {}

    def gastar(n):
        nonlocal gasto
        gasto += n
        if gasto > FOLHA_TRABALHO_MAX:
            raise _FolhaCara

    def casam(composto):
        """Os elementos que o composto seleciona sozinho, ou None se o XPath dele percorre subárvores (:has com
        descendente), de custo sem teto conhecido."""
        xpath = tradutor.selector_to_xpath(Selector(composto), prefix="self::")
        if xpath not in casados:
            if re.search(r"descendant|ancestor", xpath):
                casados[xpath] = None
            else:
                listas, no = [], composto
                while no is not None and not isinstance(no, Element):
                    if isinstance(no, Hash):
                        listas.append(por_id.get(no.id, []))
                    elif isinstance(no, Class):
                        listas.append(por_classe.get(no.class_name, []))
                    no = getattr(no, "selector", None)
                if isinstance(no, Element) and no.element:
                    listas.append(por_tag.get(no.element.lower(), []))
                candidatos = min(listas, key=len) if listas else todos
                conferir, irmaos = etree.XPath(xpath), "sibling" in xpath
                casados[xpath] = set()
                for el in candidatos:
                    gastar(1 + (len(el.getparent()) if irmaos and el.getparent() is not None else 0) + len(el))
                    if conferir(el):
                        casados[xpath].add(el)
        return casados[xpath]

    def selecionados_por(seletor):
        partes, arvore = [], seletor.parsed_tree
        while isinstance(arvore, CombinedSelector):
            partes.append((arvore.combinator, arvore.subselector))
            arvore = arvore.selector
        partes.append((None, arvore))
        partes.reverse()
        conjuntos = [casam(composto) for _, composto in partes]
        if None in conjuntos:
            return None
        memo = {}

        def vale(el, k):  # el casa as partes 0..k do seletor
            if (el, k) in memo:
                return memo[el, k]
            gastar(1)
            resultado = el in conjuntos[k]
            if resultado and k:
                combinador = partes[k][0]
                if combinador == ">":
                    candidatos = [el.getparent()] if el.getparent() is not None else []
                elif combinador in ("+", "~"):
                    candidatos = (s for s in el.itersiblings(preceding=True) if isinstance(s.tag, str))
                    if combinador == "+":
                        candidatos = [s for s in (next(candidatos, None),) if s is not None]
                else:
                    candidatos = el.iterancestors()
                resultado = False
                for c in candidatos:
                    gastar(1)
                    if vale(c, k - 1):
                        resultado = True
                        break
            memo[el, k] = resultado
            return resultado

        return [el for el in conjuntos[-1] if vale(el, len(partes) - 1)]

    try:
        for texto, decl, ordem in regras:
            try:
                seletores = cssselect.parse(texto)
            except cssselect.SelectorError:
                ilegiveis.append(f"html: seletor de estilo não avaliado: {texto[:80]}")
                continue
            for seletor in seletores:
                if _DINAMICAS.search(seletor.canonical()) or seletor.pseudo_element:
                    continue
                try:
                    alvos = selecionados_por(seletor)
                except (cssselect.SelectorError, etree.XPathError):
                    alvos = None
                if alvos is None:
                    ilegiveis.append(f"html: seletor de estilo não avaliado: {seletor.canonical()[:80]}")
                    continue
                selecionados += len(alvos)
                if selecionados > FOLHA_ELEMENTOS_MAX:
                    ilegiveis.append("html: folha de estilo selecionando elementos demais: não conferida")
                    return {}
                espec = seletor.specificity()
                for (
                    el
                ) in alvos:  # o elemento fica junto: o lxml recria o objeto Python, e o id dele sozinho seria reusado
                    saida.setdefault(id(el), (el, []))[1].extend(
                        (imp, espec, ordem, nome, tokens) for imp, nome, tokens in decl
                    )
    except _FolhaCara:
        ilegiveis.append("html: folha de estilo com seletores caros demais para esta página: não conferida")
        return {}
    # a aba inativa e a sanfona fechada que a folha esconde e um controle da página abre (o link "#id", o alvo do
    # botão): a pessoa chega a ver, como o <details> fechado, então o display e a visibility da folha não as tiram
    # Mas um controle pode ser um link vazio que ninguém vê: o texto fica no corpo e também em texto_oculto, com a
    # técnica dizendo que ele ficou, para não passar em silêncio (veja `_tirar_oculto`)
    alcancaveis, abertos = _abertos_por_controle(raiz), {}
    for chave, (el, declaracoes) in list(saida.items()):
        if el.get("id") in alcancaveis:
            saida[chave] = (el, [d for d in declaracoes if d[3] not in ("display", "visibility")])
            abertos[chave] = (el, declaracoes)
    if abertos:
        saida[_ABERTOS] = abertos
    return saida


_ABERTOS = "abertos"  # na folha: {id: (elemento, declarações da folha)} do que um controle abre
_ABERTO_POR_CONTROLE = "escondido pela folha e aberto por controle da página (mantido no texto)"
TEXTO_ABERTO_PALAVRAS = 200  # do texto aberto por controle, só o começo vai ao registro: o plano guarda 500 caracteres


def _abertos_por_controle(raiz) -> set:
    """Os ids que um controle da página mostra: o destino de um link "#id", o aria-controls e o alvo "#id" do botão
    de aba ou sanfona (data-bs-target, data-target)."""
    ids = set()
    for el in raiz.iter():
        if not isinstance(el.tag, str):
            continue
        for atributo in ("href", "data-bs-target", "data-target"):
            if (valor := (el.get(atributo) or "").strip()).startswith("#") and len(valor) > 1:
                ids.add(valor[1:])
        ids.update((el.get("aria-controls") or "").split())
    return ids


def _tirar_oculto(raiz, svgs=None, folha=None, ilegiveis=None) -> list:
    """Tira o que não aparece (scripts, estilos, <noscript>, partes do SVG que não são desenhadas) e o texto
    escondido, antes de olhar as imagens: imagem dentro de bloco oculto não é paga nem lida. Percurso com pilha, sem
    recursão, levando o estado herdado (tamanho da fonte em px, invisível): o texto de um nó escondido sai mesmo que
    um descendente volte a aparecer. O(1) por nó, mais o tamanho do style. Dentro do SVG a estrutura que o desenho
    usa fica (defs, gradientes, marcadores, padrões e o <style>) e só o texto escondido sai: desenhado a partir desta
    árvore, o SVG só mostra texto que ficou no corpo. Em `svgs` (opcional) fica, para cada <svg> mais externo, se ele
    herda o invisível do HTML."""
    ocultos, raiz_px = [], 16.0
    # (elemento, fonte herdada em px, invisível, <svg> mais externo ou None, dentro de um aberto por controle já
    # registrado: o texto dele já está no registro do ancestral)
    pilha = [(raiz, 16.0, False, None, False)]
    while pilha:
        el, px, invisivel, dono, registrado = pilha.pop()
        if not isinstance(el.tag, str):
            continue
        dono = dono if dono is not None or el.tag != "svg" else el
        em_svg = dono is not None
        if el.tag in _SEM_CONTEUDO:
            if em_svg and el.tag == "style":  # o <style> do SVG fica para o desenho só com o CSS: um elemento
                for f in list(el):  # dentro dele não passaria pela limpeza e um <use> o desenharia
                    if conteudo := " ".join(" ".join(f.itertext()).split()):
                        ocultos.append(("conteúdo que o navegador não mostra", conteudo))
                    el.remove(f)
            else:
                _esvaziar(el)
            continue
        alvo, da_folha = (folha or {}).get(id(el), (None, ()))
        try:
            efetivas = _efetivas(el, em_svg, px, raiz_px, da_folha if alvo is el else ())
        except ValueError:  # número com mais algarismos do que o Python converte: o style da tag não é conferido
            efetivas, aviso = {}, "html: style com número que o leitor de CSS recusa: não conferido"
            if ilegiveis is not None and aviso not in ilegiveis:
                ilegiveis.append(aviso)
        tecnica = None
        if not registrado and (aberto := (folha or {}).get(_ABERTOS, {}).get(id(el))) and aberto[0] is el:
            try:
                fechado = _efetivas(el, em_svg, px, raiz_px, aberto[1])
            except ValueError:
                fechado = {}
            if fechado.get("display") == "none" or fechado.get("visibility") == "esconde":
                registrado = True  # só o mais externo: o texto dos de dentro já vai com o dele
                if conteudo := " ".join(el.text_content().split()[:TEXTO_ABERTO_PALAVRAS]):
                    ocultos.append((_ABERTO_POR_CONTROLE, conteudo))
        if el.get("hidden") is not None and not em_svg and efetivas.get("display") != "outro":
            tecnica = "atributo hidden"  # display do autor vence o hidden; revert volta a ele; no SVG não vale
        elif (
            not em_svg
            and efetivas.get("display") != "outro"
            and (el.tag in _NAO_MOSTRA or (el.tag == "dialog" and el.get("open") is None))
        ):
            tecnica = "conteúdo que o navegador não mostra"  # o display do autor vence, como no hidden
        elif em_svg and el.tag in _SVG_NAO_DESENHA:
            if el.tag not in ("desc", "metadata"):  # referenciável (use, fill, marker): a estrutura fica, o texto sai
                partes = []  # o CSS de um <style> aqui dentro fica para o desenho e não é texto escondido
                for f in el.iter():
                    if isinstance(f.tag, str) and f.tag != "style" and f.text:
                        partes.append(f.text)
                        f.text = None
                    if f is not el and f.tail:
                        partes.append(f.tail)
                        f.tail = None
                if conteudo := " ".join(" ".join(partes).split()):
                    ocultos.append(("parte do SVG que não é desenhada", conteudo))
                continue
            tecnica = "parte do SVG que não é desenhada"
        elif efetivas.get("display") == "none" or efetivas.get("opacity", 1.0) <= 0:
            tecnica = "estilo que esconde"
        if tecnica:  # sem volta: nenhum descendente desfaz display:none, opacity:0 nem hidden
            if conteudo := " ".join(el.text_content().split()):
                ocultos.append((tecnica, conteudo))
            _esvaziar(el)
            continue
        if (vis := efetivas.get("visibility")) in ("esconde", "mostra"):
            invisivel = vis == "esconde"
        px = efetivas.get("font-size", px)
        if el is raiz:
            raiz_px = px
        if svgs is not None and el is dono:
            svgs[el] = invisivel
        if not em_svg and el.tag in _COM_ALTERNATIVO:
            # o texto alternativo, na ordem do documento, vai para o alerta, com a mídia visível ou não
            if conteudo := " ".join(" ".join(el.itertext()).split()):
                ocultos.append(("conteúdo que o navegador não mostra", conteudo))
            if invisivel:  # mídia invisível: sai como a imagem invisível
                _esvaziar(el)
                continue
            # a mídia fica com os atributos e os <source>/<track> que o navegador usaria: os filhos diretos e a cadeia
            # que o parser HTML4 do libxml2 aninha um dentro do outro; fonte de dentro do alternativo não conta
            faixas, cadeia = [], [f for f in reversed(el) if f.tag in ("source", "track")]
            while cadeia:  # pilha: ordem do documento e custo linear, com milhares de fontes irmãs ou aninhadas
                f = cadeia.pop()
                faixas.append((f.tag, dict(f.attrib)))
                cadeia.extend(g for g in reversed(f) if g.tag in ("source", "track"))
            for f in list(el):
                el.remove(f)
            el.text = None
            for tag, atributos in faixas:
                el.append(etree.Element(tag, atributos))
            continue
        if invisivel and el.tag in (
            "img",
            "image",
        ):  # imagem invisível não é lida nem desenhada (com fonte zero, aparece)
            _esvaziar(el)
            continue
        if px <= FONTE_INVISIVEL_PX or invisivel:  # o texto deste nó e o que vem entre os filhos estão escondidos
            tecnica = "estilo que esconde" if invisivel else "fonte zero"
            for dono_texto, campo in [(el, "text")] + [(f, "tail") for f in el]:
                if (t := getattr(dono_texto, campo)) and t.strip():
                    ocultos.append((tecnica, " ".join(t.split())))
                    setattr(dono_texto, campo, None)
        pilha.extend((f, px, invisivel, dono, registrado) for f in reversed(list(el)))
    return ocultos


def _esvaziar(el):
    """Esvazia em O(1), mantendo o que vem depois (tail). Vira <span>: uma <img> ou <hr> esvaziada não deixa rastro."""
    el.clear(keep_tail=True)
    el.tag = "span"


def _png_do_html(im, el):
    """Compõe apenas fundos inline conhecidos; conserva o alfa se o contexto não for recuperável."""
    from itertools import chain

    from PIL import Image
    from tinycss2.color4 import parse_color

    if "A" not in im.getbands() and "transparency" not in im.info:
        return im.convert("RGB")
    imagem = im.convert("RGBA")
    fundo = Image.new("RGBA", (1, 1))
    for no in chain((el,), el.iterancestors()):
        cores = {"background-color": no.get("bgcolor")}
        importantes = set()
        for d in tinycss2.parse_blocks_contents(no.get("style") or "", skip_comments=True, skip_whitespace=True):
            if d.type != "declaration":
                continue
            nome = d.lower_name
            valor = tinycss2.serialize(d.value).strip()
            if nome == "background":
                # O atalho redefine as duas propriedades. Fundos complexos requerem o alfa original.
                simples = parse_color(valor) is not None or valor.lower() == "none"
                valores = {
                    "background-color": valor if valor.lower() != "none" else None,
                    "background-image": "none" if simples else valor,
                }
            elif nome in ("background-color", "background-image"):
                if nome == "background-color" and parse_color(valor) is None:
                    if valor.lower() in ("initial", "unset"):
                        valor = "transparent"
                    elif valor.lower() in ("inherit", "revert", "revert-layer") or any(
                        token.type == "function" for token in d.value
                    ):
                        # O navegador pode resolver esse valor. Conservar alfa se não o conhecemos.
                        valor = "currentcolor"
                    else:
                        continue
                valores = {nome: valor}
            else:
                continue
            for prop, v in valores.items():
                if d.important or prop not in importantes:
                    cores[prop] = v
                    if d.important:
                        importantes.add(prop)
        if cores.get("background-image", "none").lower() != "none":
            return imagem
        cor = cores["background-color"]
        if not cor:
            continue
        rgba = parse_color(cor)
        if rgba is None or isinstance(rgba, str) or rgba.space not in ("srgb", "hsl", "hwb"):
            return imagem
        srgb = rgba.to("srgb")
        if None in srgb.coordinates or srgb.alpha is None:
            return imagem
        canais = (*srgb.coordinates, srgb.alpha)
        camada = Image.new("RGBA", (1, 1), tuple(round(max(0, min(1, c)) * 255) for c in canais))
        fundo = Image.alpha_composite(camada, fundo)
        if fundo.getpixel((0, 0))[3] == 255:
            break
    tinta = fundo.getpixel((0, 0))
    if tinta[3] == 0:
        return imagem
    return Image.alpha_composite(Image.new("RGBA", imagem.size, tinta), imagem)


def _imagens(raiz, pasta, tarefas, prefixo) -> dict:
    """Imagem data: vira tarefa da IA (marca sentinela no lugar, trocada depois da conversão); decorativa sai;
    externa e ilegível ficam marcadas com o alt."""
    from PIL import Image

    marcas = {}
    for el in list(raiz.iter("img")):
        src, alt = (el.get("src") or "").strip(), " ".join((el.get("alt") or "").split())  # alt com \n não abre bloco
        substituto = f"[imagem: {alt or 'sem descrição'}, externa, não lida]"
        if src.lower().startswith("data:image/"):
            carga = src.split(",", 1)[1] if "," in src else ""
            try:
                if len(carga) * 3 // 4 > IMAGEM_MAX:  # estimado antes de decodificar: nem aloca o que não lerá
                    raise ValueError("imagem embutida grande demais")
                im = Image.open(io.BytesIO(base64.b64decode(carga, validate=False)))
                if min(im.size) < 48:
                    substituto = alt
                else:
                    tid = f"img{len(tarefas) + 1:02d}"
                    _png_do_html(im, el).save(f"{pasta}/ia/{tid}.png")
                    tarefas.append({"id": tid, "modo": "imagem", "ancora": alt or f"imagem {len(tarefas) + 1}"})
                    substituto = f"{{{{IA:{tid}}}}}"
            except (binascii.Error, ValueError, OSError, Image.DecompressionBombError):
                substituto = f"[imagem: {alt or 'sem descrição'}, embutida, ilegível]"
        # o texto entra como sentinela sem pontuação e volta depois da conversão: colchetes e chaves deixam o
        # conversor quadrático em parágrafo com milhares de imagens, e ele poderia escapar a marca da IA
        marca = f"{prefixo}{len(marcas)}X" if substituto else ""
        if marca:
            marcas[marca] = substituto
        troca = etree.Element("span")  # a imagem vira um <span> com o texto: troca em O(1), o tail fica
        troca.text, troca.tail = marca, el.tail
        el.getparent().replace(el, troca)
    return marcas


def _prefixo_livre(texto) -> str:
    """Prefixo da sentinela que não aparece no documento: o texto dele nunca é trocado por engano."""
    while (prefixo := f"LINCE{secrets.token_hex(6)}M") in texto:
        pass
    return prefixo


# entidade interna expandida sob a guarda de amplificação do libxml2 (ativa sem huge_tree: a bomba de entidades para
# a leitura); entidade externa e DTD nunca são carregados
_SVG_XML = etree.XMLParser(
    resolve_entities="internal", no_network=True, huge_tree=False, recover=True, remove_comments=True, remove_pis=True
)
_SVG_LINHA = {"text", "foreignobject", "title"}  # cada um vira uma linha (o title aninhado fica, como no inline)


def planejar_svg(path, pasta) -> dict:
    """Arquivo .svg: o desenho vai para a IA como imagem (pelo resvg) e o texto desenhado (rótulos de diagrama e
    gráfico) fica no corpo, uma linha por <text>, na ordem do documento, para valer mesmo sem a IA. <title> e <desc>
    da raiz vão para as propriedades. O oculto segue as regras do SVG inline. Lido como XML sem rede. Sem o resvg,
    a imagem embutida (data:) é lida à parte."""
    plano = {"tipo": "office", "md": "", "extras": [], "tarefas": [], "texto_oculto": [], "ilegiveis": []}
    try:
        svg = etree.fromstring(open(path, "rb").read(), _SVG_XML)
    except etree.XMLSyntaxError:  # vazio ou sem nenhum elemento
        svg = None
    if svg is None or etree.QName(svg).localname != "svg":
        return plano
    if _SVG_XML.error_log:
        plano["ilegiveis"].append("svg: XML fora do padrão; lido até onde dá")
    raiz = lxml_html.document_fromstring("<html><body></body></html>")
    pilha = [(svg, raiz.find("body"))]
    while pilha:  # cópia na árvore do HTML, sem namespace: xlink:href vira href, svg:text vira text
        el, pai = pilha.pop()
        if not isinstance(el.tag, str):  # entidade que sobrou do recover: fica de fora
            continue
        novo = etree.SubElement(pai, etree.QName(el).localname.lower())
        for nome, valor in el.attrib.items():
            novo.set(etree.QName(nome).localname, valor)
        novo.text, novo.tail = el.text, el.tail
        pilha.extend((f, novo) for f in reversed(el))
    copia = raiz.find("body/svg")
    props = {}
    for f in [f for f in copia if f.tag in ("title", "desc")]:
        if texto := " ".join(f.text_content().split()):
            props.setdefault("title" if f.tag == "title" else "description", texto)
        _esvaziar(f)
    plano["propriedades"] = props
    herdado = {}
    ocultos = _tirar_oculto(raiz, herdado, ilegiveis=plano["ilegiveis"])
    # desenhado da árvore já limpa: só mostra texto que ficou no corpo
    desenho = (
        desenhar_lote([(de_html(copia), f"{pasta}/ia/svg01.png")])[0] if herdado.get(copia) is False else "escondido"
    )
    for estilo in list(copia.iter("style")):  # o CSS do <style> não é texto do corpo
        _esvaziar(estilo)
    if desenho != "lido":  # sem o desenho, a <image> embutida passa pelo mesmo caminho da <img>
        for im in copia.iter("image"):
            im.tag, im.attrib["src"] = "img", im.get("href") or ""
    prefixo = _prefixo_livre(" ".join(raiz.itertext()))
    marcas = _imagens(raiz, pasta, plano["tarefas"], prefixo)
    linhas = []
    if desenho == "lido":
        plano["tarefas"].append({"id": "svg01", "modo": "imagem", "ancora": props.get("title") or "desenho"})
        linhas.append("{{IA:svg01}}")
    elif desenho != "branco":
        motivo = {
            "sem resvg": "resvg indisponível",
            "tempo": "tempo esgotado",
            "escondido": "o SVG está escondido",
        }.get(desenho, "fora do padrão")
        plano["ilegiveis"].append(f"svg: desenho não lido ({motivo}); só o texto")
    for el in copia.iter():
        if any(a.tag in _SVG_LINHA for a in el.iterancestors()):
            continue
        if el.tag in _SVG_LINHA and (texto := " ".join(" ".join(el.itertext()).split())):
            linhas.append(re.sub(prefixo + r"\d+X", lambda m: marcas.get(m.group(0), ""), texto).strip())
        elif el.tag == "span" and el.text in marcas:
            linhas.append(marcas[el.text])
    plano["md"] = "\n\n".join(x for x in linhas if x)
    if ocultos:
        plano["texto_oculto"].append(
            {"tecnicas": sorted({t for t, _ in ocultos}), "texto": " ".join(t for _, t in ocultos)[:500]}
        )
    return plano


def _propriedades(raiz) -> dict:
    """Título, autor, descrição e palavras-chave do <head>."""
    props = {}
    if (titulo := raiz.findtext(".//title")) and titulo.strip():
        props["title"] = " ".join(titulo.split())
    for meta in raiz.iter("meta"):
        nome, valor = (meta.get("name") or "").lower(), (meta.get("content") or "").strip()
        chave = {"author": "creator", "description": "description", "keywords": "keywords"}.get(nome)
        if chave and valor:
            props.setdefault(chave, valor)
    return props
