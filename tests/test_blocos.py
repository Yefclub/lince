"""estrutura.blocos: cada pedaço do documento com o trecho dele no Markdown e, no PDF, a página e a caixa."""

import io

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

import lince

PARAGRAFO = [
    "As vendas do trimestre cresceram em todas as regiões, puxadas pelo varejo",
    "do Sul, que abriu duas lojas novas e dobrou o horário de atendimento.",
]
OUTRO = [
    "No Norte, a alta veio das vendas pela internet, que já passam de um terço",
    "do faturamento da região e devem crescer de novo no próximo trimestre.",
]


def _linhas(c, x, y, textos, tamanho=11, passo=14, fonte="Helvetica"):
    c.setFont(fonte, tamanho)
    for k, texto in enumerate(textos):
        c.drawString(x, y - k * passo, texto)


def _foto(cor="red"):
    imagem = io.BytesIO()
    Image.new("RGB", (400, 250), cor).save(imagem, "PNG")
    return ImageReader(io.BytesIO(imagem.getvalue()))


def _relatorio(caminho, foto=False):
    c = canvas.Canvas(str(caminho), pagesize=(612, 792))
    _linhas(c, 72, 720, ["Relatório de vendas"], 20, fonte="Helvetica-Bold")
    _linhas(c, 72, 680, PARAGRAFO)
    if foto:
        c.drawImage(_foto(), 72, 380, 400, 250)
    _linhas(c, 72, 330, OUTRO)
    c.save()
    return caminho


def _texto(r, bloco):
    a, b = bloco["trecho"]
    return r.markdown[a:b]


def test_blocos_do_pdf_trazem_o_trecho_e_a_caixa_do_texto(tmp_path):
    leitor = lince.Leitor()
    plano = leitor.preparar(_relatorio(tmp_path / "r.pdf"))
    r = leitor.concluir(plano, {})

    blocos = r.estrutura["blocos"]

    assert [(b["tipo"], b["origem"], b["estado"], b["pagina"]) for b in blocos] == [
        ("titulo", "nativo", "lida", 1),
        ("texto", "nativo", "lida", 1),
        ("texto", "nativo", "lida", 1),
    ]
    assert [b["ordem"] for b in blocos] == [1, 2, 3]
    titulo, primeiro, segundo = (_texto(r, b) for b in blocos)
    assert "Relatório de vendas" in titulo and titulo.startswith("#")
    assert primeiro.startswith("As vendas do trimestre") and primeiro.endswith("horário de atendimento.")
    assert segundo.startswith("No Norte") and segundo.endswith("próximo trimestre.")
    # a caixa é a das linhas na página: de cima para baixo, de 0 a 1
    x0, y0, x1, y1 = blocos[2]["caixa"]
    assert x0 == pytest.approx(72 / 612, abs=0.01)
    assert y0 == pytest.approx((792 - 330 - 11) / 792, abs=0.01)
    assert y1 == pytest.approx((792 - 316) / 792, abs=0.01)
    assert 0.6 < x1 < 1
    assert blocos[0]["caixa"][1] < blocos[1]["caixa"][1] < blocos[2]["caixa"][1]


@pytest.mark.parametrize(
    ("resposta", "estado"),
    [
        ("Gráfico de barras: Norte 42, Sul 30.", "lida"),
        ("Gráfico de barras: Norte ≈ 42.", "estimado"),
        ("Gráfico de barras: Norte [ilegível].", "ilegivel"),
        ("", "nao_lida"),
        (None, "nao_lida"),
    ],
)
def test_leitura_da_ia_vira_um_bloco_com_o_trecho_dela(tmp_path, resposta, estado):
    leitor = lince.Leitor()
    plano = leitor.preparar(_relatorio(tmp_path / "r.pdf", foto=True))
    (tarefa,) = plano.tarefas
    r = leitor.concluir(plano, {} if resposta is None else {tarefa.id: resposta})

    blocos = r.estrutura["blocos"]
    (ia,) = [b for b in blocos if b["origem"] == "visao"]

    assert [b["tipo"] for b in blocos] == ["titulo", "texto", "imagem", "texto"]
    assert (ia["estado"], ia["tarefa"], ia["pagina"]) == (estado, tarefa.id, 1)
    texto = _texto(r, ia)
    if resposta:
        assert texto == f"<!-- lido pela IA: {tarefa.id} -->\n{resposta}"
    else:
        assert "pendente" in texto and texto in r.markdown
    # a caixa da leitura é a do recorte, a mesma área que imagens_das_paginas lê do PDF
    x0, y0, x1, y1 = ia["caixa"]
    assert x0 <= 72 / 612 + 0.01 and x1 >= 472 / 612 - 0.01
    assert y0 <= (792 - 630) / 792 + 0.01 and y1 >= (792 - 380) / 792 - 0.01
    trechos = [b["trecho"] for b in blocos]
    assert all(a[1] <= b[0] for a, b in zip(trechos, trechos[1:], strict=False))  # na ordem, sem sobrepor


