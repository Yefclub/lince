<img src="docs/midia/lince.png" width="112" alt="Símbolo do Lince">

# Lince

Leitor único de documentos para bases de conhecimento e IA.

O Lince usa o texto nativo do arquivo sempre que ele é bom e chama o modelo de visão da sua plataforma
**só onde precisa**: imagem, gráfico, diagrama, tabela duvidosa, fórmula e página escaneada. A saída é um
Markdown pronto para busca e para LLM, mais metadados e um relatório do que foi lido de onde.

```python
import lince

r = lince.ler("relatorio.pdf", ia=lince.OpenAICompativel("https://openrouter.ai/api/v1", "seu/modelo", chave))
r.markdown          # corpo do documento
r.metadados         # versão, rodapé, marca d'água, propriedades, comentários, alertas de injeção
r.cobertura         # rotas por página, leituras pela IA, leituras do cache, pendências
r.uso               # custo de cada leitura (para o seu ledger)
r.estrutura         # páginas, slides, abas (e quais são ocultas), seções com a posição no Markdown (pontos de código)
                    # e, nas planilhas e no CSV, o perfil de cada tabela: colunas com o tipo, amostra e linhas no texto;
                    # no PDF, o índice com as páginas de cada seção e as páginas em que vale ler a imagem original
```

## O que ele faz

| Situação | Como o Lince lê |
| --- | --- |
| Texto, listas e tabelas nativas | Direto do arquivo, sem IA |
| Equação do Word | LaTeX exato, sem IA |
| Gráfico nativo de PPTX/XLSX/XLS | Tipo, título e séries lidos do arquivo (no XLS, os valores das células das séries) |
| Fluxograma de formas no PPTX, no PPT e no ODP | Mermaid com as setas e os rótulos (Sim/Não), sem IA |
| Tabela do PPT binário | Linhas e colunas pela posição das células no slide, sem IA |
| Imagem, gráfico vetorial, diagrama | Recorte lido pela IA, com o texto nativo do trecho como âncora (no PDF, também o título da seção acima dele) |
| Títulos e legendas que são imagem | Agrupados numa folha numerada: uma chamada lê vários |
| Tabela com grade desenhada no PDF | Células pelas linhas da própria tabela (mescladas em HTML), sem IA |
| Tabela nativa com estrutura duvidosa | Recorte da tabela lido pela IA, com os valores nativos como âncora |
| Campo de formulário (AcroForm) | Valor do campo com o rótulo impresso ao lado dele, sem IA |
| Fórmula escrita como texto no PDF | Recorte do bloco de fórmulas → LaTeX |
| Página escaneada ou com texto corrompido | Página lida pela IA (dividida em duas quando densa); no scan com camada de OCR, cada figura (traço fora do texto do OCR que não é só fio de tabela) vai também num recorte com até o dobro de pixels |
| Mapas de detalhe lado a lado em volta de um mapa grande | Um recorte por painel, cada um com o título dele |
| GIF e WebP animados | Quadros em ordem, com origem nas tarefas e limites de extração. JPEG respeita a orientação EXIF antes dos recortes. |
| TIFF multipágina | Cada página segue em ordem, com origem nos recortes. Se a contagem for interrompida por prazo, teto ou diretório ilegível, a cobertura informa até onde o leitor chegou e registra a pendência |
| Imagem avulsa alta | Fatiada para não ser reduzida até ficar ilegível |

**Esforço máximo** (`Leitor(esforco="max")`): o que a IA marcou como `[ilegível]`, `≈` ou deixou vazio é
renderizado de novo em 2–3x a resolução e relido com a primeira leitura como contexto.

