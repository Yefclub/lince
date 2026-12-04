---
tipo: fix
titulo: Gráfico com a nota de rodapé que ele chama, sem lasca do quadro vizinho, e rodapé no fim da página
---

Na PNAD, a legenda do gráfico de rendimento chama "IPCA¹", e a nota "1) IPCA médio dos trimestres." está no rodapé da
página, fora do recorte: a leitura não sabia o que a chamada marcava. Agora a nota que o recorte chama vai na instrução
da leitura, que mantém a chamada e usa a nota para entendê-la, sem copiá-la (ela já fica no documento). Chamada é o
número sobrescrito colado a uma palavra ("IPCA¹"); o de unidade ou de número ("m²", "km²", "10⁶") é potência. A nota é
a linha da faixa do rodapé, abaixo do recorte, que começa com o número ("1)", "1." ou "¹"); o título numerado no corpo
("2. Resultados regionais") não é nota. Vale também na folha numerada de recortes. O prompt sobe para `leitura-v13`.

O extrator lia o canto esquerdo do rodapé junto com a coluna da esquerda, e a nota caía no meio do texto da coluna da
direita. Agora cada pedaço da linha da borda de baixo da página que é um bloco próprio vai para o fim da página, na
ordem da linha. Na PNAD, a nota e a data de divulgação, iguais nas seis páginas, passam a ser reconhecidas como rodapé
corrido e saem do corpo para os metadados; no Census, o rodapé que o extrator punha no meio de um parágrafo vai para o
fim da página. O pedaço cujo texto também aparece em outro lugar da página (o título no topo igual ao do rodapé) fica
onde está.

Os gráficos da PNAD encostam na moldura da coluna, e a margem de 6 pt do recorte levava uma lasca dela e da barra
lateral de cada lado. Agora, do lado em que a borda de um quadro que atravessa o recorte e continua além dele cai na
margem, a margem encolhe a meio ponto. O fio da moldura da própria figura, que não passa do recorte, continua nele.
No corpus, isso também tira a borda do quadro vizinho dos recortes do EIA, do Census, do NPS e do arquivo de teste do
Tika.

Limites conhecidos: a chamada escrita com o algarismo normal elevado (sem o caractere sobrescrito) não é reconhecida, e
a nota de rodapé em mais de uma linha vai só com a primeira.
