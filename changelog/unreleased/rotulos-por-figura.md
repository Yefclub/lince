---
tipo: fix
titulo: Rótulos de figuras lado a lado no texto nativo agrupados por figura
---

O texto nativo do PDF parte do Markdown do extrator, que lê a página por linhas. Quando figuras ficam lado a lado, a
linha que atravessa todas junta os rótulos delas. Nos mapas de detalhe do folheto do NPS saía "Mammoth Hot Springs
1902 m Old Faithful 2245 m Canyon Village". Agora o bloco feito dos rótulos de um grupo de figuras lado a lado é refeito
das palavras posicionadas da página: um parágrafo por figura, com os rótulos dela na ordem das linhas e as figuras da
esquerda para a direita. Um bloco só é refeito quando pelo menos 90 % das palavras dele são rótulos dessas figuras; a
frase que só cita alguns continua como estava.

As palavras posicionadas também corrigem o que o extrator estraga:
- a ligadura perdida volta ("Ofce" sai "Office");
- os rótulos vizinhos colados se separam ("DrivePark" sai "Drive" e "Park");
- o rótulo girado letra a letra ao longo de um rio sai como palavra ("South", e não "So uth").

Nada some: o que não fecha um rótulo inteiro fica num parágrafo depois dos das figuras, na ordem em que estava. Figuras
são vizinhas quando estão na mesma faixa da página e têm no máximo 10 % da menor largura em comum. Assim, o mapa
regional que passa sobre o canto do mapa do parque, na p. 2 do NPS, não entra no grupo, e o texto dos dois fica como
antes.

Com as figuras lidas pela IA, cada parágrafo de rótulos é de uma figura só e sai como sai o rótulo de uma figura
sozinha. Antes, a linha que juntava todas não era de nenhuma e ficava, com os rótulos repetidos.
