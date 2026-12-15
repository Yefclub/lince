"""A citação e a releitura se referem ao mesmo recorte do PDF, inclusive na volta de duas fases."""

import io

import pytest
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas
from test_pdf_estrutura_nativa import _painel

import lince
from lince.conferencia_visual import avisos_transcricao


def test_citar_e_reler_grafico_sem_mudar_resultado(tmp_path):
    arquivo = tmp_path / "painel.pdf"
    _painel(arquivo)
    leitor = lince.Leitor()
    plano = leitor.preparar(arquivo)
    resultado = leitor.concluir(plano, {})
    trecho = next(b for b in resultado.estrutura["blocos"] if b["origem"] == "visao")
    antes = resultado.markdown
    pagina = lince.imagens_das_paginas(arquivo, [1])[1]
    citacao = lince.citacao_visual(arquivo, trecho)
    with Image.open(io.BytesIO(pagina)) as ref, Image.open(io.BytesIO(citacao)) as marcada:
        assert marcada.size == ref.size
        assert marcada.getpixel((5, 5)) == ref.getpixel((5, 5))
        assert marcada.tobytes() != ref.tobytes()
    imagens = []

    def ler(imagem, instrucao):
        imagens.append(imagem)
        assert lince.prazo_restante() > 0
        return "Entregas, julho 62 mil."

    resposta = lince.reler_bloco(arquivo, trecho, lince.FuncaoLeitor(ler), prazo=15)
    assert imagens == [lince.imagens_das_paginas(arquivo, [1], lado=2048, regiao=tuple(trecho["caixa"]))[1]]
    assert not resposta.pendencia and resposta.texto.endswith("62 mil.")
    assert resultado.markdown == antes and lince.prazo_restante() is None
    assert lince.reler_bloco(arquivo, trecho, lince.FuncaoLeitor(lambda *_: "")).pendencia
    for caixa in (None, [-1, 0, 1, 1], [1, 1, 0, 0], [0, 0, 0, 1]):
        with pytest.raises(ValueError, match="caixa|Caixa"):
            lince.reler_bloco(arquivo, trecho | {"caixa": caixa}, lince.FuncaoLeitor(ler))


def test_valor_divergente_tem_bloco_e_pendencia_sem_mudar_a_transcricao(tmp_path):
    from starlette.testclient import TestClient
    from test_servidor import ESPERA, A, conforme, enviar

    from lince.servidor import criar_app

    p = tmp_path / "painel.pdf"
    c = canvas.Canvas(str(p))
    c.drawString(60, 760, "Boletim de dados.")
    c.drawImage(ImageReader(Image.new("RGB", (800, 400), "lightblue")), 60, 400, width=400, height=200)
    c.drawString(115, 510, "Entrega: 62 kg")
    c.drawString(115, 490, "Venda: 75 kg")
    c.save()
    l = lince.Leitor()
    plano = l.preparar(p)
    (tarefa,) = plano.tarefas
    resultado = l.concluir(plano, {tarefa.id: "Entrega: 26 kg\nVenda: 75 kg"})
    b = next(b for b in resultado.estrutura["blocos"] if b.get("tarefa") == tarefa.id)
    assert b["conferencias"] == ["valor_divergente"]
    assert "Entrega: 26 kg" in resultado.markdown
    assert any(tarefa.id in aviso and "valor de campo" in aviso for aviso in resultado.cobertura.pendentes)
    with TestClient(criar_app(["token-a"])) as api:
        envio = enviar(api, ("painel.pdf", p.read_bytes()), A | ESPERA, modo="tarefas")
        prep = conforme(envio, "/v1/sessoes", "post").json()["itens"][0]["resultado"]
        pedido = {"plano": prep["plano"], "respostas": {prep["tarefas"][0]["id"]: "Entrega: 26 kg\nVenda: 75 kg"}}
        resp = api.post("/v1/montagens", headers=A, json=pedido)
        estrutura = conforme(resp, "/v1/montagens", "post").json()["estrutura"]
        assert any("valor_divergente" in b.get("conferencias", []) for b in estrutura["blocos"])
        assert "conferencias" not in estrutura["paginas_visuais"][0]


@pytest.mark.parametrize(
    "texto", ["Entrega: 62,0 kg", "Entrega: 26 t", "Entrega: 26 kg\nEntrega: 62 kg", "Entrega: 6.200 kg"]
)
def test_valores_iguais_ou_nao_comparaveis_nao_disparam_alerta(texto):
    assert not avisos_transcricao(texto, "Entrega: 62 kg", {})
