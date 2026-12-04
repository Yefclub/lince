"""Leiautes de boletim: fundos de seção que não são figura e colunas lado a lado lidas uma de cada vez."""

import io
import re

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from lince import FuncaoLeitor, Leitor

LATERAL = [
    ("Pessoas ocupadas", ["Estimada em cem mil", "pessoas no trimestre, com", "alta de dois por cento",
                          "sobre o mesmo período", "do ano anterior e sem", "variação significativa."]),
    ("Pessoas desocupadas", ["Estimada em dez mil", "pessoas no trimestre, com", "queda de cinco por cento",
                             "sobre o mesmo período", "do ano anterior e com", "variação significativa."]),
    ("Nível da ocupação", ["Estimado em cinquenta e", "oito por cento, com alta", "de três décimos sobre o",
                           "mesmo período do ano", "anterior e sem nenhuma", "variação significativa."]),
]  # fmt: skip
CORPO = [
    "A taxa de desocupação ficou em cinco vírgula seis por cento no trimestre encerrado em setembro,",
    "a menor da série histórica iniciada em dois mil e doze, com recuo em todas as grandes regiões do",
    "país e queda mais forte no Nordeste, onde o mercado de trabalho reagiu ao comércio e aos serviços.",
]


def _linhas(c, x, y, textos, tamanho=9, passo=11, fonte="Helvetica"):
    c.setFont(fonte, tamanho)
    for i, texto in enumerate(textos):
        c.drawString(x, y - i * passo, texto)


def _variante(tema):
    return [linha.replace("desocupação", tema).replace("Nordeste", "Sul").replace("série", "base") for linha in CORPO]


def _boletim(caminho):
    """Uma página de boletim: faixas de cabeçalho atrás do título, caixas de canto arredondado na coluna lateral, a
    moldura das seções do corpo e um gráfico de linha no meio dela."""
    c = canvas.Canvas(str(caminho), pagesize=(595, 842))
    # o cabeçalho: uma caixa de canto arredondado, uma faixa larga e uma tira, cada uma atrás de uma linha de texto
    for x, y, largura, altura, texto, tamanho in (
        (160, 763, 412, 58, "Boletim", 20),
        (445, 761, 127, 34, "Trabalho", 11),
        (25, 768, 547, 26, "Pesquisa trimestral do trabalho", 13),
        (160, 745, 410, 17, "Terceiro trimestre", 10),
    ):
        c.setFillColorRGB(0.3, 0.5, 0.8)
        c.roundRect(x, y, largura, altura, 8, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        _linhas(c, x + 12, y + altura / 2 - tamanho / 3, [texto], tamanho, fonte="Helvetica-Bold")
    c.setFillColorRGB(0.8, 0.9, 1)
    for k, (titulo, linhas) in enumerate(LATERAL):
        topo = 740 - 180 * k
        c.setFillColorRGB(0.8, 0.9, 1)
        c.roundRect(25, topo - 160, 155, 160, 12, stroke=0, fill=1)
        c.setFillColorRGB(0, 0, 0)
        _linhas(c, 32, topo - 20, [titulo], 12, fonte="Helvetica-Bold")
        _linhas(c, 32, topo - 44, linhas)
    c.setStrokeColorRGB(0.2, 0.6, 0.4)
    c.roundRect(160, 40, 412, 710, 14, stroke=1, fill=0)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 175, 720, ["Taxa de desocupação"], 14, fonte="Helvetica-Bold")
    _linhas(c, 175, 698, CORPO, 8)  # linhas de base próximas das da coluna lateral, sem coincidir
    c.setStrokeColorRGB(0.7, 0.7, 0.7)
    c.rect(180, 420, 370, 220)
    c.setStrokeColorRGB(0.2, 0.4, 0.8)
    pontos = [(200 + 25 * k, 600 - 9 * k - 12 * (k % 3)) for k in range(14)]
    c.lines([(*a, *b) for a, b in zip(pontos, pontos[1:], strict=False)])
    c.setFillColorRGB(0, 0, 0)
    for k, (x, y) in enumerate(pontos):
        _linhas(c, x - 6, y + 8, [f"{8.7 - 0.2 * k:.1f}".replace(".", ",")], 7)
        c.saveState()
        c.translate(x + 2, 426)
        c.rotate(90)
        _linhas(c, 0, 0, [f"{k % 4 + 1}º trimestre"], 6)
        c.restoreState()
    _linhas(c, 175, 380, ["Rendimento médio real"], 14, fonte="Helvetica-Bold")
    _linhas(c, 175, 358, _variante("renda"), 8)
    _linhas(c, 175, 302, _variante("informalidade"), 8)
    _linhas(c, 175, 242, _variante("subocupação"), 8)
    c.save()


