"""Recortes de figuras construídos pela entrada pública do leitor."""

import pytest
from PIL import Image
from reportlab.pdfgen import canvas

from lince import Leitor


def _desenhos(caminho):
    return [t.caixa for t in Leitor().preparar(caminho).tarefas if t.tipo == "desenho"]


def _cobre(caixa, x, y):
    return caixa[0] <= x <= caixa[2] and caixa[1] <= y <= caixa[3]


def _linhas(c, x, y, textos, tamanho=9, passo=11):
    c.setFont("Helvetica", tamanho)
    for i, texto in enumerate(textos):
        c.drawString(x, y - i * passo, texto)


def test_molduras_proximas_delimitam_cada_figura(tmp_path):
    caminho = tmp_path / "figuras-enquadradas.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    for i, (x, y) in enumerate(((90, 500), (312, 500), (90, 280)), 1):
        c.rect(x, y, 200, 166)
        _linhas(c, x + 8, y + 150, [f"Figure {i}. Título do quadro"])
        c.lines([(x + 22, y + 117, x + 174, y + 55), (x + 22, y + 74, x + 174, y + 127)])
        _linhas(c, x + 8, y + 30, ["Nota: origem do dado", "Última linha do quadro"])
    _linhas(c, 312, 420, ["Prosa da coluna vizinha", "Mais contexto da seção"])
    c.save()

    caixas = _desenhos(caminho)
    assert len(caixas) == 3
    for x, y in ((90, 500), (312, 500), (90, 280)):
        (caixa,) = [g for g in caixas if _cobre(g, x + 20, y + 150)]
        assert _cobre(caixa, x + 20, y + 19)
        assert not _cobre(caixa, 312, 420)


def test_legenda_externa_inteira_sem_atravessar_coluna(tmp_path):
    caminho = tmp_path / "legenda-externa.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.setFillColorRGB(0.3, 0.4, 0.7)
    c.roundRect(319, 345, 217, 168, 4, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    _linhas(
        c,
        312,
        324,
        ["FIG. 2. Detalhes.", "A legenda cobre todos os resultados a partir da amostra usada.", "Fim da legenda."],
    )
    _linhas(c, 52, 346, ["Texto da outra coluna e sua última palavra."])
    _linhas(c, 312, 267, ["Novo parágrafo fora da figura, ainda na coluna direita."])
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 312, 302)
    assert _cobre(caixa, 565, 313)
    assert caixa[0] > 292
    assert caixa[1] > 275


def test_moldura_compacta_em_volta_de_prosa_fica_nativa(tmp_path):
    caminho = tmp_path / "moldura-e-prosa.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.rect(91, 500, 155, 76)
    _linhas(c, 98, 559, ["Observações sobre a viagem", "Próximos passos de revisão", "Organização dos horários"])
    c.save()

    assert not _desenhos(caminho)
    assert "Observações sobre a viagem" in Leitor().ler(caminho).markdown


def test_reune_partes_de_formulario_sem_delimitadores_proprios(tmp_path):
    caminho = tmp_path / "formulario.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.setFillColorRGB(0.8, 0.8, 0.8)
    c.roundRect(35, 80, 515, 320, 4, fill=1, stroke=0)
    c.roundRect(35, 555, 515, 150, 4, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 45, 529, ["Último item da seção inicial", "Dados complementares"], passo=32)
    _linhas(c, 45, 481, ["Informação entre as duas partes"])
    _linhas(c, 45, 457, ["Primeiro item da seção final", "Descrição dos campos"], passo=32)
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 45, 481)
    assert _cobre(caixa, 45, 695) and _cobre(caixa, 45, 96)


def _poligono(c, x, y, w, h):
    p = c.beginPath()
    p.moveTo(x, y + h * 0.5)
    p.lineTo(x + w * 0.45, y + h)
    p.lineTo(x + w, y + h * 0.7)
    p.lineTo(x + w * 0.8, y)
    p.lineTo(x + w * 0.3, y + h * 0.2)
    p.close()
    c.drawPath(p)


