"""Citação e releitura explícitas de um bloco do PDF reapresentado pelo cliente."""

import io
import math
import time

from PIL import Image, ImageDraw

from ._prazo import LIMITE
from .instrucoes import PROMPT_PADRAO
from .leitor import imagens_das_paginas
from .tipos import PrazoEsgotado, RespostaIA


def _local(bloco):
    pagina, caixa = bloco.get("pagina"), bloco.get("caixa")
    if type(pagina) is not int or pagina < 1 or not isinstance(caixa, (list, tuple)) or len(caixa) != 4:
        raise ValueError("O bloco precisa de página e caixa confirmadas no PDF.")
    if not all(type(x) in (int, float) and 0 <= x <= 1 for x in caixa) or caixa[0] >= caixa[2] or caixa[1] >= caixa[3]:
        raise ValueError("Caixa normalizada inválida.")
    return pagina, tuple(caixa)


def citacao_visual(caminho, bloco, *, lado=1568, senha=None, prazo=None) -> bytes:
    """Página em PNG com a área do bloco destacada. Passe o mesmo PDF usado para obter estrutura.blocos."""
    pagina, (x0, y0, x1, y1) = _local(bloco)
    png = imagens_das_paginas(caminho, [pagina], lado=lado, senha=senha, prazo=prazo)[pagina]
    with Image.open(io.BytesIO(png)) as imagem:
        im = imagem.convert("RGB")
    w, h = im.size
    caixa = (int(x0 * w), int(y0 * h), math.ceil(x1 * w) - 1, math.ceil(y1 * h) - 1)
    ImageDraw.Draw(im, "RGBA").rectangle(
        caixa, fill=(255, 213, 30, 48), outline=(218, 112, 0, 255), width=max(1, max(w, h) // 650)
    )
    saida = io.BytesIO()
    im.save(saida, format="PNG")
    return saida.getvalue()


def reler_bloco(caminho, bloco, ia, *, lado=2048, senha=None, prazo=None) -> RespostaIA:
    """Lê apenas o recorte original, sem substituir a leitura anterior nem usar o cache.

    A resposta leva o uso e uma eventual pendência. Erros de arquivo e do provedor sobem ao chamador.
    """
    pagina, caixa = _local(bloco)
    fim = time.monotonic() + prazo if prazo is not None else None
    img = imagens_das_paginas(caminho, [pagina], lado=lado, senha=senha, prazo=prazo, regiao=caixa)[pagina]
    if fim is not None and time.monotonic() >= fim:
        raise PrazoEsgotado
    token = LIMITE.set(fim)
    try:
        r = ia.ler(img, PROMPT_PADRAO + "\n\nReleia somente o trecho visível neste recorte do documento.")
    finally:
        LIMITE.reset(token)
    r.uso.tarefa = f"pagina-{pagina}:bloco-{bloco.get('ordem', 0)}"
    return RespostaIA(
        r.texto, r.uso, getattr(r, "pendencia", None) or (None if r.texto.strip() else "resposta vazia da IA")
    )
