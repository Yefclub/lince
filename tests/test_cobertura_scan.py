"""A tarefa recebida e a transcrição parcial são estados distintos em scans."""

import io

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from lince import FuncaoLeitor, Leitor


def _digitalizado(arquivo, partes=False, rodape="", linhas=None, assinatura="", lateral="", cabecalho=""):
    imagem = Image.new("RGB", (1500, 2400), "white")
    desenho = ImageDraw.Draw(imagem)
    fonte = ImageFont.load_default(size=27)
    if linhas is None:
        linhas = [f"Setor de inspeção {n:03}: Turno recebeu nota e registrou cada ponto." for n in range(70)]
    for n, linha in enumerate(linhas):
        desenho.text((50, 25 + 32 * n), linha, font=fonte, fill="black")
    pdf = canvas.Canvas(str(arquivo), pagesize=(500, 800))
    if partes:
        largura = 410 if lateral else 500
        pdf.drawImage(ImageReader(imagem.crop((0, 0, 1500, 1200))), 0, 425, largura, 355)
        pdf.drawImage(ImageReader(imagem.crop((0, 1200, 1500, 2400))), 0, 30, largura, 365)
        if assinatura:
            pdf.drawString(35, 408, assinatura)
        if lateral:
            pdf.drawString(427, 550, lateral)
    else:
        pdf.drawImage(ImageReader(imagem), 0, 35 if rodape else 0, 500, 765 if rodape else 800)
    if cabecalho:
        pdf.drawString(35, 786, cabecalho)
    if rodape:
        pdf.drawString(35, 20, rodape)
        pdf.setFillColorRGB(1, 1, 1)
        pdf.drawString(120, 10, "OCULTO_NO_RODAPE")
        pdf.setFillColorRGB(0, 0, 0)
        pdf.setFillAlpha(0)
        pdf.drawString(130, 20, "OCULTO_TRANSPARENTE")
    pdf.save()
    return linhas


def test_scan_preserva_recortes_e_distingue_faixa_ausente_de_parcial(tmp_path):
    arquivo = tmp_path / "scan.pdf"
    linhas = _digitalizado(arquivo)
    leitor = Leitor(agrupar=False)
    plano = leitor.preparar(arquivo)
    superior, inferior = plano.tarefas
    assert superior.pagina == inferior.pagina == 1
    assert superior.caixa[3] == 800 and inferior.caixa[1] == 0
    assert superior.caixa[1] < inferior.caixa[3]
    with Image.open(io.BytesIO(superior.imagem)) as a, Image.open(io.BytesIO(inferior.imagem)) as b:
        sobreposicao = round((inferior.caixa[3] - superior.caixa[1]) * a.height / (800 - superior.caixa[1]))
        assert (
            a.crop((0, a.height - sobreposicao, a.width, a.height)).tobytes()
            == b.crop((0, 0, b.width, sobreposicao)).tobytes()
        )

    acima = "\n".join(linhas[:35])
    abaixo = "\n".join(linhas[35:])
    completo = leitor.concluir(plano, {superior.id: acima, inferior.id: abaixo})
    assert len(completo.cobertura.pendentes) == 2 and linhas[-1] in completo.markdown
    assert all("integralidade da transcrição visual não verificada" in p for p in completo.cobertura.pendentes)

    faltou = leitor.concluir(plano, {superior.id: acima})
    assert f"{inferior.id}: sem resposta" in faltou.cobertura.pendentes
    assert not any("transcrição visual parcial" in p for p in faltou.cobertura.pendentes)
    assert "nao_lida" in faltou.estrutura["paginas_visuais"][0]["alertas"]

    resposta = "\n".join(linhas[35:49])
    parcial = leitor.concluir(plano, {superior.id: acima, inferior.id: resposta})
    (pendencia,) = [p for p in parcial.cobertura.pendentes if "transcrição visual parcial" in p]
    assert f"página 1, faixa 2/2 ({inferior.id})" in pendencia and "transcrição visual parcial" in pendencia
    assert linhas[48] in parcial.markdown
    assert "nao_lida" not in parcial.estrutura["paginas_visuais"][0].get("alertas", [])

    def leitura(_, instrucao):
        return resposta if "parte 2 de 2" in instrucao else acima

    direta = Leitor(ia=FuncaoLeitor(leitura, "teste"), agrupar=False).ler(arquivo)
    assert direta.cobertura.pendentes == parcial.cobertura.pendentes
    assert direta.markdown == parcial.markdown


