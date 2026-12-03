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


def test_epub_de_outro_produtor_conserva_titulo_chamado_section(tmp_path):
    """ "Section 2" só é a entrada de enchimento no EPUB do libepubgen; noutro, é o título da seção."""
    p = tmp_path / "relatorio.epub"
    _epub2(p, [("Section 1", []), ("Section 2", [])], titulo="Unknown Title")

    md = lince.ler(p).markdown

    assert {"# Section 1", "# Section 2"} <= set(_titulos(md))


def test_epub3_tira_os_titulos_do_nav_do_sumario_e_nao_dos_marcos(tmp_path):
    """O documento de navegação traz outros nav além do sumário (landmarks, page-list): os títulos vêm do toc."""
    p = tmp_path / "livro.epub"
    ops = 'xmlns:epub="http://www.idpf.org/2007/ops"'
    nav = (
        f'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml" {ops}><head><title>n</title></head><body>'
        '<nav epub:type="landmarks"><ol><li><a href="s.xhtml">Apresentação</a></li></ol></nav>'
        '<nav epub:type="toc"><ol><li><a href="s.xhtml">Introdução</a></li>'
        '<li><a href="s.xhtml">Resultados</a></li></ol></nav></body></html>'
    )
    corpo = "".join(
        f"<p>{t}</p><p>Texto de {t} com algumas palavras.</p>" for t in ("Apresentação", "Introdução", "Resultados")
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
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="u">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Livro</dc:title>'
            '<dc:identifier id="u">x</dc:identifier><dc:language>pt</dc:language></metadata><manifest>'
            '<item id="s" href="s.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest>'
            '<spine><itemref idref="s"/></spine></package>',
        )
        z.writestr("OPS/nav.xhtml", nav)
        z.writestr(
            "OPS/s.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>s</title></head>'
            f"<body>{corpo}</body></html>",
        )

    titulos = _titulos(lince.ler(p).markdown)

    assert "# Introdução" in titulos and "# Resultados" in titulos
    assert not [t for t in titulos if "Apresentação" in t]


def test_espinha_que_repete_a_mesma_secao_nao_multiplica_o_trabalho(tmp_path):
    """2 KB de espinha apontando 500 vezes para a mesma seção de 20 mil parágrafos: cada seção é conferida uma vez
    (eram 44 s, quase tudo na busca da letra do título)."""
    import time

    p = tmp_path / "repetido.epub"
    corpo = "<p>Introdução</p>" + "<p>Parágrafo do livro.</p>" * 20_000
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
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Livro</dc:title>'
            '<dc:identifier id="u">x</dc:identifier></metadata><manifest>'
            '<item id="s" href="s.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest>'
            '<spine toc="ncx">' + '<itemref idref="s"/>' * 500 + "</spine></package>",
        )
        z.writestr(
            "OPS/toc.ncx",
            '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>'
            '<navPoint id="n"><navLabel><text>Introdução</text></navLabel><content src="s.xhtml"/></navPoint>'
            "</navMap></ncx>",
        )
        z.writestr(
            "OPS/s.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>s</title></head>'
            f"<body>{corpo}</body></html>",
        )
    inicio = time.perf_counter()

    md = lince.ler(p).markdown

    assert time.perf_counter() - inicio < 8
    assert "# Introdução" in _titulos(md)


def test_paragrafos_aninhados_contam_no_teto_dos_titulos(tmp_path):
    """Cada <p> percorre o que tem dentro: pilhas de parágrafos aninhados contam o que o laço percorre de fato, e o
    teto corta com registro (eram 10 s sem corte nenhum num EPUB de 2 MB)."""
    import time

    p = tmp_path / "aninhado.epub"
    pilha = "<p>" * 250 + "texto" + "</p>" * 250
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
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Livro</dc:title>'
            '<dc:identifier id="u">x</dc:identifier></metadata><manifest>'
            '<item id="s" href="s.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest>'
            '<spine toc="ncx"><itemref idref="s"/></spine></package>',
        )
        z.writestr(
            "OPS/toc.ncx",
            '<?xml version="1.0"?><ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>'
            '<navPoint id="n"><navLabel><text>Introdução</text></navLabel><content src="s.xhtml"/></navPoint>'
            "</navMap></ncx>",
        )
        z.writestr(
            "OPS/s.xhtml",
            '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>s</title></head>'
            "<body><p>Introdução</p>" + pilha * 2_000 + "</body></html>",
        )
    inicio = time.perf_counter()

    r = lince.ler(p)

    assert time.perf_counter() - inicio < 6
    assert any("títulos: teto de" in x for x in r.metadados["partes_ilegiveis"])
