# Arquitetura

## Visão geral

O Research Digest é uma aplicação Python de linha de comando, sem servidor
permanente: cada execução (manual ou agendada) roda um fluxo curto e termina.
A persistência fica no Supabase (PostgreSQL) e a entrega por e-mail usa a API
do Resend.

```
                    ┌────────────────────────── src/main.py (CLI) ───────────────────────────┐
                    │  collect · generate-digest · send-digest · daily · status · check ...   │
                    └───────────────────────────────┬─────────────────────────────────────────┘
                                                    │ AppContext (composição / injeção)
                                                    ▼
 arXiv API ──► collectors/ArxivClient ──► processors/normalizer ──► processors/deduplicator
 (Atom XML)     paginação, rate limit,     Paper (pydantic)          lote + banco
                retry/backoff, parser                                     │
                                                                          ▼
                                             database/repositories (Supabase / PostgREST)
                                                                          │
                                                                    PostgreSQL
                                                   papers · collection_runs · digest_history
                                                   digest_papers · digest_deliveries
                                                   paper_feedback · interest_profiles
                                                                          │ view unsent_papers
                                                                          ▼
                              selection/BaselineSelectionEngine ◄── ranking/KeywordRanker
                                     (SelectionEngine protocol)        (Ranker protocol)
                                                                          │
                                                                          ▼
                                        digest/DigestRenderer ──► Markdown  (data/digests/AAAA-MM-DD.md)
                                        summarizer (determinístico) ► HTML  (e-mail + cópia local)
                                                                          │
                                                                          ▼
                                     notifications/EmailProvider ──► Resend API ──► caixa de entrada
                                     (ResendEmailProvider)
```

## Camadas

| Camada | Pacotes | Regra |
|---|---|---|
| **Domínio** | `src/domain` (`models.py`, `ports.py`) | Entidades Pydantic e contratos (protocolos) dos repositórios. Não importa nada de infraestrutura. |
| **Aplicação** | `src/workflows`, `src/selection`, `src/ranking`, `src/digest`, `src/feedback`, `src/profiles`, `src/processors` | Regras de negócio. Dependem apenas do domínio e de protocolos. |
| **Infraestrutura** | `src/collectors`, `src/database`, `src/notifications` | Integrações externas (arXiv, Supabase, Resend), atrás de interfaces. |
| **Entrada** | `src/main.py`, `scripts/*.ps1` | CLI e agendamento. |
| **Transversal** | `src/core` | Configuração, logging, exceções. |

`src/workflows/context.py` é a *composition root*: é o único lugar que conhece
as implementações concretas (Supabase, Resend, ArxivClient). Os testes criam
um `AppContext` com repositórios em memória, fonte falsa e provedor de e-mail
falso — sem alterar nenhum código de negócio.

## Responsabilidade dos módulos

