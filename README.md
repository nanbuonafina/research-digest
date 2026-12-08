# Research Digest

Sistema pessoal de curadoria científica: coleta diariamente papers de
tecnologia do **arXiv**, armazena os metadados no **Supabase**, seleciona os
mais alinhados aos seus interesses e envia um **digest por e-mail** — de forma
automatizada, com histórico e feedback manual para alimentar futuros modelos
de recomendação.

## Objetivo

Manter contato frequente com pesquisas recentes, descobrir trabalhos
relevantes, criar o hábito de leitura de papers e construir uma base histórica
(papers + feedback) para, nas próximas versões, treinar e avaliar um sistema
de recomendação próprio.

## Funcionalidades (V1)

- Coleta pela **API oficial do arXiv**: filtros de categoria e palavra-chave,
  janela configurável, paginação, rate limit (1 req/3 s), retries com backoff
  exponencial, coleta incremental com **janela de sobreposição** e carga histórica.
- Normalização, validação (Pydantic) e **deduplicação** (no lote e no banco,
  respeitando versões do arXiv).
- Persistência no **Supabase/PostgreSQL** com migrations versionadas, constraints,
  índices e **RLS**.
- **Motor de seleção** determinístico (categorias, palavras-chave, data,
  não enviados, limite) atrás de uma interface substituível por ML.
- **Digest** em Markdown (salvo em `data/digests/AAAA-MM-DD.md`) e HTML
  responsivo, com resumo condensado sem LLM.
- **E-mail** via Resend atrás da interface `EmailProvider`; nunca marca como
  enviado sem confirmação; não reenvia automaticamente; reenvio manual.
- Histórico de **coletas**, **digests** e **tentativas de envio**.
- **Feedback manual** via CSV com importação idempotente.
- **Perfil de interesses** versionado (`profiles/interest_profile.md`).
- CLI com comandos independentes; **agendamento no Windows Task Scheduler**.
- **Logs estruturados** (JSON, rotação diária, `run_id` por execução, segredos mascarados).

## Stack

| | |
|---|---|
| Linguagem | Python 3.12 |
| Banco | Supabase (PostgreSQL) via `supabase-py`; migrations SQL em `migrations/` |
| Coleta | `httpx` + `defusedxml` (Atom) |
| Validação/config | `pydantic`, `pydantic-settings` |
| Templates | `jinja2` |
| E-mail | Resend (API HTTP) |
| Agendamento | Windows Task Scheduler + PowerShell |
| Qualidade | `pytest`, `respx`, `ruff`, type hints |

## Arquitetura

```
arXiv API → Collector → Normalizer → Deduplicator → Supabase Repository → PostgreSQL
                                                                              │
                         E-mail (Resend) ← Digest Generator (MD/HTML) ← Selection Engine
```

Domínio (`src/domain`) e regras de negócio dependem apenas de **protocolos**;
Supabase, arXiv e Resend são implementações plugáveis, montadas em
`src/workflows/context.py`. Detalhes, decisões e pontos de extensão em
[`docs/architecture.md`](docs/architecture.md); modelo de dados em
[`docs/database.md`](docs/database.md).

```
src/
  main.py                 CLI
  core/                   config, logging, exceptions
  domain/                 models (Pydantic), ports (protocolos de repositório)
  collectors/             cliente e parser da API do arXiv
  processors/             normalizer, deduplicator
  database/               cliente Supabase e repositórios
  selection/              SelectionEngine + baseline
  ranking/                Ranker + KeywordRanker (baseline)
  digest/                 summarizer, generator, templates/
  notifications/          EmailProvider + Resend
  feedback/               importação do CSV
  profiles/               versionamento do perfil de interesses
  workflows/              collect, digest, daily_pipeline, status, context
  evaluation/ embeddings/ recommendations/   contratos para V2–V4
migrations/               SQL versionado
scripts/                  run_daily.ps1, setup_scheduler.ps1, remove_scheduler.ps1
profiles/                 interest_profile.md
data/                     digests/, labeled_papers.csv
tests/                    unit/, integration/, fixtures/
docs/                     architecture, database, setup, operations, future_ml
```

