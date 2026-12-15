"""Orquestrador: arquivo → extração nativa e roteamento → leituras pela IA (com cache) → markdown + metadados."""

import codecs
import contextvars
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import anydoc

from ._prazo import LIMITE, prazo_restante
from ._trava import PDFIUM
from .agrupamento import LADO, agrupar, distribuir_lotes, resposta_aproveitavel
from .blocos import blocos
from .cache import Cache, chave
from .conferencia_visual import avisos_transcricao, potencias
from .estrutura import indice, secoes
from .instrucoes import PROMPT_PADRAO, VERSAO_PROMPT, instrucao
from .limites import LADO_MAX_PX, TAREFAS_POR_DOCUMENTO, com_barras_normais, conferir_zip
from .metadados import metadados_arquivo
from .montagem import SAIDA_MAX, medir_alternativas, montar, partes_da_imagem, tamanho_da_saida
from .office import planejar_office
from .pagina_html import planejar_html, planejar_svg
from .pdf import PIXELS_IMAGEM_MAX, de_pe, pagina_visivel, planejar_pdf
from .pdf import imagens_das_paginas as paginas_em_png
from .protecao import DocumentoProtegido, aberto, formato_protegido
from .provedores import LeitorVisual
from .tipos import Cobertura, Plano, PrazoEsgotado, RespostaIA, Resultado, Uso

TEXTO = {".txt", ".md", ".json", ".yaml", ".yml", ".tex", ".xml"}
IMAGEM = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
HTML = {".html", ".htm"}
SVG = {".svg"}
OFFICE = {  # lidos pelo anydoc (com gráficos, fluxogramas e imagens à parte)
    ".docx",
    ".docm",
    ".doc",
    ".pptx",
    ".pptm",
    ".ppsx",
    ".ppsm",
    ".ppt",
    ".pps",
    ".pot",
    ".xlsx",
    ".xlsm",
    ".xls",
    ".xlsb",
    ".odt",
    ".ods",
    ".odp",
    ".rtf",
    ".epub",
    ".csv",
    ".tsv",
}
FORMATOS = frozenset({".pdf"} | IMAGEM | TEXTO | HTML | SVG | OFFICE)  # o que o Lince lê; a API recusa o resto com 415


class FormatoNaoSuportado(anydoc.UnsupportedError):
    """Formato que o Lince não lê. É um `anydoc.ConvertError`, como as demais falhas de conversão."""


try:  # a versão vem do pacote instalado (pyproject), carimbada pelos workflows de versão
    VERSAO = version("lince")
except PackageNotFoundError:  # rodando direto do código-fonte, sem instalar
    VERSAO = "0+fonte"


