"""Títulos do EPUB que não os marca no HTML (o do LibreOffice): pelo sumário de navegação e pelo tamanho da letra."""

import re
import zipfile
from pathlib import Path

import lince

REAIS = Path(__file__).parent / "fixtures" / "reais"


def _titulos(md):
    return re.findall(r"(?m)^#{1,6} .+$", md)


def test_epub_do_libreoffice_ganha_os_titulos_e_perde_o_titulo_de_enchimento():
    md = lince.ler(REAIS / "lince_titulos_libreoffice.epub").markdown

    assert "Unknown Title" not in md
    assert _titulos(md) == [
        "# Política de despesas de viagem",
        "## 1. Princípios",
        "## 2. Limites diários",
        "## 3. Deslocamento",
        "## 4. Evolução do gasto",
        "## 5. Prestação de contas",
    ]


def test_epub_que_ja_marca_os_titulos_fica_como_esta():
    titulos = _titulos(lince.ler(REAIS / "testEPUB.epub").markdown)

    assert titulos[:3] == ["# An ePub  for Tika", "### Table of Contents", "# Chapter 1"]


def _epub2(p, secoes, titulo="Relatório anual"):
    """EPUB 2 com o sumário no toc.ncx, aninhado, e parágrafos sem marca de título."""
    pontos = "".join(
        f'<navPoint id="n{k}"><navLabel><text>{nome}</text></navLabel><content src="s.xhtml"/>'
        + "".join(f'<navPoint id="n{k}{j}"><navLabel><text>{sub}</text></navLabel><content src="s.xhtml"/></navPoint>'
                  for j, sub in enumerate(subs))
        + "</navPoint>"
        for k, (nome, subs) in enumerate(secoes)
    )  # fmt: skip
    corpo = "".join(
        f"<p>{nome}</p><p>Texto da seção {nome} com algumas palavras.</p>"
        + "".join(f"<p>{sub}</p><p>Texto de {sub}.</p>" for sub in subs)
        for nome, subs in secoes
    )
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OPS/c.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            "</container>",
        )
        z.writestr(
            "OPS/c.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="u">'
            f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{titulo}</dc:title>'
            '<dc:identifier id="u">x</dc:identifier><dc:language>pt</dc:language></metadata><manifest>'
            '<item id="s" href="s.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest>'
            '<spine toc="ncx"><itemref idref="s"/></spine></package>',
        )
        z.writestr(
            "OPS/toc.ncx",
            '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
            f"<navMap>{pontos}</navMap></ncx>",
        )
        z.writestr(
            "OPS/s.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>s</title></head>'
            f"<body>{corpo}</body></html>",
        )


def test_epub2_ganha_os_titulos_do_toc_ncx_no_nivel_do_aninhamento(tmp_path):
    p = tmp_path / "relatorio.epub"
    _epub2(p, [("Introdução", []), ("Resultados", ["Receita", "Despesa"])])

    titulos = _titulos(lince.ler(p).markdown)

    for titulo in ("# Introdução", "# Resultados", "## Receita", "## Despesa"):
        assert titulo in titulos
