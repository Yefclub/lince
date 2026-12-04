"""Casos em que a saída do extrator de texto precisa ser fixada para reproduzir o defeito (rodapé colado no parágrafo,
tabela com células fundidas, bloco de fórmula misturado com a coluna vizinha): o PDF é gerado e o Markdown do extrator
é o que ele entregou no documento real (issue 150)."""

import re

import pytest
from reportlab.pdfgen import canvas

import lince
from lince import pdf


def _extracao(monkeypatch, por_pagina):
    extrair = pdf._extrair

    def com_blocos(dados, inicio):
        mds, ocr, itens = extrair(dados, inicio)
        for i in mds:
            mds[i] = por_pagina(i)
        return mds, ocr, itens

    monkeypatch.setattr(pdf, "_extrair", com_blocos)


def test_rodape_colado_pelo_extrator_no_ultimo_paragrafo_sai_do_corpo(tmp_path, monkeypatch):
    """No contrato exportado pelo LibreOffice o extrator emendava o rodapé na frase que terminava a página: a linha
    não era vista como rodapé corrido e ficava no meio do texto."""
    p = tmp_path / "contrato.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    for n in range(1, 4):
        c.setFont("Helvetica", 11)
        for k in range(4):
            c.drawString(90, 748 - 16 * k, f"Considerando {k + 1} do contrato de número {n}.")
        c.drawString(90, 684, f"Cláusula {n}: a contratada responde pela carga até a entrega,")
        c.drawString(90, 668, "calculados pro rata die.")
        c.setFont("Helvetica", 9)
        c.drawString(90, 39, f"Aurora Logística S.A. · Página {n} de 3")
        c.showPage()
    c.save()
    _extracao(
        monkeypatch,
        lambda i: (
            ""
            + " ".join(f"Considerando {k + 1} do contrato de número {i + 1}." for k in range(4))
            + f"\n\nCláusula {i + 1}: a contratada responde pela carga até a entrega, calculados pro rata die. "
            f"Aurora Logística S.A. · Página {i + 1} de 3\n"
        ),
    )

    r = lince.ler(p)

    assert "Aurora Logística" not in r.markdown and "Página" not in r.markdown
    assert r.metadados["cabeçalho/rodapé"] == ["Aurora Logística S.A. · Página # de 3"]
    assert r.markdown.count("calculados pro rata die.") == 3


def test_ultima_linha_de_texto_corrido_na_borda_nao_e_tratada_como_rodape(tmp_path, monkeypatch):
    """A última linha do corpo, na mesma entrelinha das outras, é corpo mesmo perto da borda: fica no parágrafo."""
    p = tmp_path / "relatorio.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    for n in range(1, 4):
        c.setFont("Helvetica", 11)
        for k in range(50):
            c.drawString(60, 790 - 15 * k, f"Linha {k + 1} da página {n}: texto corrido.")
        c.showPage()
    c.save()
    _extracao(monkeypatch, lambda i: " ".join(f"Linha {k + 1} da página {i + 1}: texto corrido." for k in range(50)))

    r = lince.ler(p)

    assert r.markdown.count("texto corrido.") == 150 and "cabeçalho/rodapé" not in r.metadados


def _contas(p):
    c = canvas.Canvas(str(p), pagesize=(380, 480))
    c.setFont("Helvetica", 8)
    c.drawString(57, 430, "Tabela 1 – Contas externas")
    for x, t in zip((56, 195, 248, 296), ("Período", "2022", "2023", "2024"), strict=True):
        c.drawString(x, 400, t)
    for k, linha in enumerate(
        (("Receita", "150", "210", "320"), ("Despesa", "211", "222", "243"), ("Saldo", "61", "12", "77"))
    ):
        for x, t in zip((56, 195, 248, 296), linha, strict=True):
            c.drawString(x, 380 - 20 * k, t)
    c.save()
    return (
        "**Tabela 1 – Contas externas**\n\n| Período | 2022 2023 | 2024 |\n| --- | --- | --- |\n"
        "| Receita | 150 210 | 320 |\n| Despesa | 211 222 | 243 |\n| Saldo | 61 12 | 77 |"
    )


