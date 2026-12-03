---
tipo: fix
titulo: Ilustração de folha inteira lida sem a prosa que está por cima dela
---

Correção que veio da auditoria em PDFs reais (issue 151, ficha do Webb, p. 2).

- **A ilustração sai sem a prosa.** Quando a página tem uma foto só, que cobre a folha inteira, com o texto nativo
  por cima, a leitura visual recebia a folha toda: o diagrama, as duas colunas de texto e o QR code juntos. Agora a
  tarefa é só a faixa da ilustração, com os rótulos desenhados nos pixels, e a prosa continua no texto nativo.
- **Quando a faixa vira a tarefa.** Todo o texto tem de ficar de um lado e deixar do outro uma faixa de largura total
  sem texto, cada lado com pelo menos um terço da altura. O texto também tem de cobrir a faixa dele de margem a
  margem, sem buraco numa grade de quatro colunas por oitavos da altura: onde falta texto, a foto pode ter um gráfico
  ou uma legenda nos pixels.
- **A folha continua inteira quando falta essa prova:**
  - texto espalhado pela folha, numa coluna só ou com um vão entre parágrafos;
  - outra imagem na página;
  - texto desenhado por baixo da foto, que a esconde;
  - cabeçalho digital curto sobre um scan;
  - página escaneada e página girada.
