---
tipo: fix
titulo: Figura sobre fundo preenchido recortada sem a prosa vizinha
---

O gráfico com o título, as notas e a fonte sobre um fundo preenchido (os boletins do NCHS/CDC) ou dentro de um quadro
cujo traço é um preenchimento levava para a leitura visual as linhas de prosa logo acima ou abaixo: o fundo não conta
como moldura, e a caixa da linha do título (a do corpo da fonte) passa do topo do fundo. A figura que já contém a linha
"Figure N." fica agora nos próprios limites, e a âncora dela no Markdown vai para antes do título, não para o meio do
parágrafo vizinho. No NCHS Data Brief 508, as figuras 2, 3 e 4 deixam de levar a prosa; no relatório do Census, a
figura 10 deixa de levar as três colunas de texto de cima.