def test_leitura_pela_ia_do_lince_tambem_traz_os_blocos(tmp_path):
    ia = lince.FuncaoLeitor(lambda imagem, instrucao: "Foto vermelha, sem texto.")

    r = lince.Leitor(ia=ia).ler(_relatorio(tmp_path / "r.pdf", foto=True))

    (bloco,) = [b for b in r.estrutura["blocos"] if b["origem"] == "visao"]
    assert bloco["estado"] == "lida" and _texto(r, bloco).endswith("Foto vermelha, sem texto.")


def test_rodape_corrido_vira_bloco_sem_trecho_no_fim_da_pagina(tmp_path):
    p = tmp_path / "anual.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    for n in range(1, 5):
        _linhas(c, 72, 700, [f"Resultados da unidade {n} no ano, com as metas cumpridas.", *PARAGRAFO, *OUTRO])
        _linhas(c, 500, 40, [f"Página {n} de 4"], 8)
        c.showPage()
    c.save()
    leitor = lince.Leitor()
    r = leitor.concluir(leitor.preparar(p), {})

    assert "Página 1 de 4" not in r.markdown and "Página # de 4" in r.metadados["cabeçalho/rodapé"]
    blocos = r.estrutura["blocos"]
    rodapes = [b for b in blocos if b["trecho"] is None]
    assert [b["pagina"] for b in rodapes] == [1, 2, 3, 4]
    for b in rodapes:
        assert b["caixa"][1] > 0.9  # embaixo da página
        da_pagina = [x for x in blocos if x["pagina"] == b["pagina"]]
        assert da_pagina[-1] is b  # depois do corpo da página
    assert [b["ordem"] for b in blocos] == list(range(1, len(blocos) + 1))


def test_paginas_e_blocos_dividem_o_markdown(tmp_path):
    p = tmp_path / "duas.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 700, PARAGRAFO)
    c.showPage()
    _linhas(c, 72, 700, OUTRO)
    c.save()
    leitor = lince.Leitor()
    r = leitor.concluir(leitor.preparar(p), {})

    primeira, segunda = r.estrutura["inicio_das_paginas"]
    assert primeira["fim"] == segunda["inicio"] and segunda["fim"] == len(r.markdown)
    for b in r.estrutura["blocos"]:
        pagina = (primeira, segunda)[b["pagina"] - 1]
        assert pagina["inicio"] <= b["trecho"][0] < b["trecho"][1] <= pagina["fim"]


def test_texto_repetido_na_pagina_fica_sem_caixa(tmp_path):
    """O mesmo parágrafo duas vezes na página não tem como saber qual é qual: sem caixa, nunca a do outro."""
    p = tmp_path / "repetido.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 700, PARAGRAFO)
    _linhas(c, 72, 600, OUTRO)
    _linhas(c, 72, 300, PARAGRAFO)
    c.save()
    leitor = lince.Leitor()
    r = leitor.concluir(leitor.preparar(p), {})

    caixas = {_texto(r, b)[:12]: b["caixa"] for b in r.estrutura["blocos"]}
    assert len(r.estrutura["blocos"]) == 3
    assert caixas["As vendas do"] is None
    assert caixas["No Norte, a "] is not None


