"""Gráfico do Excel 97-2003 (.xls): tipo, título e séries entram na leitura; os valores já estão nas células."""

import io
import struct
from pathlib import Path

import olefile

import lince
from lince import legados

REAIS = Path(__file__).parent / "fixtures" / "reais"


def test_tipo_e_series_de_cada_grafico():
    md = lince.ler(REAIS / "poi_WithTwoCharts.xls").markdown
    assert "**Gráfico (linhas): sem título**\n| Categoria | 1st Column | 2nd Column |" in md
    assert "**Gráfico (área): sem título**\n| Categoria | Squares | Base Numbers |" in md


def test_titulo_do_grafico():
    md = lince.ler(REAIS / "lince_grafico.xls").markdown
    assert "**Gráfico (barras): Vendas por região**" in md and "| Norte | 120 |" in md


def test_teto_de_graficos_fica_registrado(monkeypatch):
    monkeypatch.setattr(legados, "GRAFICOS_XLS_MAX", 1)
    caminho = REAIS / "poi_WithTwoCharts.xls"
    with olefile.OleFileIO(caminho) as o:
        graficos, corte = legados.graficos_xls(o, caminho.stat().st_size)
    assert [g["tipo"] for g in graficos] == ["linhas"] and "mais de 1 gráficos" in corte


def _reg(tipo, dados=b""):
    return struct.pack("<HH", tipo, len(dados)) + dados


def _bof(dt, versao=0x0600):
    return _reg(0x0809, struct.pack("<HH", versao, dt) + b"\0" * 12)


EOF_, BEGIN, END, TEXT, SERIES, BAR = _reg(0x000A), _reg(0x1033), _reg(0x1034), _reg(0x1025), _reg(0x1003), _reg(0x1017)


def _texto(t):
    return _reg(0x100D, b"\0\0" + bytes([len(t), 0]) + t.encode("latin-1"))


def _link(alvo):
    return _reg(0x1027, struct.pack("<HHH", alvo, 0, 0))


def _folha(pos, estado=0):
    return _reg(0x0085, struct.pack("<IBB", pos, estado, 2) + bytes([1, 0]) + b"G")


class _Ole:
    def __init__(self, *graficos, versao=0x0600, antes=b""):
        # cada folha de gráfico com o seu BOUNDSHEET, que diz onde ela começa: a que nada aponta o Excel não mostra
        folhas = [_bof(0x0020) + g + EOF_ for g in graficos]
        pos = len(_bof(0x0005, versao) + antes + EOF_) + len(graficos) * len(_folha(0))
        lugares = []
        for f in folhas:
            lugares.append(_folha(pos))
            pos += len(f)
        self.b = _bof(0x0005, versao) + antes + b"".join(lugares) + EOF_ + b"".join(folhas)

    def exists(self, nome):
        return nome == "Workbook"

    def get_size(self, nome):
        return len(self.b)

    def openstream(self, nome):
        return io.BytesIO(self.b)


def _ler(*graficos, **k):
    ole = _Ole(*graficos, **k)
    return legados.graficos_xls(ole, len(ole.b))


def test_titulo_de_eixo_e_rotulo_de_dado_nao_viram_titulo_nem_serie():
    eixo = TEXT + BEGIN + _texto("Mês") + _link(3) + END
    titulo_sem_texto = TEXT + BEGIN + _link(1) + END
    rotulo = SERIES + BEGIN + _texto("Norte") + TEXT + BEGIN + _texto("42") + _link(4) + END + END
    [g], corte = _ler(BAR + rotulo + eixo + titulo_sem_texto)
    assert {k: g[k] for k in ("tipo", "titulo", "series", "oculto")} == {
        "tipo": "barras", "titulo": "", "series": ["Norte"], "oculto": False
    } and corte is None  # fmt: skip
    assert g["dados"] == [{}]  # a série sem BRAI de referência não tem de onde ler os valores
    [g], _ = _ler(BAR + eixo + TEXT + BEGIN + _texto("Receita") + _link(1) + END)
    assert g["titulo"] == "Receita"
    sem_link = TEXT + BEGIN + _texto("Mês") + END  # texto sem OBJECTLINK não fica esperando o próximo TEXT
    [g], _ = _ler(BAR + sem_link + titulo_sem_texto)
    assert g["titulo"] == ""


