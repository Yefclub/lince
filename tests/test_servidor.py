"""API HTTP: cada resposta é conferida contra o contrato OpenAPI; os testes provam sessão, lote, referência,
entrega única (o documento não fica guardado), idempotência, isolamento entre tokens, limites e proteção do
provedor."""

import json
import threading
from importlib.resources import files

import pytest
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate as validar_openapi
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from starlette.testclient import TestClient

from lince.servidor import PENDENTES_POR_CLIENTE, Fila, Servico, criar_app

CONTRATO = json.loads(files("lince").joinpath("openapi.json").read_text(encoding="utf-8"))
REGISTRO = Registry().with_resource("urn:contrato", Resource.from_contents(CONTRATO, default_specification=DRAFT202012))
A = {"Authorization": "Bearer token-a"}
B = {"Authorization": "Bearer token-b"}
ESPERA = {"Prefer": "wait=30"}


def conforme(resp, caminho, metodo):
    """A resposta tem de estar no contrato: status declarado, tipo de conteúdo e corpo válidos."""
    op = CONTRATO["paths"][caminho][metodo]
    status = str(resp.status_code)
    if status not in op["responses"]:
        assert resp.status_code >= 400, f"{metodo.upper()} {caminho} devolveu {status}, que não está no contrato"
        status = "default"  # erro não listado tem de seguir a resposta padrão (problem+json)
    declarada = op["responses"][status]
    ponteiro = ["paths", caminho, metodo, "responses", status]
    if "$ref" in declarada:
        ponteiro = declarada["$ref"].lstrip("#/").split("/")
        declarada = CONTRATO["components"]["responses"][ponteiro[-1]]
    assert resp.headers.get("x-request-id")
    for nome, h in declarada.get("headers", {}).items():
        assert not h.get("required") or nome.lower() in resp.headers, f"cabeçalho {nome} obrigatório ausente"
    if "content" not in declarada:
        assert not resp.content
        return resp
    tipo = resp.headers["content-type"].split(";")[0]
    assert tipo in declarada["content"], f"tipo {tipo} fora do contrato"
    if not tipo.endswith("json"):  # binário (a imagem de uma tarefa): o tipo é o que o contrato confere
        return resp
    # valida pelo ponteiro dentro do contrato: os $ref internos do esquema resolvem contra o documento inteiro
    partes = [*ponteiro, "content", tipo, "schema"]
    esquema = {"$ref": "urn:contrato#/" + "/".join(x.replace("~", "~0").replace("/", "~1") for x in partes)}
    Draft202012Validator(esquema, registry=REGISTRO).validate(resp.json())
    return resp


@pytest.fixture
def api():
    return TestClient(criar_app(["token-a", "token-b"]))


def _pdf_texto(tmp_path, texto, nome="aviso.pdf"):
    p = tmp_path / nome
    c = canvas.Canvas(str(p), pagesize=A4)
    c.drawString(60, 780, texto)
    c.save()
    return p.read_bytes()


@pytest.fixture
def pdf(tmp_path):
    return _pdf_texto(tmp_path, "Aviso de manutenção da balança rodoviária em 12/11.")


def parado(monkeypatch):
    """Documentos ficam na fila sem terminar: para testar o que acontece antes da entrega."""
    monkeypatch.setattr(Servico, "_ler", lambda self, doc: None)


def concluida(api, sid):
    """Espera a sessão terminar sem buscá-la (buscar é entregar)."""
    assert api.app.state.servico.sessoes[sid]["pronta"].wait(30)


def enviar(api, arquivos, cab, **campos):
    if not isinstance(arquivos, list):
        arquivos = [arquivos]
    return api.post("/v1/sessoes", files=[("arquivo", a) for a in arquivos], data=campos, headers=cab)


# ------------------------------------------------------------------ contrato
def test_contrato_e_openapi_valido_e_cobre_todas_as_rotas(api):
    validar_openapi(CONTRATO)
    servido = api.get("/v1/openapi.json")
    assert servido.status_code == 200 and servido.json() == CONTRATO
    rotas = {r.path.replace("{id:str}", "{id}") for r in api.app.routes}
    assert rotas == set(CONTRATO["paths"])


def test_saude_informa_versao_do_contrato(api):
    r = conforme(api.get("/saude"), "/saude", "get")
    assert r.json()["contrato"] == CONTRATO["info"]["version"]


# ------------------------------------------------------------------ sessão
def test_envio_com_espera_entrega_o_resultado_e_nao_guarda_nada(api, pdf):
    r = conforme(enviar(api, ("a.pdf", pdf), {**A, **ESPERA}, referencia="usuario:42"), "/v1/sessoes", "post")
    assert r.status_code == 201 and r.headers["location"].endswith(r.json()["id"])
    s = r.json()
    assert s["estado"] == "concluida" and s["referencia"] == "usuario:42"
    assert s["documentos"] == {"total": 1, "prontos": 1, "falhos": 0}
    assert "balança rodoviária em 12/11" in s["itens"][0]["resultado"]["markdown"]
    # entregue: dá para pedir de novo enquanto dura a janela; o DELETE confirma e apaga na hora
    assert api.get(f"/v1/sessoes/{s['id']}", headers=A).status_code == 200
    assert api.delete(f"/v1/sessoes/{s['id']}", headers=A).status_code == 204
    assert api.get(f"/v1/sessoes/{s['id']}", headers=A).status_code == 404
    assert api.app.state.servico.sessoes == {} and api.app.state.servico.retidos == {}


def test_lote_vira_uma_sessao_com_um_item_por_arquivo(api, tmp_path):
    lote = [(f"doc{k}.pdf", _pdf_texto(tmp_path, f"Documento número {k}.", f"d{k}.pdf")) for k in range(3)]
    s = conforme(enviar(api, lote, {**A, **ESPERA}), "/v1/sessoes", "post").json()
    assert [i["nome"] for i in s["itens"]] == ["doc0.pdf", "doc1.pdf", "doc2.pdf"]
    assert all(f"Documento número {k}" in i["resultado"]["markdown"] for k, i in enumerate(s["itens"]))
    assert len({i["sha256"] for i in s["itens"]}) == 3


def test_sem_espera_a_entrega_acontece_na_consulta(api, pdf):
    import lince.servidor as srv

    sid = conforme(enviar(api, ("a.pdf", pdf), A), "/v1/sessoes", "post").json()["id"]
    concluida(api, sid)
    final = conforme(api.get(f"/v1/sessoes/{sid}", headers=A), "/v1/sessoes/{id}", "get")
    assert final.json()["estado"] == "concluida" and final.json()["itens"][0]["resultado"]
    # resposta perdida: a repetição dentro da janela recebe o mesmo resultado
    repetida = conforme(api.get(f"/v1/sessoes/{sid}", headers=A), "/v1/sessoes/{id}", "get")
    assert repetida.json()["itens"] == final.json()["itens"]
    api.app.state.servico.sessoes[sid]["entregue_em"] -= srv.REENTREGA + 1  # passou a janela
    assert conforme(api.get(f"/v1/sessoes/{sid}", headers=A), "/v1/sessoes/{id}", "get").status_code == 404
    assert api.app.state.servico.retidos == {}


def test_sessoes_nao_entregues_sao_achadas_pela_referencia_do_sistema_de_origem(api, pdf):
    ids = [
        enviar(api, ("a.pdf", pdf), A, referencia=ref).json()["id"] for ref in ("usuario:1", "usuario:2", "usuario:1")
    ]
    for sid in ids:
        concluida(api, sid)
    r = conforme(api.get("/v1/sessoes", params={"referencia": "usuario:1"}, headers=A), "/v1/sessoes", "get")
    sessoes = r.json()["sessoes"]
    assert len(sessoes) == 2 and {x["referencia"] for x in sessoes} == {"usuario:1"}
    assert "itens" not in sessoes[0]  # a lista é resumo: não entrega nem apaga
    assert api.get(f"/v1/sessoes/{sessoes[0]['id']}", headers=A).status_code == 200


def test_apagar_cancela_a_sessao(api, pdf, monkeypatch):
    parado(monkeypatch)
    api = TestClient(criar_app(["token-a"]))
    sid = enviar(api, ("a.pdf", pdf), A).json()["id"]
    conforme(api.delete(f"/v1/sessoes/{sid}", headers=A), "/v1/sessoes/{id}", "delete")
    assert conforme(api.get(f"/v1/sessoes/{sid}", headers=A), "/v1/sessoes/{id}", "get").status_code == 404
    assert api.app.state.servico.retidos == {}


def test_documento_que_falha_vira_estado_e_o_lote_continua(api, pdf):
    s = enviar(api, [("ruim.pdf", b"isto nao e um pdf"), ("bom.pdf", pdf)], {**A, **ESPERA}).json()
    assert [i["estado"] for i in s["itens"]] == ["falhou", "pronto"]
    assert s["itens"][0]["erro"] and s["documentos"]["falhos"] == 1


