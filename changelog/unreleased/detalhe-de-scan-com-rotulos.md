---
tipo: fix
titulo: Detalhe ampliado de scan com os números do eixo, a escala e a legenda
---

O recorte ampliado de uma figura escaneada saía só com a tinta que não é texto do OCR: os números e o título dos eixos,
a escala e a legenda ficavam de fora ou cortados. No relatório da NASA, o "-1.0" do eixo dos gráficos chegava como
"1.0", e no da USGS a escala "1 0 1 Mile" e a legenda da figura sumiam do recorte. Agora o recorte leva o texto da
figura: a linha que a caixa corta, os rótulos curtos a até 32 pt dela (com o título do eixo depois dos números) e a
legenda "Figure N" logo abaixo, com as linhas que a continuam. A prosa em volta (a linha larga com frase e a linha curta
que fecha o parágrafo) e o cabeçalho corrido no alto da página ficam de fora. Para reconhecer a legenda, as caixas da
camada de OCR passam a trazer o texto, lido numa passada só pelos caracteres da página.

Quando, com o texto, a figura passaria de 60% da página (o mapa que ocupa a página, a capa), o recorte fica como antes.
Limites conhecidos: a caixa de tinta que já cobria prosa (a régua entre colunas junta o texto da coluna ao desenho)
continua cobrindo, agora com as linhas inteiras em vez de cortadas; e uma fórmula ou texto sem OCR confundido com figura
também ganha as linhas em volta.
