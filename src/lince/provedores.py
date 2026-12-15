"""Provedores de leitura visual: a plataforma pluga o modelo que já usa.

Qualquer objeto com `modelo: str` e `ler(imagem: bytes, instrucao: str) -> RespostaIA` serve.
"""

import base64
import inspect
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from typing import Protocol

from ._prazo import prazo_restante
from .tipos import PrazoEsgotado, RespostaIA, Uso


class LeitorVisual(Protocol):
    modelo: str

    def ler(self, imagem: bytes, instrucao: str, extras: list[bytes] | None = None) -> RespostaIA: ...


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    """Redirect do provedor não é seguido: levaria a chave para outro host e abriria caminho para a rede interna."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_ABRIDOR = urllib.request.build_opener(_SemRedirecionar)
ESPERA_MAX_PROVEDOR = 60  # Retry-After acima disso não prende a thread: o provedor é escolhido por quem chama
# a leitura de um recorte ou página tem alguns KB; acima disso o provedor está com defeito ou é hostil, e o corpo não
# pode crescer a memória do processo, que atende todos os tokens
RESPOSTA_MAX = 8 * 1024 * 1024


class RespostaGrande(Exception):
    """Corpo da resposta do provedor acima de RESPOSTA_MAX: a leitura fica pendente e o texto nativo segue."""


def _retry_after(valor: str | None) -> float:
    """Segundos do Retry-After (data HTTP ou inválido viram 0 = espera exponencial), com teto."""
    try:
        return min(ESPERA_MAX_PROVEDOR, max(0.0, float(valor or 0)))
    except ValueError:
        return 0.0


def _recusou_temperatura(erro, timeout):
    """Só negocia a temperatura quando a recusa identifica o parâmetro e o motivo, sem expor o corpo do erro."""
    try:
        with erro:
            dados = json.loads(_ler_corpo(erro.fp, timeout))
    except (ValueError, RecursionError, OSError, HTTPException, RespostaGrande):
        return False
    detalhe = dados.get("error") if isinstance(dados, dict) else None
    return (
        isinstance(detalhe, dict)
        and detalhe.get("param") == "temperature"
        and detalhe.get("code") in ("unsupported_value", "unsupported_parameter")
    )


class OpenAICompativel:
    """Qualquer endpoint /v1/chat/completions (OpenAI, OpenRouter, vLLM, Ollama, LM Studio...).

    Repete 429 e 5xx com espera exponencial e respeita Retry-After: o limite do provedor
    não pode virar documento perdido.
    """

    def __init__(
        self,
        url: str,
        modelo: str,
        chave: str | None = None,
        timeout: float = 120,
        tentativas: int = 6,
        cabecalhos: dict | None = None,
    ):
        partes = urllib.parse.urlsplit(url)
        if partes.scheme not in ("http", "https") or not partes.netloc or partes.query or partes.fragment:
            raise ValueError("URL do provedor deve ser http(s)://host/caminho, sem ? nem #")
        self.url, self.modelo, self.chave = url.rstrip("/"), modelo, chave
        self.timeout, self.tentativas, self.cabecalhos = timeout, tentativas, cabecalhos or {}
        self._enviar_temperatura = True
        if not self.url.endswith("/chat/completions"):
            self.url += "/chat/completions"
        # o cache separa o mesmo nome de modelo servido por provedores diferentes
        self.identidade = f"{self.modelo}@{self.url}"

    def _pedido(self, imagens, instrucao, temperatura):
        return json.dumps(
            {
                "model": self.modelo,
                **({"temperature": 0} if temperatura else {}),
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "text", "text": instrucao}]
                        + [
                            {
                                "type": "image_url",
                                "image_url": {"url": "data:image/png;base64," + base64.b64encode(im).decode()},
                            }
                            for im in imagens
                        ],
                    }
                ],
            }
        ).encode()

    def ler(self, imagem: bytes, instrucao: str, extras: list[bytes] | None = None) -> RespostaIA:
        imagens = [imagem] + list(extras or [])
        temperatura = self._enviar_temperatura
        corpo = self._pedido(imagens, instrucao, temperatura)
        cab = {"Content-Type": "application/json", **self.cabecalhos}
        if self.chave:
            cab["Authorization"] = f"Bearer {self.chave}"
        for k in range(self.tentativas):
            restante = prazo_restante()
            if restante is not None and restante <= 0:
                raise PrazoEsgotado
            # com prazo, a chamada em curso é cortada quando ele vence: nada fica rodando depois da entrega
            timeout = self.timeout if restante is None else min(self.timeout, restante)
            try:
                with _ABRIDOR.open(urllib.request.Request(self.url, corpo, cab), timeout=timeout) as r:
                    d = json.loads(_ler_corpo(r, timeout))
                u = d.get("usage") or {}
                custo = u.get("cost")  # OpenRouter manda o custo da chamada; OpenAI e outros, não
                custo = float(custo) if isinstance(custo, int | float) and not isinstance(custo, bool) else None
                uso = Uso(
                    d.get("model", self.modelo),
                    u.get("prompt_tokens", 0),
                    u.get("completion_tokens", 0),
                    custo_usd=custo,
                )
                escolha = d["choices"][0]
                fim = escolha.get("finish_reason", "stop")  # há provedores que omitem o campo
                if fim == "length":
                    return RespostaIA("", uso, "resposta truncada da IA por limite de tokens")
                if fim == "content_filter":
                    return RespostaIA("", uso, "resposta filtrada pelo provedor")
                if fim != "stop":
                    return RespostaIA("", uso, "resposta interrompida pelo provedor")
                return RespostaIA(escolha["message"]["content"] or "", uso)
            except urllib.error.HTTPError as e:
                if e.code == 400 and temperatura and k + 1 < self.tentativas and _recusou_temperatura(e, timeout):
                    # Uma única repetição sem o parâmetro, dentro do teto. As próximas leituras já saem sem ele.
                    self._enviar_temperatura = temperatura = False
                    corpo = self._pedido(imagens, instrucao, temperatura)
                    continue
                if e.code != 429 and e.code < 500 or k == self.tentativas - 1:
                    raise
                _esperar(_retry_after(e.headers.get("Retry-After")) or min(30, 0.5 * 2**k), e)
            except (urllib.error.URLError, TimeoutError) as e:
                if (restante := prazo_restante()) is not None and restante <= 0:
                    raise PrazoEsgotado from e  # o timeout foi o do prazo, não falha do provedor
                if k == self.tentativas - 1:
                    raise
                _esperar(min(30, 0.5 * 2**k), e, sorteio=False)
        raise RuntimeError("inalcançável")


def _ler_corpo(r, timeout) -> bytes:
    """Corpo da resposta em blocos, até RESPOSTA_MAX. Com prazo, antes de cada bloco o socket espera só o que sobra
    dele: o provedor que manda aos poucos ou para no meio não segura a leitura (o timeout do socket vale por operação,
    não para o corpo)."""
    sock = getattr(getattr(getattr(r, "fp", None), "raw", None), "_sock", None)  # sem ele, fica o timeout inicial
    partes, lido = [], 0
    while True:
        if (restante := prazo_restante()) is not None:
            if restante <= 0:
                raise PrazoEsgotado
            if sock is not None and not r.isclosed():  # resposta já lida até o fim: o socket pode estar fechado
                try:
                    sock.settimeout(min(timeout, restante))
                except OSError:
                    sock = None  # o ajuste é só refinamento: sem ele, vale o timeout inicial, nunca uma falha
        if not (bloco := r.read1(64 * 1024)):
            return b"".join(partes)
        partes.append(bloco)
        if (lido := lido + len(bloco)) > RESPOSTA_MAX:
            raise RespostaGrande(f"resposta do provedor passou de {RESPOSTA_MAX // 2**20} MB")


def _esperar(segundos, erro, sorteio=True):
    """Espera antes de repetir, a menos que a espera passe do prazo: aí a nova tentativa não acontece."""
    if sorteio:  # só no 429/5xx, como antes: espalha as novas tentativas de quem levou limite ao mesmo tempo
        segundos += random.random() * 0.3
    if (restante := prazo_restante()) is not None and restante <= segundos:
        raise PrazoEsgotado from erro
    time.sleep(segundos)


class FuncaoLeitor:
    """Adapta uma função (imagem, instrução) ao Lince. Se aceitar `extras`, recebe também as demais partes do zoom."""

    def __init__(self, funcao: Callable[..., str], modelo: str = "funcao"):
        self.funcao, self.modelo = funcao, modelo
        try:
            inspect.signature(funcao).bind(b"", "", extras=None)
        except (TypeError, ValueError):
            self.aceita_extras = False
        else:
            self.aceita_extras = True

    def ler(self, imagem: bytes, instrucao: str, extras: list[bytes] | None = None) -> RespostaIA:
        if self.aceita_extras:
            return RespostaIA(self.funcao(imagem, instrucao, extras=extras), Uso(self.modelo))
        if extras:
            raise TypeError("a função não aceita imagens extras")
        return RespostaIA(self.funcao(imagem, instrucao), Uso(self.modelo))