## Pré-requisitos

- Windows 10/11, PowerShell 5.1+, Git
- Python 3.12 (recomendado instalar via `uv`)
- Conta **Supabase** (Free) e conta **Resend** (Free) — passo a passo em [`docs/setup.md`](docs/setup.md)

## Instalação

```powershell
python -m pip install --user uv
```

```powershell
python -m uv venv --python 3.12 .venv
```

```powershell
python -m uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
```

```powershell
Copy-Item .env.example .env
```

## Configuração

1. Preencha o `.env` (Supabase, Resend, destinatário). Todas as variáveis estão
   comentadas em [`.env.example`](.env.example).
2. Aplique, em ordem, os arquivos de [`migrations/`](migrations) (`001`, `002`)
   no SQL Editor do Supabase.
3. Valide:

```powershell
.venv\Scripts\python -m src.main check
```

## Execução manual

```powershell
.venv\Scripts\python -m src.main daily
```

Etapas isoladas:

```powershell
.venv\Scripts\python -m src.main collect
```

```powershell
.venv\Scripts\python -m src.main generate-digest
```

```powershell
.venv\Scripts\python -m src.main send-digest
```

```powershell
.venv\Scripts\python -m src.main status
```

Referência completa (coleta histórica, reenvio, feedback, recuperação de falhas)
em [`docs/operations.md`](docs/operations.md).

## Execução automatizada

```powershell
.\scripts\setup_scheduler.ps1
```

Registra a tarefa diária `\ResearchDigest\ResearchDigestDaily` no horário
`SCHEDULER_TIME` (fuso `America/Recife`). Para remover:
`.\scripts\remove_scheduler.ps1`. A aplicação continua funcionando sem o
agendador.

## Testes

```powershell
.venv\Scripts\python -m pytest
```

```powershell
.venv\Scripts\ruff check .
```

Os testes unitários não acessam serviços externos (HTTP mockado com `respx`,
repositórios em memória). Testes de integração com Supabase/arXiv/Resend reais
ficam em `tests/integration` e só rodam com `RUN_INTEGRATION=1`
(ver [`docs/setup.md`](docs/setup.md#11-testes-de-integração-opcional)).

## Troubleshooting

| Problema | Solução |
|---|---|
| `unknown timezone: America/Recife` | Instale as dependências (`tzdata`) na `.venv`. |
| `Supabase is not configured` / exit code 2 | Preencha `SUPABASE_URL` e `SUPABASE_SECRET_KEY` no `.env`. |
| `missing migrations` | Aplique, em ordem, os arquivos de `migrations/` ainda não aplicados. |
| `permission denied (42501)` | Aplique `migrations/002_service_role_grants.sql`. |
| Resend `HTTP 403` / `422` | Remetente não verificado ou, com `onboarding@resend.dev`, destinatário diferente do e-mail da conta. Veja setup §4. |
| Coleta retorna 0 papers numa segunda-feira | Normal se a janela não cobre o anúncio do fim de semana; a sobreposição padrão de 96 h resolve nas execuções seguintes, ou use `collect --days 5`. |
| `running scripts is disabled on this system` | Rode `powershell -ExecutionPolicy Bypass -File .\scripts\setup_scheduler.ps1` (a tarefa já usa `Bypass`). |
| Projeto Supabase pausado | Free pausa após inatividade; reative no painel. |

Mais casos em [`docs/operations.md`](docs/operations.md#recuperar-falhas).

## Próximas versões

TF-IDF e Evals (V2), embeddings com pgvector (V3) e recomendações
personalizadas (V4) — plano detalhado em [`docs/future_ml.md`](docs/future_ml.md).
