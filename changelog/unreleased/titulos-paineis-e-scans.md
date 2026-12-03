---
tipo: fix
titulo: Texto escondido por folha de estilo, títulos do EPUB, fluxograma do PPT, gráficos do XLS e figuras de PDF no lugar certo
---

Correções da auditoria em documentos reais (issues 150 e 151).

- **HTML: texto escondido pela folha de estilo.** As regras do `<style>` da página (classe, id, tag, descendente,
  `@media` de tela, `!important`) entram na cascata junto com o `style` do elemento: o texto que elas escondem
  (`display: none`, `visibility: hidden`, fonte zero, cor igual à do fundo) sai do corpo e vai para
  `texto_oculto_removido`, como o escondido pelo `style`. Seletor que o Lince não sabe avaliar fica registrado nas
  pendências; folha de estilo externa (`<link>`, `@import`) não é baixada.
- **EPUB sem "Unknown Title" e com os títulos.** O título de enchimento que o LibreOffice grava sai, e os títulos
  vêm do sumário do livro (nav do EPUB 3 ou toc.ncx do EPUB 2, com os níveis) e do título do documento.
- **Fluxograma do `.ppt`.** As formas ligadas por conectores viram um diagrama Mermaid por slide, com o sentido das
  setas e os rótulos das ligações, como já acontecia no `.pptx` e no `.odp`.
- **Valores dos gráficos do `.xls`.** O gráfico do Excel 97-2003 sai com a tabela das séries (categorias e valores
  das células a que ele aponta), não só com o nome das séries.
- **Título da seção na leitura do gráfico.** Quando há prosa entre o título da seção e o gráfico, o título vai na
  instrução da leitura (o recorte continua sem a prosa): o modelo sabe de que é o gráfico.
- **Figura na seção certa com parágrafos iguais.** Seções que terminam com o mesmo parágrafo, palavra por palavra,
  não levam mais a figura para a última delas: o título da seção da figura desempata.
- **Mapas de detalhe em volta de um mapa grande.** O desenho que envolve a foto do mapa saía inteiro, e os mapas de
  detalhe e a legenda em volta dela se perdiam. Agora cada painel lado a lado vira um recorte, com o título dele; a
  legenda deixa de ser tarefa de tabela; e, quando a divisão em painéis não se confirma, a faixa vai inteira e a
  leitura é avisada de que há vários painéis.
- **Rótulo vertical da capa.** O rótulo grande escrito na vertical, na margem ("NASA facts"), sai do meio da prosa
  e vai inteiro num bloco no fim da página; a frase que ele partia volta a ser um parágrafo só.
- **Figura de página escaneada ampliada.** Na página escaneada com camada de OCR, as figuras (o traço fora das
  caixas de texto do OCR) vão também num recorte com o dobro de pixels, depois da página inteira, que continua com
  todos os pixels e na mesma resolução. Os recortes ampliados ficam no fim da fila: o teto de leituras corta eles
  antes de qualquer página.
- **Rótulo desenhado duas vezes.** O gráfico exportado com sombra desenha cada rótulo duas vezes quase no mesmo
  lugar, e o extrator emendava as cópias ("1.251.25"); agora o rótulo sai uma vez, no texto e na leitura.
- A versão do pedido de leitura sobe para `leitura-v11` (o cache das leituras antigas não é reaproveitado).