def test_leitura_de_tabela_que_perde_uma_linha_nao_substitui_a_nativa(tmp_path, monkeypatch):
    """O recorte que cortava a última linha fazia a linha sumir: a leitura trocava a tabela nativa sem conferência."""
    p = tmp_path / "contas.pdf"
    md = _contas(p)
    _extracao(monkeypatch, lambda i: md)
    leitor = lince.Leitor()
    plano = leitor.preparar(p)
    (t,) = plano.tarefas
    assert t.tipo == "tabela"
    cabecalho = "| Período | 2022 | 2023 | 2024 |\n| --- | --- | --- | --- |\n"
    completa = cabecalho + "| Receita | 150 | 210 | 320 |\n| Despesa | 211 | 222 | 243 |\n| Saldo | 61 | 12 | 77 |"
    cortada = cabecalho + "| Receita | 150 | 210 | 320 |\n| Despesa | 211 | 222 | 243 |"

    boa = leitor.concluir(plano, {t.id: completa})
    ruim = leitor.concluir(plano, {t.id: cortada})

    assert "| Saldo | 61 | 12 | 77 |" in boa.markdown and "| Saldo | 61 12 | 77 |" not in boa.markdown
    assert boa.cobertura.pendentes == []
    assert "| Saldo | 61 12 | 77 |" in ruim.markdown  # a linha que a leitura não trouxe continua, pela tabela nativa
    assert ruim.cobertura.pendentes == [f"{t.id}: integralidade da transcrição da tabela não verificada"]


def test_tabela_de_colunas_afastadas_vai_inteira_no_recorte(tmp_path, monkeypatch):
    p = tmp_path / "contas.pdf"
    md = _contas(p)
    _extracao(monkeypatch, lambda i: md)

    (t,) = lince.Leitor().preparar(p).tarefas

    assert t.caixa[0] <= 56 and t.caixa[2] >= 310  # da primeira à última coluna
    assert t.caixa[1] <= 340 and t.caixa[3] >= 408  # do cabeçalho à linha do saldo


def test_bloco_de_formula_misturado_com_a_coluna_vizinha_nao_vira_recorte(tmp_path, monkeypatch):
    """O extrator fundia a fração com o título da outra coluna; a caixa que une os pedaços levava o texto vizinho,
    cortado. Sem uma caixa só da fórmula, o texto nativo fica e a pendência diz por quê."""
    p = tmp_path / "nota.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    for k in range(6):
        c.drawString(60, 520 - 13 * k, f"linha {k + 1} do parágrafo da coluna da esquerda, antes")
        c.drawString(320, 520 - 13 * k, f"linha {k + 1} do parágrafo da coluna da direita, depois")
    c.drawString(120, 420, "E = × 100 (1)")
    c.setFont("Helvetica-Bold", 12)
    c.drawString(320, 422, "4. Conclusão")
    c.setFont("Helvetica", 10)
    for k in range(4):
        c.drawString(320, 400 - 13 * k, f"linha {k + 1} da conclusão, na coluna da direita")
        c.drawString(60, 400 - 13 * k, f"linha {k + 1} depois da fórmula, na coluna da esquerda")
    c.save()
    corpo = " ".join(
        f"linha {k + 1} do parágrafo da coluna da esquerda, antes "
        f"linha {k + 1} do parágrafo da coluna da direita, depois"
        for k in range(6)
    )
    resto = " ".join(
        f"linha {k + 1} depois da fórmula, na coluna da esquerda linha {k + 1} da conclusão, na coluna da direita"
        for k in range(4)
    )
    _extracao(monkeypatch, lambda i: f"{corpo}\n\n### E = × 100 (1) 4. Conclusão\n\n{resto}")

    plano = lince.Leitor().preparar(p)
    r = lince.Leitor().concluir(plano, {})

    assert [t.tipo for t in plano.tarefas] == []
    assert "E = × 100 (1)" in r.markdown and "4. Conclusão" in r.markdown
    assert r.markdown.count("na coluna da esquerda") == 4 and r.markdown.count("na coluna da direita") == 4


