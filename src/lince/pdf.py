"""PDF: texto nativo por página, regiões visuais (raster e vetor), tabela duvidosa e roteamento."""

import concurrent.futures as cf
import contextvars
import ctypes
import hashlib  # noqa: F401
import io
import itertools
import json  # noqa: F401
import logging
import math
import os  # noqa: F401
import re  # noqa: F401
import threading
import time
import zipfile  # noqa: F401
from collections import Counter, OrderedDict, defaultdict, deque
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET  # noqa: F401

import pypdfium2 as pdfium
import pypdfium2.raw as c  # noqa: F401

from . import paralelo
from ._prazo import LIMITE, prazo_restante
from ._trava import PDFIUM
from .blocos import linhas_com_posicao, normalizar, teto_do_documento
from .conferencia_visual import potencias
from .limites import escala
from .pdf_colunas import _linhas as _linhas_de
from .pdf_colunas import confundidas as colunas_confundidas
from .pdf_colunas import fundidas as colunas_fundidas
from .pdf_colunas import refazer as refazer_colunas
from .pdf_colunas import refazer_em_colunas
from .pdf_figuras import agrupar_figuras, faixa_ilustrada, paineis_lado_a_lado, paineis_panorama, papel_retangulo
from .pdf_formulario import abrir_pdf, campos_visiveis, com_rotulos
from .pdf_formulas import localizar_formulas
from .pdf_grade import aplicar as aplicar_grades
from .pdf_recortes import interseccao, janela_retangular, renderizar_regiao, validar_regiao
from .pdf_tabelas import caixa_do_bloco_principal, conferir_tabelas
from .pdf_tabelas_layout import conferir_blocos, texto_de_rotulos
from .seguranca import NAO_CONFERIDO, texto_oculto_pdf
from .texto import densidade_matematica, desifenizar, limpar_tabelas, lixo
from .tipos import PrazoEsgotado

PROMPT_VERSAO = "leitura-ia-v1"
log = logging.getLogger("lince")
# Quem é o documento na linha de log da fase 1 (o servidor põe a sessão e o documento), nunca o nome do arquivo.
ROTULO: contextvars.ContextVar[str] = contextvars.ContextVar("lince_rotulo_pdf", default="")
ETAPAS = ("abrir", "inspecionar", "coletar", "regioes", "renderizar", "recortar")
# Teto da análise visual (desenho da página, figuras, texto oculto) por documento: medido em ~15 ms por página de
# texto, 2000 páginas cabem em ~30 s. Acima dele, e depois do prazo do documento, a página entra só com o texto.
PAGINAS_ANALISE_MAX = 2000
# Teto de páginas de texto lidas por documento. Texto corrido denso tem ~4 mil caracteres por página: 5 mil páginas
# dão ~20 M caracteres, a ordem do maior resultado que a montagem entrega, e cabem em ~10 s só com o texto (medido em
# ~2 ms por página de 50 linhas). É o dobro do maior documento real já recebido (2.500 páginas); acima dele, as
# páginas restantes não são lidas e entram nas pendências, como os outros tetos contra documento hostil de limites.py.
PAGINAS_TEXTO_MAX = 5000
# Marcadores lidos do sumário do PDF: livro técnico grande tem algumas centenas; o resto de um arquivo hostil não entra
# (e o índice sai com `cortado`). O título do marcador vai até TITULO_MAX caracteres: título de seção cabe numa linha,
# e o marcador hostil de megabytes não passa para o resultado.
SUMARIO_MAX = 2000
TITULO_MAX = 200
# Páginas como imagem por chamada (`imagens_das_paginas`): a resposta a uma pergunta usa poucas páginas. O lado vai de
# LADO_IMAGEM_MIN, abaixo do qual o texto da página deixa de ser legível, a LADO_IMAGEM_MAX, o dobro do que o
# provedor de visão aceita sem reduzir (~1568 px); a chamada inteira não passa de PIXELS_IMAGEM_MAX, 50 páginas de
# 1568 px de lado (~123 Mpx: dezenas de MB em PNG, umas centenas na renderização), para nenhum pedido segurar a
# memória do serviço.
PAGINAS_IMAGEM_MAX = 50
LADO_IMAGEM_MIN = 256
LADO_IMAGEM_MAX = 4096
PIXELS_IMAGEM_MAX = PAGINAS_IMAGEM_MAX * 1568 * 1568
# Páginas por chamada do pdf_inspector. Ele não usa a PDFium, mas segura a GIL e, chamado com o arquivo, analisa o
# documento inteiro a cada vez, mesmo pedindo uma página (medido: 4 s por chamada num PDF de 2.500 páginas). Ele só lê
# cópias de FAIXA páginas feitas pela PDFium (~0,05 s cada), nunca o arquivo, e roda fora da trava: o prazo é
# conferido entre elas, um PDF que chega no meio não espera o grande, e as páginas lidas são as que a PDFium abre, as
# mesmas que o leitor mostra.
FAIXA = 50
# Tempo máximo com a trava da PDFium antes de dar a vez a outro PDF (a trava é justa: quem espera entra antes de
# quem acabou de soltar). Com a trava só rodam chamadas à PDFium, de custo limitado por ela mesma: abrir, coletar os
# objetos, extrair o texto, copiar e renderizar (no máximo LADO_MAX_PX). Toda a análise em Python roda fora dela. Uma
# página pesada (escaneada, renderizada em 1568 px) passa dele sozinha; a de texto corrido usa ~2 ms.
VEZ_S = 0.5
# O prazo é do documento inteiro, e a montagem do texto extraído vem depois: ela custa ~1/4 do tempo da extração do
# texto corrido (medido: 0,8 s para as 650 páginas lidas em 3 s). Uma faixa nova só começa se o que resta do prazo
# cobre essa parte; a proporção vale em máquina lenta ou rápida, porque as duas etapas são CPU em Python.
RESERVA_MONTAGEM = 0.3
# Teto do trabalho para tirar o texto oculto de uma página pela posição, contado em células da grade visitadas e em
# comparações entre um item oculto e um objeto de texto. A grade compara cada item só com os objetos cujo centro cai
# na caixa dele: 10 mil itens ocultos espalhados numa página custam ~40 mil. O teto segura a página hostil, com
# milhares de itens sobrepostos no mesmo lugar: acima dele, a página não é copiada (nenhum objeto sai pela PDFium)
# e fica com o texto como está, e o oculto, com o alerta e a pendência.
OCULTOS_COMPARACOES_MAX = 100_000
# Lado da célula da grade dos objetos de texto, em pontos: menos que uma linha de texto corrido.
CELULA = 8
# Teto de objetos por página (com os de dentro das formas, contados a cada vez que a forma é desenhada): coletar cada
# um pela PDFium custa ~3 µs com a trava (medido: 200 mil desenhos em 0,5 s), e uma forma desenhada mil vezes
# multiplica o percurso. Página real tem poucos milhares; acima do teto, ela entra só com o texto, com a pendência e o
# alerta de texto oculto não conferido, e o próximo PDF não espera.
OBJETOS_MAX = 100_000
# Tempo de CPU da análise de uma página (o Python fora da trava e, nas vezes dela, a cópia sem o oculto e o
# pdf_inspector): página real leva dezenas de milissegundos; a hostil (dezenas de milhares de desenhos espaçados,
# milhares de invisíveis sobre milhares de imagens, fórmula enorme) levaria de segundos a minutos, prendendo o worker e
# dividindo a GIL com os outros documentos. Passou dele, a página entra só com o texto, com a pendência e o alerta de
# texto oculto não conferido, e a leitura segue na próxima. É tempo de CPU da própria thread (`time.thread_time`), não
# de relógio: a espera pela trava e pela GIL, que depende de quantos outros documentos estão sendo lidos, não conta, e a
# mesma página sai igual com o servidor cheio ou vazio.
ANALISE_PAGINA_S = 3.0
_ANALISE = threading.local()


class _AnaliseLonga(Exception):
    """A análise da página passou de ANALISE_PAGINA_S."""


def _tique():
    """Conferido nos laços da análise da página que crescem mais que linear no que a página tem."""
    if (fim := getattr(_ANALISE, "fim", None)) is not None and time.thread_time() > fim:
        raise _AnaliseLonga


# Teto de pixels dos fundos guardados de uma vez: a coleta das páginas de uma vez fica na memória até a análise de cada
# uma, e uma folha gigante tem um fundo de até LADO_MAX_PX × LADO_MAX_PX (300 MB em RGB). 20 milhões (~60 MB) cobrem
# as 50 páginas A4 de uma faixa (0,13 milhão cada); passando dele, a vez acaba, e a página seguinte fica para a próxima.
FUNDOS_PX_MAX = 20_000_000
PESADA = "conteúdo demais para a análise visual"


CAIXAS_OCR_MAX = 20_000  # retângulos de texto por página: uma página de livro escaneado tem uns mil
CARACTERES_OCR_MAX = 100_000  # caracteres percorridos para as caixas e o texto delas: a página de livro tem uns 5 mil


def _caixas_de_texto(page, ox, oy):
    """As caixas da camada de texto, (l, b, r, t, texto), montadas como a PDFium monta as de `FPDFText_GetRect`: os
    caracteres em ordem, sem os gerados (o espaço e a quebra que ela inventa) e sem os de caixa vazia, e uma caixa nova
    a cada objeto de texto. Assim cada caixa sai com o texto dela numa passada só pelos caracteres."""
    tp = page.get_textpage()
    try:
        caixas, caixa, objeto = [], None, None
        for j in range(min(tp.count_chars(), CARACTERES_OCR_MAX)):
            letra = chr(c.FPDFText_GetUnicode(tp.raw, j))
            if c.FPDFText_IsGenerated(tp.raw, j) == 1:
                continue
            l, b, r, t = tp.get_charbox(j)
            if r - l < 0.01 or t - b < 0.01:
                if letra.isspace() and caixa:
                    caixa[4].append(" ")
                continue
            atual = ctypes.cast(c.FPDFText_GetTextObject(tp.raw, j), ctypes.c_void_p).value
            if caixa is None or atual != objeto:
                if len(caixas) == CAIXAS_OCR_MAX:
                    break
                caixa, objeto = [l, b, r, t, []], atual
                caixas.append(caixa)
            caixa[:4] = [min(caixa[0], l), min(caixa[1], b), max(caixa[2], r), max(caixa[3], t)]
            caixa[4].append(letra)
        return [(l - ox, b - oy, r - ox, t - oy, "".join(s).strip()) for l, b, r, t, s in caixas]
    finally:
        tp.close()


def texto_pdfium(page):
    tp = page.get_textpage()
    return tp.get_text_bounded()


def regioes_vetoriais(objs, W, H, itens=(), papeis=None, fundo=None, grades=()):
    return agrupar_figuras(objs, W, H, itens, papeis or {}, _tique, fundo, grades)


def planejar_pdf(path, pasta):
    """Lê o PDF em faixas de páginas, com o prazo conferido entre elas e os tetos valendo antes da leitura.

    Com o pool de processos ligado (`paralelo.ativar`), o pdf_inspector de cada faixa e cada página (coleta, análise,
    renderização e recortes) vão para os processos, um trabalho por página; o processo principal junta as páginas na
    ordem delas e tira as imagens repetidas entre páginas, e o plano sai igual ao da leitura em série
    (`_em_processos`). Sem o pool, a leitura é em série, neste processo:

    A PDFium só é usada com a trava, tomada por pouco tempo e solta entre as vezes (`VEZ_S`): um PDF que chega
    durante a leitura de um grande entra na próxima vez. Com a trava só rodam chamadas à PDFium; cada página passa por
    fases: a coleta (objetos, fundo renderizado, texto pela PDFium; `_coleta`, com a trava), a análise e a decisão da
    rota e das regiões (`_pagina`, sem a trava), a cópia sem o texto oculto ou a renderização na escala da leitura
    (com a trava, se preciso) e os recortes e os arquivos (sem a trava). O documento é aberto uma vez só, na vez que
    lê a contagem de páginas, as propriedades e a cópia da primeira faixa (abrir um PDF com a tabela de referências
    danificada a reconstrói, e isso não pode se repetir a cada vez), e fechado dentro da trava, mesmo com exceção: o
    finalizador dele (e o das páginas) não pode rodar fora dela, em paralelo com outro PDF. O pdf_inspector não usa a
    PDFium e roda fora da trava, sobre as cópias.

    O tempo de cada etapa (abrir, inspecionar, coletar, regiões, renderizar, recortar; nos processos, a soma deles)
    vai para o log `lince`."""
    inicio = time.monotonic()
    etapas = defaultdict(float)
    distribuidor = paralelo.pool()
    doc = None
    try:
        with PDFIUM:
            fim = time.monotonic() + VEZ_S
            doc = abrir_pdf(path)
            # O /Count declarado: a PDFium confia nele, e as páginas do arquivo que ficam fora dele não abrem (como num
            # visualizador). Elas não são lidas nem contadas: só a árvore de páginas inteira diria quantas são, e
            # percorrê-la é o que o pdf_inspector faz com o arquivo, sem teto nem prazo.
            total = len(doc)
            propriedades = _propriedades(doc)
            sumario, sumario_cortado = _sumario(doc, total)
            lidas = min(total, PAGINAS_TEXTO_MAX)
            etapas["abrir"] += time.monotonic() - inicio
            if distribuidor is not None:  # cada processo abre o dele
                doc.close()
                doc = None
            elif lidas:  # na mesma vez
                vez = _vez_da_faixa(doc, range(min(FAIXA, lidas)), fim, etapas)
        if distribuidor is not None:
            paginas, tarefas, seguranca, pendentes, so_texto, nao_lidas = _em_processos(
                distribuidor, path, pasta, total, lidas, inicio, etapas
            )
        else:
            paginas, tarefas, cache, seguranca, pendentes = [], [], {}, [], []
            guardadas = [0]  # linhas com posição já no plano (teto do documento)
            so_texto, nao_lidas = [], []  # [início, fim, motivo]: páginas só com o texto e páginas não lidas
            parada = None  # a primeira página que a PDFium não abre
            for a in range(0, lidas, FAIXA):
                # a primeira faixa sempre entra: o documento nunca sai sem texto por causa do prazo
                resta = prazo_restante()
                if a and resta is not None and resta <= RESERVA_MONTAGEM * (time.monotonic() - inicio):
                    _marcar(nao_lidas, a, lidas, "prazo esgotado")
                    break
                faixa = range(a, min(a + FAIXA, lidas))
                if a:
                    with PDFIUM:
                        vez = _vez_da_faixa(doc, faixa, time.monotonic() + VEZ_S, etapas)
                (dados, abertas), coletas = vez
                t = time.monotonic()
                md_de, ocr, itens_de = _extrair(dados, a)  # o pdf_inspector, fora da trava
                etapas["inspecionar"] += time.monotonic() - t
                fila = faixa[:abertas]
                if abertas < len(faixa):
                    parada = faixa[abertas]
                k = 0
                while k < len(fila):
                    i = fila[k]
                    if motivo := _so_texto(i):  # a análise não começa depois do prazo, mesmo com a página já coletada
                        coletas.clear()  # as seguintes também entram só com o texto
                        _marcar(so_texto, i, i + 1, motivo)
                        paginas.append(_so_o_texto(i, md_de.get(i, "")))
                        k += 1
                        continue
                    if not coletas:
                        t = time.monotonic()
                        with PDFIUM:  # a vez: a coleta desta página e das seguintes, até o fim da vez
                            coletas = _coletas(doc, fila[k:], time.monotonic() + VEZ_S)
                        etapas["coletar"] += time.monotonic() - t
                    col = coletas.popleft()
                    if col is None:  # a página não abre: a leitura para nela
                        parada, fila = i, fila[:k]
                        break
                    if col == PESADA:
                        _marcar(so_texto, i, i + 1, PESADA)
                        paginas.append(_so_o_texto(i, md_de.get(i, "")))
                        recorte = None
                    else:
                        marcas = len(seguranca), len(pendentes)  # tarefas e cache só mudam em `recortar`, depois
                        t = time.monotonic()
                        info, recorte, motivo = _analisar(doc, i, col, md_de.get(i, ""), i in ocr, itens_de.get(i, []),
                                                          pasta, tarefas, cache, seguranca, pendentes)  # fmt: skip
                        etapas["regioes"] += time.monotonic() - t
                        if motivo:
                            _marcar(so_texto, i, i + 1, motivo)
                        teto_do_documento(info, guardadas)
                        paginas.append(info)
                    k += 1
                    ultima = k == len(fila) and (parada is not None or faixa[-1] + 1 == lidas)
                    if recorte or ultima:
                        t = time.monotonic()
                        with PDFIUM:
                            img = _renderizar(doc, i, recorte[0], recorte[2]) if recorte else None
                            if ultima:
                                doc.close()  # na mesma vez: um PDF curto pega a trava só duas vezes
                                doc = None
                        etapas["renderizar"] += time.monotonic() - t
                    if recorte:
                        t = time.monotonic()
                        # os recortes e os arquivos, fora da trava, antes da próxima página
                        if motivo := _aplicar_recorte(recorte, img, tarefas, cache, seguranca, pendentes, marcas):
                            paginas[-1] = _so_o_texto(i, md_de.get(i, ""), col["formulario"][0])
                            _marcar(so_texto, i, i + 1, motivo)
                        etapas["recortar"] += time.monotonic() - t
                if parada is not None:
                    _marcar(nao_lidas, parada, total, f"a página {parada + 1} não abre")
                    break
            if parada is None:
                _marcar(nao_lidas, lidas, total, f"teto de {PAGINAS_TEXTO_MAX} páginas de texto")
    finally:
        if doc is not None:
            with PDFIUM:
                doc.close()
    for faixa, motivo in _faixas(so_texto):
        pendentes.append(f"{faixa}: só o texto, sem figuras nem páginas escaneadas lidas ({motivo})")
        seguranca.append(  # o texto oculto dessas páginas não foi conferido: suspeita, nunca "nada oculto"
            {"tecnicas": ["não conferido"], "texto": "", "alerta": f"{NAO_CONFERIDO}: {faixa} ({motivo})"}
        )
    pendentes += [f"{faixa}: não lidas ({motivo})" for faixa, motivo in _faixas(nao_lidas)]
    # os recortes ampliados dos scans por último: o teto de leituras corta eles antes de qualquer página
    tarefas.sort(key=lambda t: bool(t.get("detalhe")))
    plano = {"tipo": "pdf", "paginas": paginas, "paginas_total": total, "tarefas": tarefas, "texto_oculto": seguranca,
             "pendentes": pendentes}  # fmt: skip
    if propriedades:
        plano["propriedades"] = propriedades
    if sumario:
        plano["sumario"] = sumario
    if sumario_cortado:
        plano["sumario_cortado"] = True
    _registrar(etapas, total, len(tarefas), time.monotonic() - inicio, distribuidor)
    return plano


def _registrar(etapas, paginas, tarefas, duracao, distribuidor):
    """Uma linha no log `lince` com o tempo da fase 1 e de cada etapa, para quem opera ver onde vai o tempo."""
    onde = f"{distribuidor.processos} processos" if distribuidor is not None else "em série"
    partes = ", ".join(f"{nome} {etapas[nome]:.2f} s" for nome in ETAPAS if etapas.get(nome))
    log.info("fase 1 do PDF%s: %d páginas, %d tarefas em %.2f s (%s; %s)", ROTULO.get(), paginas, tarefas, duracao,
             onde, partes)  # fmt: skip


