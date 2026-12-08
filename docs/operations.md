# Operação

Todos os comandos são executados na raiz do projeto. `python` abaixo significa
`.venv\Scripts\python`.

## Comandos

| Comando | O que faz |
|---|---|
| `python -m src.main daily` | Pipeline completo: valida banco → perfil → coleta → digest → e-mail. |
| `python -m src.main collect` | Coleta incremental (janela automática). |
| `python -m src.main collect --days N` | Coleta histórica dos últimos N dias (por data de submissão). |
| `python -m src.main collect --since 2026-11-01 [--until 2026-11-30]` | Coleta histórica por intervalo. |
| `python -m src.main collect --ids 2612.01234 2612.04321` | Coleta papers específicos. |
| `python -m src.main collect --dry-run` | Busca e normaliza sem gravar (não precisa de Supabase). |
| `python -m src.main generate-digest [--date AAAA-MM-DD] [--regenerate]` | Gera o digest do dia (ou da data). `--regenerate` refaz um digest **não enviado**. |
| `python -m src.main send-digest [--date AAAA-MM-DD] [--force]` | Envia o digest. `--force` reenvia um digest já enviado. |
| `python -m src.main status` | Configuração, contagens, últimas coletas e digests. |
| `python -m src.main check` | Valida configuração e conexões (não grava, não envia). |
| `python -m src.main profile-sync` | Versiona o perfil de interesses se mudou. |
| `python -m src.main feedback-import [--file CSV] [--dry-run] [--fetch-missing]` | Importa feedback manual. |
| `python -m src.main feedback-template [--date AAAA-MM-DD]` | Gera CSV de rotulagem com os papers de um digest em `data/labeling/`. |

Opção global: `--trigger scheduled|manual` (registrada em `collection_runs`),
usada antes do comando: `python -m src.main --trigger scheduled daily`.

**Exit codes:** `0` sucesso · `1` falha (ex.: arXiv/Supabase/e-mail) · `2` erro de configuração.

## Executar o pipeline

Manual, direto:

```powershell
.venv\Scripts\python -m src.main daily
```

Manual, pelo mesmo wrapper do agendador (grava em `logs\scheduler-AAAA-MM-DD.log`):

```powershell
.\scripts\run_daily.ps1
```

Rodar duas vezes no mesmo dia é seguro: papers não são duplicados, o digest
do dia é reutilizado e um digest já enviado não é reenviado.

## Agendamento (Windows Task Scheduler)

Registrar/atualizar a tarefa (horário de `SCHEDULER_TIME` no fuso `APP_TIMEZONE`):

```powershell
.\scripts\setup_scheduler.ps1
```

Ver o que seria registrado, sem alterar nada:

```powershell
.\scripts\setup_scheduler.ps1 -WhatIf
```

Outro horário:

```powershell
.\scripts\setup_scheduler.ps1 -Time 07:30
```

Executar também com o usuário deslogado (PowerShell **como Administrador**; não grava senha):

```powershell
.\scripts\setup_scheduler.ps1 -RunWhetherLoggedOn
```

Detalhes da tarefa `\ResearchDigest\ResearchDigestDaily`:

- gatilho diário; o horário em `America/Recife` é convertido para o fuso local do Windows;
- executa `scripts\run_daily.ps1 -Trigger scheduled` no diretório do projeto, com a `.venv`;
- *Start when available* (roda ao ligar o PC se o horário foi perdido), exige rede,
  não roda duas instâncias, limite de 1 h, até 2 reinícios em caso de falha de execução;
- o resultado (`Last Run Result`) é o exit code: `0x0` ok, `0x1` falha, `0x2` configuração.

Executar a tarefa agendada agora / consultar:

```powershell
Start-ScheduledTask -TaskPath '\ResearchDigest\' -TaskName 'ResearchDigestDaily'
```

```powershell
Get-ScheduledTask -TaskPath '\ResearchDigest\' | Get-ScheduledTaskInfo
```

**Atualizar** (novo horário, projeto movido de pasta): edite `SCHEDULER_TIME`
no `.env` e rode `setup_scheduler.ps1` de novo (sobrescreve a tarefa).

**Remover:**

```powershell
.\scripts\remove_scheduler.ps1
```

## Logs

| Arquivo | Conteúdo |
|---|---|
| `logs/research_digest.log` | Log estruturado (uma linha JSON por evento), rotação diária, 30 dias. |
| `logs/research_digest.log.AAAA-MM-DD` | Arquivos rotacionados. |
| `logs/scheduler-AAAA-MM-DD.log` | Saída de console de cada execução via `run_daily.ps1` (30 dias). |

Cada execução tem um `run_id` (aparece entre colchetes no console e no campo
`run_id` do JSON, e é gravado em `collection_runs.run_id`).

Últimos eventos:

```powershell
Get-Content logs\research_digest.log -Tail 30
```

Só erros:

```powershell
Get-Content logs\research_digest.log | ConvertFrom-Json | Where-Object level -eq 'ERROR' | Format-Table ts, run_id, msg, error -Wrap
```

Uma execução específica:

```powershell
Get-Content logs\research_digest.log | ConvertFrom-Json | Where-Object run_id -eq '<run_id>' | Format-Table ts, msg
```

