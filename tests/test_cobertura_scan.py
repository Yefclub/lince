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
            (840, 1490, "1.0"),
            (790, 2080, "-1.0"),
            (1410, 2060, "x/L"),
            (700, 2200, "Figure 2. Nível medido no poço do trimestre"),
            (760, 2240, "com a média de cada semana."),
        ]
    for n, linha in enumerate(linhas):
        desenho.text((60, 120 + 60 * n), linha, font=fonte, fill="black")
        if tabela:
            for x in range(800, 1300, 18):
                desenho.rectangle((x, 145 + 60 * n, x + 5, 150 + 60 * n), fill="black")
            desenho.line([(40, 108 + 60 * n), (1440, 108 + 60 * n)], fill="black", width=3)
    for x, y, linha in em_volta:
        desenho.text((x, y), linha, font=fonte, fill="black")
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
    assert l <= 790 / 3 - 4  # o "-1.0" com o sinal; o "1.0", mais à direita, não chega aqui
    assert r >= (1410 + 40) / 3  # o "x/L" depois do fim do eixo
    assert b <= 800 - (2240 + 30) / 3  # a linha que continua a legenda
    assert t < 800 - (1410 + 30) / 3  # sem a prosa de cima


_REGIAO, _ESCALA = (2400, 3200), 4  # página de 600 × 800 pt; letra de 10 pt (40 px), rótulos a até 128 px
_PROSA = "the measured values were higher than those predicted by the theory for the model"


def _palavras(l, t, texto, cw=20):
    """As caixas do OCR de uma linha, uma por palavra, com o espaço de uma letra entre elas."""
    caixas, x = [], l
    for palavra in texto.split():
        caixas.append((x, t, x + cw * len(palavra), t + 40, palavra))
        x += cw * (len(palavra) + 1)
    return caixas


def _com_rotulos(figura, textos, outras=()):
    from lince.cobertura_scan import com_rotulos, linhas_do_ocr

    return com_rotulos(figura, linhas_do_ocr(textos, lambda: None), _REGIAO, _ESCALA, lambda: None, outras)


def test_rotulos_do_scan_deixam_de_fora_o_cabecalho_corrido_e_o_fim_do_paragrafo_vizinho():
    """Linha curta perto da figura é rótulo, menos o cabeçalho corrido no alto da página e a última linha de um
    parágrafo da coluna vizinha ("fim."), que continua a prosa de cima na mesma margem."""
    figura = [400, 300, 1000, 900]
    textos = [
        (700, 200, 1000, 240, "RELATÓRIO DE CAMPO"),  # o cabeçalho, nos 8% de cima da página, a 60 px da figura
        (1050, 400, 1900, 440, "o nível do poço caiu durante todo o trimestre"),
        (1050, 450, 1160, 490, "fim."),
        (1050, 800, 1180, 840, "Legenda"),  # rótulo ao lado, a 50 px da figura
    ]

    l, t, r, b = _com_rotulos(figura, textos)

    assert t > 240 and r >= 1180  # sem o cabeçalho, com o rótulo ao lado
    assert b < 900 + 40  # nada embaixo
    textos.remove((1050, 800, 1180, 840, "Legenda"))
    assert _com_rotulos(figura, textos)[2] < 1050  # o "fim." não é rótulo


def test_rotulo_do_rotulo_entra_mas_a_cadeia_para_ai():
    """O título do eixo, longe da figura mas perto dos números dele, entra; o que fica perto só do título, não: uma
    fila de rótulos não puxa o recorte pela página afora."""
    figura = [800, 400, 1600, 1200]
    numeros = [(690, y, 770, y + 40, "0.5") for y in (420, 780, 1140)]  # a 30 px da figura
    titulo = (560, 780, 620, 820, "Cp")  # a 180 px da figura, a 70 px dos números
    alem = (420, 900, 480, 940, "kPa")  # a 210 px dos números, a 80 px do título

    l, *_ = _com_rotulos(figura, [*numeros, titulo, alem])

    assert l <= 560 - 40  # o título, com a folga
    assert l > 420 - 40  # sem o terceiro