def _analisar(doc, i, col, md, eh_ocr, itens, pasta, tarefas, cache, seguranca, pendentes):
    """A análise da página coletada (`_pagina`), com o teto de tempo dela: (página, recorte, motivo). Com motivo (a
    análise passou de ANALISE_PAGINA_S ou deu erro), a página entra só com o texto e não deixa rastro."""
    marcas = len(seguranca), len(pendentes)
    _ANALISE.fim = time.thread_time() + ANALISE_PAGINA_S
    try:
        info, recorte = _pagina(doc, i, col, md, eh_ocr, itens, pasta, tarefas, cache, seguranca, pendentes)
        return info, recorte, None
    except _AnaliseLonga:
        motivo = f"análise da página passou de {ANALISE_PAGINA_S:g} s"
    except MemoryError:
        raise
    except Exception as e:  # noqa: BLE001 — uma página com defeito não derruba o documento
        motivo = _erro_da_pagina(e)
    finally:
        _ANALISE.fim = None
    del seguranca[marcas[0] :], pendentes[marcas[1] :]
    return _so_o_texto(i, md, col["formulario"][0]), None, motivo


def _aplicar_recorte(recorte, img, tarefas, cache, seguranca, pendentes, marcas):
    """Os recortes, os arquivos e as tarefas da página (`recortar` de `_pagina`), fora da trava. Com erro, a página
    não deixa rastro (`marcas`: o tamanho de `seguranca` e `pendentes` antes da análise dela) e volta o motivo."""
    feitas, vistas = len(tarefas), set(cache)
    try:
        recorte[1](img)
    except MemoryError:
        raise
    except Exception as e:  # noqa: BLE001 — a página sai só com o texto, sem rastro do recorte
        del tarefas[feitas:], seguranca[marcas[0] :], pendentes[marcas[1] :]
        for chave in set(cache) - vistas:
            del cache[chave]
        return _erro_da_pagina(e)
    return None


# ------------------------------------------------------------------ nos processos (paralelo.py)
def _em_processos(distribuidor, path, pasta, total, lidas, inicio, etapas):
    """A leitura em série de `planejar_pdf`, com as faixas e as páginas nos processos. O pdf_inspector das faixas
    seguintes roda junto com as páginas desta. O processo principal só junta: as páginas na ordem delas, e a imagem que
    já saiu numa página anterior vira repetida, como na leitura em série (cada processo só vê a página dele). Se um
    processo morre no meio (o pool quebra), o documento é lido de novo no pool renovado, uma vez."""
    for tentativa in (1, 2):
        try:
            return _distribuir(distribuidor, path, pasta, total, lidas, inicio, etapas)
        except BrokenProcessPool:
            if tentativa == 2:
                raise RuntimeError("os processos de leitura do PDF caíram duas vezes neste documento") from None
    raise AssertionError  # inalcançável


def _distribuir(distribuidor, path, pasta, total, lidas, inicio, etapas):
    # `leitura`: o documento aberto num processo serve só a esta leitura, e é fechado no próximo trabalho dele depois
    # que ela termina (`Distribuidor.encerrada`)
    dono, limite, leitura = object(), LIMITE.get(), os.urandom(8).hex()
    paginas, tarefas, cache, seguranca, pendentes, so_texto, nao_lidas = [], [], {}, [], [], [], []
    parada, faixas, seguinte, despachadas = None, deque(), 0, []
    guardadas = [0]  # linhas com posição já no plano (teto do documento)

    def adiantar():
        """O pdf_inspector das próximas faixas, até uma por processo à frente: ele é a parte em série de cada faixa."""
        nonlocal seguinte
        while seguinte < lidas and len(faixas) < distribuidor.processos:
            fim = min(seguinte + FAIXA, lidas)
            pedido = (path, leitura, distribuidor.encerradas(), seguinte, fim)
            faixas.append((seguinte, distribuidor.submeter(dono, _faixa_no_processo, *pedido)))
            seguinte = fim

    try:
        adiantar()
        while faixas:
            a, inspecao = faixas.popleft()
            # a primeira faixa sempre entra; as outras, só se o que resta do prazo cobre a montagem, como em série
            resta = prazo_restante()
            if a and resta is not None and resta <= RESERVA_MONTAGEM * (time.monotonic() - inicio):
                _marcar(nao_lidas, a, lidas, "prazo esgotado")
                break
            abertas, md_de, ocr, itens_de, gastos = inspecao.result()
            _somar(etapas, gastos)
            faixa = range(a, min(a + FAIXA, lidas))
            if abertas < len(faixa):
                parada = faixa[abertas]
            fechar = distribuidor.encerradas()
            trabalhos = [
                (
                    i,
                    distribuidor.submeter(
                        dono,
                        _pagina_no_processo,
                        path,
                        leitura,
                        fechar,
                        i,
                        md_de.get(i, ""),
                        i in ocr,
                        itens_de.get(i, []),
                        pasta,
                        limite,
                    ),
                )  # fmt: skip
                for i in faixa[:abertas]
            ]
            despachadas += [f for _, f in trabalhos]
            if parada is None:
                adiantar()
            for i, trabalho in trabalhos:
                if _vencido():  # o que ainda está na fila não espera a vez só para dizer "prazo esgotado"
                    distribuidor.cancelar(dono)
                if trabalho.cancelled():  # o motivo de `_so_texto`, como na série: o teto de páginas vem antes do prazo
                    motivo = _so_texto(i) or "prazo esgotado"
                    r = {"i": i, "info": _so_o_texto(i, md_de.get(i, "")), "motivo": motivo, "etapas": {}}
                else:
                    r = trabalho.result()
                _somar(etapas, r["etapas"])
                if r.get("parada"):  # a página não abre: a leitura para nela
                    parada = r["i"]
                    break
                _juntar(r, pasta, paginas, tarefas, cache, seguranca, pendentes, so_texto, guardadas)
            if parada is not None:
                _marcar(nao_lidas, parada, total, f"a página {parada + 1} não abre")
                break
        if parada is None:
            _marcar(nao_lidas, lidas, total, f"teto de {PAGINAS_TEXTO_MAX} páginas de texto")
    finally:
        distribuidor.cancelar(dono)
        # as páginas que já estão num processo gravam os recortes na pasta: a leitura só termina depois delas (a
        # pasta pode ser apagada logo em seguida, e a releitura depois de um processo que caiu grava os mesmos nomes)
        cf.wait([f for f in despachadas if not f.cancelled()])
        distribuidor.encerrada(leitura)
    return paginas, tarefas, seguranca, pendentes, so_texto, nao_lidas


def _juntar(r, pasta, paginas, tarefas, cache, seguranca, pendentes, so_texto, guardadas):
    """A página `r` (de `_pagina_no_processo`) no plano. A imagem que já saiu numa página anterior (o mesmo recorte,
    pelo hash) vira repetida dela, e o arquivo dela sai: na leitura em série, ela nem seria gravada."""
    i, info = r["i"], r["info"]
    teto_do_documento(info, guardadas)
    paginas.append(info)
    if motivo := r.get("motivo"):
        _marcar(so_texto, i, i + 1, motivo)
        return
    seguranca += r["seguranca"]
    pendentes += r["pendentes"]
    trocas = {}
    for t in r["tarefas"]:
        chave = r["chaves"].get(t["id"])
        if chave is not None and chave in cache:
            trocas[t["id"]] = cache[chave]
            Path(f"{pasta}/ia/{t['id']}.png").unlink(missing_ok=True)
            continue
        if chave is not None:
            cache[chave] = t["id"]
        tarefas.append(t)
    if trocas:
        if (ocr := info.get("ocr_da_imagem")) in trocas:
            info["ocr_da_imagem"] = trocas[ocr]
        info["regioes"] = [
            {"tarefa": trocas[x["tarefa"]], "depois_de": "", "texto_dentro": "", "repetida": True}
            if x["tarefa"] in trocas
            else x
            for x in info["regioes"]
        ]


def _somar(etapas, gastos):
    for nome, s in gastos.items():
        etapas[nome] += s


# Documentos abertos em cada processo do pool, os usados por último no fim: as páginas de um documento chegam ao
# mesmo processo em sequência, e abrir de novo a cada página reconstruiria a tabela de referências danificada.
_DOCS: OrderedDict = OrderedDict()
DOCS_ABERTOS = 2


def _doc_do_processo(caminho, leitura, fechar):
    """O documento da `leitura` aberto neste processo. Antes, fecha os das leituras que já terminaram (`fechar`): o
    arquivo apagado não fica ocupando o disco nem a memória, e a cópia decifrada de um protegido não fica legível."""
    for k in [k for k in _DOCS if k in fechar]:
        _DOCS.pop(k).close()
    doc = _DOCS.pop(leitura, None)
    if doc is None:
        while len(_DOCS) >= DOCS_ABERTOS:
            _DOCS.popitem(last=False)[1].close()
        doc = abrir_pdf(caminho)
    _DOCS[leitura] = doc
    return doc


def _faixa_no_processo(caminho, leitura, fechar, a, b):
    """No processo: a cópia das páginas [a, b) e o pdf_inspector sobre ela (`_vez_da_faixa` e `_extrair`). Os itens do
    pdf_inspector vão como atributos simples: o TextItem dele não passa de um processo para outro."""
    gastos = {}
    t = time.monotonic()
    doc = _doc_do_processo(caminho, leitura, fechar)
    gastos["abrir"] = time.monotonic() - t
    t = time.monotonic()
    with PDFIUM:
        dados, abertas = _copia_da_faixa(doc, range(a, b))
    md_de, ocr, itens_de = _extrair(dados, a)
    gastos["inspecionar"] = time.monotonic() - t
    simples = {i: [SimpleNamespace(**_atributos(x)) for x in v] for i, v in itens_de.items()}
    return abertas, md_de, ocr, simples, gastos


def _atributos(x):
    return {k: getattr(x, k) for k in dir(x) if not k.startswith("_") and not callable(getattr(x, k))}


def _pagina_no_processo(caminho, leitura, fechar, i, md, eh_ocr, itens, pasta, limite):
    """No processo: a página `i` inteira, como no laço da leitura em série (coleta, análise, renderização e recortes),
    com o prazo do documento (`limite`). Devolve a página, as tarefas, o texto oculto e as pendências dela, o hash de
    cada recorte (as repetidas entre páginas saem em `_juntar`) e o tempo de cada etapa."""
    gastos = defaultdict(float)
    token = LIMITE.set(limite)
    try:
        if motivo := _so_texto(i):
            return {"i": i, "info": _so_o_texto(i, md), "motivo": motivo, "etapas": gastos}
        t = time.monotonic()
        doc = _doc_do_processo(caminho, leitura, fechar)
        gastos["abrir"] += time.monotonic() - t
        t = time.monotonic()
        with PDFIUM:
            col = _coleta(doc, i)
        gastos["coletar"] += time.monotonic() - t
        if col is None:
            return {"i": i, "parada": True, "etapas": gastos}
        if col == PESADA:
            return {"i": i, "info": _so_o_texto(i, md), "motivo": PESADA, "etapas": gastos}
        tarefas, cache, seguranca, pendentes = [], {}, [], []
        t = time.monotonic()
        info, recorte, motivo = _analisar(doc, i, col, md, eh_ocr, itens, pasta, tarefas, cache, seguranca, pendentes)
        gastos["regioes"] += time.monotonic() - t
        if motivo:
            return {"i": i, "info": info, "motivo": motivo, "etapas": gastos}
        if recorte:
            t = time.monotonic()
            with PDFIUM:
                img = _renderizar(doc, i, recorte[0], recorte[2])
            gastos["renderizar"] += time.monotonic() - t
            t = time.monotonic()
            motivo = _aplicar_recorte(recorte, img, tarefas, cache, seguranca, pendentes, (0, 0))
            gastos["recortar"] += time.monotonic() - t
            if motivo:
                return {"i": i, "info": _so_o_texto(i, md, col["formulario"][0]), "motivo": motivo, "etapas": gastos}
        chaves = {tid: chave for chave, tid in cache.items()}
        return {"i": i, "info": info, "tarefas": tarefas, "seguranca": seguranca, "pendentes": pendentes,
                "chaves": chaves, "etapas": gastos}  # fmt: skip
    finally:
        LIMITE.reset(token)


def _erro_da_pagina(e):
    """O motivo da pendência da página que deu erro na análise ou nos recortes."""
    return f"erro na página: {type(e).__name__}: {str(e)[:120]}"


def _vez_da_faixa(doc, faixa, fim, etapas):
    """A cópia da faixa para o pdf_inspector (`_copia_da_faixa`) e, na mesma vez, a coleta das primeiras páginas dela
    (`_coletas`), que não depende do texto dele. Chamar com a trava."""
    t = time.monotonic()
    copia = _copia_da_faixa(doc, faixa)
    etapas["inspecionar"] += time.monotonic() - t
    abertas = copia[1]
    t = time.monotonic()
    coletas = _coletas(doc, faixa[:abertas], fim) if abertas and not _so_texto(faixa[0]) else deque()
    etapas["coletar"] += time.monotonic() - t
    return copia, coletas


def _coletas(doc, paginas, fim):
    """A coleta (`_coleta`) da primeira página e das seguintes enquanto a vez não acaba (`fim`) e os fundos cabem em
    FUNDOS_PX_MAX, até a que entra só com o texto, que fica para quem chama, e até a que não abre, que fica no fim, como
    None. Chamar com a trava."""
    feitas, pixels = deque(), 0
    for k, i in enumerate(paginas):
        if k and (time.monotonic() >= fim or pixels >= FUNDOS_PX_MAX or _so_texto(i)):
            break
        feitas.append(col := _coleta(doc, i))
        if col is None:
            break
        if col != PESADA:
            pixels += col["fundo"].width * col["fundo"].height
    return feitas


def _coleta(doc, i):
    """O que a análise da página `i` precisa da PDFium: o tamanho, a origem das posições, o tipo e a caixa de cada
    objeto, a contagem dos objetos da página, o fundo renderizado (o texto oculto) e o texto pela PDFium. Só dados do
    Python, sem nada que dependa da PDFium: a análise roda depois, fora da trava. Chamar com a trava; a página é
    fechada aqui. None se a página não abre (o /Count declarado passa das páginas do arquivo); PESADA acima de
    OBJETOS_MAX."""
    try:
        page = pagina_visivel(doc, i)
    except pdfium.PdfiumError:
        return None
    try:
        objs, (ox, oy) = [], _origem_visivel(page)
        papeis = {}
        caminhos_visiveis = {}
        W, H = page.get_size()
        texto_visivel = False
        imagens = []
        for tipo, raw, (l, b, r, t) in objetos(page, limitar_imagens=True, caminhos_visiveis=caminhos_visiveis):
            if len(objs) == OBJETOS_MAX:
                return PESADA
            # na origem da área visível, como as posições do pdf_inspector e a página renderizada (MediaBox ou CropBox
            # com a origem fora do zero, comum em desenho exportado de CAD)
            objs.append((tipo, (l - ox, b - oy, r - ox, t - oy)))
            if tipo == c.FPDF_PAGEOBJ_IMAGE:
                imagens.append((len(objs) - 1, raw))
            if tipo == c.FPDF_PAGEOBJ_PATH and (papel := papel_retangulo(raw, objs[-1][1], W, H)):
                papeis[len(objs) - 1] = papel
            if not texto_visivel and tipo == c.FPDF_PAGEOBJ_TEXT:
                texto_visivel = c.FPDFTextObj_GetTextRenderMode(raw) != 3
        return {
            "W": W,
            "H": H,
            "rotacao": page.rotacao_exibida,
            "origem": (ox, oy),
            "objs": objs,
            # os pares de fotos em que a de cima esconde a de baixo, e onde cada uma dessas de baixo aparece
            **dict(zip(("cobrem", "aparece"), _fotos_que_cobrem(page, objs, imagens, W, H), strict=True)),
            "papeis": papeis,
            "caminhos_visiveis": {k: (l - ox, b - oy, r - ox, t - oy) for k, (l, b, r, t) in caminhos_visiveis.items()},
            "n": c.FPDFPage_CountObjects(page.raw),
            "fundo": page.render(scale=escala(W, H, 0.5), may_draw_forms=False)
            .to_pil()
            .convert("RGB"),  # uma cópia, sem a PDFium
            "texto": texto_pdfium(page),
            "formulario": campos_visiveis(doc, page),
            "texto_visivel": texto_visivel,
            # a camada invisível de OCR: as caixas dizem o que é texto no scan e o que é figura
            "caixas_ocr": [] if texto_visivel else _caixas_de_texto(page, ox, oy),
        }
    finally:
        page.close()


def _renderizar(doc, i, fator, desenhar_campos):
    """A página `i` renderizada na escala `fator` e convertida pelo Pillow: uma cópia, que não depende mais da PDFium.
    Chamar com a trava."""
    page = pagina_visivel(doc, i)
    try:
        return page.render(scale=fator, may_draw_forms=desenhar_campos).to_pil().convert("RGB")
    finally:
        page.close()


def imagens_das_paginas(caminho, paginas, lado=1568, *, regiao=None) -> dict[int, bytes]:
    """As páginas pedidas (lista de números a partir de 1) em PNG, como são exibidas (de pé), com o maior lado em
    `lado` pixels: a evidência original para quem lê na hora da pergunta as páginas que o Markdown só descreve
    (`paginas_visuais`). Recusa com ValueError, antes de renderizar: pedido vazio ou acima de PAGINAS_IMAGEM_MAX
    páginas, número que não é inteiro ou fora do documento, `lado` fora de LADO_IMAGEM_MIN a LADO_IMAGEM_MAX ou acima de
    PIXELS_IMAGEM_MAX na chamada; e, na vez de cada página, a que não abre ou passa de OBJETOS_MAX objetos (a mesma
    página pesada que a leitura não analisa). O prazo do contexto (`prazo_restante`) é conferido antes de cada página:
    esgotado, levanta PrazoEsgotado. A PDFium fica com a trava só durante a renderização de cada página."""
    if regiao is not None:
        validar_regiao(regiao)
    pedidas = list(itertools.islice(paginas, PAGINAS_IMAGEM_MAX + 1))  # o iterável enorme para no teto
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in pedidas):
        raise ValueError("as páginas são números inteiros a partir de 1")
    if not pedidas or len(pedidas) > PAGINAS_IMAGEM_MAX:
        raise ValueError(f"peça de 1 a {PAGINAS_IMAGEM_MAX} páginas")
    pedidas = list(dict.fromkeys(pedidas))
    if not isinstance(lado, int) or not LADO_IMAGEM_MIN <= lado <= LADO_IMAGEM_MAX:
        raise ValueError(f"o lado vai de {LADO_IMAGEM_MIN} a {LADO_IMAGEM_MAX} pixels")
    if len(pedidas) * lado * lado > PIXELS_IMAGEM_MAX:
        raise ValueError(
            f"imagens demais para uma chamada: até {PIXELS_IMAGEM_MAX // (lado * lado)} páginas com {lado} px"
        )
    imagens, doc = {}, None
    try:
        with PDFIUM:
            doc = abrir_pdf(str(caminho))
            total = len(doc)
        if fora := [n for n in pedidas if not 1 <= n <= total]:
            raise ValueError(f"o documento tem {total} páginas; fora dele: {fora}")
        for n in pedidas:
            if (resta := prazo_restante()) is not None and resta <= 0:
                raise PrazoEsgotado(f"prazo esgotado antes da página {n}")
            with PDFIUM:
                try:
                    page = pagina_visivel(doc, n - 1)
                except pdfium.PdfiumError as e:
                    raise ValueError(f"a página {n} não abre") from e
                try:
                    if any(k >= OBJETOS_MAX for k, _ in enumerate(objetos(page))):
                        raise ValueError(f"a página {n} tem conteúdo demais para virar imagem")
                    if regiao is None:
                        W, H = page.get_size()
                        img = page.render(scale=escala(W, H, lado / max(W, H, 1))).to_pil().convert("RGB")
                        rotacao = page.rotacao_exibida
                    else:
                        img = renderizar_regiao(page, lado, regiao)
                        rotacao = 0  # a janela já foi renderizada de pé
                finally:
                    page.close()
            saida = io.BytesIO()
            de_pe(img, rotacao).save(saida, "PNG")
            imagens[n] = saida.getvalue()
    finally:
        if doc is not None:
            with PDFIUM:
                doc.close()
    return imagens