def test_colunas_com_link_no_texto_ficam_com_a_saida_do_extrator(tmp_path, monkeypatch):
    """A remontagem das colunas é feita com o texto dos itens, sem os links que o extrator montou: com link na
    página, a saída do extrator fica, para o endereço não sumir."""
    p = tmp_path / "artigo.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 9)
    for k in range(8):
        c.drawString(60, 700 - 12 * k, f"linha {k + 1} do texto corrido da esquerda sem ponto")
        c.drawString(320, 700 - 12 * k, f"linha {k + 1} do texto corrido da direita sem ponto")
    c.save()
    emendado = " ".join(
        f"linha {k + 1} do texto corrido da esquerda sem ponto linha {k + 1} do texto corrido da direita sem ponto"
        for k in range(8)
    )
    _extracao(monkeypatch, lambda i: emendado + " [fonte dos dados](https://dados.example/serie)")

    md = lince.ler(p).markdown

    assert "[fonte dos dados](https://dados.example/serie)" in md


def test_formula_cuja_caixa_leva_texto_vizinho_nao_vira_recorte(tmp_path, monkeypatch):
    """Os pedaços que o extrator pôs no bloco da fórmula estão espalhados na linha: a caixa que os une levaria os
    rótulos entre eles, cortados. Sem uma caixa só da fórmula, o texto nativo fica e a pendência diz por quê."""
    p = tmp_path / "nota.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    c.drawString(60, 700, "A economia de cada rota é dada pela equação abaixo, em pontos percentuais.")
    c.drawString(80, 600, "E = × 100 (1)")
    for x, t in ((200, "ver nota"), (270, "fig. 2"), (330, "rota sul"), (400, "base 2025")):
        c.drawString(x, 601, t)
    c.drawString(480, 600, "Σ = ± 3")
    c.drawString(60, 500, "O resultado vale para as três rotas principais da companhia.")
    c.save()
    _extracao(
        monkeypatch,
        lambda i: (
            "A economia de cada rota é dada pela equação abaixo, em pontos percentuais.\n\n"
            "E = × 100 (1) Σ = ± 3\n\nver nota fig. 2 rota sul base 2025\n\n"
            "O resultado vale para as três rotas principais da companhia."
        ),
    )

    plano = lince.Leitor().preparar(p)
    r = lince.Leitor().concluir(plano, {})

    assert plano.tarefas == []
    assert "E = × 100 (1) Σ = ± 3" in r.markdown and "ver nota fig. 2 rota sul base 2025" in r.markdown
    assert r.cobertura.pendentes == ["página 1: localização da fórmula não confirmada"]


def test_leitura_que_move_a_virgula_nao_substitui_a_tabela_nativa(tmp_path, monkeypatch):
    """ "1,5" e "15" têm os mesmos algarismos e são valores diferentes: a leitura que perdeu a vírgula não troca a
    tabela nativa, que tem o número certo. O separador de milhar, esse sim, pode mudar ("12.345" e "12345")."""
    p = tmp_path / "contas.pdf"
    md = _contas(p).replace("150", "1,5").replace("320", "1 234,5").replace("210", "12.345")
    _extracao(monkeypatch, lambda i: md)
    leitor = lince.Leitor()
    plano = leitor.preparar(p)
    (t,) = plano.tarefas
    cabecalho = "| Período | 2022 | 2023 | 2024 |\n| --- | --- | --- | --- |\n"
    resto = "| Despesa | 211 | 222 | 243 |\n| Saldo | 61 | 12 | 77 |"
    certa = cabecalho + "| Receita | 1,5 | 12345 | 1.234,5 |\n" + resto  # o milhar pode vir sem separador
    sem_virgula = cabecalho + "| Receita | 15 | 12345 | 1.234,5 |\n" + resto

    boa = leitor.concluir(plano, {t.id: certa})
    ruim = leitor.concluir(plano, {t.id: sem_virgula})

    assert boa.cobertura.pendentes == [] and "| Receita | 1,5 | 12345 | 1.234,5 |" in boa.markdown
    assert ruim.cobertura.pendentes == [f"{t.id}: integralidade da transcrição da tabela não verificada"]
    assert "1,5" in ruim.markdown  # o valor do arquivo continua no texto