def test_grafico_aninhado_nao_soma_series_ao_de_fora():
    interno = _bof(0x0020) + SERIES + BEGIN + _texto("Interna") + END + EOF_
    [g], _ = _ler(SERIES + BEGIN + _texto("Externa") + END + interno + BAR)
    assert g["series"] == ["Externa"] and g["tipo"] == "barras"


def test_blocos_desbalanceados_e_aninhados_demais():
    [g], corte = _ler(END + END + BAR + SERIES + BEGIN + _texto("S") + END)
    assert g["series"] == ["S"] and corte is None
    graficos, corte = _ler(BEGIN * 10_000)
    assert graficos == [] and "aninhados demais" in corte


def test_senha_e_biff5_nao_sao_lidos():
    assert _ler(BAR, antes=_reg(0x002F, b"\0" * 4)) == ([], None)  # FILEPASS: o resto é cifrado
    assert _ler(BAR, versao=0x0500) == ([], None)


def test_xls_que_nao_e_ole_nao_ganha_parte_ilegivel(tmp_path):
    p = tmp_path / "exportado.xls"  # planilha do LibreOffice salva com a extensão antiga: o corpo lê pelo conteúdo
    p.write_bytes((REAIS / "lince_imagem_planilha.ods").read_bytes())
    r = lince.ler(p)
    assert "Pedidos" in r.markdown and not any("gráficos" in x for x in r.metadados.get("partes_ilegiveis", []))


def test_folha_de_grafico_que_nenhuma_aba_aponta_conta_como_oculta():
    """O Excel só mostra o que o BOUNDSHEET aponta: o gráfico num trecho solto não vai para o corpo."""
    ole = _Ole()
    ole.b += _bof(0x0020) + BAR + EOF_

    [g], _ = legados.graficos_xls(ole, len(ole.b))

    assert g["oculto"] is True


def test_folha_de_grafico_oculta_depois_de_aba_sem_fim_continua_oculta():
    """A aba anterior sem EOF não faz a folha que o BOUNDSHEET aponta como oculta herdar o estado dela."""
    aba = _bof(0x0010)  # aba comum, sem o EOF
    inicio = len(_bof(0x0005)) + 2 * len(_folha(0)) + len(EOF_)
    folha = inicio + len(aba)
    globais = _bof(0x0005) + _folha(inicio) + _folha(folha, estado=1) + EOF_
    ole = _Ole()
    ole.b = globais + aba + _bof(0x0020) + BAR + EOF_

    [g], _ = legados.graficos_xls(ole, len(ole.b))

    assert g["oculto"] is True


def test_grafico_do_xls_traz_os_valores_das_series_pelas_celulas():
    """As séries apontam as células (BRAI com referência 3D): o gráfico sai com categorias e valores, como o .xlsx,
    e o nome da série vem da célula que ele aponta."""
    md = lince.ler(REAIS / "poi_WithTwoCharts.xls").markdown

    assert "| Categoria | Squares | Base Numbers |" in md
    assert "| 6 | 100 | 10 |" in md


def test_teto_de_celulas_dos_graficos_do_xls_fica_registrado(monkeypatch):
    from lince import office

    monkeypatch.setattr(office, "_CELULAS_GRAFICOS_MAX", 3)

    r = lince.ler(REAIS / "lince_grafico.xls")

    assert "_Os valores estão nas células da planilha, acima._" in r.markdown  # o texto de antes, sem os valores
    assert any("teto de células dos gráficos" in i for i in r.metadados["partes_ilegiveis"])


def test_referencia_a_aba_que_nao_existe_fica_registrada():
    from lince.office import _series_xls

    ilegiveis = []
    grafico = {"titulo": "Vendas", "series": [], "dados": [{1: (5, 0, 1, 0, 0)}]}

    assert _series_xls(str(REAIS / "lince_grafico.xls"), [grafico], [1000], ilegiveis) == [[]]
    assert ilegiveis == ["gráfico Vendas: valores não lidos (ValueError)"]


def _livro_alterado(origem, destino, altera):
    """Cópia do .xls com registros do livro (antes do primeiro EOF) trocados no lugar, sem mudar o tamanho."""
    destino.write_bytes(origem.read_bytes())
    with olefile.OleFileIO(str(destino), write_mode=True) as o:
        b = bytearray(o.openstream("Workbook").read())
        i, boundsheets = 0, 0
        while i + 4 <= len(b):
            tipo, n = struct.unpack_from("<HH", b, i)
            altera(b, tipo, i + 4, boundsheets)
            boundsheets += tipo == 0x0085
            if tipo == 0x000A:
                break
            i += 4 + n
        o.write_stream("Workbook", bytes(b))
    return destino