class Leitor:
    """Leitor único de documentos.

    ia:          modelo de visão da plataforma (opcional: sem IA, sai o nativo com as pendências marcadas).
    cache:       cache de leituras (opcional).
    ao_usar:     callback de custo, chamado a cada leitura (para o ledger da plataforma).
    agrupar:     junta recortes pequenos numa folha numerada (menos chamadas).
    max_leituras: teto de leituras pela IA por documento (o resto fica pendente, registrado).
    """

    def __init__(
        self,
        ia: LeitorVisual | None = None,
        cache: Cache | None = None,
        ao_usar: Callable[[Uso], None] | None = None,
        prompt: str = PROMPT_PADRAO,
        concorrencia: int = 8,
        agrupar: bool = True,
        max_leituras: int | None = None,
        esforco: str = "padrao",
    ):
        self.ia, self.cache, self.ao_usar, self.prompt = ia, cache, ao_usar, prompt
        self.concorrencia, self.agrupar, self.max_leituras = concorrencia, agrupar, max_leituras
        self.esforco = esforco  # "padrao" | "max": 2ª passada ampliada no que saiu ilegível/estimado

    # ------------------------------------------------------------------ planejamento
    def planejar(self, caminho: str | Path, pasta: str | Path) -> dict:
        return self._planejar(str(caminho), str(pasta))

    def _planejar(self, caminho, pasta):
        if formato := formato_protegido(caminho):  # nada é lido nem vai para a IA: quem chama pede a senha
            raise DocumentoProtegido(formato)
        os.makedirs(f"{pasta}/ia", exist_ok=True)
        nome_diz = os.path.splitext(caminho)[1].lower()
        if nome_diz not in (".pdf", *IMAGEM, *TEXTO, *HTML, *SVG) and zipfile.is_zipfile(caminho):
            conferir_zip(caminho)  # o pacote, antes de descompactar; `\\` nos nomes internos vira `/` numa cópia
            caminho = com_barras_normais(caminho, pasta)
        ext = _extensao_lida(caminho)
        if ext == ".pdf":  # nos processos de paralelo.py, ou em série com a trava da PDFium em vezes curtas
            plano = planejar_pdf(caminho, pasta)
        elif ext in IMAGEM:
            plano = _plano_imagem(caminho, pasta)
        elif ext in TEXTO:
            plano = {"tipo": "texto", "md": _texto(caminho), "tarefas": []}
        elif ext in HTML:
            plano = planejar_html(caminho, pasta)
        elif ext in SVG:
            plano = planejar_svg(caminho, pasta)
        else:  # Office, ODF, EPUB: o pacote já foi conferido no começo
            plano = planejar_office(caminho, pasta, ext)
        plano["arquivo"] = os.path.basename(caminho)
        plano["meta_arquivo"] = metadados_arquivo(caminho, ext)
        if plano.get("propriedades"):  # HTML, SVG e PDF já tiram as propriedades na leitura do corpo
            plano["meta_arquivo"]["propriedades"] = plano.pop("propriedades")
        if plano.get("abas_ocultas"):  # as do .ods saem da mesma passada que as tira do corpo
            plano["meta_arquivo"]["abas_ocultas"] = plano.pop("abas_ocultas")
        if plano.get("ilegiveis"):
            plano["meta_arquivo"].setdefault("partes_ilegiveis", []).extend(plano["ilegiveis"])
        if perfis := plano.pop("perfil_tabular", None):
            estrutura = plano["meta_arquivo"].setdefault("estrutura", {})
            visiveis = [a["nome"] for a in estrutura.get("abas", []) if not a["oculta"]]
            for p in perfis:  # aba única sai sem título no texto: o nome vem da estrutura do arquivo
                if p["aba"] is None and len(visiveis) == 1:
                    p["aba"] = visiveis[0]
            estrutura["perfil_tabular"] = perfis
        # a mesma imagem (logo em todo slide) é lida uma vez; faixas de uma imagem avulsa são partes dela, não cópias
        plano["iguais"] = _deduplicar(plano, pasta) if plano["tipo"] != "imagem" else {}
        plano["tarefas_originais"] = list(plano.get("tarefas", []))
        if self.agrupar and plano["tipo"] in ("pdf", "office"):
            plano["tarefas"], plano["lotes"] = agrupar(plano["tarefas"], pasta)
        with open(f"{pasta}/plano.json", "w", encoding="utf-8") as f:
            json.dump(plano, f, ensure_ascii=False)
        return plano

    # ------------------------------------------------------------------ leitura
    def ler(self, caminho: str | Path, prazo: float | None = None, senha: str | None = None) -> Resultado:
        """`prazo`: segundos, a partir de agora, para o documento (o chat lê com prazo; a base, sem). A extração
        nativa conta: no PDF, a página que começa depois do prazo entra só com o texto, e a faixa de páginas que não
        cabe nele não é lida (pendências registradas; a primeira faixa sempre entra).
        Nenhuma leitura pela IA começa depois do prazo, e a que está em curso no `OpenAICompativel` é cortada (com a
        folga da rede), sem novas tentativas: o que não coube vira a pendência "prazo esgotado" e o texto nativo sai
        completo. Provedor próprio lê o que sobra em `lince.prazo_restante()`.

        `senha`: abre o arquivo protegido por senha (PDF, Office, ODF), decifrado numa cópia temporária só para esta
        leitura; sem ela, o arquivo protegido levanta `DocumentoProtegido`, e com a senha errada, `SenhaIncorreta`. A
        senha não é guardada, e as leituras do documento protegido não entram no cache. No arquivo sem senha, é
        ignorada."""
        if prazo is not None and not (math.isfinite(prazo) and prazo > 0):
            raise ValueError("prazo precisa ser um número de segundos maior que zero")
        token = LIMITE.set(time.monotonic() + prazo if prazo is not None else None)
        try:
            return self._ler(caminho, senha)
        finally:
            LIMITE.reset(token)

    def _ler(self, caminho, senha):
        with tempfile.TemporaryDirectory(prefix="lince-") as pasta:
            caminho, protegido = _com_senha(caminho, senha, pasta)
            plano = self.planejar(caminho, pasta)
            cobertura = Cobertura(
                paginas=_paginas(plano),
                rotas={p["i"] + 1: p["rota"] for p in plano.get("paginas", [])},
            )
            cobertura.pendentes += plano.get("pendentes", [])
            if plano["tipo"] == "texto":
                return _com_estrutura(Resultado(plano["md"], plano.get("meta_arquivo", {}), cobertura), plano)
            tarefas = plano["tarefas"]
            if self.max_leituras is not None and len(tarefas) > self.max_leituras:
                cobertura.pendentes += [f"{t['id']}: teto de leituras" for t in tarefas[self.max_leituras :]]
                tarefas = tarefas[: self.max_leituras]
            respostas, usos, acertos_cache = self._ler_tarefas(
                plano, tarefas, pasta, cobertura, com_cache=not protegido
            )
            if self.esforco == "max" and self.ia is not None and plano["tipo"] == "pdf" and not _vencido():
                respostas = distribuir_lotes(plano, respostas)
                usos += self._segunda_passada(str(caminho), plano, respostas, cobertura, tarefas, acertos_cache)
            return _resultado(pasta, plano, respostas, cobertura, usos, conferir_vazias=self.ia is not None)

    # ------------------------------------------------------------------ em duas fases (a IA é de quem chama)
    def preparar(
        self,
        caminho: str | Path,
        prazo: float | None = None,
        senha: str | None = None,
        imagens_em: str | Path | None = None,
    ) -> Plano:
        """Fase 1: extrai o texto e devolve as leituras que a IA precisa fazer, sem chamar modelo nenhum. Quem chama
        lê cada `TarefaVisual` com o seu modelo (custo, roteamento, cache e cancelamento são dele) e passa as respostas
        para `concluir`. O teto `max_leituras` vale aqui: o que passar dele fica nas pendências, pelas páginas
        (`páginas 188–207: teto de 200 tarefas por documento`). `prazo` vale para a extração, como em `ler`: no PDF, a
        página que começa depois dele entra só com o texto, e a faixa que não cabe nele não é lida. `senha` abre o
        arquivo protegido, como em `ler`; o plano não a guarda, e `concluir` não a pede.

        `imagens_em`: uma pasta que já existe. A imagem de cada tarefa vai para `{id}.png` nela, em vez de ficar na
        memória (`TarefaVisual.imagem` sai vazia; a `chave` e os `tokens_estimados` são os mesmos): um documento com
        centenas de páginas escaneadas não segura todas as imagens de uma vez."""
        if prazo is not None and not (math.isfinite(prazo) and prazo > 0):
            raise ValueError("prazo precisa ser um número de segundos maior que zero")
        token = LIMITE.set(time.monotonic() + prazo if prazo is not None else None)
        try:
            return self._preparar(caminho, senha, imagens_em)
        finally:
            LIMITE.reset(token)

    def _preparar(self, caminho, senha, imagens_em=None):
        from PIL import Image

        from .tipos import TarefaVisual

        with tempfile.TemporaryDirectory(prefix="lince-") as pasta:
            caminho, _ = _com_senha(caminho, senha, pasta)
            plano = self.planejar(caminho, pasta)
            tarefas, pendentes = plano.get("tarefas", []), []
            faixas = len(tarefas) if plano["tipo"] == "imagem" else None
            if self.max_leituras is not None and len(tarefas) > self.max_leituras:
                motivo = f"teto de {_tarefas(self.max_leituras)} por documento"
                pendentes = pendencias_do_teto(tarefas[self.max_leituras :], plano, motivo)
                tarefas = plano["tarefas"] = tarefas[: self.max_leituras]
            visuais = []
            for t in tarefas:
                arquivo = f"{pasta}/ia/{t['id']}.png"
                img = Path(arquivo).read_bytes()
                instr = instrucao(t, self.prompt, faixas, localizacao=plano["tipo"] == "office")
                with Image.open(arquivo) as im:
                    w, h = im.size
                if imagens_em is not None:  # uma imagem por vez na memória
                    shutil.move(arquivo, os.path.join(imagens_em, f"{t['id']}.png"))
                pagina = t.get("pagina")
                visuais.append(
                    TarefaVisual(
                        id=t["id"],
                        tipo=t["modo"],
                        imagem=img if imagens_em is None else b"",
                        instrucao=instr,
                        chave=chave(img, instr, "", VERSAO_PROMPT),
                        tokens_estimados=round(w * h / 750 + len(instr) / 4),
                        pagina=pagina + 1 if isinstance(pagina, int) else None,
                        caixa=t.get("caixa"),
                        onde="" if t["modo"] in ("lote", "pagina") or pagina is not None else t.get("ancora", ""),
                        itens=[
                            {"n": it["n"], "tarefa": it["tarefa"], "tipo": it["modo"], "onde": it.get("ancora", "")}
                            for it in t.get("itens", [])
                        ],
                    )
                )
        return Plano(visuais, plano, pendentes)

    def concluir(self, plano: Plano, respostas: dict[str, str]) -> Resultado:
        """Fase 2: monta o resultado com as respostas de quem chamou ({id da tarefa: texto}). Tarefa sem resposta
        fica pendente ("sem resposta"), com o nativo no lugar; resposta a id que não está no plano é ignorada."""
        estado = json.loads(json.dumps(plano.estado))  # cópia: o mesmo plano pode ser concluído de novo
        ids = {t.id for t in plano.tarefas}
        respostas = {k: v for k, v in (respostas or {}).items() if k in ids and isinstance(v, str)}
        cobertura = Cobertura(
            paginas=_paginas(estado),
            rotas={p["i"] + 1: p["rota"] for p in estado.get("paginas", [])},
        )
        cobertura.pendentes += estado.get("pendentes", []) + list(plano.pendentes)
        cobertura.pendentes += [f"{t.id}: sem resposta" for t in plano.tarefas if t.id not in respostas]
        if estado["tipo"] == "texto":
            return _com_estrutura(Resultado(estado["md"], estado.get("meta_arquivo", {}), cobertura), estado)
        with tempfile.TemporaryDirectory(prefix="lince-") as pasta:
            with open(f"{pasta}/plano.json", "w", encoding="utf-8") as f:
                json.dump(estado, f, ensure_ascii=False)
            r = _resultado(pasta, estado, respostas, cobertura, [], conferir_vazias=True)
        # as leituras que entraram no texto: o teto de saída tira as outras, e a resposta vazia não entra
        fora = (": resultado grande demais", ": resposta vazia da IA")
        cortadas = {p.split(":", 1)[0] for p in cobertura.pendentes if p.endswith(fora)}
        cobertura.leituras_ia = len(respostas.keys() - cortadas)
        return r

    def _ler_tarefas(self, plano, tarefas, pasta, cobertura, com_cache=True):
        respostas, usos = {}, []
        acertos_cache = 0
        if not tarefas:
            return respostas, usos, acertos_cache
        if self.ia is None:
            cobertura.pendentes += [f"{t['id']}: sem modelo de visão configurado" for t in tarefas]
            return respostas, usos, acertos_cache
        faixas = len(plano["tarefas"]) if plano["tipo"] == "imagem" else None

        def um(t):
            if _vencido():
                raise PrazoEsgotado
            img = Path(f"{pasta}/ia/{t['id']}.png").read_bytes()
            instr = instrucao(t, self.prompt, faixas, localizacao=plano["tipo"] == "office")
            # a chave é o que muda a resposta: imagem, instrução, modelo e versão do prompt (não a versão do pacote,
            # senão cada release leria e pagaria tudo de novo)
            k = chave(img, instr, getattr(self.ia, "identidade", self.ia.modelo), VERSAO_PROMPT)
            if com_cache and (txt := self._cache_obter(k)) is not None and resposta_aproveitavel(plano, t["id"], txt):
                return RespostaIA(txt, Uso(self.ia.modelo, cache=True, tarefa=t["id"])), True
            r = self.ia.ler(img, instr)
            if com_cache and not getattr(r, "pendencia", None) and resposta_aproveitavel(plano, t["id"], r.texto):
                self._cache_guardar(k, r.texto)
            r.uso.tarefa = t["id"]
            return r, False

        with ThreadPoolExecutor(self.concorrencia) as ex:
            futuros = {ex.submit(contextvars.copy_context().run, um, t): t for t in tarefas}  # o prazo vai junto
            for f, t in futuros.items():
                try:
                    resp, veio_do_cache = f.result()
                except PrazoEsgotado:
                    cobertura.pendentes.append(f"{t['id']}: prazo esgotado")
                    continue
                except Exception as e:  # noqa: BLE001 — leitura falhou: o nativo segue, a pendência fica registrada
                    cobertura.pendentes.append(f"{t['id']}: {type(e).__name__}: {str(e)[:120]}")
                    continue
                acertos_cache += veio_do_cache
                uso = resp.uso
                if pendencia := getattr(resp, "pendencia", None):
                    cobertura.pendentes.append(f"{t['id']}: {pendencia}")
                else:
                    respostas[t["id"]] = resp.texto
                usos.append(uso)
                if uso.cache:
                    cobertura.leituras_cache += 1
                else:
                    cobertura.leituras_ia += 1
                if self.ao_usar:
                    self.ao_usar(uso)
        return respostas, usos, acertos_cache

    def _cache_obter(self, k):
        """Cache fora do ar (Redis caído, rede) não derruba a leitura: segue lendo pela IA, como sem cache."""
        if not self.cache:
            return None
        try:
            return self.cache.obter(k)
        except Exception as e:  # noqa: BLE001
            _avisar_cache(e)
            return None

    def _cache_guardar(self, k, texto):
        if not self.cache:
            return
        try:
            self.cache.guardar(k, texto)
        except Exception as e:  # noqa: BLE001
            _avisar_cache(e)

    # ------------------------------------------------------------------ esforço máximo
    def _segunda_passada(self, caminho, plano, R, cobertura, tarefas, acertos_cache):
        """Releitura ampliada (2–3x) do que saiu ilegível, estimado ou vazio, com a 1ª leitura como contexto."""
        import io

        import pypdfium2 as pdfium

        alvos = [t for t in plano.get("tarefas_originais", []) if "caixa" in t and _precisa_rever(R.get(t["id"], ""))]
        if self.max_leituras is not None:
            # Uma tentativa que falhou também pode ser cobrada. Só o cache devolve saldo.
            admitidos = {t["id"] for t in tarefas}
            admitidos.update(it["tarefa"] for t in tarefas for it in t.get("itens", []))
            saldo = max(0, self.max_leituras - len(tarefas) + acertos_cache)
            candidatos = [t for t in alvos if t["id"] in admitidos]
            cobertura.pendentes.extend(f"{t['id']}: teto de releituras ampliadas" for t in candidatos[saldo:])
            alvos = candidatos[:saldo]
        if not alvos:
            return []
        usos, preparados = [], []
        # A função de dois argumentos recebe a ampliação inteira em uma imagem, na mesma chamada.
        dividir = getattr(self.ia, "aceita_extras", True)
        with PDFIUM:  # aberto uma vez só: um PDF danificado não reconstrói a tabela de referências a cada recorte
            doc = pdfium.PdfDocument(caminho)
        try:
            for t in alvos:  # renderizar em 4–8x custa: para assim que o prazo vence
                if _vencido():
                    break
                with PDFIUM:  # uma renderização por vez: outro PDF entra entre elas (a trava é justa)
                    img = _ampliada(doc, t)
                preparados.append((t, _recortes_ampliados(img, io, dividir)))  # o recorte e o PNG, fora da trava
        finally:
            with PDFIUM:  # fechado dentro da trava, mesmo com exceção: o finalizador da PDFium não roda fora dela
                doc.close()

        def um(item):
            if _vencido():
                raise PrazoEsgotado
            t, partes = item
            instr = instrucao(t, self.prompt) + (
                f"\n\nSEGUNDA LEITURA, com resolução maior, em {len(partes)} parte(s) na ordem de leitura."
                " Primeira leitura do mesmo trecho:\n<<<\n" + R.get(t["id"], "")[:6000] + "\n>>>\n"
                "Devolva a leitura COMPLETA e corrigida: resolva os trechos [ilegível] e os valores ≈ que agora"
                " estiverem legíveis; o que continuar ilegível fica [ilegível]. Não invente."
            )
            resp = self.ia.ler(partes[0], instr, extras=partes[1:])
            resp.uso.tarefa = t["id"] + ":zoom"
            return resp

        relidos = 0
        with ThreadPoolExecutor(self.concorrencia) as ex:
            futuros = {ex.submit(contextvars.copy_context().run, um, item): item[0]["id"] for item in preparados}
            for f, tid in futuros.items():
                try:
                    resp = f.result()
                except PrazoEsgotado:
                    continue  # a 1ª leitura fica valendo
                except Exception as e:  # noqa: BLE001 — a 1ª leitura fica valendo
                    cobertura.pendentes.append(f"{tid}:zoom: {type(e).__name__}: {str(e)[:100]}")
                    continue
                if pendencia := getattr(resp, "pendencia", None):
                    cobertura.pendentes.append(f"{resp.uso.tarefa}: {pendencia}")
                elif resp.texto.strip():
                    R[tid] = resp.texto
                else:
                    cobertura.pendentes.append(f"{resp.uso.tarefa}: resposta vazia da IA")
                usos.append(resp.uso)
                cobertura.leituras_ia += 1
                relidos += 1
                if self.ao_usar:
                    self.ao_usar(resp.uso)
        cobertura.rotas["segunda_passada"] = relidos
        return usos