def test_grafico_compacto_atras_de_texto_e_painel_de_fundo(tmp_path):
    caminho = tmp_path / "painel-e-grafico.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.setFillColorRGB(0.9, 0.9, 0.9)
    c.rect(38, 46, 524, 704, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 56, 480, [f"Prosa nativa no painel, linha {i}." for i in range(8)], passo=27)
    for i in range(3):
        _poligono(c, 120 + 3 * i, 590 + 3 * i, 101 - 6 * i, 94 - 6 * i)
        _poligono(c, 390 + 3 * i, 590 + 3 * i, 101 - 6 * i, 94 - 6 * i)
    _linhas(c, 75, 705, ["Gráfico 2.1 – Radar de medidas"])
    _linhas(c, 99, 671, ["Série A", "Série B", "Série C"], tamanho=7)
    _linhas(c, 73, 569, ["Nota: primeiros dados", "com descrição mais longa para a segunda linha", "e fim."], 7, 9)
    c.rect(380, 310, 70, 70, stroke=1, fill=0)
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 75, 705)
    assert _cobre(caixa, 73, 551)
    assert not _cobre(caixa, 390, 610)
    resultado = Leitor().ler(caminho)
    assert "Prosa nativa no painel" in resultado.markdown


def test_painel_preenchido_e_unico_elemento_grafico(tmp_path):
    caminho = tmp_path / "forma-colorida.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.setFillColorRGB(0.1, 0.4, 0.7)
    c.rect(50, 70, 500, 660, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 56, 748, ["Amostra da cor aplicada ao produto."])
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 70, 400) and _cobre(caixa, 535, 400)


def test_panorama_separa_mapa_e_colunas_laterais(tmp_path):
    caminho = tmp_path / "panorama.pdf"
    raster = tmp_path / "mapa.png"
    Image.new("RGB", (200, 140), "lightblue").save(raster)
    c = canvas.Canvas(str(caminho), pagesize=(1600, 500))
    c.drawImage(str(raster), 90, 0, 790, 500)
    c.setFillColorRGB(0.9, 0.9, 0.85)
    c.rect(880, 0, 720, 500, fill=1, stroke=0)
    c.setFillColorRGB(0.13, 0.3, 0.45)
    c.rect(0, 0, 90, 500, fill=1, stroke=0)
    c.setFillColorRGB(1, 1, 1)
    _linhas(c, 10, 380, ["Aviso lateral."], tamanho=8)
    for x in (892, 1250):
        c.setFillColorRGB(0.3, 0.3, 0.3)
        c.roundRect(x, 470, 336, 16, 3, fill=1, stroke=0)
        c.setFillColorRGB(1, 1, 1)
        _linhas(c, x + 3, 473, ["Painel de informações"])
        c.setFillColorRGB(0, 0, 0)
        _linhas(c, x + 3, 450, ["Conteúdo da coluna", "Fim das informações"])
    c.save()

    leitor = Leitor()
    plano = leitor.preparar(caminho)
    (mapa,) = [t.caixa for t in plano.tarefas if t.tipo == "imagem"]
    paineis = [t.caixa for t in plano.tarefas if t.tipo == "desenho"]
    assert mapa[0] == 0 and 880 <= mapa[2] < 892
    assert len(paineis) == 2
    for x in (895, 1253):
        (caixa,) = [g for g in paineis if _cobre(g, x, 473)]
        assert _cobre(caixa, x, 439)
    assert "Aviso lateral." in leitor.concluir(plano, {}).markdown