def test_scan_misto_preserva_texto_digital_sem_duplicar(tmp_path):
    for partes, rodape in ((False, "17"), (True, "Validado digitalmente")):
        arquivo = tmp_path / f"misto-{partes}.pdf"
        linhas = _digitalizado(arquivo, partes=partes, rodape=rodape)
        leitor = Leitor(agrupar=False)
        plano = leitor.preparar(arquivo)
        cima, baixo = plano.tarefas
        assert cima.caixa[1] < baixo.caixa[3]
        fonte = {cima.id: "\n".join(linhas[:35]), baixo.id: "\n".join(linhas[35:])}
        respostas = [fonte, {cima.id: fonte[cima.id]}, fonte | {baixo.id: fonte[baixo.id] + f"\n**{rodape}**"}]
        for textos in respostas:
            r = leitor.concluir(plano, textos)
            assert sum(linha.strip("*") == rodape for linha in r.markdown.splitlines()) == 1
            assert "OCULTO_" not in r.markdown
        r = leitor.concluir(plano, fonte | {baixo.id: linhas[35]})
        assert rodape in r.markdown and linhas[35] in r.markdown
        assert any("faixa 2/2" in p and "transcrição visual parcial" in p for p in r.cobertura.pendentes)


def test_scan_sem_texto_aceita_descricao_curta(tmp_path):
    arquivo = tmp_path / "ilustracao.pdf"
    imagem = Image.new("RGB", (800, 1000), "white")
    desenho = ImageDraw.Draw(imagem)
    desenho.polygon([(0, 730), (260, 250), (450, 620), (680, 420), (800, 720)], fill="darkgreen")
    desenho.rectangle((0, 730, 800, 1000), fill="darkblue")
    desenho.ellipse((560, 120, 655, 215), fill="orange")
    pdf = canvas.Canvas(str(arquivo), pagesize=(400, 500))
    pdf.drawImage(ImageReader(imagem), 0, 0, 400, 500)
    pdf.save()
    leitor = Leitor(ia=FuncaoLeitor(lambda *_: "Montanhas perto de um lago.", "teste"))
    resultado = leitor.ler(arquivo)
    assert "Montanhas perto de um lago." in resultado.markdown
    assert not resultado.cobertura.pendentes


def test_scan_ornamentado_nao_confunde_o_ornamento_com_texto_faltante(tmp_path):
    arquivo = tmp_path / "ornamento.pdf"
    imagem = Image.new("RGB", (800, 1000), "white")
    desenho = ImageDraw.Draw(imagem)
    for y in (44, 86, 128):
        for x in range(40, 760, 13):
            desenho.ellipse((x, y, x + 8, y + 28), outline="black", width=2)
    fonte = ImageFont.load_default(size=24)
    linhas = [f"Ensaio {n + 1:02d}: leitura registrada." for n in range(14)]
    for n, linha in enumerate(linhas):
        desenho.text((48, 220 + n * 43), linha, font=fonte, fill="black")
    pdf = canvas.Canvas(str(arquivo), pagesize=(400, 500))
    pdf.drawImage(ImageReader(imagem), 0, 0, 400, 500)
    pdf.save()

    leitor = Leitor()
    plano = leitor.preparar(arquivo)
    (tarefa,) = plano.tarefas
    completo = leitor.concluir(plano, {tarefa.id: "\n".join(linhas)})
    (pendencia,) = completo.cobertura.pendentes
    assert "integralidade da transcrição visual não verificada" in pendencia
    parcial = leitor.concluir(plano, {tarefa.id: "\n".join(linhas[:7])})
    assert any("transcrição visual parcial" in p for p in parcial.cobertura.pendentes)


def test_scan_misto_intercala_texto_digital_no_vao_e_na_lateral(tmp_path):
    arquivo = tmp_path / "dois-rasters.pdf"
    assinatura, lateral = "Assinatura digital conferida", "Selo digital"
    linhas = _digitalizado(arquivo, partes=True, assinatura=assinatura, lateral=lateral)
    leitor = Leitor(agrupar=False)
    plano = leitor.preparar(arquivo)
    cima, baixo = plano.tarefas
    assert cima.caixa[1] < baixo.caixa[3]
    acima, abaixo = "\n".join(linhas[:35]), "\n".join(linhas[35:])
    for fim in (abaixo, linhas[35]):
        r = leitor.concluir(plano, {cima.id: acima, baixo.id: fim})
        assert r.markdown.index(linhas[0]) < r.markdown.index(assinatura) < r.markdown.index(linhas[35])
        assert lateral in r.markdown
    repetida = leitor.concluir(plano, {cima.id: acima + "\n" + assinatura + "\n" + lateral, baixo.id: abaixo})
    assert repetida.markdown.count(assinatura) == 1
    assert repetida.markdown.count(lateral) == 1


