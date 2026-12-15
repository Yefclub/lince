"""A leitura só substitui o nativo se vier inteira, com todas as partes da imagem."""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError

import pytest
from docx import Document
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

import lince


@pytest.fixture
def provedor():
    pedidos, respostas = [], []

    class Provedor(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            pedidos.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            status, dados = respostas.pop(0) if respostas else (400, {})
            corpo = json.dumps(dados).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    with ThreadingHTTPServer(("127.0.0.1", 0), Provedor) as servidor:
        threading.Thread(target=servidor.serve_forever, args=(0.01,), daemon=True).start()
        try:
            yield lince.OpenAICompativel(f"http://127.0.0.1:{servidor.server_port}/v1", "m"), pedidos, respostas
        finally:
            servidor.shutdown()


def _resposta(texto, fim="stop"):
    return 200, {
        "choices": [{"message": {"content": texto}, "finish_reason": fim}],
        "usage": {"prompt_tokens": 9, "completion_tokens": 7, "cost": 0.012},
    }


@pytest.mark.parametrize("codigo", ["unsupported_value", "unsupported_parameter"])
def test_so_retira_a_temperatura_recusada_pelo_provedor(provedor, codigo):
    ia, pedidos, respostas = provedor
    respostas.extend([(400, {"error": {"code": codigo, "param": "temperature"}}), _resposta("Completa.")])
    assert ia.ler(b"parte 1", "leia", extras=[b"parte 2"]).texto == "Completa."
    inicial, repetido = pedidos
    assert inicial.pop("temperature") == 0 and repetido == inicial
    respostas.append(_resposta("Outra."))
    assert ia.ler(b"nova", "leia").texto == "Outra." and "temperature" not in pedidos[-1]


@pytest.mark.parametrize(
    ("parametro", "codigo", "tentativas", "esperadas"),
    [
        ("temperature", "unsupported_value", 6, 2),
        ("temperature", "unsupported_value", 1, 1),
        ("model", "unsupported_value", 6, 1),
        ("temperature", "invalid_request_error", 6, 1),
    ],
)
def test_negociacao_nao_repete_outros_erros_nem_ultrapassa_o_teto(provedor, parametro, codigo, tentativas, esperadas):
    ia, pedidos, respostas = provedor
    ia.tentativas = tentativas
    respostas.extend([(400, {"error": {"code": codigo, "param": parametro}})] * 3)
    with pytest.raises(HTTPError):
        ia.ler(b"imagem", "leia")
    assert len(pedidos) == esperadas


def _pdf(tmp_path):
    arquivo = tmp_path / "figura.pdf"
    figura = Image.new("RGB", (800, 400), "red")
    figura.paste("blue", (400, 0, 800, 400))
    c = canvas.Canvas(str(arquivo))
    c.drawString(60, 760, "Boletim com figura de inspeção.")
    c.drawImage(ImageReader(figura), 60, 400, width=400, height=200)
    c.save()
    return arquivo


@pytest.mark.parametrize(
    ("fim", "motivo"),
    [("length", "truncada"), ("content_filter", "filtrada"), ("tool_calls", "interrompida"), (None, "interrompida")],
)
def test_interrupcao_nao_substitui_o_nativo_nem_entra_no_cache(provedor, tmp_path, fim, motivo):
    ia, pedidos, respostas = provedor
    respostas.extend([_resposta("Parcial.", fim), _resposta("Completa.")])
    usos = []
    leitor = lince.Leitor(ia=ia, cache=lince.CacheMemoria(), ao_usar=usos.append)
    pdf = _pdf(tmp_path)
    r = leitor.ler(pdf)
    assert "Boletim" in r.markdown and "Parcial." not in r.markdown
    assert r.uso == usos and r.cobertura.leituras_ia == len(usos) == 1
    assert (usos[0].tokens_entrada, usos[0].tokens_saida, usos[0].custo_usd) == (9, 7, 0.012)
    assert len(r.cobertura.pendentes) == 1 and usos[0].tarefa in r.cobertura.pendentes[0]
    assert motivo in r.cobertura.pendentes[0]
    assert not r.estrutura["imagens"][0]["lida"]
    assert "Completa." in leitor.ler(pdf).markdown and len(pedidos) == 2
    assert leitor.ler(pdf).cobertura.leituras_cache == 1


def test_lote_interrompido_com_json_valido_tambem_fica_pendente(provedor, tmp_path):
    ia, pedidos, respostas = provedor
    doc = Document()
    doc.add_paragraph("Boletim.")
    for cor in ("red", "blue", "green"):
        buf = io.BytesIO()
        Image.new("RGB", (350, 140), cor).save(buf, "PNG")
        doc.add_picture(buf)
    arquivo = tmp_path / "lote.docx"
    doc.save(arquivo)
    texto = '{"1":"um","2":"dois","3":"três"}'
    respostas.extend([_resposta(texto, "length"), _resposta(texto)])
    leitor = lince.Leitor(ia=ia, cache=lince.CacheMemoria())
    r = leitor.ler(arquivo)
    instrucao = pedidos[0]["messages"][0]["content"][0]["text"]
    assert all(i["onde"] not in instrucao for i in r.estrutura["imagens"])
    assert "Boletim." in r.markdown and "três" not in r.markdown
    assert len(r.cobertura.pendentes) == 1 and r.cobertura.pendentes[0].startswith("lote01:")
    assert [u.tarefa for u in r.uso] == ["lote01"]
    assert "três" in leitor.ler(arquivo).markdown and len(pedidos) == 2


@pytest.mark.parametrize(("texto", "fim"), [("Parcial.", "content_filter"), ("", "stop")])
def test_zoom_incompleto_mantem_primeira_leitura_e_conta_consumo(provedor, tmp_path, texto, fim):
    ia, pedidos, respostas = provedor
    respostas.extend([_resposta("Valor [ilegível]"), _resposta(texto, fim)])
    usos = []
    r = lince.Leitor(ia=ia, esforco="max", ao_usar=usos.append).ler(_pdf(tmp_path))
    assert "Valor [ilegível]" in r.markdown and "Parcial." not in r.markdown
    assert r.uso == usos and r.cobertura.leituras_ia == len(pedidos) == len(usos) == 2
    assert usos[1].tarefa.endswith(":zoom") and usos[1].tokens_saida == 7
    assert len(r.cobertura.pendentes) == 1 and usos[1].tarefa in r.cobertura.pendentes[0]


@pytest.mark.parametrize("antiga", [True, False])
def test_funcao_recebe_figura_inteira_no_zoom(tmp_path, antiga):
    vistas = []

    def ler(imagem, instrucao, *, extras=None):
        if "SEGUNDA LEITURA" not in instrucao:
            return "[ilegível]"
        vistas.extend([imagem, *(extras or [])])
        return "Vermelho à esquerda e azul à direita."

    ia = lince.FuncaoLeitor((lambda i, s: ler(i, s)) if antiga else ler)
    r = lince.Leitor(ia=ia, esforco="max").ler(_pdf(tmp_path))
    assert len(vistas) == 1 if antiga else len(vistas) > 1
    for png, fracao_x, cor in [(vistas[0], 0.25, (255, 0, 0)), (vistas[-1], 0.75, (0, 0, 255))]:
        with Image.open(io.BytesIO(png)) as im:
            assert im.getpixel((int(im.width * fracao_x), im.height // 2)) == cor
    assert "Vermelho" in r.markdown and not r.cobertura.pendentes


def test_erro_interno_da_funcao_nao_dispara_nova_chamada(tmp_path):
    chamadas = []

    def ler(imagem, instrucao, extras=None):
        chamadas.append(extras)
        if extras:
            raise TypeError("erro no modelo")
        return "Valor [ilegível]"

    r = lince.Leitor(ia=lince.FuncaoLeitor(ler), esforco="max").ler(_pdf(tmp_path))
    assert len(chamadas) == 2 and chamadas[1]
    assert "Valor [ilegível]" in r.markdown
    assert any(f"{r.uso[0].tarefa}:zoom" in p and "erro no modelo" in p for p in r.cobertura.pendentes)


def test_localizacao_da_imagem_na_planilha_nao_vira_texto_nativo():
    ods = Path(__file__).parent / "fixtures" / "reais" / "lince_imagem_planilha.ods"

    def ler(imagem, instrucao):
        return "aba Painel" if "aba Painel" in instrucao else "Retângulo azul."

    leitor = lince.Leitor(ia=lince.FuncaoLeitor(ler))
    plano = leitor.preparar(ods)
    (t,) = plano.tarefas
    assert t.onde == "aba Painel" and t.onde not in t.instrucao
    r = leitor.ler(ods)
    assert "Retângulo azul." in r.markdown and r.estrutura["imagens"][0]["onde"] == t.onde
