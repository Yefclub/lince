"""Blocos do documento (`estrutura.blocos`): cada título, parágrafo, tabela, fórmula e leitura da IA, na ordem do
Markdown, com o trecho dele no texto e, no PDF, a página e a caixa.

O trecho é [início, fim) em pontos de código do Markdown final, como as outras posições da estrutura. A caixa é
[x0, y0, x1, y1] de 0 a 1, com a origem no canto de cima à esquerda da página como ela é exibida: a mesma convenção
de `imagens_das_paginas(regiao=…)`, que lê a área direto do PDF. A caixa do texto nativo vem das linhas que o
extrator posicionou na página; o bloco que elas não formam por inteiro, numa sequência só, fica sem caixa (`null`),
nunca com uma caixa errada."""

import math
import re
import unicodedata
from itertools import pairwise

BLOCOS_MAX = 50_000  # 25 blocos por página nas 2.000 páginas que o PDF analisa: acima disso, `blocos_cortados`
LINHAS_MAX = 2_000  # linhas com posição guardadas por página: acima disso a página é tabela densa, e fica sem caixas
# linhas com posição no plano do documento inteiro: 100 por página nas 2.000 páginas, uns 10 MB no plano do modo tarefas
# (o teto dele é 64 MB). Acima disso, a página e as seguintes ficam sem caixas, e `caixas_cortadas` vem true
LINHAS_DOCUMENTO_MAX = 200_000
# caracteres do texto sem posição (girado, sem largura) guardados por página para saber se o bloco se repete nele:
# acima disso não há como conferir a repetição, e a página fica sem caixas
FORA_MAX = 10_000
CANDIDATAS_MAX = 16  # linhas que podem começar o mesmo trecho: acima disso o texto se repete demais para ter caixa
SALTO_FOLGA = 20  # pontos: o encaixe escolhido salta pelo menos isso a menos que o segundo (umas duas linhas)
PASSOS_MAX = 500  # tentativas de encaixe por bloco: tabela de números repetidos não faz a busca crescer sem limite
# consultas ao índice das linhas no documento inteiro (de meio a dois segundos de CPU na montagem, que não olha
# prazo); os PDFs reais usam menos de um décimo disso (1 milhão no maior). Acima, os blocos seguintes ficam sem
# caixa, e `caixas_cortadas` vem true
TRABALHO_MAX = 20_000_000
CASAS = 4  # casas decimais da caixa: um décimo de ponto numa página A4
BORDA_TABELA = 0.15  # junto da quebra de página: cabeçalho ou última linha nos 15% da borda
FOLGA_COLUNA = 0.015  # uma letra de diferença na posição de cada coluna numa página A4

_ROTULOS = {"**Leitura visual complementar**", "**Texto nativo de referência**"}  # da montagem, não do documento
_CERCA = re.compile(r" {0,3}(`{3,}|~{3,})")
_DESTINO = re.compile(r"\]\([^)\s]*(?:\s+\"[^\"]*\")?\)")
_COMENTARIO = re.compile(r"<!--.*?-->|<a id=\"[^\"]*\"></a>", re.S)
_MODOS = {"desenho": "figura", "imagem": "imagem", "tabela": "tabela", "formula": "formula", "pagina": "pagina"}