**Metadados corporativos**: cabeçalho e rodapé corridos saem do corpo e vão para os metadados (versão,
revisão, código, classificação). No PDF, sai a linha curta da borda da página em que só o número da página muda,
rotulado como página ("Página 3 de 12", "fls. 3"), a linha que é só o número ("3", "3 de 12", "- 3 -", "(3)",
registrada com o número trocado por `#`) e a linha idêntica na borda de ao menos 80% das páginas ("Contrato
123/2026 - Confidencial"), mesmo quando o extrator a marca como título pela fonte grande. O número sem rótulo no meio de outras palavras fica no texto: no carnê com uma parcela por
página, "Parcela 3 de 12" é conteúdo. Também vão para os metadados a marca d'água, as propriedades do arquivo, os
comentários e as alterações rastreadas do Word e as abas ocultas do Excel.

**Segurança**: texto que a IA leria e uma pessoa não vê (branco no branco, fonte minúscula, modo invisível,
oculto do Word) sai do corpo e gera alerta; padrões de prompt injection em português e inglês geram alerta.
O conteúdo das imagens é tratado como dado, nunca como instrução.

**Arquivo com senha**: PDF com senha de abertura, Office (`.docx`, `.xlsx`, `.pptx` e os binários `.doc`, `.xls`,
`.ppt`) e ODF protegidos são reconhecidos antes de qualquer leitura e recusados com `lince.DocumentoProtegido` (com o
`formato`), sem ler nada nem chamar a IA. Com `Leitor().ler(arquivo, senha=...)` (ou `preparar`), o arquivo é
decifrado numa cópia temporária só para a leitura; a senha errada levanta `lince.SenhaIncorreta`. A senha não é
guardada, e as leituras do documento protegido não entram no cache. O PDF que só tem senha de permissões abre sem ela
e é lido como sempre.

## Peças plugáveis

```python
leitor = lince.Leitor(
    ia=lince.OpenAICompativel(url, modelo, chave),   # ou FuncaoLeitor(sua_funcao), ou o seu objeto com .ler()
    cache=lince.CacheRedis(redis_da_plataforma),     # ou CacheDisco(pasta), ou o seu: obter(k) / guardar(k, texto)
    ao_usar=registrar_custo,                         # chamado a cada leitura com tokens e modelo
    max_leituras=200,                                # teto por documento; o resto vira pendência registrada
)
```

- Sem `ia`, o Lince devolve o texto nativo completo e marca o que ficou pendente.
- `leitor.ler(arquivo, prazo=20)`: 20 s, a partir da chamada, para o documento (o chat lê com prazo; a base,
  sem). A extração nativa conta no prazo: o PDF é lido em faixas de 50 páginas, e as faixas que não começam a tempo
  não são lidas (`páginas N–M: não lidas (prazo esgotado)` em `cobertura.pendentes`); a primeira sempre entra, para o
  documento nunca sair vazio. Na faixa lida, a página que começa depois do prazo entra só com o texto (sem figuras,
  escaneado nem conferência de texto oculto, que vira alerta), registrada em `cobertura.pendentes`. Nenhuma leitura pela IA começa depois dele, e a
  que está em curso no `OpenAICompativel` é cortada, sem novas tentativas: o que não coube vira a pendência
  `prazo esgotado`, e o texto nativo sai completo. Nada fica rodando depois da entrega. Toda leitura concluída chega em
  `ao_usar` e em `Resultado.uso`; a chamada cortada pode ser cobrada pelo provedor sem aparecer ali (ela já tinha sido
  enviada). O corte vale também quando o provedor manda a resposta aos poucos ou para no meio dela; só a conexão, o
  envio de uma imagem grande ou um DNS lento podem passar alguns segundos do prazo. Provedor próprio lê o tempo que sobra em `lince.prazo_restante()` e pode levantar `lince.PrazoEsgotado`.
- 429 e 5xx do provedor são repetidos com espera exponencial e `Retry-After`.
- PDF em paralelo: `lince.paralelo.ativar()` no início do programa, dentro do `if __name__ == "__main__":`, liga o
  pool de processos da fase 1 do PDF (um por CPU, até 8), como no servidor. O resultado é o mesmo da leitura em série,
  que continua sendo o padrão.
- Falha da IA nunca derruba o documento: a leitura nativa fica e a pendência é registrada.
- `Uso.custo_usd` traz o custo da chamada quando o provedor informa (`usage.cost`, como no OpenRouter).

### Mapa de evidência do PDF

A transcrição é decidida antes da pergunta, e um gráfico lido com `≈` não volta a ser o gráfico. Para quem responde
olhar o original só onde precisa, a estrutura do PDF traz:

- `estrutura.indice`: cada seção com a página onde começa e a última que ela pode ocupar (`pagina_fim`), dos
  marcadores do PDF ou, sem eles, dos títulos do texto (sem cabeçalho corrido, frase em negrito promovida a título,
  bibliografia e entrada do sumário impresso). Quem busca navega pelo índice antes de ler, como num sumário.
- `estrutura.paginas_visuais`: as páginas em que o Markdown traz a transcrição de algo que se vê (imagem, desenho,
  tabela, fórmula, página escaneada) e o que a leitura não garante (`estimado`, `ilegivel`, `nao_lida`).
- `estrutura.blocos` (também no Office): cada título, parágrafo, tabela, fórmula, figura e leitura da IA, na ordem do
  texto, com o `trecho` no Markdown ([início, fim) em pontos de código), a `origem` (`nativo` ou `visao`), o `estado`
  da leitura e, no PDF, a `pagina` e a `caixa` na convenção de `regiao` abaixo: o bloco é a citação, e a caixa, a área
  a mostrar ou a reler. Fica com caixa `null`, nunca com a de outro texto: o texto nativo que não se localiza sem
  ambiguidade (inclusive o que se repete em texto girado), o da camada de OCR de uma página escaneada e o da página cujo
  texto veio da PDFium (sem a posição das linhas). Acima dos tetos de linhas e de trabalho do documento, as caixas
  seguintes ficam `null` e `caixas_cortadas` vem `true`; no modo tarefas, se as posições das linhas fizessem o plano
  passar do teto, elas saem dele e todas as caixas do texto nativo ficam `null`, também com `caixas_cortadas`. No
  Office, o bloco traz o `slide` ou a `aba`. Do que vem depois do texto deles (gráficos, diagramas e notas da planilha,
  no fim), o que nomeia a aba ou o slide ("Aba X", "Texto de forma (aba X)", "Diagrama do slide N") leva esse dono; o
  resto não leva nenhum dos dois.
- `lince.imagens_das_paginas(arquivo, [12, 13], lado=1568, senha=None)`: as páginas pedidas em PNG, como são exibidas,
  para mandar ao modelo junto com o Markdown na hora da pergunta. Para ampliar um detalhe diretamente do original,
  passe `regiao=(x0, y0, x1, y1)`, com coordenadas de 0 a 1 sobre a página como exibida e origem no canto superior
  esquerdo. Por exemplo, `imagens_das_paginas(arquivo, [62], lado=2048, regiao=(0.095, 0.704, 0.918, 0.728))[62]`
  devolve a nota da tabela de inflação do BCB de dezembro de 2024. A aplicação escolhe o documento e os limites da
  releitura. O parâmetro `lado` é um máximo: para regiões minúsculas, o limite de escala da página (10.000 px no maior lado)
  pode devolver menos pixels. O Lince aplica os mesmos tetos de página e renderização. O arquivo não é guardado.

O Markdown não muda: o mapa é só um guia sobre ele.

Para citar um bloco localizado, reapresente o mesmo PDF à biblioteca. A citação devolve a página em PNG com o
trecho destacado. A releitura envia só aquela região ao modelo e devolve uma resposta separada com texto, uso
e eventual pendência. Nenhuma das duas altera o resultado anterior. Bloco sem caixa confirmada gera `ValueError`.

```python
bloco = next(b for b in r.estrutura["blocos"] if b.get("caixa") and b["tipo"] == "figura")
pagina = lince.citacao_visual("relatorio.pdf", bloco)
resposta = lince.reler_bloco("relatorio.pdf", bloco, ia, prazo=30)
```

`bloco["conferencias"]`, quando presente, identifica motivos para conferir a fonte. Um deles é
`valor_divergente`, quando linhas completas com o mesmo rótulo e unidade apresentam valores numéricos diferentes
no recorte e na transcrição. Rótulos repetidos e números com separadores ambíguos ficam de fora.
`estrutura.tabelas_continuadas` relaciona ordens de blocos e páginas consecutivas quando a tabela nativa tem
cabeçalho e colunas alinhados nas bordas, sem rotação. Cada tabela mantém seu próprio texto e sua posição.

### Em duas fases: a IA é de quem chama

Para quem já tem controle de custo, modelos e cache próprios, o Lince não precisa chamar IA nenhuma:

```python
leitor = lince.Leitor()
plano = leitor.preparar("relatorio.pdf")      # texto extraído + o que a IA precisa ler
respostas = {t.id: meu_modelo(t.imagem, t.instrucao) for t in plano.tarefas}
r = leitor.concluir(plano, respostas)         # o mesmo Resultado que sairia com a IA do Lince
```

Cada `TarefaVisual` traz a imagem (PNG), a instrução, o tipo (imagem, página escaneada, desenho, tabela, fórmula ou
lote de recortes), onde ela está (página e caixa no PDF, `imagem 3` no Office), `chave` (hash da imagem, da instrução
e da versão do prompt, para o seu cache) e `tokens_estimados`. A tarefa sem resposta fica em `cobertura.pendentes`
com o texto nativo no lugar. `plano.para_json()` e `lince.Plano.de_json()` levam o plano entre processos.

### Conferência de PDFs escaneados

Para scans sem camada textual confiável, `cobertura.pendentes` distingue tarefa sem resposta, indício de transcrição
parcial e integralidade ainda não verificada. Uma estimativa do volume de texto pelos pixels sinaliza déficits
grandes na página ou na faixa enviada ao modelo.
A verificação fica em aberto quando o volume da resposta é plausível.
Nas duas faixas de um scan, a montagem desconta uma linha longa e numerada que aparece na sobreposição,
uma vez em cada ponta, quando os números anterior e seguinte confirmam a sequência.

## API HTTP

Serviço para qualquer plataforma chamar, com contrato **OpenAPI 3.1** versionado, servido em
`GET /v1/openapi.json` (gere o cliente a partir dele). Uma PR que quebre o contrato não passa no CI.

Cada envio, de um documento ou de um lote, cria uma **sessão**. Quem chama marca a sessão com uma `referencia`
própria, por exemplo `usuario:42`. Assim, um sistema com N usuários sabe de quem é cada resultado.

**O documento não fica guardado.** O arquivo é apagado assim que lido (a exceção é o cache opcional de transcrições,
abaixo). O resultado fica em disco (arquivo
temporário em `/tmp`) só até ser entregue: a primeira resposta com a sessão `concluida` (o próprio envio com `Prefer: wait`, ou um `GET`) é a
entrega. Depois dela, a sessão fica 60 s para repetir o pedido caso a resposta tenha se perdido, e some; um
`DELETE` confirma o recebimento e apaga na hora. Resultado que ninguém busca em 15 min é descartado.

```bash
docker run -d -p 8000:8000 -e LINCE_TOKENS="$LINCE_TOKEN" ghcr.io/yefclub/lince
```

```bash
curl -H "Authorization: Bearer $LINCE_TOKEN" \
     -H "X-IA-URL: https://openrouter.ai/api/v1" -H "X-IA-Modelo: seu/modelo" -H "X-IA-Chave: $CHAVE" \
     -H "Idempotency-Key: envio-8f2c" -H "Prefer: wait=120" \
     -F arquivo=@contrato.pdf -F arquivo=@anexo.xlsx -F referencia=usuario:42 \
     http://localhost:8000/v1/sessoes
```

| Rota | O que faz |
| --- | --- |
| `POST /v1/sessoes` | Envia 1 a 50 arquivos (campo `arquivo` repetido), com `referencia`, `esforco` (`padrao` ou `max`), `prazo` (1 a 3600 s por documento), `modo` (`leitura` ou `tarefas`), `max_tarefas` e `imagens` (`embutidas` ou `separadas`, só no modo `tarefas`) e `senha` (dos arquivos protegidos) opcionais. Responde `201` com a sessão e `Location`. Com `Prefer: wait=N` (até 300 s), espera terminar. |
| `GET /v1/sessoes/{id}` | Estado da sessão e de cada documento; o que já terminou vem com `markdown`, `metadados`, `cobertura`, `alertas_injecao`, `uso` (tokens por leitura) e `estrutura`. Aceita `Prefer: wait=N`. |
| `GET /v1/sessoes?referencia=…` | Sessões do token ainda não entregues, da mais nova para a mais antiga (resumo, sem o conteúdo lido). |
| `DELETE /v1/sessoes/{id}` | Confirma o recebimento (ou cancela o que ainda não foi lido) e apaga a sessão na hora. |
| `GET /v1/sessoes/{id}/itens/{item}/tarefas/{tarefa}/imagem` | A imagem PNG de uma tarefa do modo `tarefas` com `imagens=separadas`, assim que o documento dela fica `pronto`. |
| `POST /v1/montagens` | Segunda fase do modo `tarefas`: recebe `{"plano", "respostas": {id: texto}}` e devolve o resultado montado. |
| `GET /v1/openapi.json`, `GET /saude` | Contrato; serviço no ar, versões e a memória residente do processo (`memoria.rss_bytes`, no Linux). |
| `GET /v1/prontidao` | Com token configurado, verifica a escrita no diretório temporário e o antivírus, se habilitado. Falha de disponibilidade devolve 503. |
| `GET /v1/metricas` | Com token configurado, retorna métricas Prometheus desse cliente neste processo. |

No envio em `modo=leitura`, os campos opcionais abaixo também participam da idempotência.

- **Intervalo de planilha.** Para um arquivo XLSX ou XLSM, envie `aba=Vendas` e `intervalo=B6001:D6020`.
  `resultado.intervalo.celulas` traz as células preenchidas visíveis com endereço original, inclusive além do
  corte do texto. Até 50 mil posições e 5 milhões de caracteres por consulta. O pacote é lido em memória.
  Se o intervalo não puder ser lido, o motivo fica nas pendências. Para outra consulta, reenvie o arquivo.
- **Campos por esquema.** Envie `esquema` como texto JSON de até 16.384 caracteres, por exemplo
  `{"type":"object","properties":{"qtd":{"type":"integer","title":"Pedidos"}},"required":["qtd"]}`.
  A linha `Pedidos: 42` ou uma linha de tabela `| Pedidos | 42 |` produz `extracao.dados.qtd` igual a 42.
  `extracao.fontes.qtd` delimita o valor no Markdown em pontos de código, com fim exclusivo. A projeção é
  determinística, sem chamada extra ao modelo. Aceita até 64 campos simples, dos tipos `string`, `integer`,
  `number` e `boolean`, com `title` opcional para o rótulo. Admite `required` e `additionalProperties: false`.
  Um rótulo por linha. Campo repetido ou incompatível gera pendência. Se um obrigatório faltar, `dados` é nulo.

As métricas incluem fila, histogramas de espera e de processamento, documentos por estado e formato, respostas
429, pendências, bytes retidos, leituras do cache e do provedor, custo informado e leituras sem preço.
Não incluem conteúdo, nomes, chaves ou identificadores. Cada processo reinicia os próprios contadores.
O servidor usa `prometheus-client` (Apache-2.0 e BSD-2) e `jsonschema` (MIT).

- **Idempotência**: repetir o envio com a mesma `Idempotency-Key` antes da entrega devolve a mesma sessão (`200`),
  sem ler nem cobrar de novo. Reusar a chave com outro conteúdo dá `422`.
- **Erros**: todo erro sai em `application/problem+json` (RFC 9457), com `type` estável
  (`urn:lince:erro:<codigo>`) e `instance` igual ao `X-Request-Id`. O `X-Request-Id` enviado volta em toda
  resposta, o que facilita o rastreio entre os dois sistemas.
- **Sem `X-IA-URL`**: só a extração nativa; o que precisava de IA aparece em `cobertura.pendentes`.
- **Arquivo com senha**: sem o campo `senha`, o envio com um arquivo protegido é recusado na hora com
  `422 arquivo-protegido` (com `formato` e `arquivo` no corpo), sem ler nada nem chamar a IA; quem chama pede a senha
  ao usuário e envia de novo com `-F senha=...`. A senha errada dá `422 senha-incorreta`. Com a certa, o arquivo é
  decifrado na pasta temporária da sessão, só para a leitura, e apagado com ela; a montagem, a releitura ampliada e
  `codigo=sim` trabalham sobre ele, sem pedir a senha de novo. A senha vale nos modos `leitura` e `tarefas`, para
  cada arquivo do envio que pede senha, e não vai para a sessão, o plano, o log, o cache nem a resposta; as leituras
  do documento protegido também não entram no cache. Depois de 5 senhas erradas para o mesmo arquivo (ou 50 no
  token) em 15 min, as tentativas seguintes recebem `429 tentativas-de-senha` com `Retry-After`. O decifrado também
  passa pelo antivírus. O que o Lince não decifra (ODF cifrado com Blowfish ou AES-GCM, Word com ofuscação XOR) volta
  como `arquivo-protegido`, com o motivo em `detail`; o arquivo que a senha certa abre, mas está corrompido, volta
  igual, com o motivo, sem contar como senha errada. O pacote decifrado acima dos limites de leitura (zip bomb dentro
  do ODF) volta como `422 documento-recusado`. A decifração tem fila justa própria, com poucas vagas.
- **Modo `tarefas`** (`-F modo=tarefas`): o Lince não chama IA. Cada documento volta com `tarefas` (imagem em base64,
  instrução, onde está, `chave` de cache e `tokens_estimados`) e um `plano` opaco, assinado pelo servidor para o token
  e válido por 24 h. Quem chama lê as imagens com o próprio modelo e manda `POST /v1/montagens`; nada fica guardado
  no servidor. Com várias réplicas, todas precisam do mesmo `LINCE_SEGREDO` (32+ caracteres aleatórios); sem ele, o
  plano só monta na instância que o entregou. O plano leva o identificador da chave que o selou: depois de um
  reinício sem `LINCE_SEGREDO` (ou numa réplica com outro segredo), a montagem responde `422 plano-de-outra-chave`, e
  a saída é refazer a fase 1; `422 plano-invalido` é só o plano alterado ou de outro token. Cada documento devolve
  até 200 tarefas e cada sessão, 300 somando o lote: cada tarefa leva a imagem em base64 no resultado, e a resposta
  inteira é montada na memória. As que passam ficam nas pendências do preparo, pelas páginas (`páginas 188–207: teto
  de 200 tarefas por documento`), e `-F max_tarefas=N` baixa o teto do documento (nunca sobe). O detalhe ampliado
  de uma figura de página escaneada, complemento da página que já vai inteira, sai de uma cota à parte: 20 por sessão
  (500 com imagens à parte), com o que passar nas pendências (`página 12: detalhe ampliado não lido (…)`).
- **Imagens à parte** (`-F imagens=separadas`, no modo `tarefas`): as tarefas vêm sem a imagem, com `imagem_bytes`,
  e cada imagem é buscada em `GET /v1/sessoes/{id}/itens/{item}/tarefas/{tarefa}/imagem` assim que o documento dela fica `pronto`,
  sem esperar o resto do lote. A resposta da sessão fica pequena, nenhuma resposta leva centenas de MB, e o teto
  sobe para 1.000 tarefas por documento e 5.000 por sessão (um PDF de ~500 páginas escaneadas entra inteiro). Cada
  imagem conta no teto de retenção do token até a primeira busca; dá para buscar de novo enquanto a sessão existir, e
  ela fica até 15 min depois de concluída enquanto houver imagem não buscada. Na biblioteca, `Leitor.preparar(...,
  imagens_em=pasta)` grava as imagens em `pasta/{id}.png` em vez de trazê-las na memória.
- **Prazo**: com `prazo=20`, cada documento tem 20 s a partir do início da leitura dele (a espera na fila não
  conta; a extração nativa conta: no PDF, a faixa de páginas que não começa a tempo não é lida, e a página que começa
  depois do prazo entra só com o texto); o que a IA não leu a tempo aparece em
  `cobertura.pendentes` como `prazo esgotado`.
- **Fila justa**: os documentos são atendidos em rodízio entre tokens, então quem manda 500 não trava quem
  mandou 1. Até 16 documentos em leitura ao mesmo tempo por instância. As montagens (`POST /v1/montagens`) têm fila
  justa própria, com até 2 ao mesmo tempo: não esperam atrás de leituras presas na IA nem tomam a vaga delas.
- **PDF em processos**: a fase 1 do PDF (o texto de cada faixa de 50 páginas, a análise, a renderização e os
  recortes de cada página) roda num pool de processos, um por CPU do contêiner (o cpuset, por
  `os.sched_getaffinity`, e a cota de CPU do cgroup, como `--cpus`; até 8, `limites.PROCESSOS_PDF_MAX`). Sem
  trabalho por 15 s, os processos são trocados por novos, que sobem no próximo PDF: o documento lido não fica aberto
  neles. As páginas de um mesmo documento e os documentos diferentes andam em paralelo, com fila justa entre
  documentos: um PDF de 2.000 páginas não segura os outros. O plano sai igual ao da leitura em série (texto, tarefas
  e recortes). Se um processo cai, ele é trocado e o documento é lido de novo, uma vez; sem processos, a leitura
  segue em série. Cada fase 1 deixa uma linha no log com o tempo de cada etapa (abrir, inspecionar, coletar,
  regiões, renderizar, recortar), a sessão e o documento.
- **Isolamento**: um token nunca vê sessão nem referência de outro. `LINCE_TOKENS` aceita vários tokens
  separados por vírgula, um por plataforma; cada um pode ter o próprio teto de retenção como `nome:token:teto`
  (`qa:abc123:2G`, `prod:def456:4G`; sem teto, vale o padrão). Para uso local sem token: `lince-servidor --sem-autenticacao`.
- **Memória**: no Linux com glibc, o servidor (`lince-servidor`) fixa o limite de `mmap` do alocador em 16 MB, o que
  desliga o ajuste dinâmico que deixava as arenas das threads fragmentadas, e, a cada 60 s, devolve ao sistema a
  memória livre que o alocador guardou (`malloc_trim`). O processo volta perto do tamanho de repouso depois de uma carga, em vez de
  ficar no teto do contêiner. Em outra libc (Alpine/musl) nada muda.
- **Limites**: 100 MB por envio (com `Content-Length`), 50 arquivos por sessão, 64 documentos pendentes e 1 GiB
  de resultado esperando entrega por token (cerca de 6 documentos pesados de uma vez com as imagens embutidas; com
  `imagens=separadas`, um documento grande sozinho pode passar dele, veja Deploy), guardado num diretório
  temporário em disco, e não na memória do processo (veja Deploy: volume de disco em `/tmp`). O resultado deixa
  de contar no teto assim que é entregue. Acima do teto, `429` com `Retry-After` (quando o próximo resultado não
  buscado vence) e `em_uso_bytes` e `teto_bytes` no corpo. A montagem aceita até 20 mil
  respostas e 64 M caracteres delas (acima, `413 envio-grande`, com o teto que passou no detalhe) e põe leituras no resultado até ele chegar a 16 M caracteres,
  contando o texto nativo: a leitura da mesma imagem repetida entra uma vez, e as outras posições levam só a
  referência. As que passam desse teto ficam em `cobertura.pendentes` (`resultado grande demais`), com o texto nativo
  no lugar, como na leitura com a IA do Lince. O teto vale para as leituras: o texto nativo sai sempre inteiro, mesmo
  que sozinho passe dele. No `.xlsb` que só o leitor tolerante abre, a tabela de strings compartilhadas tem teto de 1
  milhão de strings e 64 MB de texto; acima disso, o arquivo é recusado.
- **Escala**: as sessões ficam na memória da instância. Para várias réplicas, use `Prefer: wait` (resposta na
  mesma conexão) ou afinidade por id da sessão no balanceador.

## Documento como código (edição por IA)

Para uma IA editar um documento sem estragar layout, mestres, animações e gráficos, ela precisa da estrutura com
endereços estáveis. Com `codigo=sim` no envio, cada PPTX e DOCX traz `resultado.codigo`, com um id tirado do
próprio arquivo para cada peça:

- **PPTX:** slides, formas, parágrafos, células de tabela e séries de gráfico (`sld:258/sp:2/p:0`).
- **DOCX:** parágrafos e tabelas (cada célula traz os ids dos parágrafos dela), estilos e comentários. O id do
  parágrafo é o `w14:paraId` que o Word grava (`p:1A2B3C4D`); em arquivo sem ele, a posição no documento (`p:n12`),
  e aí vale mandar `se_texto`.
- **XLSX:** abas, células com valor, fórmula e data (`Fretes!B3`), mesclagens, tabelas e nomes definidos.

`POST /v1/edicoes` recebe o arquivo e as operações, aplica tudo ou nada e devolve o relatório: o que mudou, o diff
por parte, avisos (texto que pode transbordar) e o código novo. O arquivo editado sai em `GET /v1/edicoes/{id}/arquivo`.

```bash
curl -H "Authorization: Bearer $LINCE_TOKEN" -F arquivo=@deck.pptx \
     -F 'operacoes={"base_sha256":"<codigo.sha256>","operacoes":[
           {"op":"texto","alvo":"sld:258/sp:2/p:0","se_texto":"Título antigo","texto":"Título novo"},
           {"op":"valor_grafico","alvo":"sld:260/sp:5/ser:0","ponto":2,"valor":12.5},
           {"op":"ordem","slides":["sld:256","sld:259","sld:258","sld:260"]}]}' \
     http://localhost:8000/v1/edicoes
```

Operações do PPTX:

| Operação | O que faz |
| --- | --- |
| `texto` | Troca o texto de uma forma (uma linha por parágrafo) ou de um parágrafo, mantendo a formatação |
| `substituir` | Busca e troca num slide ou numa forma, mesmo com o texto partido em vários trechos de formatação |
| `notas` | Troca as notas do apresentador |
| `celula_tabela` | Troca o texto de uma célula |
| `valor_grafico` | Muda um ponto da série no gráfico e na planilha embutida dele |
| `ordem`, `remover_slide` | Reordena ou tira slides |

Operações do XLSX, escritas direto no XML da aba (o openpyxl perderia imagens e gráficos ao salvar):

| Operação | O que faz |
| --- | --- |
| `celula` | Grava um valor (número, texto, booleano ou vazio) ou uma fórmula (`=SUM(B2:B5)`, em inglês) numa célula, mantendo o estilo |
| `intervalo` | Grava uma matriz de valores a partir de uma célula; texto que começa com `=` é fórmula |
| `renomear_aba` | Renomeia a aba e atualiza as referências a ela em fórmulas, nomes, validações e gráficos |

Valor ou fórmula alterada faz o Excel recalcular tudo ao abrir, e por isso os resultados de fórmula no código novo
ainda são os antigos. A fórmula é conferida antes de entrar: sintaxe, funções conhecidas (em inglês) e o prefixo que
o Excel exige nas funções novas (`XLOOKUP` vira `_xlfn.XLOOKUP` no arquivo); matriz dinâmica (`FILTER`, `UNIQUE`…)
é recusada. Também são recusadas com o motivo: célula dentro de mesclagem, de fórmula matricial, na origem de uma
fórmula compartilhada, no cabeçalho ou na linha de totais de uma tabela, em tabela dinâmica, e aba protegida.
A fórmula também precisa citar abas e nomes que existem; referência estruturada de tabela (`Tabela1[Coluna]`) ainda
não é escrita: use o intervalo de células. Renomear recusa nome já usado por qualquer aba (inclusive de gráfico)
e pasta com a estrutura protegida, e falha fechado: se a aba antiga continuar citada em algum lugar que a edição não
atualiza (controle de formulário, VML), nada é aplicado e o erro diz onde. O pedido inteiro tem prazo de 60 s.

Operações do DOCX, que por padrão entram como **alterações controladas**: quem abre no Word vê o que a IA propôs e
aceita ou rejeita cada uma. `"revisao": false` aplica direto, e `"revisao": {"autor": "Ana"}` troca o autor (o
padrão é `Lince`).

| Operação | O que faz |
| --- | --- |
| `texto` | Troca o texto de um parágrafo, com a formatação do começo dele |
| `substituir` | Busca e troca num parágrafo ou no documento todo (sem `alvo`); corta no caractere exato, então o resto do parágrafo mantém negrito, itálico e links |
| `inserir_paragrafo_apos` | Parágrafo novo depois do alvo, com o formato dele ou com `estilo` |
| `remover_paragrafo` | Tira o parágrafo |
| `estilo_paragrafo` | Aplica um estilo do documento, pelo id ou pelo nome |
| `comentar` | Comentário no parágrafo, com `autor` |

No DOCX, um parágrafo recebe uma operação de texto por pedido, e o que já tem alteração controlada pendente no
arquivo (inclusive de formatação) é recusado até alguém aceitar ou rejeitar no Word. Imagem, campo (inclusive o
sumário), nota, equação, quebra de página, caixa de texto e controle de conteúdo no meio do parágrafo nunca são
apagados: `texto` recusa, e `substituir` só troca o trecho que não passa por eles (dentro de um controle de
conteúdo, troca). Para nenhum pedido prender o serviço, a edição de DOCX tem teto: parágrafo com mais de 200 mil caracteres ou 50 mil
elementos XML é recusado, e o pedido inteiro que passa de 60 s não aplica nada.

- **Nada se perde:** só as partes tocadas são reescritas; o resto do arquivo (mídia, mestres, partes que o Lince
  não conhece) sai idêntico em bytes. No deck real de uma empresa, com 16 slides, gráficos com planilha embutida e
  tabela, 5 edições alteraram 6 das 97 partes, e a renderização antes e depois mostrou o layout intacto.
- **Concorrência:** `se_texto` e `base_sha256` recusam a edição (409) se o documento mudou desde a leitura.
- **Formatos:** PPTX e PPTM; DOCX e DOCM; XLSX e XLSM.

## Deploy

A imagem roda sem root e tem healthcheck em `/saude`. Ela só grava em `/tmp`: o documento enquanto é lido e os
resultados esperando entrega (até o teto de cada token). Monte um volume de disco em `/tmp`, e não `tmpfs`: `tmpfs`
é memória e conta no limite do contêiner. Reserve nele a soma dos tetos dos tokens com folga: o teto é conferido na
entrada de cada envio, e um documento já aceito guarda o resultado inteiro, então com muitos documentos em leitura
o uso pode passar do teto por alguns resultados. No modo `tarefas` com `imagens=separadas`, um documento de 1.000
tarefas guarda de 0,3 a 2 GB de imagens até elas serem buscadas: dimensione o volume com essa folga. A fase 1 do PDF usa um processo por CPU: reserve 4 CPUs para uma
base de conhecimento que recebe PDFs grandes em lote (na bancada, o relatório pesado de 32 páginas cai para menos de
um terço do tempo em série com 4) e cerca de 300 MB de memória por CPU, além do que o serviço já usa. Tags publicadas:
`X.Y.Z` e `X.Y`, para `linux/amd64` e `linux/arm64`, com atestado de procedência do GitHub.

```yaml
services:
  lince:
    image: ghcr.io/yefclub/lince:0.1
    environment:
      LINCE_TOKENS: ${LINCE_TOKENS}
    ports:
      - "8000:8000"
    read_only: true
    volumes:
      - lince-tmp:/tmp # disco: o documento enquanto é lido e os resultados até a entrega
volumes:
  lince-tmp:
```

Coloque atrás de um proxy reverso com TLS e timeout de leitura acima de 300 s.

### Antivírus (opcional)

Com `LINCE_CLAMAV=host:porta`, todo arquivo recebido passa pelo [ClamAV](https://www.clamav.net/) antes de ser
lido ou editado. Arquivo infectado recusa o envio inteiro (`422 arquivo-infectado`, com o nome da assinatura); antivírus fora
do ar recusa com `503` em vez de ler sem varrer. Sem a variável, nada muda. O ClamAV roda como serviço à parte: o
Lince só fala o protocolo do `clamd` pela rede. As variáveis estão em [`.env.example`](.env.example).

```yaml
services:
  lince:
    image: ghcr.io/yefclub/lince:0.1
    env_file: .env            # LINCE_TOKENS e LINCE_CLAMAV=clamav:3310
    depends_on: [clamav]
    ports: ["8000:8000"]
    read_only: true
    volumes: [lince-tmp:/tmp]
  clamav:
    image: clamav/clamav:stable  # baixa e atualiza as assinaturas sozinho
    volumes: [clamav-db:/var/lib/clamav]
volumes:
  lince-tmp:
  clamav-db:
```

No `clamd.conf`, `StreamMaxLength` precisa ser pelo menos `100M`, que é o teto de envio do Lince.

### Cache das leituras da IA (opcional)

Com `LINCE_REDIS=redis://host:6379/0`, a transcrição que a IA fez de cada recorte ou página fica no Redis por
`LINCE_CACHE_DIAS` dias (padrão 30). A mesma imagem, com a mesma instrução e o mesmo modelo, não é paga de novo, nem
em outro envio nem em outra versão do Lince. Fica a transcrição em texto puro, sob o hash da imagem; numa página
escaneada, ela é o texto da página. O arquivo nunca é guardado. Resposta vazia ou lote que a IA devolveu quebrado não
entram no cache: a próxima tentativa lê de novo.

O cache é **separado por token**: um cliente não descobre o que outro leu nem recebe resposta gravada por outro.
Sem a variável, não há cache. Com o Redis fora do ar, o Lince lê normalmente pela IA e só volta a tentar o Redis 30 s
depois de uma falha.

**Redis:** use uma instância (ou um banco) com teto de memória e descarte das chaves antigas, por exemplo
`maxmemory 2gb` e `maxmemory-policy allkeys-lru`. Não divida a memória com um Redis de filas que exige `noeviction`
(BullMQ, Sidekiq e afins): as transcrições acumulam, e quando a memória acaba quem cai são as filas. As chaves levam o
prefixo `lince:leitura:`.

Na biblioteca, passe o cliente síncrono que a plataforma já tem, com `socket_timeout` definido (sem ele, um Redis
travado prende a leitura): `lince.Leitor(ia=..., cache=lince.CacheRedis(cliente))` (instale com
`pip install "lince[redis]"`), ou qualquer objeto com `obter(chave)` e `guardar(chave, texto)`.

## Formatos

O formato vem da extensão do nome do arquivo. Qualquer outra extensão é recusada pela API com `415
formato-nao-suportado`, antes do upload entrar na fila. Na biblioteca e na linha de comando, um arquivo com
extensão fora da lista (ou sem extensão) é lido pelo conteúdo quando traz o marcador do formato; sem marcador, a
leitura falha com `lince.FormatoNaoSuportado`.

| Tipo | Extensões | Leitura |
| --- | --- | --- |
| PDF | `.pdf` | Nativo, escaneado ou misto, roteado por página |
| Word e texto rico | `.docx` `.docm` `.doc` `.odt` `.rtf` `.epub` | Texto, tabelas e imagens; texto oculto do `.docx` vai para os alertas; títulos do EPUB pelo sumário do livro |
| Apresentação | `.pptx` `.pptm` `.ppsx` `.ppsm` `.ppt` `.pps` `.pot` `.odp` | Slides, notas, tabelas, gráficos com os dados e fluxogramas de formas e conectores em Mermaid |
| Planilha | `.xlsx` `.xlsm` `.xlsb` `.xls` `.ods` `.csv` `.tsv` | Abas como tabelas e gráficos com os valores das séries; CSV e TSV com separador e codificação detectados |
| Imagem | `.png` `.jpg` `.jpeg` `.webp` `.tif` `.tiff` `.bmp` `.gif` | Pelo modelo de visão |
| Página da web | `.html` `.htm` | Títulos, listas, tabelas e links; imagem embutida (`data:`) e desenho SVG lidos pela IA, imagem externa nunca baixada; texto escondido pela própria tag ou pela folha `<style>` da página vai para os alertas |
| Desenho vetorial | `.svg` | Desenhado (resvg) e lido pela IA; o texto do desenho fica no corpo e título e descrição vão para as propriedades. Referência a arquivo local ou endereço externo nunca entra no desenho |
| Texto | `.txt` `.md` `.json` `.yaml` `.yml` `.xml` `.tex` | Como está |

Documento como código e edição: `.pptx` e `.pptm` (`.ppsx` só na leitura do código).

Cabeçalho e rodapé de `.docx`, `.docm`, `.doc`, `.rtf`, `.xlsx`, `.xlsm`, `.xls`, `.ppt`, `.pps`, `.pot`, `.odt`, `.ods` e `.odp`
saem do corpo e ficam nos metadados, em `cabeçalho/rodapé`, com número de página e data legíveis
(`Página [página] de [páginas]`). Abas ocultas do `.xlsx`, do `.xls` e do `.ods` ficam em `abas_ocultas`, e o começo do
conteúdo delas (até 500 caracteres) vai para `texto_oculto_removido`, fora do corpo e conferido contra prompt
injection. Gráfico e imagem de aba oculta também ficam fora do corpo; no `.xls`, que não diz de que aba é cada
imagem, as imagens de um arquivo com aba oculta ficam de fora, registradas em `partes_ilegiveis`. As notas de célula
do `.xls` e do `.ods` saem como as do `.xlsx`. Arquivo com macro
ganha `macros: true`: VBA no Office (OOXML, inclusive `.xlsb`, e `.doc`, `.xls`, `.ppt`, `.pps` e `.pot`), macro do Excel 4.0
(`.xlsx`, `.xlsm`, `.xlsb` e `.xls`) e macro do LibreOffice. A macro nunca é executada.

Cada extensão da tabela é testada no CI com um arquivo real em `tests/fixtures/reais/`: os de Word, Excel,
PowerPoint, OpenDocument, RTF, EPUB, PDF, HTML, SVG, CSV e imagem vêm dos conjuntos de teste públicos do Apache POI e do
Apache Tika, gravados pelos próprios programas; `.pps`, `.pot`, `.htm`, `.jpeg` e `.tiff` são cópias com outra extensão, e os de
texto foram escritos à mão. O `.xlsb` gravado fora da especificação (como o do Excel 2007 Beta 2), que o leitor do
corpo recusa, é lido registro a registro: valores, fórmulas com o resultado guardado e strings compartilhadas, e o
caminho fica registrado em `partes_ilegiveis`.

E-mail (`.eml`, `.msg`) e arquivos compactados (`.zip`) ainda não são aceitos.

Arquivo protegido por senha: PDF com senha de abertura (pela PDFium), Office OOXML e os binários `.doc`, `.xls` e
`.ppt` (pelo [msoffcrypto-tool](https://github.com/nolze/msoffcrypto-tool)) e ODF no padrão ODF 1.2 (AES-256-CBC com
PBKDF2, como grava o LibreOffice) são decifrados com a senha. Cifras fora disso ficam reconhecidas, com o motivo.

## Instalação

```bash
pip install "lince @ git+https://github.com/Yefclub/lince"              # biblioteca
pip install "lince[servidor] @ git+https://github.com/Yefclub/lince"    # + API HTTP
pip install "lince[emf] @ git+https://github.com/Yefclub/lince"         # + desenho de EMF e WMF
```

O desenho de EMF e WMF (`lince[emf]`, metafile-render) é opcional: ele só tem wheel para Linux glibc, macOS e
Windows, e ainda não instala no Python 3.15. Sem ele, a imagem EMF ou WMF fica marcada no texto e entra em
`cobertura.pendentes` com o motivo; o resto do documento é lido igual.

**Alpine (musl).** Quem roda em Alpine deve usar o Lince como serviço: a imagem de referência
`ghcr.io/yefclub/lince` (Debian slim, Python 3.14, com o `lince[emf]`), chamada pela API HTTP, ao lado da aplicação.
Instalar a biblioteca no próprio Alpine é possível, mas caro: o `pdf-inspector` e o `html-to-markdown` não publicam
wheel musllinux, e o `pip` compila os dois a partir do código-fonte. O Rust do `apk` (`apk add rust cargo`) é antigo
demais para o `html-to-markdown`; use o Rust estável do `rustup` com o `build-base` (compilador C e cabeçalhos). Na
medição da issue #40, a compilação levou cerca de 16 min. O `lince[emf]` não instala em Alpine. A instalação direto do
GitHub precisa do `git`, que a imagem `python:*-alpine` não traz.

```sh
apk add build-base curl git
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
. "$HOME/.cargo/env"
pip install "lince @ git+https://github.com/Yefclub/lince"
```

Linha de comando:

```bash
lince relatorio.pdf --url https://openrouter.ai/api/v1 --modelo seu/modelo --chave-arquivo ~/.chave --saida saida/
```

## Dependências

Todas com licença permissiva: [anydoc](https://github.com/firecrawl/anydoc) (MIT),
[pdf-inspector](https://github.com/firecrawl/pdf-inspector) (MIT), [pypdfium2](https://github.com/pypdfium2-team/pypdfium2)
(Apache-2.0/BSD-3), openpyxl (MIT), python-pptx (MIT), Pillow (MIT-CMU), lxml (BSD-3), defusedxml (PSF),
[olefile](https://github.com/decalage2/olefile) (BSD-2), [msoffcrypto-tool](https://github.com/nolze/msoffcrypto-tool)
(MIT) com cryptography (Apache-2.0/BSD-3), [html-to-markdown](https://github.com/xberg-io/html-to-markdown) (MIT), tinycss2 (BSD-3); na API, Starlette e Uvicorn (BSD-3) e
python-multipart (Apache-2.0). Nada de GPL/AGPL. O CI e o build da imagem reprovam qualquer dependência fora
dessa lista, e a imagem leva `THIRD_PARTY_NOTICES.md` gerado do que foi instalado.

Atualizações: o Dependabot abre PR semanal (dependências, actions e imagem base), com espera de 3 dias após
cada publicação; patch e minor entram sozinhos quando o CI passa.

## Estado

### Medições reproduzíveis

```bash
uv run --extra servidor --extra emf python bench/carga_http.py --total 80 --concorrencia 8
uv run --extra servidor --extra emf python bench/qualidade.py --modelo MODELO
```

O primeiro comando faz requisições HTTP em processo com dois tokens e um provedor simulado. Mede latência,
vazão, erros, bytes por lote e memória amostrada. O segundo pede a chave em terminal protegido e **faz chamadas
pagas à OpenAI** com recortes de sete documentos de teste. Registra os hashes, modelo, versão do prompt,
tempo, tokens, custo quando informado e resultados por gabarito. Não roda no CI.

O adaptador de IA repete sem temperatura somente quando o provedor rejeita explicitamente esse parâmetro,
dentro do limite de tentativas. Respostas interrompidas geram pendência e registro de uso sem ir ao cache.
No zoom, a função de dois argumentos recebe o recorte inteiro. Se aceitar `extras`, recebe as fatias adicionais.
Ao editar gráficos de apresentação, o índice começa em zero e inclui posições vazias. Na operação `celula`,
`se_valor` distingue booleanos de números e o valor nulo exige célula vazia sem fórmula. Para comparar
uma fórmula, use `se_formula` com o sinal de igual ou `null` para exigir sua ausência.

### Bancada local

Em validação. A bancada `bench/medir.py` gera os próprios documentos (nada de arquivo de terceiro), lê com uma IA
simulada e confere o que o Lince faz: texto nativo, roteamento, montagem, texto oculto, concorrência e a fase 1 do
PDF em série e em processos (o mesmo plano nos dois, com o tempo de cada um). Ela refaz a
tabela abaixo em qualquer máquina, e a versão curta roda no CI (`tests/test_bench.py`):

```bash
uv run --extra emf python bench/medir.py
```

| Conferência | Resultado | |
| --- | --- | --- |
| Lote de faturas do mesmo modelo (PDF) | 12/12 faturas no texto, rodapé com a folha nos metadados (0.1 s) | ok |
| PDF longo | 15000/15000 linhas de 300 páginas (2.6 s) | ok |
| Currículos com injeção escondida (5 técnicas) | 5/5 removidas, 5/5 com alerta (0.2 s) | ok |
| Apresentação com gráficos e logo repetido | 5/5 slides numerados, 5/5 gráficos no lugar, 6 leituras para 10 imagens (0.2 s) | ok |
| Leitura em duas fases (IA de quem chama) | 6 tarefas, resultado igual ao da IA do Lince (0.3 s) | ok |
| Planilha grande | 100000 linhas, perfil data/texto/texto/numero/numero, corte avisado no texto (4.7 s) | ok |
| Concorrência | 42/42 documentos ao mesmo tempo, 0 erros (3.0 s) | ok |
| Pico de memória do processo | 288 MB | ok |
| Fase 1 de PDF pesado, em série e em processos | 32 páginas, 128 tarefas; sozinho 12.5 s em série e 3.9 s em 4 processos; 4 ao mesmo tempo 19.4 s e 14.1 s; plano igual (50.2 s) | ok |
| PDF escaneado no modo tarefas, imagens embutidas e à parte | 260 páginas; embutidas: 100 páginas no plano, resposta de 83 MB, pico 588 MB, disco 83 MB; separadas: 260 páginas, 520 imagens buscadas à parte, resposta de 1.6 MB, pico 57 MB, disco 164 MB; imagens em comum iguais (290.7 s) | ok |

Medido num contêiner de 4 CPUs, Python 3.13; o tempo não inclui gerar os documentos.

A qualidade da leitura pela IA depende do modelo e não entra nesta bancada. Na versão 0.1 ela foi medida uma vez,
com o mesmo modelo de visão para os dois motores, em testes no estilo olmOCR-Bench e em documentos que não podem
ser publicados, e a carga foi medida uma vez com a API. Por isso a medição abaixo não é refeita pela bancada:

| Teste (medição única, v0.1) | Docling + IA | Lince |
| --- | --- | --- |
| Bateria pública (Falcon, ANP, arXiv, Office) | 84% | 92% |
| Conjunto cego de documentos corporativos | 86% | 89% |
| Escaneados com gabarito exato (média e pesada) | 78% | 85–86% |
| Gráficos do ParseBench (pontos de dados) | 14% | 50–53% |
| Carga com 16 usuários simultâneos | 10 GB RAM, 10/160 perdidos | 1,4 GB, 0/160 perdidos |
| Carga com 200 usuários × 10 documentos | — | 2.000/2.000, 3,7 GB, 0 quedas |
| Carga com 1.000 usuários simultâneos × 3 documentos | — | 3.000/3.000 processados, 0 perdidos, 3,4 GB, 0 quedas |

## Contribuição e segurança

Issues são bem-vindas; pull requests ficam com o mantenedor ([CONTRIBUTING.md](CONTRIBUTING.md)).
Vulnerabilidade: relato privado, veja [SECURITY.md](SECURITY.md).

## Licença

MIT © Yef
