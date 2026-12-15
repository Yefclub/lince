"""Leitura real opcional de uma amostra fixa. Somente arquivos sintéticos e fixtures públicas do repositório."""

import argparse
import getpass
import hashlib
import json
import re
import sys
import tempfile
import time
import warnings
from pathlib import Path

import lince
from lince.instrucoes import VERSAO_PROMPT

RAIZ = Path(__file__).resolve().parents[1]


def conferir(nome, md):
    """Uma verificação por valor e por vínculo. Mudanças de prosa do modelo não invalidam a comparação."""
    if nome == "laudo_escaneado.pdf":
        linhas = [
            (int(a), int(b))
            for a, b in re.findall(r"Laudo 1, linha ([0-9]{1,3}): leitura do equipamento ([0-9]{1,3})\.", md)
        ]
        return {
            "linhas_corretas": len(set(linhas) & {(i + 1, i) for i in range(60)}),
            "ocorrencias": len(linhas),
            "ok": linhas == [(i + 1, i) for i in range(60)],
        }
    if nome == "painel.pdf":
        pontos = sum(
            bool(re.search(rf"\|\s*{mes}\s*\|\s*{v}\s*\|", md))
            for mes, v in zip(("Jul", "Ago", "Set", "Out"), (62, 71, 88, 93), strict=True)
        )
        tabela = all(
            md.count(linha) == 1
            for linha in (
                "| Curitiba | 48.312 | 96,4 |",
                "| Recife | 21.106 | 91,7 |",
                "| Total | 69.418 | 93,9 |",
                "Valores de Recife são projeção",
            )
        )
        return {"pontos": pontos, "tabela_e_nota": tabela, "ok": pontos == 4 and tabela}
    if nome == "faturas.pdf":
        from medir import conferir_faturas

        n = conferir_faturas(md)
        return {"faturas": n, "ok": n == 12}
    if nome == "lince_imagem_planilha.ods":
        return {"ok": "| Pedidos | 42 |" in md and "azul" in md.casefold() and md.count("aba Painel") == 1}
    if nome == "lince_imagem_em_linha.doc":
        return {"ok": bool(re.search(r"Antes da imagem.*Moagem.*Depois\.", md, re.S)) and "3500 t/dia" in md}
    if nome == "lince_grafico.xls":
        return {"ok": all(md.count(linha) == 2 for linha in ("| Norte | 120 |", "| Sul | 80 |"))}
    if nome == "testPDF.pdf":
        return {"ok": "Apache Tika is a toolkit" in md and md.count("March 22nd, 2007") == 1}
    raise ValueError("Documento sem gabarito")


def amostra(pasta):
    from medir import escaneado, faturas

    sys.path.insert(0, str(RAIZ / "tests"))
    from test_pdf_estrutura_nativa import _painel

    painel = pasta / "painel.pdf"
    _painel(painel)
    yield from [faturas(pasta), painel, escaneado(pasta, 1)]
    for nome in ("lince_grafico.xls", "lince_imagem_em_linha.doc", "lince_imagem_planilha.ods", "testPDF.pdf"):
        yield RAIZ / "tests/fixtures/reais" / nome


def medir(ia):
    dados = {}
    with tempfile.TemporaryDirectory() as pasta:
        for p in amostra(Path(pasta)):
            inicio = time.monotonic()
            r = lince.Leitor(ia=ia).ler(p, prazo=150)
            dados[p.name] = {
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                "segundos": round(time.monotonic() - inicio, 3),
                "conferencia": conferir(p.name, r.markdown),
                "leituras": r.cobertura.leituras_ia,
                "pendencias": len(r.cobertura.pendentes),
                "entrada": sum(u.tokens_entrada for u in r.uso),
                "saida": sum(u.tokens_saida for u in r.uso),
                "custo_usd": sum(u.custo_usd for u in r.uso) if all(u.custo_usd is not None for u in r.uso) else None,
            }
    return {"versao": lince.__version__, "modelo": ia.modelo, "prompt": VERSAO_PROMPT, "arquivos": dados}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--modelo", required=True)
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        chave = getpass.getpass("Chave da OpenAI para esta execução: ")
    relatorio = medir(lince.OpenAICompativel("https://api.openai.com/v1", args.modelo, chave))
    print(json.dumps(relatorio, ensure_ascii=False, indent=2))
    raise SystemExit(int(any(not a["conferencia"]["ok"] for a in relatorio["arquivos"].values())))
