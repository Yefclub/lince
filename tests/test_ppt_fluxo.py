"""Fluxograma do PowerPoint 97-2003: as caixas saíam soltas; as ligações vêm das regras de conector do desenho."""

import struct
from pathlib import Path

import lince
from lince import legados

REAIS = Path(__file__).parent / "fixtures" / "reais"


def test_fluxograma_do_ppt_sai_com_as_ligacoes_a_direcao_e_os_rotulos():
    md = lince.ler(REAIS / "lince_fluxo.ppt").markdown

    assert "```mermaid" in md
    for ligacao in (
        "- Pedido recebido → Valor acima do limite?",
        "- Valor acima do limite? → Diretoria aprova (Sim)",
        "- Valor acima do limite? → Compra liberada (Não)",
        "- Diretoria aprova → Compra liberada",
    ):
        assert ligacao in md


def test_apresentacao_sem_conector_nao_ganha_diagrama():
    assert "Diagrama do slide" not in lince.ler(REAIS / "lince_tabela.ppt").markdown


class _OleFalso:
    def __init__(self, dados):
        self.dados = dados

    def exists(self, nome):
        return nome == "PowerPoint Document"

    def get_size(self, nome):
        return len(self.dados)

    def openstream(self, nome):
        import io

        return io.BytesIO(self.dados)


def _registro(tipo, corpo, conteiner=False, instancia=0):
    return struct.pack("<HHI", (instancia << 4) | (0x000F if conteiner else 0), tipo, len(corpo)) + corpo


def _forma(spid, tipo, texto="", seta_fim=False, x=0):
    fsp = _registro(0xF00A, struct.pack("<II", spid, 0xA00), instancia=tipo)
    fopt = _registro(0xF00B, struct.pack("<HI", 0x01D1, 1), instancia=1) if seta_fim else b""
    ancora = _registro(0xF010, struct.pack("<hhhh", 100, x, x + 200, 200))
    caixa = _registro(0xF00D, _registro(0x0FA0, texto.encode("utf-16-le")), conteiner=True) if texto else b""
    return _registro(0xF004, fsp + fopt + ancora + caixa, conteiner=True)


def test_slide_com_formas_demais_fica_sem_diagrama():
    """Sem a cadeia de persistência, os slides do stream; acima do teto de formas, o slide não vira diagrama."""
    formas = b"".join(_forma(10 + k, 1, f"Caixa {k}", x=10 * k) for k in range(legados.FLUXO_FORMAS_MAX + 1))
    regra = _registro(0xF012, struct.pack("<IIIIII", 2, 10, 11, 999, 3, 1))
    poucas = _forma(10, 1, "A") + _forma(11, 1, "B", x=300) + _forma(999, 32, seta_fim=True, x=150)
    slides = [
        _registro(0x03EE, _registro(0xF003, formas + _registro(0xF005, regra, conteiner=True), conteiner=True), True),
        _registro(0x03EE, _registro(0xF003, poucas + _registro(0xF005, regra, conteiner=True), conteiner=True), True),
    ]
    dados = b"".join(slides)

    assert legados.fluxos_ppt(_OleFalso(dados), len(dados)) == {2: [("A", "→", "B", None)]}
