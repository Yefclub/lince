"""A bancada do README roda no CI (versão curta): toda conferência dela tem de passar (issue #33, item 10)."""

import importlib.util
from pathlib import Path


def test_bancada_rapida_passa_em_tudo():
    caminho = Path(__file__).parent.parent / "bench" / "medir.py"
    spec = importlib.util.spec_from_file_location("bench_medir", caminho)
    medir = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(medir)
    linhas = medir.medir(rapido=True)
    assert [nome for nome, _, ok in linhas if not ok] == []


def test_carga_http_com_dois_clientes(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent / "bench"))
    from carga_http import medir

    medicao = medir(total=4, concorrencia=2)
    assert medicao["documentos"] == 8 and medicao["erros"] == 0
    assert medicao["maior_resultado_bytes"] > 0


def test_gabarito_detecta_trocas_e_repeticoes(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parent.parent / "bench"))
    from medir import faturas
    from qualidade import conferir

    import lince

    md = lince.ler(faturas(tmp_path)).markdown
    assert conferir("faturas.pdf", md)["ok"]
    for antes, depois in (
        ("1500,00", "1537,00"),
        ("1000", "10001"),
        ("frete 3", "frete 30"),
        ("Cliente:", "Cliente: Cliente:"),
    ):
        assert conferir("faturas.pdf", md.replace(antes, depois, 1))["faturas"] == 11
    linhas = [f"Laudo 1, linha {k + 1}: leitura do equipamento {k}." for k in range(60)]
    assert conferir("laudo_escaneado.pdf", "\n".join(linhas))["ok"]
    linhas.insert(31, linhas[30])
    assert not conferir("laudo_escaneado.pdf", "\n".join(linhas))["ok"]