| Módulo | Responsabilidade |
|---|---|
| `core/config.py` | `Settings` (pydantic-settings): lê `.env`/ambiente, valida tudo na inicialização; credenciais como `SecretStr`. `require_supabase()`/`require_email()` validam sob demanda. |
| `core/logging.py` | Logs estruturados: console legível + arquivo JSON com rotação diária (30 dias). `run_id` por execução; filtro que mascara credenciais. |
| `core/exceptions.py` | Hierarquia de erros (`CollectorError`, `RepositoryError`, `EmailDeliveryError`, ...), usada para decidir status e exit code. |
| `collectors/arxiv_collector.py` | Cliente da API oficial: monta a query, pagina, respeita 1 requisição/3 s, retry com backoff exponencial (e `Retry-After`), trata páginas vazias espúrias, limita o total. |
| `collectors/arxiv_parser.py` | Parser Atom com `defusedxml` (protege contra XML malicioso); detecta erros da API. |
| `processors/normalizer.py` | Converte entradas cruas em `Paper`: NFC, remoção de caracteres de controle, espaços colapsados, id sem versão, URLs canônicas, categorias sem duplicidade, datas UTC. |
| `processors/deduplicator.py` | Deduplica no lote (mantém a versão mais recente) e classifica contra o banco em novo/atualizado/inalterado. |
| `database/repositories/*` | Implementação Supabase dos protocolos de `domain/ports.py`; traduz erros do PostgREST em `RepositoryError`. |
| `ranking/` | `Ranker` (protocolo) + `KeywordRanker` (V1, determinístico). |
| `selection/` | `SelectionEngine` (protocolo) + `BaselineSelectionEngine` (filtros + ranker + limite). |
| `digest/` | `summarizer` (condensação determinística) e `DigestRenderer` (Jinja2: Markdown, HTML responsivo, texto puro). |
| `notifications/` | `EmailProvider` (protocolo) + `ResendEmailProvider` (HTTP, idempotency key, retries). |
| `feedback/importer.py` | Importação do CSV de rotulagem para `paper_feedback`. |
| `profiles/service.py` | Versionamento de `profiles/interest_profile.md` em `interest_profiles`. |
| `workflows/` | Orquestração: `collect`, `generate_digest`, `send_digest`, `run_daily`, `status`. |
| `evaluation/`, `embeddings/`, `recommendations/` | Apenas contratos (protocolos) para V2–V4. Sem implementação na V1. |

## Fluxo de dados do comando `daily`

1. CLI cria `run_id`, carrega e valida `Settings` (exige Supabase e e-mail).
2. `repos.ping()` — conectividade, credenciais e migrations aplicadas.
3. `sync_profile` — grava nova versão do perfil se o arquivo mudou.
4. `collect`:
   1. calcula a janela (ver abaixo) e registra `collection_runs` com `status=running`;
   2. busca no arXiv (ordenado por `lastUpdatedDate` desc, parando ao sair da janela);
   3. normaliza → deduplica no lote → compara com o banco;
   4. faz *upsert* apenas de novos e atualizados;
   5. finaliza a execução com `success` / `partial` / `failed` e contadores.
5. `generate_digest`:
   1. se já existe digest para a data local, reutiliza (sem duplicar);
   2. busca candidatos na view `unsent_papers` (publicados nos últimos `DIGEST_LOOKBACK_DAYS`, nas categorias);
   3. aplica o `SelectionEngine`;
   4. grava `digest_history` + `digest_papers`, e os arquivos `.md`/`.html` (nunca sobrescreve).
6. `send_digest`:
   1. ignora se já `sent` (sem `--force`) ou se vazio e `DIGEST_SEND_EMPTY=false`;
   2. marca `sending`, cria `digest_deliveries` `pending`;
   3. chama o provedor; **somente** com o id da mensagem confirmado marca `sent` + `sent_at`;
   4. em falha: entrega `failed`, digest `failed` (reenviável).
7. Relatório por etapa e exit code (0 ok, 1 falha, 2 configuração).

Uma falha na coleta **não** impede o digest (papers já armazenados ainda são
entregues); a execução continua marcada como falha para aparecer nos logs e no
Task Scheduler. Falha de banco ou configuração interrompe tudo.

## Decisões técnicas