# ------------------------------------------------------------------ idempotência
def test_repeticao_com_a_mesma_chave_devolve_a_mesma_sessao(pdf, monkeypatch):
    parado(monkeypatch)
    api = TestClient(criar_app(["token-a"]))
    cab = {**A, "Idempotency-Key": "envio-123"}
    primeira = conforme(enviar(api, ("a.pdf", pdf), cab), "/v1/sessoes", "post")
    segunda = conforme(enviar(api, ("a.pdf", pdf), cab), "/v1/sessoes", "post")
    assert primeira.status_code == 201 and segunda.status_code == 200
    assert segunda.json()["id"] == primeira.json()["id"]
    assert len(api.get("/v1/sessoes", headers=A).json()["sessoes"]) == 1


def test_mesma_chave_com_outro_conteudo_e_recusada(pdf, tmp_path, monkeypatch):
    parado(monkeypatch)
    api = TestClient(criar_app(["token-a"]))
    cab = {**A, "Idempotency-Key": "envio-123"}
    enviar(api, ("a.pdf", pdf), cab)
    r = conforme(enviar(api, ("b.pdf", _pdf_texto(tmp_path, "Outro.", "b.pdf")), cab), "/v1/sessoes", "post")
    assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:idempotency-key-reutilizada"


# ------------------------------------------------------------------ isolamento e erros
def test_sem_token_valido_nao_entra(api, pdf):
    r = conforme(enviar(api, ("a.pdf", pdf), {}), "/v1/sessoes", "post")
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    assert (
        conforme(enviar(api, ("a.pdf", pdf), {"Authorization": "Bearer x"}), "/v1/sessoes", "post").status_code == 401
    )
    especial = {"Authorization": "Bearer é".encode("latin-1")}
    assert conforme(enviar(api, ("a.pdf", pdf), especial), "/v1/sessoes", "post").status_code == 401


def test_token_nao_ve_sessao_nem_referencia_de_outro(api, pdf):
    sid = enviar(api, ("a.pdf", pdf), A, referencia="usuario:1").json()["id"]
    concluida(api, sid)
    assert conforme(api.get(f"/v1/sessoes/{sid}", headers=B), "/v1/sessoes/{id}", "get").status_code == 404
    assert conforme(api.delete(f"/v1/sessoes/{sid}", headers=B), "/v1/sessoes/{id}", "delete").status_code == 404
    assert api.get("/v1/sessoes", params={"referencia": "usuario:1"}, headers=B).json()["sessoes"] == []
    assert api.get(f"/v1/sessoes/{sid}", headers=A).status_code == 200  # a tentativa de B não entregou nada


@pytest.mark.parametrize(
    ("arquivos", "campos", "cab", "codigo"),
    [
        ([("documento", b"x")], {}, {}, "extensao-ausente"),
        ([("a.pdf", b"x")], {"esforco": "turbo"}, {}, "esforco-invalido"),
        ([("a.pdf", b"x")], {"prazo": "0"}, {}, "prazo-invalido"),
        ([("a.pdf", b"x")], {"prazo": "3601"}, {}, "prazo-invalido"),
        ([("a.pdf", b"x")], {"prazo": "1.5"}, {}, "prazo-invalido"),
        ([("a.pdf", b"x")], {"referencia": "nome com espaço"}, {}, "referencia-invalida"),
        ([("a.pdf", b"x")], {}, {"X-IA-URL": "http://x/v1"}, "provedor-incompleto"),
        ([("a.pdf", b"x")], {}, {"X-IA-URL": "file:///etc/passwd", "X-IA-Modelo": "m"}, "provedor-invalido"),
        ([("a.pdf", b"x")], {}, {"X-IA-URL": "http://interno:8080/admin?x=", "X-IA-Modelo": "m"}, "provedor-invalido"),
    ],
)
def test_pedido_invalido_explica_o_motivo_no_formato_do_contrato(api, arquivos, campos, cab, codigo):
    r = conforme(enviar(api, arquivos, {**A, **cab}, **campos), "/v1/sessoes", "post")
    assert r.status_code == 400
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["type"] == f"urn:lince:erro:{codigo}" and r.json()["instance"] == r.headers["x-request-id"]


def test_request_id_enviado_volta_na_resposta(api):
    assert api.get("/saude", headers={"X-Request-Id": "orbital-abc.1"}).headers["x-request-id"] == "orbital-abc.1"
    assert api.get("/saude", headers={"X-Request-Id": "invalido com espaco"}).headers["x-request-id"] != ""


def test_resposta_nao_fica_em_cache_intermediario(api, pdf):
    r = enviar(api, ("a.pdf", pdf), {**A, **ESPERA})
    assert r.headers["cache-control"] == "no-store"


# ------------------------------------------------------------------ limites e fila
def test_envios_paralelos_nao_furam_o_teto_de_pendentes():
    from concurrent.futures import ThreadPoolExecutor

    s = Servico(["t"])
    with ThreadPoolExecutor(32) as ex:
        aceitos = sum(ex.map(lambda _: s.reservar("c"), range(PENDENTES_POR_CLIENTE * 3)))
    assert aceitos == PENDENTES_POR_CLIENTE
    assert s.reservar("outro")  # o teto é por token


def test_planilhas_em_texto_sao_lidas_com_separador_e_codificacao_detectados(api):
    csv = 'nome;valor;obs\nJoão;1,5;"a;b"\n'.encode("latin-1")
    s = conforme(
        enviar(api, [("dados.csv", csv), ("dados.tsv", b"a\tb\n1\t2\n")], {**A, **ESPERA}), "/v1/sessoes", "post"
    )
    s = s.json()
    assert [i["estado"] for i in s["itens"]] == ["pronto", "pronto"]
    assert "| João | 1,5 | a;b |" in s["itens"][0]["resultado"]["markdown"]
    assert "| 1 | 2 |" in s["itens"][1]["resultado"]["markdown"]
    perfil = s["itens"][0]["resultado"]["estrutura"]["perfil_tabular"]  # o contrato valida a resposta
    assert perfil[0]["aba"] is None and [c["tipo"] for c in perfil[0]["colunas"]] == ["texto", "numero", "texto"]


def test_formato_nao_suportado_recusa_o_lote_antes_de_entrar_na_fila(api, pdf):
    r = conforme(enviar(api, [("bom.pdf", pdf), ("mensagem.eml", b"From: a@b\n\noi")], A), "/v1/sessoes", "post")
    assert r.status_code == 415 and r.json()["type"] == "urn:lince:erro:formato-nao-suportado"
    assert "mensagem.eml" in r.json()["detail"] and ".pdf" in r.json()["detail"]
    assert api.app.state.servico.sessoes == {} and api.app.state.servico.vagas == {}


