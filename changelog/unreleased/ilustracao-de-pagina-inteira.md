---
tipo: fix
titulo: Ilustração de folha inteira lida sem a prosa que está por cima dela
---

Correção que veio da auditoria em PDFs reais (issue 151, ficha do Webb, p. 2).

- **A ilustração sai sem a prosa.** Quando a página tem uma foto só, que cobre a folha inteira, com o texto nativo
  por cima, a leitura visual recebia a folha toda: o diagrama, as duas colunas de texto e o QR code juntos. Agora a
  tarefa pode ser só a faixa da ilustração, com os rótulos desenhados nos pixels, e a prosa continua no texto nativo.
- **Quando a faixa vira a tarefa.** A foto tem de ser a única imagem da página e vir antes de todo o texto. Todo o
  texto tem de ficar de um lado, deixando do outro uma faixa de largura total sem texto, cada lado com pelo menos um
  terço da altura.
- **Os pixels atrás da prosa decidem.** Na faixa do texto, fora das linhas, conta-se quanto da foto destoa do fundo
  em algum canal de cor (a cor conta, não só o brilho: uma foto escura sobre o preto, um gráfico pastel sobre o
  papel). O que difere do fundo em menos de 32 níveis não se distingue dele.
  - com conteúdo (um gráfico, uma foto com legenda, uma tira na margem), a folha vai inteira;
  - com desenho de fundo, como a planta atrás da prosa do Webb, a faixa vai, e o que ficou atrás do texto entra nas
    pendências como não lido (também um conteúdo pequeno, como um retrato de 60 pt, cai aqui: fica registrado, e a
    prosa não volta para a leitura visual);
  - com fundo liso, a faixa vai, sem pendência.
- **A folha continua inteira** com o texto espalhado pela folha, outra imagem na página (mesmo pequena), o texto
  desenhado por baixo da foto, um cabeçalho digital curto sobre um scan, o scan com a camada de OCR invisível e a
  página girada.