@pytest.mark.parametrize("rotacao", [0, 90, 180, 270])
def test_caixa_da_leitura_na_pagina_girada_le_a_mesma_area(tmp_path, rotacao):
    """A caixa é a da página exibida: lida com imagens_das_paginas(regiao=…), mostra a foto que a IA leu."""
    import pypdfium2 as pdfium

    reto = tmp_path / "reto.pdf"
    c = canvas.Canvas(str(reto), pagesize=(612, 792))
    _linhas(c, 72, 740, ["Inspeção do pátio, com a foto do lado esquerdo e do alto da página."])
    c.drawImage(_foto("blue"), 72, 450, 260, 160)
    c.save()
    girado = tmp_path / "girado.pdf"
    doc = pdfium.PdfDocument(str(reto))
    doc[0].set_rotation(rotacao)
    doc.save(str(girado))
    doc.close()
    leitor = lince.Leitor()
    r = leitor.concluir(leitor.preparar(girado), {})
    (foto,) = [b for b in r.estrutura["blocos"] if b["origem"] == "visao"]

    imagem = Image.open(io.BytesIO(lince.imagens_das_paginas(girado, [1], 400, regiao=tuple(foto["caixa"]))[1]))
    vermelho, verde, azul = imagem.convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))
    assert azul > 200 and vermelho < 60 and verde < 60  # a área é a foto azul, não o branco ao lado dela


def test_posicao_que_nao_se_confirma_deixa_a_lista_de_fora(tmp_path):
    """A linha só com "\\" no fim de uma leitura sai na limpeza do Markdown e muda o texto em volta da marca de
    posição: sem a posição confirmada, nenhum bloco sai com trecho errado, e o Markdown é o mesmo."""
    leitor = lince.Leitor()
    plano = leitor.preparar(_relatorio(tmp_path / "r.pdf", foto=True))
    (tarefa,) = plano.tarefas

    r = leitor.concluir(plano, {tarefa.id: "Foto vermelha.\n\\"})

    assert "blocos" not in r.estrutura
    assert "Foto vermelha." in r.markdown and "\\" not in r.markdown


def test_blocos_da_apresentacao_levam_o_slide(tmp_path):
    from pptx import Presentation
    from pptx.util import Inches

    p = tmp_path / "deck.pptx"
    imagem = tmp_path / "foto.png"
    Image.new("RGB", (300, 200), "green").save(imagem)
    deck = Presentation()
    for n in (1, 2):
        slide = deck.slides.add_slide(deck.slide_layouts[5])
        slide.shapes.title.text = f"Resultado {n}"
        if n == 2:
            slide.shapes.add_picture(str(imagem), Inches(1), Inches(2))
    deck.save(p)
    leitor = lince.Leitor()
    plano = leitor.preparar(p)
    (tarefa,) = plano.tarefas
    r = leitor.concluir(plano, {tarefa.id: "Foto verde."})

    blocos = r.estrutura["blocos"]
    assert [(b["slide"], b["tipo"], b["origem"]) for b in blocos] == [
        (1, "titulo", "nativo"),
        (2, "titulo", "nativo"),
        (2, "imagem", "visao"),
    ]
    assert _texto(r, blocos[2]).endswith("Foto verde.") and "caixa" not in blocos[2]
    inicio, fim = r.estrutura["inicio_dos_slides"][1]["inicio"], r.estrutura["inicio_dos_slides"][1]["fim"]
    assert inicio < blocos[1]["trecho"][0] and blocos[2]["trecho"][1] <= fim == len(r.markdown)


def test_blocos_da_planilha_levam_a_aba(tmp_path):
    from openpyxl import Workbook

    p = tmp_path / "vendas.xlsx"
    wb = Workbook()
    wb.active.title = "Norte"
    wb.active.append(["Mês", "Vendas"])
    wb.active.append(["Janeiro", 10])
    sul = wb.create_sheet("Sul")
    sul.append(["Mês", "Vendas"])
    sul.append(["Janeiro", 20])
    wb.save(p)

    r = lince.Leitor().ler(p)

    assert [(b["aba"], b["tipo"]) for b in r.estrutura["blocos"]] == [
        ("Norte", "titulo"),
        ("Norte", "tabela"),
        ("Sul", "titulo"),
        ("Sul", "tabela"),
    ]
    assert "Janeiro | 20" in _texto(r, r.estrutura["blocos"][3])


