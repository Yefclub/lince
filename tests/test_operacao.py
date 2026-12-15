"""Entrega, prontidão, métricas e projeções opcionais da API."""

import io
import json
from datetime import datetime

import openpyxl
import pytest
from starlette.testclient import TestClient
from test_servidor import ESPERA, A, B, conforme, enviar

from lince import antivirus
from lince.servidor import ENTREGA_PRAZO, REENTREGA, criar_app


@pytest.fixture
def cliente():
    with TestClient(criar_app(["token-a", "token-b"])) as c:
        yield c


@pytest.mark.parametrize("esperar", [True, False])
def test_expiracao_da_primeira_entrega(cliente, esperar):
    resp = enviar(cliente, ("texto.txt", b"Exemplo"), A | ESPERA if esperar else A)
    primeira = conforme(resp, "/v1/sessoes", "post").json()
    sid = primeira["id"]
    rota = f"/v1/sessoes/{sid}"
    if not esperar:
        assert cliente.app.state.servico.sessoes[sid]["pronta"].wait(10)
        if primeira["estado"] != "concluida":
            resumo = conforme(cliente.get("/v1/sessoes", headers=A), "/v1/sessoes", "get").json()["sessoes"][0]
            assert segundos(resumo) == ENTREGA_PRAZO
            primeira = conforme(cliente.get(rota, headers=A), "/v1/sessoes/{id}", "get").json()
    repetida = conforme(cliente.get(rota, headers=A), "/v1/sessoes/{id}", "get").json()
    assert primeira["expira_em"] == repetida["expira_em"]
    assert REENTREGA <= segundos(primeira) < REENTREGA + 10


def segundos(s):
    return (datetime.fromisoformat(s["expira_em"]) - datetime.fromisoformat(s["concluida_em"])).total_seconds()


def test_metricas_por_cliente_e_prontidao(cliente, monkeypatch):
    for caminho in ("/v1/metricas", "/v1/prontidao"):
        assert conforme(cliente.get(caminho), caminho, "get").status_code == 401
        assert conforme(cliente.get(caminho, headers=A), caminho, "get").status_code == 200
    r = conforme(enviar(cliente, ("restrito.txt", b"Conteudo restrito"), A | ESPERA), "/v1/sessoes", "post")
    assert r.status_code == 201
    caminho = "/v1/metricas"
    texto = conforme(cliente.get(caminho, headers=A), caminho, "get").text
    assert 'lince_documentos_total{estado="pronto",formato="txt"} 1.0' in texto
    assert "lince_espera_segundos_count 1.0" in texto
    assert "lince_retidos_bytes 0.0" in texto and "lince_na_fila 0.0" in texto
    assert all(x not in texto for x in ("restrito", "token-a", r.json()["id"]))
    assert 'formato="txt"' not in conforme(cliente.get(caminho, headers=B), caminho, "get").text

    async def fora(*args):
        raise antivirus.Indisponivel("fora")

    cliente.app.state.servico.clamav = ("localhost", 3310)
    monkeypatch.setattr(antivirus, "varrer", fora)
    rota = "/v1/prontidao"
    assert conforme(cliente.get(rota, headers=A), rota, "get").status_code == 503
    assert conforme(cliente.get("/saude"), "/saude", "get").status_code == 200


def test_extracao_tem_evidencia_e_nao_inventa_campo(cliente):
    texto = "Produto: Café\nQuantidade: 42\nAprovado: sim"
    esquema = {
        "type": "object",
        "properties": {
            "qt": {"type": "integer", "title": "Quantidade"},
            "Produto": {"type": "string"},
            "Aprovado": {"type": "boolean"},
        },
        "required": ["qt"],
    }

    def ler(s):
        r = enviar(cliente, ("dados.txt", s.encode()), A | ESPERA, esquema=json.dumps(esquema))
        return conforme(r, "/v1/sessoes", "post").json()["itens"][0]["resultado"]

    r = ler(texto)
    ext = r["extracao"]
    assert ext["dados"] == {"qt": 42, "Produto": "Café", "Aprovado": True}
    a, b = ext["fontes"]["qt"]
    assert r["markdown"][a:b] == "42"
    for s in ("Produto: Café", texto + "\nQuantidade: 99", "Quantidade: 4,2"):
        ruim = ler(s)
        assert ruim["extracao"]["dados"] is None and ruim["cobertura"]["pendentes"]
        assert "Produto" in ruim["markdown"] or "4,2" in ruim["markdown"]
    esquema["properties"]["qt"]["type"] = "number"
    for ambigua in ("1.234", "32,650", "-123.456"):
        r = ler(f"Quantidade: {ambigua}")
        assert r["extracao"]["dados"] is None and r["cobertura"]["pendentes"]
    assert ler("Quantidade: 0,125")["extracao"]["dados"] == {"qt": 0.125}


def test_esquema_invalido_e_idempotencia(cliente):
    arq = ("n.txt", b"Valor: 42")
    caminho = "/v1/sessoes"
    for esquema in ('{"$ref":"externo"}', '{"type":"object","properties":{"a":{"type":"array"}}}', "[]", "{"):
        r = conforme(enviar(cliente, arq, A, esquema=esquema), caminho, "post")
        assert r.status_code == 400 and r.json()["type"].endswith("esquema-invalido")
    cab = A | ESPERA | {"Idempotency-Key": "uma-consulta"}
    esq = '{"type":"object","properties":{"Valor":{"type":"integer"}}}'
    assert conforme(enviar(cliente, arq, cab, esquema=esq), caminho, "post").status_code == 201
    assert conforme(enviar(cliente, arq, cab), caminho, "post").status_code == 422


def test_faixa_de_planilha_no_envio(cliente):
    livro = openpyxl.Workbook()
    livro.active["B6001"] = 35
    b = io.BytesIO()
    livro.save(b)
    r = conforme(
        enviar(cliente, ("dados.xlsx", b.getvalue()), A | ESPERA, aba="Sheet", intervalo="B6001:B6002"),
        "/v1/sessoes",
        "post",
    )
    item = r.json()["itens"][0]
    assert item["resultado"]["intervalo"]["celulas"][0]["id"] == "Sheet!B6001"
    assert item["resultado"]["intervalo"]["celulas"][0]["valor"] == 35
    assert (
        conforme(
            enviar(cliente, ("dados.txt", b"teste"), A, aba="a", intervalo="A1"), "/v1/sessoes", "post"
        ).status_code
        == 400
    )
