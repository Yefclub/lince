---
tipo: fix
titulo: Texto escondido por folha de estilo, títulos do EPUB, fluxograma do PPT, gráficos do XLS e figuras de PDF no lugar certo
---

Correções da auditoria em documentos reais (issues 150 e 151).

- **HTML: texto escondido pela folha de estilo.** As regras do `<style>` da página (classe, id, tag, descendente,
  `!important`) entram na cascata junto com o `style` do elemento: o texto que elas escondem (`display: none`,
  `visibility: hidden`, fonte zero, cor igual à do fundo) sai do corpo e vai para `texto_oculto_removido`, como o
  escondido pelo `style`. O `@media` vale como numa tela de 1280 × 800 (largura, altura, densidade de pixels,
  orientação, `print` fora); `@supports` e `@layer` entram. A folha do `<noscript>` e do `<template>` não vale, e a
  aba inativa ou a sanfona fechada que um controle da página abre (link `#id`, `aria-controls`, `data-bs-target`)
  fica no corpo, como o `<details>` fechado; o texto dela vai também para `texto_oculto_removido`, com a técnica dizendo
  que ficou no texto (um link vazio não esconde nada em silêncio). Seletor ou condição que o Lince não sabe avaliar fica registrado em
  `partes_ilegiveis`, assim como a folha cujos seletores custariam demais nesta página (um teto de trabalho evita que
  uma folha hostil prenda a leitura); folha de estilo externa (`<link>`, `@import`) não é baixada.
- **EPUB sem "Unknown Title" e com os títulos.** O título de enchimento que o LibreOffice grava sai, e os títulos
  vêm do sumário do livro (o nav `toc` do EPUB 3 ou o toc.ncx do EPUB 2, com os níveis) e do título do documento.
  O enchimento do LibreOffice ("Unknown Title", "Section 2") só sai do pacote que ele gerou.
- **Fluxograma do `.ppt`.** As formas ligadas por conectores viram um diagrama Mermaid por slide, com o sentido das
  setas e os rótulos das ligações, como já acontecia no `.pptx` e no `.odp`. Slide com mais formas e ligações do que
  o teto fica só com as caixas soltas, e o corte vai para `partes_ilegiveis` (no `.pptx` e no `.odp` também).
- **Valores dos gráficos do `.xls`.** O gráfico do Excel 97-2003 sai com a tabela das séries (categorias e valores
  das células a que ele aponta), não só com o nome das séries. Referência a outro arquivo ou a aba que não existe
  não é lida, e o motivo vai para `partes_ilegiveis`.
- **Título da seção na leitura do gráfico.** Quando há prosa entre o título da seção e o gráfico, o título vai na
  instrução da leitura (o recorte continua sem a prosa): o modelo sabe de que é o gráfico.
- **Figura na seção certa com parágrafos iguais.** Seções que terminam com o mesmo parágrafo, palavra por palavra,
  não levam mais a figura para a última delas: o título da seção da figura desempata.
- **Mapas de detalhe em volta de um mapa grande.** O desenho que envolve a foto do mapa saía inteiro, e os mapas de
  detalhe e a legenda em volta dela se perdiam. Agora cada painel lado a lado vira um recorte, com o título dele; a
  legenda deixa de ser tarefa de tabela; e, quando a divisão em painéis não se confirma, a faixa vai inteira e a
  leitura é avisada de que há vários painéis.
- **Rótulo vertical da capa.** O rótulo grande escrito na vertical, na margem ("NASA facts"), sai do meio da prosa
  e vai inteiro num bloco no fim da página; a frase que ele partia volta a ser um parágrafo só. Na página hostil, com
  milhares de rótulos verticais, eles ficam onde o extrator os pôs e o corte vai para as pendências.
- **Figura de página escaneada ampliada.** Na página escaneada com camada de OCR, as figuras (o traço fora das
  caixas de texto do OCR que não é só fio de tabela ou régua) vão também num recorte com até o dobro de pixels, depois da
  página inteira, que continua com todos os pixels e na mesma resolução. A leitura do recorte complementa a da
  página, sem transcrever de novo a prosa. Os recortes ampliados ficam no fim da fila: o teto de leituras corta eles
  antes de qualquer página, e no servidor saem de uma cota à parte (20 por sessão, 500 com imagens à parte), com o
  corte nas pendências como `detalhe ampliado não lido`.
- **Rótulo desenhado duas vezes.** O gráfico exportado com sombra desenha cada rótulo duas vezes quase no mesmo
  lugar, e o extrator emendava as cópias ("1.251.25"); agora o rótulo sai uma vez, no texto e na leitura. Na página
  hostil, com milhares de rótulos, um teto de trabalho deixa as cópias no texto e registra o corte nas pendências.
- A versão do pedido de leitura sobe para `leitura-v11` (o cache das leituras antigas não é reaproveitado).