| Decisão | Motivo |
|---|---|
| **Coleta incremental ordenada por `lastUpdatedDate`** | A API ignora filtro de intervalo em `lastUpdatedDate` (reescreve para `submittedDate`). Ordenar e parar ao cruzar o início da janela captura papers novos **e** novas versões de papers antigos. |
| **Janela ancorada na última execução *bem-sucedida* + sobreposição de 96 h** | Os timestamps do arXiv são de submissão, mas os papers só aparecem após o anúncio (até ~3–4 dias em fins de semana/feriados). Ancorar no último sucesso faz uma execução falha nunca “pular” período; a sobreposição cobre o atraso de anúncio. Duplicatas da sobreposição são inofensivas (dedupe + upsert). |
| **Modo histórico por `submittedDate`** | Para cargas iniciais grandes (`collect --since/--days`). |
| **`arxiv_id` sem versão como chave única; `version` em coluna própria** | Um paper = uma linha; atualizações legítimas do arXiv sobrescrevem metadados mas preservam `papers.id`, então feedback e histórico (que referenciam `id`) nunca são afetados. Versões mais antigas nunca sobrescrevem mais novas. |
| **Categorias em `TEXT[]` + índice GIN (sem `paper_categories`)** | O enunciado permite a tabela normalizada “caso seja mais adequada”. Aqui não é: categorias são atributos do paper vindos do arXiv (não editáveis, sem metadados próprios), e o filtro principal (`&&` sobreposição) é atendido pelo GIN sem joins. Ver `docs/database.md`. |
| **View `unsent_papers`** | “Ainda não enviados” fica no banco, junto da integridade. Papers de digests gerados mas não enviados continuam elegíveis. |
| **Um digest por data local (`UNIQUE digest_date`)** | Evita duplicações ao rodar duas vezes no mesmo dia. |
| **Envio só é `sent` após id do provedor + `Idempotency-Key`** | Nunca marca sucesso antes da confirmação. Se o processo cair depois do aceite e antes de gravar, o próximo envio usa a mesma chave e o Resend não duplica (janela de 24 h). Reenvio forçado gera nova chave. |
| **`digest_deliveries` (tabela extra)** | Histórico completo de tentativas (falhas inclusive) sem sobrecarregar `digest_history`. |
| **Feedback append-only com `import_hash`** | Importar o mesmo CSV duas vezes não duplica; mudar de opinião gera nova linha (histórico preservado para Evals). |
| **PostgREST via supabase-py (sem driver SQL)** | Exigência do stack; funciona com HTTPS sem expor a porta do Postgres. Migrations são aplicadas pelo SQL Editor/CLI. |
| **httpx + defusedxml + Jinja2, sem frameworks** | Dependências mínimas; nada de framework web. `tzdata` é necessário no Windows para `zoneinfo`. |
| **argparse (stdlib) para a CLI** | Suficiente; evita dependência extra. |
| **Resumo condensado por sentenças (≤220 caracteres)** | Determinístico, sem LLM, preserva frases inteiras; o abstract original fica intacto no banco. |
| **Sem processo permanente** | Cada comando termina; o agendamento é externo (Task Scheduler hoje, Cloud Run Jobs amanhã). |

## Pontos de extensão

| Quero... | Implementar | Plugar em |
|---|---|---|
| Ranking TF-IDF / embeddings | `Ranker` (`src/ranking/interfaces.py`) | `BaselineSelectionEngine(ranker=...)` em `build_context` |
| Seleção totalmente nova (ex.: recomendador) | `SelectionEngine` (`src/selection/interfaces.py`) | campo `selection_engine` do `AppContext` |
| Outro provedor de e-mail (SMTP, SES) | `EmailProvider` (`src/notifications/interfaces.py`) | `notifications/factory.py` + valor de `EMAIL_PROVIDER` |
| Outra fonte de papers | objeto com `fetch(ArxivQuery) -> FetchResult` e context manager | `source_factory` do `AppContext` |
| Outro banco | protocolos de `src/domain/ports.py` | `build_context` |
| Avaliação offline | `Metric` / `Evaluator` (`src/evaluation/interfaces.py`) | novo comando CLI |

O identificador da estratégia (`selection_strategy`) é gravado em cada digest
e o `score` + `matched_keywords` em cada `digest_papers`, permitindo comparar
estratégias ao longo do tempo. Detalhes em [`future_ml.md`](future_ml.md).

## Preparação para nuvem (Cloud Run Jobs)

- Toda configuração vem de variáveis de ambiente (Secret Manager ↔ env vars).
- Comandos são idempotentes e terminam (modelo de *job*).
- Logs também saem no console (stdout/stderr → Cloud Logging); o arquivo é opcional.
- Exit codes significativos para retry do orquestrador.
- Bastará um `Dockerfile` com `python -m src.main daily` e um Cloud Scheduler.