def test_folha_de_grafico_antes_dos_dados_nao_troca_a_aba_lida(tmp_path):
    """A referência das séries conta as folhas de gráfico; o xlrd, não. Com a folha de gráfico na frente, o gráfico
    da segunda aba lê a segunda aba, e a referência que aponta a folha de gráfico não lê a aba de dados no lugar."""

    def altera(b, tipo, d, k):
        if tipo == 0x0085:  # BOUNDSHEET: a primeira vira folha de gráfico; as duas ficam visíveis
            b[d + 4] = 0
            if k == 0:
                b[d + 5] = 2

    p = _livro_alterado(REAIS / "lince_aba_oculta_grafico.xls", tmp_path / "folha.xls", altera)
    r = lince.ler(p)

    assert "**Gráfico (barras): TITULOSEGREDO**\n| Categoria |" in r.markdown
    assert "**Gráfico (barras): Vendas visíveis**\n| Categoria |" not in r.markdown
    assert "gráfico Vendas visíveis: valores não lidos (ValueError)" in r.metadados["partes_ilegiveis"]


def test_referencia_a_outro_livro_nao_le_a_aba_local(tmp_path):
    def altera(b, tipo, d, k):
        if tipo == 0x01AE:  # SUPBOOK do próprio livro vira o de um suplemento
            b[d + 2 : d + 4] = struct.pack("<H", 0x3A01)

    p = _livro_alterado(REAIS / "lince_grafico.xls", tmp_path / "externo.xls", altera)
    r = lince.ler(p)

    assert "| Norte | 120 |" not in r.markdown.split("**Gráfico")[-1]
    assert "gráfico Vendas por região: valores não lidos (ValueError)" in r.metadados["partes_ilegiveis"]


def test_area_invertida_e_coluna_inteira():
    from lince.office import _series_xls

    ilegiveis, saldo = [], [1000]
    invertida = {"titulo": "Invertida", "series": [], "dados": [{1: (0, 5, 1, 0, 0)}]}
    coluna = {"titulo": "Coluna", "series": [], "dados": [{1: (0, 0, 65535, 1, 1)}]}

    [nada, [serie]] = _series_xls(str(REAIS / "lince_grafico.xls"), [invertida, coluna], saldo, ilegiveis)

    assert nada == [] and ilegiveis == ["gráfico Invertida: valores não lidos (ValueError)"]
    assert serie["vals"] == ["Vendas", "120", "80"] and saldo == [997]


def test_livro_que_o_xlrd_nao_abre_fica_com_o_texto_das_series(monkeypatch):
    import xlrd

    def falha(*a, **k):
        raise xlrd.XLRDError("corrompido")

    monkeypatch.setattr(xlrd, "open_workbook", falha)
    from lince import office

    ilegiveis = []
    grafico = {"titulo": "Vendas", "series": ["Vendas"], "dados": [{1: (0, 1, 2, 1, 1)}]}

    assert office._series_xls(str(REAIS / "lince_grafico.xls"), [grafico], [1000], ilegiveis) == [[]]
    assert ilegiveis == ["gráficos: valores não lidos (XLRDError)"]


def test_series_alem_do_teto_nao_sobrescrevem_a_ultima_guardada():
    """Acima de 64 séries, as referências das seguintes não caem na 64ª: ela fica com as dela, e o gráfico sai
    marcado com o corte."""
    from lince.legados import _PTG_REF3D

    def brai(linha):
        rgce = bytes([min(_PTG_REF3D)]) + struct.pack("<HHH", 0, linha, 1)
        return _reg(0x1051, bytes([1, 2]) + b"\0" * 4 + struct.pack("<H", len(rgce)) + rgce)

    series = b"".join(SERIES + BEGIN + _texto(f"S{k}") + brai(k) + END for k in range(70))
    [g], corte = _ler(BAR + series)

    assert len(g["dados"]) == 64 and g["dados"][-1][1][1] == 63
    assert g["series"][-1] == "S63" and g["series_alem"] and corte is None
