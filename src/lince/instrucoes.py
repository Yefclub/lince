"""Instrução de cada leitura: prompt versionado + tipo do recorte + texto nativo como âncora."""

from importlib.resources import files

PROMPT_PADRAO = files("lince").joinpath("prompts/leitura.md").read_text(encoding="utf-8")
VERSAO_PROMPT = "leitura-v14"

MODOS = {
    "pagina": "Página inteira de documento: transcreva tudo, na ordem de leitura.",
    "imagem": "Recorte de imagem dentro de um documento.",
    "desenho": (
        "Recorte de desenho vetorial: pode ser GRÁFICO, DIAGRAMA ou TABELA desenhada — identifique e siga"
        " a regra do tipo. Os números do texto nativo abaixo são exatos: use-os nos rótulos e células."
    ),
    "tabela": (
        "Recorte de uma TABELA: reconstrua a estrutura exata (cabeçalhos, células mescladas, cada valor"
        " na sua célula). O texto nativo abaixo tem os valores certos, mas a estrutura pode estar errada."
    ),
    "formula": (
        "Recorte de FÓRMULA(S) escritas no documento: transcreva cada fórmula em LaTeX ($$ … $$), com a"
        " numeração e o texto que estiver junto. O texto nativo abaixo traz os símbolos, mas embaralhados."
    ),
}

# A nota que o recorte chama com número sobrescrito fica fora dele, quase sempre no rodapé da página.
NOTAS = (
    "NOTAS de rodapé que o recorte{} chama pelo número sobrescrito. Elas estão fora da imagem e já ficam no documento:"
    " não as copie; mantenha a chamada e use a nota só para entender o que ela marca:"
)

# O título da seção fica fora do recorte quando há prosa entre ele e o desenho.
TITULO = (
    "TÍTULO DA SEÇÃO acima do recorte{}, fora da imagem (é o título do gráfico quando a imagem não traz um;"
    " não transcreva como texto do recorte):"
)


def instrucao(
    t: dict, prompt: str = PROMPT_PADRAO, total_faixas: int | None = None, *, localizacao: bool = False
) -> str:
    # No Office e no HTML, a âncora localiza a figura no documento. Só no PDF ela é texto extraído do recorte.
    if localizacao:
        prompt += (
            "\n\nDescreva apenas o que está visível em cada imagem. Quando houver formas sem texto,"
            " descreva as formas e as cores em uma frase."
        )
    if t["modo"] == "lote":
        out = prompt + (
            f"\n\nEsta imagem reúne {len(t['itens'])} recortes do MESMO documento, cada um com um número"
            " em vermelho no canto. Leia cada recorte separadamente, com as regras acima, e responda"
            ' SOMENTE um JSON: {"1": "markdown do recorte 1", "2": "..."}. Recorte sem conteúdo'
            " vira string vazia. Não misture o conteúdo de um recorte com o de outro."
        )
        for it in t["itens"]:
            if it.get("titulo"):
                out += "\n\n" + TITULO.format(f" {it['n']}") + f"\n<<<\n{it['titulo']}\n>>>"
            if it.get("notas"):
                out += "\n\n" + NOTAS.format(f" {it['n']}") + "\n<<<\n" + "\n".join(it["notas"]) + "\n>>>"
            if it.get("ancora") and not localizacao:
                out += f"\n\nTEXTO NATIVO do recorte {it['n']}:\n<<<\n{it['ancora']}\n>>>"
        return out
    out = prompt + f"\n\nTipo do recorte: {MODOS.get(t['modo'], 'Imagem dentro de um documento.')}"
    if t.get("detalhe"):
        out += (
            "\n\nDetalhe ampliado de uma figura de página escaneada. A página inteira, com esta figura, vai em outra"
            " leitura, e esta complementa aquela: descreva a figura (diagrama, gráfico, mapa, foto) com o que só a"
            " ampliação deixa ler, como rótulos, valores e legendas. Não transcreva de novo a prosa nem tabela de"
            " texto que apareçam no recorte."
        )
    if t.get("vista_inteira"):
        out += (
            "\n\nO recorte pode reunir vários painéis lado a lado (mapas de detalhe, quadros): transcreva um painel"
            " de cada vez, da esquerda para a direita, cada um com o seu título."
        )
    if t.get("titulo"):
        out += f"\n\n{TITULO.format('')}\n<<<\n{t['titulo']}\n>>>"
    if t.get("notas"):
        out += f"\n\n{NOTAS.format('')}\n<<<\n" + "\n".join(t["notas"]) + "\n>>>"
    if t.get("texto_fica"):
        out += (
            "\n\nO texto nativo abaixo está por cima da imagem e já fica no documento, fora desta leitura: não o"
            " transcreva de novo; ele serve só para a grafia de um nome ou número que a imagem também traga. Escreva"
            " só o que a imagem tem além dele (título ou texto desenhado, rótulos, números) e descreva a imagem."
        )
    if t.get("ancora") and not localizacao:
        out += "\n\nTEXTO NATIVO do mesmo trecho (use para grafia e números):\n<<<\n" + t["ancora"] + "\n>>>"
    if t.get("parte") and t["parte"] != "1/1":
        n, tot = t["parte"].split("/")
        out += (
            f"\n\nEsta imagem é a parte {n} de {tot} da página (de cima para baixo, com uma faixa de"
            " sobreposição). Transcreva só as linhas inteiras visíveis; linha cortada na borda de baixo"
            " fica para a próxima parte, linha cortada na borda de cima já saiu na parte anterior."
        )
    if "faixas_na_pagina" in t:
        formato = t.get("formato_quadro", "TIFF")
        unidade = "Página" if formato == "TIFF" else "Quadro"
        out += f"\n\n{unidade} {t['pagina'] + 1} do {formato}, faixa {t['faixa']} de {t['faixas_na_pagina']}."
    elif total_faixas and total_faixas > 1:
        out += f"\n\nEsta é a faixa {t['id'][5:]} de {total_faixas} de uma imagem alta; transcreva só o que está nela."
    return out