def test_pagina_com_linhas_que_comecam_igual_nao_prende_a_montagem(tmp_path):
    """Duas páginas com 1.999 linhas cada, todas começando com "abc": a busca da caixa varria todas as linhas do mesmo
    começo a cada passo (3 s por página na montagem, que não olha prazo). O índice pelo texto inteiro acha a linha
    numa consulta."""
    import time

    p = tmp_path / "hostil.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    for pg in range(2):
        c.setFont("Helvetica", 3)
        for k in range(1999):
            coluna, linha = divmod(k, 200)
            c.drawString(10 + coluna * 60, 780 - linha * 3.8, f"abc{pg:04d}{k:05d}")
        c.showPage()
    c.save()
    leitor = lince.Leitor()
    plano = leitor.preparar(p)
    inicio = time.perf_counter()

    r = leitor.concluir(plano, {})

    assert time.perf_counter() - inicio < 2
    assert r.estrutura["blocos"]


def test_linhas_alem_do_teto_do_documento_ficam_sem_caixa_e_marcadas(tmp_path, monkeypatch):
    """O plano do modo tarefas leva as linhas de cada página: acima do teto do documento, as páginas seguintes ficam
    sem elas (sem caixa), o plano não passa do limite e `caixas_cortadas` avisa."""
    from lince import blocos as modulo

    monkeypatch.setattr(modulo, "LINHAS_DOCUMENTO_MAX", 6)
    p = tmp_path / "duas.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 700, PARAGRAFO)
    c.showPage()
    _linhas(c, 72, 700, OUTRO + PARAGRAFO + OUTRO)
    c.save()
    leitor = lince.Leitor()
    plano = leitor.preparar(p)

    r = leitor.concluir(plano, {})

    assert [len(pg.get("linhas", [])) for pg in plano.estado["paginas"]] == [2, 0]
    caixas = {b["pagina"]: b["caixa"] for b in r.estrutura["blocos"]}
    assert caixas[1] is not None and caixas[2] is None
    assert r.estrutura["caixas_cortadas"] is True


def test_texto_girado_repetido_deixa_as_duas_copias_sem_caixa(tmp_path):
    """A mesma frase na horizontal e girada na margem: a cópia girada não tem caixa confiável, e nenhum bloco com a
    frase pode ficar com a caixa da horizontal."""
    p = tmp_path / "girado.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    _linhas(c, 72, 700, ["Variação anual da produção de grãos"], 16, fonte="Helvetica-Bold")
    _linhas(c, 72, 660, PARAGRAFO)
    c.saveState()
    c.translate(40, 300)
    c.rotate(90)
    _linhas(c, 0, 0, ["Variação anual da produção de grãos"], 16, fonte="Helvetica-Bold")
    c.restoreState()
    c.save()
    leitor = lince.Leitor()
    r = leitor.concluir(leitor.preparar(p), {})

    frase = [b for b in r.estrutura["blocos"] if "Variação anual" in _texto(r, b)]
    assert frase and all(b["caixa"] is None for b in frase)
    assert any(b["caixa"] for b in r.estrutura["blocos"] if "vendas do trimestre" in _texto(r, b))


def test_caixa_nao_sai_do_texto_que_so_existe_sem_posicao():
    """O bloco que se forma também no texto sem caixa confiável (girado, sem largura) fica sem caixa."""
    from lince.blocos import _Pagina

    linhas = [["variacaoanual", 72, 700, 300, 716]]

    assert _Pagina(linhas).caixa("variacaoanual", [10_000]) is not None
    assert _Pagina(linhas, fora="graficovariacaoanual").caixa("variacaoanual", [10_000]) is None


def _plano_sintetico(md, linhas, **extra):
    return {"tipo": "pdf", "paginas": [{"i": 0, "tamanho": [612, 792], "linhas": linhas}]} | extra


def _estrutura_pdf(md):
    from lince.estrutura import secoes

    return secoes(md, pdf=True)


