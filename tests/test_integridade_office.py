"""O que aparece no código é o que a edição endereça, inclusive em gráficos e planilhas esparsos."""

import io
import zipfile
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from lince import codigo
from lince.codigo import OperacaoInvalida, pptx, xlsx

_C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _salvar(objeto):
    buf = io.BytesIO()
    objeto.save(buf)
    return buf.getvalue()


def _slide(dados, tipo=XL_CHART_TYPE.LINE):
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.shapes.add_chart(tipo, Inches(1), Inches(1), Inches(4), Inches(3), dados)
    return _salvar(prs)


def _alterar_xml(arquivo, mudar, parte="ppt/charts/chart1.xml"):
    saida = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(arquivo)) as entrada, zipfile.ZipFile(saida, "w") as novo:
        for info in entrada.infolist():
            dados = entrada.read(info)
            if info.filename == parte:
                raiz = etree.fromstring(dados)
                mudar(raiz)
                dados = etree.tostring(raiz)
            novo.writestr(info, dados)
    return saida.getvalue()


def _serie(arquivo):
    return pptx.extrair(arquivo)["slides"][0]["formas"][0]["grafico"]["series"][0]


def _planilha_embutida(arquivo):
    with zipfile.ZipFile(io.BytesIO(arquivo)) as z:
        dados = z.read(next(n for n in z.namelist() if n.endswith(".xlsx")))
    return openpyxl.load_workbook(io.BytesIO(dados)).active


@pytest.fixture
def mensal():
    dados = CategoryChartData()
    dados.categories = ["Jan", "Fev", "Mar", "Abr", "Mai"]
    dados.add_series("Pedidos", (None, 0, None, 40, None))
    return _slide(dados)


def test_abril_continua_em_abril_no_codigo_e_na_planilha_embutida(mensal):
    serie = _serie(mensal)
    assert serie["valores"] == [None, 0, None, 40, None]
    ponto = serie["valores"].index(40)
    assert serie["categorias"][ponto] == "Abr"
    op = {"op": "valor_grafico", "alvo": serie["id"], "ponto": ponto, "valor": 42}
    novo, rel = codigo.editar(mensal, "pedidos.pptx", [op])
    assert rel["aplicadas"][0]["celula"] == "Sheet1!B5"
    assert _serie(novo)["valores"] == [None, 0, None, 42, None]
    assert [c.value for c in _planilha_embutida(novo)["B"]][1:] == [None, 0, None, 42, None]
    with pytest.raises(OperacaoInvalida) as erro:
        codigo.editar(mensal, "pedidos.pptx", [dict(op, ponto=2)])
    assert erro.value.codigo == "alvo-inexistente"


def test_ponto_fora_da_referencia_nao_sobrescreve_celula_vizinha(mensal):
    def encurtar(raiz):
        raiz.find(f".//{_C}val//{_C}f").text = "Sheet1!$B$2:$B$4"

    arquivo = _alterar_xml(mensal, encurtar)
    op = {"op": "valor_grafico", "alvo": _serie(arquivo)["id"], "ponto": 3, "valor": 42}
    novo, rel = codigo.editar(arquivo, "pedidos.pptx", [op])
    assert _serie(novo)["valores"][3] == 42
    assert _planilha_embutida(novo)["B5"].value == 40
    assert rel["aplicadas"][0]["celula"] is None and any("só o gráfico" in a for a in rel["avisos"])


def test_ponto_ambiguo_ou_fracionario_recusa_edicao(mensal):
    def duplicar_indice(raiz):
        raiz.find(f".//{_C}val//{_C}pt[@idx='3']").set("idx", "01")

    op = {"op": "valor_grafico", "alvo": _serie(mensal)["id"], "ponto": 1, "valor": 42}
    with pytest.raises(OperacaoInvalida) as erro:
        codigo.editar(_alterar_xml(mensal, duplicar_indice), "pedidos.pptx", [op])
    assert erro.value.codigo == "alvo-ambiguo"
    with pytest.raises(OperacaoInvalida) as erro:
        codigo.editar(mensal, "pedidos.pptx", [dict(op, ponto=1.5)])
    assert erro.value.codigo == "operacao-invalida"


def test_dispersao_cruza_x_e_y_por_indice_e_edita_somente_y():
    dados = XyChartData()
    s = dados.add_series("Medição")
    for x, y in [(1.25, 4), (2.5, 5), (3.75, 6)]:
        s.add_data_point(x, y)

    def esparsar(raiz):
        for eixo, indice in [("xVal", 0), ("yVal", 1)]:
            pt = raiz.find(f".//{_C}{eixo}//{_C}pt[@idx='{indice}']")
            pt.getparent().remove(pt)
        # Índice no arquivo, independentemente da ordem física e dos zeros à esquerda.
        ultimo = raiz.find(f".//{_C}yVal//{_C}pt[@idx='2']")
        ultimo.set("idx", "02")
        ultimo.getparent().insert(2, ultimo)

    arquivo = _alterar_xml(_slide(dados, XL_CHART_TYPE.XY_SCATTER), esparsar)
    serie = _serie(arquivo)
    assert serie["categorias"] == [None, 2.5, 3.75]
    assert serie["valores"] == [4, None, 6]
    op = {"op": "valor_grafico", "alvo": serie["id"], "ponto": 2, "valor": 0}
    novo, _ = codigo.editar(arquivo, "medicao.pptx", [op])
    assert _serie(novo)["valores"] == [4, None, 0]
    assert [c.value for c in _planilha_embutida(novo)[4]] == [3.75, 0]