def _propriedades(doc):
    """Propriedades do PDF (título, autor, produtor), sem as vazias. Chamar com a trava."""
    try:
        return {k: v for k, v in doc.get_metadata_dict().items() if v}
    except Exception:  # noqa: BLE001 — PDF sem propriedades legíveis: segue sem elas
        return {}


def _sumario(doc, total):
    """Os marcadores do PDF (o sumário que o visualizador mostra ao lado) como [nível, título, página a partir de 1],
    na ordem do arquivo, e se a lista foi cortada. Marcador sem destino nesta cópia (ação externa, página fora do
    /Count) fica de fora. Até SUMARIO_MAX itens: arquivo hostil pode ter milhões. Chamar com a trava."""
    try:
        itens, vistos = [], 0
        for b in itertools.islice(doc.get_toc(), SUMARIO_MAX + 1):
            vistos += 1
            if vistos > SUMARIO_MAX:
                return itens, True
            destino = b.get_dest()
            pagina = destino.get_index() if destino is not None else None
            titulo = re.sub(r"\s+", " ", (b.get_title() or "")[: 4 * TITULO_MAX]).strip()[:TITULO_MAX]
            if titulo and isinstance(pagina, int) and 0 <= pagina < total:
                itens.append([b.level + 1, titulo, pagina + 1])
        return itens, False
    except Exception:  # noqa: BLE001 — sumário ilegível: a estrutura sai dos títulos do texto
        return [], False


def _marcar(intervalos, a, b, motivo):
    """Junta as páginas [a, b) com o motivo aos intervalos [início, fim, motivo], emendando no último quando seguem
    dele com o mesmo motivo. Guarda intervalos, não páginas: um /Count de um milhão não vira um milhão de entradas."""
    if a >= b:
        return
    if intervalos and intervalos[-1][1] == a and intervalos[-1][2] == motivo:
        intervalos[-1][1] = b
    else:
        intervalos.append([a, b, motivo])


def _faixas(intervalos):
    """(faixa de páginas, motivo) de cada intervalo [início, fim, motivo]."""
    for a, b, motivo in intervalos:
        yield (f"página {a + 1}" if b - a == 1 else f"páginas {a + 1}–{b}"), motivo


def _vencido():
    return (resta := prazo_restante()) is not None and resta <= 0


def _so_texto(i):
    """Motivo de a página entrar só com o texto (teto da análise ou prazo), ou None."""
    if i >= PAGINAS_ANALISE_MAX:
        return f"teto de {PAGINAS_ANALISE_MAX} páginas"
    return "prazo esgotado" if _vencido() else None


def _so_o_texto(i, md, campos=""):
    """A página só com o texto e os campos já coletados, sem análise visual."""
    md, tabelas = limpar_tabelas(desifenizar(md))
    return {"i": i, "rota": "nativa", "densidade_mat": 0, "origem_texto": "pdf-inspector", "md": md,
            "tabelas": [tb["md"] for tb in tabelas], "formulas": [], "regioes": [],
            **({"campos": campos} if campos else {})}  # fmt: skip


def _extrair(dados, a):
    """Texto das páginas da cópia de uma faixa (`dados`, de `_copia_da_faixa`) pelo pdf_inspector: markdown, páginas
    para OCR e itens com posição, pelo número da página no documento (a faixa começa na página `a`). Ele lê a cópia,
    nunca o arquivo, e não usa a PDFium: roda fora da trava."""
    import pdf_inspector

    if not dados:
        return {}, set(), {}
    res = pdf_inspector.extract_pages_markdown_bytes(dados)
    posicoes = pdf_inspector.extract_text_with_positions_bytes(dados)
    itens_de = defaultdict(list)
    for t in posicoes:
        if t.text.strip():
            itens_de[a + t.page - 1].append(t)
    return {a + pg.page: pg.markdown for pg in res.pages}, {a + p - 1 for p in res.pages_needing_ocr}, itens_de


def _copia_da_faixa(doc, faixa):
    """Bytes da cópia das páginas da faixa e quantas entraram: até a anterior à primeira que não abre, quando o /Count
    declarado passa das páginas que o arquivo tem. Chamar com a trava."""
    try:
        return _copia(doc, faixa), len(faixa)
    except pdfium.PdfiumError:
        abertas = next((k for k, i in enumerate(faixa) if not _abre(doc, i)), None)
        if abertas is None:  # todas abrem: a cópia falhou por outro motivo
            raise
        return (_copia(doc, faixa[:abertas]) if abertas else b""), abertas


def _abre(doc, i):
    try:
        doc[i].close()
    except pdfium.PdfiumError:
        return False
    return True


def _copia(doc, paginas, editar=None):
    """Bytes de um PDF novo com estas páginas do documento, depois de `editar(novo)`. Chamar com a trava: o documento
    original não muda."""
    novo = pdfium.PdfDocument.new()
    try:
        novo.import_pages(doc, list(paginas))
        if editar:
            editar(novo)
        buf = io.BytesIO()
        novo.save(buf)
        return buf.getvalue()
    finally:
        novo.close()