def test_contrato_de_perfis_lado_a_lado(api, tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Modelo A", None, None, "Modelo B"])
    ws.append([])
    ws.append(["Grupo", "Total", None, "Grupo", "Total"])
    ws.append(["Norte", 1, None, "Norte", 2])
    ws["A1"].hyperlink = "https://example.org/modelo--a"
    arquivo = tmp_path / "blocos.xlsx"
    wb.save(arquivo)
    resposta = conforme(enviar(api, [(arquivo.name, arquivo.read_bytes())], {**A, **ESPERA}), "/v1/sessoes", "post")
    resultado = resposta.json()["itens"][0]["resultado"]
    assert "https://example.org/modelo--a" in resultado["markdown"]
    assert [(p["titulo"], p["coluna_inicial"]) for p in resultado["estrutura"]["perfil_tabular"]] == [
        ("Modelo A", 1),
        ("Modelo B", 4),
    ]


def test_contrato_dos_blocos_do_office_e_do_rodape(api, tmp_path):
    """Blocos com `aba`, com `slide` e o rodapé corrido sem trecho (`trecho: null`) passam pelo contrato."""
    import openpyxl
    from pptx import Presentation

    wb = openpyxl.Workbook()
    wb.active.title = "Norte"
    wb.active.append(["Mês", "Vendas"])
    wb.create_sheet("Sul").append(["Mês", "Vendas"])
    planilha = tmp_path / "abas.xlsx"
    wb.save(planilha)
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = "Resultado"
    apresentacao = tmp_path / "deck.pptx"
    deck.save(apresentacao)
    anual = tmp_path / "anual.pdf"
    c = canvas.Canvas(str(anual), pagesize=A4)
    for n in range(1, 5):
        c.setFont("Helvetica", 11)
        for k, linha in enumerate([f"Resultados da unidade {n} no ano, com as metas cumpridas e o orçamento",
                                   "executado dentro do previsto, sem atraso nas obras nem nas compras."]):  # fmt: skip
            c.drawString(72, 700 - 14 * k, linha)
        c.setFont("Helvetica", 8)
        c.drawString(480, 40, f"Página {n} de 4")
        c.showPage()
    c.save()
    arquivos = [(f.name, f.read_bytes()) for f in (planilha, apresentacao, anual)]

    itens = conforme(enviar(api, arquivos, {**A, **ESPERA}), "/v1/sessoes", "post").json()["itens"]

    blocos = {x["nome"]: x["resultado"]["estrutura"]["blocos"] for x in itens}
    assert {b.get("aba") for b in blocos["abas.xlsx"]} == {"Norte", "Sul"}
    assert {b.get("slide") for b in blocos["deck.pptx"]} == {1}
    assert [b["pagina"] for b in blocos["anual.pdf"] if b["trecho"] is None] == [1, 2, 3, 4]


def test_pedido_recusado_devolve_a_vaga(api, pdf):
    for _ in range(PENDENTES_POR_CLIENTE + 10):  # se a vaga vazasse, viria 429
        assert enviar(api, ("sem_extensao", pdf), A).status_code == 400
    assert enviar(api, ("a.pdf", pdf), A).status_code == 201


def test_fila_justa_nao_deixa_um_cliente_travar_o_outro():
    ordem, liberar = [], threading.Event()

    def executar(t):
        if t == "primeiro":
            liberar.wait(5)
        ordem.append(t)

    fila = Fila(executar, 1)
    fila.por("a", "primeiro")
    for k in range(5):
        fila.por("a", f"a{k}")
    fila.por("b", "b0")
    liberar.set()
    for _ in range(100):
        if len(ordem) == 7:
            break
        threading.Event().wait(0.02)
    assert ordem.index("b0") <= 2  # b entra logo, não depois dos 5 de a


# ------------------------------------------------------------------ provedor de IA
def _provedor(texto, status=200, local=None, demora=0):
    """Provedor OpenAI-compatível falso que responde sempre o mesmo texto (ou um redirect)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        chamadas = 0

        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            type(self).chamadas += 1
            threading.Event().wait(demora)
            if status != 200:
                self.send_response(status)
                self.send_header("Location", local or "/")
                self.end_headers()
                return
            out = json.dumps({"choices": [{"message": {"content": texto}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, H, f"http://127.0.0.1:{srv.server_port}/v1"


@pytest.fixture
def pdf_com_figura(tmp_path):
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (900, 500), "white")
    ImageDraw.Draw(img).rectangle([100, 100, 300, 450], fill="navy")
    img.save(tmp_path / "g.png")
    p = tmp_path / "grafico.pdf"
    c = canvas.Canvas(str(p), pagesize=A4)
    c.drawString(60, 780, "Produção anual por unidade.")
    c.drawImage(str(tmp_path / "g.png"), 60, 400, width=450, height=250)
    c.save()
    return p.read_bytes()


def test_redirect_do_provedor_nao_e_seguido(pdf_com_figura):
    destino, chamado, url_destino = _provedor("não devia chegar aqui")
    origem, _, url_origem = _provedor("", status=302, local=url_destino + "/chat/completions")
    api = TestClient(criar_app(["token-a"]))
    r = enviar(api, ("g.pdf", pdf_com_figura), {**A, **ESPERA, "X-IA-URL": url_origem, "X-IA-Modelo": "m"})
    origem.shutdown()
    destino.shutdown()
    assert chamado.chamadas == 0
    assert r.json()["itens"][0]["resultado"]["cobertura"]["pendentes"]


def test_prazo_entrega_o_nativo_na_hora_e_marca_a_leitura_que_nao_coube(pdf_com_figura):
    import time

    srv, contador, url = _provedor("Gráfico: Lapa 3500.", demora=3)
    api = TestClient(criar_app(["token-a"]))
    inicio = time.monotonic()
    r = enviar(api, ("g.pdf", pdf_com_figura), {**A, **ESPERA, "X-IA-URL": url, "X-IA-Modelo": "m"}, prazo="1")
    gasto = time.monotonic() - inicio
    srv.shutdown()
    resultado = conforme(r, "/v1/sessoes", "post").json()["itens"][0]["resultado"]
    assert gasto < 2.5  # não esperou os 3 s da IA
    assert "Produção anual por unidade." in resultado["markdown"]  # o texto nativo saiu completo
    assert any("prazo esgotado" in p for p in resultado["cobertura"]["pendentes"])


def test_cache_do_servidor_vale_entre_envios(pdf_com_figura):
    from lince import CacheMemoria

    srv, contador, url = _provedor("Gráfico de barras: Lapa 3500.")
    api = TestClient(criar_app(["token-a"], cache=CacheMemoria()))
    cab = {**A, **ESPERA, "X-IA-URL": url, "X-IA-Modelo": "m"}
    primeiro = enviar(api, ("g.pdf", pdf_com_figura), cab).json()["itens"][0]["resultado"]
    segundo = enviar(api, ("g.pdf", pdf_com_figura), cab).json()["itens"][0]["resultado"]
    srv.shutdown()
    assert contador.chamadas == 1  # o segundo envio não paga a mesma imagem
    assert not primeiro["uso"][0]["cache"] and segundo["uso"][0]["cache"]
    assert "Lapa 3500" in segundo["markdown"]
    assert segundo["estrutura"]["paginas"] == 1  # a estrutura vem junto na API (e o contrato a valida)


def test_cache_do_servidor_e_separado_por_token(pdf_com_figura):
    from lince import CacheMemoria

    srv, contador, url = _provedor("Gráfico de barras: Lapa 3500.")
    api = TestClient(criar_app(["token-a", "token-b"], cache=CacheMemoria()))
    ia = {**ESPERA, "X-IA-URL": url, "X-IA-Modelo": "m"}
    enviar(api, ("g.pdf", pdf_com_figura), {**A, **ia})
    outro = enviar(api, ("g.pdf", pdf_com_figura), {**B, **ia}).json()["itens"][0]["resultado"]
    de_novo = enviar(api, ("g.pdf", pdf_com_figura), {**A, **ia}).json()["itens"][0]["resultado"]
    srv.shutdown()
    # o token B não aproveita (nem descobre) a leitura do A; o A aproveita a própria
    assert contador.chamadas == 2 and not outro["uso"][0]["cache"] and de_novo["uso"][0]["cache"]


def test_retry_after_do_provedor_tem_teto():
    from lince.provedores import ESPERA_MAX_PROVEDOR, _retry_after

    assert _retry_after("99999999") == ESPERA_MAX_PROVEDOR
    assert _retry_after("Wed, 21 Oct 2026 07:28:00 GMT") == 0
    assert _retry_after("2") == 2


# ------------------------------------------------------------------ retenção, expiração e erros fora das rotas


def test_resultado_nao_buscado_no_prazo_e_descartado(api, pdf):
    import lince.servidor as srv

    sid = enviar(api, ("a.pdf", pdf), A).json()["id"]
    concluida(api, sid)
    api.app.state.servico.sessoes[sid]["concluida_em"] -= srv.ENTREGA_PRAZO + 1
    assert conforme(api.get(f"/v1/sessoes/{sid}", headers=A), "/v1/sessoes/{id}", "get").status_code == 404
    assert api.app.state.servico.retidos == {}


def test_metodo_errado_informa_todos_os_metodos_aceitos(api):
    r = conforme(api.put("/v1/sessoes", headers=A), "/v1/sessoes", "get")
    assert r.status_code == 405 and {"GET", "POST"} <= set(r.headers["allow"].replace(" ", "").split(","))
    assert r.json()["type"] == "urn:lince:erro:metodo-nao-permitido"


def test_rota_inexistente_e_erro_interno_saem_no_formato_do_contrato(api, monkeypatch):
    r = api.get("/v1/nada")
    assert r.status_code == 404 and r.json()["type"] == "urn:lince:erro:rota-inexistente"
    assert r.headers["content-type"].startswith("application/problem+json")

    def quebra(self, request):
        raise RuntimeError("defeito")

    monkeypatch.setattr(Servico, "cliente", quebra)
    falha = TestClient(api.app, raise_server_exceptions=False).get("/v1/sessoes", headers={"X-Request-Id": "rid-9"})
    assert falha.status_code == 500 and falha.headers["x-request-id"] == "rid-9"
    assert falha.json() == {
        "type": "urn:lince:erro:interno",
        "title": "Erro interno",
        "status": 500,
        "instance": "rid-9",
    }
    assert "defeito" not in falha.text  # detalhe interno não vaza


def test_mesma_chave_com_outro_modelo_e_recusada(pdf, monkeypatch):
    parado(monkeypatch)
    srv_ia, _, url = _provedor("lido")
    api = TestClient(criar_app(["token-a"]))
    cab = {**A, "Idempotency-Key": "k1", "X-IA-URL": url}
    enviar(api, ("a.pdf", pdf), {**cab, "X-IA-Modelo": "modelo-1"})
    r = enviar(api, ("a.pdf", pdf), {**cab, "X-IA-Modelo": "modelo-2"})
    srv_ia.shutdown()
    assert r.status_code == 422


def test_prefer_so_aceita_a_preferencia_wait_exata(api, pdf):
    from lince.servidor import _espera

    class P:
        def __init__(self, v):
            self.headers = {"prefer": v}

    assert _espera(P("wait=10")) == 10
    assert _espera(P("respond-async, wait=5")) == 5
    assert _espera(P("x-nowait=3")) == 0
    assert _espera(P("wait=abc")) == 0


def test_cabecalho_do_provedor_grande_demais_e_recusado(api, pdf):
    r = enviar(api, ("a.pdf", pdf), {**A, "X-IA-URL": "http://x/v1", "X-IA-Modelo": "m" * 201})
    assert conforme(r, "/v1/sessoes", "post").status_code == 400


def test_head_nao_conta_como_entrega_nem_apaga(api, pdf):
    sid = enviar(api, ("a.pdf", pdf), A).json()["id"]
    concluida(api, sid)
    assert api.head(f"/v1/sessoes/{sid}", headers=A).status_code == 200
    assert api.get(f"/v1/sessoes/{sid}", headers=A).json()["itens"][0]["resultado"]


def test_resultado_esperando_entrega_acima_do_teto_trava_novos_envios_do_token(monkeypatch, pdf):
    import lince.servidor as srv

    api = TestClient(criar_app(["token-a", "token-b"]))
    sid = enviar(api, ("a.pdf", pdf), A).json()["id"]
    concluida(api, sid)
    monkeypatch.setattr(srv, "BYTES_RETIDOS_POR_CLIENTE", 1)  # o resultado não buscado passa a estar acima do teto
    recusada = conforme(enviar(api, ("a.pdf", pdf), A), "/v1/sessoes", "post")
    assert recusada.status_code == 429 and recusada.json()["type"] == "urn:lince:erro:limite-retencao"
    assert api.get("/v1/sessoes", headers=B).status_code == 200  # o outro token segue normal
    entrega = enviar(api, ("a.pdf", pdf), {**A, "Idempotency-Key": "k"})  # repetição idempotente não é barrada
    assert entrega.status_code == 429  # (esta chave é nova, então cai no teto conferido sob a trava)
    api.get(f"/v1/sessoes/{sid}", headers=A)
    api.delete(f"/v1/sessoes/{sid}", headers=A)  # buscou e confirmou: a memória voltou
    assert api.app.state.servico.retidos == {}


def test_rajada_de_envios_conta_no_teto_antes_de_terminar(monkeypatch, pdf):
    import lince.servidor as srv

    monkeypatch.setattr(srv, "BYTES_RETIDOS_POR_CLIENTE", len(pdf) * 3 // 2)
    monkeypatch.setattr(srv.Servico, "_ler", lambda self, doc: None)  # documentos que nunca terminam
    api = TestClient(criar_app(["token-a"]))
    assert enviar(api, ("a.pdf", pdf), A).status_code == 201
    # a checagem da entrada (antes do upload) ainda deixaria passar; a da reserva, sob a trava, recusa
    r = enviar(api, ("b.pdf", pdf), A)
    assert r.status_code == 429 and r.json()["type"] == "urn:lince:erro:limite-retencao"
    assert api.app.state.servico.retidos[next(iter(api.app.state.servico.retidos))] == len(pdf)
    assert api.app.state.servico.vagas == {next(iter(api.app.state.servico.vagas)): 1}  # a recusada devolveu a vaga


def test_contabilidade_de_retencao_volta_a_zero(api, tmp_path, pdf):
    ids = [enviar(api, ("a.pdf", pdf), {**A, **ESPERA}).json()["id"] for _ in range(3)]
    ids.append(enviar(api, [("r.pdf", b"nao e pdf"), ("b.pdf", pdf)], {**A, **ESPERA}).json()["id"])
    for sid in ids:
        api.delete(f"/v1/sessoes/{sid}", headers=A)
    assert api.app.state.servico.retidos == {}


def test_apagar_durante_a_espera_nao_entrega_depois(pdf, monkeypatch):
    parado(monkeypatch)
    api = TestClient(criar_app(["token-a"]))
    servico = api.app.state.servico
    sid = enviar(api, ("a.pdf", pdf), A).json()["id"]
    sessao = servico.sessoes[sid]
    api.delete(f"/v1/sessoes/{sid}", headers=A)
    with pytest.raises(Exception) as erro:
        servico.entregar(sessao)
    assert getattr(erro.value, "status", None) == 404


def test_repeticao_idempotente_passa_mesmo_acima_do_teto_e_entrega(monkeypatch, pdf):
    import lince.servidor as srv

    api = TestClient(criar_app(["token-a"]))
    cab = {**A, "Idempotency-Key": "envio-1"}
    sid = enviar(api, ("a.pdf", pdf), cab).json()["id"]
    concluida(api, sid)
    monkeypatch.setattr(srv, "BYTES_RETIDOS_POR_CLIENTE", 1)
    r = conforme(enviar(api, ("a.pdf", pdf), cab), "/v1/sessoes", "post")
    assert r.status_code == 200 and r.json()["id"] == sid and r.json()["itens"][0]["resultado"]


def test_lista_mostra_so_o_que_ainda_nao_foi_entregue(api, pdf):
    a, b = (enviar(api, ("a.pdf", pdf), A).json()["id"] for _ in range(2))
    concluida(api, a)
    concluida(api, b)
    api.get(f"/v1/sessoes/{a}", headers=A)
    assert [x["id"] for x in api.get("/v1/sessoes", headers=A).json()["sessoes"]] == [b]


# ------------------------------------------------------------------ documento como código
@pytest.fixture
def deck():
    from pptx import Presentation

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "Relatório trimestral"
    buf = __import__("io").BytesIO()
    prs.save(buf)
    return buf.getvalue()


def test_leitura_com_codigo_traz_a_estrutura_editavel(api, deck, pdf):
    r = enviar(api, [("d.pptx", deck), ("a.pdf", pdf)], {**A, **ESPERA}, codigo="sim")
    itens = conforme(r, "/v1/sessoes", "post").json()["itens"]
    cod = itens[0]["resultado"]["codigo"]
    assert (
        cod["formato"] == "pptx" and cod["slides"][0]["formas"][0]["paragrafos"][0]["texto"] == "Relatório trimestral"
    )
    assert itens[1]["resultado"]["codigo"] is None and "pptx" in itens[1]["resultado"]["codigo_motivo"]


def _editar(api, cab, arquivo, pedido):
    return api.post("/v1/edicoes", files=[("arquivo", arquivo)], data={"operacoes": json.dumps(pedido)}, headers=cab)


def test_edicao_devolve_relatorio_e_o_arquivo_uma_vez(api, deck):
    import io

    from pptx import Presentation

    cod = enviar(api, ("d.pptx", deck), {**A, **ESPERA}, codigo="sim").json()["itens"][0]["resultado"]["codigo"]
    titulo = cod["slides"][0]["formas"][0]["id"]
    pedido = {
        "base_sha256": cod["sha256"],
        "operacoes": [{"op": "texto", "alvo": titulo, "se_texto": "Relatório trimestral", "texto": "Q3 2026"}],
    }
    r = conforme(_editar(api, A, ("d.pptx", deck), pedido), "/v1/edicoes", "post")
    assert r.status_code == 201 and r.json()["diff"]["partes_alteradas"] == ["/ppt/slides/slide1.xml"]
    url = r.headers["location"]
    assert api.get(url, headers=B).status_code == 404  # outro token não baixa
    baixado = api.get(url, headers=A)
    assert baixado.status_code == 200 and baixado.headers["x-request-id"]
    assert Presentation(io.BytesIO(baixado.content)).slides[0].shapes.title.text == "Q3 2026"
    assert api.get(url, headers=A).status_code == 200  # repetir dentro da janela
    assert api.delete(url, headers=A).status_code == 204
    assert api.get(url, headers=A).status_code == 404
    assert api.app.state.servico.edicoes == {}  # o arquivo editado saiu da memória


def test_edicao_em_conflito_diz_qual_operacao_e_nao_aplica(api, deck):
    pedido = {"operacoes": [{"op": "texto", "alvo": "sld:256/sp:2", "se_texto": "outro texto", "texto": "x"}]}
    r = conforme(_editar(api, A, ("d.pptx", deck), pedido), "/v1/edicoes", "post")
    assert r.status_code == 409 and r.json()["type"] == "urn:lince:erro:conflito"
    assert r.json()["operacao"] == 0 and r.json()["alvo"] == "sld:256/sp:2"
    assert api.app.state.servico.edicoes == {}


def test_edicao_de_formato_sem_suporte_e_pedido_malformado(api, pdf, deck):
    r = conforme(_editar(api, A, ("a.pdf", pdf), {"operacoes": [{"op": "ordem", "slides": []}]}), "/v1/edicoes", "post")
    assert r.status_code == 415
    ruim = api.post("/v1/edicoes", files=[("arquivo", ("d.pptx", deck))], data={"operacoes": "{nao"}, headers=A)
    assert conforme(ruim, "/v1/edicoes", "post").status_code == 400
    assert conforme(_editar(api, {}, ("d.pptx", deck), {"operacoes": []}), "/v1/edicoes", "post").status_code == 401


def test_operacao_malformada_vira_422_e_nao_500(api, deck):
    pedido = {"operacoes": [{"op": "valor_grafico", "alvo": "sld:256/sp:2", "ponto": "a", "valor": "nan"}]}
    r = conforme(_editar(api, A, ("d.pptx", deck), pedido), "/v1/edicoes", "post")
    assert r.status_code == 422 and r.json()["operacao"] == 0


def test_docx_lido_como_codigo_e_editado_com_alteracoes_controladas(api):
    import io
    import zipfile

    from docx import Document

    d = Document()
    d.add_paragraph("Prazo de 30 dias.")
    buf = io.BytesIO()
    d.save(buf)
    cod = enviar(api, ("c.docx", buf.getvalue()), {**A, **ESPERA}, codigo="sim").json()["itens"][0]["resultado"]
    cod = cod["codigo"]
    alvo = cod["blocos"][0]["id"]
    pedido = {
        "base_sha256": cod["sha256"],
        "operacoes": [{"op": "substituir", "alvo": alvo, "buscar": "30", "trocar": "45"}],
    }
    r = conforme(_editar(api, A, ("c.docx", buf.getvalue()), pedido), "/v1/edicoes", "post")
    assert r.status_code == 201 and r.json()["codigo"]["blocos"][0]["texto"] == "Prazo de 45 dias."
    novo = api.get(r.headers["location"], headers=A).content
    assert b"<w:ins " in zipfile.ZipFile(io.BytesIO(novo)).read("word/document.xml")
    pendente = conforme(
        _editar(api, A, ("c.docx", novo), {"operacoes": [{"op": "texto", "alvo": alvo, "texto": "x"}]}),
        "/v1/edicoes",
        "post",
    )
    assert pendente.status_code == 409 and pendente.json()["type"] == "urn:lince:erro:revisoes-pendentes"


def test_xlsx_lido_como_codigo_e_editado(api):
    import io

    import openpyxl

    wb = openpyxl.Workbook()
    wb.active.title = "Fretes"
    wb.active["A1"], wb.active["A2"] = 10, "=A1*2"
    buf = io.BytesIO()
    wb.save(buf)
    cod = enviar(api, ("p.xlsx", buf.getvalue()), {**A, **ESPERA}, codigo="sim").json()["itens"][0]["resultado"]
    assert [c["id"] for c in cod["codigo"]["abas"][0]["celulas"]] == ["Fretes!A1", "Fretes!A2"]
    pedido = {"base_sha256": cod["codigo"]["sha256"], "operacoes": [{"op": "celula", "alvo": "Fretes!A1", "valor": 15}]}
    r = conforme(_editar(api, A, ("p.xlsx", buf.getvalue()), pedido), "/v1/edicoes", "post")
    assert r.status_code == 201 and r.json()["codigo"]["abas"][0]["celulas"][0]["valor"] == 15
    novo = openpyxl.load_workbook(io.BytesIO(api.get(r.headers["location"], headers=A).content))
    assert novo["Fretes"]["A1"].value == 15 and novo["Fretes"]["A2"].value == "=A1*2"


# ------------------------------------------------------------------ modo tarefas (a IA é de quem chama)
def _docx_com_imagens():
    import io

    from docx import Document
    from docx.shared import Inches
    from PIL import Image, ImageDraw

    d = Document()
    d.add_paragraph("Relatório de moagem.")
    for cor in ("navy", "darkgreen"):
        im = Image.new("RGB", (600, 300), "white")
        ImageDraw.Draw(im).rectangle([50, 50, 400, 250], fill=cor)
        b = io.BytesIO()
        im.save(b, "PNG")
        d.add_picture(io.BytesIO(b.getvalue()), width=Inches(3))
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def _montar(api, corpo, cab=A):
    return conforme(api.post("/v1/montagens", json=corpo, headers=cab), "/v1/montagens", "post")


def test_modo_tarefas_devolve_o_que_ler_e_monta_com_as_respostas(api, tmp_path):
    import base64

    import lince

    docx = _docx_com_imagens()
    s = conforme(enviar(api, ("r.docx", docx), {**A, **ESPERA}, modo="tarefas"), "/v1/sessoes", "post").json()
    preparo = s["itens"][0]["resultado"]
    assert [t["onde"] for t in preparo["tarefas"]] == ["imagem 1", "imagem 2"]
    assert all(base64.b64decode(t["imagem"]).startswith(b"\x89PNG") for t in preparo["tarefas"])
    respostas = {t["id"]: f"Figura {k}." for k, t in enumerate(preparo["tarefas"], 1)}
    r = _montar(api, {"plano": preparo["plano"], "respostas": respostas}).json()
    (tmp_path / "r.docx").write_bytes(docx)
    ordem = iter(["Figura 1.", "Figura 2."])
    direto = lince.Leitor(ia=lince.FuncaoLeitor(lambda img, instr: next(ordem), "m"), concorrencia=1).ler(
        tmp_path / "r.docx"
    )
    assert r["markdown"] == direto.markdown and r["cobertura"]["pendentes"] == [] and r["uso"] == []


def test_plano_alterado_ou_de_outro_token_nao_monta(api):
    s = enviar(api, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas").json()
    plano = s["itens"][0]["resultado"]["plano"]
    dados, _, assinatura = plano.partition(".")
    alterado = dados[:-4] + ("AAAA" if dados[-4:] != "AAAA" else "BBBB") + "." + assinatura
    for corpo, cab in (({"plano": alterado, "respostas": {}}, A), ({"plano": plano, "respostas": {}}, B)):
        r = _montar(api, corpo, cab)
        assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-invalido"
    assert _montar(api, {"plano": plano}).status_code == 400  # sem respostas


def test_modo_tarefas_nao_aceita_provedor(api, pdf):
    cab = {**A, "X-IA-URL": "https://exemplo.invalid/v1", "X-IA-Modelo": "m"}
    r = conforme(enviar(api, ("a.pdf", pdf), cab, modo="tarefas"), "/v1/sessoes", "post")
    assert r.status_code == 400 and r.json()["type"] == "urn:lince:erro:modo-invalido"


def _pdf_com_desenho():
    import io

    c_buf = io.BytesIO()
    c = canvas.Canvas(c_buf, pagesize=A4)
    c.drawString(60, 780, "Moagem anual por unidade, em mil toneladas.")
    for k, h in enumerate((120, 200, 80)):  # gráfico de barras vetorial
        c.rect(100 + 60 * k, 400, 40, h, fill=1)
    c.save()
    return c_buf.getvalue()


def test_modo_tarefas_com_pdf_segue_o_contrato_e_respeita_o_prazo(api, monkeypatch):
    import lince.pdf

    s = conforme(enviar(api, ("g.pdf", _pdf_com_desenho()), {**A, **ESPERA}, modo="tarefas"), "/v1/sessoes", "post")
    preparo = s.json()["itens"][0]["resultado"]
    assert preparo["tarefas"] and {t["tipo"] for t in preparo["tarefas"]} <= {"desenho", "imagem", "lote"}
    monkeypatch.setattr(lince.pdf, "PAGINAS_ANALISE_MAX", 0)  # o teto (como o prazo) vem nas pendências do preparo
    s = enviar(api, ("g.pdf", _pdf_com_desenho()), {**A, **ESPERA}, modo="tarefas").json()
    assert any("teto de 0 páginas" in p for p in s["itens"][0]["resultado"]["pendentes"])


def test_plano_vencido_grande_ou_forjado_nao_monta(api, monkeypatch):
    import hashlib

    import lince.servidor as srv
    from lince.tipos import Plano, TarefaVisual

    s = enviar(api, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas").json()
    plano = s["itens"][0]["resultado"]["plano"]
    monkeypatch.setattr(srv, "PLANO_VALIDADE", -1)
    r = _montar(api, {"plano": plano, "respostas": {}})
    assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-expirado"
    monkeypatch.undo()
    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    do_token = hashlib.sha256(b"lince-plano\0token-a").digest()  # quem tem o token não conhece a chave do servidor
    forjado = srv.selar(do_token, cliente, Plano([], {"tipo": "office", "md": "a"}, []))
    r = _montar(api, {"plano": forjado, "respostas": {}})
    assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-invalido"
    servidor = api.app.state.servico.segredo(cliente)  # rede: mesmo assinado pelo servidor, forma errada é 422
    torto = srv.selar(servidor, cliente, Plano([], {"tipo": "pdf", "paginas": [{"rota": "x"}]}, []))
    r = _montar(api, {"plano": torto, "respostas": {}})
    assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-invalido"  # 422, nunca 500
    paginas = [{"i": k, "rota": "pagina", "md": "", "tarefas": [f"p{k:03d}"], "regioes": []} for k in range(200)]
    escaneado = {"tipo": "pdf", "paginas": paginas, "iguais": {f"p{k:03d}": "p000" for k in range(1, 200)}}
    plano = srv.selar(servidor, cliente, Plano([TarefaVisual("p000", "", b"", "", "", 0)], escaneado, []))
    r = _montar(api, {"plano": plano, "respostas": {"p000": "z" * 1000}})  # a mesma página escaneada 200 vezes
    assert r.status_code == 200 and r.json()["markdown"].count("z" * 1000) == 1  # a leitura entra uma vez
    assert r.json()["markdown"].count("_(mesma imagem lida acima: p000)_") == 199
    monkeypatch.setattr(srv, "PLANO_MAX", 10)
    s = enviar(api, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas").json()
    assert s["itens"][0]["estado"] == "falhou" and "acima do teto" in s["itens"][0]["erro"]


def test_montagem_tem_teto_de_trabalho_no_documento_e_nas_respostas(api, monkeypatch):
    import hashlib

    import lince.servidor as srv
    from lince.tipos import Plano

    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    segredo = api.app.state.servico.segredo(cliente)  # o teto vale como rede, mesmo para plano do servidor
    pagina = {"rota": "regioes", "md": "x" * 5000, "regioes": [{"tarefa": "x"}] * 50}  # um bloco só, grande
    estado = {"tipo": "pdf", "paginas": [{**pagina, "i": k} for k in range(100)]}  # cada página cabe; o todo, não
    monkeypatch.setattr(srv, "PLANO_TRABALHO_MAX", 2_000_000)
    r = _montar(api, {"plano": srv.selar(segredo, cliente, Plano([], estado, [])), "respostas": {}})
    assert r.status_code == 422 and "no documento" in r.json()["detail"]
    monkeypatch.setattr(srv, "RESPOSTAS_MAX", 10)
    plano = srv.selar(segredo, cliente, Plano([], {"tipo": "office", "md": "a"}, []))
    assert _montar(api, {"plano": plano, "respostas": {"t": "x" * 11}}).status_code == 413


@pytest.mark.parametrize(
    "pagina",
    [
        {"linhas": [["a", 1, 2, 3]]},  # sem o topo da caixa
        {"linhas": [[1, 1, 2, 3, 4]]},  # sem o texto
        {"linhas": [["a", 1, 2, 3, 4]] * 2_001},  # acima do teto da página
        {"fora": "x" * 10_001},
        {"tamanho": [0, 792]},  # a caixa dividiria por zero
        {"rotacao": 45},
    ],
)
def test_plano_com_posicoes_fora_da_forma_e_recusado(api, pagina):
    """As posições que os blocos da estrutura leem são conferidas como o resto do plano: 422, nunca 500."""
    import hashlib

    import lince.servidor as srv
    from lince.tipos import Plano

    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    segredo = api.app.state.servico.segredo(cliente)
    base = {"i": 0, "rota": "nativa", "md": "a", "regioes": [], "tamanho": [612, 792], "linhas": [["a", 1, 2, 3, 4]]}
    estado = {"tipo": "pdf", "paginas": [base | pagina]}

    valido = {"tipo": "pdf", "paginas": [base]}

    r = _montar(api, {"plano": srv.selar(segredo, cliente, Plano([], estado, [])), "respostas": {}})

    assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-invalido"
    assert (
        _montar(api, {"plano": srv.selar(segredo, cliente, Plano([], valido, [])), "respostas": {}}).status_code == 200
    )


def test_linhas_com_posicao_tem_teto_no_documento(api, monkeypatch):
    import hashlib

    import lince.blocos
    import lince.servidor as srv
    from lince.tipos import Plano

    monkeypatch.setattr(lince.blocos, "LINHAS_DOCUMENTO_MAX", 3)
    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    segredo = api.app.state.servico.segredo(cliente)
    pagina = {"rota": "nativa", "md": "a", "regioes": [], "tamanho": [612, 792], "linhas": [["a", 1, 2, 3, 4]] * 2}
    estado = {"tipo": "pdf", "paginas": [pagina | {"i": 0}, pagina | {"i": 1}]}  # cada página cabe; o todo, não

    r = _montar(api, {"plano": srv.selar(segredo, cliente, Plano([], estado, [])), "respostas": {}})

    assert r.status_code == 422 and "linhas" in r.json()["detail"]
    monkeypatch.setattr(lince.blocos, "LINHAS_DOCUMENTO_MAX", 4)
    assert (
        _montar(api, {"plano": srv.selar(segredo, cliente, Plano([], estado, [])), "respostas": {}}).status_code == 200
    )


def test_plano_grande_demais_pelas_linhas_perde_so_as_caixas(api, monkeypatch):
    """As linhas com posição só servem às caixas dos blocos: quando são elas que passam o plano do teto, saem do plano
    e o documento monta inteiro, com as caixas nulas e o corte em `caixas_cortadas`."""
    import hashlib

    import lince.servidor as srv
    from lince.tipos import Plano

    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    segredo = api.app.state.servico.segredo(cliente)
    linhas = [[f"Parágrafo {k} do relatório.", 72, 700 - k, 400, 712 - k] for k in range(300)]
    md = "\n\n".join(ln[0] for ln in linhas)
    pagina = {"i": 0, "rota": "nativa", "md": md, "regioes": [], "tamanho": [612, 792], "linhas": linhas}
    estado = {"tipo": "pdf", "paginas": [pagina, {"i": 1, "rota": "nativa", "md": "fim", "regioes": []}]}
    inteiro = len(json.dumps(estado, ensure_ascii=False).encode())
    monkeypatch.setattr(srv, "PLANO_MAX", inteiro - 1)

    r = _montar(api, {"plano": srv.selar(segredo, cliente, Plano([], estado, [])), "respostas": {}})

    assert r.status_code == 200
    corpo = r.json()
    assert "Parágrafo 299 do relatório." in corpo["markdown"]
    assert corpo["estrutura"]["caixas_cortadas"] is True
    assert {b["caixa"] for b in corpo["estrutura"]["blocos"]} == {None}
    monkeypatch.setattr(srv, "PLANO_MAX", 10)
    with pytest.raises(ValueError, match="acima do teto"):
        srv.selar(segredo, cliente, Plano([], estado, []))


def test_texto_hostil_nao_custa_quadratico_na_montagem():
    import time

    from lince.agrupamento import _json_do_lote
    from lince.montagem import acabamento

    inicio = time.monotonic()
    acabamento("```x\n" * 200_000)  # cercas que nunca fecham
    _json_do_lote("{" * 2_000_000)  # chaves que nunca fecham
    assert time.monotonic() - inicio < 3
    assert acabamento("início\n```\ncod--x\n```\n\n\n\nfim--a") == "início\n```\ncod--x\n```\n\nfim—a"


def test_plano_monta_em_outra_replica_com_o_mesmo_segredo():
    from starlette.testclient import TestClient as Cliente

    segredo = b"s" * 32
    uma, outra = (Cliente(criar_app(["token-a"], segredo=segredo)) for _ in range(2))
    s = enviar(uma, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas").json()
    plano = s["itens"][0]["resultado"]["plano"]
    assert _montar(outra, {"plano": plano, "respostas": {}}).status_code == 200


def test_plano_de_antes_do_reinicio_pede_a_fase_1_de_novo_e_o_alterado_e_invalido():
    from starlette.testclient import TestClient as Cliente

    antes = Cliente(criar_app(["token-a"]))  # sem LINCE_SEGREDO: chave aleatória por processo
    depois = Cliente(criar_app(["token-a"]))  # o mesmo serviço, reiniciado
    s = enviar(antes, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas").json()
    plano = s["itens"][0]["resultado"]["plano"]
    r = _montar(depois, {"plano": plano, "respostas": {}})
    assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-de-outra-chave"
    assert "refaça a fase 1" in r.json()["detail"]
    dados, assinatura, kid = plano.split(".")
    assert kid and kid not in plano.split(".", 1)[0]  # o id da chave vai à parte, depois da assinatura
    alterado = dados[:-4] + ("AAAA" if dados[-4:] != "AAAA" else "BBBB")
    for adulterado in (f"{alterado}.{assinatura}.{kid}", f"{dados}.{assinatura[:-4]}AAAA.{kid}"):
        r = _montar(antes, {"plano": adulterado, "respostas": {}})  # chave conhecida, assinatura que não confere
        assert r.status_code == 422 and r.json()["type"] == "urn:lince:erro:plano-invalido"
    assert _montar(antes, {"plano": plano, "respostas": {}}).status_code == 200
    for kid_mexido in (kid[:-3], "outra-chave", ""):  # o kid não é assinado: a assinatura que confere decide
        r = _montar(antes, {"plano": f"{dados}.{assinatura}.{kid_mexido}".rstrip("."), "respostas": {}})
        assert r.status_code == 200


def test_id_da_chave_e_o_mesmo_com_o_mesmo_segredo_e_nao_revela_o_segredo():
    segredo = b"s" * 32
    uma, outra, sem = Servico([]), Servico([]), Servico([])
    uma.segredo_plano = outra.segredo_plano = segredo
    assert uma.kid() == outra.kid() != sem.kid()
    assert len(uma.kid()) == 12  # um HMAC de rótulo fixo, truncado: identifica a chave sem expô-la


def _docx_com_logo(copias):
    import io

    from docx import Document
    from docx.shared import Inches
    from PIL import Image

    logo = io.BytesIO()
    Image.new("RGB", (300, 120), "navy").save(logo, "PNG")
    d = Document()
    d.add_paragraph("Contrato de fornecimento de grãos.")
    for k in range(copias):  # o mesmo logo no começo de cada cláusula
        d.add_picture(io.BytesIO(logo.getvalue()), width=Inches(1))
        d.add_paragraph(f"Cláusula {k + 1}.")
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_logo_repetido_com_resposta_grande_monta_uma_vez_e_acima_do_teto_sai_o_nativo(api):
    import lince.leitor

    s = enviar(api, ("logo.docx", _docx_com_logo(300)), {**A, **ESPERA}, modo="tarefas").json()
    preparo = s["itens"][0]["resultado"]
    (tarefa,) = preparo["tarefas"]  # a mesma imagem em 300 lugares é uma tarefa
    leitura = "Logo da empresa. " + "z" * 50_000
    r = _montar(api, {"plano": preparo["plano"], "respostas": {tarefa["id"]: leitura}}).json()
    md = r["markdown"]
    assert md.count(leitura) == 1 and md.count("_(mesma imagem lida acima: ") == 299  # a leitura entra uma vez
    assert len(md) < len(leitura) + 300 * 100  # cada cópia custa uma linha, não a leitura
    assert len(r["estrutura"]["imagens"]) == 300 and r["cobertura"]["pendentes"] == []
    grande = "z" * (lince.leitor.SAIDA_MAX + 1)  # a leitura sozinha passa do teto de saída
    r = _montar(api, {"plano": preparo["plano"], "respostas": {tarefa["id"]: grande}})
    assert r.status_code == 200  # nunca 413 sem conteúdo
    md = r.json()["markdown"]
    assert "Contrato de fornecimento de grãos." in md and "Cláusula 300." in md and "z" * 100 not in md
    assert r.json()["cobertura"]["pendentes"] == [f"{tarefa['id']}: resultado grande demais"]


def test_acima_do_teto_de_saida_entram_as_leituras_que_cabem(api, monkeypatch):
    import lince.leitor

    s = enviar(api, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas").json()
    preparo = s["itens"][0]["resultado"]
    primeira, segunda = (t["id"] for t in preparo["tarefas"])
    monkeypatch.setattr(lince.leitor, "SAIDA_MAX", 3_000)
    respostas = {segunda: "w" * 5_000, primeira: "Figura 1."}  # a ordem é a do plano, não a das respostas
    r = _montar(api, {"plano": preparo["plano"], "respostas": respostas}).json()
    assert "Figura 1." in r["markdown"] and "w" * 100 not in r["markdown"] and "Relatório de moagem." in r["markdown"]
    assert r["cobertura"]["pendentes"] == [f"{segunda}: resultado grande demais"]


def test_montagem_tem_fila_justa_propria_com_teto_de_simultaneas(monkeypatch):
    import hashlib
    import time
    from concurrent.futures import ThreadPoolExecutor

    import lince.servidor as srv

    leitura = TestClient(criar_app(["token-a", "token-b"], segredo=b"s" * 32))
    planos = {
        cab["Authorization"]: enviar(
            leitura, ("r.docx", _docx_com_imagens()), {**cab, **ESPERA}, modo="tarefas"
        ).json()["itens"][0]["resultado"]["plano"]
        for cab in (A, B)
    }
    real, ativas, pico, trava = srv._montar_pedido, [0], [0], threading.Lock()
    parado(monkeypatch)  # leituras presas na fila de documentos não seguram a montagem: a fila é outra
    api = TestClient(criar_app(["token-a", "token-b"], segredo=b"s" * 32))

    def contando(*args):
        with trava:
            ativas[0] += 1
            pico[0] = max(pico[0], ativas[0])
        try:
            time.sleep(0.3)
            return real(*args)
        finally:
            with trava:
                ativas[0] -= 1

    monkeypatch.setattr(srv, "_montar_pedido", contando)
    for _ in range(srv.DOCS_SIMULTANEOS):
        enviar(api, ("a.pdf", _pdf_com_desenho()), A)

    def montar(cab):
        return _montar(api, {"plano": planos[cab["Authorization"]], "respostas": {}}, cab).status_code

    with ThreadPoolExecutor(6) as ex:
        assert list(ex.map(montar, [A, A, A, B, B, B])) == [200] * 6
    assert pico[0] == srv.MONTAGENS_SIMULTANEAS  # o resto espera a vez na fila, sem ocupar thread nem CPU
    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    assert api.app.state.servico.vagas[cliente] == srv.DOCS_SIMULTANEOS  # a vaga de cada montagem já voltou


def test_modo_tarefas_tem_teto_por_documento_e_por_sessao(api, monkeypatch):
    import lince.servidor as srv

    def preparo(**campos):
        s = enviar(api, ("r.docx", _docx_com_imagens()), {**A, **ESPERA}, modo="tarefas", **campos)
        return conforme(s, "/v1/sessoes", "post").json()["itens"][0]["resultado"]

    assert len(preparo()["tarefas"]) == 2
    um = preparo(max_tarefas="1")  # quem chama pode baixar o teto
    assert (
        len(um["tarefas"]) == 1
        and len([p for p in um["pendentes"] if p.endswith("teto de 1 tarefa por documento")]) == 1
    )
    r = _montar(api, {"plano": um["plano"], "respostas": {um["tarefas"][0]["id"]: "Figura 1."}}).json()
    assert any(
        p.endswith("teto de 1 tarefa por documento") for p in r["cobertura"]["pendentes"]
    )  # e a montagem diz o que faltou
    monkeypatch.setattr(srv, "TAREFAS_EMBUTIDAS_POR_DOCUMENTO", 1)
    assert len(preparo(max_tarefas="50")["tarefas"]) == 1  # mas não subir
    monkeypatch.setattr(srv, "TAREFAS_EMBUTIDAS_POR_DOCUMENTO", 2)
    monkeypatch.setattr(srv, "TAREFAS_EMBUTIDAS_POR_SESSAO", 3)
    s = enviar(api, [("r.docx", _docx_com_imagens()), ("s.docx", _docx_com_imagens())], {**A, **ESPERA}, modo="tarefas")
    itens = conforme(s, "/v1/sessoes", "post").json()["itens"]
    assert sum(len(i["resultado"]["tarefas"]) for i in itens) == 3  # o lote inteiro cabe no teto da sessão
    sobra = [p for i in itens for p in i["resultado"]["pendentes"] if p.endswith("teto de 3 tarefas da sessão")]
    assert len(sobra) == 1
    monkeypatch.setattr(srv, "TAREFAS_EMBUTIDAS_POR_DOCUMENTO", 200)
    for grande in ("1" + "0" * 12, "9" * 5000):  # qualquer inteiro maior que zero, como no contrato: vale o teto
        assert len(preparo(max_tarefas=grande)["tarefas"]) == 2
    for campos in ({"max_tarefas": "0"}, {"max_tarefas": "000"}, {"max_tarefas": "dez"}, {"max_tarefas": "-3"}):
        r = conforme(enviar(api, ("r.docx", b"x"), A, modo="tarefas", **campos), "/v1/sessoes", "post")
        assert r.status_code == 400 and r.json()["type"] == "urn:lince:erro:max-tarefas-invalido"
    r = conforme(enviar(api, ("r.docx", b"x"), A, max_tarefas="3"), "/v1/sessoes", "post")  # só no modo tarefas
    assert r.status_code == 400 and r.json()["type"] == "urn:lince:erro:max-tarefas-invalido"


def test_documento_com_marca_literal_no_texto_e_montado_com_o_texto_intacto(api):
    import io

    from docx import Document

    d = Document()
    d.add_paragraph("Modelo: {{IA:img01}} e {{IA:img01}} de novo, {{TABELA:itens}}.")
    out = io.BytesIO()
    d.save(out)
    s = enviar(api, ("modelo.docx", out.getvalue()), {**A, **ESPERA}, modo="tarefas").json()
    preparo = s["itens"][0]["resultado"]
    r = _montar(api, {"plano": preparo["plano"], "respostas": {}})
    assert (
        r.status_code == 200
        and r.json()["markdown"].count("{{IA:img01}}") == 2
        and "{{TABELA:itens}}" in r.json()["markdown"]
    )
    assert not r.json()["estrutura"].get("imagens")  # nem imagem fantasma na estrutura


def test_lince_segredo_curto_recusa_a_subida_e_o_certo_chega_ao_servico(monkeypatch):
    import sys

    import uvicorn

    import lince.servidor as srv

    apps = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **k: apps.append(app))
    monkeypatch.setattr(sys, "argv", ["lince-servidor"])
    monkeypatch.setenv("LINCE_TOKENS", "token-a")
    monkeypatch.setenv("LINCE_SEGREDO", "curto")
    with pytest.raises(SystemExit):
        srv.main()
    monkeypatch.setenv("LINCE_SEGREDO", "x" * 40)
    srv.main()
    assert apps[0].state.servico.segredo_plano == b"x" * 40


def test_413_das_respostas_diz_qual_teto_foi_passado(api, monkeypatch):
    import hashlib

    import lince.servidor as srv
    from lince.tipos import Plano

    cliente = hashlib.sha256(b"token-a").hexdigest()[:16]
    plano = srv.selar(api.app.state.servico.segredo(cliente), cliente, Plano([], {"tipo": "office", "md": "a"}, []))
    monkeypatch.setattr(srv, "PLANO_TAREFAS_MAX", 2)
    r = _montar(
        api, {"plano": plano, "respostas": {"a": "x", "b": "x", "c": "x"}}
    )  # poucos caracteres, respostas demais
    assert r.status_code == 413 and r.json()["type"] == "urn:lince:erro:envio-grande"
    assert "2 respostas" in r.json()["detail"] and "caracteres" not in r.json()["detail"]
    monkeypatch.setattr(srv, "RESPOSTAS_MAX", 10)
    r = _montar(api, {"plano": plano, "respostas": {"a": "x" * 11}})  # uma resposta, caracteres demais
    assert r.status_code == 413 and "caracteres" in r.json()["detail"] and "respostas" not in r.json()["detail"]


def test_documento_que_falha_ao_selar_devolve_as_tarefas_ao_teto_da_sessao(monkeypatch):
    import lince.servidor as srv

    monkeypatch.setattr(srv, "DOCS_SIMULTANEOS", 1)  # um de cada vez, na ordem do envio
    monkeypatch.setattr(srv, "TAREFAS_EMBUTIDAS_POR_SESSAO", 2)  # cada documento tem duas tarefas: só um cabe
    original, chamadas = srv.selar, []

    def falha_na_primeira(*a, **k):
        chamadas.append(1)
        if len(chamadas) == 1:
            raise ValueError("plano de 70 MB, acima do teto")  # o plano do 1º documento passa do PLANO_MAX
        return original(*a, **k)

    monkeypatch.setattr(srv, "selar", falha_na_primeira)
    api = TestClient(criar_app(["token-a"]))
    s = enviar(api, [("r.docx", _docx_com_imagens()), ("s.docx", _docx_com_imagens())], {**A, **ESPERA}, modo="tarefas")
    primeiro, segundo = conforme(s, "/v1/sessoes", "post").json()["itens"]
    assert primeiro["estado"] == "falhou" and "acima do teto" in primeiro["erro"]
    # o que o 1º reservou e não entregou volta à cota da sessão: o 2º recebe as suas duas tarefas
    assert segundo["estado"] == "pronto" and len(segundo["resultado"]["tarefas"]) == 2
    assert not [p for p in segundo["resultado"]["pendentes"] if p.endswith("da sessão")]


def test_espera_cancelada_na_fila_nao_roda_o_trabalho_e_devolve_a_vaga():
    import asyncio

    from lince.servidor import _na_fila

    s = Servico(["t"])
    fila = Fila(lambda trabalho: trabalho(), 1)
    ocupada, solta, rodou = threading.Event(), threading.Event(), []
    fila.por("outro", lambda: (ocupada.set(), solta.wait(5)))  # a única vaga da fila está ocupada

    async def pedir(trabalho):
        assert s.reservar("c")
        return await _na_fila(fila, "c", trabalho, lambda: s.liberar("c"))

    async def cancelar(tarefa):
        await asyncio.sleep(0.05)
        tarefa.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tarefa

    async def principal():
        assert await asyncio.to_thread(ocupada.wait, 5)
        espera = asyncio.create_task(pedir(lambda: rodou.append("pulado")))
        await cancelar(espera)  # desiste antes de o trabalho começar
        assert s.vagas == {"c": 1}  # a vaga fica enquanto o pedido está na fila
        solta.set()
        for _ in range(250):
            if not s.vagas:
                break
            await asyncio.sleep(0.02)

    asyncio.run(principal())
    assert s.vagas == {} and rodou == []  # a vaga voltou e o trabalho que ninguém espera não rodou


def test_espera_cancelada_com_o_trabalho_em_curso_deixa_ele_terminar_e_devolve_a_vaga():
    import asyncio

    from lince.servidor import _na_fila

    s = Servico(["t"])
    fila = Fila(lambda trabalho: trabalho(), 1)
    comecou, termina, rodou = threading.Event(), threading.Event(), []

    def trabalho():
        comecou.set()
        termina.wait(5)
        rodou.append("terminou")

    async def principal():
        assert s.reservar("c")
        espera = asyncio.create_task(_na_fila(fila, "c", trabalho, lambda: s.liberar("c")))
        assert await asyncio.to_thread(comecou.wait, 5)
        espera.cancel()
        with pytest.raises(asyncio.CancelledError):
            await espera
        assert s.vagas == {"c": 1}  # o trabalho segue na vez dele, com a vaga
        termina.set()
        for _ in range(250):
            if not s.vagas:
                break
            await asyncio.sleep(0.02)

    asyncio.run(principal())
    assert s.vagas == {} and rodou == ["terminou"]


def test_estrutura_do_pdf_traz_o_indice_e_as_paginas_visuais_no_contrato(tmp_path):
    from PIL import Image

    Image.new("RGB", (900, 500), "navy").save(tmp_path / "g.png")
    p = tmp_path / "relatorio.pdf"
    c = canvas.Canvas(str(p), pagesize=A4)
    for n, titulo in enumerate(("Introdução", "Resultados"), 1):
        c.bookmarkPage(f"s{n}")
        c.addOutlineEntry(titulo, f"s{n}")
        c.setFont("Helvetica-Bold", 18)
        c.drawString(60, 780, titulo)
        if n == 2:
            c.drawImage(str(tmp_path / "g.png"), 60, 400, width=450, height=250)
        c.showPage()
    c.save()
    api = TestClient(criar_app(["token-a"]))

    r = enviar(api, ("relatorio.pdf", p.read_bytes()), {**A, **ESPERA})

    resultado = conforme(r, "/v1/sessoes", "post").json()["itens"][0]["resultado"]
    estrutura = resultado["estrutura"]
    assert estrutura["indice"]["fonte"] == "sumario"
    assert [(x["titulo"], x["pagina"], x["pagina_fim"]) for x in estrutura["indice"]["itens"]] == [
        ("Introdução", 1, 1),
        ("Resultados", 2, 2),
    ]
    assert estrutura["paginas_visuais"] == [{"pagina": 2, "conteudo": ["imagem"], "alertas": ["nao_lida"]}]
    # os blocos, no contrato: o trecho de cada um no Markdown e a caixa da imagem que ficou sem leitura
    blocos = estrutura["blocos"]
    assert [(b["pagina"], b["tipo"], b["origem"], b["estado"]) for b in blocos] == [
        (1, "titulo", "nativo", "lida"),
        (2, "titulo", "nativo", "lida"),
        (2, "imagem", "visao", "nao_lida"),
    ]
    assert [resultado["markdown"][slice(*b["trecho"])] for b in blocos[:2]] == ["## Introdução", "## Resultados"]
    assert 0.05 < blocos[2]["caixa"][0] <= 60 / A4[0] + 0.01  # o recorte da imagem, com a margem dele


def test_tiff_multipagina_preparo_e_montagem_http(api):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (500, 180), "red").save(
        buf, "TIFF", save_all=True, append_images=[Image.new("RGB", (500, 180), "blue")]
    )
    s = conforme(
        enviar(api, ("cores.tiff", buf.getvalue()), {**A, **ESPERA}, modo="tarefas"), "/v1/sessoes", "post"
    ).json()
    preparo = s["itens"][0]["resultado"]
    assert [t["pagina"] for t in preparo["tarefas"]] == [1, 2]
    respostas = {t["id"]: f"Página de cor {t['pagina']}." for t in preparo["tarefas"]}
    r = _montar(api, {"plano": preparo["plano"], "respostas": respostas}).json()
    assert r["cobertura"]["paginas"] == 2 and not r["cobertura"]["pendentes"]
    assert r["markdown"].index("cor 1") < r["markdown"].index("cor 2")


@pytest.mark.parametrize("ext", ["gif", "webp"])
def test_quadros_animados_na_sessao_de_tarefas(api, ext):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (200, 90), "red").save(
        buf, format=ext, save_all=True, append_images=[Image.new("RGB", (200, 90), "blue")], duration=90
    )
    s = conforme(
        enviar(api, ("estado." + ext, buf.getvalue()), {**A, **ESPERA}, modo="tarefas"), "/v1/sessoes", "post"
    ).json()
    p = s["itens"][0]["resultado"]
    assert [t["pagina"] for t in p["tarefas"]] == [1, 2]
    r = _montar(api, {"plano": p["plano"], "respostas": {t["id"]: str(i) for i, t in enumerate(p["tarefas"])}}).json()
    assert r["cobertura"]["paginas"] == 2 and not r["cobertura"]["pendentes"]
    assert f"quadro 2 · {ext.upper()}" in r["markdown"]
