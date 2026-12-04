---
tipo: fix
titulo: Figura sobre fundo preenchido recortada sem a prosa vizinha
---

O gráfico com o título "Figure N.", as notas e a fonte sobre um fundo preenchido (os boletins do NCHS/CDC) levava para
a leitura visual as linhas de prosa logo acima ou abaixo: o fundo não conta como moldura, e a caixa da linha do título
(a do corpo da fonte) passa do topo do fundo, então o recorte crescia como o de um desenho sem limite. Agora, quando um
caminho só cobre o desenho inteiro e contém a identificação da figura, o recorte ainda ganha os rótulos de fora dele (a
escala, as categorias, a legenda ao lado ou embaixo, o título do eixo), mas não a prosa: o trecho de duas linhas ou mais
encostadas na mesma margem e na mesma altura com uma linha de metade da largura do fundo ou mais, o que leva junto o fim
curto do parágrafo e o título da seção logo acima dele.
Também não ganha nada acima de um título que está no topo (o cabeçalho corrido). Da borda do fundo saem ainda a legenda
que começa nele e continua abaixo e a nota logo abaixo ("NOTE:", "Fonte:") com as linhas que a continuam.

No NCHS Data Brief 508, as figuras 2, 3 e 4 deixam de levar a prosa, e a âncora da figura 3 no Markdown vai para antes
do título, não para o meio do parágrafo vizinho; no relatório do Census, a figura 10 deixa de levar as três colunas de
texto de cima. O desenho que nenhum caminho cobre inteiro e a moldura continuam como antes.