def test_dois_blocos_que_usam_a_mesma_linha_ficam_sem_caixa():
    """O mesmo parágrafo duas vezes no texto e uma só na página: a linha não é de nenhum dos dois com certeza."""
    from lince.blocos import blocos

    md = "<!-- página 1 · nativa -->\n\nPrazo de entrega.\n\nOutro assunto.\n\nPrazo de entrega.\n"
    linhas = [["prazodeentrega", 72, 700, 200, 712], ["outroassunto", 72, 680, 200, 692]]

    lista, _, _ = blocos(md, _plano_sintetico(md, linhas), {}, [], None, _estrutura_pdf(md))

    assert [b["caixa"] is None for b in lista] == [True, False, True]


def test_cerca_aberta_no_texto_nativo_nao_engole_as_paginas_seguintes(tmp_path):
    """Uma linha "```" sem fecho na página 1: a marca da página seguinte fecha a cerca, como em `estrutura.secoes`, e
    cada página tem os blocos dela."""
    p = tmp_path / "cerca.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    c.setFont("Courier", 11)
    c.drawString(72, 740, "Exemplo de uso no terminal:")
    c.drawString(72, 700, "```")
    c.drawString(72, 686, "lince ler arquivo.pdf")
    c.showPage()
    c.setFont("Helvetica", 11)
    c.drawString(72, 740, "Segunda página, com outro assunto e um parágrafo próprio.")
    c.drawString(72, 600, "Mais abaixo, um segundo parágrafo da mesma página, separado do primeiro.")
    c.showPage()
    c.setFont("Helvetica", 11)
    c.drawString(72, 740, "Terceira página, que também tem o seu parágrafo de texto.")
    c.save()
    leitor = lince.Leitor()
    r = leitor.concluir(leitor.preparar(p), {})

    paginas = r.estrutura["inicio_das_paginas"]
    assert {b["pagina"] for b in r.estrutura["blocos"]} == {1, 2, 3}
    # fora da cerca, a linha em branco volta a separar: os dois parágrafos da página 2 são dois blocos
    assert [_texto(r, b)[:12] for b in r.estrutura["blocos"] if b["pagina"] == 2] == ["Segunda pági", "Mais abaixo,"]
    for b in r.estrutura["blocos"]:
        pagina = paginas[b["pagina"] - 1]
        assert pagina["inicio"] <= b["trecho"][0] < b["trecho"][1] <= pagina["fim"]


def test_grafico_e_nota_da_planilha_nao_herdam_a_ultima_aba(tmp_path):
    """O gráfico e as notas entram depois de todas as abas: não são da última."""
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.comments import Comment

    p = tmp_path / "abas.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Norte"
    for linha in [["Mês", "Valor"], ["jan", 1], ["fev", 3]]:
        ws.append(linha)
    ws["B2"].comment = Comment("Valor revisado pela diretoria", "Ana")
    grafico = BarChart()
    grafico.title = "Vendas do Norte"
    grafico.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    grafico.set_categories(Reference(ws, min_col=1, min_row=2, max_row=3))
    ws.add_chart(grafico, "D2")
    sul = wb.create_sheet("Sul")
    sul.append(["Mês", "Valor"])
    sul.append(["jan", 2])
    wb.save(p)

    r = lince.Leitor().ler(p)

    blocos = r.estrutura["blocos"]
    assert [b.get("aba") for b in blocos if _texto(r, b).startswith("| Mês")] == ["Norte", "Sul"]
    extras = [b for b in blocos if "Vendas do Norte" in _texto(r, b) or "revisado pela diretoria" in _texto(r, b)]
    assert len(extras) == 2 and all("aba" not in b for b in extras)


def test_texto_do_documento_que_imita_a_marca_de_slide_nao_vira_slide(tmp_path):
    from docx import Document

    p = tmp_path / "imita.docx"
    doc = Document()
    doc.add_paragraph("<!-- slide 7 -->")
    doc.add_paragraph("Parágrafo comum do documento.")
    doc.save(p)

    r = lince.Leitor().ler(p)

    textos = [_texto(r, b) for b in r.estrutura["blocos"]]
    assert any("slide 7" in t for t in textos)
    assert all("slide" not in b for b in r.estrutura["blocos"])


@pytest.mark.parametrize(
    "texto, modo, estado",
    [("x ≈ 2", "formula", "lida"), ("cerca de ≈ 2 mil", "imagem", "estimado"), ("[ilegível]", "imagem", "ilegivel")],
)
def test_estado_da_leitura(texto, modo, estado):
    """Na fórmula, ≈ é o símbolo; fora dela, valor estimado."""
    from lince.blocos import _estado

    assert _estado(texto, modo) == estado


