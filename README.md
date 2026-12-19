# Cérebro compartilhado

[Português](#português) · [English](#english)

## Português

Projeto pessoal para estudar e aprender sobre **memória de agentes de IA**, e para tornar mais eficazes o meu segundo cérebro e o meu assistente pessoal. É uma memória comum a duas identidades, eu e o meu agente, construída sobre as sessões do Claude Code e as reuniões gravadas no Wispr Flow. Cada um busca no que é seu e no que foi compartilhado; o que é privado de um nunca chega ao outro.

### O que tem dentro

- **Postgres com RLS (Supabase):** todo registro tem dono, e a regra fica no banco, não no código. O worker e o conector entram com o login de cada identidade, nunca com a chave de serviço.
- **Captura automática:** um hook `SessionEnd` do Claude Code só enfileira a sessão (id e caminho); um worker agendado lê, filtra e grava. Sessão retomada ou bifurcada não é gravada duas vezes (reconhecida pelo `uuid` de cada mensagem).
- **Filtro antes de tudo:** dado de aluno (menor de idade) é barrado antes de qualquer coisa sair do computador. Conversa com dado pessoal sensível (saúde, religião, política etc.) fica privada do dono automaticamente.
- **Busca híbrida:** palavra (busca textual em português) e sentido (embeddings `voyage-4`, pgvector), com um corte de similaridade calibrado para o sistema conseguir dizer "não sei".
- **Contextual Retrieval:** cada trecho ganha um contexto gerado pelo Haiku. Todo contexto passa por uma regra mecânica (número, nome e sigla têm de estar na conversa) e por um juiz; o que inventa é recusado. Regra de ouro: a memória não acrescenta nada.
- **Fatos com duas linhas do tempo:** decisões, tarefas e promessas extraídas da conversa e classificadas como ADD, UPDATE ou NOOP. O fato substituído ganha `valido_ate`, `expirado_em` e `substituido_por`, nunca é apagado, então dá para perguntar "o que mudou sobre X".
- **Reuniões:** transcrições da pasta "Cérebro" do Wispr Flow, com os rótulos "Speaker N" trocados pelos nomes e os próximos passos do resumo virando tarefas com dono.
- **Esquecer a pedido:** apaga do banco e impede que a captura traga de volta.
- **Servidor MCP** (stdio, só biblioteca padrão) com `buscar`, `abrir` e `linha_do_tempo`. As instruções do servidor pedem a frase exata antes da resposta, a resposta só com id e data, e uma passada final que apaga o que não tem fonte.
- **Avaliação de ponta a ponta:** o Claude de verdade pergunta pelo conector, como cada identidade, em casos de vários tipos (paráfrase, outra língua, dois saltos, decisão revertida, janela de datas, premissa falsa, privacidade e injeção), com "achou a fonte" e "usou a fonte" avaliados separadamente.

### Peças

| Arquivo | O que faz |
| --- | --- |
| `cerebro/worker.py` | Fila, varredura, gravação, `esquecer`, `refazer` e a rodada de enriquecimento |
| `cerebro/filtro.py`, `cerebro/sensivel.py` | Filtro de aluno e de dado pessoal sensível |
| `cerebro/pedacos.py`, `cerebro/transcricao.py` | Leitura das sessões e corte em trechos |
| `cerebro/enriquecer.py`, `cerebro/ia.py` | Contexto (Haiku) conferido e embeddings (Voyage) |
| `cerebro/fatos.py` | Extração, conferência e decisão dos fatos |
| `cerebro/reunioes.py` | Reuniões do Wispr Flow |
| `cerebro/conector.py` | Servidor MCP |
| `supabase/migrations/` | Tabelas, RLS e funções de busca |

### Como rodar

1. Crie um projeto no Supabase, aplique as migrações de `supabase/migrations/` e crie os dois usuários.
2. Copie `.env.exemplo` para `.env` e preencha. Para barrar pastas e termos da sua instituição, copie `filtro_local.exemplo.json` para `filtro_local.json`. Os dois arquivos ficam fora do Git.
3. Registre o conector no Claude Code:

       claude mcp add --scope user cerebro -e CEREBRO_IDENTIDADE=igor -- python -I scripts/conector.py

4. Rode o worker (`python -m cerebro.worker fila`, `varrer`, `reunioes`, `enriquecer`) ou agende `scripts/rodar_worker.py`.

## English

A personal project to study and learn about **AI agent memory**, and to make my second brain and personal assistant more effective. It is a memory shared by two identities, me and my agent, built from Claude Code sessions and meetings recorded in Wispr Flow. Each one searches its own records plus what was shared; what is private to one never reaches the other.

### What's inside

- **Postgres with RLS (Supabase):** every row has an owner, enforced in the database, not in the code. The worker and the connector sign in as each identity, never with the service key.
- **Automatic capture:** a Claude Code `SessionEnd` hook only queues the session (id and path); a scheduled worker reads, filters and stores it. Resumed or forked sessions are not stored twice (each message's `uuid` is tracked).
- **Filter first:** student data (minors) is blocked before anything leaves the computer. Conversations with sensitive personal data (health, religion, politics, etc.) automatically become private to their owner.
- **Hybrid search:** keyword (Portuguese full-text search) and meaning (`voyage-4` embeddings, pgvector), with a similarity cutoff calibrated so the system can say "I don't know".
- **Contextual Retrieval:** each chunk gets a context written by Haiku. Every context goes through a mechanical rule (numbers, names and acronyms must appear in the conversation) and a judge; anything invented is rejected. Golden rule: memory adds nothing.
- **Bitemporal facts:** decisions, tasks and promises extracted from conversations and classified as ADD, UPDATE or NOOP. A superseded fact gets `valido_ate`, `expirado_em` and `substituido_por` and is never deleted, so "what changed about X" can be answered.
- **Meetings:** transcripts from the Wispr Flow "Cérebro" folder, with "Speaker N" labels replaced by names and the summary's next steps turned into tasks with an owner.
- **Forget on request:** deletes from the database and keeps capture from bringing it back.
- **MCP server** (stdio, standard library only) with `buscar` (search), `abrir` (open) and `linha_do_tempo` (timeline). The server instructions ask for the exact quote before answering, answers only with id and date, and a final pass that removes anything without a source.
- **End-to-end evaluation:** the real Claude asks through the connector, as each identity, across case types (paraphrase, another language, two hops, reverted decision, date window, false premise, privacy and injection), scoring "found the source" and "used the source" separately.

### Running it

1. Create a Supabase project, apply the migrations in `supabase/migrations/` and create the two users.
2. Copy `.env.exemplo` to `.env` and fill it in. To block your institution's folders and terms, copy `filtro_local.exemplo.json` to `filtro_local.json`. Both stay out of Git.
3. Register the connector in Claude Code (command above).
4. Run the worker (`python -m cerebro.worker fila`, `varrer`, `reunioes`, `enriquecer`) or schedule `scripts/rodar_worker.py`.

The code and comments are in Portuguese.
