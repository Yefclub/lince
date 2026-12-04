---
tipo: fix
titulo: Rótulos de figuras lado a lado no texto nativo agrupados por figura
---

O texto nativo do PDF parte do Markdown do extrator, que lê a página por linhas. Quando figuras ficam lado a lado, a
linha que atravessa todas junta os rótulos delas. Nos mapas de detalhe do folheto do NPS saía "Mammoth Hot Springs
1902 m Old Faithful 2245 m Canyon Village".

Agora o bloco que mistura os rótulos de duas ou mais figuras de um grupo lado a lado é refeito das palavras
posicionadas da página: um parágrafo por figura, com os rótulos dela na ordem das linhas e as figuras da esquerda para
a direita, com o negrito e o itálico de cada rótulo. Só entra o bloco em que pelo menos 90 % das palavras são rótulos
dessas figuras. A frase que só cita alguns fica como estava, e o bloco com os rótulos de uma figura só (o título que
repete o nome de um mapa) fica no lugar dele.

As palavras posicionadas também corrigem o que o extrator estraga:
- a ligadura perdida em parte volta ("Ofce" sai "Office"); só vale a falta de letras de uma ligadura (ff, fi, fl,
  ffi, ffl), e "me" não vira "mile";
- os rótulos vizinhos colados se separam ("DrivePark" sai "Drive" e "Park");
- o rótulo partido no hífen entre duas linhas sai inteiro ("Tower-Roosevelt").

Nada some: a palavra do bloco que não fecha um rótulo posto num parágrafo, inclusive o símbolo ("&"), fica como estava
num parágrafo depois dos das figuras. Quando a palavra tem pontuação no meio ("0.5") e só parte dela foi posta, ela fica
inteira, mesmo repetindo a parte posta. E se ainda faltar algum caractere do bloco (a vírgula de "Lodge,", que o rótulo
não tem, ou um hífen), os rótulos daquele grupo ficam como o extrator deu. Figuras são vizinhas quando estão na mesma
faixa da página e têm no máximo 10 % da menor largura em comum. Assim, o mapa regional que passa sobre o canto do mapa
do parque, na p. 2 do NPS, não entra no grupo, e o texto dos dois fica como antes. A página com mais de 60 figuras fica
como o extrator deu.

Com as figuras lidas pela IA, cada parágrafo de rótulos é de uma figura só e sai como sai o rótulo de uma figura
sozinha. Antes, a linha que juntava todas não era de nenhuma e ficava, com os rótulos repetidos.

Limite conhecido: o rótulo girado ao longo de um rio continua nos pedaços que o extrator dá ("So uth"). Pela caixa
dos pedaços não se distingue o vão entre as letras de uma palavra do espaço entre duas (no NPS, os dois vão de 0,2 a
0,4 do corpo), e emendar criaria palavras que não existem ("RioGrande").
