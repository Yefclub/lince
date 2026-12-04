---
tipo: fix
titulo: Figura sobre fundo preenchido recortada sem a prosa vizinha
---

O gráfico com o título "Figure N.", as notas e a fonte sobre um fundo preenchido (os boletins do NCHS/CDC) levava para
a leitura visual as linhas de prosa logo acima ou abaixo: o fundo não conta como moldura, e a caixa da linha do título
(a do corpo da fonte) passa do topo do fundo, então o recorte crescia como o de um desenho sem limite. Agora, quando um
caminho só cobre o desenho inteiro e contém a identificação da figura, ele é o limite, como a moldura. Fora dele só
entram a legenda que começa nele e continua abaixo, as notas logo abaixo e os rótulos em série (a escala ao lado, as
categorias embaixo), nunca acima de um título que está no topo; a linha curta solta, como o fim de um parágrafo ou o
título da seção seguinte, fica fora.

No NCHS Data Brief 508, as figuras 2, 3 e 4 deixam de levar a prosa, e a âncora da figura 3 no Markdown vai para antes
do título, não para o meio do parágrafo vizinho; no relatório do Census, a figura 10 deixa de levar as três colunas de
texto de cima. O desenho sem fundo que o cubra continua ganhando os rótulos como antes.