def test_detalhe_ampliado_e_leitura_repetida_no_bloco():
    """O detalhe ampliado de um scan é figura; a leitura repetida (a mesma imagem em outro lugar) tem o estado da
    leitura que a leu."""
    from lince.blocos import blocos

    md = "<!-- página 1 · regioes -->\n\nFoto.\n\nFoto.\n\nDetalhe.\n"
    a, b, d = md.index("Foto."), md.rindex("Foto."), md.index("Detalhe.")
    plano = _plano_sintetico(md, []) | {
        "iguais": {"t2": "t1"},
        "tarefas_originais": [{"id": "t1"}, {"id": "t2"}, {"id": "t3", "detalhe": True}],
        "posicoes": [{"id": "t1", "modo": "imagem"}, {"id": "t2", "modo": "imagem"}, {"id": "t3", "modo": "imagem"}],
    }
    leituras = [
        {"tarefa": "t1", "inicio": a, "fim": a + 5},
        {"tarefa": "t2", "inicio": b, "fim": b + 5},
        {"tarefa": "t3", "inicio": d, "fim": d + 8},
    ]

    lista, _, _ = blocos(md, plano, {"t1": "Foto.", "t3": "Detalhe."}, leituras, None, _estrutura_pdf(md))

    assert [(x["tarefa"], x["tipo"], x["estado"]) for x in lista] == [
        ("t1", "imagem", "lida"),
        ("t2", "imagem", "lida"),
        ("t3", "figura", "lida"),
    ]


def test_blocos_alem_do_teto_param_e_marcam_o_corte(tmp_path, monkeypatch):
    from lince import blocos as modulo

    monkeypatch.setattr(modulo, "BLOCOS_MAX", 2)
    leitor = lince.Leitor()

    r = leitor.concluir(leitor.preparar(_relatorio(tmp_path / "r.pdf")), {})

    assert len(r.estrutura["blocos"]) == 2 and r.estrutura["blocos_cortados"] is True


def test_pagina_alem_do_teto_de_linhas_fica_sem_caixas(tmp_path, monkeypatch):
    from lince import blocos as modulo

    monkeypatch.setattr(modulo, "LINHAS_MAX", 4)  # o relatório tem 5 linhas
    leitor = lince.Leitor()

    r = leitor.concluir(leitor.preparar(_relatorio(tmp_path / "r.pdf")), {})

    assert r.estrutura["blocos"] and all(b["caixa"] is None for b in r.estrutura["blocos"])


def test_bloco_alem_do_teto_de_passos_fica_sem_caixa(tmp_path, monkeypatch):
    from lince import blocos as modulo

    monkeypatch.setattr(modulo, "PASSOS_MAX", 2)  # o título cabe (uma linha), o parágrafo de duas linhas não
    leitor = lince.Leitor()

    r = leitor.concluir(leitor.preparar(_relatorio(tmp_path / "r.pdf")), {})

    titulo, paragrafo = r.estrutura["blocos"][:2]
    assert titulo["caixa"] is not None and paragrafo["caixa"] is None


def test_trabalho_alem_do_teto_do_documento_deixa_as_caixas_seguintes_de_fora(tmp_path, monkeypatch):
    from lince import blocos as modulo

    monkeypatch.setattr(modulo, "TRABALHO_MAX", 3)
    leitor = lince.Leitor()

    r = leitor.concluir(leitor.preparar(_relatorio(tmp_path / "r.pdf")), {})

    assert r.estrutura["blocos"][-1]["caixa"] is None and r.estrutura["caixas_cortadas"] is True


def test_linha_repetida_demais_para_a_busca_para_sem_gastar_o_orcamento():
    """200 linhas iguais podem começar o mesmo trecho: a busca para na primeira consulta, sem tentar cada uma."""
    from lince.blocos import _Pagina

    orcamento = [10_000_000]
    pagina = _Pagina([["1", 72, 700 - 4 * k, 80, 703 - 4 * k] for k in range(200)])

    assert pagina.caixa("1" * 10, orcamento) is None
    assert 10_000_000 - orcamento[0] < 1_000