def test_tabela_sem_grade_ao_lado_de_um_grafico_nao_leva_o_grafico_no_recorte(tmp_path, monkeypatch):
    """A caixa da tabela que o extrator não localizou célula a célula ia até a margem direita da página e levava o
    gráfico vizinho junto; agora vai da primeira à última coluna da tabela."""
    p = tmp_path / "contas.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 8)
    c.drawString(57, 730, "Tabela 1 – Contas externas")
    for k, linha in enumerate(
        (("Período", "2022", "2023", "2024"), ("Receita", "150", "210", "320"), ("Despesa", "211", "222", "243"))
    ):
        for x, texto in zip((57, 140, 190, 240), linha, strict=True):
            c.drawString(x, 700 - 20 * k, texto)
    c.drawString(380, 730, "Gráfico 1 – Saldo")  # o gráfico ao lado, de x=380 em diante
    c.line(380, 640, 540, 640)
    c.line(380, 640, 380, 720)
    c.save()
    _extracao(
        monkeypatch,
        lambda i: (
            "**Tabela 1 – Contas externas** Gráfico 1 – Saldo\n\n| Período | 2022 2023 | 2024 |\n| --- | --- | --- |\n"
            "| Receita | 150 210 | 320 |\n| Despesa | 211 222 | 243 |"
        ),
    )

    (t,) = lince.Leitor().preparar(p).tarefas

    assert t.tipo == "tabela" and t.caixa[0] <= 57 and t.caixa[2] >= 255  # da primeira à última coluna
    assert t.caixa[2] < 380  # sem o gráfico


ESTATISTICA = (
    "As condições turbulentas mostraram velocidade máxima maior (*F<sub>1,107</sub>* = 401.9, *p <* 0.001) e "
    "vorticidade máxima maior (*F<sub>1,107</sub>* = 167.8, *p <* 0.001) que as laminares no mesmo ensaio."
)
EQUACAO = (
    "A energia de cada amostra do ensaio segue a relação E = m × c<sup>2</sup> + k × (a − b), com a massa "
    "medida antes de cada rodada."
)


APA = (
    "Os grupos diferiram no tempo de reação médio medido em cada sessão do experimento (*t*(48) = 2.31, *p* = .025, "
    "*r* = .32, *d* = .65) e também na precisão."
)
POLINOMIO = (
    "A curva ajustada aos pontos medidos em cada rodada do ensaio segue a relação y = 2x<sup>2</sup> + 3x − 1 para "
    "todos os casos."
)


