"""Projeção determinística por rótulo sobre o Markdown entregue. Sem execução de expressões do cliente."""

import json
import math
import re
from decimal import Decimal

from jsonschema import Draft202012Validator

# Projeção curta, sem aninhamento, regex nem referências. O arquivo inteiro continua disponível em Markdown.
CAMPOS_MAX = 64
ESQUEMA_MAX = 16_384
VALOR_MAX = 4096
_TIPOS = ("string", "boolean", "integer", "number")


def _rotulo(nome):
    return " ".join(nome.strip("* \t").casefold().split())


def validar_esquema(texto):
    """Um subconjunto de JSON Schema 2020-12 para objetos com propriedades escalares."""
    if not isinstance(texto, str) or len(texto) > ESQUEMA_MAX:
        raise ValueError
    esquema = json.loads(texto)
    if not isinstance(esquema, dict) or esquema.keys() - {"type", "properties", "required", "additionalProperties"}:
        raise ValueError
    props = esquema.get("properties")
    if esquema.get("type") != "object" or not isinstance(props, dict) or not 1 <= len(props) <= CAMPOS_MAX:
        raise ValueError
    if esquema.get("additionalProperties", False) is not False:
        raise ValueError
    obrigatorios = esquema.get("required", [])
    if not isinstance(obrigatorios, list) or any(not isinstance(k, str) or k not in props for k in obrigatorios):
        raise ValueError
    if len(set(obrigatorios)) != len(obrigatorios):
        raise ValueError
    rotulos = set()
    for nome, campo in props.items():
        if not isinstance(campo, dict) or campo.keys() - {"type", "title"} or campo.get("type") not in _TIPOS:
            raise ValueError
        titulo = campo.get("title", nome)
        for valor in (nome, titulo):
            if not isinstance(valor, str) or not valor.isprintable() or not _rotulo(valor) or len(valor) > 100:
                raise ValueError
        if _rotulo(titulo) in rotulos:
            raise ValueError
        rotulos.add(_rotulo(titulo))
    return esquema


def _valor(valor, tipo):
    if tipo == "string":
        return valor
    if tipo == "boolean":
        return {"sim": True, "não": False, "true": True, "false": False}.get(valor.casefold())
    # Não interpretar separador de milhar nem arredondar um número extenso.
    if not re.fullmatch(r"[+-]?[0-9]{1,15}", valor) and (
        tipo != "number" or not re.fullmatch(r"[+-]?[0-9]{1,15}[,.][0-9]{1,15}", valor)
    ):
        return None
    if "," not in valor and "." not in valor:
        return int(valor)
    if re.fullmatch(r"[+-]?[1-9][0-9]{0,2}[,.][0-9]{3}", valor):
        return None  # 1.234 pode ser milhar ou fração, dependendo da localidade
    d = Decimal(valor.replace(",", "."))
    f = float(d)
    return f if math.isfinite(f) and Decimal(str(f)) == d else None


def extrair(markdown, esquema):
    """Um campo por linha (rótulo e dois-pontos) ou por linha de tabela de duas colunas."""
    props = esquema["properties"]
    campos = {_rotulo(c.get("title", k)): k for k, c in props.items()}
    achados = {}
    for m in re.finditer(r"[^\r\n]+", markdown):
        base, linha = m.start(), m[0]
        if linha.startswith("|") and linha.count("|") == 3 and linha.rstrip().endswith("|"):
            _, nome, resto, _ = linha.split("|")
            pos = len(nome) + 2
        else:
            nome, sep, resto = linha.partition(":")
            if not sep:
                continue
            pos = len(nome) + 1
        if len(nome) > 200 or (k := campos.get(_rotulo(nome))) is None:
            continue
        valor = resto.strip()
        if k in achados or not valor or len(valor) > VALOR_MAX:
            achados[k] = None
            continue
        a = base + pos + len(resto) - len(resto.lstrip())
        convertido = _valor(valor, props[k]["type"])
        achados[k] = (convertido, [a, a + len(valor)]) if convertido is not None else None
    dados = {k: v[0] for k, v in achados.items() if v}
    fontes = {k: v[1] for k, v in achados.items() if v}
    pendentes = [
        f"campo {k}: ausente, ambíguo ou incompatível"
        for k in props
        if (k in achados or k in esquema.get("required", [])) and k not in dados
    ]
    if not Draft202012Validator(esquema).is_valid(dados):
        dados = None
    return {"dados": dados, "fontes": fontes}, pendentes