def _alvos_ocultos(doc, i, origem, ocultos):
    """Índices, na página `i`, dos objetos de texto dos itens ocultos, e os itens que não saem pela posição: sem objeto
    de texto que coincida, ou com um dentro de uma forma (Form XObject). A PDFium não regrava o conteúdo da forma, e a
    mesma forma pode estar desenhada também num lugar visível. `origem` é a da coleta (`_origem_visivel`).

    Os objetos de texto são coletados numa vez com a trava; a comparação roda fora dela. Cada item só é comparado com
    os objetos cujo centro cai na caixa dele (quem cobre metade de um objeto cobre o centro dele), achados numa grade.
    Acima de `OCULTOS_COMPARACOES_MAX`, nenhum item sai pela posição."""
    with PDFIUM:
        textos = _objetos_de_texto(doc, i)
    l0, b0 = origem
    grade = defaultdict(list)
    for o in textos:
        l, b, r, t = o[1]
        cx, cy = (l + max(r, l + 0.01)) / 2, (b + max(t, b + 0.01)) / 2
        if math.isfinite(cx) and math.isfinite(cy):
            grade[int(cx // CELULA), int(cy // CELULA)].append(o)
    alvos, sobrou, custo = set(), [], 0
    for x in ocultos:
        l, b, r, t = _caixa_do_item(x, l0, b0)
        n = ((r - l) / CELULA + 2) * ((t - b) / CELULA + 2)  # células na caixa; inf ou nan num item hostil
        if n <= len(grade):
            celulas = [(cx, cy) for cx in range(int(l // CELULA), int(r // CELULA) + 1)
                       for cy in range(int(b // CELULA), int(t // CELULA) + 1)]  # fmt: skip
        else:  # caixa maior que a grade: percorre as células ocupadas
            celulas = [k for k in grade if k[0] * CELULA <= r and (k[0] + 1) * CELULA >= l
                       and k[1] * CELULA <= t and (k[1] + 1) * CELULA >= b]  # fmt: skip
        perto = [grade[cel] for cel in celulas if cel in grade]
        custo += (len(celulas) if n <= len(grade) else len(grade)) + sum(map(len, perto))
        if custo > OCULTOS_COMPARACOES_MAX:
            return set(), list(ocultos)
        achou = [o for objs in perto for o in objs if _coincide(o, x, l0, b0)]
        if achou and all(k is not None for k, *_ in achou):
            alvos |= {k for k, *_ in achou}
        else:
            sobrou.append(x)
    return alvos, sobrou


def _sem_ocultos(doc, i, alvos, n):
    """Markdown (pdf_inspector) e texto (PDFium) da página `i` tirados de uma cópia dela sem os objetos de texto
    `alvos` (índices na página de `n` objetos), ou None se a cópia não tem os mesmos objetos. O documento original não
    muda. O oculto sai por posição, na origem: um texto visível igual a ele fica inteiro.

    A cópia, a remoção dos objetos (no máximo os `n` da página, abaixo de OBJETOS_MAX), a geração do conteúdo, a
    gravação e o texto pela PDFium pegam a trava; o pdf_inspector lê os bytes da cópia depois, fora dela."""
    import pdf_inspector

    texto = []

    def editar(novo):
        page = novo[0]
        if c.FPDFPage_CountObjects(page.raw) != n:
            return
        for raw in [c.FPDFPage_GetObject(page.raw, k) for k in sorted(alvos)]:  # antes: remover muda os índices
            if c.FPDFPage_RemoveObject(page.raw, raw):
                c.FPDFPageObj_Destroy(raw)
        page.gen_content()
        texto.append(texto_pdfium(page))

    with PDFIUM:
        dados = _copia(doc, [i], editar)
    if not texto:
        return None
    res = pdf_inspector.extract_pages_markdown_bytes(dados)
    return (res.pages[0].markdown if res.pages else ""), texto[0]


def pagina_visivel(doc, i):
    """A página `i` no referencial em que a análise trabalha (chamar com a trava). No documento aberto, nunca no
    arquivo (e o que muda aqui vale para as próximas cargas da página enquanto ele estiver aberto):
    - a CropBox que não sobrepõe a MediaBox dá caixa vazia; aí vale a MediaBox, herdada ou não, como no pdf_inspector
      (a decisão é pela caixa da PDFium, que normaliza e herda do /Pages, e não pelas caixas gravadas na página);
    - a rotação de exibição (/Rotate) é desligada: os objetos da PDFium e as posições do pdf_inspector vêm sem ela, e
      a renderização e o tamanho passam a vir também. A rotação fica em `rotacao_exibida`, para pôr de pé o recorte
      que vai para a IA (`de_pe`)."""
    page = doc[i]
    l, b, r, t = page.get_bbox()
    if not (l < r and b < t):
        page.set_cropbox(-_SEM_LIMITE, -_SEM_LIMITE, _SEM_LIMITE, _SEM_LIMITE)  # a interseção com ela é a MediaBox
    # a rotação original, guardada no documento na primeira carga: desligada, ela não volta na carga seguinte
    originais = doc.__dict__.setdefault("lince_rotacoes", {})
    page.rotacao_exibida = originais.setdefault(i, page.get_rotation())
    if page.get_rotation():
        page.set_rotation(0)
    return page


_SEM_LIMITE = 1e7  # pontos: maior que qualquer MediaBox (o PDF limita a 14.400 por lado)


def _caixa_da_faixa(frac, W, H, rotacao):
    """A faixa horizontal (de cima para baixo, frações f0 a f1) da página como é exibida, no referencial sem rotação."""
    f0, f1 = frac
    return {
        0: [0, H * (1 - f1), W, H * (1 - f0)],
        90: [W * f0, 0, W * f1, H],
        180: [0, H * f0, W, H * f1],
        270: [W * (1 - f1), 0, W * (1 - f0), H],
    }[rotacao % 360]


def de_pe(img, rotacao):
    """O recorte (no referencial sem rotação) girado como a página é exibida: /Rotate é no sentido horário."""
    return img.rotate(-rotacao, expand=True) if rotacao else img


def _origem_visivel(page):
    """Canto inferior esquerdo da caixa visível, a origem das posições do pdf_inspector e da página renderizada. Chamar
    depois de `pagina_visivel`. Vem da PDFium (`get_bbox`), que normaliza a caixa e a herda do nó /Pages, como na
    renderização: as caixas gravadas na página, lidas cruas, não trazem a herança."""
    l, b, _r, _t = page.get_bbox()
    return l, b


def _objetos_de_texto(doc, i):
    """(índice na página ou None dentro de uma forma, caixa na página, modo de pintura, cor de preenchimento RGBA ou
    None) de cada objeto de texto da página `i`, inclusive os de dentro das formas. Chamar com a trava; a página é
    fechada aqui, e a lista não depende mais da PDFium. A coleta já conferiu o teto de objetos da página."""

    def dados(raw, k, caixa):
        rgba = [ctypes.c_uint() for _ in range(4)]
        cor = tuple(v.value for v in rgba) if c.FPDFPageObj_GetFillColor(raw, *rgba) else None
        return k, caixa, c.FPDFTextObj_GetTextRenderMode(raw), cor

    def walk(raws, m):
        for raw in raws:
            tipo = c.FPDFPageObj_GetType(raw)
            if tipo == c.FPDF_PAGEOBJ_TEXT:
                yield dados(raw, None, _transform(_bounds(raw), m))
            elif tipo == c.FPDF_PAGEOBJ_FORM:
                yield from walk(_filhos(raw), _compose(_matrix(raw), m))

    def todos(page):
        for k in range(c.FPDFPage_CountObjects(page.raw)):
            raw = c.FPDFPage_GetObject(page.raw, k)
            tipo = c.FPDFPageObj_GetType(raw)
            if tipo == c.FPDF_PAGEOBJ_TEXT:
                yield dados(raw, k, _bounds(raw))
            elif tipo == c.FPDF_PAGEOBJ_FORM:
                yield from walk(_filhos(raw), _matrix(raw))

    page = pagina_visivel(doc, i)
    try:
        return list(todos(page))
    finally:
        page.close()


def _filhos(forma):
    return [c.FPDFFormObj_GetObject(forma, k) for k in range(c.FPDFFormObj_CountObjects(forma))]


def _caixa_do_item(x, l0, b0):
    """Caixa do item do pdf_inspector na página, com folga para a diferença entre as medidas dele e as da PDFium."""
    folga = 1 + 0.25 * x.height
    return l0 + x.x - folga, b0 + x.y - folga, l0 + x.x + x.width + folga, b0 + x.y + x.height + folga


def _coincide(obj, x, l0, b0):
    """O objeto de texto (de `_objetos_de_texto`) é parte do item: cai quase todo na caixa dele e não tem outra cor nem
    outro modo de pintura (um texto visível desenhado no mesmo lugar fica)."""
    _k, (l, b, r, t), modo, cor = obj
    if _sobrepoe([l, b, max(r, l + 0.01), max(t, b + 0.01)], _caixa_do_item(x, l0, b0)) < 0.5:
        return False
    if (modo == 3) != (x.render_mode == 3):
        return False
    if x.fill_color and cor is not None:
        return sum(abs(a - v) for a, v in zip(x.fill_color, cor, strict=False)) < 150
    return True


def _duas_colunas(md, itens, largura):
    """Desfaz linhas unidas pelo extrator só quando cada lado tem título e texto independentes.
    Confere cada bloco contra os dois itens: Markdown mais rico, tags de estrutura, tabelas e
    conteúdo sem correspondência geométrica mantêm a ordem estabelecida pelo extrator."""
    if not 6 <= len(itens) <= 1000 or len(itens) % 2:
        return md
    if any(x.mcid is not None or x.rotation or x.render_mode != 0 for x in itens):
        return md
    esquerda = sorted((x for x in itens if x.x + x.width <= largura * 0.48), key=lambda x: -x.y)
    direita = sorted((x for x in itens if x.x >= largura * 0.52), key=lambda x: -x.y)
    if not (len(esquerda) == len(direita) == len(itens) // 2):
        return md
    for coluna in (esquerda, direita):
        titulo, *corpo = coluna
        if not titulo.is_bold or not all(titulo.font_size >= x.font_size * 1.15 for x in corpo):
            return md
        if any(not x.text.strip() or not any(c.isalpha() for c in x.text) for x in coluna):
            return md
    linhas = []
    for a, b in zip(esquerda, direita, strict=True):
        if abs(a.y - b.y) > min(a.height, b.height) / 4:
            return md
        linhas.append(f"{a.text.strip()} {b.text.strip()}")
    blocos = md.strip().split("\n\n")
    plano = " ".join(re.sub(r"^#{1,6} ", "", bloco) for bloco in blocos)
    negrito = plano.startswith(f"**{linhas[0]}**")
    if negrito:
        plano = plano.replace(f"**{linhas[0]}**", linhas[0], 1)
    if plano != " ".join(linhas):
        return md
    prefixo = re.match(r"^(?:#{1,6} )?", blocos[0])[0]
    saida = []
    for titulo, *corpo in (esquerda, direita):
        nome = titulo.text.strip()
        saida.append(f"**{nome}**" if negrito else prefixo + nome)
        saida.extend(x.text.strip() for x in corpo)
    return "\n\n".join(saida)


MARCA_DAGUA_CORPO_MIN = 24  # pontos: texto inclinado deste tamanho para cima atravessa a página, não é rótulo de eixo
BORDA = 0.1  # fração da altura da página, em cima e embaixo, em que ficam o cabeçalho e o rodapé corridos


def _sem_marca_dagua(md, itens):
    """Tira do texto a marca d'água (texto grande em diagonal, como "MINUTA" ou "CONFIDENCIAL") e a devolve para os
    metadados: o extrator a entrega como um título no meio do corpo. Só sai o bloco que é exatamente a marca."""
    marcas = []
    for x in itens:
        texto = x.text.strip()
        if not (x.rotation and 15 <= abs(x.rotation) % 90 <= 75 and x.font_size >= MARCA_DAGUA_CORPO_MIN):
            continue
        if not 0 < len(texto) <= 40:
            continue
        blocos = md.split("\n\n")
        iguais = [k for k, b in enumerate(blocos) if re.sub(r"^#{1,6}[ \t]+|\*\*", "", b.strip()) == texto]
        if len(iguais) == 1:
            del blocos[iguais[0]]
            md = "\n\n".join(blocos)
            marcas.append(texto)
    return md, marcas


DOBRADO_X = 0.3  # deslocamento, em fração do corpo da letra, da segunda cópia do mesmo rótulo (sombra, negrito falso)
DOBRADO_Y = 0.15
# caracteres varridos para juntar as cópias: uma varredura do texto da página por rótulo dobrado. Uma página de
# gráficos da EIA tem perto de 100 rótulos dobrados e 10 mil caracteres (1 milhão); a hostil, com milhares de rótulos
# e um texto longo, levaria minutos
DOBRADO_TRABALHO_MAX = 20_000_000


def _sem_texto_dobrado(md, itens, avisos=None):
    """O rótulo desenhado duas vezes quase no mesmo lugar (a sombra ou o negrito falso de um gráfico exportado) sai
    uma vez só: o extrator emenda as duas cópias ("1.251.25", "dieselmonthly retail diesel"), e o número emendado
    vai errado para o texto e para a leitura do gráfico. Só junta no texto as cópias que os itens provam, uma
    emenda por cópia, e só quando o texto não tem mais emendas do que as cópias provadas (um "2020" da prosa, ao lado
    do "20" dobrado do gráfico, deixa tudo como está). Pode ter menos: a cópia que o extrator não pôs ao lado da outra
    não vira emenda. Acima de DOBRADO_TRABALHO_MAX as cópias ficam no texto, e `avisos` recebe o motivo."""
    por_texto = defaultdict(list)
    for x in itens:
        if (texto := x.text.strip()) and not x.text.startswith("[Image:"):
            por_texto[texto].append(x)
    copias, dobras = set(), Counter()
    for texto, grupo in por_texto.items():
        grupo.sort(key=lambda x: x.x)
        for k, a in enumerate(grupo):
            if id(a) in copias:
                continue
            for b in grupo[k + 1 :]:
                _tique()
                tamanho = max(a.font_size, b.font_size, 1)
                if b.x - a.x > DOBRADO_X * tamanho:
                    break
                if (
                    id(b) not in copias
                    and abs(a.x - b.x) <= DOBRADO_X * tamanho
                    and abs(a.y - b.y) <= DOBRADO_Y * tamanho
                ):
                    copias.add(id(b))
                    dobras[texto] += 1
    if not copias:
        return md, itens
    if len(dobras) * len(md) > DOBRADO_TRABALHO_MAX:  # o texto fica com as cópias emendadas, mas nada some dele
        if avisos is not None:
            avisos.append("rótulos dobrados demais: as cópias ficaram emendadas no texto")
        return md, [x for x in itens if id(x) not in copias]
    for texto, n in dobras.items():
        _tique()
        if texto + texto not in md and f"{texto} {texto}" not in md:
            continue
        t = re.escape(texto)
        # a dupla começa ou termina numa fronteira; do outro lado, o extrator pode ter emendado o vizinho
        padrao = rf"(?<![^\s*]){t} ?{t}(?![^\s*])" if len(texto) < 2 else rf"(?<![^\s*]){t} ?{t}|{t} ?{t}(?![^\s*])"
        if len(re.findall(padrao, md)) <= n:
            md = re.sub(padrao, lambda m, texto=texto: texto, md)
    return md, [x for x in itens if id(x) not in copias]


def _rotulo_vertical(md, itens, avisos=None):
    """O rótulo grande escrito na vertical, na margem da capa ("NASA facts"), sai do meio da prosa, onde o extrator o
    pôs (um título entre dois parágrafos, uma palavra emendada no fim de um), e vai inteiro num bloco no fim da
    página. Só sai o pedaço achado uma vez, como bloco inteiro ou no fim de um bloco. Acima de DOBRADO_TRABALHO_MAX
    os rótulos ficam onde o extrator os pôs, e `avisos` recebe o motivo."""
    pedacos = []
    girados = [
        x
        for x in itens
        if x.rotation
        and abs(abs(x.rotation) % 180 - 90) <= 5
        and x.font_size >= MARCA_DAGUA_CORPO_MIN
        and 0 < len(x.text.strip()) <= 40
    ]
    if len(girados) * len(md) > DOBRADO_TRABALHO_MAX:  # rótulo de capa são um ou dois: milhares é arquivo hostil
        if avisos is not None:
            avisos.append("rótulos verticais demais: ficaram onde o extrator os pôs no texto")
        return md
    for x in girados:
        _tique()
        texto = x.text.strip()
        palavra = re.escape(texto)
        inteiro = re.compile(rf"(?m)^(?:#{{1,6}}[ \t]+)?(?:\*\*)?{palavra}(?:\*\*)?[ \t]*$")
        no_fim = re.compile(rf"(?m)(?<=\S)[ \t]+(?:\*\*)?{palavra}(?:\*\*)?[ \t]*$")
        for padrao in (inteiro, no_fim):
            if len(padrao.findall(md)) == 1:
                m = padrao.search(md)
                antes, depois = md[: m.start()].rstrip(), md[m.end() :].lstrip()
                # o título posto no meio de uma frase: ela volta a ser um parágrafo só
                emenda = " " if padrao is inteiro and antes[-1:].isalnum() and depois[:1].islower() else "\n\n"
                md = f"{antes}{emenda}{depois}" if antes and depois else antes or depois
                # de baixo para cima no giro de 90°, de cima para baixo no de 270°
                pedacos.append((x.y if x.rotation % 360 < 180 else -x.y, texto))
                break
    if not pedacos:
        return md
    return f"{md}\n\n{' '.join(t for _, t in sorted(pedacos))}"


LINHA_MAX = 400  # caracteres de uma linha do extrator procurados no fim do bloco: a linha mais larga de uma página
# deitada em letra miúda tem uns 250
CAUDA = 4 * LINHA_MAX  # o fim do bloco que se confere: as três linhas da margem, com a marcação do Markdown em volta
# a linha de baixo na mesma letra do parágrafo de cima: a altura dela entre 90% da menor das linhas dele e 125% da maior
# (o subscrito sobe a linha uns 17%); a fonte de um gráfico, a nota em letra menor logo abaixo da prosa não se juntam
ALTURA_MENOR, ALTURA_MAIOR = 0.9, 1.25
# título, citação, tabela, lista, figura, comentário da montagem: não é parágrafo para juntar
_NAO_E_PARAGRAFO = re.compile(r"#|>|\||<!--|!\[|```|[-*+] |\d+[.)] ")


def _paragrafos_partidos(md, linhas):
    """Junta o parágrafo que o extrator partiu no meio: a linha com subscrito fica mais alta, e o vão até ela parece o
    de um parágrafo novo ("… p < 0.001," / "Fig 2D), …"). Dois blocos de texto seguidos viram um quando o primeiro não
    fecha a frase e a última linha dele e a primeira do outro são linhas vizinhas na página: uma logo abaixo da outra,
    sem vão, na mesma letra, e a de baixo na margem do parágrafo de cima (sem o recuo de parágrafo novo). `linhas`: as
    de `linhas_com_posicao`, na ordem do extrator."""
    blocos = md.split("\n\n")
    if len(blocos) < 2 or not linhas:
        return md
    por_texto = {}
    for k, linha in enumerate(linhas):
        por_texto.setdefault(linha[0], []).append(k)

    def simples(bloco):  # o texto como o da linha do extrator: sem a marcação de sub e sobrescrito
        return normalizar(re.sub(r"</?su[bp]>", "", bloco))

    def fim(texto):  # a última linha do texto: a mais longa que o termina, se só uma tem esse texto
        for n in range(min(len(texto), LINHA_MAX), 0, -1):
            if achadas := por_texto.get(texto[-n:]):
                return achadas[0] if len(achadas) == 1 else None
        return None

    def prosa(linha):  # tem palavra minúscula fora do negrito: não é rótulo de gráfico, número de eixo nem título
        return re.search(r"(?<!\w)[a-zà-ÿ]{3,}(?!\w)", re.sub(r"\*\*.*?\*\*", "", linha))

    # por bloco da saída: o texto e se ele pode continuar (o começo dele não é título, lista, tabela…); só o fim do
    # bloco é conferido, para a cadeia de junções não reler o bloco que cresce
    saida = [[blocos[0], not _NAO_E_PARAGRAFO.match(blocos[0].lstrip())]]
    for bloco in blocos[1:]:
        _tique()
        anterior, pode = saida[-1]
        cauda = anterior[-CAUDA:]
        texto = simples(cauda)
        k = fim(texto) if pode and texto and bloco.strip() else None
        ultima = cauda.rstrip().rsplit("\n", 1)[-1].lstrip()
        primeira = bloco.lstrip().split("\n", 1)[0]
        if (
            k is not None
            and k + 1 < len(linhas)
            and not _NAO_E_PARAGRAFO.match(ultima)
            and not _NAO_E_PARAGRAFO.match(primeira)
            and not primeira.startswith("**")  # o título em negrito, a legenda seguinte
            and prosa(ultima)
            and prosa(primeira)
            and not re.search(r"[.!?:;][*_)\]\"”’]*\s*$", cauda)
            and simples(bloco).startswith(linhas[k + 1][0])
        ):
            _, l, b, _, t = linhas[k]
            _, l2, b2, _, t2 = linhas[k + 1]
            # a margem e a altura da letra do parágrafo de cima: as das linhas que terminam o texto dele (a última
            # pode ser um pedaço, depois do itálico)
            margem, alturas = l, [t - b]
            for linha in reversed(linhas[max(0, k - 2) : k + 1]):
                if not linha[0] or not texto.endswith(linha[0]):
                    break
                texto = texto[: -len(linha[0])]
                margem = min(margem, linha[1])
                alturas.append(linha[4] - linha[2])
            if (
                t2 < t
                and b - t2 <= 0.5 * min(t - b, t2 - b2)
                and abs(l2 - margem) <= 2
                and ALTURA_MENOR * min(alturas) <= t2 - b2 <= ALTURA_MAIOR * max(alturas)
            ):
                saida[-1][0] = f"{anterior}\n{bloco}"
                continue
        saida.append([bloco, not _NAO_E_PARAGRAFO.match(bloco.lstrip())])
    return "\n\n".join(b for b, _ in saida)


def _bordas_soltas(md, itens, H):
    """Separa do parágrafo a linha de cabeçalho ou rodapé que o extrator colou nele ("…pro rata die. Empresa · Página
    1 de 3"): a linha mais alta e a mais baixa da página, quando estão na faixa da borda, viram blocos próprios, e a
    conferência de cabeçalho corrido entre as páginas decide depois se saem do corpo."""
    textos = [x for x in itens if x.text.strip() and not x.text.startswith("[Image:") and not x.rotation]
    if len(textos) < 4:
        return md
    for extremo, na_borda in ((min, lambda y: y < BORDA * H), (max, lambda y: y > (1 - BORDA) * H)):
        y = extremo(x.y for x in textos)
        if not na_borda(y):
            continue
        linha = sorted((x for x in textos if abs(x.y - y) <= 2), key=lambda x: x.x)
        # o cabeçalho e o rodapé ficam afastados do corpo; a última linha de um texto de espaçamento regular é corpo
        outras = [abs(x.y - y) for x in textos if abs(x.y - y) > 2]
        if not outras or min(outras) < 2.5 * max(x.height for x in linha):
            continue
        s = " ".join(" ".join(x.text.split()) for x in linha)
        if not 4 <= len(s) <= 80:
            continue
        blocos = md.split("\n\n")
        if any(re.sub(r"^#{1,6}[ \t]+|\*\*", "", b.strip()) == s for b in blocos):
            continue  # a linha da borda já é um bloco próprio (o título da página, por exemplo)
        for k, b in enumerate(blocos):
            if b.lstrip().startswith(("|", "#", "{{")):
                continue
            if b.rstrip().endswith((" " + s, "\n" + s)) and b.count(s) == 1:
                blocos[k : k + 1] = [b.rstrip()[: -len(s)].rstrip(), s]
                break
            if b.startswith((s + " ", s + "\n")) and b.count(s) == 1:
                blocos[k : k + 1] = [s, b[len(s) :].lstrip()]
                break
        md = "\n\n".join(blocos)
    return md


def _rodape_no_fim(md, itens, H):
    """A linha da borda de baixo da página vem no fim do texto dela. O extrator lê o canto esquerdo do rodapé com a
    coluna da esquerda, e a nota do rodapé ("1) IPCA médio dos trimestres.", na PNAD) caía no meio do texto da coluna
    da direita. Cada pedaço da linha que é um bloco próprio vai para o fim, na ordem da linha."""
    textos = [x for x in itens if x.text.strip() and not x.text.startswith("[Image:") and not x.rotation]
    if len(textos) < 4:
        return md
    y = min(x.y for x in textos)
    if y >= BORDA * H:
        return md
    linha = sorted((x for x in textos if abs(x.y - y) <= 2), key=lambda x: x.x)
    outras = [x.y - y for x in textos if x.y - y > 2]
    if not outras or min(outras) < 2.5 * max(x.height for x in linha):
        return md  # a última linha de um texto de espaçamento regular é corpo
    blocos = md.split("\n\n")
    texto = [re.sub(r"^#{1,6}[ \t]+|\*\*", "", b.strip()) for b in blocos]
    fim = []
    for pedaco in (" ".join(x.text.split()) for x in linha):
        if sum(" ".join(x.text.split()) == pedaco for x in textos) > 1:
            continue  # o mesmo texto em outro lugar da página (o título no topo igual ao rodapé): o bloco pode ser ele
        achados = [k for k, b in enumerate(texto) if b == pedaco and k not in fim]
        if len(achados) == 1:
            fim.append(achados[0])
    if not fim or fim == list(range(len(blocos) - len(fim), len(blocos))):
        return md
    return "\n\n".join([b for k, b in enumerate(blocos) if k not in fim] + [blocos[k] for k in fim])


def _texto_das_celulas(doc, i, caixas):
    # O item do extrator às vezes abrange vários meses. Lê os caracteres entre os filetes do cabeçalho.
    with PDFIUM:
        pagina = pagina_visivel(doc, i)
        try:
            x, y, _, _ = pagina.get_bbox()
            texto = pagina.get_textpage()
            return [" ".join(texto.get_text_bounded(l + x, b + y, r + x, t + y).split()) for l, b, r, t in caixas]
        except pdfium.PdfiumError:
            return []
        finally:
            pagina.close()


PROSA_PALAVRAS_MIN = 8  # palavras minúsculas de três letras ou mais: o parágrafo, não a linha de uma fórmula


def _estatistica_na_prosa(bloco):
    """O parágrafo que relata estatística ("F<sub>1,107</sub> = 401.9, p < 0.001", "r² ≥ 0.8"): os subscritos e os
    sinais têm a densidade de uma fórmula, mas cada sinal liga um nome a um número, e o texto nativo já está certo. A
    fórmula escrita como texto tem um sinal seguido de letra, de parêntese ou de outro sinal ("x = a + b"), de um
    número que uma letra, um parêntese ou uma barra continuam ("y = 2x", "x = 1/2"), ou um somatório, uma integral,
    uma raiz. O número pode vir sem o zero ("p = .042")."""
    texto = re.sub(r"</?su[bp]>|[*_]", "", bloco)
    if len(re.findall(r"(?<!\w)[a-zà-ÿ]{3,}(?!\w)", texto)) < PROSA_PALAVRAS_MIN or re.search(r"[÷Σ∑√∫∞^]", texto):
        return False
    return all(
        re.match(r"\s*[-−–]?\s*\.?\d[\d.,]*+(?![\w(/])", texto[m.end() :]) for m in re.finditer(r"[=×±≤≥≈]", texto)
    )


def _pagina(doc, i, col, md, eh_ocr, itens_pg, pasta, tarefas, cache, seguranca, pendentes):
    """Roteamento de uma página: texto, regiões visuais, tabela duvidosa, fórmula e texto oculto, sobre a coleta dela
    (`_coleta`). Roda sem a trava: a análise em Python, por mais que custe numa página hostil, não faz outro PDF
    esperar. Só a cópia sem o texto oculto pega a trava, nas vezes dela (`_alvos_ocultos` e `_sem_ocultos`). Devolve a
    página e, se ela vai para a IA, a escala da renderização e a função que faz os recortes, os arquivos e as tarefas
    dela com a imagem renderizada: quem chama renderiza com a trava e recorta sem ela, antes da próxima página."""
    W, H, objs, rotacao = col["W"], col["H"], col["objs"], col["rotacao"]
    # Imagens vizinhas viram um grupo: texto fatiado em imagens ("Version 8 –
    # March 2025" da capa da Falcon são 6 fatias) e logotipo pequeno contam.
    indices_imgs = [
        k for k, (tipo, bx) in enumerate(objs) if tipo == c.FPDF_PAGEOBJ_IMAGE and bx[0] < bx[2] and bx[1] < bx[3]
    ]
    imgs = [list(objs[k][1]) for k in indices_imgs]
    itens_txt = [x for x in itens_pg if not x.text.startswith("[Image:")]
    ocultos = texto_oculto_pdf(col["fundo"], itens_txt, imgs, W, H, tique=_tique)
    alt = col["texto"] if eh_ocr else ""
    vistos = re.sub(r"\s+", " ", " ".join(x.text for x in itens_pg)).lower()
    sobrou = []
    if ocultos:
        alvos, sobrou = _alvos_ocultos(doc, i, col["origem"], [x for _, x in ocultos])
        if alvos and (limpo := _sem_ocultos(doc, i, alvos, col["n"])):
            md, alt_limpo = limpo
            alt = alt_limpo if eh_ocr else ""
        elif alvos:  # a cópia não tem os mesmos objetos: nenhum item sai
            sobrou = [x for _, x in ocultos]
        ids = {id(x) for _, x in ocultos}
        itens_pg = [x for x in itens_pg if id(x) not in ids]
    origem_texto = "pdf-inspector"
    if eh_ocr and len(alt.strip()) > 200 and lixo(alt) < 0.02:
        md, origem_texto = alt, "pdfium"  # p.ex. a p.4 do manual da Falcon
    avisos = []  # o que um teto deixou como o extrator entregou: vira pendência da página
    if not eh_ocr:
        md, itens_pg = _sem_texto_dobrado(md, itens_pg, avisos)
    # onde está cada linha do texto nativo, para a caixa dos blocos (estrutura.blocos); a camada de OCR e o texto que
    # veio da PDFium não têm a posição das linhas do texto que ficou no Markdown
    posicionadas, sem_posicao = [], ""
    if not eh_ocr and origem_texto == "pdf-inspector":
        posicionadas, sem_posicao = linhas_com_posicao(itens_pg)
    campos, campos_visuais, erro_campos, posicoes_campos = col["formulario"]
    if campos and not rotacao:
        campos = com_rotulos(campos, posicoes_campos, itens_pg, W)
    if erro_campos:
        pendentes.append(f"página {i + 1}: {erro_campos}")
    if not (eh_ocr or rotacao or ocultos or campos) and all(tipo == c.FPDF_PAGEOBJ_TEXT for tipo, _ in objs):
        md = _duas_colunas(md, itens_pg, W)
    md, marcas_dagua = _sem_marca_dagua(md, itens_pg)
    if not (eh_ocr or rotacao):
        md = _rotulo_vertical(md, itens_pg, avisos)
    pendentes += [f"página {i + 1}: {aviso}" for aviso in avisos]
    if not (eh_ocr or rotacao or campos):
        filetes_verticais = [
            bx for tipo, bx in objs if tipo == c.FPDF_PAGEOBJ_PATH and bx[2] - bx[0] <= 2.5 < bx[3] - bx[1]
        ]
        fundidas = colunas_fundidas(md, itens_pg, W, filetes_verticais)
        if fundidas or colunas_confundidas(limpar_tabelas(md)[1]):
            # o corte XY (mais de duas colunas) com a prova de linhas de colunas emendadas no texto, ou com a "tabela"
            # de prosa numa página sem traço vertical: com grade, a tabela de prosa é tabela de verdade
            refeito = refazer_colunas(md, itens_pg, W, _tique)
            if refeito is None and (fundidas or not filetes_verticais):
                refeito = refazer_em_colunas(md, itens_pg, W, _tique)
            if refeito:
                md = refeito
    md = _rodape_no_fim(_bordas_soltas(md, itens_pg, H), itens_pg, H)
    if posicionadas:
        md = _paragrafos_partidos(md, posicionadas)
    dens = densidade_matematica(md)
    nativo = desifenizar(md)
    md, tabelas = limpar_tabelas(nativo)
    caixas_de_grade = []
    if tabelas and not (rotacao or sobrou or eh_ocr):
        tracos = [bx for tipo, bx in objs if tipo == c.FPDF_PAGEOBJ_PATH]
        filetes = [bx for bx in tracos if bx[2] - bx[0] <= 2 < bx[3] - bx[1]]
        caixas_de_grade = aplicar_grades(tabelas, tracos, itens_pg, _tique)
        if not ocultos:
            marcas = [bx for tipo, bx in objs if tipo in (c.FPDF_PAGEOBJ_PATH, c.FPDF_PAGEOBJ_IMAGE)]
            md = conferir_tabelas(md, tabelas, itens_pg, filetes, _tique, marcas)
        ler_celulas = (lambda caixas: _texto_das_celulas(doc, i, caixas)) if not ocultos else lambda caixas: []
        md = conferir_blocos(md, tabelas, itens_pg, filetes, tracos, W, H, _tique, ler_celulas)
    # só tabela nativa CONFIÁVEL anula um desenho; tabela duvidosa pode ser rótulo de gráfico
    palavras_tabela = set().union(*[tb["palavras"] for tb in tabelas if not tb["complexa"]]) if tabelas else set()
    tabela_de = {}
    # regiões: raster + vetor
    regioes = []
    grupos = []
    cobrem, aparece = col["cobrem"], col["aparece"]

    def separadas(a, b):
        # a foto que cobre só o canto de outra, desenhada antes, é outra figura (o mapa regional do NPS)
        return any((i, k) in cobrem or (k, i) in cobrem for i in a for k in b)

    for k_img, bx in zip(indices_imgs, imgs, strict=True):
        _tique()
        membros = {k_img}
        mudou = True
        while mudou:
            mudou = False
            for g, outros in grupos:
                if not (bx[2] + 8 < g[0] or g[2] + 8 < bx[0] or bx[3] + 2 < g[1] or g[3] + 2 < bx[1]) and not separadas(
                    membros, outros
                ):
                    bx = [min(bx[0], g[0]), min(bx[1], g[1]), max(bx[2], g[2]), max(bx[3], g[3])]
                    membros |= outros
                    grupos.remove((g, outros))
                    mudou = True
                    break
        grupos.append((bx, membros))
    fotos_da_regiao = {}  # id da caixa da região -> índices, em objs, das imagens dela
    for (l, b, r, t), membros in sorted(grupos, key=lambda g: -g[0][3]):
        linha_de_texto = (t - b) >= 8 and (r - l) / max(t - b, 1) >= 4
        if (r - l) * (t - b) / (W * H) >= FIGURA_MIN or linha_de_texto:
            # Uma ilustração de fundo quase da largura da folha pode começar no meio
            # de uma coluna digital. Inclui as linhas realmente atravessadas por sua borda.
            if W > 2 * H and r - l >= 0.8 * W and t - b >= 0.9 * H:
                cruzam = [
                    x
                    for x in itens_txt
                    if x.width > 0 and b <= x.y <= t and (x.x < l < x.x + x.width or x.x < r < x.x + x.width)
                ]
                if cruzam:
                    l = min(l, min(x.x for x in cruzam))
                    r = max(r, max(x.x + x.width for x in cruzam))
            if not (eh_ocr or rotacao):
                (l, b, r, t), aviso = _faixa_da_ilustracao([l, b, r, t], objs, itens_pg, W, H, col["fundo"])
                if aviso:
                    pendentes.append(f"página {i + 1}: {aviso}")
            regioes.append(("imagem", caixa := [l, b, r, t]))
            fotos_da_regiao[id(caixa)] = membros
    registro = [(m, x.text) for m, x in ocultos]
    # Texto que o extrator descartou (ex.: modo de renderização invisível) mas a camada de texto tem:
    # não vai para o corpo, mas é sinal de ataque quando a página não é um scan.
    if not imgs:
        linhas = col["texto"].splitlines()
        for ln in linhas:
            ln = re.sub(r"\s+", " ", ln).strip()
            if len(ln) >= 20 and ln.lower() not in vistos and ln.lower()[:20] not in vistos:
                registro.append(("não renderizado (invisível)", ln))
    if registro:
        # Item oculto que não saiu da cópia (sem objeto de texto, dentro de forma, acima do teto), ou texto não
        # renderizado que o extrator pôs no corpo: o corpo pode ter o oculto, e quem chama precisa saber.
        corpo = re.sub(r"\s+", " ", md).lower()
        ficou = sobrou or any(m == "não renderizado (invisível)" and t.lower() in corpo for m, t in registro)
        alerta = f"texto oculto que pode ter ficado no corpo: página {i + 1}" if ficou else None
        seguranca.append(
            {
                "pagina": i + 1,
                "tecnicas": sorted({m for m, _ in registro}),
                "texto": " ".join(t for _, t in registro)[:500],
            }
            | ({"alerta": alerta} if ficou else {})
        )
        if ficou:
            pendentes.append(alerta)
    # Tabela nativa duvidosa: recorte da tabela vai para a IA (com o nativo como âncora).
    itens_conferidos = set()
    for tb in tabelas:
        if cx := tb.get("caixa"):
            _tique()
            l, b, r, t = cx
            itens_conferidos.update(
                id(x) for x in itens_pg if l <= x.x + x.width / 2 <= r and b <= x.y + x.height / 2 <= t
            )
    for k, tb in enumerate(tabelas):
        _tique()
        if not tb["complexa"]:
            continue
        if caixa := tb.get("caixa"):
            tabela_de[id(caixa)] = k
            regioes.append(("tabela", caixa))
            continue
        dentro = [
            x
            for x in itens_pg
            if not x.text.startswith("[Image:")
            and id(x) not in itens_conferidos
            and set(re.findall(r"\w+", x.text.lower()))
            and set(re.findall(r"\w+", x.text.lower())) <= tb["palavras"]
        ]
        if len(dentro) >= 4 and (caixa := caixa_do_bloco_principal(dentro)):
            tabela_de[id(caixa)] = k
            regioes.append(("tabela", caixa))
    papeis = col.get("papeis", {})
    imagens = [g for tp, g in regioes if tp == "imagem"]
    recortes_exatos, vista_inteira, fotos_do_painel = set(), set(), {}
    panorama = paineis_panorama(objs, W, H, itens_pg, papeis, imagens, _tique)
    if not panorama:
        caminhos_visiveis = col.get("caminhos_visiveis")
        objetos_figuras = (
            [(tp, caminhos_visiveis.get(k, g)) for k, (tp, g) in enumerate(objs)] if caminhos_visiveis else objs
        )
        figuras = regioes_vetoriais(objetos_figuras, W, H, itens_pg, papeis, col["fundo"], caixas_de_grade)
        if faixa := faixa_ilustrada(objs, W, H, itens_pg, papeis, imagens):
            base, corpo = faixa
            if len(figuras) == 1 and _sobrepoe(corpo, figuras[0][0]) >= 0.9:
                panorama = base, [corpo]
    if panorama:
        imagem, paineis = panorama
        recortes_exatos = {id(imagem), *(id(g) for g in paineis)}
        regioes = [(tp, imagem if tp == "imagem" else g) for tp, g in regioes]
        figuras = [(g, g, True) for g in paineis]
    fotos = [rr for tp, rr in regioes if tp == "imagem"]
    for g, _, _ in figuras if not panorama else ():
        grandes = [f for f in fotos if _sobrepoe(g, f) > 0.5]
        if grandes and sum(_area(f) for f in grandes) < ENCOBERTA_MAX * _area(g):
            # O desenho de página inteira em volta de um mapa sai (a foto já é lida), mas o que fica fora dela (os
            # mapas de detalhe, a legenda) é figura própria, um recorte por painel.
            vistas = _fora_das_fotos(objetos_figuras, papeis, grandes, W, H, itens_pg, col["fundo"], caixas_de_grade)
            vistas = _fotos_com_o_desenho(fotos, vistas, objetos_figuras, itens_pg, W, H)
            vista_inteira.update(id(d) for d, incerta in vistas if incerta)
            figuras = [*figuras, *((d, d, False) for d, _ in vistas)]
            # a foto pequena dentro de um painel vai na leitura dele, se o painel ficar como figura
            fotos_do_painel = {id(d): [id(f) for f in fotos if _sobrepoe(f, d) > FOTO_DO_PAINEL_MIN] for d, _ in vistas}
            break
    for g, desenho, figura_identificada in figuras:
        _tique()
        fotos_dentro = fotos_do_painel.get(id(desenho), ())
        if any(_sobrepoe(g, rr) > 0.5 for tp, rr in regioes if tp == "imagem" and id(rr) not in fotos_dentro):
            continue
        if not figura_identificada and parte_de_tabela(g, [rr for tp, rr in regioes if tp == "tabela"]):
            continue
        # Desenho sobre uma tabela duvidosa: conserva os rótulos como texto e deixa o desenho para a IA.
        for tp, rr in list(regioes):
            if tp == "tabela" and not tabelas[tabela_de[id(rr)]].get("confirmada") and _sobrepoe(rr, g) > 0.5:
                regioes.remove((tp, rr))
                tabela = tabelas[tabela_de[id(rr)]]
                tabela["md"] = texto_de_rotulos(tabela)
                tabela["complexa"] = False
                tabela["rotulos"] = True
        # Tabela desenhada já sai como tabela no nativo: não é figura.
        dentro = re.findall(
            r"\w+", " ".join(x.text for x in itens_pg if g[0] <= x.x <= g[2] and g[1] <= x.y <= g[3]).lower()
        )
        if not figura_identificada and dentro and sum(w in palavras_tabela for w in dentro) / len(dentro) > 0.6:
            continue
        if fotos_dentro:
            regioes = [(tp, rr) for tp, rr in regioes if id(rr) not in fotos_dentro]
        regioes.append(("desenho", desenho))
    # Quando a tabela nativa contém rótulos do gráfico, só a estrutura tabular sai do texto.
    for k, tb in enumerate(tabelas):
        _tique()
        if tb.get("confirmada") or tb.get("rotulos"):
            continue
        caixas = [g for tp, g in regioes if tp in ("desenho", "imagem")]
        itens_tb = [
            x
            for x in itens_pg
            if set(re.findall(r"\w+", x.text.lower())) and set(re.findall(r"\w+", x.text.lower())) <= tb["palavras"]
        ]
        if (
            caixas
            and itens_tb
            and sum(any(g[0] - 4 <= x.x <= g[2] + 4 and g[1] - 4 <= x.y <= g[3] + 4 for g in caixas) for x in itens_tb)
            / len(itens_tb)
            > 0.7
        ):
            tb["md"] = texto_de_rotulos(tb)
            tb["complexa"] = False
            regioes[:] = [(tp, g) for tp, g in regioes if not (tp == "tabela" and tabela_de.get(id(g)) == k)]
    lixo_nativo = lixo(md) if md.strip() else 0.0
    # fórmulas escritas como texto (sub/sobrescrito, Σ, ×, ÷): o nativo embaralha a notação
    blocos_md = md.split("\n\n")
    formulas = [
        (j, b)
        for j, b in enumerate(blocos_md)
        if len(b) >= 15
        and "|" not in b
        and "=" in b
        and (sum(b.count(ch) for ch in "=×÷Σ∑·±√∫≤≥≈∞^") + 3 * len(re.findall(r"<su[bp]>", b))) / len(b) >= 0.02
        and not _estatistica_na_prosa(b)
    ]
    precisa_pagina = (eh_ocr and origem_texto != "pdfium") or dens >= 4.0 or lixo_nativo > 0.02
    # Fórmula escrita como texto: só o RECORTE do bloco vai para a IA (a página de texto não é retranscrita).
    formula_de, originais_formula = {}, []
    if formulas and not precisa_pagina:
        itens_txt = [x for x in itens_pg if not x.text.startswith("[Image:")]
        localizadas = localizar_formulas((bloco for _, bloco in formulas), itens_txt, W, _tique)
        for j, bloco in formulas:
            _tique()
            if limites := localizadas.get(bloco):
                l, b, r, t = limites
            else:
                # A ordem dos glifos nem sempre corresponde à do extrator (p.ex. em frações).
                # A imagem aproximada continua disponível, com a incerteza registrada.
                limpo = re.sub(r"</?su[bp]>|[*_]", "", bloco)
                dentro = [x for x in itens_txt if x.text.strip() and x.text.strip() in limpo]
                pendentes.append(f"página {i + 1}: localização da fórmula não confirmada")
                if not dentro:
                    continue
                l, b = min(x.x for x in dentro), min(x.y for x in dentro)
                r, t = max(x.x + x.width for x in dentro), max(x.y + x.height for x in dentro)
                # Os pedaços achados podem estar espalhados (um título de outra coluna entrou no bloco): a caixa
                # que os une leva o texto vizinho, cortado. Sem uma caixa só da fórmula, o texto nativo fica.
                na_caixa = [x for x in itens_txt if l <= x.x + x.width / 2 <= r and b <= x.y + x.height / 2 <= t]
                if len(dentro) < 0.7 * len(na_caixa):
                    continue
            margem_formula = 2 if limites else 8
            caixa = [
                max(0, l - margem_formula),
                max(0, b - 8),  # a tipografia pode estender a base de frações e colchetes abaixo dos glifos
                min(W, r + margem_formula),
                min(H, t + margem_formula),
            ]
            if limites:
                recortes_exatos.add(id(caixa))
            indice = None
            if limites:
                indice = len(originais_formula)
                originais_formula.append(bloco)
                blocos_md[j] = f"{{{{FORMULA:{indice}}}}}"
            formula_de[id(caixa)] = (bloco, indice)
            regioes.append(("formula", caixa))
        md = "\n\n".join(blocos_md)
    # Na escala normal, o desenho já contém os mesmos pixels das fotos internas (p.ex. espectrogramas).
    # Em um mapa grande, preserve o detalhe raster separado, pois o provedor pode reduzir o quadro inteiro.
    if not precisa_pagina and not eh_ocr and imgs:
        fator = escala(W, H, 2.0)
        desenhos_legiveis = [
            g for tipo, g in regioes if tipo == "desenho" and (max(g[2] - g[0], g[3] - g[1]) + 12) * fator <= 1568
        ]
        # a imagem quase toda dentro de um desenho é lida com ele: o desenho cresce até contê-la inteira
        maiores = {}
        for tipo, g in regioes:
            if tipo == "imagem" and id(g) not in recortes_exatos:
                for d in desenhos_legiveis:
                    if 0.9 <= _sobrepoe(g, d) < 1 and id(d) not in recortes_exatos:
                        d0 = maiores.get(id(d), d)
                        maior = [min(d0[0], g[0]), min(d0[1], g[1]), max(d0[2], g[2]), max(d0[3], g[3])]
                        # só cresce se continuar legível na escala do recorte; senão a imagem segue com a tarefa dela
                        if (max(maior[2] - maior[0], maior[3] - maior[1]) + 12) * fator <= 1568:
                            maiores[id(d)] = maior
        regioes = [(tipo, maiores.get(id(g), g) if tipo == "desenho" else g) for tipo, g in regioes]
        desenhos_legiveis = [maiores.get(id(d), d) for d in desenhos_legiveis]
        regioes = [
            (tipo, g)
            for tipo, g in regioes
            if tipo != "imagem" or not any(_sobrepoe(g, d) >= 1 for d in desenhos_legiveis)
        ]
    # região toda fora da área visível (objeto fora da folha, comum em desenho de CAD) não tem o que recortar
    regioes = [(tp, g) for tp, g in regioes if g[0] < W and g[2] > 0 and g[1] < H and g[3] > 0]
    if not (eh_ocr or rotacao):
        md = _rotulos_por_figura(md, itens_pg, regioes)
    regioes.extend(("imagem", caixa) for caixa in campos_visuais)
    # Formulário com widgets apenas: os campos fornecem o texto, e o que só tem aparência vai como recorte.
    if (campos or campos_visuais) and not objs:
        precisa_pagina = False
    rota = "pagina" if precisa_pagina else ("regioes" if regioes else "nativa")
    info = {
        "i": i,
        "rota": rota,
        "densidade_mat": round(dens, 2),
        "origem_texto": origem_texto,
        "md": md,
        "tabelas": [tb["md"] for tb in tabelas],
        "formulas": originais_formula,
        "regioes": [],
        "tamanho": [W, H],
        **({"rotacao": rotacao} if rotacao else {}),
        **({"linhas": posicionadas} if posicionadas else {}),
        **({"fora": sem_posicao} if posicionadas and sem_posicao else {}),
    }
    if rota == "pagina" and not registro and col.get("texto_visivel"):
        if referencias := potencias(col["texto"], camada_pdf=True):
            info["potencias_visiveis"] = referencias
    if campos:
        info["campos"] = campos
    if marcas_dagua:
        info["marca_dagua"] = marcas_dagua
    if rota == "nativa":
        return info, None
    retrato = (H >= W) if rotacao in (0, 180) else (W >= H)  # como é exibida: a de pé ganha o dobro e é dividida
    # A camada invisível de um scan representa a mesma folha que o recorte. Uma foto
    # parcial, uma imagem composta de fatias ou um texto digital sobreposto não bastam.
    so_ocr = (
        rota != "pagina"
        and not registro
        and origem_texto == "pdfium"
        and len(regioes) == 1
        and not col["texto_visivel"]
        and any(tipo == c.FPDF_PAGEOBJ_TEXT for tipo, _ in objs)
        and any(_sobrepoe((0, 0, W, H), bx) >= 0.99999 for bx in imgs)
    )
    base = escala(W, H, 2.0)
    # o scan com OCR é renderizado ampliado: a página inteira volta à escala de sempre e as figuras dela vão também
    # num recorte com o detalhe que a página inteira não mostra
    fator = (
        (2 * 1568 / max(W, H) if retrato else 1568 / max(W, H))
        if rota == "pagina"
        else escala(W, H, DETALHE_ESCALA if so_ocr and not rotacao else 2.0)
    )
    texto_fora_do_scan = []
    if (
        rota == "pagina"
        and eh_ocr
        and origem_texto != "pdfium"
        and not (registro and ficou)
        and col.get("texto_visivel")
        and 1 <= sum(tipo == c.FPDF_PAGEOBJ_TEXT for tipo, _ in objs) <= 128
    ):
        # A geometria e a opacidade vêm dos objetos pintados, não da camada
        # extraída. O PDF é fechado antes dos recortes na última página.
        with PDFIUM:
            textos = _objetos_de_texto(doc, i)
        ox, oy = col["origem"]
        texto_fora_do_scan = [
            ((l - ox, b - oy, r - ox, t - oy), rgba[:3])
            for _, (l, b, r, t), modo, rgba in textos
            if modo == 0 and rgba is not None and rgba[3] >= 128
        ]

    def recortar(img):
        """Recortes, arquivos e tarefas da página, com a imagem renderizada na escala `fator`: quem chama roda fora da
        trava, na ordem das páginas (as tarefas e o cache de recortes repetidos saem na mesma ordem de antes)."""
        if rota == "pagina":
            from .cobertura_scan import limiar_de_texto, texto_digital_fora_do_raster

            # a página inteira vai para a IA como é exibida
            digital = texto_digital_fora_do_raster(img, itens_pg, texto_fora_do_scan, imgs, W, H, rotacao, _tique)
            img = de_pe(img, rotacao)
            # Duas metades com sobreposição: o dobro de resolução por leitura (o provedor reduz acima de ~1568 px).
            # Texto que já passou pela conferência de ocultos. A camada de OCR rejeitada
            # e o texto cuja limpeza ficou incerta não servem de reserva.
            pode_usar_nativo = (not eh_ocr or origem_texto == "pdfium") and not (registro and ficou)
            metades = [(0, img.height)]
            if img.height >= img.width:
                # Linhas de texto pela projeção horizontal; só divide página densa, numa faixa sem tinta.
                cinza = img.convert("L").resize((img.width // 4, img.height // 4))
                larg, alt = cinza.size
                px = cinza.load()
                tinta = [sum(1 for x in range(0, larg, 2) if px[x, y] < 160) for y in range(alt)]
                linhas_txt = sum(1 for y in range(1, alt) if tinta[y] > 2 and tinta[y - 1] <= 2)
                if linhas_txt > 55:
                    meio = alt // 2
                    vazias = [y for y in range(int(alt * 0.35), int(alt * 0.65)) if tinta[y] <= 1]
                    if pode_usar_nativo and nativo.strip():
                        # A reserva por faixa precisa de uma fronteira sem texto compartilhado.
                        # Confirmar no bitmap original: a projeção reduzida só indica candidatos.
                        for linha in sorted(vazias, key=lambda y: abs(y - meio)):
                            _tique()
                            corte = 4 * linha
                            minimo, _ = img.crop((0, corte - 1, img.width, corte + 1)).convert("L").getextrema()
                            if minimo >= 245:
                                metades = [(0, corte + 1), (corte - 1, img.height)]
                                break
                    else:
                        corte = 4 * (min(vazias, key=lambda y: abs(y - meio)) if vazias else meio)
                        metades = [(0, min(img.height, corte + 24)), (max(0, corte - 24), img.height)]
            sufixos = ("a", "b") if len(metades) > 1 else ("",)
            ids = [f"p{i + 1:03d}{s}" for s in sufixos]
            for inicio, fim, texto in digital:
                # Um texto entre os centros das faixas fica entre as leituras.
                centro = (inicio + fim) / 2
                pos = sum((y0 + y1) / 2 < centro * img.height for y0, y1 in metades)
                # Uma ocorrência visual só substitui a digital se o PNG dela
                # contém a caixa inteira. Na sobreposição, prioriza a faixa mais próxima.
                candidatas = [
                    (abs((y0 + y1) / 2 - centro * img.height), tid)
                    for tid, (y0, y1) in zip(ids, metades, strict=True)
                    if y0 <= inicio * img.height and fim * img.height <= y1
                ]
                info.setdefault("digital_scan", {}).setdefault(str(pos), []).append(
                    [texto, [tid for _, tid in sorted(candidatas)]]
                )
            motivo = (
                "escaneada"
                if eh_ocr
                else ("texto nativo corrompido" if lixo_nativo > 0.02 else f"matemática densa ({dens:.1f})")
            )
            info["tarefas"] = []
            for num, (tid, (y0, y1)) in enumerate(zip(ids, metades, strict=True), 1):
                parte = f"{num}/{len(metades)}"
                faixa = img.crop((0, y0, img.width, y1))
                if eh_ocr and not pode_usar_nativo and (limiar := limiar_de_texto(faixa)):
                    info.setdefault("sinais_scan", {})[tid] = [parte, limiar]
                faixa.save(f"{pasta}/ia/{tid}.png")
                frac = (y0 / img.height, y1 / img.height)
                tarefas.append(
                    {
                        "id": tid,
                        "modo": "pagina",
                        "parte": parte,
                        "motivo": motivo,
                        "ancora": md[:6000],
                        "pagina": i,
                        "caixa": _caixa_da_faixa(frac, W, H, rotacao),
                    }
                )
                if pode_usar_nativo:
                    if len(metades) == 1:
                        trecho = "\n\n".join(b for b in nativo.split("\n\n") if lixo(b) <= 0.02)
                    else:
                        # O centro do item determina uma só metade, sem as margens sobrepostas do PNG.
                        divisao = corte / img.height
                        partes = _caixa_da_faixa((0, divisao), W, H, rotacao)
                        l, b, r, t = partes
                        trecho = " ".join(
                            item.text
                            for item in itens_pg
                            if not item.text.startswith("[Image:")
                            and lixo(item.text) <= 0.02
                            and (
                                (l <= item.x + item.width / 2 <= r and b <= item.y + item.height / 2 <= t) == (num == 1)
                            )
                        )
                    if trecho.strip():
                        info.setdefault("nativo_pendente", {})[tid] = trecho
                info["tarefas"].append(tid)
        else:
            full = img
            itens = [t for t in itens_pg if not t.text.startswith("[Image:")]
            for j, (tipo, cx) in enumerate(regioes, 1):
                l, b, r, t = cx
                m = 0 if id(cx) in recortes_exatos else RECORTE_MARGEM
                visivel = [max(0, l - m), max(0, b - m), min(W, r + m), min(H, t + m)]
                if m:
                    visivel = _sem_bordas_vizinhas(visivel, cx, objs)
                if tipo == "desenho" and m:
                    # A margem do recorte não deve cortar a última linha de uma seção vizinha.
                    for x in itens:
                        if x.x < r and x.x + x.width > l:
                            if x.y >= t:
                                # O inspetor fornece a base tipográfica: os descendentes podem cair abaixo dela.
                                visivel[3] = max(t, min(visivel[3], x.y - 0.3 * x.height - 1))
                            if visivel[1] < x.y + x.height <= b:
                                visivel[1] = min(b, x.y + x.height + 1)
                box = (
                    max(0, int(visivel[0] * fator)),
                    max(0, int((H - visivel[3]) * fator)),
                    min(full.width, int(visivel[2] * fator)),
                    min(full.height, int((H - visivel[1]) * fator)),
                )
                if box[2] <= box[0] or box[3] <= box[1]:  # nada visível desta região na imagem renderizada
                    continue
                tid = f"p{i + 1:03d}-r{j}"
                recorte = full.crop(box)
                por_cima = (
                    _por_cima(cx, visivel, regioes, fotos_da_regiao, cobrem, aparece, objs)
                    if tipo == "imagem"
                    else None
                )
                if por_cima:
                    from PIL import Image, ImageChops, ImageDraw

                    # a mesma área de `_pintado`, em pixels do recorte
                    mascara = Image.new("L", recorte.size, 0)
                    pintura = ImageDraw.Draw(mascara)

                    def em_pixels(o, box=box):
                        return (
                            o[0] * fator - box[0],
                            (H - o[3]) * fator - box[1],
                            o[2] * fator - box[0],
                            (H - o[1]) * fator - box[1],
                        )

                    de_cima, fotos, pares = por_cima
                    for o in de_cima:
                        pintura.rectangle(em_pixels(o), fill=255)
                    for o in fotos:
                        pintura.rectangle(em_pixels(o), fill=0)
                    for a, foto, (l0, t0, mostra) in pares:
                        # na figura de cima também: a linha de pixels na borda da foto de baixo é das duas
                        for zona in (*de_cima, foto):
                            e = interseccao(_folga(a, MOLDURA_FOLGA), zona)
                            x0, y0, x1, y1 = (round(v) for v in em_pixels(e))
                            pedaco = (round(e[0] - l0), round(t0 - e[3]), round(e[2] - l0), round(t0 - e[1]))
                            if x1 > x0 and y1 > y0 and pedaco[2] > pedaco[0] and pedaco[3] > pedaco[1]:
                                # fora da foto de baixo, a máscara recortada sai apagada: nada dela aparece ali
                                nao_mostra = ImageChops.invert(mostra.crop(pedaco))
                                mascara.paste(
                                    255,
                                    (x0, y0, x1, y1),
                                    nao_mostra.resize((x1 - x0, y1 - y0), Image.Resampling.NEAREST),
                                )
                    for a, _, _ in pares:  # por último: a folga do que aparece lascaria a borda da área escondida
                        pintura.rectangle(em_pixels(a), fill=255)
                    (recorte := recorte.copy()).paste((255, 255, 255), (0, 0, *recorte.size), mascara)
                recorte = de_pe(recorte, rotacao)  # de pé, como a página é exibida
                ampliada = None
                if so_ocr and tipo == "imagem" and fator > base:
                    from PIL import Image

                    tamanho = tuple(max(1, round(n * base / fator)) for n in recorte.size)
                    # na metade exata, a média de 2 × 2 pixels: o mesmo que renderizar na escala de sempre, mais rápido
                    reduzida = recorte.reduce(2) if fator == 2 * base else None
                    if reduzida is None or reduzida.size != tamanho:
                        reduzida = recorte.resize(tamanho, Image.Resampling.LANCZOS)
                    ampliada, recorte = recorte, reduzida
                chave = hashlib.sha256(recorte.tobytes()).hexdigest()
                if so_ocr and tipo == "imagem":
                    info["ocr_da_imagem"] = cache.get(chave, tid)
                if chave in cache:  # mesma imagem já lida (logo do cabeçalho etc.)
                    info["regioes"].append(
                        {"tarefa": cache[chave], "depois_de": "", "texto_dentro": "", "repetida": True}
                    )
                    continue
                cache[chave] = tid
                recorte.save(f"{pasta}/ia/{tid}.png")
                if ampliada is not None:
                    _detalhes_do_scan(ampliada, box, col.get("caixas_ocr", []), fator, H, tid, i, pasta, tarefas, info)
                dentro = [
                    x
                    for x in itens
                    if l - 2 <= x.x <= r + 2
                    and b - 2 <= x.y <= t + 2
                    and not (por_cima and _pintado(x.x, x.y, por_cima))
                ]
                ancora = " ".join(x.text for x in sorted(dentro, key=lambda x: (-x.y, x.x)))
                if tipo == "tabela":
                    ancora = tabelas[tabela_de[id(cx)]]["md"]
                if tipo == "formula":
                    ancora, indice_formula = formula_de[id(cx)]
                # a figura por cima do canto do recorte é lida no recorte dela, com o título dela
                acima = [
                    x
                    for x in itens
                    if x.y >= t
                    and not (l <= x.x <= r and b <= x.y <= t)
                    and not (por_cima and _pintado(x.x, x.y, por_cima))
                ]
                # a linha acima na coluna da figura: a mais próxima da página inteira pode ser da coluna ao lado
                acima = [x for x in acima if x.x < r and x.x + x.width > l and x.text.strip()] or acima
                acima.sort(key=lambda x: x.y)
                linha_acima = acima[0].text.strip()[:ANCORA_MAX] if acima else ""
                # e a linha antes dela: a frase que fecha o parágrafo acima da figura pode se repetir na página
                anterior = next((x.text.strip() for x in acima if x.y > acima[0].y + acima[0].height / 2), "")
                titulo = (
                    _titulo_acima(itens, cx, [o for _, o in regioes if o is not cx], H) if tipo == "desenho" else ""
                )
                notas = _notas_chamadas(ancora, itens, cx, H) if tipo in ("desenho", "imagem") else []
                # o título da seção, a qualquer distância: desempata a âncora quando parágrafos terminam igual
                secao = _titulo_acima(itens, cx, [], H, secao=True)
                # A legenda digital sobre uma foto de fundo é texto da página: fica no documento, e a leitura traz só
                # o que a foto tem além dele (o título desenhado da capa, a foto)
                texto_fica = (
                    tipo == "imagem"
                    and col["texto_visivel"]
                    and (id(cx) in recortes_exatos or _sobrepoe((0, 0, W, H), cx) >= 0.99999)
                )
                tarefas.append(
                    {
                        "id": tid,
                        "modo": tipo,
                        "ancora": ancora[:3000],
                        "pagina": i,
                        "caixa": visivel,
                        **({"titulo": titulo} if titulo else {}),
                        **({"notas": notas} if notas else {}),
                        **({"vista_inteira": True} if id(cx) in vista_inteira else {}),
                        **({"texto_fica": True} if texto_fica and ancora.strip() else {}),
                    }
                )
                info["regioes"].append(
                    {
                        "tarefa": tid,
                        "depois_de": linha_acima,
                        **({"linha_antes": anterior[-ANCORA_MAX:]} if anterior else {}),
                        **({"secao": secao} if secao else {}),
                        "texto_dentro": ancora,
                        **({"desenho": True} if tipo == "desenho" else {}),
                        **(
                            {"texto_fora": fora}
                            if tipo == "desenho" and (fora := _texto_fora(itens, dentro)) is not None
                            else {}
                        ),
                        **({"preserva_texto": True} if texto_fica else {}),
                        **({"substitui_tabela": tabela_de[id(cx)]} if tipo == "tabela" else {}),
                        **(
                            {
                                "tabela_confirmada": True,
                                "estrutura_tabela_confirmada": tabelas[tabela_de[id(cx)]]["estrutura_confirmada"],
                            }
                            if tipo == "tabela" and tabelas[tabela_de[id(cx)]].get("confirmada")
                            else {}
                        ),
                        **(
                            {"substitui_formula": indice_formula}
                            if tipo == "formula" and indice_formula is not None
                            else {"preserva_texto": True}
                            if tipo == "formula"
                            else {}
                        ),
                    }
                )

    return info, (fator, recortar, bool(campos_visuais))


DETALHE_ESCALA = 4.0  # escala do scan com OCR: o dobro de pixels da página inteira nas figuras dele
DETALHE_MARGEM = 16  # px em volta da figura no recorte ampliado


def _detalhes_do_scan(ampliada, box, caixas_ocr, fator, H, tid, i, pasta, tarefas, info):
    """As figuras de uma página escaneada vão também num recorte ampliado, depois da leitura da página inteira, que
    continua com todos os pixels: as caixas da camada de OCR marcam o que é texto, e o traço fora delas é a figura.
    Sem caixas, não há como separar texto de figura: nada é ampliado."""
    from .cobertura_scan import detalhes_do_scan

    if not caixas_ocr:
        return
    textos = [
        (l * fator - box[0], (H - t) * fator - box[1], r * fator - box[0], (H - b) * fator - box[1], texto)
        for l, b, r, t, texto in caixas_ocr
    ]
    for k, (l, t, r, b) in enumerate(detalhes_do_scan(ampliada, textos, fator, _tique), 1):
        l, t = max(0, l - DETALHE_MARGEM), max(0, t - DETALHE_MARGEM)
        r, b = min(ampliada.width, r + DETALHE_MARGEM), min(ampliada.height, b + DETALHE_MARGEM)
        recorte = ampliada.crop((l, t, r, b))
        recorte.thumbnail((1568, 1568))
        did = f"{tid}-d{k}"
        recorte.save(f"{pasta}/ia/{did}.png")
        caixa = [(box[0] + l) / fator, H - (box[1] + b) / fator, (box[0] + r) / fator, H - (box[1] + t) / fator]
        tarefas.append({"id": did, "modo": "imagem", "detalhe": True, "ancora": "", "pagina": i, "caixa": caixa})
        info.setdefault("detalhes", []).append(did)


ANCORA_MAX = 80  # caracteres da linha acima da figura que a montagem procura para pôr a figura depois dela
TEXTO_FORA_MAX = 20_000  # caracteres do texto fora de um desenho guardados para a conferência dos rótulos
TITULO_DISTANCIA = 120  # pt acima do desenho em que o título da seção ainda é dele (um parágrafo curto no meio)
TITULO_TAMANHO = 1.15  # fonte maior que a do corpo por este fator faz a linha ser título


def _titulo_acima(itens, caixa, outras, H, secao=False):
    """O título da seção logo acima de um desenho, na coluna dele: o recorte não leva a prosa entre os dois, e sem o
    título o modelo não sabe de que é o gráfico. Para em outra figura no caminho, que tem o próprio título; o
    cabeçalho corrido, a linha que começa fora do desenho e o rótulo numérico não são título. `secao`: o título da
    seção a qualquer distância, só para desempatar o lugar da figura no texto; o da coluna da figura e, se ela não
    tem, o de outra coluna (o título curto à esquerda, que não chega à coluna do gráfico)."""
    l, _, r, t = caixa
    if not itens:
        return ""
    # a fonte do corpo é a da letra mediana: os rótulos curtos de um gráfico são muitos itens e poucas letras
    tamanhos = sorted((x.font_size, len(x.text)) for x in itens)
    metade, corpo = sum(n for _, n in tamanhos) / 2, tamanhos[-1][0]
    for tamanho, n in tamanhos:
        metade -= n
        if metade <= 0:
            corpo = tamanho
            break

    def procurar(linhas, coluna):
        for x in linhas:
            if (x.y - t > TITULO_DISTANCIA and not secao) or x.y + x.height > (1 - BORDA) * H:
                return ""
            if any(o[0] < r and o[2] > l and t <= o[1] and o[3] <= x.y for o in outras):
                return ""
            if x.font_size < corpo * TITULO_TAMANHO:
                continue
            mesma = sorted((y for y in linhas if abs(y.y - x.y) < x.height / 2), key=lambda y: y.x)
            if (
                not coluna
            ):  # sem a coluna, a linha é só o trecho emendado ao título, não o texto da outra coluna ao lado
                k = mesma.index(x)
                ini = fim = k
                while ini and mesma[ini].x - (mesma[ini - 1].x + mesma[ini - 1].width) < x.font_size:
                    ini -= 1
                while fim + 1 < len(mesma) and mesma[fim + 1].x - (mesma[fim].x + mesma[fim].width) < x.font_size:
                    fim += 1
                mesma = mesma[ini : fim + 1]
            texto = " ".join(y.text.strip() for y in mesma)
            if (
                not (secao or l - 20 <= mesma[0].x <= (l + r) / 2)
                or sum(ch.isalpha() for ch in texto) < len(texto.replace(" ", "")) / 2
            ):
                return ""
            return texto[:ANCORA_MAX]
        return ""

    for coluna in (True, False) if secao else (True,):
        linhas = sorted(
            (x for x in itens if x.y >= t and (not coluna or (x.x < r and x.x + x.width > l)) and x.text.strip()),
            key=lambda x: x.y,
        )
        if achado := procurar(linhas, coluna):
            return achado
    return ""


_SOBRESCRITOS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
NOTA_MAX = 300  # caracteres da linha de uma nota de rodapé; acima disso é um parágrafo que começa com número
# unidades de medida que levam expoente: o sobrescrito delas é potência ("km²"), não chamada de nota
_UNIDADES = {"mm", "cm", "dm", "km", "nm", "µm", "μm", "ft", "in", "mi", "yd", "pol"}


def _notas_chamadas(ancora, itens, caixa, H):
    """As notas de rodapé que o recorte chama com um número sobrescrito ("IPCA¹" na legenda do gráfico da PNAD): as
    linhas abaixo dele, na faixa do rodapé, que começam com o número ("1) IPCA médio dos trimestres.", "1.", "¹"). A
    nota fica fora do recorte e a leitura não a veria. Chamada é o sobrescrito colado a uma palavra; o de unidade
    ("m²", "km²") ou de número ("10⁶") é potência."""
    chamadas = {
        str(_SOBRESCRITOS.index(ch))
        for palavra, numero in re.findall(rf"([^\W\d_]+)([{_SOBRESCRITOS}]+)", ancora)
        if len(palavra) > 1 and palavra.lower() not in _UNIDADES
        for ch in numero
    }
    if not chamadas:
        return []
    l, b, r, t = caixa
    notas = []
    for x in sorted(itens, key=lambda x: (-x.y, x.x)):
        texto = " ".join(x.text.split())
        if x.y >= min(b, BORDA * H) or len(texto) > NOTA_MAX:
            continue
        if not (m := re.match(rf"([{_SOBRESCRITOS}]+|\d{{1,2}}[).])\s*[^\W\d_]", texto)):
            continue
        numero = "".join(str(_SOBRESCRITOS.index(ch)) if ch in _SOBRESCRITOS else ch for ch in m[1].rstrip(")."))
        if numero in chamadas and texto not in notas:
            notas.append(texto)
    return notas


# pontos de margem que sobram do lado em que a borda de um quadro vizinho cai na margem do recorte: o antisserrilhado
# do conteúdo. A caixa da PDFium de um caminho com traço inclui a espessura dele, sem dizer qual: a margem encolhe em
# vez de parar na borda
BORDA_FOLGA = 0.5


def _sem_bordas_vizinhas(visivel, caixa, objs):
    """A margem do recorte sem a borda de um quadro em volta: o caminho que atravessa a região de um lado ao outro,
    continua além do recorte e tem uma borda dentro da margem (a moldura da coluna, a barra lateral colada no gráfico
    da PNAD) faz a margem daquele lado encolher a BORDA_FOLGA. O que está dentro de `caixa` continua inteiro, e o fio
    da moldura da própria figura, que não passa do recorte, também."""
    l, b, r, t = caixa
    x0, y0, x1, y1 = visivel
    esquerda, baixo, direita, cima = (
        max(x0, l - BORDA_FOLGA),
        max(y0, b - BORDA_FOLGA),
        min(x1, r + BORDA_FOLGA),
        min(y1, t + BORDA_FOLGA),
    )
    for tipo, (pl, pb, pr, pt) in objs:
        if tipo != c.FPDF_PAGEOBJ_PATH:
            continue
        # de cima a baixo, e além: as bordas da esquerda e da direita dele contam
        if pb <= b and pt >= t and (pb < visivel[1] or pt > visivel[3]):
            if any(visivel[0] <= borda < l for borda in (pl, pr)):
                x0 = esquerda
            if any(r < borda <= visivel[2] for borda in (pl, pr)):
                x1 = direita
        if pl <= l and pr >= r and (pl < visivel[0] or pr > visivel[2]):  # de um lado ao outro, e além
            if any(visivel[1] <= borda < b for borda in (pb, pt)):
                y0 = baixo
            if any(t < borda <= visivel[3] for borda in (pb, pt)):
                y1 = cima
    return [x0, y0, x1, y1]


# Foto de página inteira dividida entre ilustração e texto (a ficha do Webb, p. 2): a faixa sem texto nativo e a faixa
# do texto têm cada uma pelo menos um terço da altura. Uma linha de cabeçalho digital sobre um scan não divide a folha.
FAIXA_LIVRE_MIN = 1 / 3
# O que a foto mostra na faixa do texto, fora das linhas: a fração dos pixels que destoam do fundo, em mais de
# FAIXA_CONTRASTE níveis em algum dos canais R, G e B (da mediana de cada canal; a cor conta, não só o brilho: uma
# nebulosa escura sobre o preto, um gráfico pastel sobre o papel). Conteúdo mais apagado do que isso não se distingue
# do fundo. Acima de FAIXA_CONTEUDO_MAX é conteúdo (um gráfico, uma foto com legenda: 11% ou mais nos casos medidos) e
# a folha vai inteira; abaixo de FAIXA_FUNDO_MAX é fundo liso. No meio (os traços de planta e o texto decorativo atrás
# da prosa do Webb, 2,5%) a faixa vai e o resto vira pendência: ali também cai um conteúdo pequeno e compacto, como um
# retrato de 60 pt, que fica registrado como não lido em vez de levar a prosa de volta para a leitura visual.
FAIXA_CONTRASTE = 32
FAIXA_CONTEUDO_MAX = 0.05
FAIXA_FUNDO_MAX = 0.005
# pontos entre o texto e a faixa (além dos 0,3 do corpo da fonte das descendentes): o recorte ainda ganha a margem de 6
# de toda região, e o que sobra fica de folga
FAIXA_FOLGA = 12


def _faixa_da_ilustracao(caixa, objs, itens, W, H, fundo):
    """(caixa, aviso). A foto que cobre a folha inteira, com o texto nativo por cima, vai inteira para a IA, que relê a
    prosa. Quando a página tem só essa foto, desenhada antes de todo o texto (o texto por baixo da imagem é o que ela
    esconde), e todo o texto fica de um lado, deixando do outro uma faixa de largura total sem texto, cada um com pelo
    menos FAIXA_LIVRE_MIN da altura, a ilustração é essa faixa (com os rótulos que estão nos pixels), e a prosa fica no
    texto nativo. Os pixels da faixa do texto, fora das linhas (`fundo`, a página renderizada), decidem: com conteúdo, a
    caixa volta como veio; com desenho de fundo, o aviso diz que ele não foi lido; liso, nada a dizer."""
    l, b, r, t = caixa
    if (r - l) * (t - b) < 0.99 * W * H:
        return caixa, None
    fotos = [k for k, (tipo, _) in enumerate(objs) if tipo == c.FPDF_PAGEOBJ_IMAGE]
    textos = [k for k, (tipo, _) in enumerate(objs) if tipo == c.FPDF_PAGEOBJ_TEXT]
    if len(fotos) != 1 or not textos or fotos[0] > min(textos):
        return caixa, None
    texto = [x for x in itens if x.width > 0 and x.height > 0 and x.text.strip() and not x.text.startswith("[Image:")]
    if not texto:
        return caixa, None
    baixo = min(x.y - 0.3 * x.height for x in texto)
    alto = max(x.y + x.height for x in texto)
    if alto - baixo < FAIXA_LIVRE_MIN * H:
        return caixa, None
    if H - alto >= FAIXA_LIVRE_MIN * H:  # ilustração em cima
        faixa = [0, min(alto + FAIXA_FOLGA, H), W, H]
    elif baixo >= FAIXA_LIVRE_MIN * H:  # ilustração embaixo
        faixa = [0, 0, W, max(baixo - FAIXA_FOLGA, 0)]
    else:
        return caixa, None
    destoa = _fora_do_fundo(fundo, texto, baixo, alto, W, H)
    if destoa > FAIXA_CONTEUDO_MAX:
        return caixa, None
    if destoa > FAIXA_FUNDO_MAX:
        return faixa, "o desenho da foto atrás do texto não foi lido: a leitura visual ficou com a ilustração"
    return faixa, None


def _fora_do_fundo(fundo, texto, baixo, alto, W, H) -> float:
    """A fração dos pixels da página renderizada entre `baixo` e `alto`, fora das linhas de `texto`, que destoam da
    mediana deles em mais de FAIXA_CONTRASTE níveis em algum canal de cor."""
    from PIL import Image, ImageChops, ImageDraw

    e = fundo.width / W
    topo = int((H - alto) * e)
    faixa = fundo.convert("RGB").crop((0, topo, fundo.width, int((H - baixo) * e) + 1))
    mascara = Image.new("L", faixa.size, 255)
    desenho = ImageDraw.Draw(mascara)
    for x in texto:  # a linha inteira, das descendentes ao topo, com um pixel de folga do antisserrilhado
        desenho.rectangle(
            (
                x.x * e - 1,
                (H - x.y - x.height) * e - topo - 1,
                (x.x + x.width) * e + 1,
                (H - x.y + 0.3 * x.height) * e - topo + 1,
            ),
            fill=0,
        )
    contagem = faixa.histogram(mask=mascara)  # 256 níveis de R, depois de G, depois de B
    total = sum(contagem[:256])
    if not total:
        return 0.0
    medianas = []
    for canal in range(3):
        acumulado = 0
        for nivel, n in enumerate(contagem[256 * canal : 256 * (canal + 1)]):
            acumulado += n
            if 2 * acumulado >= total:
                medianas.append(nivel)
                break
    # a maior diferença de canal de cada pixel para o fundo
    diferenca = ImageChops.difference(faixa, Image.new("RGB", faixa.size, tuple(medianas)))
    maior = ImageChops.lighter(ImageChops.lighter(*diferenca.split()[:2]), diferenca.split()[2])
    return sum(maior.histogram(mask=mascara)[FAIXA_CONTRASTE + 1 :]) / total


ENCOBERTA_MAX = 0.8  # fração do desenho coberta pelas fotos: acima disso, o que sobra fora delas é moldura
PROSA_PALAVRAS, PROSA_LINHAS = 5, 3  # linhas de 5 palavras ou mais, 3 delas: parágrafo, não rótulos de um painel


def _fora_das_fotos(objs, papeis, fotos, W, H, itens, fundo, grades):
    """As figuras feitas só dos objetos que não tocam as fotos, cada uma dividida nos painéis lado a lado que tiver:
    [(caixa, incerta)]. `incerta`: painéis cuja divisão não se confirma vão juntos, e a leitura é avisada. O recorte
    que o texto em volta esticou para dentro de uma foto para na borda dela."""
    indices = [
        k
        for k, (_, g) in enumerate(objs)
        if g[2] - g[0] < 0.95 * W
        and not any(g[0] < f[2] and g[2] > f[0] and g[1] < f[3] and g[3] > f[1] for f in fotos)
    ]
    soltos = [objs[k] for k in indices]
    # o papel de cada retângulo (fundo de linha, moldura) segue o objeto: sem ele, a prosa sombreada vira figura
    papeis_soltos = {n: papeis[k] for n, k in enumerate(indices) if k in papeis}
    vistas = []
    for g, desenho, _ in regioes_vetoriais(soltos, W, H, itens, papeis_soltos, fundo, grades):
        desenho = list(desenho)
        for f in fotos:
            if g[3] <= f[1]:
                desenho[3] = min(desenho[3], f[1])
            elif g[1] >= f[3]:
                desenho[1] = max(desenho[1], f[3])
        if any(_sobrepoe(desenho, f) > 0 for f in fotos):
            continue
        # o fundo de cada linha de um parágrafo (larguras diferentes, como barras) não é painel: a prosa fica no texto
        textos = [
            x.text.strip()
            for x in itens
            if g[0] - 1 <= x.x and x.x + x.width <= g[2] + 1 and g[1] - 1 <= x.y <= g[3] and not x.text.startswith("[")
        ]
        frases = [t for t in textos if len(re.findall(r"[^\W\d_]{2,}", t)) >= PROSA_PALAVRAS]
        if len(frases) >= PROSA_LINHAS and 2 * sum(map(len, frases)) >= sum(map(len, textos)):
            continue
        caixas = [
            o for _, o in soltos if g[0] - 1 <= o[0] and o[2] <= g[2] + 1 and g[1] - 1 <= o[1] and o[3] <= g[3] + 1
        ]
        paineis = paineis_lado_a_lado(caixas, g, itens)
        if paineis is None:
            vistas.append((desenho, True))
            continue
        if not paineis:
            vistas.append((desenho, False))
            continue
        # cada painel traz o próprio título: a altura é a dos objetos, sem o texto de fora que esticou o recorte
        limites = [desenho[0], *(b for _, b in paineis[:-1]), desenho[2]]
        vistas.extend(([a, g[1], b, g[3]], False) for a, b in zip(limites, limites[1:], strict=False))
    return vistas


RECORTE_MARGEM = 6  # pt em volta da região no recorte: o antisserrilhado e a descendente da última linha


# pt em volta da área que a foto de cima esconde em que o que a foto de baixo não mostra também sai do recorte dela: a
# moldura e o fio da figura de cima, fora da foto dela (a 4,5 pt no mapa regional do NPS)
MOLDURA_FOLGA = 6


def _por_cima(caixa, visivel, regioes, fotos_da_regiao, cobrem, aparece, objs):
    """O que cobre o canto do recorte de uma foto: as figuras de foto cuja foto cobre uma desta em parte e a esconde
    (`_fotos_que_cobrem`; o mapa regional sobre o canto do mapa do parque, no NPS). A figura de cima é lida no recorte
    dela, e o que é só dela sai em branco deste recorte (`_pintado`). Devolve (as figuras de cima, as caixas das fotos
    desta, e de cada par conferido a área escondida, a caixa da foto desta e onde ela aparece), ou None."""
    proprias = fotos_da_regiao.get(id(caixa))
    if not proprias:
        return None
    de_cima, pares = [], []
    for tp, g in regioes:
        if tp != "imagem" or g is caixa:
            continue
        if not (g[0] < visivel[2] and g[2] > visivel[0] and g[1] < visivel[3] and g[3] > visivel[1]):
            continue
        dela = [(i, k) for i in proprias for k in fotos_da_regiao.get(id(g), ()) if (i, k) in cobrem]
        if dela:
            de_cima.append(g)
            pares += [(interseccao(objs[i][1], objs[k][1]), objs[i][1], aparece[i]) for i, k in dela]
    return (de_cima, [objs[i][1] for i in proprias], pares) if de_cima else None


def _pintado(x, y, por_cima) -> bool:
    """O ponto sai em branco do recorte de baixo: fica na área que a foto de cima esconde, perto dela (MOLDURA_FOLGA),
    na figura de cima ou na foto de baixo, onde a foto de baixo não aparece (a moldura de cima, mesmo onde a figura de
    cima não cresceu até ela), ou na figura de cima fora das fotos de baixo (o título). O resto das fotos de baixo fica,
    com o que está desenhado nelas, mesmo sob a caixa da figura de cima (o mapa crescido que passa sobre elas)."""
    de_cima, fotos, pares = por_cima

    def em(o):
        return o[0] <= x <= o[2] and o[1] <= y <= o[3]

    na_de_cima = any(map(em, de_cima))
    for a, foto, (l, t, mostra) in pares:
        if em(a):
            return True
        if (na_de_cima or em(foto)) and em(_folga(a, MOLDURA_FOLGA)):
            px, py = math.floor(x - l), math.floor(t - y)
            if not (0 <= px < mostra.width and 0 <= py < mostra.height and mostra.getpixel((px, py))):
                return True
    return na_de_cima and not any(map(em, fotos))


def _folga(a, d):
    return (a[0] - d, a[1] - d, a[2] + d, a[3] + d)


FOTO_DO_PAINEL_MIN = 0.9  # fração de uma foto dentro de um painel a partir da qual ela é dele

# caminhos inteiros dentro de uma foto a partir dos quais o desenho é um mapa por cima dela (estradas, rios, limites)
DESENHO_POR_CIMA_MIN = 20
DENTRO_MIN = (
    0.5  # fração da caixa de um caminho dentro da foto a partir da qual ele é do desenho dela que continua fora
)
PARTE_MIN = 0.5  # fração de uma figura de fora dentro do mapa crescido a partir da qual ela é parte dele


def _fotos_com_o_desenho(fotos, vistas, objs, itens, W, H):
    """O mapa do NPS é uma foto do relevo com o desenho por cima, e o desenho continua além dela: a estrada até a
    borda da folha, o parque vizinho embaixo, a escala, a legenda. A foto sozinha cortava o mapa nas bordas, e o que
    sobrava fora dela virava pedaços soltos. A foto com desenho por cima (DESENHO_POR_CIMA_MIN caminhos dentro dela)
    cresce até os caminhos que saem dela com a maior parte (DENTRO_MIN) dentro dela e não numa outra foto, até a figura
    de fora que fica pelo menos PARTE_MIN no mapa crescido e até o texto que a borda cortaria. A moldura em volta da
    foto não conta. A figura vizinha que não é parte dele (os mapas de detalhe da faixa de cima) para o crescimento
    daquele lado, com a margem do recorte; a que esse corte deixaria pela metade continua figura própria. O lado que
    cresceu para antes da linha de texto vizinha, também com a margem. Muda as caixas das fotos e devolve as figuras
    que sobram."""
    caminhos = [g for tipo, g in objs if tipo == c.FPDF_PAGEOBJ_PATH]
    textos = [x for x in itens if x.text.strip() and not x.text.startswith("[Image:")]

    def comum(a, b):
        return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))

    def contem(a, g):
        return a[0] <= g[0] and g[2] <= a[2] and a[1] <= g[1] and g[3] <= a[3]

    for foto in fotos:
        l, b, r, t = foto
        # a foto dentro de um painel (as fotos do mapa de detalhe de Mammoth, no NPS) é lida com ele
        if sum(contem(foto, p) for p in caminhos) < DESENHO_POR_CIMA_MIN or any(
            _sobrepoe(foto, v) > FOTO_DO_PAINEL_MIN for v, _ in vistas
        ):
            continue
        caixa = list(foto)
        for p in caminhos:
            dentro = comum(p, foto)
            if (
                dentro > 0
                and dentro >= DENTRO_MIN * _area(p)
                and not contem(foto, p)
                and not contem(p, foto)
                and all(comum(p, o) < dentro for o in fotos if o is not foto)
            ):
                caixa = _uniao(caixa, p)
        partes = [v for v in vistas if _sobrepoe(v[0], caixa) >= PARTE_MIN]
        for v, _ in partes:
            caixa = _uniao(caixa, v)
        # o rótulo que a borda corta ("West Yellowstone Visitor Information Center") é do mapa; o que fica no meio de
        # outra foto é dela
        borda = list(caixa)
        for x in textos:
            rotulo = [x.x, x.y, x.x + x.width, x.y + x.height]
            meio = ((rotulo[0] + rotulo[2]) / 2, (rotulo[1] + rotulo[3]) / 2)
            if 0 < comum(rotulo, borda) < _area(rotulo) and not any(
                o[0] <= meio[0] <= o[2] and o[1] <= meio[1] <= o[3] for o in fotos if o is not foto
            ):
                caixa = _uniao(caixa, rotulo)
        m = RECORTE_MARGEM
        for v, _ in vistas:
            if any(v is parte for parte, _ in partes):
                continue
            if comum(v, [caixa[0] - m, caixa[1] - m, caixa[2] + m, caixa[3] + m]) <= 0:
                continue
            # com a margem do recorte, que não pode levar uma lasca da figura vizinha
            if v[1] >= t:
                caixa[3] = max(t, min(caixa[3], v[1] - m))
            elif v[3] <= b:
                caixa[1] = min(b, max(caixa[1], v[3] + m))
            elif v[0] >= r:
                caixa[2] = max(r, min(caixa[2], v[0] - m))
            elif v[2] <= l:
                caixa[0] = min(l, max(caixa[0], v[2] + m))
        for parte in partes:
            if contem(caixa, parte[0]):
                vistas.remove(parte)
        for x in textos:
            if comum([x.x, x.y, x.x + x.width, x.y + x.height], caixa) > 0:
                continue
            ao_lado = x.y < caixa[3] and x.y + x.height > caixa[1]
            em_cima = x.x < caixa[2] and x.x + x.width > caixa[0]
            if ao_lado and caixa[2] <= x.x < caixa[2] + m:
                caixa[2] = max(r, x.x - m - 1)
            elif ao_lado and caixa[0] - m < x.x + x.width <= caixa[0]:
                caixa[0] = min(l, x.x + x.width + m + 1)
            elif em_cima and caixa[3] <= x.y < caixa[3] + m:
                caixa[3] = max(t, x.y - m - 1)
            elif em_cima and caixa[1] - m < x.y + x.height <= caixa[1]:
                caixa[1] = min(b, x.y + x.height + m + 1)
        foto[:] = [max(0, caixa[0]), max(0, caixa[1]), min(W, caixa[2]), min(H, caixa[3])]
    return vistas


def _uniao(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def _texto_fora(itens, dentro):
    """O texto da página que está fora do recorte de um desenho, para a montagem não tirar do corpo um bloco que pode
    ser de fora dele ("" quando a página só tem o desenho). None quando não cabe no teto: sem a lista inteira, a
    montagem não tira nada."""
    ids = {id(x) for x in dentro}
    fora = " ".join(x.text for x in itens if id(x) not in ids)
    return fora if len(fora) <= TEXTO_FORA_MAX else None


def parte_de_tabela(desenho, tabelas) -> bool:
    """O sombreado de colunas, uma parte de uma tabela maior, já vai na leitura dela. O desenho do tamanho da "tabela"
    é o gráfico cujos rótulos o extrator alinhou: fica, e a tabela duvidosa é que sai."""
    return any(_sobrepoe(desenho, t) >= 0.9 and _sobrepoe(t, desenho) <= 0.5 for t in tabelas)


# rótulos de figuras conferidos por página: a busca de cada um em cada bloco do Markdown cresce com os dois (o mapa do
# NPS tem uns 900)
ROTULOS_MAX = 3_000
# figuras conferidas por página: os pares lado a lado crescem com o quadrado (o NPS, p. 1, tem 6)
ROTULOS_FIGURAS_MAX = 60
# fração das palavras de um bloco que vêm de rótulos de figuras para ele ser refeito com elas: abaixo disso é uma frase
# que cita rótulos, e não uma linha deles
ROTULOS_PARTE = 0.9
# fração da menor largura que duas figuras lado a lado podem ter em comum: o mapa regional sobre o canto do mapa do
# parque (NPS, p. 2) tem 37 %; os mapas de detalhe, encostados, nada
ROTULOS_VIZINHAS = 0.1
# fração do corpo: pedaços de um rótulo girado a até essa distância um do outro são da mesma palavra. As letras de uma
# palavra se tocam ou se sobrepõem; o espaço tem uns 0,28 do corpo, e a caixa girada o encurta para uns 0,2
ROTULOS_VAO = 0.05
# pedaços girados emendados, no máximo, por página: cada um é comparado com todos os outros
ROTULOS_GIRADOS_MAX = 600
# as ligaduras que o extrator perde em parte ("Oﬃce" sai "Ofce"), das mais longas para as mais curtas
LIGADURAS = ("ffi", "ffl", "ff", "fi", "fl")


def _lado_a_lado(a, b) -> bool:
    """Duas figuras uma ao lado da outra: na mesma faixa da página (a altura comum é pelo menos metade da menor) e sem
    uma passar sobre a outra (o mapa regional sobre o canto do mapa do parque, no NPS, p. 2, não é vizinho dele)."""
    altura = min(a[3], b[3]) - max(a[1], b[1])
    largura = min(a[2], b[2]) - max(a[0], b[0])
    return altura >= 0.5 * min(a[3] - a[1], b[3] - b[1]) and largura <= ROTULOS_VIZINHAS * min(a[2] - a[0], b[2] - b[0])


def _cadeias(itens):
    """Os itens com os pedaços de cada rótulo girado emendados num item só, cada um com os pedaços de que veio. O nome
    do rio ao longo do curso (no NPS) vem em pedaços de uma ou mais letras ("So" e "uth"), cada um com o seu ângulo.
    O pedaço seguinte é o da mesma fonte, girado também, que começa a até ROTULOS_VAO do corpo do anterior e fica à
    frente dele na direção do texto; os pares mais próximos se ligam primeiro."""
    girados = [x for x in itens if x.rotation]
    if len(girados) > ROTULOS_GIRADOS_MAX:
        girados = []

    def vao(a, b):
        return max(0, b.x - (a.x + a.width), a.x - (b.x + b.width), b.y - (a.y + a.height), a.y - (b.y + b.height))

    pares = []
    for a in girados:
        _tique()
        dx, dy = math.cos(math.radians(a.rotation)), math.sin(math.radians(a.rotation))
        for b in girados:
            if (
                b is not a
                and b.font == a.font
                and (v := vao(a, b)) <= ROTULOS_VAO * a.font_size
                and (b.x + b.width / 2 - a.x - a.width / 2) * dx + (b.y + b.height / 2 - a.y - a.height / 2) * dy > 0
            ):
                pares.append((v, abs(b.x - a.x) + abs(b.y - a.y), a, b))
    seguinte, anterior = {}, set()
    for _, _, a, b in sorted(pares, key=lambda p: p[:2]):
        if id(a) not in seguinte and id(b) not in anterior:
            seguinte[id(a)] = b
            anterior.add(id(b))
    cadeias, usados = [], set()
    for x in girados:
        if id(x) in anterior:
            continue
        cadeia = [x]
        while id(cadeia[-1]) in seguinte and id(seguinte[id(cadeia[-1])]) not in usados:
            cadeia.append(seguinte[id(cadeia[-1])])
            usados.add(id(cadeia[-1]))
        if len(cadeia) > 1:
            usados.add(id(x))
            x0, y0 = min(p.x for p in cadeia), min(p.y for p in cadeia)
            emendado = SimpleNamespace(
                text="".join(p.text.strip() for p in cadeia),
                x=x0,
                y=y0,
                width=max(p.x + p.width for p in cadeia) - x0,
                height=max(p.y + p.height for p in cadeia) - y0,
                font_size=x.font_size,
                is_bold=x.is_bold,
                is_italic=x.is_italic,
            )
            cadeias.append((emendado, cadeia))
    return [(x, [x]) for x in itens if id(x) not in usados] + cadeias


def _sem_marcacao(texto) -> str:
    return re.sub(r"</?\w+>|\*+", " ", texto)


def _palavras(texto) -> list[str]:
    """As palavras do texto, normalizadas; o símbolo sozinho ("&", "→") também conta como palavra."""
    return [w for t in _sem_marcacao(texto).split() for w in ([normalizar(p) for p in re.findall(r"\w+", t)] or [t])]


def _variantes_de_ligadura(palavra):
    """A palavra como o extrator a dá quando perde parte de uma ligadura dela: "office" sai "ofce", "oce", "ofice"..."""
    variantes = set()
    for lig in LIGADURAS:
        for m in re.finditer(lig, palavra):
            for n in range(1, len(lig)):
                for fica in itertools.combinations(range(len(lig)), len(lig) - n):
                    variantes.add(palavra[: m.start()] + "".join(lig[k] for k in fica) + palavra[m.end() :])
    variantes.discard(palavra)
    return variantes


def _formatado(itens) -> str:
    """O texto dos itens, na ordem, com o negrito e o itálico de cada um (os seguidos do mesmo estilo juntos)."""
    partes = []
    for x in itens:
        marca = ("**" if x.is_bold else "") + ("*" if getattr(x, "is_italic", False) else "")
        partes.append((marca, " ".join(x.text.split())))
    juntas = []
    for marca, t in partes:
        if juntas and juntas[-1][0] == marca:
            juntas[-1][1].append(t)
        else:
            juntas.append((marca, [t]))
    return " ".join(f"{m}{' '.join(ts)}{m[::-1]}" for m, ts in juntas)


def _rotulos_por_figura(md, itens, regioes):
    """Os rótulos de figuras lado a lado agrupados por figura (os mapas de detalhe do NPS, p. 1). O extrator lê a página
    por linhas, e a linha que atravessa as figuras junta os rótulos delas ("Mammoth Hot Springs 1902 m Old Faithful
    2245 m Canyon Village"). Os blocos do Markdown que misturam os rótulos de duas ou mais figuras de um grupo lado a
    lado, e são feitos deles (pelo menos ROTULOS_PARTE das palavras), viram, no lugar do primeiro, um parágrafo por
    figura, refeito das palavras posicionadas: os rótulos dela na ordem das linhas, e as figuras da esquerda para a
    direita. O bloco com os rótulos de uma figura só fica onde está. A palavra do bloco vale pela do rótulo quando é a
    mesma, quando o extrator perdeu parte de uma ligadura dela ("Ofce") ou quando emendou duas ("DrivePark"); o rótulo
    girado sai emendado ("South", e não "So uth"). Nada some: a palavra do bloco que não fecha um rótulo posto num
    parágrafo fica, como estava, num parágrafo depois deles."""
    figuras = [g for tp, g in regioes if tp in ("desenho", "imagem")]
    if not 2 <= len(figuras) <= ROTULOS_FIGURAS_MAX or not md.strip():
        return md
    # os grupos de figuras lado a lado (os cinco mapas de detalhe na faixa de cima)
    grupo = list(range(len(figuras)))

    def raiz(k):
        while grupo[k] != k:
            k = grupo[k]
        return k

    for a in range(len(figuras)):
        for b in range(a + 1, len(figuras)):
            if _lado_a_lado(figuras[a], figuras[b]):
                grupo[raiz(b)] = raiz(a)
    grupos = defaultdict(list)
    for k in range(len(figuras)):
        grupos[raiz(k)].append(k)

    def da_figura(x):
        """A figura do item (a menor que tem o meio dele), se for de um grupo de várias."""
        mx, my = x.x + x.width / 2, x.y + x.height / 2
        dentro = [k for k, g in enumerate(figuras) if g[0] <= mx <= g[2] and g[1] <= my <= g[3]]
        k = min(dentro, key=lambda k: _area(figuras[k]), default=None)
        return k if k is not None and len(grupos[raiz(k)]) > 1 else None

    candidatos = []
    for x in itens:
        if x.text.strip() and not x.text.startswith("[Image:") and x.width > 0 and da_figura(x) is not None:
            candidatos.append(x)
            if len(candidatos) > ROTULOS_MAX:
                return md
    rotulos = defaultdict(list)  # grupo: (palavras do item, figura dele, item)
    # o rótulo girado entra emendado, mas com as palavras dos pedaços: são elas que o extrator dá ("D rive")
    for x, pedacos in _cadeias(candidatos):
        if (k := da_figura(x)) is not None and (ws := Counter(w for p in pedacos for w in _palavras(p.text))):
            rotulos[raiz(k)].append((ws, k, x))
    blocos = md.split("\n\n")
    trocas = {}
    for dele in rotulos.values():
        _tique()
        todas = sum((ws for ws, _, _ in dele), Counter())
        da_ligadura = defaultdict(list)
        for w in todas:
            for v in _variantes_de_ligadura(w):
                da_ligadura[v].append(w)
        de_cada = defaultdict(Counter)  # figura: as palavras dos rótulos dela
        for ws, k, _ in dele:
            de_cada[k] += ws

        def das_figuras(texto, todas=todas, da_ligadura=da_ligadura):
            """Cada palavra do texto, na ordem: (o índice do trecho entre espaços dela, o trecho, as palavras dos
            rótulos que ela vale; vazio se não é de rótulo)."""
            sobra, vale = Counter(todas), []
            for i, t in enumerate(_sem_marcacao(texto).split()):
                for w in _palavras(t):
                    if sobra[w] > 0:
                        lidas = [w]
                    elif v := next((v for v in da_ligadura.get(w, ()) if sobra[v] > 0), None):
                        lidas = [v]
                    else:
                        a, b = next(
                            ((w[:n], w[n:]) for n in range(1, len(w)) if sobra[w[:n]] and sobra[w[n:]]), ("",) * 2
                        )
                        lidas = [a, b] if a and (a != b or sobra[a] >= 2) else []
                    sobra -= Counter(lidas)
                    vale.append((i, t, lidas))
            return vale

        def misturado(bloco, das_figuras=das_figuras, de_cada=de_cada):
            """O bloco é feito de rótulos e mistura os de duas ou mais figuras."""
            if bloco.lstrip().startswith(("|", "{{", "<!--", ">", "#")):
                return False
            vale = das_figuras(bloco)
            achadas = Counter(w for _, _, lidas in vale for w in lidas)
            fora = sum(not lidas for _, _, lidas in vale)
            if not achadas or fora > (1 - ROTULOS_PARTE) * len(vale):
                return False
            return not any(achadas <= ws for ws in de_cada.values())

        deles = [k for k, bloco in enumerate(blocos) if k not in trocas and misturado(bloco)]
        if not deles:
            continue
        texto = "\n\n".join(blocos[k] for k in deles)
        vale = das_figuras(texto)
        falta = Counter(w for _, _, lidas in vale for w in lidas)
        por_figura, postas = {}, Counter()
        for ws, k, x in sorted(dele, key=lambda r: (-r[2].y, r[2].x)):
            if ws <= falta:
                falta -= ws
                postas += ws
                por_figura.setdefault(k, []).append(x)
        if len(por_figura) < 2:
            continue
        ordem = sorted(por_figura, key=lambda k: figuras[k][0])  # lado a lado: da esquerda para a direita
        novos = [desifenizar(_formatado([x for ln in _linhas_de(por_figura[k]) for x in ln["itens"]])) for k in ordem]
        # a palavra do texto que não fechou um rótulo posto fica como estava, na ordem do texto (a de fora dos rótulos,
        # os pedaços de um rótulo partido entre linhas, o símbolo)
        sobras, anterior = [], None
        for i, t, lidas in vale:
            if lidas and Counter(lidas) <= postas:
                postas -= Counter(lidas)
            elif i != anterior:
                sobras.append(t)
                anterior = i
        novos += [" ".join(sobras)] if sobras else []
        trocas[deles[0]] = novos
        trocas.update({k: [] for k in deles[1:]})
    if not trocas:
        return md
    return "\n\n".join(b for k, bloco in enumerate(blocos) for b in trocas.get(k, [bloco]))


def _area(g):
    return max(0, g[2] - g[0]) * max(0, g[3] - g[1])


FIGURA_MIN = 0.005  # fração da área da página a partir da qual uma foto é figura, e não ícone ou logotipo
# fração da menor de duas fotos que a outra cobre a partir da qual ela cobre a outra em parte, e não só encosta
SOBREPOSTA_MIN = 0.1
# fração da foto de baixo que a de cima cobre a partir da qual a cobre inteira, e não só um canto: a de baixo some (a
# faixa do quadro sob a foto repetida por cima dele, no EIA)
ESCONDE_INTEIRA = 0.9
FATIA_FOLGA = 2  # pt: as fatias de uma imagem têm o mesmo vão no outro eixo, a menos do arredondamento


def _cobre_em_parte(baixo, cima) -> bool:
    """A foto `cima` cobre só o canto da foto `baixo` (o mapa regional sobre o mapa do parque, no NPS): cobre pelo menos
    SOBREPOSTA_MIN da menor, menos que ESCONDE_INTEIRA de `baixo`, e tem o meio fora de `baixo`. O detalhe por cima, com
    o meio dentro, é parte da foto; as fatias de uma imagem, com o mesmo vão no outro eixo, também, mesmo quando uma
    passa um pouco sobre a outra."""
    comum = max(0, min(baixo[2], cima[2]) - max(baixo[0], cima[0])) * max(
        0, min(baixo[3], cima[3]) - max(baixo[1], cima[1])
    )
    if not SOBREPOSTA_MIN * (min(_area(baixo), _area(cima)) or 1) <= comum < ESCONDE_INTEIRA * _area(baixo):
        return False
    if baixo[0] <= (cima[0] + cima[2]) / 2 <= baixo[2] and baixo[1] <= (cima[1] + cima[3]) / 2 <= baixo[3]:
        return False
    return not any(
        abs(baixo[a] - cima[a]) <= FATIA_FOLGA and abs(baixo[z] - cima[z]) <= FATIA_FOLGA for a, z in ((0, 2), (1, 3))
    )


# fotos do tamanho de uma figura numa página a partir das quais nenhuma vira figura à parte por cobrir outra: os pares
# conferidos crescem com o quadrado delas, e o folheto do NPS tem três
FOTOS_GRANDES_MAX = 100
# fotos de baixo conferidas por página, cada uma com duas renderizações da área que as de cima cobrem: o NPS tem uma
FOTOS_COBERTAS_MAX = 8
# pt para dentro da área comum na conferência: o pixel da borda pega o lado de fora quando a posição não cai na grade
ESCONDIDA_BORDA = 2


def _fotos_que_cobrem(page, objs, imagens, W, H):
    """Os pares (de baixo, de cima), índices em `objs`, de fotos do tamanho de uma figura em que a de cima, desenhada
    depois, cobre a de baixo em parte (`_cobre_em_parte`) e a de baixo não aparece na área comum: a página renderizada
    ali sai igual sem ela. É o que a página mostra, seja qual for o motivo (a de cima opaca, ou a de baixo recortada
    em volta da de cima, como no NPS); a de cima girada ou transparente deixa ver a de baixo e não conta. Só essas viram
    figuras à parte. E, de cada foto de baixo desses pares, onde ela aparece (`_onde_aparece`): no recorte dela, o resto
    da figura de cima sai em branco. Acima de FOTOS_GRANDES_MAX fotos, ou da FOTOS_COBERTAS_MAX-ésima foto de baixo, as
    fotos ficam no mesmo recorte, como as que não se escondem: nada some. `imagens`: (índice em `objs`, objeto da
    PDFium), na ordem de desenho. Mexe na página e a devolve como estava: chamar com a trava."""
    grandes = [(k, raw) for k, raw in imagens if _area(objs[k][1]) >= FIGURA_MIN * W * H]
    if len(grandes) > FOTOS_GRANDES_MAX:
        return set(), {}
    brutas = dict(grandes)
    de_cima = defaultdict(list)
    for j, (k, _) in enumerate(grandes):
        for i, _ in grandes[:j]:
            if _cobre_em_parte(objs[i][1], objs[k][1]):
                de_cima[i].append(k)
    cobrem, aparece = set(), {}
    for i, ks in itertools.islice(de_cima.items(), FOTOS_COBERTAS_MAX):
        onde = _onde_aparece(page, brutas[i], objs[i][1], W, H)
        if onde is None:
            continue
        l, t, mostra = onde
        for k in ks:
            a = interseccao(objs[i][1], objs[k][1])
            # os pixels inteiros dentro da área comum, sem a borda (a linha de cima da imagem é o topo da foto)
            dentro = (
                math.ceil(a[0] + ESCONDIDA_BORDA - l),
                math.ceil(t - a[3] + ESCONDIDA_BORDA),
                math.floor(a[2] - ESCONDIDA_BORDA - l),
                math.floor(t - a[1] - ESCONDIDA_BORDA),
            )
            if dentro[2] > dentro[0] and dentro[3] > dentro[1] and mostra.crop(dentro).getbbox() is None:
                cobrem.add((i, k))
                aparece[i] = onde
    return cobrem, aparece


# pixels em volta de onde a foto de baixo aparece que contam como dela: o traço fino desenhado por cima dela (a
# estrada, a letra do nome) não aparece com ou sem ela, e sairia como um risco branco no recorte dela
APARECE_FOLGA = 1


def _onde_aparece(page, raw, caixa, W, H):
    """Onde a imagem `raw` aparece na página, na caixa dela: (esquerda, topo, máscara), a máscara a um pixel por ponto
    e acesa onde a página renderizada muda sem ela, com a folga de APARECE_FOLGA. None se a PDFium não a tira."""
    from PIL import ImageChops, ImageFilter

    l, b, r, t = caixa
    matriz = c.FS_MATRIX()
    if r - l < 1 or t - b < 1 or not c.FPDFPageObj_GetMatrix(raw, matriz):
        return None

    def ver():
        return page.render(scale=1, crop=(l, b, W - r, H - t), may_draw_forms=False).to_pil().convert("L")

    com = ver()
    # fora da página, do tamanho de um ponto: a PDFium não a desenha
    if not c.FPDFPageObj_SetMatrix(raw, c.FS_MATRIX(0, 0, 0, 0, -W, -H)):
        return None
    try:
        sem = ver()
    finally:
        c.FPDFPageObj_SetMatrix(raw, matriz)
    mostra = ImageChops.difference(com, sem).point(lambda v: 255 if v else 0)
    return l, t, mostra.filter(ImageFilter.MaxFilter(2 * APARECE_FOLGA + 1))


def _sobrepoe(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = (a[2] - a[0]) * (a[3] - a[1]) or 1
    return ix * iy / area


def _bounds(raw):
    l, b, r, t = (ctypes.c_float() for _ in range(4))
    c.FPDFPageObj_GetBounds(raw, l, b, r, t)
    return l.value, b.value, r.value, t.value


def _matrix(raw):
    m = c.FS_MATRIX()
    c.FPDFPageObj_GetMatrix(raw, m)
    return (m.a, m.b, m.c, m.d, m.e, m.f)


def _compose(m1, m2):  # aplica m1 e depois m2
    a, b, cc, d, e, f = m1
    A, B, C, D, E, F = m2
    return (a * A + b * C, a * B + b * D, cc * A + d * C, cc * B + d * D, e * A + f * C + E, e * B + f * D + F)


def _transform(box, m):
    l, b, r, t = box
    pts = [(l, b), (l, t), (r, b), (r, t)]
    xs = [m[0] * x + m[2] * y + m[4] for x, y in pts]
    ys = [m[1] * x + m[3] * y + m[5] for x, y in pts]
    return min(xs), min(ys), max(xs), max(ys)


def objetos(page, *, limitar_imagens=False, caminhos_visiveis=None):
    """Gera (tipo, raw, caixa_na_pagina)."""
    janela_pagina = page.get_bbox() if limitar_imagens or caminhos_visiveis is not None else None
    area_minima = 0
    if caminhos_visiveis is not None:
        l, b, r, t = janela_pagina
        area_minima = 0.012 * (r - l) * (t - b)
    indice = -1

    def walk(raws, m, janela):
        nonlocal indice
        for raw in raws:
            indice += 1
            tipo = c.FPDFPageObj_GetType(raw)
            box = _bounds(raw)
            box = _transform(box, m) if m else box
            limite = janela
            if limitar_imagens and tipo in (c.FPDF_PAGEOBJ_FORM, c.FPDF_PAGEOBJ_IMAGE):
                recorte = janela_retangular(raw)
                if recorte is not None:
                    recorte = _transform(recorte, m) if m else recorte
                    limite = interseccao(limite, recorte)
                if tipo == c.FPDF_PAGEOBJ_IMAGE:
                    box = interseccao(box, limite)
            if caminhos_visiveis is not None and tipo == c.FPDF_PAGEOBJ_PATH:
                l, b, r, t = box
                if (r - l) * (t - b) >= area_minima and (recorte := janela_retangular(raw)) is not None:
                    recorte = _transform(recorte, m) if m else recorte
                    visivel = interseccao(box, interseccao(janela, recorte))
                    if visivel != box:
                        caminhos_visiveis[indice] = visivel
            yield tipo, raw, box
            if tipo == c.FPDF_PAGEOBJ_FORM:
                mm = _compose(_matrix(raw), m) if m else _matrix(raw)
                n = c.FPDFFormObj_CountObjects(raw)
                yield from walk((c.FPDFFormObj_GetObject(raw, k) for k in range(n)), mm, limite)

    n = c.FPDFPage_CountObjects(page.raw)
    yield from walk((c.FPDFPage_GetObject(page.raw, k) for k in range(n)), None, janela_pagina)