def test_faixa_ilustrada_de_rodape_divide_a_figura_sem_perder_aviso(tmp_path):
    caminho = tmp_path / "mapa-com-faixa.pdf"
    raster = tmp_path / "promocional.png"
    Image.new("RGB", (80, 40), "lightblue").save(raster)
    c = canvas.Canvas(str(caminho), pagesize=(840, 600))
    c.setFillColorRGB(0.2, 0.2, 0.6)
    c.rect(0, 0, 840, 100, stroke=0, fill=1)
    c.drawImage(str(raster), 450, 0, 190, 100)
    c.setFillColorRGB(0.8, 0.8, 0.8)
    c.roundRect(5, 104, 830, 490, 8, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    _linhas(c, 65, 569, ["Título do mapa"])
    _linhas(c, 65, 111, ["Aviso de uso do mapa"])
    _linhas(c, 65, 48, ["Texto da faixa ilustrada"])
    c.save()

    tarefas = Leitor().preparar(caminho).tarefas
    (mapa,) = [t.caixa for t in tarefas if t.tipo == "desenho"]
    (faixa,) = [t.caixa for t in tarefas if t.tipo == "imagem"]
    assert mapa[1] == faixa[3] == 100
    assert _cobre(mapa, 65, 111) and _cobre(mapa, 65, 569)
    assert _cobre(faixa, 65, 48) and not _cobre(faixa, 65, 111)


@pytest.mark.parametrize("com_clip", [True, False])
def test_residuo_so_e_descartado_se_nao_pinta_fora_do_quadro(tmp_path, com_clip):
    caminho = tmp_path / "limite-de-pintura.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.rect(250, 360, 235, 210)
    _linhas(c, 259, 550, ["Figure 1. Medição de pressão"])
    _linhas(c, 259, 384, ["Dados revisados", "Fim do quadro"])
    c.saveState()
    if com_clip:
        recorte = c.beginPath()
        recorte.rect(260, 394, 210, 145)
        c.clipPath(recorte, stroke=0, fill=0)
    c.setLineWidth(2)
    p = c.beginPath()
    p.moveTo(267, 300)
    p.lineTo(314, 512)
    p.lineTo(397, 425)
    p.lineTo(461, 657)
    c.drawPath(p)
    c.restoreState()
    c.save()

    caixas = _desenhos(caminho)
    assert len(caixas) == (1 if com_clip else 2)
    assert any(_cobre(g, 259, 550) and _cobre(g, 259, 373) for g in caixas)


def test_rotulos_alinhados_acima_do_diagrama_com_legenda_abaixo(tmp_path):
    caminho = tmp_path / "arquiteturas.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    c.lines([(70, 405, 250, 620), (74, 618, 238, 420)])
    for x, nome in [(79, "VGG-19"), (132, "34 camadas"), (196, "Residual")]:
        _linhas(c, x, 637, [nome], tamanho=7)
        _linhas(c, x, 626, ["entrada"], tamanho=5)
    _linhas(c, 58, 390, ["Figure 3. Arquiteturas", "Legenda completa do desenho."])
    _linhas(c, 317, 630, ["Prosa da coluna que não entra no recorte."])
    c.save()
    (cx,) = _desenhos(caminho)
    assert _cobre(cx, 81, 638) and _cobre(cx, 211, 638) and cx[2] < 317


def test_moldura_com_titulo_nao_adota_titulo_da_moldura_de_baixo(tmp_path):
    caminho = tmp_path / "quadros.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(600, 800))
    for i, (x, y, largura) in enumerate(((70, 530, 405), (70, 355, 194)), 1):
        c.rect(x, y, largura, 155)
        _linhas(c, x + 7, y + 142, [f"Figure {i}. Quadro"])
        c.line(x + 12, y + 52, x + largura - 12, y + 116)
        _linhas(c, x + 7, y + 24, ["Note: origem da medida", "fim da nota."])
    c.save()
    caixas = _desenhos(caminho)
    cima = next(cx for cx in caixas if _cobre(cx, 88, 673))
    assert len(caixas) == 2 and not _cobre(cima, 91, 498)


def test_divisao_em_paineis_custa_linear_em_objetos_e_largura():
    """20 mil objetos numa faixa de 14.400 pt: cada objeto marca o começo e o fim, não cada ponto da largura (eram
    segundos sem interrupção). A divisão continua a mesma."""
    import time
    from types import SimpleNamespace

    from lince.pdf_figuras import paineis_lado_a_lado

    caixas = [[k % 4000, 0, k % 4000 + 3000, 10] for k in range(10_000)]  # objetos largos: 3 mil pt cada
    caixas += [[7400 + k % 4000, 0, 7400 + k % 4000 + 3000, 10] for k in range(10_000)]
    itens = [SimpleNamespace(x=x, y=5, width=20, text="Título") for x in (3000, 10000)]
    inicio = time.perf_counter()

    paineis = paineis_lado_a_lado(caixas, [0, 0, 14400, 10], itens)

    assert time.perf_counter() - inicio < 1
    assert [round(a) for a, _ in paineis] == [0, 7200]


def _fundo_com_titulo(c, x0, y0):
    c.setFillColorRGB(0.95, 0.95, 0.95)
    c.rect(x0, y0, 522 - x0, 539 - y0, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(x0 + 2, 530, "Figure 2. Prevalência por grupo: 2021-2023")
    c.setFillColorRGB(0.1, 0.2, 0.4)
    for k, largura in enumerate((300, 310, 220, 290)):
        c.rect(130, 260 + k * 60, largura, 30, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)


def test_figura_sobre_fundo_preenchido_com_titulo_dentro_nao_leva_a_prosa_vizinha(tmp_path):
    """Os boletins do CDC: o título, o gráfico e as notas sobre um fundo preenchido (sem traço), com a prosa logo
    acima e abaixo. A caixa da linha do título passa do topo do fundo; o recorte fica no fundo, sem o fim curto do
    parágrafo de cima, o cabeçalho corrido (rótulos curtos em fileira) nem o título da seção de baixo; as notas sem
    prefixo logo abaixo do fundo, numa fonte menor que a da prosa, entram."""
    caminho = tmp_path / "fundo-preenchido.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    _linhas(
        c, 90, 586, ["Prosa da seção que termina logo acima do gráfico, com mais palavras."] * 2, tamanho=10, passo=14
    )
    _linhas(c, 90, 562, ["fim do parágrafo."], tamanho=10)
    for x, texto in ((170, "NCHS Data Brief"), (290, "No. 508"), (350, "Setembro de 2024")):
        _linhas(c, x, 548, [texto], tamanho=8)
    _fundo_com_titulo(c, 88, 184)
    _linhas(c, 90, 195, ["NOTE: estimativas ajustadas por idade.", "SOURCE: pesquisa nacional."], tamanho=6, passo=7)
    notas = [
        "¹ Diferença significativa em relação ao grupo de 20 a 39 anos, com p < 0,05 em cada uma das regiões do país.",
        "² Inclui só a parte reembolsável do crédito, sem os benefícios pagos em espécie aos domicílios mais pobres.",
    ]
    _linhas(c, 90, 177, notas, tamanho=6, passo=7)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(90, 150, "Summary")
    _linhas(
        c, 90, 130, ["Fontes de energia renovável cresceram no período, com mais palavras."] * 2, tamanho=10, passo=14
    )
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 100, 533) and _cobre(caixa, 100, 189) and _cobre(caixa, 300, 171)
    assert caixa[3] < 546 and caixa[1] > 160