def test_rotulo_entra_so_com_as_palavras_no_alcance():
    """A escala que segue pela página afora entra até onde as duas passadas alcançam, não inteira."""
    figura = [800, 400, 1600, 1200]
    escala = [(1500 + 80 * k, 1240, 1520 + 80 * k, 1280, str(k)) for k in range(12)]  # até 2400
    assert 1600 < _com_rotulos(figura, escala)[2] < 2300


def test_titulo_em_maiusculas_acima_do_grafico_e_rotulo_e_a_prosa_nao():
    figura = [400, 600, 2000, 1400]
    titulo = _palavras(700, 520, "PRESSURE DISTRIBUTION OVER THE MODEL")
    assert _com_rotulos(figura, titulo)[1] <= 520

    prosa = _palavras(400, 520, _PROSA[:70])
    assert _com_rotulos(figura, prosa)[1] == 600


def test_trecho_que_a_caixa_corta_entra_inteiro():
    """Mesmo o que passa do alcance dos rótulos: a caixa não corta a linha no meio."""
    figura = [400, 600, 1200, 1400]
    assert _com_rotulos(figura, _palavras(1000, 900, "Spring support of the model at the nose cap"))[2] >= 1860


def test_prosa_e_a_linha_larga_com_frase():
    """A linha curta com palavras minúsculas e a larga sem frase (o título em maiúsculas) são rótulo; a prosa
    datilografada que a fórmula parte em pedaços continua prosa, pela linha inteira."""
    figura = [400, 600, 2000, 1400]
    curta = _palavras(400, 520, "caiu durante todo trimestre")
    assert _com_rotulos(figura, curta)[1] <= 520
    larga = _palavras(400, 520, "PRESSURE DISTRIBUTION OVER THE MODEL AT MACH 0.8")
    assert _com_rotulos(figura, larga)[1] <= 520
    partida = _palavras(400, 520, "force") + _palavras(600, 520, "F(t)") + _palavras(800, 520, _PROSA[:55])
    assert _com_rotulos(figura, partida)[1] == 600


def test_rotulo_ao_lado_da_figura_fica_fora_da_linha_da_coluna_vizinha_distante():
    """O rótulo a mais de quatro alturas de letra da prosa da outra coluna não é parte da linha dela."""
    esquerda = [c for k in range(20) for c in _palavras(100, 300 + 50 * k, _PROSA[:30])]  # até ~700
    figura = [1100, 400, 2000, 1300]
    assert _com_rotulos(figura, esquerda + [(980, 800, 1060, 840, "Cp")])[0] <= 980


def test_legenda_continua_na_entrelinha_e_para_no_corpo_logo_abaixo():
    """A legenda leva as linhas na entrelinha dela, não o corpo do texto que vem logo depois, nem a 0,75 linha de
    distância; e para na legenda da figura seguinte. Depois da legenda do painel ("(a) …") vem a da figura."""
    figura = [300, 400, 2100, 1400]
    corpo = []
    for k in range(12):
        corpo += _palavras(300, 1580 + 50 * k, _PROSA[: 70 if k % 4 != 3 else 25])

    def legenda(*linhas, inicio=1440):
        return [c for n, texto in enumerate(linhas) for c in _palavras(300, inicio + 50 * n, texto)]

    duas = legenda("Figure 3. Pressure distribution over the model at Mach 0.8 with the", "damper locked.")
    assert 1530 <= _com_rotulos(figura, duas + corpo)[3] < 1580  # o corpo começa a 0,75 linha da legenda

    uma = legenda("Figure 3. Pressure distribution over the model at Mach 0.8 with the")
    assert _com_rotulos(figura, uma + [(x, t - 50, r, b - 50, p) for x, t, r, b, p in corpo])[3] < 1530

    seguinte = legenda(
        "Figure 3. Pressure distribution over the model at Mach 0.8 with the",
        "Figure 4. Drag of the model measured with the damper locked at Mach 0.8",
    )
    assert _com_rotulos(figura, seguinte)[3] < 1530

    painel = legenda("(a) Pressure on the nose.", "Figure 3. Pressure distribution over the model at Mach 0.8.")
    assert _com_rotulos(figura, painel)[3] >= 1530  # a legenda do painel e a da figura