def test_scan_misto_consumo_da_linha_digital_fica_na_faixa_certa(tmp_path):
    texto = "Controle nativo do laboratório"
    for divisoes in (False, True):
        arquivo = tmp_path / f"repetido-{divisoes}.pdf"
        linhas = None if divisoes else [f"Linha {n} da transcrição escaneada." for n in range(32)]
        fonte = _digitalizado(arquivo, partes=True, rodape=texto, linhas=linhas, cabecalho=texto)
        leitor = Leitor(agrupar=False)
        plano = leitor.preparar(arquivo)
        assert len(plano.tarefas) == (2 if divisoes else 1)
        respostas = {t.id: "\n".join(fonte[k * 35 : k * 35 + 35]) for k, t in enumerate(plano.tarefas)}
        respostas[plano.tarefas[0].id] = texto + "\n" + respostas[plano.tarefas[0].id]
        r = leitor.concluir(plano, respostas)
        assert r.markdown.count(texto) == 2
        assert r.markdown.strip().endswith(texto)


def _scan_com_grafico(arquivo, grafico=True, tabela=False, rotulos=False):
    """Página escaneada (imagem da folha inteira) com a camada invisível de OCR sobre as linhas de texto e, à direita,
    um gráfico pequeno, só traço: eixos e uma curva. `tabela`: as linhas ficam numa tabela riscada (moldura, régua
    entre as linhas e entre as colunas), com uma linha pontilhada depois de cada texto, como num perfil de poço.
    `rotulos`: o gráfico ganha os números do eixo, o título do eixo, a legenda "Figure 2." com a linha que a continua e
    uma linha de prosa logo acima dele, todos na camada de OCR."""
    imagem = Image.new("RGB", (1500, 2400), "white")
    desenho = ImageDraw.Draw(imagem)
    fonte = ImageFont.load_default(size=30)
    linhas = [f"Nível do poço {n} medido em campo no trimestre." for n in range(12)]
    em_volta = []
    if rotulos:
        em_volta = [
            (630, 1410, "o nível do poço caiu durante todo o trimestre"),
            (790, 1490, "1.0"),
            (800, 2080, "-1.0"),
            (1120, 2130, "x/L"),
            (700, 2200, "Figure 2. Nível medido no poço do trimestre"),
            (760, 2240, "com a média de cada semana."),
        ]
    for n, linha in enumerate(linhas):
        desenho.text((60, 120 + 60 * n), linha, font=fonte, fill="black")
    for x, y, linha in em_volta:
        desenho.text((x, y), linha, font=fonte, fill="black")
        if tabela:
            for x in range(800, 1300, 18):
                desenho.rectangle((x, 145 + 60 * n, x + 5, 150 + 60 * n), fill="black")
            desenho.line([(40, 108 + 60 * n), (1440, 108 + 60 * n)], fill="black", width=3)
    if tabela:
        desenho.rectangle((40, 108, 1440, 108 + 60 * len(linhas)), outline="black", width=4)
        for x in (780, 1320):
            desenho.line([(x, 108), (x, 108 + 60 * len(linhas))], fill="black", width=3)
    if grafico:
        desenho.line([(900, 1500), (900, 2100), (1400, 2100)], fill="black", width=4)
        desenho.line(
            [(900 + 10 * k, 1800 - int(200 * ((k % 10) / 10)) - 2 * k) for k in range(50)], fill="black", width=3
        )
    pdf = canvas.Canvas(str(arquivo), pagesize=(500, 800))
    pdf.drawImage(ImageReader(imagem), 0, 0, 500, 800)
    texto = pdf.beginText()
    texto.setTextRenderMode(3)
    texto.setFont("Helvetica", 10)
    for n, linha in enumerate(linhas):
        texto.setTextOrigin(20, 800 - (120 + 60 * n + 26) / 3)
        texto.textLine(linha)
    for x, y, linha in em_volta:
        texto.setTextOrigin(x / 3, 800 - (y + 26) / 3)
        texto.textLine(linha)
    pdf.drawText(texto)
    pdf.save()
    return linhas