def test_figura_sobre_fundo_preenchido_leva_escala_categorias_e_notas_de_fora_do_fundo(tmp_path):
    """O fundo atrás do título e das barras, com a escala à esquerda, a legenda à direita, as categorias (uma longa), o
    título do eixo sozinho, as notas e a legenda larga embaixo, fora dele: o recorte continua levando os rótulos."""
    caminho = tmp_path / "rotulos-fora-do-fundo.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    _fundo_com_titulo(c, 108, 220)
    for k, valor in enumerate(("0", "50", "100", "150")):
        _linhas(c, 88, 262 + k * 60, [valor], tamanho=7)
    _linhas(c, 150, 210, ["Grupo A"], tamanho=7)
    _linhas(c, 300, 210, ["Ensino médio ou menos que isso"], tamanho=7)
    _linhas(c, 300, 201, ["Percentual"], tamanho=7)
    _linhas(c, 530, 400, ["Mais de 50 no censo"], tamanho=7)
    _linhas(c, 200, 168, ["■ Homens de 20 a 39 anos ■ Homens de 40 a 59 anos ■ Homens de 60 anos ou mais"], tamanho=7)
    nota = [
        "NOTE: estimativas ajustadas por idade pelo método direto, com a população do censo de 2000 por faixa etária,",
        "por sexo e por região, com os pesos da amostra e os intervalos de confiança de 95% em cada um dos grupos.",
        "SOURCE: pesquisa nacional.",
    ]
    _linhas(c, 110, 192, nota, tamanho=6, passo=7)
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 90, 263) and _cobre(caixa, 155, 211) and _cobre(caixa, 112, 179) and _cobre(caixa, 330, 186)
    assert _cobre(caixa, 395, 211) and _cobre(caixa, 305, 202) and _cobre(caixa, 535, 401) and _cobre(caixa, 450, 170)


