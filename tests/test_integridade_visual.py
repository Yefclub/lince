"""As duas faixas de um scan, as tabelas que atravessam a página e as fontes do SVG."""

import io
from pathlib import Path

import pytest
import reportlab
import resvg_py
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from lince import Leitor, _desenhar


def _laudo(tmp_path):
    linhas = [f"Laudo 1, linha {j + 1}: leitura do equipamento {j}." for j in range(60)]
    im = Image.new("L", (1240, 1754), "white")
    desenho = ImageDraw.Draw(im)
    for j, linha in enumerate(linhas):
        desenho.text((80, 60 + 27 * j), linha)
    arquivo = tmp_path / "laudo.pdf"
    c = canvas.Canvas(str(arquivo), pagesize=A4)
    c.drawImage(ImageReader(im), 0, 0, *A4)
    c.save()
    return Leitor().preparar(arquivo), linhas


def test_linha_numerada_na_sobreposicao_sai_uma_vez_e_cada_faixa_conserva_seu_bloco(tmp_path):
    plano, linhas = _laudo(tmp_path)
    cima, baixo = plano.tarefas
    assert cima.caixa[1] < baixo.caixa[3]
    respostas = {cima.id: "\n".join(linhas[:31]), baixo.id: "\n".join(linhas[30:])}
    leitor = Leitor()
    r = leitor.concluir(plano, respostas)
    assert [ln for ln in r.markdown.splitlines() if ln.startswith("Laudo")] == linhas
    a, b = r.estrutura["blocos"]
    for bloco, tarefa, texto in ((a, cima, linhas[:31]), (b, baixo, linhas[31:])):
        assert bloco["tarefa"] == tarefa.id and bloco["estado"] == "lida" and bloco["pagina"] == 1
        trecho = r.markdown[slice(*bloco["trecho"])]
        assert trecho.splitlines() == [f"<!-- lido pela IA: {tarefa.id} -->", *texto]
    assert r.cobertura.leituras_ia == 2 and len(r.cobertura.pendentes) == 2
    assert all("integralidade da transcrição visual não verificada" in p for p in r.cobertura.pendentes)
    faltou = leitor.concluir(plano, {baixo.id: respostas[baixo.id]})
    assert linhas[30] in faltou.markdown and f"{cima.id}: sem resposta" in faltou.cobertura.pendentes
    assert faltou.estrutura["blocos"][0]["estado"] == "nao_lida"


def test_repeticao_sem_prova_da_sobreposicao_fica_intacta(tmp_path):
    plano, linhas = _laudo(tmp_path)
    cima, baixo = plano.tarefas
    for antes, repetida, depois in (
        ("30. OK", "31. OK", "32. OK"),  # sequência correta, mas curta
        (linhas[29], "Todos os instrumentos foram conferidos nesta etapa.", linhas[31]),
        (linhas[29], linhas[8], linhas[31]),  # a mesma linha também aparece no meio da primeira faixa
        (linhas[29], linhas[30], linhas[34]),  # numeração interrompida
    ):
        acima = [*linhas[:29], antes, repetida]
        abaixo = [repetida, depois, *linhas[35:]]
        r = Leitor().concluir(plano, {cima.id: "\n".join(acima), baixo.id: "\n".join(abaixo)})
        assert r.markdown.splitlines().count(repetida) == (acima + abaixo).count(repetida)

    # A segunda metade trouxe só a linha comum. Não pode sumir nem parecer completa.
    parcial = Leitor().concluir(plano, {cima.id: "\n".join(linhas[:31]), baixo.id: linhas[30]})
    assert parcial.markdown.count(linhas[30]) == 2
    assert any("faixa 2/2" in p and "transcrição visual parcial" in p for p in parcial.cobertura.pendentes)


def _tabelas(
    tmp_path, *, cabecalho="Unidade", coluna=190, alto=744, intervalo=False, meio=False, igual=False, total=False
):
    arquivo = tmp_path / "tabelas.pdf"
    c = canvas.Canvas(str(arquivo), pagesize=(500, 800))
    paginas = [(190, 5), (alto, 5)]
    if meio:
        paginas.insert(1, (744, 31))
    for pagina, (topo, n) in enumerate(paginas):
        c.setFont("Helvetica", 10)
        if intervalo and pagina:
            c.drawString(60, 780, "Outro levantamento independente, feito em outra unidade.")
        base = 0 if igual else 100 * pagina
        for j in range(n + 1):
            linha = ("Produto", cabecalho if pagina else "Unidade", "Valor")
            if j:
                produto = "Total" if total and not pagina and j == n else f"Produto {base + j}"
                linha = (produto, f"Item {j}", f"{base + 20 + j},00")
            for x, celula in zip((60, coluna if pagina else 190, 310), linha, strict=True):
                c.drawString(x, topo - j * 22, celula)
        c.showPage()
    c.save()
    return Leitor().ler(arquivo)


def test_tabela_continua_em_tres_paginas_sem_alterar_blocos_ou_markdown(tmp_path):
    r = _tabelas(tmp_path, meio=True)
    assert r.estrutura["tabelas_continuadas"] == [{"blocos": [1, 2, 3], "paginas": [1, 2, 3]}]
    assert r.markdown.count("| Produto | Unidade | Valor |") == 3
    for n, b in enumerate(r.estrutura["blocos"], 1):
        assert b["ordem"] == b["pagina"] == n and b["tipo"] == "tabela" and b["caixa"]
        assert r.markdown[slice(*b["trecho"])].startswith("| Produto | Unidade | Valor |\n")


@pytest.mark.parametrize(
    "mudanca",
    [{"cabecalho": "Volume"}, {"coluna": 220}, {"alto": 530}, {"intervalo": True}, {"igual": True}, {"total": True}],
)
def test_tabelas_independentes_nao_se_associam(tmp_path, mudanca):
    r = _tabelas(tmp_path, **mudanca)
    assert sum(b["tipo"] == "tabela" for b in r.estrutura["blocos"]) == 2
    assert "tabelas_continuadas" not in r.estrutura


def _rotulo(texto, **fontes):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="80">'
        f'<text x="10" y="50" font-size="40">{texto}</text></svg>'
    )
    png = bytes(resvg_py.svg_to_bytes(svg_string=svg, background="#ffffff", skip_system_fonts=True, **fontes))
    return Image.open(io.BytesIO(png)).convert("L")


def test_svg_so_com_uma_fonte_de_sistema_desenha_os_acentos(tmp_path):
    try:
        fonte = Path(ImageFont.truetype("DejaVuSans.ttf", 16).path)  # Docker e CI
    except OSError:
        fonte = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"  # também no Windows sem DejaVu
    local = tmp_path / fonte.name
    local.write_bytes(fonte.read_bytes())
    fontes = _desenhar.opcoes_de_fonte(diretorios=[tmp_path], pasta=tmp_path)
    com_acento = _rotulo("Á", font_dirs=[str(tmp_path)], **fontes)
    sem_acento = _rotulo("A", font_dirs=[str(tmp_path)], **fontes)
    assert com_acento.getextrema()[0] == 0 and com_acento.tobytes() != sem_acento.tobytes()
    assert "font_files" not in fontes  # só a reserva temporária é removida no fim da leitura


def test_svg_sem_fontes_do_sistema_ainda_desenha_com_a_reserva(tmp_path):
    fontes = _desenhar.opcoes_de_fonte(diretorios=[tmp_path], pasta=tmp_path)
    assert _rotulo("Teste", **fontes).getextrema()[0] == 0
    assert [Path(f).parent for f in fontes["font_files"]] == [tmp_path]
