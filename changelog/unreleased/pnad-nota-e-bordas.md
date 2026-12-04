---
tipo: fix
titulo: Gráfico com a nota de rodapé que ele chama, sem lasca do quadro vizinho, e rodapé no fim da página
---

Na PNAD, a legenda do gráfico de rendimento chama "IPCA¹", e a nota "1) IPCA médio dos trimestres." está no rodapé da
página, fora do recorte: a leitura não a via. Agora a nota que o recorte chama com número sobrescrito (a linha abaixo
dele que começa com "1)", "1." ou "¹") vai na instrução da leitura, que a escreve no fim, com o número da chamada. Vale
também na folha numerada de recortes. O prompt sobe para `leitura-v13`.

O extrator lia o canto esquerdo do rodapé junto com a coluna da esquerda, e a nota caía no meio do texto da coluna da
direita. Agora cada pedaço da linha da borda de baixo da página que é um bloco próprio vai para o fim da página, na
ordem da linha. Na PNAD, a nota e a data de divulgação, iguais nas seis páginas, passam a ser reconhecidas como rodapé
corrido e saem do corpo para os metadados; no Census, a linha de rodapé que o extrator punha no topo da página vai para
o fim dela.

Os gráficos da PNAD encostam na moldura da coluna, e a margem de 6 pt do recorte levava uma lasca dela e da barra
lateral de cada lado. Agora, do lado em que a borda de um quadro que atravessa o recorte e continua além dele cai na
margem, a margem encolhe a meio ponto. O fio da moldura da própria figura, que não passa do recorte, continua nele.
No corpus, isso também tira a borda do quadro vizinho dos recortes do EIA, do Census, do NPS e do arquivo de teste do
Tika.

Limites conhecidos: a chamada escrita com o algarismo normal elevado (sem o caractere sobrescrito) não é reconhecida, e
a nota de rodapé em mais de uma linha vai só com a primeira.