def test_legenda_e_a_linha_que_comeca_com_figura_e_numero_mesmo_lido_errado():
    """ "Figure i0.-" é a figura 10 lida pelo OCR datilografado. "Figure 3 shows that" é a prosa que cita a figura, e
    "figure 3. The", com minúscula, a que continua "… as shown in": o parágrafo fica de fora. O "(a) …" acima da
    metade da figura é o título do painel, não a legenda dela."""
    figura = [300, 400, 2100, 1400]

    def corpo(inicio):
        return [c for k in range(6) for c in _palavras(300, inicio + 50 * k, _PROSA[:70])]

    lida_errado = _palavras(300, 1450, "Figure i0.- Results of damping measurements on model configuration 2")
    lida_errado += _palavras(500, 1500, "vibrating in the first free-free mode, with the damper locked and")
    assert 1540 <= _com_rotulos(figura, lida_errado + corpo(1600))[3] < 1600

    for primeira in (
        "Figure 3 shows that the measured values were higher than predicted",
        "figure 3. The measured values were higher than those predicted by",
    ):
        assert _com_rotulos(figura, _palavras(300, 1450, primeira) + corpo(1500))[3] == 1400

    painel = _palavras(300, 290, "(a) Configuration 1; first mode; average damping ratio")
    painel += _palavras(300, 340, "model frequency, 85 cps; uniform beam frequency, 84 cps.")
    assert _com_rotulos(figura, painel)[1] == 400


def test_legenda_segue_a_entrelinha_dela_depois_da_primeira_linha():
    """Na página de entrelinha larga, a legenda vem mais apertada: depois da primeira linha, o corpo do texto logo
    abaixo, na entrelinha da página, fica de fora."""
    figura = [300, 400, 2100, 1400]
    corpo = [c for k in range(10) for c in _palavras(300, 1700 + 70 * k, _PROSA[:70])]  # entrelinha de 30 px
    legenda = _palavras(300, 1440, "Figure 3. Pressure distribution over the model at Mach 0.8 with the")
    legenda += _palavras(300, 1490, "damper locked and the nose cap removed for the second series of runs")
    depois = _palavras(300, 1555, _PROSA[:70])  # a 25 px: na entrelinha da página, não na da legenda
    assert 1530 <= _com_rotulos(figura, corpo + legenda + depois)[3] < 1555


def test_legenda_datilografada_em_espaco_duplo_entra_inteira():
    """Na máquina de escrever, a legenda vem em espaço duplo enquanto o texto da página não: a segunda linha dela, uma
    altura e meia abaixo, entra porque nada vem logo depois dela; o rodapé, longe, não."""
    figura = [300, 400, 2100, 1400]
    textos = [c for k in range(8) for c in _palavras(300, 1800 + 50 * k, _PROSA[:70])]  # entrelinha de 10 px
    textos += _palavras(400, 1440, "(a) Configuration 1; first mode; average damping 0.0084;")
    textos += _palavras(460, 1540, "model frequency, 85 cps; uniform beam frequency, 84 cps.")

    assert 1580 <= _com_rotulos(figura, textos)[3] < 1800

    so_a_figura = _palavras(300, 1440, "Figure 3. Transition of potassium nitrate at approximately 3 kilobars.")
    so_a_figura += _palavras(400, 1500, "Crystals in high-pressure phase are smaller than in low phase.")
    assert _com_rotulos(figura, so_a_figura)[3] >= 1540  # sem texto corrido na página, sem entrelinha para comparar
    rodape = _palavras(300, 1580, "Journal of Research of the National Bureau of Standards")  # 2,5 alturas abaixo
    assert _com_rotulos(figura, so_a_figura[:10] + rodape)[3] < 1580


def test_legenda_para_em_dez_linhas_quando_o_corpo_vem_na_mesma_entrelinha():
    figura = [300, 400, 2100, 1400]
    textos = _palavras(300, 1440, "Figure 3. Pressure distribution over the model at Mach 0.8 with the")
    textos += [c for k in range(1, 14) for c in _palavras(300, 1440 + 50 * k, _PROSA[:70])]
    assert 1440 + 50 * 9 + 40 <= _com_rotulos(figura, textos)[3] < 1440 + 50 * 10 + 40  # a décima, não a 11ª