def normalizar(texto: str) -> str:
    """Só letras e algarismos, em minúscula: o que o Markdown e as linhas do extrator têm em comum (a marcação, a
    pontuação de tabela e o hífen de fim de linha saem)."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", texto).casefold())


def linhas_com_posicao(itens) -> tuple[list[list], str]:
    """As linhas do texto nativo da página, [texto normalizado, l, b, r, t] em pontos do PDF (y para cima), juntando
    os itens seguidos na mesma linha de base, e o texto normalizado do que não tem caixa confiável (girado, sem
    largura): o bloco que se forma também nele está em dois lugares, e fica sem caixa."""
    linhas, fora, tamanho_fora = [], [], 0
    for x in itens:
        if x.text.startswith("[Image:") or not (texto := normalizar(x.text)):
            continue
        if x.width <= 0 or x.height <= 0 or getattr(x, "rotation", 0):
            fora.append(texto)
            tamanho_fora += len(texto)
            if tamanho_fora > FORA_MAX:
                return [], ""
            continue
        caixa = [x.x, x.y, x.x + x.width, x.y + x.height]
        if linhas:
            u = linhas[-1]
            altura = max(u[4] - u[2], caixa[3] - caixa[1])
            # só o item colado no anterior: entre colunas o vão pode ser menor que um espaço largo
            if abs(caixa[1] - u[2]) <= 0.3 * altura and -1 <= caixa[0] - u[3] <= 0.3 * altura:
                u[0] += texto
                u[1:] = [min(u[1], caixa[0]), min(u[2], caixa[1]), max(u[3], caixa[2]), max(u[4], caixa[3])]
                continue
        if len(linhas) == LINHAS_MAX:
            return [], ""
        linhas.append([texto, *caixa])
    return [[texto, *(round(v, 1) for v in caixa)] for texto, *caixa in linhas], "".join(fora)


def teto_do_documento(info, guardadas) -> None:
    """Tira as linhas da página `info` quando o documento passa de LINHAS_DOCUMENTO_MAX (`guardadas`: [quantas já
    entraram], de quem junta as páginas na ordem). Depois do teto, nenhuma página seguinte guarda linhas."""
    n = len(info.get("linhas", ()))
    if not n:
        return
    if guardadas[0] + n > LINHAS_DOCUMENTO_MAX:
        guardadas[0] = LINHAS_DOCUMENTO_MAX + 1
        del info["linhas"]
        info.pop("fora", None)
        info["linhas_cortadas"] = True
    else:
        guardadas[0] += n


def normalizada(caixa, W, H, rotacao=0) -> list[float]:
    """A caixa [l, b, r, t] em pontos (y para cima, sem a rotação) como [x0, y0, x1, y1] de 0 a 1 na página exibida,
    com a origem em cima à esquerda. /Rotate gira no sentido horário."""
    l, b, r, t = caixa
    x0, y0, x1, y1 = {
        0: (l / W, (H - t) / H, r / W, (H - b) / H),
        90: (b / H, l / W, t / H, r / W),
        180: ((W - r) / W, b / H, (W - l) / W, t / H),
        270: ((H - t) / H, (W - r) / W, (H - b) / H, (W - l) / W),
    }[rotacao % 360]
    return [round(min(1.0, max(0.0, v)), CASAS) for v in (x0, y0, x1, y1)]


def _paragrafos(md, inicio, fim, marcas):
    """Os blocos de texto de md[inicio:fim], separados por linha em branco fora de bloco de código: (início, fim) do
    texto de cada um, sem as linhas que são marca do Lince (`marcas`: onde elas começam) nem os espaços das pontas. A
    marca de página ou de slide separa os blocos e fecha qualquer cerca deixada aberta, como em `estrutura.secoes`."""
    saida, atual, cerca, pos = [], None, None, inicio

    def fecha():
        if atual is not None:
            a, b = atual
            while a < b and md[a].isspace():
                a += 1
            while b > a and md[b - 1].isspace():
                b -= 1
            if a < b:
                saida.append((a, b))

    for linha in md[inicio:fim].split("\n"):
        fim_linha = pos + len(linha)
        m = _CERCA.match(linha)
        if pos in marcas:
            fecha()
            atual, cerca = None, None
        elif cerca is None and not linha.strip():
            fecha()
            atual = None
        else:
            atual = (atual[0] if atual else pos, fim_linha)
            if m:
                if cerca is None:
                    cerca = m.group(1)
                elif m.group(1)[0] == cerca[0] and len(m.group(1)) >= len(cerca) and not linha[m.end() :].strip():
                    cerca = None
        pos = fim_linha + 1
    fecha()
    return saida


def _tipo_nativo(texto):
    primeira = texto.lstrip().split("\n", 1)[0]
    if re.match(r"#{1,6}[ \t]", primeira):
        return "titulo"
    if texto.startswith("$$"):
        return "formula"
    if texto.startswith(("```mermaid", "~~~mermaid")) or texto.startswith("**Gráfico ("):
        return "figura"
    if all(ln.lstrip().startswith("|") for ln in texto.split("\n") if ln.strip()):
        return "tabela"
    return "texto"


def _texto_simples(texto):
    return normalizar(_DESTINO.sub("]", _COMENTARIO.sub("", texto)))


class _Pagina:
    """As linhas posicionadas de uma página, com um índice pelo texto de cada uma para o encaixe."""

    def __init__(self, linhas, fora=""):
        self.linhas = linhas
        self.fora = fora  # o texto da página sem caixa confiável (girado, sem largura)
        self.por_texto = {}
        for k, (texto, *_) in enumerate(linhas):
            self.por_texto.setdefault(texto, []).append(k)
        self.comprimentos = sorted({len(texto) for texto in self.por_texto})
        self.donos = {}  # linha → o bloco cuja caixa saiu dela

    def caixa(self, alvo, orcamento):
        """A caixa [l, b, r, t] das linhas que formam `alvo` por inteiro, uma depois da outra, e as linhas, ou None.
        Uma linha repetida na página ("período do ano anterior") dá mais de um jeito de formar o texto: vale o que salta
        menos de uma linha para a seguinte, se ele salta pelo menos SALTO_FOLGA a menos que qualquer outro; senão, None.
        O texto que também está no que não tem caixa confiável fica sem caixa. `orcamento`: [consultas que ainda cabem
        no documento], descontadas aqui; sem ele, None."""
        if not alvo or not self.linhas or alvo in self.fora:
            return None
        melhores, passos, usadas, caminho = [], [0], set(), []  # melhores: os dois menores custos, com as linhas

        def limite():
            if len(melhores) > 1:
                return min(melhores[1][0], melhores[0][0] + SALTO_FOLGA)
            return melhores[0][0] + SALTO_FOLGA if melhores else math.inf

        def encaixe(pos, anterior, custo):
            passos[0] += 1
            if passos[0] > PASSOS_MAX or orcamento[0] <= 0 or custo >= limite():
                return  # o caminho já não muda a escolha: nem o melhor nem um segundo perto dele
            if pos == len(alvo):
                melhores.append((custo, list(caminho)))
                melhores.sort(key=lambda m: m[0])
                del melhores[2:]
                return
            proximas, resta = [], len(alvo) - pos
            for n in self.comprimentos:  # a linha que começa aqui tem um destes tamanhos: uma consulta por tamanho
                if n > resta or orcamento[0] <= 0:
                    break
                orcamento[0] -= 1 + n // 64  # o recorte do alvo custa o tamanho dele
                proximas += [k for k in self.por_texto.get(alvo[pos : pos + n], ()) if k not in usadas]
            orcamento[0] -= len(proximas)
            if anterior is not None and anterior + 1 in proximas:
                proximas = [anterior + 1]  # a linha seguinte do extrator continua o texto: o caminho certo
            elif len(proximas) > CANDIDATAS_MAX:
                passos[0] = PASSOS_MAX + 1
                return
            for salto, k in sorted((self._salto(anterior, k), k) for k in proximas):  # o mais perto primeiro
                usadas.add(k)
                caminho.append(k)
                encaixe(pos + len(self.linhas[k][0]), k, custo + salto)
                caminho.pop()
                usadas.discard(k)

        encaixe(0, None, 0.0)
        if passos[0] > PASSOS_MAX or orcamento[0] <= 0 or not melhores:
            return None
        if len(melhores) > 1 and melhores[1][0] < melhores[0][0] + SALTO_FOLGA:
            return None  # dois jeitos parecidos: o texto se repete e não há como saber qual é
        caixas = [self.linhas[k][1:] for k in melhores[0][1]]
        return [min(c[0] for c in caixas), min(c[1] for c in caixas), max(c[2] for c in caixas),
                max(c[3] for c in caixas)], melhores[0][1]  # fmt: skip

    def _salto(self, a, b):
        """Quanto o texto anda na página da linha `a` para a `b`: nada se é a próxima do extrator (ou a primeira);
        senão, o vão entre o pé de uma e o alto da outra mais o deslocamento da margem."""
        if a is None or b == a + 1:
            return 0.0
        _, la, ba, _, _ = self.linhas[a]
        _, lb, _, _, tb = self.linhas[b]
        return abs(ba - tb) + abs(la - lb)


def _estado(texto, modo):
    if not texto.strip():
        return "nao_lida"
    if "[ilegível]" in texto or "[illegible]" in texto:
        return "ilegivel"
    if "≈" in texto and modo != "formula":  # na fórmula, ≈ é o símbolo, não estimativa
        return "estimado"
    return "lida"


def _colunas_da_tabela(texto, linhas, usadas, largura):
    """Cabeçalho literal e posição de cada coluna na folha. Exige uma linha de
    cabeçalho com uma caixa por célula, sem mesclas nem coluna vazia."""
    cabecalho, _, resto = texto.partition("\n")
    separador, _, dados = resto.partition("\n")
    if not dados or not re.fullmatch(r"\|(?: --- \|){2,}", separador):
        return None
    nomes = tuple(c.strip() for c in cabecalho[1:-1].split("|"))
    if len(nomes) >= len(usadas) or len(nomes) != separador.count("---") or not any(c.isalpha() for c in cabecalho):
        return None
    caixas = [linhas[k] for k in usadas[: len(nomes)]]
    if any(not nome or normalizar(nome) != cx[0] for nome, cx in zip(nomes, caixas, strict=True)):
        return None
    if any(a[3] > b[1] or abs(a[2] - b[2]) > 3 for a, b in pairwise(caixas)):
        return None  # caixas que se cruzam ou linhas de base diferentes
    if any(ln.count("|") != len(nomes) + 1 for ln in dados.splitlines()):
        return None
    return nomes, [cx[1] / largura for cx in caixas]


def _tabelas_continuadas(md, blocos, colunas):
    """Associa blocos na quebra de página, sem mexer nos cabeçalhos, trechos ou caixas.
    Só o cabeçalho/rodapé já movido aos metadados pode ficar entre as duas partes."""
    grupos = []
    for a, b in pairwise(bloco for bloco in blocos if bloco["trecho"] is not None):
        ca, cb = colunas.get(a["trecho"][0]), colunas.get(b["trecho"][0])
        if not ca or not cb or ca[0] != cb[0] or b["pagina"] != a["pagina"] + 1:
            continue
        if not a["caixa"] or not b["caixa"] or a["caixa"][3] < 1 - BORDA_TABELA or b["caixa"][1] > BORDA_TABELA:
            continue
        if any(abs(x - y) > FOLGA_COLUNA for x, y in zip(ca[1], cb[1], strict=True)):
            continue
        texto = md[slice(*a["trecho"])]
        if texto == md[slice(*b["trecho"])] or re.match(r"\|[ *]*total\b", texto.rpartition("\n")[2], re.I):
            continue  # mesma tabela repetida ou fechamento explícito
        if not grupos or grupos[-1]["blocos"][-1] != a["ordem"]:
            grupos.append({"blocos": [a["ordem"]], "paginas": [a["pagina"]]})
        grupos[-1]["blocos"].append(b["ordem"])
        grupos[-1]["paginas"].append(b["pagina"])
    return grupos


def blocos(md, plano, lidos, leituras, bordas=None, estrutura=None, extras=None) -> tuple[list[dict], bool, bool]:
    """Os blocos do Markdown final, se a lista parou em BLOCOS_MAX e se um teto deixou caixas de fora. `leituras`: onde
    entrou cada leitura da IA ({tarefa, inicio, fim}, da montagem); `lidos`: o texto de cada tarefa; `bordas`: {índice
    da página: linhas do cabeçalho ou rodapé corrido que saíram dela} (vão para os metadados, e o bloco delas fica sem
    trecho); `estrutura`: a do resultado, com onde começa cada página ou slide e as abas; `extras`: onde começa cada
    extra do Office e as anotações da planilha, depois do texto das abas e dos slides (o bloco deles é do slide ou da
    aba que o próprio extra diz, ou de nenhum)."""
    estrutura = estrutura or {}
    pdf = plano["tipo"] == "pdf"
    iguais = plano.get("iguais", {})
    posicoes = {p["id"]: p for p in plano.get("posicoes", [])}
    detalhes = {t["id"] for t in plano.get("tarefas_originais", []) if t.get("detalhe")}
    paginas = {p["i"]: p for p in plano.get("paginas", [])} if pdf else {}
    # onde começa cada página ou slide, pelas marcas que `estrutura.secoes` reconhece: o texto do documento que imita
    # uma não conta. A linha da âncora do slide, logo depois da marca, também é do Lince
    if pdf:
        marcas = [(m["inicio"], m["pagina"]) for m in estrutura.get("inicio_das_paginas", [])]
    else:
        marcas = [(m["inicio"], m["slide"]) for m in estrutura.get("inicio_dos_slides", [])]
    linhas_lince = {inicio for inicio, _ in marcas}
    for inicio, n in marcas:
        ancora = md.find("\n", inicio) + 2
        if not pdf and ancora > 1 and md.startswith(f'<a id="slide-{n}"></a>\n', ancora):
            linhas_lince.add(ancora)
    abas = _abas(md, estrutura.get("abas", ())) if not pdf else []
    vistas, orcamento, colunas = {}, [TRABALHO_MAX], {}
    caixas_cortadas = any(p.get("linhas_cortadas") for p in paginas.values())

    donos = _donos_dos_extras(plano, extras, abas, {n for _, n in marcas} if not pdf else set())

    def lugar(pos):
        """{pagina} ou {slide} ou {aba} do texto na posição `pos`."""
        if donos and pos >= donos[0][0]:
            return next(dono for inicio, dono in reversed(donos) if inicio <= pos)
        n = next((n for inicio, n in reversed(marcas) if inicio <= pos), None)
        out = {}
        if n is not None:
            out["pagina" if pdf else "slide"] = n
        if nome := next((nome for inicio, nome in reversed(abas) if inicio <= pos), None):
            out["aba"] = nome
        return out

    def pagina_de(n):
        if n not in vistas and (p := paginas.get(n - 1)):
            vistas[n] = (_Pagina(p.get("linhas", []), p.get("fora", "")), p)
        return vistas.get(n)

    def caixa_nativa(n, texto, bloco):
        """A caixa do texto nativo no `bloco`. A linha que já deu a caixa de outro bloco prova que o texto se repete:
        nenhum dos dois fica com ela."""
        bloco["caixa"] = None
        if (pg := pagina_de(n)) is None or "tamanho" not in pg[1]:
            return
        achado = pg[0].caixa(_texto_simples(texto), orcamento)
        if achado is None:
            return
        caixa, usadas = achado
        outros = [pg[0].donos[k] for k in usadas if k in pg[0].donos]
        for k in usadas:
            pg[0].donos.setdefault(k, bloco)
        if outros:
            for outro in outros:
                outro["caixa"] = None
            return
        bloco["caixa"] = normalizada(caixa, *pg[1]["tamanho"], pg[1].get("rotacao", 0))
        if bloco["tipo"] == "tabela" and not pg[1].get("rotacao"):
            colunas[bloco["trecho"][0]] = _colunas_da_tabela(texto, pg[0].linhas, usadas, pg[1]["tamanho"][0])

    saida, corte = [], 0
    for leitura in sorted(leituras, key=lambda x: x["inicio"]) + [{"inicio": len(md), "fim": len(md)}]:
        for a, b in _paragrafos(md, corte, leitura["inicio"], linhas_lince):
            texto = md[a:b]
            if texto in _ROTULOS:
                continue
            onde = lugar(a)
            bloco = {"tipo": _tipo_nativo(texto), **onde, "trecho": [a, b], "origem": "nativo", "estado": "lida"}
            if pdf:
                bloco["caixa"] = None
                if "pagina" in onde:
                    caixa_nativa(onde["pagina"], texto, bloco)
            saida.append(bloco)
        corte = max(corte, leitura["fim"])
        if "tarefa" not in leitura:
            break
        tid = leitura["tarefa"]
        p = posicoes.get(tid, {})
        modo = p.get("modo", "imagem")
        leitor = iguais.get(tid, tid)
        bloco = {
            "tipo": "figura" if tid in detalhes else _MODOS.get(modo, "imagem"),
            **lugar(leitura["inicio"]),
            "trecho": [leitura["inicio"], leitura["fim"]],
            "origem": "visao",
            "estado": _estado(str(lidos.get(leitor, "")), modo),
            "tarefa": tid,
        }
        if pdf:
            pg = paginas.get(p.get("pagina"), {})
            if isinstance(p.get("pagina"), int):
                bloco["pagina"] = p["pagina"] + 1
            if p.get("caixa") and "tamanho" in pg:
                bloco["caixa"] = normalizada(p["caixa"], *pg["tamanho"], pg.get("rotacao", 0))
            else:
                bloco["caixa"] = [0.0, 0.0, 1.0, 1.0] if modo == "pagina" else None
        saida.append(bloco)
    saida = _com_bordas(saida, bordas or {}, caixa_nativa)
    for ordem, bloco in enumerate(saida[:BLOCOS_MAX], start=1):
        bloco["ordem"] = ordem
    if colunas and (grupos := _tabelas_continuadas(md, saida[:BLOCOS_MAX], colunas)):
        estrutura["tabelas_continuadas"] = grupos
    return saida[:BLOCOS_MAX], len(saida) > BLOCOS_MAX, caixas_cortadas or orcamento[0] <= 0


def _com_bordas(saida, bordas, caixa_nativa):
    """O cabeçalho e o rodapé corridos que saíram do texto, no começo ou no fim da página deles (pela caixa), sem
    trecho: o texto deles está nos metadados."""
    if not bordas:
        return saida
    por_pagina = {}
    for i, linhas in bordas.items():
        for texto in linhas:
            bloco = {"tipo": "texto", "pagina": i + 1, "trecho": None, "origem": "nativo", "estado": "lida"}
            caixa_nativa(i + 1, texto, bloco)
            topo = bloco["caixa"] is not None and bloco["caixa"][1] < 0.5
            por_pagina.setdefault(i + 1, ([], []))[0 if topo else 1].append(bloco)
    resultado, k = [], 0
    for n in sorted(set(por_pagina) | {b.get("pagina") for b in saida if b.get("pagina")}):
        da_pagina = []
        while k < len(saida) and saida[k].get("pagina", n) <= n:
            da_pagina.append(saida[k])
            k += 1
        topo, pe = por_pagina.get(n, ([], []))
        resultado += topo + da_pagina + pe
    return resultado + saida[k:]


def _donos_dos_extras(plano, extras, abas, slides) -> list[tuple[int, dict]]:
    """(início, {slide} ou {aba} ou {}) de cada extra do Office e das anotações da planilha, pelo que o próprio texto
    dele diz ("Aba Norte", "**Texto de forma (aba Norte):**", "**Diagrama do slide 3:**"); as anotações e o extra que
    não diz são de nenhum. Sem as posições de todos eles, todos ficam sem dono a partir do primeiro."""
    if not extras:
        return []
    textos = list(plano.get("extras", [])) + ([""] if plano.get("anotacoes_planilha") else [])
    if len(textos) != len(extras):
        return [(min(extras), {})]
    nomes, saida = {nome for _, nome in abas}, []
    for inicio, texto in zip(extras, textos, strict=True):
        dono = {}
        if m := re.match(r"\*\*Diagrama do slide (\d+):\*\*", texto):
            dono = {"slide": int(m[1])} if int(m[1]) in slides else {}
        elif m := re.match(r"\*\*Texto de forma \(aba (.+?)\):\*\*\n|Aba (.+?)(?:\n| — )", texto):
            dono = {"aba": nome} if (nome := m[1] or m[2]) in nomes else {}
        saida.append((inicio, dono))
    return saida


def _abas(md, abas) -> list[tuple[int, str]]:
    """Onde começa cada aba da planilha no Markdown: o título `## nome` que a leitura escreve antes de cada aba
    visível quando há mais de uma, na ordem das abas (a aba vazia não tem título e fica de fora)."""
    nomes = [a["nome"] for a in abas if not a.get("oculta")]
    if len(nomes) < 2:
        return []
    saida, k = [], 0
    for m in re.finditer(r"(?m)^## (.+)$", md):
        seguinte = next((j for j in range(k, len(nomes)) if m.group(1).strip() == nomes[j].strip()), None)
        if seguinte is not None:
            saida.append((m.start(), nomes[seguinte]))
            k = seguinte + 1
    return saida
