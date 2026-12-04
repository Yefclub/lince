---
tipo: fix
titulo: Estatística sem falsa fórmula, parágrafo partido refeito e capa sem prosa repetida
---

O parágrafo que relata estatística ("F<sub>1,107</sub> = 401.9, p < 0.001", "r² ≥ 0.8") tinha densidade de símbolos de
fórmula e virava um recorte de fórmula, ou a pendência "localização da fórmula não confirmada". No artigo da PLOS, isso
criava a tarefa `p007-r1` sobre um parágrafo e as duas pendências das páginas 3 e 8. Agora, no parágrafo com oito
palavras em minúsculas ou mais, a igualdade ou desigualdade seguida de número fica na prosa, também o número sem o zero
da APA ("p = .025"). A seguida de letra, de parêntese ou de outro sinal ("E = m × c² + k"), a seguida de número que uma
letra, um parêntese ou uma barra continuam ("y = 2x² + 3x", "x = 1/2"), e o somatório, a integral ou a raiz continuam
indo para a leitura visual.

O extrator partia o parágrafo na linha com subscrito, que fica mais alta, e o vão até a linha seguinte parecia o de um
parágrafo novo ("… p < 0.001," / "Fig 2D), …"). Agora os dois pedaços voltam a ser um parágrafo quando o primeiro não
fecha a frase e, na página, a primeira linha do segundo está logo abaixo da última do primeiro, sem vão, na mesma letra
e na mesma margem, sem o recuo de parágrafo novo. A fonte ou a nota em letra menor logo abaixo continua à parte. Título,
lista, tabela, citação, número de eixo e título de tabela em negrito não se juntam. No corpus, isso também refaz as
notas e os parágrafos partidos no meio da frase no CDC, no Census e no EIA.

Na capa da ficha do Webb, a foto cobre a folha, a prosa é texto nativo por cima e o título está só nos pixels. A leitura
visual da folha inteira trazia a prosa de novo, e o documento a tinha duas vezes. Agora a foto sob o texto nativo pede à
IA só o que ela tem além do texto (o título desenhado, os rótulos, a foto). O parágrafo de oito palavras ou mais que a
resposta repete do texto nativo da página sai da leitura, mesmo com outras aspas, apóstrofo ou travessão. O título fica,
mesmo quando aparece dentro de uma frase. Essa leitura vai sozinha, fora da folha numerada de recortes. O prompt sobe
para `leitura-v12`.

Limites conhecidos: o parágrafo partido cuja primeira linha do segundo pedaço tem outro texto no extrator, ou cuja
última linha do primeiro pedaço se repete na página, continua partido. O parágrafo repetido pela IA com outras palavras
continua duplicado, e a resposta que só repete o texto nativo fica inteira (tirá-la toda a faria parecer não lida).