Eventos registrados: início/fim de comando, janela da coleta, páginas
consultadas, encontrados/novos/atualizados/inalterados/duplicados/inválidos,
duração, papers selecionados e filtrados, envio (provedor e id da mensagem),
erros com exceção. Tokens e chaves são mascarados; abstracts não são logados.

## Reprocessar coleta

A coleta incremental sempre recomeça da **última coleta bem-sucedida** menos
`ARXIV_OVERLAP_HOURS`; uma coleta falha ou parcial nunca avança a janela.
Portanto, após uma falha basta rodar de novo:

```powershell
.venv\Scripts\python -m src.main collect
```

Para recuperar um período específico (ex.: o PC ficou desligado vários dias):

```powershell
.venv\Scripts\python -m src.main collect --since 2026-12-01
```

Reprocessar é idempotente (upsert por `arxiv_id`, sem duplicar).

## Reenviar digest

Digest com falha de envio (`status=failed`) — o próximo `daily` reenvia
automaticamente; para reenviar já:

```powershell
.venv\Scripts\python -m src.main send-digest
```

Reenviar um digest **já enviado** (manual, explícito):

```powershell
.venv\Scripts\python -m src.main send-digest --date 2026-12-07 --force
```

Refazer a seleção de um digest ainda não enviado (o arquivo anterior é
mantido; o novo vira `AAAA-MM-DD-2.md`):

```powershell
.venv\Scripts\python -m src.main generate-digest --regenerate
```

## Recuperar falhas

| Sintoma (`status`/logs) | Causa provável | Ação |
|---|---|---|
| exit code `2`, `configuration error` | `.env` ausente/inválido | Corrigir `.env`; `python -m src.main check`. |
| `database: ERROR ... missing migrations` | migration não aplicada | Aplicar as migrations pendentes de `migrations/` em ordem. |
| `permission denied ... (42501)` | privilégios do backend ausentes | Aplicar `migrations/002_service_role_grants.sql`. |
| `database: ERROR ... 401/Invalid API key` | chave errada | Conferir `SUPABASE_SECRET_KEY` (secret key, não a publishable). |
| `database: ERROR ... ConnectError` / projeto pausado | sem internet ou projeto Free pausado | Reativar o projeto no painel (**Restore**) e rodar de novo. |
| coleta `failed` com `arXiv API unavailable` | instabilidade do arXiv | Nada: a próxima execução recobre a janela. Ou `collect` manual mais tarde. |
| coleta `partial` (cap atingido) | janela grande demais | `collect --since ...` ou aumentar `ARXIV_MAX_TOTAL_RESULTS`. |
| digest `failed`, erro `Resend returned HTTP 403/422` | remetente/domínio não verificado ou destinatário não permitido | Ver [setup §4](setup.md#4-configurar-o-provedor-de-e-mail-resend); depois `send-digest`. |
| digest `sending` preso | processo interrompido durante o envio | `send-digest` (mesma *idempotency key*: o Resend não duplica dentro de 24 h). |
| digest `empty` | nada novo/selecionado | Normal. Ajuste `SELECTION_*`/`DIGEST_LOOKBACK_DAYS` ou `DIGEST_SEND_EMPTY=true`. |
| `unknown timezone: America/Recife` | pacote `tzdata` ausente (Windows) | Reinstalar as dependências na `.venv`. |
| coleta com 0 papers numa segunda-feira | janela não cobre o anúncio do fim de semana | Normal; a sobreposição de 96 h resolve, ou `collect --days 5`. |
| `running scripts is disabled on this system` | política de execução do PowerShell | `powershell -ExecutionPolicy Bypass -File .\scripts\setup_scheduler.ps1` (a tarefa já usa `Bypass`). |

## Feedback manual

1. Gere uma planilha com os papers de um digest (ou use `data/labeled_papers.csv`):

```powershell
.venv\Scripts\python -m src.main feedback-template --date 2026-12-07
```

2. Preencha `is_relevant` (`true/false`, `1/0`, `sim/não`) e `reason`.
   Linhas vazias ou sem rótulo são ignoradas.
3. Confira e importe:

```powershell
.venv\Scripts\python -m src.main feedback-import --file data/labeling/2026-12-07.csv --dry-run
```

```powershell
.venv\Scripts\python -m src.main feedback-import --file data/labeling/2026-12-07.csv
```

Reimportar o mesmo arquivo não duplica. Mudar um rótulo gera um novo registro
(o histórico é preservado). Use `--fetch-missing` para buscar no arXiv papers
que ainda não estão no banco.

## Volume e limites

Com as 8 categorias padrão, sem `ARXIV_KEYWORDS`, o arXiv publica da ordem de
1.000 entradas/dia (incluindo novas versões e cross-lists). Cada paper ocupa ~2–3 KB
com índices ⇒ ~1 GB/ano, acima dos 500 MB do plano Free do Supabase em alguns
meses. Opções quando necessário: definir `ARXIV_KEYWORDS` (coleta só o que
interessa), reduzir categorias, ou migrar para o plano Pro. Acompanhe em
**Supabase → Reports → Database size**.

A execução diária faz ~10–40 requisições ao arXiv (páginas de 200, 3 s entre
elas, sobreposição de 96 h) e leva alguns minutos.