def test_legenda_continua_sem_o_farelo_do_ocr_e_sem_a_linha_que_comeca_antes_dela():
    """O ponto solto que o OCR leu entre a legenda e a linha que a continua não vira a entrelinha da legenda; e a
    legenda centralizada não leva a linha do corpo que começa antes dela, mesmo na entrelinha."""
    figura = [300, 400, 2100, 1400]
    corpo = [c for k in range(6) for c in _palavras(300, 2000 + 50 * k, _PROSA[:70])]  # entrelinha de 10 px
    legenda = _palavras(300, 1440, "Figure 3. Transition of potassium nitrate at approximately 3 kilobars.")
    farelo = [(900, 1500, 908, 1508, ".")]
    continua = _palavras(400, 1550, "Crystals in high-pressure phase are smaller than in low phase.")
    assert _com_rotulos(figura, corpo + legenda + farelo + continua)[3] >= 1590

    centrada = _palavras(800, 1440, "Figure 3. Pressure on the nose.")
    assert _com_rotulos(figura, corpo + centrada + _palavras(300, 1490, _PROSA[:70]))[3] < 1530


def test_scan_em_duas_colunas_nao_leva_a_coluna_vizinha():
    """A legenda da largura da coluna, o número do eixo dentro da figura e o da figura na coluna da direita ficam na
    altura da prosa da outra coluna, do outro lado de uma calha de 24 pt: o recorte não atravessa a calha."""
    direita = [c for k in range(30) for c in _palavras(1196, 300 + 50 * k, _PROSA[:45], cw=18)]
    figura = [200, 400, 1100, 1300]
    larga = _palavras(200, 1340, "Figure 3. Pressure distribution on", cw=26)
    larga += _palavras(200, 1390, "the nose at Mach 0.8.", cw=26)

    l, t, r, b = _com_rotulos(figura, larga + direita)
    assert r < 1196 and b >= 1430  # a legenda inteira, sem a coluna da direita
    assert _com_rotulos(figura, _palavras(1000, 900, "0.5") + direita)[2] < 1196

    esquerda = [c for k in range(40) for c in _palavras(200, 200 + 50 * k, _PROSA[:43], cw=21)]
    ticks = [c for k, y in enumerate(range(600, 1500, 150)) for c in _palavras(1210, y, f"{k}.0")]
    assert _com_rotulos([1200, 600, 2200, 1500], esquerda + ticks)[0] > 1110

    # o OCR que dá uma caixa por linha de coluna: a linha larga tem um vão só, a calha
    por_linha = [(1196, 300 + 50 * k, 2200, 340 + 50 * k, _PROSA[:52]) for k in range(30)]
    legenda = [(200, 1340, 1100, 1380, "Figure 3. Pressure distribution on"), (200, 1390, 750, 1430, "the nose.")]
    l, t, r, b = _com_rotulos(figura, legenda + por_linha)
    assert r < 1196 and b >= 1430
    eixo = [(300 + 170 * k, 2600, 340 + 170 * k, 2640, str(2 * k)) for k in range(6)]  # o passo não é vão de palavra
    assert _com_rotulos(figura, legenda + por_linha + eixo)[2] < 1196
    assert _com_rotulos(figura, [(1000, 900, 1060, 940, "0.5")] + por_linha)[2] < 1196

    # quatro colunas de 500 px, calha de 80 px (20 pt): a linha larga tem só calhas, nenhum vão entre palavras
    colunas = [(100 + 580 * j, 600 + 580 * j) for j in range(1, 4)]
    vizinhas = [(l, 300 + 50 * k, r, 340 + 50 * k, _PROSA[:34]) for l, r in colunas for k in range(30)]
    legenda = [(100, 1340, 600, 1380, "Figure 3. Pressure on the nose"), (100, 1390, 400, 1430, "at Mach 0.8.")]
    l, t, r, b = _com_rotulos([100, 400, 600, 1300], legenda + vizinhas)
    assert r < 680 and b >= 1430