@pytest.mark.parametrize(
    ("bloco", "formula"),
    [
        (ESTATISTICA, False),
        (APA, False),  # o número sem o zero, como no padrão da APA
        (EQUACAO, True),  # o sinal seguido de letra
        (POLINOMIO, True),  # o número seguido de letra é coeficiente
        (POLINOMIO.replace("2x", "0.5x"), True),  # também o decimal: a vírgula ou o ponto dele não fecha o número
    ],
)
def test_estatistica_no_paragrafo_nao_vira_formula_e_a_equacao_continua(tmp_path, monkeypatch, bloco, formula):
    """No artigo da PLOS, o parágrafo que relata "F1,107 = 401.9, p < 0.001" tinha densidade de símbolos de fórmula e
    virava um recorte de fórmula sobre a figura, ou a pendência de fórmula não localizada. A igualdade seguida de
    número no meio da prosa é estatística e fica no parágrafo; a seguida de letra, ou de um número que uma letra
    continua, é equação e continua indo para a leitura visual."""
    p = tmp_path / "artigo.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 9)
    texto = re.sub(r"</?su[bp]>|\*", "", bloco)
    for k in range(0, len(texto), 95):
        c.drawString(60, 700 - 12 * (k // 95), texto[k : k + 95])
    c.save()
    _extracao(monkeypatch, lambda i: bloco)

    plano = lince.Leitor().preparar(p)
    pendentes = lince.Leitor().concluir(plano, {}).cobertura.pendentes

    assert bool([t.tipo for t in plano.tarefas] + [x for x in pendentes if "fórmula" in x]) == formula


def _paragrafo(caminho, recuo=0, vao=0, fim=","):
    """Um parágrafo de seis linhas cuja quarta começa na linha abaixo da que tem o subscrito; `recuo` e `vao` (pontos)
    deslocam a quarta linha para a direita e para baixo, e as que vêm depois com ela; `fim` fecha a terceira."""
    c = canvas.Canvas(str(caminho), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    linhas = [
        "As condições turbulentas mostraram velocidade máxima maior que a das",
        "condições laminares em todas as velocidades testadas no túnel de",
        f"natação, com vorticidade também maior (F1,107 = 167.8, p < 0.001{fim}",
        "Fig 2D), e a intensidade do cisalhamento seguiu o mesmo padrão em",
        "cada uma das rodadas, sem diferença entre os cardumes testados",
        "nas duas condições do escoamento medido",
    ]
    for k, linha in enumerate(linhas):
        c.drawString(60 + (recuo if k >= 3 else 0), 700 - 12 * k - (vao if k >= 3 else 0), linha)
    c.save()
    return " ".join(linhas[:3]), " ".join(linhas[3:])


@pytest.mark.parametrize(
    ("recuo", "vao", "fim", "juntou"),
    [
        (0, 0, ",", True),  # a linha logo abaixo, na mesma margem: o mesmo parágrafo
        (15, 0, ",", False),  # recuada: parágrafo novo
        (0, 12, ",", False),  # com o vão de uma linha: parágrafo novo
        (0, 0, ").", False),  # a frase de cima termina: o extrator pode ter razão
    ],
)
def test_paragrafo_partido_pelo_extrator_volta_a_ser_um(tmp_path, monkeypatch, recuo, vao, fim, juntou):
    """No artigo da PLOS, o extrator partia o parágrafo na linha com subscrito ("… p < 0.001," / "Fig 2D), …"): o
    subscrito deixa a linha mais alta, e o vão até a seguinte parece o de um parágrafo novo. Pelas posições das
    linhas, os dois pedaços voltam a ser um parágrafo; recuo, vão ou frase terminada mantêm a separação."""
    p = tmp_path / "artigo.pdf"
    cima, baixo = _paragrafo(p, recuo, vao, fim)
    _extracao(monkeypatch, lambda i: f"## Resultados\n\n{cima}\n\n{baixo}")

    md = lince.ler(p).markdown

    assert (f"{cima}\n{baixo}" in md) == juntou
    assert cima in md and baixo in md


def test_numeros_de_eixo_e_titulo_de_tabela_nao_viram_paragrafo(tmp_path, monkeypatch):
    """Linhas vizinhas sem prosa (os números do eixo de um gráfico na PNAD, o título em negrito de uma tabela do EIA e
    a linha do cabeçalho logo abaixo dele) não são um parágrafo partido: cada uma continua no seu bloco."""
    p = tmp_path / "boletim.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    for k, linha in enumerate(["4.000 8,0", "3.500 3.831 3.943 3.897", "Tabela 3e. Consumo Mundial de Combustíveis"]):
        c.drawString(60, 700 - 12 * k, linha)
    c.drawString(60, 664, "Administração de Informação de Energia | Perspectiva de Curto Prazo")
    c.save()
    blocos = [
        "4.000 8,0",
        "3.500 3.831 3.943 3.897",
        "**Tabela 3e. Consumo Mundial de Combustíveis**",
        "Administração de Informação de Energia | Perspectiva de Curto Prazo",
    ]
    _extracao(monkeypatch, lambda i: "\n\n".join(blocos))

    md = lince.ler(p).markdown

    assert all(f"\n\n{b}\n\n" in f"\n\n{md}\n\n" for b in blocos[:2])
    assert f"{blocos[2]}\n\n{blocos[3]}" in md


def test_paragrafo_partido_no_alto_da_pagina_com_a_ultima_linha_em_pedacos(tmp_path, monkeypatch):
    """A última linha do pedaço de cima em dois pedaços (o vão depois do itálico separa os itens) nas primeiras linhas
    da página: a margem do parágrafo é a do primeiro pedaço, e os dois blocos se juntam como mais abaixo."""
    p = tmp_path / "artigo.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    a1, a2, a3 = "o cardume nadou mais rápido no escoamento turbulento que no laminar,", "com vorticidade", "maior"
    b1 = "em cada rodada, e o cisalhamento seguiu o mesmo padrão nas duas condições"
    c.drawString(60, 800, a1)
    c.drawString(60, 788, a2)
    c.drawString(60 + c.stringWidth(a2 + "    ", "Helvetica", 10), 788, a3)
    c.drawString(60, 776, b1)
    c.save()
    _extracao(monkeypatch, lambda i: f"{a1} {a2} *{a3}*\n\n{b1}")

    md = lince.ler(p).markdown

    assert f"{a1} {a2} *{a3}*\n{b1}" in md


def test_linha_em_letra_menor_logo_abaixo_nao_se_junta(tmp_path):
    """A fonte de um gráfico em letra menor logo abaixo do título dele, sem vão e na mesma margem, não é a continuação
    do título: o extrator a separou pela letra, e ela fica no seu bloco."""
    p = tmp_path / "boletim.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    c.drawString(60, 790, "A taxa de desocupação caiu em todas as regiões no trimestre encerrado em junho.")
    c.drawString(60, 760, "Gráfico 2 – Taxa de desocupação por grupo de idade no segundo trimestre")
    c.setFont("Helvetica", 8)
    c.drawString(60, 750, "Fonte: IBGE, Diretoria de Pesquisas, Pesquisa Nacional por Amostra de Domicílios")
    c.setFont("Helvetica", 10)
    c.drawString(60, 720, "O nível da ocupação ficou estável em relação ao trimestre anterior.")
    c.save()

    md = lince.ler(p).markdown

    assert "segundo trimestre\n\nFonte: IBGE" in md


def test_linha_do_rodape_vai_para_o_fim_da_pagina(tmp_path, monkeypatch):
    """PNAD: o extrator lia a nota do canto esquerdo do rodapé com a coluna da esquerda, e ela caía no meio do texto
    da coluna da direita. A linha da borda de baixo vem no fim da página, na ordem dela."""
    p = tmp_path / "boletim.pdf"
    c = canvas.Canvas(str(p), pagesize=(595, 842))
    c.setFont("Helvetica", 10)
    for k in range(6):
        c.drawString(40, 700 - 13 * k, f"linha {k + 1} da coluna da esquerda")
        c.drawString(320, 700 - 13 * k, f"linha {k + 1} da coluna da direita")
    c.setFont("Helvetica", 7)
    c.drawString(40, 22, "1) IPCA médio dos trimestres.")
    c.drawString(380, 22, "Divulgação: sexta-feira, 14 de novembro de 2025")
    c.save()
    esquerda = " ".join(f"linha {k + 1} da coluna da esquerda" for k in range(6))
    direita = " ".join(f"linha {k + 1} da coluna da direita" for k in range(6))
    _extracao(
        monkeypatch,
        lambda i: (
            f"{esquerda}\n\n1) IPCA médio dos trimestres.\n\n{direita}\n\n"
            "Divulgação: sexta-feira, 14 de novembro de 2025"
        ),
    )

    md = lince.ler(p).markdown

    assert md.rstrip().endswith(
        f"{direita}\n\n1) IPCA médio dos trimestres.\n\nDivulgação: sexta-feira, 14 de novembro de 2025"
    )


def test_titulo_igual_ao_rodape_fica_no_topo(tmp_path, monkeypatch):
    """Census: o rodapé repete o título da página ("1 Poverty in the United States: 2023 U.S. Census Bureau"), e o
    extrator o junta num bloco com o número. O bloco de texto igual é o título do topo, que fica onde está."""
    p = tmp_path / "relatorio.pdf"
    c = canvas.Canvas(str(p), pagesize=(612, 792))
    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, 720, "Poverty in the United States: 2023")
    c.setFont("Helvetica", 10)
    for k in range(6):
        c.drawString(72, 680 - 13 * k, f"linha {k + 1} do texto da página")
    c.setFont("Helvetica", 7)
    c.drawString(40, 35, "1")
    c.drawString(240, 35, "Poverty in the United States: 2023")
    c.drawString(480, 35, "U.S. Census Bureau")
    c.save()
    corpo = " ".join(f"linha {k + 1} do texto da página" for k in range(6))
    _extracao(
        monkeypatch,
        lambda i: (
            f"# Poverty in the United States: 2023\n\n{corpo}\n\n**1** Poverty in the United States: 2023\n\n"
            "U.S. Census Bureau"
        ),
    )

    md = lince.ler(p).markdown

    assert md.split("-->", 1)[1].lstrip().startswith("# Poverty in the United States: 2023")