def test_marca_de_posicao_da_tabela_na_borda_nao_esconde_o_cabecalho_corrido():
    """A tabela lida pela IA no alto da página fica entre as linhas das marcas de posição na segunda montagem: elas
    não contam como a borda da página, e o cabeçalho corrido sai igual nas duas montagens (senão as posições não se
    confirmam e a lista inteira some)."""
    from lince.montagem import _FECHO, _FIM, _INICIO, _sem_cabecalho_corrido

    def paginas(marcar):
        saida = []
        for i in range(4):
            tabela = "> [tabela: pendente]"
            if marcar:
                tabela = f"{_INICIO}m:0{_FECHO}\n{tabela}\n{_FIM}m:0{_FECHO}"
            saida.append(
                (i, [tabela, f"Relatório anual · Página {i + 1} de 4", "\n".join(PARAGRAFO), "\n".join(OUTRO)])
            )
        return saida

    sem_marcas, com_marcas = paginas(False), paginas(True)

    assert (
        _sem_cabecalho_corrido(com_marcas, ignorar="m:")
        == _sem_cabecalho_corrido(sem_marcas)
        == {"Relatório anual · Página # de 4"}
    )
    assert [b[1] for _, b in com_marcas] == [b[1] for _, b in sem_marcas]


def test_erro_nos_blocos_nao_derruba_a_leitura(tmp_path, monkeypatch):
    """A lista é complemento da estrutura: se a montagem dela falha, ela fica de fora e a leitura sai igual."""
    from lince import leitor as modulo

    def quebra(*_):
        raise ZeroDivisionError("página sem tamanho")

    monkeypatch.setattr(modulo, "blocos", quebra)
    leitor = lince.Leitor()

    r = leitor.concluir(leitor.preparar(_relatorio(tmp_path / "r.pdf")), {})

    assert "blocos" not in r.estrutura and "Relatório de vendas" in r.markdown


def test_linha_nao_entra_duas_vezes_no_mesmo_bloco():
    """O bloco com o dobro do texto de uma linha não se forma usando a mesma linha duas vezes."""
    from lince.blocos import _Pagina

    pagina = _Pagina([["abc", 72, 700, 200, 711], ["outra", 72, 680, 200, 691]])

    assert pagina.caixa("abc", [10**6]) is not None
    assert pagina.caixa("abcabc", [10**6]) is None


def test_candidatas_iguais_contam_no_orcamento():
    """Cada linha que pode continuar o texto custa no orçamento, não só a consulta ao índice."""
    from lince.blocos import _Pagina

    poucas, muitas = [10**6], [10**6]
    _Pagina([["x", 72, 700, 80, 711]]).caixa("x", poucas)
    _Pagina([["x", 72, 700 - 12 * k, 80, 711 - 12 * k] for k in range(15)]).caixa("x", muitas)

    assert (10**6 - muitas[0]) - (10**6 - poucas[0]) >= 14


def test_extra_da_planilha_leva_a_aba_que_ele_diz():
    """Depois do texto das abas, o extra que diz a aba dele ("**Texto de forma (aba Norte):**") é dela; as anotações
    da planilha, de várias abas, não são de nenhuma."""
    from lince.blocos import blocos
    from lince.estrutura import secoes

    corpo = "## Norte\n\n| a |\n\n## Sul\n\n| b |"
    forma = "**Texto de forma (aba Norte):**\n\nMeta do trimestre."
    nota = "`Norte!A1` — nota: revisar"
    md = f"{corpo}\n\n{forma}\n\n{nota}\n"
    plano = {"tipo": "office", "extras": [forma], "anotacoes_planilha": nota}
    estrutura = secoes(md) | {"abas": [{"nome": "Norte"}, {"nome": "Sul"}]}

    lista, _, _ = blocos(md, plano, {}, [], None, estrutura, [md.index(forma), md.index(nota)])

    assert [(md[slice(*b["trecho"])][:10], b.get("aba")) for b in lista] == [
        ("## Norte", "Norte"),
        ("| a |", "Norte"),
        ("## Sul", "Sul"),
        ("| b |", "Sul"),
        ("**Texto de", "Norte"),
        ("Meta do tr", "Norte"),
        ("`Norte!A1`", None),
    ]