def test_fundos_de_secao_nao_viram_figura_e_o_grafico_vira(tmp_path):
    """A moldura das seções e as caixas da coluna lateral envolvem prosa; as faixas do cabeçalho, uma linha cada.
    Nenhuma delas é figura: só o gráfico vai para a leitura visual, uma vez."""
    p = tmp_path / "boletim.pdf"
    _boletim(p)

    desenhos = [t.caixa for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert len(desenhos) == 1
    l, b, r, t = desenhos[0]
    assert l >= 160 and r <= 560 and b >= 400 and t <= 660  # o gráfico, não a página


def test_coluna_lateral_com_caixas_e_lida_caixa_por_caixa(tmp_path):
    """A coluna lateral estreita (um quarto da página) ao lado do corpo: o extrator emenda as linhas das duas na mesma
    altura; cada caixa sai inteira, e o parágrafo do corpo também."""
    p = tmp_path / "boletim.pdf"
    _boletim(p)

    md = Leitor().ler(p).markdown

    for _, linhas in LATERAL:
        assert " ".join(linhas) in md
    assert " ".join(CORPO) in md
    # o gráfico fica na seção dele, e não depois da linha da coluna lateral que está logo acima dele
    assert md.index(" ".join(CORPO)) < md.index("[figura") < md.index("Pessoas desocupadas")


def _avisos(caminho):
    """Uma imagem grande em cima e, embaixo, uma faixa com quatro avisos lado a lado, cada um começando pelo título em
    negrito na mesma linha do texto, como num folheto de parque."""
    avisos = [
        ("Mantenha distância.", ["Fique a cem", "metros dos ursos e dos lobos e a", "vinte e cinco dos outros animais",
                                 "da reserva em qualquer caso."]),
        ("Ande em grupo.", ["Em trilhas", "com pouca visibilidade faça barulho", "para não surpreender os animais",
                            "e leve sempre o spray de pimenta."]),
        ("Use os recuos.", ["Se vir um", "animal da estrada não pare na pista", "e siga até o próximo recuo antes",
                            "de descer do carro com cuidado."]),
        ("Dê passagem.", ["Mais de cem", "animais morrem atropelados todo ano", "nas estradas do parque e o limite",
                          "de velocidade aqui é bem baixo."]),
    ]  # fmt: skip
    c = canvas.Canvas(str(caminho), pagesize=(792, 1224))
    imagem = io.BytesIO()
    Image.effect_noise((400, 300), 40).convert("RGB").save(imagem, "PNG")
    c.drawImage(ImageReader(io.BytesIO(imagem.getvalue())), 20, 300, 750, 880)
    c.setFillColorRGB(0.8, 0.9, 1)
    c.rect(12, 40, 768, 150, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    for k, (titulo, linhas) in enumerate(avisos):
        x = 30 + 190 * k
        c.setFont("Helvetica-Bold", 10)
        c.drawString(x, 170, titulo)
        c.setFont("Helvetica", 10)
        c.drawString(x + c.stringWidth(titulo + " ", "Helvetica-Bold", 10), 170, linhas[0])
        _linhas(c, x, 157, linhas[1:], 10, 13)
    c.save()
    return [f"**{titulo}** {' '.join(linhas)}" for titulo, linhas in avisos]


def test_avisos_lado_a_lado_sao_lidos_um_de_cada_vez(tmp_path):
    p = tmp_path / "avisos.pdf"
    avisos = _avisos(p)

    md = Leitor().ler(p).markdown

    for aviso in avisos:
        assert aviso in md


def _grafico(c, x, y, titulo, quadro_interno=True):
    """Gráfico com fundo próprio (título, unidade, rótulos, fonte) e, dentro, o quadro da área de traçado."""
    c.setFillColorRGB(0.97, 0.97, 0.97)
    c.rect(x, y, 300, 170, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, x + 8, y + 155, [titulo, "milhões de barris"], 8)
    if quadro_interno:  # com rótulos dentro, como "previsão" e o nome das séries na área de traçado da EIA
        c.rect(x + 20, y + 30, 270, 100)
        _linhas(c, x + 200, y + 120, ["previsão", "estoque total de gasolina", "faixa mensal de 2019 a 2023"], 6, 30)
    pontos = [(x + 25 + 20 * k, y + 50 + 25 * ((k * 7) % 3)) for k in range(13)]
    c.lines([(*a, *b) for a, b in zip(pontos, pontos[1:], strict=False)])
    for k in range(0, 13, 3):
        _linhas(c, x + 22 + 20 * k, y + 18, [f"Jan {2019 + k // 3}"], 6)
    _linhas(c, x + 8, y + 6, ["Fonte dos dados: Administração de Informação de Energia, novembro de 2024"], 6)


def test_area_de_tracado_dentro_do_grafico_nao_vira_segunda_figura(tmp_path):
    """O quadro da área de traçado fica dentro do recorte do gráfico inteiro: uma tarefa só, com título e eixos."""
    p = tmp_path / "graficos.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    for k in range(3):
        _grafico(c, 160, 560 - 250 * k, f"Estoques de gasolina {k + 1}")
    c.save()

    desenhos = [t.caixa for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert len(desenhos) == 3
    for caixa in desenhos:
        assert caixa[2] - caixa[0] >= 280  # o gráfico inteiro, não a área de traçado


def test_quadro_de_figura_com_notas_longas_continua_figura(tmp_path):
    """O quadro com "Figura 10." no topo e notas de rodapé longas dentro é a figura, não moldura de página."""
    p = tmp_path / "figura.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    c.roundRect(54, 73, 505, 420, 6)
    _linhas(c, 64, 475, ["Figura 10.", "Variação do número de pessoas em pobreza depois de cada benefício"], 9)
    for k in range(12):
        c.setFillColorRGB(0.2, 0.3, 0.7)
        c.rect(300, 430 - 22 * k, 20 + 15 * k, 14, stroke=0, fill=1)
        c.setFillColorRGB(0, 0, 0)
        _linhas(c, 180, 433 - 22 * k, [f"Benefício {k + 1}"], 8)
    notas = [
        f"Nota {k + 1}: o benefício inclui a parcela restituível do crédito e as transferências do programa."
        for k in range(9)
    ]
    _linhas(c, 64, 160, notas, 7, 9)
    c.save()

    desenhos = [t.caixa for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert len(desenhos) == 1 and desenhos[0][3] >= 470


def test_figura_fica_depois_do_paragrafo_dela_mesmo_com_frase_repetida(tmp_path):
    """A frase que fecha o parágrafo acima da figura aparece também em outro parágrafo: as duas linhas acima dela
    acham o lugar certo."""
    p = tmp_path / "ancora.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    fim = "em relação ao trimestre anterior, não houve variação significativa."
    _linhas(
        c, 72, 720, ["O rendimento médio subiu quatro por cento sobre o mesmo período do ano anterior;", fim], 10, 13
    )
    _grafico(c, 150, 480, "Rendimento médio real", quadro_interno=False)
    _linhas(
        c, 72, 420, ["O emprego com carteira subiu dois por cento sobre o mesmo período do ano anterior;", fim], 10, 13
    )
    c.save()

    md = Leitor().ler(p).markdown

    assert md.index("O rendimento médio") < md.index("[figura") < md.index("O emprego com carteira")


def test_tabela_com_grade_e_prosa_nas_celulas_dentro_de_moldura_continua_lida(tmp_path):
    """A moldura de canto arredondado com muitas linhas de prosa seria fundo de layout; com os traços verticais de uma
    grade dentro, é uma tabela de texto, e a região dela continua indo para a leitura."""
    p = tmp_path / "tabela.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    c.roundRect(50, 300, 510, 330, 6)
    _linhas(c, 60, 610, ["DIFERENÇAS ENTRE AS MEDIDAS"], 10, fonte="Helvetica-Bold")
    for k in range(5):
        y = 580 - 55 * k
        _linhas(c, 60, y, [f"Critério {k + 1}"], 8)
        _linhas(
            c,
            160,
            y,
            [
                "Famílias com renda abaixo da linha oficial",
                "medida antes dos impostos e benefícios",
                "do ano anterior ao da coleta.",
            ],
            8,
            10,
        )
        _linhas(
            c,
            360,
            y,
            [
                "Unidades de recursos com os benefícios",
                "não monetários e as despesas com saúde",
                "e transporte descontadas da renda.",
            ],
            8,
            10,
        )
        c.line(50, y + 12, 560, y + 12)
    for x in (150, 350):
        c.line(x, 310, x, 592)
    c.save()

    regioes = [t for t in Leitor().preparar(p).tarefas if t.tipo in ("desenho", "tabela")]

    assert regioes and all(t.caixa[3] - t.caixa[1] >= 200 for t in regioes)


def _item(x, y, texto, largura=None, tamanho=9, girado=0):
    from types import SimpleNamespace

    return SimpleNamespace(
        x=x, y=y, width=largura or 4.5 * len(texto), height=tamanho, text=texto, font_size=tamanho, is_bold=False,
        rotation=girado, render_mode=0, mcid=None,
    )  # fmt: skip


def test_linhas_emendadas_entre_celulas_de_grade_nao_sao_colunas():
    from lince import pdf_colunas

    esquerda = ["famílias com renda abaixo da", "linha oficial antes dos impostos", "e dos benefícios do governo"]
    direita = ["unidades de recursos com os", "benefícios não monetários e as", "despesas com saúde e transporte"]
    itens = [_item(60, 700 - 12 * k, a, 180) for k, a in enumerate(esquerda)]
    itens += [_item(300, 700 - 12 * k, b, 180) for k, b in enumerate(direita)]
    itens += [_item(60, 500 - 12 * k, f"outra linha de prosa {k} da página toda") for k in range(12)]
    md = "\n\n".join(f"{a} {b}" for a, b in zip(esquerda, direita, strict=True))

    assert pdf_colunas.fundidas(md, itens, 612)
    assert not pdf_colunas.fundidas(md, itens, 612, [(290, 650, 291, 720)])  # o traço da grade entre elas


def test_remontagem_em_colunas_sem_coluna_aceita_deixa_o_extrator():
    """Uma tabela de valores curtos não é texto corrido: nenhuma coluna aceita, nada a corrigir, a saída do extrator
    (com a tabela que ele achou) fica."""
    from lince import pdf_colunas

    itens = [_item(60 + 120 * j, 700 - 12 * i, f"valor {i}{j}", 40) for i in range(8) for j in range(4)]
    md = "\n".join(" ".join(f"valor {i}{j}" for j in range(4)) for i in range(8))

    assert pdf_colunas.refazer_em_colunas(md, itens, 612, lambda: None) is None


def test_remontagem_de_duas_colunas_leva_o_rotulo_girado():
    """O rótulo girado do eixo de um gráfico entra na remontagem pela posição: fora dela, faltaria uma palavra."""
    from lince import pdf_colunas

    lado = [
        "texto corrido da coluna",
        "que continua na linha de",
        "baixo sem fechar a frase",
        "e segue mais um pouco",
        "até chegar no fim dela",
        "com mais umas palavras",
    ]
    itens = [_item(30, 700 - 12 * k, a, 110) for k, a in enumerate(lado)]
    itens += [_item(200, 700 - 12 * k, f"{a} do corpo", 300) for k, a in enumerate(lado)]
    itens.append(_item(400, 600, "trimestre", 9, girado=90))
    md = " ".join(f"{a} {a} do corpo" for a in lado) + " trimestre"

    novo = pdf_colunas.refazer(md, itens, 612, lambda: None)

    assert novo is not None and "trimestre" in novo
    assert " ".join(lado) in " ".join(novo.split())


def test_desenho_que_e_parte_de_uma_tabela_vai_com_ela():
    """O sombreado das colunas de previsão (um terço da tabela, dentro dela) vai na leitura da tabela; o desenho do
    tamanho da "tabela" é um gráfico com os rótulos alinhados, e continua figura."""
    from lince.pdf import parte_de_tabela

    tabela = [10, 290, 590, 780]

    assert parte_de_tabela([270, 420, 590, 755], [tabela])
    assert not parte_de_tabela([12, 292, 588, 778], [tabela])
    assert not parte_de_tabela([270, 100, 590, 300], [tabela])  # fora dela


def test_tabela_com_grade_nao_passa_pela_remontagem_em_colunas(tmp_path, monkeypatch):
    """A "tabela" de prosa com traços verticais de grade é tabela de verdade: sem prova de linhas emendadas, ela não
    é reordenada como colunas de texto."""
    import sys
    from pathlib import Path

    from lince import pdf

    sys.path.insert(0, str(Path(__file__).parent))
    from test_pdf_estrutura_nativa import _riscos

    chamadas = []
    monkeypatch.setattr(pdf, "refazer_em_colunas", lambda *a: chamadas.append(a))
    p = tmp_path / "riscos.pdf"
    _riscos(p, grade=True)

    Leitor().ler(p)

    assert chamadas == []


def test_legenda_em_caixa_sem_amostra_de_cor_fica_no_grafico(tmp_path):
    """A caixa da legenda dentro do gráfico tem só rótulos curtos (o nome de cada série): é parte do gráfico, não
    fundo de layout."""
    import math

    p = tmp_path / "legenda.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.line(60, 450, 60, 750)
    c.line(60, 450, 540, 450)
    for serie, cor in enumerate(((1, 0, 0), (0, 0, 1), (0, 0.5, 0))):
        c.setStrokeColorRGB(*cor)
        traco = c.beginPath()
        traco.moveTo(60, 500 + serie * 50)
        for k in range(1, 20):
            traco.lineTo(60 + k * 25, 500 + serie * 50 + 30 * math.sin(k / 2 + serie))
        c.drawPath(traco)
    c.setStrokeColorRGB(0, 0, 0)
    c.setFillColorRGB(0.96, 0.96, 0.96)
    c.roundRect(380, 640, 150, 90, 8, fill=1, stroke=1)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 395, 710, ["Série A observada", "Série B estimada", "Série C projetada"], 10, 20)
    _linhas(c, 50, 400, [" ".join(CORPO)[:90] for _ in range(12)], 9, 12)
    c.save()

    (caixa,) = [t.caixa for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert caixa[3] >= 725  # a legenda vai no recorte


def test_barras_com_o_rotulo_dentro_continuam_grafico(tmp_path):
    """Barras de mesma altura, cada uma com o nome e o valor dentro, são um gráfico, não faixas de cabeçalho."""
    p = tmp_path / "barras.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    setores = (("Agropecuária", 220), ("Indústria", 260), ("Construção", 180), ("Comércio", 340), ("Serviços", 420))
    for k, (nome, valor) in enumerate(setores):
        y = 650 - 30 * k
        c.setFillColorRGB(0, 0, 0.5)
        c.rect(80, y, valor, 20, fill=1, stroke=0)
        c.setFillColorRGB(1, 1, 1)
        _linhas(c, 85, y + 6, [f"{nome} {valor / 10:.1f}%"], 9, fonte="Helvetica-Bold")
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 50, 480, [" ".join(CORPO)[:90] for _ in range(10)], 9, 12)
    c.save()

    assert [t.tipo for t in Leitor().preparar(p).tarefas] == ["desenho"]


NOTAS = [
    "Os valores históricos aparecem sem sombra e as estimativas aparecem em cinza.",
    "Os totais podem não somar por causa do arredondamento de cada componente.",
    "As séries anteriores a dois mil e vinte foram revistas com a nova metodologia.",
]


def _caixa_de_texto(g, linhas):
    return [
        ((g[0] + 6, g[3] - 14 * (k + 1), g[2] - 6, g[3] - 14 * (k + 1) + 8), texto) for k, texto in enumerate(linhas)
    ]


def test_quadro_de_notas_da_tabela_nao_e_fundo_de_layout():
    """O quadro de notas colado na borda de baixo de uma tabela, ou começando pela marca "(a)", é da tabela: no
    recorte dela, as notas e a ligação com os rótulos das linhas. A caixa de texto de uma coluna lateral, empilhada em
    outra caixa de texto, é fundo de layout."""
    import pypdfium2.raw as c

    from lince.pdf_figuras import _fundo_de_layout

    caminho = c.FPDF_PAGEOBJ_PATH
    notas = [18, 278, 590, 336]
    borda = [18, 338, 590, 339]  # a linha de baixo da tabela, colada no quadro

    assert not _fundo_de_layout(notas, 0, [(caminho, notas), (caminho, borda)], _caixa_de_texto(notas, NOTAS))
    assert _fundo_de_layout(notas, 0, [(caminho, notas)], _caixa_de_texto(notas, NOTAS))
    com_marca = ["(a) " + texto for texto in NOTAS]
    assert not _fundo_de_layout(notas, 0, [(caminho, notas)], _caixa_de_texto(notas, com_marca))
    de_cima, de_baixo = [25, 407, 180, 583], [25, 229, 180, 405]
    objs = [(caminho, de_cima), (caminho, de_baixo)]
    textos = _caixa_de_texto(de_cima, NOTAS) + _caixa_de_texto(de_baixo, NOTAS)
    assert _fundo_de_layout(de_cima, 0, objs, textos)
    lista = ["1) " + texto for texto in NOTAS]  # o item de lista numerada não é marca de nota
    assert _fundo_de_layout(de_cima, 0, [(caminho, de_cima)], _caixa_de_texto(de_cima, lista))


def test_grafico_leva_o_titulo_da_secao_acima_da_prosa(tmp_path):
    """O título da seção fica fora do recorte (há um parágrafo entre ele e o gráfico) e vai na instrução da leitura;
    o gráfico logo abaixo de outro não herda o título de cima, e o cabeçalho corrido não é título."""
    p = tmp_path / "secao.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 770, ["Boletim trimestral do trabalho"], 14, fonte="Helvetica-Bold")
    _linhas(c, 160, 690, ["Taxa de desocupação"], 16, fonte="Helvetica-Bold")
    _linhas(c, 160, 670, CORPO, 8)
    _grafico(c, 160, 440, "", quadro_interno=False)
    _grafico(c, 160, 200, "Rendimento médio real", quadro_interno=False)
    c.save()

    desenhos = sorted((t for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"), key=lambda t: -t.caixa[3])

    assert len(desenhos) == 2
    assert "TÍTULO DA SEÇÃO acima do recorte, fora da imagem" in desenhos[0].instrucao
    assert "<<<\nTaxa de desocupação\n>>>" in desenhos[0].instrucao
    assert "TÍTULO DA SEÇÃO" not in desenhos[1].instrucao


def test_titulo_da_secao_vai_no_lote_com_o_numero_do_recorte(tmp_path):
    """No lote, o título acompanha o número do recorte dele, e só ele."""
    from lince.agrupamento import agrupar
    from lince.instrucoes import instrucao

    (tmp_path / "ia").mkdir()
    tarefas = []
    for k in range(3):
        Image.new("RGB", (300, 120), (40 * k, 90, 160)).save(tmp_path / "ia" / f"t{k}.png")
        tarefas.append(
            {"id": f"t{k}", "modo": "desenho", "ancora": ""} | ({"titulo": "Taxa de juros"} if k == 1 else {})
        )

    (lote,), _ = agrupar(tarefas, str(tmp_path))
    texto = instrucao(lote)

    assert "TÍTULO DA SEÇÃO acima do recorte 2, fora da imagem" in texto and "<<<\nTaxa de juros\n>>>" in texto
    assert texto.count("TÍTULO DA SEÇÃO") == 1


def test_nota_chamada_vai_no_lote_com_o_numero_do_recorte(tmp_path):
    """No lote, a nota de rodapé acompanha o número do recorte que a chama, e só ele."""
    from lince.agrupamento import agrupar
    from lince.instrucoes import instrucao

    (tmp_path / "ia").mkdir()
    tarefas = []
    for k in range(3):
        Image.new("RGB", (300, 120), (40 * k, 90, 160)).save(tmp_path / "ia" / f"t{k}.png")
        tarefas.append(
            {"id": f"t{k}", "modo": "desenho", "ancora": ""}
            | ({"notas": ["1) IPCA médio dos trimestres."]} if k == 2 else {})
        )

    (lote,), _ = agrupar(tarefas, str(tmp_path))
    texto = instrucao(lote)

    assert "NOTAS de rodapé que o recorte 3 chama" in texto and "<<<\n1) IPCA médio dos trimestres.\n>>>" in texto
    assert texto.count("NOTAS de rodapé") == 1


def test_figura_desempata_paragrafos_iguais_pelo_titulo_da_secao(tmp_path):
    """Três seções com o mesmo parágrafo, palavra por palavra: a figura da segunda fica na segunda."""
    p = tmp_path / "iguais.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    igual = ["Estimada em mil pessoas, não apresentou variação significativa em relação ao", "mesmo trimestre."]
    for k, (titulo, topo) in enumerate((("Ocupação", 740), ("Desocupação", 560), ("Rendimento", 180))):
        _linhas(c, 72, topo, [titulo], 16, fonte="Helvetica-Bold")
        _linhas(c, 72, topo - 20, igual, 10, 13)
        if k == 1:
            _grafico(c, 150, topo - 330, "Taxa trimestral", quadro_interno=False)
    c.save()

    md = Leitor().ler(p).markdown

    assert md.index("Desocupação") < md.index("[figura") < md.index("Rendimento")


def test_figura_fica_depois_do_ultimo_paragrafo_igual_da_propria_secao(tmp_path):
    """Dentro da seção da figura, dois parágrafos terminam igual: ela fica depois do último deles, que é o que está
    logo acima dela, e não entre os dois."""
    p = tmp_path / "mesma_secao.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    igual = ["Estimada em mil pessoas, não apresentou variação significativa em relação ao", "mesmo trimestre."]
    _linhas(c, 72, 740, ["Ocupação"], 16, fonte="Helvetica-Bold")
    _linhas(c, 72, 720, igual, 10, 13)
    _linhas(c, 72, 670, ["Desocupação"], 16, fonte="Helvetica-Bold")
    _linhas(c, 72, 650, igual, 10, 13)
    _linhas(c, 72, 600, igual, 10, 13)
    _grafico(c, 150, 380, "Taxa trimestral", quadro_interno=False)
    _linhas(c, 72, 300, ["Rendimento"], 16, fonte="Helvetica-Bold")
    c.save()

    md = Leitor().ler(p).markdown

    assert md.index("[figura") > md.rindex("mesmo trimestre.")


def test_titulo_curto_a_esquerda_desempata_pela_secao_igual_e_nao_pela_que_contem(tmp_path):
    """O título "Ocupação" está à esquerda do gráfico, sem cruzar a coluna dele, e a seção de antes se chama
    "Ocupação informal": a figura fica na seção cujo título é igual, não na primeira que contém as mesmas palavras."""
    p = tmp_path / "contem.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    igual = ["Estimada em mil pessoas, não apresentou variação significativa em relação ao", "mesmo trimestre."]
    for k, (titulo, topo) in enumerate((("Ocupação informal", 740), ("Ocupação", 560), ("Rendimento", 180))):
        _linhas(c, 72, topo, [titulo], 16, fonte="Helvetica-Bold")
        _linhas(c, 72, topo - 20, igual, 10, 13)
        if k == 1:
            _grafico(c, 220, topo - 330, "Taxa trimestral", quadro_interno=False)
    c.save()

    md = Leitor().ler(p).markdown

    secao = re.search(r"^\W*Ocupação\W*$", md, re.M).start()
    assert secao < md.index("[figura") < md.index("Rendimento")


def test_titulo_da_coluna_do_grafico_ganha_do_titulo_mais_perto_na_barra_lateral(tmp_path):
    """Na barra lateral, a última linha de um título de duas linhas fica um pouco mais perto do gráfico do que o título
    da seção dele, na coluna do gráfico: a figura fica na seção da coluna dela (boletim da PNAD Contínua)."""
    p = tmp_path / "lateral.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    igual = ["Estimada em mil pessoas, não apresentou variação significativa em relação ao", "mesmo trimestre."]
    for k, (titulo, topo) in enumerate((("Taxa de Desocupação", 560), ("Sem carteira assinada", 180))):
        _linhas(c, 220, topo, [titulo], 16, fonte="Helvetica-Bold")
        _linhas(c, 220, topo - 20, igual, 10, 13)
        if k == 0:
            _grafico(c, 220, topo - 260, "Taxa trimestral", quadro_interno=False)
    _linhas(c, 40, 572, ["População em Idade", "de Trabalhar"], 14, 16, fonte="Helvetica-Bold")  # 4 pt mais perto
    c.save()

    md = Leitor().ler(p).markdown

    assert md.index("Taxa de Desocupação") < md.index("[figura") < md.index("Sem carteira")


def _mapa_com_detalhes(caminho, rotulos):
    """Folheto de parque: o mapa grande (foto) no meio, estradas desenhadas por cima dele e, no topo, uma faixa de
    mapas de detalhe lado a lado, encostados, cada um com o título numa aba preta."""
    c = canvas.Canvas(str(caminho), pagesize=(792, 1224))
    imagem = io.BytesIO()
    Image.effect_noise((400, 300), 40).convert("RGB").save(imagem, "PNG")
    c.drawImage(ImageReader(io.BytesIO(imagem.getvalue())), 40, 200, 712, 750)
    c.setStrokeColorRGB(0.4, 0.4, 0.4)
    c.setLineWidth(3)
    c.lines([(60, 120, 400, 1000), (400, 1000, 700, 140)])  # estradas que saem do mapa
    for k, rotulo in enumerate(rotulos):
        x = 30 + 244 * k
        c.setLineWidth(1)
        # as ruas de cada painel vão até a borda dele, encostadas nas do vizinho
        c.lines([(x, 990, x + 120, 1080), (x + 120, 1080, x + 244, 1000), (x + 60, 985, x + 180, 1110)])
        c.circle(x + 120, 1050, 25)
        if rotulo:
            c.setFillColorRGB(0, 0, 0)
            c.rect(x, 1115, 120, 20, stroke=0, fill=1)
            c.setFillColorRGB(1, 1, 1)
            _linhas(c, x + 6, 1121, [rotulo], 11, fonte="Helvetica-Bold")
            c.setFillColorRGB(0, 0, 0)
            _linhas(c, x + 130, 1000, ["Centro de visitantes", "0 0,5 km"], 7)
    c.save()


def test_mapas_de_detalhe_em_volta_da_foto_viram_um_recorte_por_painel(tmp_path):
    """O desenho de página inteira em volta do mapa sai (a foto já é lida), mas os mapas de detalhe fora dela não se
    perdem: um recorte por painel, cada um com o título dele."""
    p = tmp_path / "mapa.pdf"
    _mapa_com_detalhes(p, ["Fonte Velha", "Vila do Cânion", "Lago Oeste"])

    tarefas = Leitor().preparar(p).tarefas
    paineis = sorted((t for t in tarefas if t.tipo == "desenho"), key=lambda t: t.caixa[0])

    assert [t.tipo for t in tarefas].count("imagem") == 1
    assert len(paineis) == 3
    for k, t in enumerate(paineis):
        assert 30 + 244 * k - 8 <= t.caixa[0] and t.caixa[2] <= 30 + 244 * (k + 1) + 8  # o painel, sem o vizinho
        assert t.caixa[1] >= 950  # nada do mapa grande
        assert "painéis lado a lado" not in t.instrucao


def test_foto_dentro_de_painel_que_nao_vira_figura_continua_lida(tmp_path):
    """A foto pequena dentro de um painel vai na leitura dele; se o painel não fica como figura (aqui, as palavras dele
    são as da tabela da página), a foto volta a ser lida sozinha em vez de sumir."""
    p = tmp_path / "mapa.pdf"
    c = canvas.Canvas(str(p), pagesize=(792, 1224))
    imagem = io.BytesIO()
    Image.effect_noise((400, 300), 40).convert("RGB").save(imagem, "PNG")
    c.drawImage(ImageReader(io.BytesIO(imagem.getvalue())), 40, 200, 712, 750)
    c.setStrokeColorRGB(0.4, 0.4, 0.4)
    c.lines([(60, 120, 400, 1000), (400, 1000, 700, 140)])  # o desenho de página inteira em volta do mapa
    c.lines([(30, 990, 150, 1080), (150, 1080, 274, 1000), (90, 985, 210, 1110)])  # o painel de detalhe
    foto = io.BytesIO()
    Image.effect_noise((100, 70), 60).convert("RGB").save(foto, "PNG")
    c.drawImage(ImageReader(foto), 170, 1010, 100, 70)  # a foto dentro do painel
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 36, 1121, ["Fonte Velha"], 11, fonte="Helvetica-Bold")
    _linhas(c, 160, 1000, ["Centro de visitantes", "0 0,5 km"], 7)
    linhas = [("Local", "Centro", "Distância"), ("Fonte Velha", "de visitantes", "0,5 km"), ("Lago", "Fonte", "1 km")]
    for r, linha in enumerate([*linhas, ("Velha", "Centro", "2 km")]):
        for k, texto in enumerate(linha):
            c.drawString(450 + 100 * k, 140 - 14 * r, texto)
    c.save()

    tarefas = Leitor().preparar(p).tarefas

    assert not [t for t in tarefas if t.tipo == "desenho"]
    assert sorted(t.caixa[0] > 100 for t in tarefas if t.tipo == "imagem") == [False, True]  # o mapa e a foto


def test_painel_sem_texto_leva_a_faixa_inteira_avisada(tmp_path):
    """Sem texto num dos painéis, a divisão não se confirma: a faixa vai inteira e a leitura é avisada."""
    p = tmp_path / "mapa.pdf"
    _mapa_com_detalhes(p, ["Fonte Velha", "", "Lago Oeste"])

    (faixa,) = [t for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert faixa.caixa[0] <= 30 and faixa.caixa[2] >= 30 + 3 * 244
    assert "vários painéis lado a lado" in faixa.instrucao


def test_prosa_com_fundo_em_cada_linha_em_volta_da_foto_fica_no_texto(tmp_path):
    """O parágrafo com fundo atrás de cada linha (larguras diferentes, como barras) encostado na foto de um gráfico não
    vira painel: só a foto é lida, e a prosa fica no texto."""
    p = tmp_path / "relatorio.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    imagem = io.BytesIO()
    Image.effect_noise((400, 240), 40).convert("RGB").save(imagem, "PNG")
    c.setFillColorRGB(0.93, 0.95, 0.98)
    c.rect(70, 240, 471, 248, stroke=0, fill=1)  # o mesmo fundo atrás da foto: um desenho só, com ela no meio
    c.drawImage(ImageReader(io.BytesIO(imagem.getvalue())), 72, 240, 432, 248)
    frase = "Os estoques globais de petróleo caíram no trimestre e devem cair de novo no próximo, pelo corte de"
    for topo in (578, 240):
        for k in range(6):
            y = topo - 15 * (k + 1)
            texto = frase[: len(frase) - 9 * k]
            c.setFillColorRGB(0.93, 0.95, 0.98)
            c.rect(70, y, 471, 15, stroke=0, fill=1)
            c.rect(72, y + 1, c.stringWidth(texto, "Helvetica", 10) + 2, 13, stroke=0, fill=1)
            c.setFillColorRGB(0, 0, 0)
            _linhas(c, 73, y + 4, [texto], 10)
    c.save()

    leitor = Leitor()
    plano = leitor.preparar(p)

    assert [t.tipo for t in plano.tarefas] == ["imagem"]
    assert leitor.concluir(plano, {}).markdown.count("Os estoques globais de petróleo caíram") == 12


def test_rotulo_vertical_da_capa_sai_da_prosa_inteiro(tmp_path):
    """O rótulo grande na vertical, na margem da capa, não fica partido no meio dos parágrafos: vai num bloco só."""
    p = tmp_path / "capa.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 68, 560, ["Seção um"], 16, fonte="Helvetica-Bold")
    frase = [
        "O telescópio vai observar uma parte do espaço e do tempo nunca vista antes, na época",
        "em que as primeiras estrelas e galáxias se formaram, há mais de treze bilhões de anos, e",
        "foi projetado para ver essa luz infravermelha",
        "com resolução e sensibilidade sem precedentes.",
    ]
    _linhas(c, 68, 535, frase, 10, 14)
    _linhas(c, 68, 440, ["Seção dois"], 16, fonte="Helvetica-Bold")
    _linhas(c, 68, 415, ["O telescópio também vai estudar os planetas do sistema solar e de outras estrelas."], 10)
    for palavra, y in (("Selo", 330), ("fatos", 470)):
        c.saveState()
        c.translate(560, y)
        c.rotate(90)
        _linhas(c, 0, 0, [palavra], 60, fonte="Helvetica-Bold")
        c.restoreState()
    c.save()

    md = Leitor().ler(p).markdown

    assert "luz infravermelha com resolução" in md
    assert md.rstrip().endswith("Selo fatos")
    assert md.count("Selo") == 1 and md.count("fatos") == 1


def test_sombreado_da_previsao_vai_na_leitura_da_tabela(tmp_path):
    """Na página, o sombreado das colunas de previsão dentro de uma tabela que vai para a leitura visual não vira uma
    segunda tarefa: a da tabela já o mostra."""
    p = tmp_path / "previsao.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    for k in range(4, 7):  # uma faixa por coluna de previsão, com o fio entre elas
        c.setFillColorRGB(0.85, 0.85, 0.85)
        c.rect(178 + 55 * k, 468, 54, 258, stroke=0, fill=1)
        c.setStrokeColorRGB(0.5, 0.5, 0.5)
        c.line(178 + 55 * k, 468, 178 + 55 * k, 726)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 40, 715, ["Produto"], fonte="Helvetica-Bold")
    for k in range(7):
        _linhas(c, 200 + 55 * k, 715, [str(2019 + k)], fonte="Helvetica-Bold")
    c.setFont("Helvetica", 9)
    for n in range(12):
        c.drawString(40, 695 - 20 * n, f"Combustível {n + 1}")
        for k in range(7):
            if (n + k) % 3:  # células vazias: a tabela vai para a leitura visual
                c.drawRightString(230 + 55 * k, 695 - 20 * n, f"{(n + 1) * (k + 3) * 1.25:.2f}")
    c.save()

    assert [t.tipo for t in Leitor().preparar(p).tarefas] == ["tabela"]


def test_rotulo_desenhado_duas_vezes_sai_uma_vez(tmp_path):
    """O gráfico exportado com sombra desenha cada rótulo duas vezes, quase no mesmo lugar: o texto e a leitura do
    gráfico recebem um rótulo só ("1.25", não "1.251.25"); a palavra repetida de propósito na prosa fica."""
    p = tmp_path / "sombra.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 740, ["O preço subiu muito muito acima da previsão do trimestre anterior."], 10)
    c.rect(150, 450, 300, 200)
    c.lines([(150 + 20 * k, 480 + 9 * ((k * 5) % 7), 170 + 20 * k, 480 + 9 * (((k + 1) * 5) % 7)) for k in range(14)])
    for dx, dy in ((0, 0), (0.4, -0.2)):
        for k, valor in enumerate(("1.00", "1.25", "1.50", "1.75")):
            _linhas(c, 125 + dx, 460 + 50 * k + dy, [valor], 7)
        _linhas(c, 200 + dx, 630 + dy, ["preço médio do diesel"], 7)
    c.save()

    plano = Leitor().preparar(p)
    md = Leitor().concluir(plano, {}).markdown
    (grafico,) = [t for t in plano.tarefas if t.tipo == "desenho"]

    assert "1.251.25" not in md and md.count("1.25") == 1
    assert md.count("preço médio do diesel") == 1
    assert "muito muito" in md
    assert "1.251.25" not in grafico.instrucao and "1.25 1.25" not in grafico.instrucao


def test_rotulo_dobrado_sai_uma_vez_mesmo_com_copia_que_o_texto_nao_trouxe():
    """Os itens provam três rótulos dobrados, mas o extrator do texto só trouxe dois deles (o terceiro gráfico ficou de
    fora do texto, como na p. 19 do STEO de nov/2024): as duas emendas que estão no texto saem."""
    from lince import pdf

    itens = [_item(x + dx, y, "2022", tamanho=6) for x, y in ((176, 597), (316, 597), (177, 76)) for dx in (0, 0.8)]
    md = "Produção 2022 2022 forecast\n\nConsumo 2022 2022 forecast\n"

    texto, sobram = pdf._sem_texto_dobrado(md, itens)

    assert texto == "Produção 2022 forecast\n\nConsumo 2022 forecast\n"
    assert len(sobram) == 3


def test_milhares_de_rotulos_dobrados_nao_prendem_a_pagina():
    """5 mil rótulos desenhados duas vezes e o texto com as cópias emendadas: uma varredura do texto por rótulo levava
    11 s. Acima do teto, as emendas ficam no texto (nada some) e as cópias saem dos itens."""
    import time

    from lince import pdf

    itens = [_item(10, 20.0 * k + d, f"r{k}") for k in range(5000) for d in (0, 0.5)]
    md = " ".join(f"r{k}r{k}" for k in range(5000))
    inicio = time.perf_counter()

    avisos = []
    texto, sobram = pdf._sem_texto_dobrado(md, itens, avisos)

    assert time.perf_counter() - inicio < 2
    assert texto == md and len(sobram) == 5000
    assert avisos == ["rótulos dobrados demais: as cópias ficaram emendadas no texto"]  # o corte não é silencioso


def test_milhares_de_rotulos_verticais_grandes_nao_prendem_a_pagina():
    """Rótulo vertical de capa são um ou dois; 5 mil, cada um procurado no texto inteiro, é arquivo hostil: o texto
    fica como está, e o corte vira pendência da página."""
    import time

    from lince import pdf

    itens = [_item(560, 20.0 * k, f"selo{k}", tamanho=60, girado=90) for k in range(5000)]
    md = "\n\n".join(f"Parágrafo {k} do relatório selo{k}" for k in range(5000))
    inicio = time.perf_counter()

    avisos = []
    texto = pdf._rotulo_vertical(md, itens, avisos)

    assert time.perf_counter() - inicio < 2
    assert texto == md
    assert avisos == ["rótulos verticais demais: ficaram onde o extrator os pôs no texto"]


def test_rotulo_dobrado_nao_mexe_no_mesmo_numero_na_prosa(tmp_path):
    """O "20" desenhado duas vezes no eixo do gráfico vira "2020" no texto; o ano 2020 da prosa é igual e não pode virar
    "20". Sem como dizer qual "2020" é a emenda, o texto fica como está."""
    p = tmp_path / "ano.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 740, ["Em 2020 o preço do diesel subiu acima da previsão do trimestre anterior."], 10)
    c.rect(150, 450, 300, 200)
    c.lines([(150 + 20 * k, 480 + 9 * ((k * 5) % 7), 170 + 20 * k, 480 + 9 * (((k + 1) * 5) % 7)) for k in range(14)])
    for dx, dy in ((0, 0), (0.4, -0.2)):
        for k, valor in enumerate(("10", "20", "30", "40")):
            _linhas(c, 130 + dx, 460 + 50 * k + dy, [valor], 7)
    c.save()

    md = Leitor().concluir(Leitor().preparar(p), {}).markdown

    assert "Em 2020 o preço" in md


@pytest.mark.parametrize("titulo", ["## Rendimento", "**Rendimento**"])
def test_secao_da_figura_termina_no_titulo_seguinte_com_ou_sem_marca(titulo):
    """A seção da figura vai até o título seguinte, com # ou só em negrito (o mesmo que acha o começo dela): o parágrafo
    igual da seção de baixo não puxa a figura para lá."""
    from lince.montagem import _ultimo_da_secao

    igual = "não apresentou variação significativa."
    blocos = ["**Desocupação**", igual, igual, titulo, igual]

    assert _ultimo_da_secao(blocos, [1, 2, 4], 0, 4) == 2


def _png(tamanho, cor):
    b = io.BytesIO()
    Image.new("RGB", tamanho, cor).save(b, "PNG")
    return ImageReader(io.BytesIO(b.getvalue()))


def _ficha(
    caminho,
    linhas=25,
    y0=380,
    passo=14,
    colunas=(60, 365),
    no_fundo=(),
    diagrama=(80, 300),
    texto_antes=False,
    outra_foto=False,
    invisivel=False,
    tamanho=10,
):
    """Foto que cobre a folha inteira (o fundo e o diagrama nos pixels) com `linhas` de texto nativo por cima, em
    `colunas`, a partir da altura `y0` para baixo; `no_fundo` pinta retângulos (x0, y0, x1, y1, cor; em pontos, a
    partir do canto de cima) nos pixels da foto."""
    foto = Image.new("RGB", (612, 792), "black")
    for k in range(6):  # o diagrama com os rótulos desenhados nos pixels, entre as alturas `diagrama` (de cima)
        foto.paste((200, 160 + k * 10, 40), (60 + k * 80, diagrama[0], 120 + k * 80, diagrama[1]))
    for *retangulo, cor in no_fundo:
        foto.paste(cor, tuple(retangulo))
    b = io.BytesIO()
    foto.save(b, "PNG")
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))

    def texto():
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica", tamanho)
        for x in colunas:
            for k in range(linhas):
                t = c.beginText(x, y0 - k * passo)
                t.setTextRenderMode(3 if invisivel else 0)
                t.textLine(f"Linha {k + 1} da prosa da ficha, no fundo.")
                c.drawText(t)

    if texto_antes:  # o texto por baixo da foto: é o que ela esconde
        texto()
    c.drawImage(ImageReader(io.BytesIO(b.getvalue())), 0, 0, 612, 792)
    if outra_foto:  # um selo pequeno, outra imagem, atrás da prosa: pouco nos pixels, mas é conteúdo
        c.drawImage(_png((14, 14), "gray"), 300, 100, 14, 14)
    if not texto_antes:
        texto()
    c.save()


INTEIRA = [0, 0, 612, 792]
CINZA = (210, 210, 210)
TRACOS = [(x, 420, x + 3, 760, (150, 150, 120)) for x in (20, 310, 580)]  # a planta atrás da prosa
EMBAIXO = (500, 720)  # o diagrama na metade de baixo da foto


@pytest.mark.parametrize(
    ("ficha", "caixa", "aviso"),
    [
        ({}, "cima", False),  # texto embaixo, a partir de 380, sobre fundo liso: a ilustração é a faixa de cima
        ({"y0": 760, "diagrama": EMBAIXO}, "baixo", False),  # texto em cima, até 424: a faixa de baixo
        # letra grande: as descendentes da última linha passam da margem do recorte
        ({"y0": 760, "linhas": 6, "passo": 60, "tamanho": 48, "colunas": (20,), "diagrama": EMBAIXO}, "baixo", False),
        ({"colunas": (60,)}, "cima", False),  # uma coluna só, sobre fundo liso
        ({"no_fundo": TRACOS}, "cima", True),  # traços de fundo atrás da prosa: a faixa vai, e eles ficam na pendência
        ({"linhas": 50, "y0": 760}, INTEIRA, False),  # o texto ocupa a folha
        ({"linhas": 8}, INTEIRA, False),  # cabeçalho digital curto sobre a foto: a folha não se divide
        ({"no_fundo": [(250, 450, 355, 700, CINZA)]}, INTEIRA, False),  # foto na calha entre as colunas
        ({"no_fundo": [(250, 450, 355, 700, (0, 0, 50))]}, INTEIRA, False),  # foto escura na calha: a cor conta
        ({"no_fundo": [(4, 430, 56, 760, CINZA)]}, INTEIRA, False),  # tira na margem
        ({"no_fundo": [(60, 520, 560, 600, CINZA)]}, INTEIRA, False),  # gráfico atrás das linhas, entre elas
        ({"outra_foto": True}, INTEIRA, False),  # outra imagem na página, mesmo pequena
        ({"texto_antes": True}, INTEIRA, False),  # o texto desenhado por baixo da foto: ela o esconde
        ({"invisivel": True}, INTEIRA, False),  # scan com a camada de OCR invisível
    ],
)
def test_foto_de_pagina_inteira_dividida_com_a_prosa_vai_so_na_faixa_da_ilustracao(tmp_path, ficha, caixa, aviso):
    """Ficha do Webb, p. 2: a foto da folha traz o diagrama em cima e o fundo atrás da prosa. A tarefa é o diagrama,
    não a folha inteira com a prosa, que fica no texto nativo. Os pixels atrás da prosa decidem: com conteúdo, a folha
    vai inteira; com desenho de fundo, ele fica nas pendências; nada some em silêncio."""
    p = tmp_path / "ficha.pdf"
    _ficha(p, **ficha)
    leitor = Leitor()

    plano = leitor.preparar(p)

    tarefa = next(t for t in plano.tarefas if t.tipo == "imagem" and t.caixa[2] - t.caixa[0] > 600)
    md, pendentes = (lambda r: (r.markdown, r.cobertura.pendentes))(leitor.concluir(plano, {tarefa.id: "Diagrama"}))
    assert any("atrás do texto não foi lido" in x for x in pendentes) == aviso
    if caixa == INTEIRA:
        assert tarefa.caixa == pytest.approx(INTEIRA, abs=1)
        return
    x0, y0, x1, y1 = tarefa.caixa
    base = ficha.get("y0", 380) - (ficha.get("linhas", 25) - 1) * ficha.get("passo", 14)  # a da última linha
    assert (x0, x1) == (0, 612) and (
        y0 > ficha.get("y0", 380) and y1 == 792 if caixa == "cima" else y0 == 0 and y1 < base
    )
    recorte = Image.open(io.BytesIO(tarefa.imagem)).convert("RGB")
    assert recorte.getcolors(2**24) and not [n for n, cor in recorte.getcolors(2**24) if min(cor) > 200]  # sem prosa
    ultima = ficha.get("linhas", 25)
    assert md.count(f"Linha {ultima} da prosa da ficha") == len(ficha.get("colunas", (60, 365)))  # do texto nativo


def test_pagina_girada_com_foto_de_folha_inteira_vai_inteira(tmp_path):
    import pypdfium2 as pdfium

    _ficha(tmp_path / "ficha.pdf")
    doc = pdfium.PdfDocument(tmp_path / "ficha.pdf")
    doc[0].set_rotation(90)
    doc.save(tmp_path / "girada.pdf")

    (tarefa,) = Leitor().preparar(tmp_path / "girada.pdf").tarefas

    assert tarefa.caixa == pytest.approx(INTEIRA, abs=1)


def test_foto_menor_que_a_folha_fica_com_a_propria_caixa(tmp_path):
    """Só a foto que cobre a folha inteira vira faixa: a foto de meia página, com a prosa embaixo, é a caixa dela."""
    p = tmp_path / "relatorio.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    c.drawImage(_png((400, 250), (200, 160, 40)), 100, 450, 400, 250)
    for x in (60, 365):
        _linhas(c, x, 380, [f"Linha {k + 1} da prosa do relatório, abaixo." for k in range(25)], 10, 14)
    c.save()

    (tarefa,) = Leitor().preparar(p).tarefas

    assert tarefa.caixa == pytest.approx([94, 444, 506, 706], abs=1)  # a foto com a margem de sempre
    assert "não o transcreva de novo" not in tarefa.instrucao  # a foto não fica sob o texto: a leitura é a de sempre


def test_foto_sob_o_texto_nativo_tem_leitura_so_do_que_falta(tmp_path):
    """Capa da ficha do Webb: a foto cobre a folha, a prosa é texto nativo por cima e o título está só nos pixels. A
    prosa fica no documento; a leitura visual é pedida só para o que a foto tem além dela, e o parágrafo que a
    resposta repete mesmo assim sai da leitura, sem levar o título."""
    p = tmp_path / "ficha.pdf"
    _ficha(p, linhas=50, y0=760, colunas=(60,))
    leitor = Leitor()
    plano = leitor.preparar(p)
    (tarefa,) = plano.tarefas
    # a leitura troca a pontuação ("—" no lugar da vírgula), como os modelos fazem com aspas, apóstrofo e travessão
    prosa = " ".join(f"Linha {k + 1} da prosa da ficha — no fundo." for k in range(3))

    md = leitor.concluir(plano, {tarefa.id: f"# Ficha da Missão\n\nFoto: o telescópio.\n\n{prosa}"}).markdown
    so_repete = leitor.concluir(plano, {tarefa.id: prosa}).markdown

    assert "não o transcreva de novo" in tarefa.instrucao
    assert "# Ficha da Missão\n\nFoto: o telescópio." in md
    assert "Linha 1 da prosa da ficha — no fundo" not in md and md.count("Linha 1 da prosa da ficha, no fundo.") == 1
    # a leitura que só repete o texto fica como veio: tirá-la toda a faria parecer não lida
    assert "pendente" not in so_repete and "Linha 1 da prosa da ficha — no fundo" in so_repete


def test_recorte_nao_leva_a_borda_do_quadro_vizinho(tmp_path):
    """PNAD: o gráfico encosta na moldura da coluna; a margem do recorte levava uma lasca dela (e da barra lateral
    atrás) dos dois lados. A borda que atravessa o recorte e continua além dele fica fora; o fio da própria figura,
    que não passa do recorte, fica."""
    p = tmp_path / "boletim.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    c.setStrokeColorRGB(0.3, 0.6, 0.4)
    c.setLineWidth(1.5)
    c.roundRect(157, 40, 307, 700, 8)  # a moldura da coluna: 2 pt do gráfico de cada lado
    for y in (720, 400, 200):  # a prosa da coluna, dentro da moldura
        _linhas(c, 165, y, [linha[:60] for linha in CORPO * 2], 8, 11)
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(0.5)
    c.line(158, 614, 462, 614)  # o fio da própria figura, logo acima dela
    _grafico(c, 160, 440, "Rendimento médio real")
    c.save()

    (tarefa,) = [t for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    l, b, r, t = tarefa.caixa
    assert 157.75 < l <= 160 and 460 <= r < 463.25  # sem as linhas da moldura, de 1,5 pt
    assert t > 614.25  # com o fio de cima


def test_recorte_nao_leva_a_regua_que_passa_abaixo_dele(tmp_path):
    """Census: a régua de largura cheia logo abaixo do gráfico, que vai de uma margem à outra da página, entrava na
    margem de baixo do recorte. Ela passa do recorte dos dois lados e fica fora."""
    p = tmp_path / "relatorio.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 160, 690, CORPO, 8)
    _grafico(c, 160, 440, "Rendimento médio real")
    c.setLineWidth(1.5)
    c.line(40, 438, 572, 438)  # a régua da página, 2 pt abaixo do gráfico
    _linhas(c, 160, 400, CORPO, 8)
    c.save()

    (tarefa,) = [t for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert 438.75 < tarefa.caixa[1] <= 440


def test_grafico_leva_a_nota_de_rodape_que_ele_chama(tmp_path):
    """PNAD: a legenda do gráfico chama "IPCA¹", e a nota "1) IPCA médio dos trimestres." está no rodapé da página,
    fora do recorte. A leitura recebe a nota chamada, e só ela."""
    p = tmp_path / "boletim.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 160, 690, CORPO, 8)
    _grafico(c, 160, 440, "Rendimento médio real e IPCA¹")
    _linhas(c, 160, 400, CORPO, 8)
    _linhas(c, 40, 30, ["1) IPCA médio dos trimestres.", "2) Pessoas de 14 anos ou mais de idade."], 7, 9)
    c.save()

    (tarefa,) = [t for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"]

    assert "chama pelo número sobrescrito" in tarefa.instrucao
    assert "<<<\n1) IPCA médio dos trimestres.\n>>>" in tarefa.instrucao


def test_potencia_e_titulo_numerado_nao_viram_nota(tmp_path):
    """O sobrescrito da unidade ("R$ por m²") é potência, não chamada; e a nota é a linha do rodapé: o título
    "2. Resultados regionais" no corpo, abaixo do gráfico, não é nota."""
    p = tmp_path / "boletim.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 160, 690, CORPO, 8)
    _grafico(c, 160, 470, "Aluguel médio, em R$ por m²")
    _grafico(c, 160, 260, "Rendimento médio real e IPCA²")
    _linhas(c, 160, 220, ["2. Resultados regionais", *CORPO], 8)
    _linhas(c, 40, 30, ["2) Valores deflacionados pelo IPCA."], 7, 9)
    c.save()

    aluguel, rendimento = sorted(
        (t for t in Leitor().preparar(p).tarefas if t.tipo == "desenho"), key=lambda t: -t.caixa[3]
    )

    assert "NOTAS" not in aluguel.instrucao
    assert "<<<\n2) Valores deflacionados pelo IPCA.\n>>>" in rendimento.instrucao
    assert "Resultados regionais" not in rendimento.instrucao.split("NOTAS")[1].split(">>>")[0]


def _mapa_sobre_foto(caminho, rotulo_no_mapa="Lago Sereno", foto_embaixo=False):
    """O mapa do NPS: a foto do relevo com o desenho por cima (rios, estradas), e o desenho continua além dela (a
    estrada até a margem, o parque vizinho embaixo, com a legenda ao lado). No topo, a faixa de mapas de detalhe.
    `foto_embaixo`: uma foto de praia desenhada antes, branca à esquerda e verde à direita, com o canto de cima sob a
    foto do mapa, o nome na parte branca e uma estrada do mapa passando na verde."""
    c = canvas.Canvas(str(caminho), pagesize=(792, 1224))
    if foto_embaixo:
        praia, imagem = io.BytesIO(), Image.new("RGB", (40, 40), (40, 160, 90))
        imagem.paste((255, 255, 255), (0, 0, 20, 40))
        imagem.save(praia, "PNG")
        c.drawImage(ImageReader(praia), 560, 60, 200, 200)
    imagem = io.BytesIO()
    Image.effect_noise((400, 300), 40).convert("RGB").save(imagem, "PNG")
    c.drawImage(ImageReader(io.BytesIO(imagem.getvalue())), 40, 200, 712, 750)
    c.setStrokeColorRGB(0.2, 0.5, 0.9)
    for k in range(25):  # os rios, dentro da foto
        c.line(80 + 25 * k, 260 + 20 * k, 120 + 25 * k, 300 + 20 * k)
    c.setStrokeColorRGB(0, 0, 0)
    c.setLineWidth(2)
    c.lines([(300, 400, 30, 100)])  # a estrada que sai da foto até o parque vizinho, embaixo
    c.lines([(400, 800, 400, 1000)])  # a que sobe até a faixa de detalhes
    c.setLineWidth(1)
    c.setStrokeColorRGB(0.5, 0.5, 0.5)
    c.lines([(60, 185, 330, 185), (330, 185, 330, 110), (330, 110, 60, 110), (60, 110, 60, 185)])  # o parque vizinho
    c.setStrokeColorRGB(0.2, 0.5, 0.9)
    for k in range(6):  # os rios dele
        c.line(80 + 40 * k, 120, 100 + 40 * k, 175)
    c.setStrokeColorRGB(0, 0, 0)
    for k, nome in enumerate(["Acampamento", "Hospedagem", "Posto de gasolina"]):  # a legenda, ao lado do parque
        c.rect(60 + 150 * k, 80, 10, 10)
        _linhas(c, 76 + 150 * k, 82, [nome], 9)
    _linhas(c, 20, 500, ["Entrada Oeste do parque"], 9)  # o rótulo que a borda da foto corta
    c.setLineWidth(0)
    c.line(20, 40, 772, 40)  # o fio fino do rodapé, sem área, longe do mapa
    c.setLineWidth(1)
    if foto_embaixo:
        c.setLineWidth(2)
        c.lines([(600, 400, 690, 120)])
        c.setLineWidth(1)
        _linhas(c, 570, 100, ["Praia Branca"], 9)  # o nome, na parte branca, longe do canto
    _linhas(c, 300, 600, [rotulo_no_mapa], 9)
    for k, rotulo in enumerate(["Fonte Velha", "Vila do Cânion", "Lago Oeste"]):
        x = 30 + 244 * k
        c.lines([(x, 990, x + 120, 1080), (x + 120, 1080, x + 244, 1000), (x + 60, 985, x + 180, 1110)])
        c.circle(x + 120, 1050, 25)
        c.setFillColorRGB(0, 0, 0)
        c.rect(x, 1115, 120, 20, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        _linhas(c, x + 6, 1121, [rotulo], 11, fonte="Helvetica-Bold")
        c.setFillColorRGB(0, 0, 0)
        _linhas(c, x + 130, 1000, ["Centro de visitantes", "0 0,5 km"], 7)
    c.save()


def test_mapa_sobre_foto_leva_o_desenho_que_continua_alem_dela(tmp_path):
    """NPS: o recorte da foto cortava o mapa nas bordas, e o parque vizinho e a legenda embaixo viravam pedaços soltos.
    O mapa leva a estrada até o fim, o rótulo que a borda cortava e a legenda; os mapas de detalhe do topo continuam
    um recorte por painel, e o mapa para antes deles."""
    p = tmp_path / "mapa.pdf"
    _mapa_sobre_foto(p)

    tarefas = Leitor().preparar(p).tarefas
    (mapa,) = [t for t in tarefas if t.tipo == "imagem"]
    paineis = [t for t in tarefas if t.tipo == "desenho"]

    l, b, r, t = mapa.caixa
    assert l <= 20 and 40 < b <= 80  # o rótulo cortado e a estrada até o fim, com o parque vizinho e a legenda
    assert 950 < t <= 985  # sem a faixa de detalhes
    assert len(paineis) == 3 and all(d.caixa[1] >= 950 for d in paineis)


def test_foto_sob_o_mapa_crescido_fica_com_o_que_a_pagina_mostra(tmp_path):
    """O mapa crescido passa sobre a foto desenhada antes dele, mas só a foto do mapa esconde a outra, no canto. No
    recorte da foto de baixo sai em branco só esse canto; o resto dela, sob a caixa do mapa, fica, com o texto escrito
    nele."""
    p = tmp_path / "mapa.pdf"
    _mapa_sobre_foto(p, foto_embaixo=True)

    (foto,) = [t for t in Leitor().preparar(p).tarefas if t.tipo == "imagem" and t.caixa[0] > 500]
    assert "Praia Branca" in foto.instrucao  # o texto dela, à mostra, vai na leitura dela

    l, b, r, t = foto.caixa
    recorte = Image.open(io.BytesIO(foto.imagem)).convert("RGB")

    def cor(x, y):
        return recorte.getpixel((int((x - l) / (r - l) * recorte.width), int((t - y) / (t - b) * recorte.height)))

    assert cor(650, 230) == (255, 255, 255)  # o canto sob a foto do mapa
    assert cor(740, 150) == (40, 160, 90)  # sob a caixa do mapa, mas à mostra na página
    assert min(sum(cor(570 + k, 103)) for k in range(50)) < 200  # o nome na parte branca, longe do canto
    assert sum(cor(600 + 90 * 250 / 280, 150)) < 200  # a estrada do mapa por cima da parte à mostra, sem risco branco


def _cruzadas(caminho, n):
    """n faixas horizontais e, depois, n verticais: cada vertical cobre em parte cada horizontal."""
    foto = io.BytesIO()
    Image.effect_noise((64, 64), 40).convert("RGB").save(foto, "PNG")
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    for k in range(n):
        c.drawImage(ImageReader(io.BytesIO(foto.getvalue())), 20, 40 + k * 700 / n, 572, 60)
    for k in range(n):
        c.drawImage(ImageReader(io.BytesIO(foto.getvalue())), 20 + k * 480 / n, 30, 100, 740)
    c.save()


def test_fotos_cruzadas_demais_nao_prendem_a_pagina(tmp_path, monkeypatch):
    """Cada foto de baixo custa duas renderizações da página, feitas com a trava da PDFium: 60 faixas cruzadas levavam
    33 s numa página de poucos KB. Até FOTOS_COBERTAS_MAX fotos de baixo são conferidas; acima de FOTOS_GRANDES_MAX
    fotos, nenhuma, e as fotos ficam no mesmo recorte: nada some."""
    import pypdfium2 as pdfium

    from lince import pdf

    renderizacoes = []
    original = pdfium.PdfPage.render

    def render(self, *a, **k):
        renderizacoes.append(1)
        return original(self, *a, **k)

    monkeypatch.setattr(pdfium.PdfPage, "render", render)
    for n, maximo in ((30, 2 * pdf.FOTOS_COBERTAS_MAX), (60, 0)):
        p = tmp_path / f"cruzadas{n}.pdf"
        _cruzadas(p, n)
        renderizacoes.clear()
        pdf._coleta(pdfium.PdfDocument(p), 0)
        assert len(renderizacoes) <= maximo + 1  # e o fundo


def test_fotos_sobrepostas_em_parte_sao_duas_figuras(tmp_path):
    """NPS, p. 2: o mapa regional fica por cima do canto do mapa do parque. As duas fotos eram unidas num recorte só,
    com o texto da coluna ao lado. Agora são duas figuras, e o canto que a de cima cobre sai em branco no recorte da
    de baixo, que não lê o mapa regional de novo. A estrada desenhada sobre o parque junto do canto fica."""
    p = tmp_path / "mapas.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    parque, regional = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (320, 420), (40, 160, 90)).save(parque, "PNG")
    Image.new("RGB", (260, 250), (200, 30, 30)).save(regional, "PNG")
    c.drawImage(ImageReader(parque), 50, 150, 320, 420)
    c.setLineWidth(2)
    c.line(297, 200, 297, 560)  # a estrada do parque, junto do canto coberto
    c.setLineWidth(1)
    c.drawImage(ImageReader(regional), 300, 450, 260, 250)  # cobre 13 % dele
    _linhas(c, 60, 760, ["Parque Nacional da Serra"], 16, fonte="Helvetica-Bold")
    _linhas(c, 390, 400, [linha[:40] for linha in CORPO], 9)  # a coluna de texto ao lado
    c.save()

    fotos = sorted((t for t in Leitor().preparar(p).tarefas if t.tipo == "imagem"), key=lambda t: t.caixa[0])

    assert len(fotos) == 2
    l, b, r, t = fotos[0].caixa
    assert r < 380
    recorte = Image.open(io.BytesIO(fotos[0].imagem)).convert("RGB")
    x, y = (340 - l) / (r - l) * recorte.width, (t - 520) / (t - b) * recorte.height  # no canto coberto
    assert recorte.getpixel((int(x), int(y))) == (255, 255, 255)
    # até a borda do canto coberto, onde a foto de baixo aparece logo ao lado
    x = (300.6 - l) / (r - l) * recorte.width
    assert recorte.getpixel((int(x), int(y))) == (255, 255, 255)
    x = (297 - l) / (r - l) * recorte.width
    assert recorte.getpixel((int(x), int(y))) == (0, 0, 0)  # a estrada fica inteira
    assert recorte.getpixel((int(0.2 * recorte.width), int(0.5 * recorte.height)))[1] > 120  # o parque fica


def _parque_e_regional(caminho, recortado=False, sobra=0):
    """NPS, p. 2: o mapa do parque (foto com rios por cima) e, por cima do canto dele, o mapa regional (foto com
    estradas por cima), cujo título fica acima dele e uma estrada sobe até o título. `recortado`: como no NPS, o parque
    é recortado em volta do regional, que tem uma moldura 2 pt fora da foto e o título começando à esquerda dela.
    `sobra`: o quanto a foto do parque passa do recorte em cima; no NPS, o topo dela cai entre dois pixels."""
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    _linhas(c, 60, 740, ["Parque Nacional da Serra"], 16, fonte="Helvetica-Bold")
    parque, regional = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (320, 450), (40, 160, 90)).save(parque, "PNG")
    Image.new("RGB", (260, 170), (200, 30, 30)).save(regional, "PNG")
    c.saveState()
    if recortado:
        borda = c.beginPath()
        for k, ponto in enumerate([(50, 150), (370, 150), (370, 425), (295, 425), (295, 600), (50, 600)]):
            (borda.lineTo if k else borda.moveTo)(*ponto)
        borda.close()
        c.clipPath(borda, stroke=0, fill=0)
    c.drawImage(ImageReader(parque), 50, 150, 320, 450 + sobra)
    c.restoreState()
    c.setStrokeColorRGB(0.2, 0.5, 0.9)
    for k in range(25):
        c.line(60 + 8 * k, 170 + 15 * k, 80 + 8 * k, 190 + 15 * k)
    _linhas(c, 120, 300, ["Lago Verde"], 9)
    c.setStrokeColorRGB(0.5, 0.5, 0.5)
    c.setLineWidth(3)
    c.lines([(30, 130, 360, 130), (360, 130, 360, 560), (360, 560, 30, 560), (30, 560, 30, 130)])  # o limite do parque
    c.setLineWidth(1)
    c.drawImage(ImageReader(regional), 300, 430, 260, 170)  # cobre 27 % dele
    c.setStrokeColorRGB(0, 0, 0)
    for k in range(25):
        c.line(380 + 6 * k, 440 + 5 * k, 400 + 6 * k, 450 + 5 * k)
    c.line(400, 500, 400, 612)  # a estrada que sobe até o título
    c.line(340, 540, 380, 540)  # e a que vai até a borda do parque, quase toda no canto coberto
    if recortado:
        c.setLineWidth(1.5)
        c.rect(298, 428, 264, 174)
        c.setLineWidth(1)
    _linhas(c, 340, 520, ["Cidade Azul"], 9)  # no canto que o regional cobre, cortado pela borda do parque
    _linhas(c, 300.5, 460, ["Vila Rosa"], 9)  # começando na borda do canto coberto
    if recortado:
        _linhas(c, 310, 427.5, ["Escala Regional"], 6)  # sobre a moldura, onde o parque não aparece
    _linhas(c, 288 if recortado else 300, 608, ["Mapa Regional"], 11, fonte="Helvetica-Bold")
    c.save()


@pytest.mark.parametrize("sobra", [0, 1.6])
def test_moldura_do_mapa_de_cima_sai_do_recorte_do_de_baixo_recortado_em_volta_dele(tmp_path, sobra):
    """NPS, p. 2: a moldura do mapa regional fica fora da foto dele, onde o mapa do parque é recortado. Ela sai em
    branco no recorte do parque, com o resto da figura regional e o texto dela, mesmo do lado em que a figura não
    cresceu até a moldura; o parque fica."""
    p = tmp_path / "mapas.pdf"
    _parque_e_regional(p, recortado=True, sobra=sobra)

    fotos = sorted((t for t in Leitor().preparar(p).tarefas if t.tipo == "imagem"), key=lambda t: t.caixa[0])

    assert len(fotos) == 2
    l, b, r, t = fotos[0].caixa
    recorte = Image.open(io.BytesIO(fotos[0].imagem)).convert("RGB")

    def cor(x, y):
        return recorte.getpixel((int((x - l) / (r - l) * recorte.width), int((t - y) / (t - b) * recorte.height)))

    assert cor(298, 500) == cor(330, 428) == (255, 255, 255)  # a moldura, do lado e embaixo
    assert all(cor(330, 601 + k / 4) == (255, 255, 255) for k in range(8))  # e em cima, na borda da foto do parque
    assert cor(100, 300) == (40, 160, 90)  # o parque
    assert "Escala Regional" not in fotos[0].instrucao and "Escala Regional" in Leitor().ler(p).markdown


def test_mapa_de_baixo_nao_le_o_texto_nem_o_titulo_do_de_cima(tmp_path):
    """O texto nativo no canto coberto é do mapa regional: não vai na leitura do mapa do parque. E o título do mapa
    regional, lido no recorte dele, não serve de lugar para a leitura do parque, que fica abaixo do título da página."""
    p = tmp_path / "mapas.pdf"
    _parque_e_regional(p)

    def ia(imagem, instrucao):
        if "Lago Verde" in instrucao:
            return "Leitura do parque com o Lago Verde."
        return "Mapa Regional com a Cidade Azul." if "Cidade Azul" in instrucao else "lido"

    fotos = sorted((t for t in Leitor().preparar(p).tarefas if t.tipo == "imagem"), key=lambda t: t.caixa[0])
    md = Leitor(ia=FuncaoLeitor(ia, "teste"), agrupar=False).ler(p).markdown

    assert len(fotos) == 2 and fotos[0].caixa[2] < 380  # a estrada e o rótulo do regional não esticam o parque
    assert all(nome not in fotos[0].instrucao and nome in fotos[1].instrucao for nome in ("Cidade Azul", "Vila Rosa"))
    assert md.index("Parque Nacional da Serra") < md.index("Leitura do parque") < md.index("Mapa Regional com")


def _fotos(caminho, fotos, recorte=None):
    """Fotos na ordem de desenho: (x, y, largura, altura, giro em graus, transparente). A transparente é um disco num
    fundo sem cor. `recorte`: o polígono em que a primeira foto aparece."""
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    _linhas(c, 60, 740, ["Relatório anual"], 16, fonte="Helvetica-Bold")
    for k, (x, y, w, h, giro, transparente) in enumerate(fotos):
        foto = io.BytesIO()
        if transparente:
            imagem = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
            imagem.paste((200, 30, 30, 255), (30, 30, 70, 70))
        else:
            imagem = Image.new("RGB", (w // 4, h // 4), (40 * k, 120, 200 - 40 * k))
        imagem.save(foto, "PNG")
        c.saveState()
        if recorte and k == 0:
            borda = c.beginPath()
            borda.moveTo(*recorte[0])
            for ponto in recorte[1:]:
                borda.lineTo(*ponto)
            borda.close()
            c.clipPath(borda, stroke=0, fill=0)
        c.translate(x + w / 2, y + h / 2)
        c.rotate(giro)
        c.drawImage(ImageReader(foto), -w / 2, -h / 2, w, h, mask="auto" if transparente else None)
        c.restoreState()
    _linhas(c, 60, 250, CORPO, 9)
    c.save()


@pytest.mark.parametrize(
    "fotos",
    [
        # fatias de uma imagem, encostadas e passando 20 % uma sobre a outra
        [(60, 300, 480, 100, 0, False), (60, 400, 480, 100, 0, False), (60, 500, 480, 100, 0, False)],
        [(60, 300, 480, 100, 0, False), (61, 380, 479, 100, 0, False)],  # com o vão 1 pt diferente
        [(60, 300, 480, 300, 0, False), (300, 420, 120, 80, 0, False)],  # o detalhe inteiro dentro da foto
        [(60, 300, 480, 300, 0, False), (440, 420, 120, 80, 0, False)],  # e o que passa da borda, com o meio dentro
        [(60, 300, 300, 300, 0, False), (340, 560, 200, 200, 0, False)],  # cobre 4 % do canto: só encosta
        [(60, 300, 60, 250, 0, False), (60, 300, 480, 300, 0, False)],  # cobre a de baixo inteira: ela some
        [(60, 300, 44, 44, 0, False), (84, 320, 44, 44, 0, False)],  # ícones menores que uma figura, juntos uma
        # cobre o canto, mas girada ou transparente: a de baixo aparece em volta do losango ou do disco
        [(60, 300, 300, 300, 0, False), (300, 500, 200, 200, 30, False)],
        [(60, 300, 300, 300, 0, False), (280, 480, 200, 200, 0, True)],
    ],
)
def test_foto_que_nao_esconde_o_canto_da_outra_e_parte_dela(tmp_path, fotos):
    """Só a foto que cobre a outra em parte, com o meio fora dela, e esconde a área comum é outra figura. As fatias de
    uma imagem, o detalhe por cima, a foto que só encosta, a que cobre a de baixo inteira, os ícones menores que uma
    figura e a de cima girada ou transparente, que deixa ver a de baixo, continuam um recorte só: pintar a área comum
    de branco apagaria o que a página mostra."""
    p = tmp_path / "fotos.pdf"
    _fotos(p, fotos)

    assert [t.tipo for t in Leitor().preparar(p).tarefas].count("imagem") == 1


@pytest.mark.parametrize(("borda", "x"), [(276, 280), (280, 279)])
def test_foto_transparente_sobre_a_outra_recortada_em_volta_dela_e_outra_figura(tmp_path, borda, x):
    """NPS, p. 2: o mapa regional é uma imagem transparente, e o mapa do parque, embaixo, é recortado em volta dele. A
    área comum só mostra o regional: são duas figuras, e o canto sai em branco no recorte do parque. Vale também com o
    regional um ponto fora do recorte, que deixa ver uma lasca do parque na borda."""
    p = tmp_path / "fotos.pdf"
    parque = [(60, 300), (360, 300), (360, borda + 200), (borda, borda + 200), (borda, 600), (60, 600)]  # sem o canto
    _fotos(p, [(60, 300, 300, 300, 0, False), (x, 480, 200, 200, 0, True)], recorte=parque)

    fotos = sorted((t for t in Leitor().preparar(p).tarefas if t.tipo == "imagem"), key=lambda t: t.caixa[0])

    assert len(fotos) == 2
    l, b, r, t = fotos[0].caixa
    recorte = Image.open(io.BytesIO(fotos[0].imagem)).convert("RGB")

    def cor(px, py):
        return recorte.getpixel((int((px - l) / (r - l) * recorte.width), int((t - py) / (t - b) * recorte.height)))

    assert cor(340, 560) == (255, 255, 255)  # o disco do regional
    assert cor(200, 400) != (255, 255, 255)  # o parque fica


def _cresce(caminhos=(), vistas=(), itens=(), outras=(), por_cima=20):
    """A foto (100, 100, 500, 500) com `por_cima` caminhos dentro dela, crescida com o desenho que continua fora:
    devolve a caixa dela e as figuras que sobram."""
    from types import SimpleNamespace

    from lince import pdf as P

    fotos = [[100, 100, 500, 500], *(list(o) for o in outras)]
    dentro = [(200 + 5 * k, 200, 210 + 5 * k, 210) for k in range(por_cima)]
    objs = [(P.c.FPDF_PAGEOBJ_PATH, p) for p in [*dentro, *caminhos]]
    textos = [SimpleNamespace(text=t, x=x, y=y, width=w, height=10) for t, x, y, w in itens]
    sobram = P._fotos_com_o_desenho(fotos, [(list(v), False) for v in vistas], objs, textos, 1000, 1000)
    return [round(v) for v in fotos[0]], [v for v, _ in sobram]


@pytest.mark.parametrize(
    ("entrada", "caixa", "sobram"),
    [
        # a estrada com a maior parte dentro leva o mapa até o fim dela; a com a maior parte fora, não
        ({"caminhos": [(400, 300, 550, 320)]}, [100, 100, 550, 500], []),
        ({"caminhos": [(450, 300, 600, 320)]}, [100, 100, 500, 500], []),
        # o fio sem largura, a moldura em volta da foto e a estrada mais dentro de outra foto não contam
        ({"caminhos": [(300, 450, 300, 600)]}, [100, 100, 500, 500], []),
        ({"caminhos": [(90, 90, 510, 510)]}, [100, 100, 500, 500], []),
        ({"caminhos": [(440, 300, 520, 320)], "outras": [(450, 100, 900, 500)]}, [100, 100, 500, 500], []),
        # sem desenho por cima, é uma foto comum
        ({"caminhos": [(400, 300, 550, 320)], "por_cima": 19}, [100, 100, 500, 500], []),
        # a foto dentro de um painel é lida com ele
        (
            {"caminhos": [(400, 300, 550, 320)], "vistas": [(90, 90, 520, 520)]},
            [100, 100, 500, 500],
            [[90, 90, 520, 520]],
        ),
        # a legenda metade dentro é parte do mapa
        ({"vistas": [(450, 200, 550, 260)]}, [100, 100, 550, 500], []),
        # a figura vizinha para o mapa antes dela, com a margem, de cada lado, e nunca menor que a foto
        (
            {"caminhos": [(420, 300, 560, 302)], "vistas": [(540, 250, 700, 350)]},
            [100, 100, 534, 500],
            [[540, 250, 700, 350]],
        ),
        (
            {"caminhos": [(40, 300, 180, 302)], "vistas": [(-100, 250, 60, 350)]},
            [66, 100, 500, 500],
            [[-100, 250, 60, 350]],
        ),
        (
            {"caminhos": [(300, 420, 302, 560)], "vistas": [(250, 540, 350, 700)]},
            [100, 100, 500, 534],
            [[250, 540, 350, 700]],
        ),
        (
            {"caminhos": [(300, 40, 302, 180)], "vistas": [(250, -100, 350, 60)]},
            [100, 66, 500, 500],
            [[250, -100, 350, 60]],
        ),
        (
            {"caminhos": [(420, 300, 560, 302)], "vistas": [(503, 250, 700, 350)]},
            [100, 100, 500, 500],
            [[503, 250, 700, 350]],
        ),
        # a legenda que esse corte deixaria pela metade continua figura própria
        (
            {"vistas": [(300, 460, 400, 540), (100, 530, 500, 700)]},
            [100, 100, 500, 524],
            [[300, 460, 400, 540], [100, 530, 500, 700]],
        ),
        # o rótulo que a borda corta vai junto; o que fica no meio de outra foto, não
        ({"itens": [("Entrada Leste", 480, 300, 60)]}, [100, 100, 540, 500], []),
        ({"itens": [("Entrada Leste", 480, 300, 60)], "outras": [(505, 280, 700, 400)]}, [100, 100, 500, 500], []),
        # o lado que cresceu para antes da linha de texto ao lado, com a margem
        ({"caminhos": [(420, 300, 560, 302)], "itens": [("Texto da coluna", 563, 300, 80)]}, [100, 100, 556, 500], []),
        ({"caminhos": [(40, 300, 180, 302)], "itens": [("Texto da coluna", -43, 300, 80)]}, [44, 100, 500, 500], []),
        ({"caminhos": [(300, 420, 302, 560)], "itens": [("Texto de cima", 250, 563, 80)]}, [100, 100, 500, 556], []),
        ({"caminhos": [(300, 40, 302, 180)], "itens": [("Texto de baixo", 250, 27, 80)]}, [100, 44, 500, 500], []),
    ],
)
def test_mapa_cresce_ate_o_desenho_que_continua_fora_da_foto(entrada, caixa, sobram):
    assert _cresce(**entrada) == (caixa, sobram)