def test_eixo_de_data_mantem_o_numero_e_oferece_a_data_iso():
    dados = CategoryChartData()
    dados.categories = [date(2026, 1, 1), date(2026, 2, 1)]
    dados.add_series("Saldo", (0, 9))
    arquivo = _slide(dados)
    serie = _serie(arquivo)
    assert [float(v) for v in serie["categorias"]] == [46023, 46054]
    assert serie["datas"] == ["2026-01-01", "2026-02-01"]
    mac = _alterar_xml(arquivo, lambda raiz: raiz.find(_C + "date1904").set("val", "1"))
    assert _serie(mac)["datas"] == ["2030-01-02", "2030-02-02"]


@pytest.mark.parametrize(("tag", "atributo"), [("ptCount", "val"), ("pt", "idx")])
def test_indice_gigante_fica_registrado_sem_expandir_a_serie(mensal, tag, atributo):
    def inflar(raiz):
        raiz.find(f".//{_C}val//{_C}{tag}").set(atributo, "4294967295")

    serie = _serie(_alterar_xml(mensal, inflar))
    assert "teto" in serie["falha"]
    assert not serie["valores"]


@pytest.fixture
def planilha():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Dados"
    ws.append([True, False, 1, 0, "=C1+D1"])
    return _salvar(wb)


@pytest.mark.parametrize(
    ("alvo", "condicao"),
    [
        ("A1", {"se_valor": 1}),
        ("B1", {"se_valor": 0.0}),
        ("C1", {"se_valor": True}),
        ("D1", {"se_valor": False}),
        ("E1", {"se_valor": None}),
        ("E1", {"se_formula": None}),
        ("E1", {"se_formula": "=C1-D1"}),
        ("F1", {"se_formula": "=C1+D1"}),
    ],
)
def test_conflito_de_tipo_ou_formula_cancela_o_pedido(planilha, alvo, condicao):
    ops = [
        {"op": "celula", "alvo": "Dados!A2", "valor": "novo"},
        {"op": "celula", "alvo": f"Dados!{alvo}", "valor": 8, **condicao},
    ]
    with pytest.raises(OperacaoInvalida) as erro:
        codigo.editar(planilha, "dados.xlsx", ops)
    assert erro.value.codigo == "conflito" and erro.value.indice == 1
    assert erro.value.alvo == f"Dados!{alvo}"


def test_precondicao_distingue_celula_vazia_e_formula_e_aceita_numero_equivalente(planilha):
    ops = [
        {"op": "celula", "alvo": "Dados!A1", "valor": False, "se_valor": True},
        {"op": "celula", "alvo": "Dados!C1", "valor": 3, "se_valor": 1.0, "se_formula": None},
        {"op": "celula", "alvo": "Dados!E1", "formula": "=C1-D1", "se_formula": "=C1+D1"},
        {"op": "celula", "alvo": "Dados!F1", "valor": "novo", "se_valor": None},
    ]
    novo, _ = codigo.editar(planilha, "dados.xlsx", ops)
    ws = openpyxl.load_workbook(io.BytesIO(novo)).active
    assert [c.value for c in ws[1]] == [False, False, 3, 0, "=C1-D1", "novo"]


def test_leitura_de_uma_celula_em_xlsm_real():
    arquivo = (Path(__file__).parent / "fixtures" / "reais" / "poi_SimpleMacro.xlsm").read_bytes()
    celulas = xlsx.ler_intervalo(arquivo, "Sheet1", "A1")["celulas"]
    assert celulas == [{"id": "Sheet1!A1", "valor": "This is a macro workbook"}]


def test_formula_compartilhada_sem_texto_proprio_nao_satisfaz_se_formula_nula():
    wb = openpyxl.Workbook()
    wb.active.append([1, "=A1"])
    wb.active.append([0, "=A2"])

    def compartilhar(raiz):
        for ref, valor in [("B1", "1"), ("B2", "0")]:
            c = raiz.find(f".//{_S}c[@r='{ref}']")
            c.find(_S + "v").text = valor
            f = c.find(_S + "f")
            f.attrib.update({"t": "shared", "si": "0"})
            if ref == "B1":
                f.set("ref", "B1:B2")
            else:
                f.text = None

    arquivo = _alterar_xml(_salvar(wb), compartilhar, "xl/worksheets/sheet1.xml")
    assert xlsx.ler_intervalo(arquivo, "Sheet", "B2")["celulas"] == [
        {"id": "Sheet!B2", "valor": 0, "formula": None, "formula_compartilhada": "0"}
    ]
    op = {"op": "celula", "alvo": "Sheet!B2", "valor": 9, "se_valor": 0, "se_formula": None}
    with pytest.raises(OperacaoInvalida) as erro:
        codigo.editar(arquivo, "p.xlsx", [op])
    assert erro.value.codigo == "conflito"