def test_figura_de_scan_vai_tambem_ampliada_depois_da_pagina(tmp_path):
    """A página inteira continua na escala de sempre; o gráfico dela vai também num recorte com o dobro de pixels,
    por último na fila e logo depois da leitura da página."""
    arquivo = tmp_path / "scan.pdf"
    _scan_com_grafico(arquivo)
    leitor = Leitor(agrupar=False)
    plano = leitor.preparar(arquivo)

    pagina, detalhe = plano.tarefas
    assert "Detalhe ampliado" in detalhe.instrucao and "Detalhe ampliado" not in pagina.instrucao
    l, b, r, t = detalhe.caixa
    assert 280 <= l <= 300 and r >= 466 and 90 <= b <= 105 and 300 <= t <= 340  # o gráfico, sem o texto
    with Image.open(io.BytesIO(pagina.imagem)) as p, Image.open(io.BytesIO(detalhe.imagem)) as d:
        assert p.size == (1000, 1600)  # a página como antes
        assert d.width >= 2 * (r - l) * 2 - 80  # o gráfico com o dobro de pixels

    md = leitor.concluir(plano, {pagina.id: "Texto da página.", detalhe.id: "Gráfico (linha): nível do poço"}).markdown
    assert md.index("Texto da página.") < md.index("Gráfico (linha): nível do poço")


def test_detalhe_de_scan_leva_numeros_do_eixo_e_legenda_sem_a_prosa_de_cima(tmp_path):
    """O texto do OCR fica fora da tinta da figura, mas o recorte ampliado leva o que é dela: o "-1.0" inteiro (sem o
    sinal, o valor se inverte), o título do eixo e a legenda "Figure 2." com a linha que a continua. A linha de prosa
    logo acima do gráfico fica de fora."""
    arquivo = tmp_path / "scan.pdf"
    _scan_com_grafico(arquivo, rotulos=True)

    pagina, detalhe = Leitor(agrupar=False).preparar(arquivo).tarefas

    l, b, r, t = detalhe.caixa
    assert l <= 800 / 3 - 2  # o "-1.0", à esquerda do eixo
    assert b <= 800 - (2240 + 30) / 3  # a linha que continua a legenda
    assert t < 800 - (1410 + 30) / 3  # sem a prosa de cima


def test_rotulos_do_scan_deixam_de_fora_o_cabecalho_corrido_e_o_fim_do_paragrafo_vizinho():
    """Linha curta perto da figura é rótulo, menos o cabeçalho corrido no alto da página e a última linha de um
    parágrafo da coluna vizinha ("fim."), que continua a prosa de cima na mesma margem."""
    from lince.cobertura_scan import com_rotulos

    figura = [400, 200, 1000, 800]
    textos = [
        (600, 100, 900, 140, "RELATÓRIO DE CAMPO"),  # o cabeçalho, nos 8% de cima da página
        (1050, 300, 1900, 340, "o nível do poço caiu durante todo o trimestre"),
        (1050, 350, 1160, 390, "fim."),
        (1050, 700, 1180, 740, "Legenda"),  # rótulo ao lado, a 50 px da figura
    ]

    l, t, r, b = com_rotulos(figura, textos, (2000, 3000), 4, lambda: None)

    assert t > 140 and r >= 1180  # sem o cabeçalho, com o rótulo ao lado
    assert b < 800 + 40  # nada embaixo
    textos.remove((1050, 700, 1180, 740, "Legenda"))
    assert com_rotulos(figura, textos, (2000, 3000), 4, lambda: None)[2] < 1050  # o "fim." não é rótulo


def test_rotulos_do_scan_custam_linear_no_teto_de_caixas_do_ocr():
    """20 mil caixas (o teto por página): legendas candidatas na mesma linha, sem altura, ou uma grade de palavras."""
    import time

    from lince.cobertura_scan import com_rotulos

    figura = [800, 800, 1600, 1600]
    casos = [
        [(x, 1601, x, 1601, "Figure 1. a b c") for x in range(20_000)],
        [(x * 20, y * 12, x * 20 + 15, y * 12 + 10, "palavra") for x in range(100) for y in range(200)],
    ]
    inicio = time.perf_counter()
    for textos in casos:
        com_rotulos(figura, textos, (2400, 3200), 4, lambda: None)
    assert time.perf_counter() - inicio < 2


def test_scan_so_de_texto_nao_ganha_detalhe(tmp_path):
    arquivo = tmp_path / "scan.pdf"
    _scan_com_grafico(arquivo, grafico=False)

    assert len(Leitor(agrupar=False).preparar(arquivo).tarefas) == 1


def test_tabela_riscada_de_scan_nao_vira_detalhe(tmp_path):
    """Réguas e linhas pontilhadas em volta do texto do OCR são tabela: a página inteira já a traz, e ampliá-la seria
    ler a mesma tabela duas vezes. O gráfico ao lado dela continua ampliado."""
    so_tabela, com_grafico = tmp_path / "tabela.pdf", tmp_path / "tabela_grafico.pdf"
    _scan_com_grafico(so_tabela, grafico=False, tabela=True)
    _scan_com_grafico(com_grafico, tabela=True)

    assert len(Leitor(agrupar=False).preparar(so_tabela).tarefas) == 1
    pagina, detalhe = Leitor(agrupar=False).preparar(com_grafico).tarefas
    assert detalhe.caixa[1] < 120  # o gráfico, embaixo da tabela


