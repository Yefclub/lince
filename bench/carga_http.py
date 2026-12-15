"""Carga HTTP local com clientes isolados. O provedor de teste não acessa a rede."""

import argparse
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient

from lince import RespostaIA, Uso
from lince.memoria import rss
from lince.servidor import OpenAICompativel, criar_app


def medir(total=80, concorrencia=8):
    if total < 1 or concorrencia < 1:
        raise ValueError("Informe total e concorrência positivos.")
    tokens = ["cliente-A", "cliente-B"]
    app = criar_app(tokens)
    s = app.state.servico
    imagem = (Path(__file__).resolve().parents[1] / "tests/fixtures/reais/testPNG.png").read_bytes()

    def ler(*args, **kw):
        return RespostaIA("Imagem de controle.", Uso("simulado", 100, 10))

    def pedido(k):
        inicio = time.monotonic()
        cab = {"Authorization": "Bearer " + tokens[k % 2]}
        identificador = f"Controle individual {k}."
        resp = api.post(
            "/v1/sessoes",
            headers=cab | {"Prefer": "wait=30", "X-IA-URL": "https://exemplo.invalid", "X-IA-Modelo": "simulado"},
            files=[("arquivo", ("n.txt", identificador.encode())), ("arquivo", ("imagem.png", imagem))],
        )
        if resp.status_code != 201:
            return resp.status_code, time.monotonic() - inicio, 0, 0
        j = resp.json()
        rota = "/v1/sessoes/" + j["id"]
        try:
            assert j["estado"] == "concluida" and len(j["itens"]) == 2
            assert j["itens"][0]["resultado"]["markdown"].strip() == identificador
            assert "Imagem de controle." in j["itens"][1]["resultado"]["markdown"]
            assert api.get(rota, headers={"Authorization": "Bearer " + tokens[1 - k % 2]}).status_code == 404
            disco = sum(
                f.stat().st_size for f in Path(s.guardados).glob("*.json") if f.stem in {i["id"] for i in j["itens"]}
            )
            return 201, time.monotonic() - inicio, disco, rss() or 0
        finally:
            assert api.delete(rota, headers=cab).status_code == 204

    with patch.object(OpenAICompativel, "ler", ler), TestClient(app) as api, ThreadPoolExecutor(concorrencia) as pool:
        inicio = time.monotonic()
        dados = list(pool.map(pedido, range(total)))
        dt = time.monotonic() - inicio
        assert not s.retidos and not s.sessoes and not s.vagas
        assert not list(Path(s.guardados).glob("*.json"))
    tempos = sorted(t for status, t, _, _ in dados if status == 201)
    return {
        "documentos": 2 * len(tempos),
        "erros": total - len(tempos),
        "limites_429": sum(d[0] == 429 for d in dados),
        "documentos_s": round(2 * len(tempos) / dt, 2),
        "maior_resultado_bytes": max(d[2] for d in dados),
        "rss_amostrado_bytes": max(d[3] for d in dados),
        **{
            f"p{p}_ms": round(1000 * tempos[math.ceil(len(tempos) * p / 100) - 1], 2) if tempos else None
            for p in (50, 95, 99)
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--total", type=int, default=80)
    parser.add_argument("--concorrencia", type=int, default=8)
    args = parser.parse_args()
    resultado = medir(args.total, args.concorrencia)
    print(resultado)
    raise SystemExit(int(bool(resultado["erros"])))