def test_intervalo_depois_do_corte_reusa_enderecos_valores_formulas_e_datas():
    wb = openpyxl.Workbook(write_only=True)
    ws = wb.create_sheet("Medições")
    for linha in range(1000):
        ws.append([linha] * 50)
    ws.append(["fora", 0, False, "=B1001+1", date(2026, 1, 1), "fora"])
    arquivo = _salvar(wb)
    completo = codigo.extrair(arquivo, "medicoes.xlsx")
    assert completo["abas"][0]["truncada"]
    assert completo["abas"][0]["celulas"][-1]["id"] == "Medições!AX1000"
    trecho = xlsx.ler_intervalo(arquivo, "Medições", "B1001:E1001")
    assert trecho["aba"] == "Medições" and trecho["intervalo"] == "B1001:E1001"
    assert trecho["sha256"] == completo["sha256"]
    assert trecho["celulas"] == [
        {"id": "Medições!B1001", "valor": 0},
        {"id": "Medições!C1001", "valor": False},
        {"id": "Medições!D1001", "valor": None, "formula": "=B1001+1"},
        {"id": "Medições!E1001", "valor": 46023, "data": "2026-01-01"},
    ]


def test_intervalo_omite_linhas_colunas_e_abas_ocultas():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["visível", "coluna", "=A1"])
    ws.append(["linha", "linha", "linha"])
    ws.row_dimensions[2].hidden = True
    ws.column_dimensions["B"].hidden = True
    ws["D1"] = "=1+1"
    ws["D1"].protection = openpyxl.styles.Protection(hidden=True)
    ws.protection.sheet = True
    for estado in ["hidden", "veryHidden"]:
        aba = wb.create_sheet(estado)
        aba["A1"] = "oculta"
        aba.sheet_state = estado
    arquivo = _salvar(wb)
    assert xlsx.ler_intervalo(arquivo, ws.title, "a1:d2")["celulas"] == [
        {"id": "Sheet!A1", "valor": "visível"},
        {"id": "Sheet!C1", "valor": None, "formula": "=A1"},
    ]
    for aba in ["hidden", "veryHidden", "inexistente"]:
        with pytest.raises(OperacaoInvalida) as erro:
            xlsx.ler_intervalo(arquivo, aba, "A1")
        assert erro.value.codigo == "alvo-inexistente"


def test_intervalo_preserva_valor_exibido_sem_revelar_formula_protegida_nem_valor_mascarado():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([42, "=4+5", 16, 0, 7])
    ws["B2"] = "=4+5"
    for ref in ["A1", "B1", "B2"]:
        ws[ref].protection = openpyxl.styles.Protection(hidden=True)
    ws.protection.sheet = True
    ws["C1"].number_format = ";;;"
    ws["D1"].number_format = ws["E1"].number_format = "0;-0;;@"

    def com_cache(raiz):
        for ref in ["B1", "B2"]:
            c = raiz.find(f".//{_S}c[@r='{ref}']")
            c.find(_S + "v").text = "9"
            f = c.find(_S + "f")
            f.attrib.update({"t": "shared", "si": "0"})
            if ref == "B1":
                f.set("ref", "B1:B2")
            else:
                f.text = None

    arquivo = _alterar_xml(_salvar(wb), com_cache, "xl/worksheets/sheet1.xml")
    assert xlsx.ler_intervalo(arquivo, "Sheet", "A1:E2")["celulas"] == [
        {"id": "Sheet!A1", "valor": 42},
        {"id": "Sheet!B1", "valor": 9},
        {"id": "Sheet!E1", "valor": 7},
        {"id": "Sheet!B2", "valor": 9},
    ]


def test_texto_acima_do_teto_exige_um_intervalo_menor(monkeypatch):
    wb = openpyxl.Workbook()
    wb.active.append(["relatório", "relatório"])
    arquivo = _salvar(wb)
    monkeypatch.setattr(xlsx, "TEXTO_INTERVALO_MAX", 20)
    with pytest.raises(OperacaoInvalida) as erro:
        xlsx.ler_intervalo(arquivo, "Sheet", "A1:B1")
    assert erro.value.codigo == "texto-grande"
    assert xlsx.ler_intervalo(arquivo, "Sheet", "A1")["celulas"] == [{"id": "Sheet!A1", "valor": "relatório"}]


@pytest.mark.parametrize("faixa", ["", "A1:", "A:C", "XFE1", "A1048577", "A1:B25001", "Dados!A1", "A1:C3,E3"])
def test_intervalo_recusa_referencias_invalidas_ou_acima_do_teto(planilha, faixa):
    with pytest.raises(OperacaoInvalida) as erro:
        xlsx.ler_intervalo(planilha, "Dados", faixa)
    assert erro.value.codigo == "alvo-invalido"
