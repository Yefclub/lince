---
tipo: fix
titulo: Ilustração de folha inteira lida sem a prosa que está por cima dela
---

Correção que veio da auditoria em PDFs reais (issue 151, ficha do Webb, p. 2).

- **A ilustração sai sem a prosa.** Quando uma foto cobre a folha inteira, com o texto nativo por cima, a leitura
  visual recebia a folha toda: o diagrama, as duas colunas de texto e o QR code juntos. Agora, quando todo o texto
  fica de um lado e o outro lado tem uma faixa de largura total sem texto, cada um com pelo menos um terço da altura,
  a tarefa é só essa faixa, com os rótulos desenhados nos pixels. A prosa continua no texto nativo.
- **A folha continua inteira quando não há essa divisão:**
  - o texto espalhado pela folha, como numa capa com o título dentro da foto;
  - menos de cinco linhas de texto;
  - um cabeçalho digital curto sobre um scan;
  - a página escaneada e a página girada.