def test_legenda_que_comeca_no_fundo_e_continua_abaixo_vai_inteira_sem_a_prosa(tmp_path):
    caminho = tmp_path / "legenda-transborda.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    c.setFillColorRGB(0.95, 0.95, 0.95)
    c.rect(88, 306, 434, 233, fill=1, stroke=0)
    c.setFillColorRGB(0.1, 0.2, 0.4)
    for k, largura in enumerate((300, 220, 290)):
        c.rect(130, 380 + k * 50, largura, 30, fill=1, stroke=0)
    c.setFillColorRGB(0, 0, 0)
    legenda = [
        "Figure 3. Taxa por região, com estimativas ajustadas por idade, por sexo e por grupo",
        "de escolaridade, com intervalos de confiança de 95% e a fonte da pesquisa domiciliar",
        "do instituto.",
    ]
    _linhas(c, 92, 312, legenda, tamanho=9, passo=11)
    _linhas(c, 90, 250, ["Prosa da seção seguinte, que começa abaixo da legenda da figura."] * 2, tamanho=10, passo=14)
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 95, 291) and caixa[1] > 262


def test_escala_densa_na_margem_da_prosa_continua_no_recorte(tmp_path):
    """A escala fora do fundo, alinhada à margem do parágrafo que começa logo abaixo do zero: a fonte menor não emenda
    a escala na prosa."""
    caminho = tmp_path / "escala-na-margem.pdf"
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    _fundo_com_titulo(c, 108, 255)
    _linhas(c, 90, 368, [str(v) for v in range(100, -1, -10)], tamanho=7, passo=11)
    _linhas(
        c, 90, 246, ["Prosa da seção seguinte, que começa logo abaixo da escala do gráfico."] * 2, tamanho=10, passo=14
    )
    c.save()

    (caixa,) = _desenhos(caminho)
    assert _cobre(caixa, 92, 369) and _cobre(caixa, 92, 259) and caixa[1] > 240


def test_prosa_fora_do_fundo_custa_linear_nas_linhas():
    """Oito colunas de 330 linhas curtas na mesma margem, cada uma emendada numa linha larga embaixo: um trecho por
    margem, não uma passada por linha (eram 14 s por página)."""
    import time

    from lince.pdf_figuras import _prosa

    corrida = {}
    for coluna in range(8):
        x = 10 + coluna * 120
        corrida[(x, 0, x + 900, 10)] = True
        for k in range(1, 331):
            corrida[(x, k * 11, x + 20, k * 11 + 10)] = False
    inicio = time.perf_counter()

    prosa = _prosa(corrida, 1000, 10, lambda: None)

    assert time.perf_counter() - inicio < 0.5
    assert len(prosa) == len(corrida)