def test_titulo_vertical_do_eixo_entra_sem_juntar_as_linhas_que_cruza():
    """A caixa do título vertical tem a altura do eixo: não junta as linhas da prosa vizinha numa só, e a folga dela é
    a de uma letra."""
    esquerda = [c for k in range(40) for c in _palavras(100, 200 + 50 * k, _PROSA[:43])]  # até ~960
    figura = [1300, 600, 2200, 1400]
    numeros = [(1280, y, 1340, y + 40, f"{k}.0") for k, y in enumerate(range(620, 1400, 150))]  # cortados
    titulo = [(1150, 700, 1190, 1300, "PRECIPITATION IN INCHES")]

    assert 1100 <= _com_rotulos(figura, esquerda + numeros + titulo)[0] <= 1150
    assert 1100 <= _com_rotulos(figura, numeros + titulo)[0] <= 1150


def test_graficos_lado_a_lado_ficam_cada_um_com_os_seus_numeros():
    """Também quando a fileira de números dos dois, no mesmo espaçamento, é um trecho só que as caixas cortam."""
    um, outro = [200, 600, 1100, 1400], [1250, 600, 2150, 1400]  # 150 px (37 pt) entre eles
    for y in (1420, 1390):
        textos = []
        for f in (um, outro):
            textos += [(f[0] + 170 * k, y, f[0] + 170 * k + 40, y + 40, str(2 * k)) for k in range(6)]
            textos += _palavras(f[0] + 200, 1480, "Tempo (s)")

        assert _com_rotulos(um, textos, [outro])[2] < 1250
        assert _com_rotulos(outro, textos, [um])[0] > 1100


def test_figura_que_com_o_texto_passa_do_teto_fica_com_a_caixa_da_tinta():
    """O mapa que ocupa a página: com os rótulos em volta, o recorte passaria de 60% da região."""
    figura = [300, 300, 2100, 2900]  # 61% da região
    assert _com_rotulos(figura, _palavras(100, 1500, "Yelm")) == figura


def _graficos(*caixas):
    imagem = Image.new("L", _REGIAO, 255)
    desenho = ImageDraw.Draw(imagem)
    for l, t, r, b in caixas:
        desenho.line([(l, t), (l, b), (r, b)], fill="black", width=6)
        pontos = [(l + 20 * k, b - 50 - int(300 * ((k % 10) / 10)) - k) for k in range((r - l) // 20)]
        desenho.line(pontos, fill="black", width=5)
    return imagem


def test_detalhes_de_scan_juntam_os_pedacos_que_a_cota_liga_e_separam_os_graficos_empilhados():
    from lince.cobertura_scan import detalhes_do_scan

    empilhados = _graficos((400, 300, 1600, 1100), (400, 1500, 1600, 2300))
    legendas = [(600, 1180, 1500, 1220, "Figure 1. Nível do poço"), (600, 2380, 1500, 2420, "Figure 2. Vazão do poço")]
    primeiro, segundo = sorted(detalhes_do_scan(empilhados, legendas, _ESCALA, lambda: None))
    assert primeiro[3] >= 1220 and primeiro[3] < segundo[1] and segundo[3] >= 2420  # cada um com a legenda dele

    pedacos = _graficos((300, 800, 1000, 1600), (1300, 800, 2000, 1600))
    cota = [(900, 1000, 1400, 1040, "53.5")]  # a cota corta os dois pedaços
    assert detalhes_do_scan(pedacos, cota, _ESCALA, lambda: None) == [[288, 800, 2016, 1632]]


def test_rotulos_do_scan_custam_linear_no_teto_de_caixas_do_ocr():
    """20 mil caixas (o teto por página): legendas candidatas na mesma linha, sem altura, ou uma grade de palavras."""
    import time

    figura = [800, 800, 1600, 1600]
    casos = [
        [(x, 1601, x, 1601, "Figure 1. a b c") for x in range(20_000)],
        [(x * 20, y * 12, x * 20 + 15, y * 12 + 10, "palavra") for x in range(100) for y in range(200)],
        [(x, 1640 + 2 * (x % 1000), x + 1, 1640 + 2 * (x % 1000) + 10, "Figure 1.") for x in range(20_000)],
    ]
    inicio = time.perf_counter()
    for textos in casos:
        _com_rotulos(figura, textos)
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