def _ampliada(doc, t):
    """A caixa da tarefa renderizada em 2–3x a resolução da 1ª leitura (no máximo LADO_MAX_PX) e convertida pelo
    Pillow: uma cópia, que não depende mais da PDFium. Chamar com a trava; a página vale pela mesma caixa da 1ª
    leitura e é fechada aqui."""
    page = pagina_visivel(doc, t["pagina"])
    try:
        W, H = page.get_size()
        l, b, r, tp = t["caixa"]
        l, b, r, tp = max(0, l), max(0, b), min(W, r), min(H, tp)
        lado = max(r - l, tp - b) or 1
        esc = min(min(8.0, max(4.0, 3000 / lado)), LADO_MAX_PX / lado)
        img = page.render(scale=esc, crop=(l, b, W - r, H - tp)).to_pil().convert("RGB")
        return de_pe(img, page.rotacao_exibida)  # de pé, como a página é exibida
    finally:
        page.close()


def _recortes_ampliados(img, io, dividir):
    """O recorte ampliado (`_ampliada`) fatiado para caber no limite do provedor, em PNG. Sem a PDFium: roda fora da
    trava."""
    if not dividir:
        buf = io.BytesIO()
        img.save(buf, "PNG")
        return [buf.getvalue()]
    partes, n = [], max(1, -(-max(img.width, img.height) // 1500))
    for k in range(n):
        if img.height >= img.width:
            pedaco = img.crop(
                (0, max(0, k * img.height // n - 40), img.width, min(img.height, (k + 1) * img.height // n + 40))
            )
        else:
            pedaco = img.crop(
                (max(0, k * img.width // n - 40), 0, min(img.width, (k + 1) * img.width // n + 40), img.height)
            )
        buf = io.BytesIO()
        pedaco.save(buf, "PNG")
        partes.append(buf.getvalue())
    return partes


def _precisa_rever(txt):
    return (not txt.strip()) or "[ilegível]" in txt or "[illegible]" in txt or txt.count("≈") >= 2


def _extensao_lida(caminho: str) -> str:
    """A extensão que decide a leitura. Fora da lista, o conteúdo decide (marcador do formato: PDF, RTF, OLE, pacote
    Office ou ODF); sem marcador conhecido, o formato não é suportado."""
    ext = os.path.splitext(caminho)[1].lower()
    if ext in OFFICE:
        return _planilha_pelo_conteudo(caminho, ext) or ext
    if ext in FORMATOS:
        return ext
    if zipfile.is_zipfile(caminho):  # a detecção abre o pacote: conferido antes de qualquer descompactação
        conferir_zip(caminho)
    with open(caminho, "rb") as f:
        detectado = anydoc.format_from_bytes(f.read())
    if detectado is None:
        raise FormatoNaoSuportado(f"formato {ext or '(sem extensão)'} não suportado")
    return f".{detectado}"


def _planilha_pelo_conteudo(caminho: str, ext: str) -> str | None:
    """A planilha gravada com o nome de outro formato (um .ods chamado .docx, um .xls chamado .doc) é lida como a
    planilha que é: o leitor do corpo segue o conteúdo, e a separação das abas ocultas tem de seguir também."""
    if zipfile.is_zipfile(caminho):  # a detecção abre o pacote: conferido antes de qualquer descompactação
        conferir_zip(caminho)
    with open(caminho, "rb") as f:
        detectado = anydoc.format_from_bytes(f.read())  # o mesmo critério do leitor do corpo
    if detectado == "ods":
        return None if ext == ".ods" else ".ods"
    if detectado != "xlsx":
        return None
    import olefile

    # o anydoc chama de "xlsx" também o .xls e o .xlsb; o OLE vem antes, porque um .xls com um zip embutido também
    # parece zip
    if olefile.isOleFile(caminho):
        return None if ext == ".xls" else ".xls"
    if _livro_binario(caminho):
        return None if ext == ".xlsb" else ".xlsb"
    return None if ext in (".xlsx", ".xlsm") else ".xlsx"


def _livro_binario(caminho: str) -> bool:
    """Se o livro do pacote é o binário do .xlsb, pelo conteúdo da parte que o _rels/.rels aponta (o que o leitor do
    corpo segue): o XML começa por "<" (depois do BOM e de espaço), o BIFF12 não. Uma parte .bin a mais, ou o XML
    gravado com o nome .bin, não fazem do .xlsx um .xlsb. Sem relação, pelas partes: o livro binário e nenhum em
    XML."""
    from .office import livros_do_pacote

    with zipfile.ZipFile(caminho) as z:
        nomes = set(z.namelist())
        lugares = [p for p in livros_do_pacote(z, nomes) if p in nomes] or (
            ["xl/workbook.bin"] if "xl/workbook.bin" in nomes else []
        )
        inicios = []
        for lugar in lugares:
            with z.open(lugar) as parte:
                inicios.append(parte.read(64))
    # binário só se nenhuma das partes que podem ser o livro é XML (o XML em UTF-16 começa pelo BOM)
    return bool(inicios) and not any(
        i[:2] in (b"\xff\xfe", b"\xfe\xff") or i.removeprefix(b"\xef\xbb\xbf").lstrip(b" \t\r\n").startswith(b"<")
        for i in inicios
    )


def _avisar_cache(e):
    logging.getLogger("lince").warning("cache indisponível, lendo sem ele: %s: %s", type(e).__name__, str(e)[:200])


def _resultado(pasta, plano, respostas, cobertura, usos, conferir_vazias):
    """O fim da leitura, igual com a IA do Lince ou com a de quem chama: pendência de resposta vazia, montagem do
    texto e dos metadados, estrutura."""

    pendencias_montagem = []
    posicoes = {}  # onde ficou cada leitura no texto da última montagem, para os blocos da estrutura

    def montado(respostas):  # o texto e os metadados com estas respostas
        pendencias_montagem.clear()
        posicoes.clear()
        if plano["tipo"] == "imagem":
            md = "\n\n".join(partes_da_imagem(plano, respostas))
            return md, dict(plano.get("meta_arquivo") or {})
        md = montar(pasta, respostas, pendencias_montagem, posicoes)
        return md, json.loads(Path(f"{pasta}/metadados.json").read_text(encoding="utf-8"))

    posicao = {t["id"]: k for k, t in enumerate(plano.get("tarefas", []))}
    ordem = sorted(respostas, key=lambda tid: posicao.get(tid, len(posicao)))  # a ordem do plano
    medidas = {}  # o texto de cada resposta é medido uma vez na busca do que cabe
    cabem = len(ordem)
    if respostas and plano["tipo"] == "office" and plano.get("alt_das_tarefas"):
        _, cabem = medir_alternativas(plano, respostas, ordem, SAIDA_MAX)
    elif respostas and tamanho_da_saida(plano, respostas, medidas) > SAIDA_MAX:
        # acima do teto de saída, entram as leituras que cabem, na ordem do plano; as outras ficam pendentes, com o
        # motivo, e o texto nativo sai inteiro no lugar delas. A busca é binária: o tamanho só cresce com cada leitura
        cabem, sobra = 0, len(ordem)
        while cabem + 1 < sobra:
            meio = (cabem + sobra) // 2
            prefixo = {tid: respostas[tid] for tid in ordem[:meio]}
            if tamanho_da_saida(plano, prefixo, medidas) <= SAIDA_MAX:
                cabem = meio
            else:
                sobra = meio
    if cabem < len(ordem):
        cobertura.pendentes += [f"{tid}: resultado grande demais" for tid in ordem[cabem:]]
        ordem = ordem[:cabem]
        respostas = {tid: respostas[tid] for tid in ordem}
    md, meta = montado(respostas)
    if respostas and len(md) > SAIDA_MAX:
        # a conta errou e as leituras passaram do teto assim mesmo: o teto vale, e sai só o texto nativo
        cobertura.pendentes += [f"{tid}: resultado grande demais" for tid in ordem]
        respostas = {}
        md, meta = montado(respostas)
    cobertura.pendentes.extend(pendencias_montagem)
    if conferir_vazias:  # resposta vazia não pode virar lacuna silenciosa no documento
        lidos = distribuir_lotes(plano, respostas)
        ja = {p.split(":", 1)[0] for p in cobertura.pendentes}
        # item de um lote que já tem pendência (erro, prazo, sem resposta) não é "resposta vazia"
        ja |= {tid for lid, itens in (plano.get("lotes") or {}).items() if lid in ja for _, tid in itens}
        cobertura.pendentes += [
            f"{t['id']}: resposta vazia da IA"
            for t in (plano["tarefas"] if plano["tipo"] == "imagem" else plano.get("tarefas_originais", []))
            if t["id"] not in ja and not str(lidos.get(t["id"], "")).strip()
        ]
    if plano["tipo"] == "imagem" and plano.get("paginas_total", 1) > 1:
        paginas = {t["id"]: t["pagina"] + 1 for t in plano["tarefas"] if "pagina" in t}
        for i, p in enumerate(cobertura.pendentes):
            tid, _, motivo = p.partition(": ")
            if tid in paginas:
                cobertura.pendentes[i] = f"{tid}: página {paginas[tid]}: {motivo}"
    r = _com_estrutura(Resultado(md, meta, cobertura, usos), plano)
    lidos = distribuir_lotes(plano, respostas)
    if imagens := _imagens(plano, lidos):
        r.estrutura["imagens"] = imagens
    por_tarefa = {}
    if plano["tipo"] == "pdf" and (visuais := _paginas_visuais(plano, lidos, cobertura.pendentes, por_tarefa)):
        r.estrutura["paginas_visuais"] = visuais
    if posicoes.get("leituras") is not None:  # sem as posições confirmadas, a lista sairia com trechos errados
        try:
            lista, cortada, sem_caixas = blocos(
                r.markdown,
                plano,
                lidos,
                posicoes["leituras"],
                posicoes.get("bordas"),
                r.estrutura,
                posicoes.get("extras"),
            )
        except Exception as e:  # noqa: BLE001 — a lista é complemento da estrutura: sem ela, a leitura segue igual
            logging.getLogger("lince").warning(
                "blocos da estrutura não montados: %s: %s", type(e).__name__, str(e)[:200]
            )
        else:
            for bloco in lista:
                if avisos := por_tarefa.get(bloco.get("tarefa")):
                    bloco["conferencias"] = avisos
            r.estrutura["blocos"] = lista
            if cortada:
                r.estrutura["blocos_cortados"] = True
            if sem_caixas:
                r.estrutura["caixas_cortadas"] = True
    return r


_MOTIVO_PAGINA = {"escaneada": "escaneada", "texto nativo corrompido": "texto_corrompido"}  # o resto é matemática


def _paginas_visuais(plano, lidos, pendentes=None, por_tarefa=None) -> list[dict]:
    """As páginas do PDF em que o Markdown traz uma transcrição feita pela IA no lugar do que se vê, para quem
    responde decidir quando mandar a imagem da página ao modelo: o que havia nela (`conteudo`: imagem, desenho,
    tabela, fórmula, ou a página inteira escaneada, de texto corrompido ou de matemática densa) e o que a leitura
    deixou de garantir (`alertas`: valor estimado com ≈ fora de fórmula, trecho ilegível, leitura que não veio). Toda
    posição conta, inclusive a da imagem repetida, com a leitura de quem a leu. Página nativa sem figura fica de fora:
    o texto dela é o do arquivo."""
    iguais = plano.get("iguais", {})
    originais = {t["id"]: t for t in plano.get("tarefas_originais", [])}
    por_pagina = {}
    referencias = {p["i"]: p["potencias_visiveis"] for p in plano.get("paginas", []) if p.get("potencias_visiveis")}
    for posicao in plano.get("posicoes", []):
        if not isinstance(posicao.get("pagina"), int):
            continue
        leitor = iguais.get(posicao["id"], posicao["id"])
        numero = posicao["pagina"] + 1
        conteudo, alertas, conferencias = por_pagina.setdefault(numero, (set(), set(), set()))
        if posicao["modo"] == "pagina":
            conteudo.add(_MOTIVO_PAGINA.get(originais.get(leitor, {}).get("motivo", ""), "matematica"))
        else:
            conteudo.add(posicao["modo"])
        texto = str(lidos.get(leitor, ""))
        if not texto.strip():
            alertas.add("nao_lida")
        else:
            ancora = originais.get(leitor, {}).get("ancora", "")
            ref = referencias.get(posicao["pagina"]) if posicao["modo"] == "pagina" else potencias(ancora)
            linhas = originais.get(leitor, {}).get("linhas_campos", "")
            for alerta, motivo in avisos_transcricao(texto, ancora, ref, linhas=linhas).items():
                if por_tarefa is not None:
                    por_tarefa.setdefault(posicao["id"], []).append(alerta)
                if pendentes is not None:
                    pendentes.append(f"página {numero}, {leitor}: {motivo}")
                # O enum de conferências da página é fechado no contrato v1. Os novos motivos
                # ficam no bloco correspondente e na pendência que já identifica a página.
                if alerta in ("expoente_divergente", "condicao_visual"):
                    conferencias.add(alerta)
            if "≈" in texto and posicao["modo"] != "formula":  # na fórmula, ≈ é o símbolo, não estimativa
                alertas.add("estimado")
            if "[ilegível]" in texto or "[illegible]" in texto:
                alertas.add("ilegivel")
    return [
        {"pagina": n, "conteudo": sorted(c)}
        | ({"alertas": sorted(a)} if a else {})
        | ({"conferencias": sorted(v)} if v else {})
        for n, (c, a, v) in sorted(por_pagina.items())
    ]


def _deduplicar(plano, pasta) -> dict[str, str]:
    """Tira das tarefas a repetição exata (mesma imagem, mesmo tipo de leitura) e devolve {repetida: a que lê}; a
    montagem põe a mesma leitura em cada lugar. Guarda em `posicoes` onde cada uma estava, para a estrutura."""
    import hashlib

    vistas, iguais, unicas = {}, {}, []
    plano["posicoes"] = [
        {k: t[k] for k in ("id", "modo", "pagina", "caixa") if t.get(k) is not None}
        | ({"onde": t.get("ancora", "")} if plano["tipo"] != "pdf" else {})
        for t in plano.get("tarefas", [])
    ]
    for t in plano.get("tarefas", []):
        h = hashlib.sha256(t["modo"].encode() + Path(f"{pasta}/ia/{t['id']}.png").read_bytes()).digest()
        if h in vistas:
            iguais[t["id"]] = vistas[h]
        else:
            vistas[h] = t["id"]
            unicas.append(t)
    plano["tarefas"] = unicas
    return iguais


def _imagens(plano, lidos) -> list[dict]:
    """Onde está cada leitura visual (página e caixa no PDF; slide e lugar no Office e no HTML), qual tarefa a leu e
    se ela foi lida. Página escaneada inteira fica de fora: ela já está em `paginas` e nas rotas da cobertura."""
    iguais = plano.get("iguais", {})
    posicoes = {p["id"]: p for p in plano.get("posicoes", [])}
    out = []

    def item(tid, extra=None):
        p = posicoes.get(tid, {"id": tid})
        if p.get("modo") == "pagina":
            return
        leitor = iguais.get(tid, tid)
        out.append(
            {"tarefa": tid, "tipo": p.get("modo", "imagem"), "lida_por": leitor,
             "lida": bool(str(lidos.get(leitor, "")).strip())}
            | ({"pagina": p["pagina"] + 1} if isinstance(p.get("pagina"), int) else {})
            | ({"caixa": p["caixa"]} if p.get("caixa") else {})
            | ({"onde": p["onde"]} if p.get("onde") else {})
            | (extra or {})
        )  # fmt: skip

    if plano["tipo"] == "pdf":
        for p in plano.get("posicoes", []):
            item(p["id"])
        return out
    ids = {t["id"] for t in plano.get("tarefas_originais", [])} | set(iguais)  # a marca que o texto imita não conta
    slide = None
    for k, pedaco in enumerate([plano.get("md", "")] + list(plano.get("extras", []))):
        for m in re.finditer(r"(?m)^<!-- slide (\d+) -->$|\{\{IA:(\w+)\}\}", pedaco):
            if m.group(1):
                slide = int(m.group(1))
            elif m.group(2) in ids:
                item(m.group(2), {"slide": slide} if slide is not None and k == 0 else None)
    return out


def _com_estrutura(r: Resultado, plano) -> Resultado:
    """Tira a estrutura dos metadados (onde a extração a deixa) e completa com páginas e seções do Markdown."""
    r.estrutura = dict(r.metadados.pop("estrutura", None) or {})
    if plano["tipo"] == "pdf":
        r.estrutura["paginas"] = r.cobertura.paginas
    r.estrutura.update(secoes(r.markdown, pdf=plano["tipo"] == "pdf", apresentacao=bool(plano.get("slides"))))
    if plano["tipo"] == "pdf" and (
        mapa := indice(r.markdown, r.estrutura, plano.get("sumario"), bool(plano.get("sumario_cortado")))
    ):
        r.estrutura["indice"] = mapa
    return r


def _paginas(plano) -> int:
    """Páginas do documento, inclusive as que o prazo ou o teto deixaram sem ler (estão nas pendências)."""
    total = plano.get("paginas_total")
    return total if isinstance(total, int) and total > 0 else len(plano.get("paginas", [])) or 1


def _vencido() -> bool:
    return (restante := prazo_restante()) is not None and restante <= 0


def ler(caminho: str | Path, prazo: float | None = None, senha: str | None = None, **opcoes) -> Resultado:
    """Atalho: `lince.ler("arquivo.pdf", ia=OpenAICompativel(...))`."""
    return Leitor(**opcoes).ler(caminho, prazo=prazo, senha=senha)


def _tarefas(n) -> str:
    return f"{n} tarefa" if n == 1 else f"{n} tarefas"


def pendencias_do_teto(cortadas, plano, motivo) -> list[str]:
    """As pendências das tarefas que passaram de um teto, pelas páginas que elas leriam: `páginas 188–207: {motivo}`
    (faixas emendadas; o lote, pelas páginas dos recortes dele). O detalhe ampliado de uma figura de página escaneada,
    que é complemento da página lida, fica à parte: `página 12: detalhe ampliado não lido ({motivo})`. A tarefa sem
    página (Office, HTML, imagem avulsa) fica pelo id. `cortadas`: as tarefas do plano (`id`, `modo`, `pagina` a
    partir de 0, `itens` com `tarefa`, `detalhe`)."""
    originais = {t["id"]: t for t in plano.get("tarefas_originais", [])}
    paginas, detalhes, sem_pagina = set(), set(), []
    for t in cortadas:
        if t.get("modo") == "lote":
            delas = [originais.get(it["tarefa"], {}).get("pagina") for it in t.get("itens", [])]
        else:
            delas = [t.get("pagina")]
        delas = [p for p in delas if isinstance(p, int)]
        if delas:
            (detalhes if t.get("detalhe") else paginas).update(delas)
        else:
            sem_pagina.append(t["id"])

    def faixas(numeros):
        saida = []
        for p in sorted(numeros):
            if saida and saida[-1][1] == p - 1:
                saida[-1][1] = p
            else:
                saida.append([p, p])
        return [f"página {a + 1}" if a == b else f"páginas {a + 1}–{b + 1}" for a, b in saida]

    return (
        [f"{f}: {motivo}" for f in faixas(paginas)]
        + [f"{f}: detalhe ampliado não lido ({motivo})" for f in faixas(detalhes)]
        + [f"{i}: {motivo}" for i in sem_pagina]
    )


def _com_senha(caminho, senha, pasta) -> tuple[str, bool]:
    """O arquivo a ler e se ele estava protegido. Com senha, o protegido é decifrado numa subpasta da leitura (apagada
    com ela, com o mesmo nome do arquivo); sem senha, a detecção do `planejar` é que recusa."""
    if senha is None:
        return str(caminho), False
    lido = aberto(caminho, senha, os.path.join(pasta, "aberto"))
    return lido, lido != str(caminho)


def imagens_das_paginas(
    caminho: str | Path,
    paginas,
    lado: int = 1568,
    senha: str | None = None,
    prazo: float | None = None,
    *,
    regiao: tuple[float, float, float, float] | None = None,
) -> dict[int, bytes]:
    """As páginas pedidas do PDF (lista de números a partir de 1) em PNG, de pé, com o maior lado em `lado` pixels,
    para quem responde ler a página original na hora da pergunta (as de `estrutura.paginas_visuais`, onde o Markdown
    traz a transcrição de um gráfico, de uma figura ou de um scan). Com `regiao=(x0, y0, x1, y1)`, lê diretamente
    do PDF a mesma área normalizada das páginas, de cima para baixo, na orientação exibida. Com senha, o PDF é
    decifrado numa pasta temporária, apagada no fim; protegido sem senha levanta `DocumentoProtegido`, como na leitura.
    Pedido fora dos tetos (páginas, lado, pixels da chamada, página pesada demais ou que não abre) levanta ValueError;
    com `prazo` (segundos), a página que começaria depois dele levanta `PrazoEsgotado`."""
    if _extensao_lida(str(caminho)) != ".pdf":
        raise FormatoNaoSuportado("imagens das páginas só de PDF")
    if prazo is not None and not (math.isfinite(prazo) and prazo > 0):
        raise ValueError("prazo precisa ser um número de segundos maior que zero")
    token = LIMITE.set(time.monotonic() + prazo if prazo is not None else None)
    try:
        with tempfile.TemporaryDirectory(prefix="lince-") as pasta:
            lido, _ = _com_senha(caminho, senha, pasta)
            if senha is None and (formato := formato_protegido(lido)):
                raise DocumentoProtegido(formato)
            return paginas_em_png(lido, paginas, lado, regiao=regiao)
    finally:
        LIMITE.reset(token)


def _texto(caminho):
    raw = Path(caminho).read_bytes()
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return raw.decode("utf-32", errors="replace")
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    for cod in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return raw.decode(cod)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _plano_imagem(caminho, pasta):
    """Imagem avulsa: faixas que cabem no limite do provedor (imagem alta não é reduzida até ficar ilegível)."""
    from PIL import Image, ImageOps

    tarefas, pendentes = [], []
    pixels = pagina = 0
    with Image.open(caminho) as origem:
        formato = origem.format
        animacao = formato in ("GIF", "WEBP") and origem.is_animated
        multipagina = animacao or (formato == "TIFF" and origem.is_animated)
        if formato == "JPEG":
            ImageOps.exif_transpose(origem, in_place=True)
        while True:
            if animacao and _vencido():
                pendentes.append(f"contagem de {formato} interrompida após {pagina} quadros: prazo esgotado")
                break
            if multipagina and not animacao and (_vencido() or pagina >= TAREFAS_POR_DOCUMENTO):
                motivo = "prazo esgotado" if _vencido() else f"teto de páginas {formato}"
                pagina += 1
                pendentes.append(f"a partir da página {pagina}: {motivo} (contagem do {formato} interrompida)")
                break
            try:
                origem.seek(pagina)
            except (OSError, EOFError, SyntaxError, ValueError, Image.DecompressionBombError) as erro:
                if animacao and isinstance(erro, EOFError):
                    break
                if not multipagina:
                    raise
                pagina += 1
                pendentes.append(f"a partir da página {pagina}: diretório {formato} ilegível ({type(erro).__name__})")
                break
            pagina += 1
            ultima = not multipagina or (formato == "TIFF" and not origem.tag_v2.next)
            w, h = origem.size
            alt = h if max(w, h) <= LADO else min(h, int(w * 0.75)) or h
            numero = (h + alt - 1) // alt
            pixels += w * h
            if multipagina and (
                pagina > TAREFAS_POR_DOCUMENTO
                or pixels > PIXELS_IMAGEM_MAX
                or len(tarefas) + numero > TAREFAS_POR_DOCUMENTO
            ):
                pendentes.append(
                    f"a partir da página {pagina}: teto de extração de imagens {formato} (contagem interrompida)"
                )
                break
            try:
                quadro = origem.convert("RGB")
            except (OSError, EOFError, SyntaxError, ValueError, Image.DecompressionBombError) as erro:
                if not multipagina:
                    raise
                pendentes.append(f"página {pagina}: quadro {formato} ilegível ({type(erro).__name__})")
            else:
                with quadro as im:
                    for n, y in enumerate(range(0, h, alt), 1):
                        if multipagina and _vencido():
                            pendentes.append(f"a partir da página {pagina}: prazo esgotado (contagem interrompida)")
                            return {
                                "tipo": "imagem",
                                "tarefas": tarefas,
                                "paginas_total": pagina,
                                "pendentes": pendentes,
                            }
                        tid = f"faixa{len(tarefas) + 1}"
                        im.crop((0, max(0, y - 40), w, min(h, y + alt))).save(f"{pasta}/ia/{tid}.png")
                        tarefa = {"id": tid, "modo": "pagina", "ancora": ""}
                        if multipagina:
                            tarefa.update(pagina=pagina - 1, faixa=n, faixas_na_pagina=numero, formato_quadro=formato)
                        tarefas.append(tarefa)
            if ultima:
                break
    return {"tipo": "imagem", "tarefas": tarefas, "paginas_total": pagina, "pendentes": pendentes}
