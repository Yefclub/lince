"""Sinal de volume de texto para scans sem camada textual confiável."""

import math
import re
from itertools import groupby
from statistics import median

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .texto import lixo

_LADO_MAX = 960  # a projeção não precisa dos pixels da imagem enviada à visão
_TRACOS = re.compile(rb"\xff+")
_MARCAS = re.compile(r"<!--[^<>]*-->|<[^<>]{1,256}>")


def limiar_de_texto(imagem):
    """Estima um limiar conservador de caracteres para indício de transcrição parcial.

    O contraste local elimina sombras do papel. Filetes longos e linhas soltas não
    contam. O sinal exige várias linhas de altura parecida, separadas por vales de
    tinta. Serve para achar déficits grandes, sem reconhecer palavras ou atestar
    a cobertura de um trecho específico dentro da imagem.
    """
    fator = min(1, _LADO_MAX / max(imagem.size))
    w, h = (max(1, round(n * fator)) for n in imagem.size)
    if min(w, h) < 80:
        return 0
    cinza = imagem.resize((w, h), Image.Resampling.BILINEAR, reducing_gap=2).convert("L")
    contraste = ImageChops.subtract(cinza.filter(ImageFilter.BoxBlur(7)), cinza)
    tinta = contraste.point([0] * 27 + [255] * (256 - 27)).tobytes()
    margem = w // 50
    max_traco = max(4, w // 50)
    contagem = [
        sum(len(m.group()) <= max_traco for m in _TRACOS.finditer(tinta[y * w + margem : (y + 1) * w - margem]))
        for y in range(h)
    ]
    # Soma sobre três fileiras para não tomar a abertura de um glifo por uma
    # separação entre linhas. Múltiplos vales acomodam papel pautado e manchado.
    projecao = [a + b + c for a, b, c in zip(contagem, contagem[1:], contagem[2:], strict=False)]
    picos = max(_picos_de_linhas(projecao, piso) for piso in (15, 27, 45))
    # Um caractere pode cruzar a mesma fileira mais de uma vez. Exigir apenas
    # metade dos picos dá margem para pontuação, diagramação e ruído do scan.
    return picos // 6 if picos >= 720 else 0


def _picos_de_linhas(projecao, piso):
    linhas = []
    for acima, parte in groupby(projecao, key=lambda n: n >= piso):
        if not acima:
            continue
        faixa = list(parte)
        pico = max(faixa)
        if 3 <= len(faixa) <= len(projecao) // 12 and pico >= max(36, 2 * piso):
            linhas.append((len(faixa), pico))
    if len(linhas) < 8:
        return 0
    altura = median(h for h, _ in linhas)
    # Faixas muito altas podem ser ornamentos, marcas ou grupos de linhas
    # colados pela projeção. Contá-las superestima o volume de texto.
    regulares = [pico for h, pico in linhas if altura / 2 <= h <= 1.5 * altura]
    return sum(regulares) if len(regulares) >= 8 else 0


def parece_parcial(resposta, limiar):
    """Markdown e tags do formato de saída não aumentam a contagem do texto."""
    if not limiar or not resposta.strip():
        return False
    texto = _MARCAS.sub(" ", resposta)
    return sum(letra.isalnum() for letra in texto) < limiar


def texto_digital_fora_do_raster(imagem, itens, objetos_texto, rasters, w, h, rotacao, tique):
    """Devolve o texto conferido fora da união dos rasters, em ordem de exibição."""
    # A busca de objetos pelas posições é para rótulos esparsos de página mista.
    if not rasters or not 1 <= len(objetos_texto) <= 128:
        return []

    orientacao = rotacao % 360 // 90
    altura = w if orientacao % 2 else h
    digital = []

    def y_exibido(x, y):
        return (h - y, x, y, w - x)[orientacao] / altura

    for item in itens:
        tique()
        if item.render_mode != 0 or item.text.startswith("[Image:") or lixo(item.text) > 0.02:
            continue
        # O inspetor dá a altura da fonte, a PDFium dá a caixa efetiva. Um rodapé
        # junto do raster pode estar inteiramente fora dele mesmo assim.
        folga = max(1, 0.2 * item.height)
        objetos = [
            ((l, b, r, t), cor)
            for (l, b, r, t), cor in objetos_texto
            if abs(l - item.x) <= folga
            and abs(r - item.x - item.width) <= folga
            and b <= item.y + folga
            and t >= item.y
            and (item.fill_color is None or cor == item.fill_color)
        ]
        if len(objetos) != 1:
            continue
        (l, b, r, t), (vermelho, verde, azul) = objetos[0]
        if not (0 <= l < r <= w and 0 <= b < t <= h):
            continue
        # A caixa conjunta dos rasters também cobre vãos e margens em que o
        # PDF pode ter texto independente, como a assinatura entre dois scans.
        if any(max(l, il) < min(r, ir) and max(b, ib) < min(t, it) for il, ib, ir, it in rasters):
            continue
        # Confirma diferença de tinta na caixa. Um objeto declarado como pintado
        # também pode estar transparente, sob outro objeto ou sem contraste.
        box = (
            int(l * imagem.width / w),
            int((h - t) * imagem.height / h),
            round(r * imagem.width / w),
            round((h - b) * imagem.height / h),
        )
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        hist = imagem.crop(box).convert("L").histogram()
        fundo_local = max(range(256), key=hist.__getitem__)
        cor = (299 * vermelho + 587 * verde + 114 * azul) // 1000
        if abs(fundo_local - cor) >= 30 and sum(hist[max(0, cor - 20) : cor + 21]) >= 3:
            x, y = (l + r) / 2, (b + t) / 2
            horizontal = (x, y, w - x, h - y)[orientacao]
            inicio, fim = sorted((y_exibido(l, b), y_exibido(r, t)))
            digital.append((inicio, horizontal, fim, item.text.strip()))
    return [(inicio, fim, texto) for inicio, _, fim, texto in sorted(digital)]


DETALHE_CELULA = 32  # px da imagem ampliada por célula da grade de tinta (~8 pt na escala 4)
DETALHE_TINTA = 12  # média da célula (0–255) com ~5% de pixels escuros (na imagem reduzida): a célula tem traço
DETALHES_MAX = 3  # recortes ampliados por página escaneada
DETALHE_CELULAS_MIN = 8  # células com traço num pedaço de figura
DETALHE_AREA_MAX = 0.6  # fração da página: acima disso, ampliar não mostra nada que a página inteira não mostre


def figuras_do_scan(imagem, textos, tique):
    """As áreas de traço de uma página escaneada que não são texto do OCR (diagrama, gráfico, foto): a tinta fora das
    caixas de texto, em células, juntada por vizinhança. `textos`: caixas (l, t, r, b) em pixels da imagem. Devolve
    até DETALHES_MAX caixas, da maior para a menor."""
    from collections import deque

    w, h = imagem.size
    gw, gh = -(-w // DETALHE_CELULA), -(-h // DETALHE_CELULA)
    # a média de 4 × 4 pixels apaga a franja dos glifos que a caixa do OCR não cobre; o traço da figura fica
    reduzida = imagem.convert("L").resize((max(1, w // 4), max(1, h // 4)), Image.Resampling.BICUBIC)
    escura = reduzida.point([255] * 128 + [0] * 128)
    grade = escura.resize((gw, gh), Image.Resampling.BOX).load()
    texto = set()
    for l, t, r, b in textos:
        tique()
        for cy in range(max(0, int(t) // DETALHE_CELULA), min(gh, int(b) // DETALHE_CELULA + 1)):
            texto.update(
                (cx, cy) for cx in range(max(0, int(l) // DETALHE_CELULA), min(gw, int(r) // DETALHE_CELULA + 1))
            )
    cheias = {(x, y) for y in range(gh) for x in range(gw) if grade[x, y] >= DETALHE_TINTA and (x, y) not in texto}
    caixas = []
    while cheias:
        tique()
        inicio = cheias.pop()
        fila, grupo = deque([inicio]), [inicio]
        while fila:
            cx, cy = fila.popleft()
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    if (vizinha := (cx + dx, cy + dy)) in cheias:
                        cheias.remove(vizinha)
                        fila.append(vizinha)
                        grupo.append(vizinha)
        if len(grupo) >= DETALHE_CELULAS_MIN:  # o farelo da legenda não serve de ponte entre duas figuras
            xs, ys = [c[0] for c in grupo], [c[1] for c in grupo]
            caixas.append([len(grupo), min(xs), min(ys), max(xs) + 1, max(ys) + 1])
    # os pedaços de uma figura que os rótulos do OCR separaram: as caixas a até 4 células uma da outra se juntam
    juntou = True
    while juntou:
        juntou = False
        for a, b in ((a, b) for k, a in enumerate(caixas) for b in caixas[k + 1 :]):
            tique()
            if a[1] - 4 < b[3] and b[1] - 4 < a[3] and a[2] - 4 < b[4] and b[2] - 4 < a[4]:
                a[:] = [a[0] + b[0], min(a[1], b[1]), min(a[2], b[2]), max(a[3], b[3]), max(a[4], b[4])]
                caixas.remove(b)
                juntou = True
                break
    figuras = []
    for _, *caixa in sorted(caixas, reverse=True):
        caixa = [x * DETALHE_CELULA for x in caixa]
        if (
            len(figuras) < DETALHES_MAX
            and caixa[2] - caixa[0] >= 0.12 * w
            and caixa[3] - caixa[1] >= 0.06 * h
            and (caixa[2] - caixa[0]) * (caixa[3] - caixa[1]) <= DETALHE_AREA_MAX * w * h
            and _tem_traco(imagem, caixa)
            and _desenho_alem_das_reguas(imagem, caixa, textos, tique)
        ):
            figuras.append(caixa)
    return [[l, t, min(w, r), min(h, b)] for l, t, r, b in figuras]


DETALHE_ALCANCE = 32  # pt em volta da figura: a escala, o título do eixo e a legenda dela (o alcance dos rótulos da
# figura vetorial em pdf_figuras)
DETALHE_PROSA_LARGURA = 0.5  # da largura da figura: a linha perto dela com essa largura e frase é prosa, não rótulo
DETALHE_CABECALHO = 0.08  # da altura da página: a linha acima da figura nessa faixa é o cabeçalho corrido, não rótulo
_LEGENDA = re.compile(r"^(?:fig(?:ure|ura)?|gráfico|chart)\.?\s*[-–—]?\s*\d", re.I)
_MINUSCULA = re.compile(r"(?<!\w)[a-zß-ÿ]{3,}(?!\w)")


def _linhas_do_ocr(textos, tique):
    """As caixas do OCR na mesma altura e a até quatro alturas de letra uma da outra viram uma linha, [l, t, r, b,
    texto]: a palavra do texto datilografado fica a mais de uma altura da vizinha, os números de um eixo ficam longe."""
    por_centro = sorted(textos, key=lambda c: c[1] + c[3])
    linhas, k = [], 0
    while k < len(por_centro):
        tique()
        _, t, _, b, _ = por_centro[k]
        fim = k + 1
        while fim < len(por_centro) and por_centro[fim][1] + por_centro[fim][3] - (t + b) <= b - t:
            fim += 1
        linha = None
        for l, t, r, b, texto in sorted(por_centro[k:fim]):
            if linha and l - linha[2] <= 4 * max(b - t, linha[3] - linha[1]):
                linha[1:] = [min(t, linha[1]), max(r, linha[2]), max(b, linha[3]), f"{linha[4]} {texto}".strip()]
            else:
                linha = [l, t, r, b, texto]
                linhas.append(linha)
        k = fim
    return linhas


def com_rotulos(figura, textos, tamanho, escala, tique):
    """A caixa da figura de um scan com o texto dela, que a grade de tinta deixa de fora: a linha que a caixa corta,
    os rótulos em volta (os números e o título dos eixos, a escala, a legenda ao lado) e a legenda "Figura N" logo
    abaixo, com as linhas que a continuam. Ficam de fora a prosa em volta (a linha larga com frase, de três palavras
    minúsculas ou mais, e a linha curta que fecha o parágrafo dela) e o cabeçalho corrido; os meses de um eixo e o
    título em maiúsculas são rótulo. Se com o texto a caixa passa de DETALHE_AREA_MAX da página (o mapa que ocupa a
    página, a capa), fica a caixa da tinta. `textos`: caixas (l, t, r, b, texto) em pixels; `tamanho`: (largura,
    altura) da página em pixels; `escala`: pixels por ponto."""
    linhas = _linhas_do_ocr(textos, tique)
    alcance = DETALHE_ALCANCE * escala
    prosa = DETALHE_PROSA_LARGURA * (figura[2] - figura[0])
    caixa = list(figura)

    def distancia(linha):
        return max(linha[0] - caixa[2], caixa[0] - linha[2], linha[1] - caixa[3], caixa[1] - linha[3], 0)

    # a prosa e a linha curta que fecha o parágrafo dela, na mesma margem e logo abaixo de uma linha de prosa: a
    # última linha de prosa de cada margem (em passos da altura mediana das linhas) basta para achar a de cima
    de_prosa, por_topo = set(), sorted(linhas, key=lambda x: x[1])
    passo, ultima = max(1, median(x[3] - x[1] for x in linhas)) if linhas else 1, {}
    for linha in por_topo:
        tique()
        altura, margem = linha[3] - linha[1], round(linha[0] / passo)
        if not (linha[2] - linha[0] >= prosa and len(_MINUSCULA.findall(linha[4])) >= 3) and not any(
            (acima := ultima.get(m)) and abs(acima[0] - linha[0]) <= altura and 0 <= linha[1] - acima[3] <= altura
            for m in range(margem - 2, margem + 3)
        ):
            continue
        de_prosa.add(id(linha))
        ultima[margem] = linha

    def rotulo(linha):
        cabecalho = linha[3] <= min(figura[1], DETALHE_CABECALHO * tamanho[1])
        return id(linha) not in de_prosa and not cabecalho

    def junta(linha):
        # a caixa do OCR é a da fonte invisível, não a da letra no papel: a folga de uma altura cobre a diferença
        folga = linha[3] - linha[1]
        caixa[:] = [
            min(caixa[0], linha[0] - folga),
            min(caixa[1], linha[1] - folga / 2),
            max(caixa[2], linha[2] + folga),
            max(caixa[3], linha[3] + folga / 2),
        ]

    cortadas = [linha for linha in linhas if distancia(linha) == 0]
    for _ in range(2):  # o rótulo do rótulo: o título do eixo depois dos números dele
        for linha in cortadas + [x for x in linhas if rotulo(x) and distancia(x) <= alcance]:
            tique()
            junta(linha)
        cortadas = []
    # a legenda da figura é a mais perto dela, da metade de baixo para baixo; as linhas que a continuam vêm logo depois
    meio = (figura[1] + figura[3]) / 2
    legendas = [
        (distancia(x), k)
        for k, x in enumerate(por_topo)
        if x[1] >= meio and distancia(x) <= alcance and _LEGENDA.match(x[4])
    ]
    if legendas:
        k = min(legendas)[1]
        bloco = por_topo[k]
        junta(bloco)
        for linha in por_topo[k + 1 :]:
            tique()
            if linha[1] - bloco[3] > bloco[3] - bloco[1]:
                break
            if linha[1] > bloco[1] and linha[0] < bloco[2] and bloco[0] < linha[2] and not _LEGENDA.match(linha[4]):
                junta(linha)
                bloco = linha
    l, t, r, b = max(0, caixa[0]), max(0, caixa[1]), min(tamanho[0], caixa[2]), min(tamanho[1], caixa[3])
    if (r - l) * (b - t) > DETALHE_AREA_MAX * tamanho[0] * tamanho[1]:
        return figura
    return [round(l), round(t), round(r), round(b)]


REGUA_PASSO = 16  # px da imagem ampliada: comprimida neste passo, a linha pontilhada (ponto e espaço de até ~4 pt) vira
# um traço só, e a régua contínua também
REGUA_TINTA = 235  # média do passo abaixo disso: há tinta nele (um ponto de 2 px em 16 já escurece)
REGUA_LONGA = 4  # passos (~16 pt): a corrida reta de tinta, contínua ou pontilhada, que é régua
REGUA_GROSSA = 12  # px: a régua é mais fina que isso no outro sentido; a barra de um gráfico e a foto, não
DESENHO_CELULA = 8  # px: célula em que se mede a tinta que sobra
DESENHO_DENSA = 64  # média da célula (0–255) com 25% de tinta: traço de verdade, não farelo de letra ou de ponto
# Sobra desenho quando a tinta fora das réguas é ao menos DESENHO_PARTE_MIN da tinta fora do texto, em pelo menos
# DESENHO_TRACO_MIN células densas, ou quando as células densas cobrem DESENHO_AREA_MIN da área. Nos 75 candidatos do
# USGS (Yelm, 1951) e do NBS, as figuras ficam com 0,28 ou mais da tinta fora das réguas; as tabelas riscadas e os
# perfis pontilhados, com 0,15 ou menos, e com até 1,1% da área em células densas (o farelo das letras sem OCR).
DESENHO_TRACO_MIN, DESENHO_PARTE_MIN = 100, 0.2
DESENHO_AREA_MIN = 0.03


def _corridas(imagem, minimo):
    """Imagem do mesmo tamanho, 255 onde a tinta (0) está numa corrida de `minimo` px ou mais na linha, 0 no resto."""
    w, h = imagem.size
    larga = Image.new("L", (w + 1, h), 255)  # a coluna branca a mais separa as linhas: uma corrida não emenda na outra
    larga.paste(imagem)
    dados = larga.tobytes()
    saida = bytearray(len(dados))
    for m in re.finditer(rb"\x00+", dados):  # cada corrida inteira uma vez: "{minimo,}" voltaria atrás nas curtas
        if m.end() - m.start() >= minimo:
            saida[m.start() : m.end()] = b"\xff" * (m.end() - m.start())
    return Image.frombytes("L", larga.size, bytes(saida)).crop((0, 0, w, h))


def _reguas_horizontais(tinta):
    """255 onde há régua horizontal (contínua ou pontilhada, longa e fina) na imagem `tinta` (0 é tinta)."""
    w, h = tinta.size
    passos = -(-w // REGUA_PASSO)
    larga = Image.new("L", (passos * REGUA_PASSO, h), 255)
    larga.paste(tinta)
    comprimida = larga.resize((passos, h), Image.Resampling.BOX).point([0] * REGUA_TINTA + [255] * (256 - REGUA_TINTA))
    longas = _corridas(comprimida, REGUA_LONGA)
    grossas = _corridas(comprimida.transpose(Image.Transpose.TRANSPOSE), REGUA_GROSSA)
    reguas = ImageChops.subtract(longas, grossas.transpose(Image.Transpose.TRANSPOSE))
    return reguas.resize(larga.size, Image.Resampling.NEAREST).crop((0, 0, w, h))


def _desenho_alem_das_reguas(imagem, caixa, textos, tique):
    """A área tem desenho que não é só texto e régua: tirados o texto do OCR e as linhas retas finas (horizontais e
    verticais, contínuas ou pontilhadas), sobra traço denso (curva, diagonal, mancha de foto ou de mapa). A tabela
    riscada e o perfil de poço com linhas pontilhadas, que a leitura da página já traz inteiros, não valem um recorte
    ampliado lido de novo."""
    l, t, r, b = caixa
    tinta = imagem.crop(caixa).convert("L").point([0] * 160 + [255] * 96)  # 0 é tinta
    desenho = ImageDraw.Draw(tinta)
    for tl, tt, tr, tb in textos:
        if tl < r and tr > l and tt < b and tb > t:
            folga = 0.2 * (tb - tt)  # a franja dos glifos que a caixa do OCR não cobre
            desenho.rectangle((tl - l - folga, tt - t - folga, tr - l + folga, tb - t + folga), fill=255)
    tique()
    reguas = ImageChops.lighter(
        _reguas_horizontais(tinta),
        _reguas_horizontais(tinta.transpose(Image.Transpose.TRANSPOSE)).transpose(Image.Transpose.TRANSPOSE),
    )
    tique()
    escura = ImageChops.invert(tinta)  # 255 é tinta
    sobra = ImageChops.subtract(escura, reguas)
    w, h = sobra.size
    celulas = sobra.resize((max(1, w // DESENHO_CELULA), max(1, h // DESENHO_CELULA)), Image.Resampling.BOX)
    densas = sum(celulas.histogram()[DESENHO_DENSA:])
    if densas >= DESENHO_AREA_MIN * celulas.width * celulas.height:
        return True
    return densas >= DESENHO_TRACO_MIN and sobra.histogram()[255] >= DESENHO_PARTE_MIN * escura.histogram()[255]


TRACO_MIN = 0.15  # fração do lado da figura: o traço contínuo mais longo de um eixo, curva, moldura ou foto


def _tem_traco(imagem, caixa):
    """Figura tem traço contínuo longo (eixo, moldura, curva, a mancha de uma foto); pontilhado de sumário e farelo
    de texto, só pedaços do tamanho de uma letra. Na resolução da imagem: reduzida, a linha fina some."""
    l, t, r, b = caixa
    recorte = imagem.crop((l, t, r, b)).convert("L").point([255] * 160 + [0] * 96)
    w, h = recorte.size
    if not w or not h:
        return False
    # a corrida pode emendar duas linhas
    linha, coluna = max(10, math.ceil(TRACO_MIN * w)), max(10, math.ceil(TRACO_MIN * h))

    def corrida(dados, minimo):  # cada corrida inteira uma vez: linear, sem voltar atrás nas curtas
        return any(m.end() - m.start() >= minimo for m in re.finditer(rb"\xff+", dados))

    return (linha <= w and corrida(recorte.tobytes(), linha)) or (
        coluna <= h and corrida(recorte.transpose(Image.Transpose.TRANSPOSE).tobytes(), coluna)
    )
