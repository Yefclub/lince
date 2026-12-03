---
tipo: feat
titulo: O documento em blocos, com o trecho no Markdown e a caixa na página
---

`estrutura.blocos` (PDF e Office) traz cada título, parágrafo, tabela, fórmula, figura e leitura da IA, na ordem do
Markdown, para quem cita, indexa ou mostra a fonte de uma resposta.

- **Trecho:** [início, fim) em pontos de código do Markdown, nas duas fases (`preparar` e `concluir`, com ou sem a IA
  do Lince) e com a resposta vazia. A leitura da IA vai da âncora `<!-- lido pela IA: … -->` ao fim do texto dela; a
  que ficou sem resposta é a marca de pendente. O cabeçalho e o rodapé corridos do PDF, que saem do texto para os
  metadados, entram como bloco sem trecho, no começo ou no fim da página deles.
- **Caixa (PDF):** [x0, y0, x1, y1] de 0 a 1 sobre a página como é exibida, com a origem em cima à esquerda, a mesma
  convenção de `imagens_das_paginas(regiao=…)`, inclusive na página girada. A da leitura da IA é a do recorte; a do
  texto nativo vem das linhas que o extrator posicionou. O bloco que essas linhas não formam por inteiro, ou que se
  forma igual em dois lugares da página (também quando uma das cópias é texto girado), fica com caixa `null`, nunca com
  a caixa de outro texto. Também ficam sem caixa o texto da camada de OCR de uma página escaneada e o da página cujo
  texto veio da PDFium, que não trazem a posição das linhas. Tetos de linhas por documento e de trabalho na busca
  mantêm o plano do modo tarefas e a montagem limitados: acima deles, as caixas seguintes ficam `null` e
  `caixas_cortadas` vem `true`. Quando são as posições das linhas que passariam o plano do teto, elas saem do plano, o
  documento monta inteiro e as caixas do texto nativo ficam `null`, também com `caixas_cortadas`.
- **Origem e estado:** `nativo` ou `visao`; na leitura da IA, `lida`, `estimado` (≈ fora de fórmula), `ilegivel` ou
  `nao_lida`, e a `tarefa` que a fez.
- **Office:** o slide (`<!-- slide N -->`) ou a aba de cada bloco; o gráfico nativo é um bloco `figura`. Do que vem
  depois do texto dos slides e das abas (gráficos e diagramas listados no fim, notas da planilha), o que nomeia a aba
  ou o slide ("Aba X", "Texto de forma (aba X)", "Diagrama do slide N") leva esse dono; o resto não leva slide nem
  aba.
- `inicio_das_paginas` e `inicio_dos_slides` ganham `fim`.
- O Markdown não muda: a posição de cada leitura vem de uma segunda montagem com marcas, conferida caractere por
  caractere com a primeira; quando ela não confere, ou a lista não se monta, `blocos` não vem e a leitura segue igual.
- Contrato da API 1.20.0: os campos novos são opcionais.