def test_detalhe_de_um_documento_nao_tira_a_pagina_de_outro_na_sessao(tmp_path, monkeypatch):
    """O detalhe ampliado é complemento da página: sai de uma cota própria da sessão. O primeiro documento leva página
    e detalhe; o segundo ainda leva a página, e o detalhe dele, sem cota, fica nas pendências como detalhe."""
    from starlette.testclient import TestClient
    from test_servidor import ESPERA, A, conforme, enviar

    import lince.servidor as srv

    monkeypatch.setattr(srv, "DOCS_SIMULTANEOS", 1)
    monkeypatch.setattr(srv, "TAREFAS_EMBUTIDAS_POR_SESSAO", 2)
    monkeypatch.setattr(srv, "DETALHES_EMBUTIDOS_POR_SESSAO", 1)
    arquivo = tmp_path / "scan.pdf"
    _scan_com_grafico(arquivo)
    api = TestClient(srv.criar_app(["token-a"]))
    s = enviar(api, [("a.pdf", arquivo.read_bytes()), ("b.pdf", arquivo.read_bytes())], {**A, **ESPERA}, modo="tarefas")
    primeiro, segundo = conforme(s, "/v1/sessoes", "post").json()["itens"]

    assert [t["id"] for t in primeiro["resultado"]["tarefas"]] == ["p001-r1", "p001-r1-d1"]
    assert [t["id"] for t in segundo["resultado"]["tarefas"]] == ["p001-r1"]
    assert "página 1: detalhe ampliado não lido (teto de 1 detalhe da sessão)" in segundo["resultado"]["pendentes"]


def test_detalhe_sem_leitura_fica_nas_pendencias_sem_marcar_figura_pendente(tmp_path):
    arquivo = tmp_path / "scan.pdf"
    _scan_com_grafico(arquivo)
    leitor = Leitor(agrupar=False)
    plano = leitor.preparar(arquivo)
    pagina, detalhe = plano.tarefas

    r = leitor.concluir(plano, {pagina.id: "Texto da página com o gráfico do nível do poço."})

    assert "pendente" not in r.markdown and "Texto da página com o gráfico" in r.markdown
    assert f"{detalhe.id}: sem resposta" in " ".join(r.cobertura.pendentes)


def test_detalhe_ampliado_fica_depois_dos_lotes_e_o_teto_corta_ele_primeiro(tmp_path):
    """Num PDF misto, os títulos pequenos das páginas nativas vão em lote e a figura do scan ganha o detalhe ampliado:
    com o teto de leituras, o complemento sai antes do lote, que é a única leitura daqueles títulos."""
    from lince.agrupamento import agrupar

    (tmp_path / "ia").mkdir()
    tarefas = [{"id": "p001", "modo": "pagina", "ancora": ""}, {"id": "p001-d1", "modo": "imagem", "detalhe": True}]
    tarefas += [{"id": f"p00{k}-r1", "modo": "imagem", "ancora": ""} for k in range(2, 6)]
    for t in tarefas:
        Image.new("RGB", (1200, 900) if t["modo"] == "pagina" or t.get("detalhe") else (300, 60), "white").save(
            tmp_path / "ia" / f"{t['id']}.png"
        )

    novas, lotes = agrupar(tarefas, str(tmp_path))

    assert lotes and [t["id"] for t in novas] == ["p001", *lotes, "p001-d1"]


def test_traco_quase_longo_em_toda_a_figura_custa_linear():
    """Cada linha e cada coluna com corridas de tinta um pixel mais curtas que o traço mínimo: a busca não volta atrás
    em cada uma (a regex "\\xff{n,}" custava pixels × n)."""
    import math
    import time

    from lince import cobertura_scan

    w, h = 8000, 2000
    linha, coluna = math.ceil(cobertura_scan.TRACO_MIN * w), math.ceil(cobertura_scan.TRACO_MIN * h)
    tinta = Image.new("L", (w, h), 0)
    for x in range(0, w, linha - 1):
        tinta.paste(255, (x, 0, x + 1, h))
    for y in range(0, h, coluna - 1):
        tinta.paste(255, (0, y, w, y + 1))
    inicio = time.perf_counter()

    assert not cobertura_scan._tem_traco(tinta, (0, 0, w, h))
    assert time.perf_counter() - inicio < 1
