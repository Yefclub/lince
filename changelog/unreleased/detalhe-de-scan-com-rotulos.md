---
tipo: fix
titulo: Detalhe ampliado de scan com os números do eixo, a escala e a legenda
---

O recorte ampliado de uma figura escaneada saía só com a tinta que não é texto do OCR: os números e o título dos eixos,
a escala e a legenda ficavam de fora ou cortados. No relatório da NASA, o "-1.0" do eixo dos gráficos chegava como
"1.0", e no da USGS a escala "1 0 1 Mile" e a legenda da figura sumiam do recorte. Agora o recorte leva o texto da
figura: o trecho de linha que a caixa corta, os rótulos a até 32 pt dela (com o título do eixo depois dos números) e a
legenda logo abaixo ("Figure N", ou a do painel, "(a) …", seguida da da figura), com as linhas que a continuam, também
em espaço duplo da máquina de escrever. Rótulo é todo texto que não é prosa (a linha larga com frase e a curta que
fecha o parágrafo) nem o cabeçalho corrido no alto da página. A calha entre duas colunas parte a linha do OCR, e o
rótulo entre duas figuras fica com a mais perto: o recorte não leva a coluna vizinha nem os números do gráfico ao lado.
Os pedaços do mesmo desenho que, com o texto, se cruzam (as cotas de um esquema) viram um recorte só. Para reconhecer a
legenda, as caixas da camada de OCR passam a trazer o texto, lido numa passada só pelos caracteres da página.

Quando, com o texto, a figura passaria de 60% da página (o mapa que ocupa a página, a capa), o recorte fica como antes.
Limites conhecidos: a caixa de tinta que já cobria prosa continua cobrindo, agora com os trechos inteiros em vez de
cortados; uma fórmula ou texto sem OCR confundido com figura também ganha os rótulos em volta; e o rótulo encostado na
calha, na altura da prosa da outra coluna, conta como prosa e fica de fora.
