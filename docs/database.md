# Banco de dados (Supabase / PostgreSQL)

Migrations versionadas em [`migrations/`](../migrations). Cada arquivo registra
sua versão em `public.schema_migrations`; o comando `check`/`daily` verifica se
as migrations exigidas foram aplicadas.

## Modelo entidade-relacionamento

```mermaid
erDiagram
    papers ||--o{ digest_papers : "aparece em"
    papers ||--o{ paper_feedback : "recebe"
    digest_history ||--o{ digest_papers : "contém"
    digest_history ||--o{ digest_deliveries : "tentativas de envio"
    interest_profiles
    collection_runs
    schema_migrations

    papers {
        uuid id PK
        text arxiv_id UK "sem versão"
        int version
        text title
        text abstract "original"
        jsonb authors "[{name, affiliation}]"
        text_arr categories "GIN"
        text primary_category
        timestamptz published_at
        timestamptz updated_at "arXiv"
        text paper_url
        text pdf_url
        text doi
        text journal_ref
        text comment
        timestamptz collected_at
        timestamptz created_at
        timestamptz updated_at_db "trigger"
    }
    digest_history {
        uuid id PK
        date digest_date UK
        int total_papers
        int selected_papers
        text status "generated|sending|sent|failed|empty"
        text selection_strategy
        text email_recipient
        timestamptz sent_at
        text markdown_path
        timestamptz created_at
        timestamptz updated_at_db
    }
    digest_papers {
        uuid id PK
        uuid digest_id FK "cascade"
        uuid paper_id FK "restrict"
        int position "UK por digest"
        float score
        text_arr matched_keywords
        timestamptz created_at
    }
    digest_deliveries {
        uuid id PK
        uuid digest_id FK
        text provider
        text recipient
        text status "pending|sent|failed"
        text provider_message_id
        text error_message
        timestamptz attempted_at
        timestamptz completed_at
    }
    paper_feedback {
        uuid id PK
        uuid paper_id FK "restrict"
        bool is_relevant
        text reason
        text source "manual|automated"
        text source_detail
        text import_hash UK
        timestamptz created_at
    }
    interest_profiles {
        uuid id PK
        text name
        text content
        text content_hash
        int version "UK (name, version)"
        bool is_active "1 ativo por name"
        timestamptz created_at
    }
    collection_runs {
        uuid id PK
        text run_id "correlação com logs"
        timestamptz started_at
        timestamptz finished_at
        text status "running|success|partial|failed"
        text trigger "manual|scheduled"
        text mode "incremental|historical|ids"
        timestamptz window_start
        timestamptz window_end
        text_arr categories
        text_arr keywords
        int papers_found
        int papers_inserted
        int papers_updated
        int papers_unchanged
        int duplicates_in_batch
        int invalid_entries
        int pages_fetched
        text error_message
        timestamptz created_at
    }
```

## Tabelas

| Tabela | Conteúdo | Observações |
|---|---|---|
| `papers` | Um registro por paper do arXiv (versão mais recente conhecida). | `arxiv_id` único e validado por regex; `authors` deve ser array JSON; `categories` não vazio; `updated_at_db` mantido por trigger. |
| `interest_profiles` | Versões do `profiles/interest_profile.md`. | `UNIQUE(name, version)`; índice único parcial garante **no máximo um** perfil ativo por nome. |
| `paper_feedback` | Avaliações de relevância. | Append-only. `source` ∈ {`manual`, `automated`}; `import_hash` único evita importação duplicada; FK `RESTRICT` impede apagar paper com feedback. |
| `digest_history` | Um digest por data local. | `UNIQUE(digest_date)`; `status='sent'` exige `sent_at` (CHECK); `selected ≤ total`. |
| `digest_papers` | Papers de cada digest, em ordem. | `UNIQUE(digest_id, paper_id)` e `UNIQUE(digest_id, position)`; guarda `score` e `matched_keywords` da estratégia. |
| `digest_deliveries` | Cada tentativa de envio. | *Acréscimo justificado*: histórico de envios e falhas; `status='sent'` exige `provider_message_id`. |
| `collection_runs` | Cada execução de coleta. | Janela, filtros, contadores, erro e `run_id` (mesmo id dos logs). |
| `schema_migrations` | Controle de migrations aplicadas. | |
| view `unsent_papers` | Papers nunca incluídos em um digest **enviado**. | `security_invoker = true` (respeita RLS de quem consulta). |

## Decisões de modelagem

- **`paper_categories` não foi criada.** Categorias são um conjunto pequeno de
  códigos do arXiv que pertencem ao paper, sem atributos próprios e nunca
  editados pela aplicação. `TEXT[]` com índice GIN responde ao filtro de
  seleção (`categories && ARRAY[...]`) sem join, e mantém o paper como uma
  linha autocontida (o que também simplifica o upsert). Se no futuro for
  necessário metadado por categoria (peso, nome, hierarquia), uma tabela de
  referência `arxiv_categories(code PK, ...)` pode ser adicionada sem mudar
  `papers`.
- **Identidade estável.** O upsert nunca envia `id`/`created_at`: atualizações
  do arXiv mantêm `papers.id`, então `paper_feedback` e `digest_papers`
  continuam válidos. FKs para `papers` usam `ON DELETE RESTRICT` para proteger
  o histórico.
- **Imutabilidade do conteúdo.** O abstract é gravado como veio do arXiv
  (apenas espaços normalizados). Resumos condensados **não** são persistidos:
  são derivados na renderização.
- **Integridade no banco, não só no código:** CHECKs de status, contagens não
  negativas, regex do `arxiv_id`, URLs http(s), `finished_at ≥ started_at`.
- **Auditoria:** `created_at` em todas as tabelas, `updated_at_db` (trigger)
  nas mutáveis, `collected_at` em papers, `run_id` em coletas.

## Índices

| Índice | Uso |
|---|---|
| `papers(arxiv_id)` UNIQUE | upsert / deduplicação |
| `papers(published_at desc)` | seleção por data |
| `papers(updated_at desc)` | reprocessamento / auditoria |
| `papers USING gin(categories)` | filtro de categorias |
| `papers(primary_category)` | relatórios |
| `digest_papers(paper_id)` | view `unsent_papers` |
| `paper_feedback(paper_id)`, `(source, created_at)` | datasets de avaliação |
| `collection_runs(started_at desc)`, parcial `(window_end desc) where status='success'` | `status` e cálculo de janela |
| `digest_deliveries(digest_id, attempted_at desc)` | histórico de envios |

## Segurança

- **RLS habilitado em todas as tabelas, sem políticas** ⇒ os papéis `anon` e
  `authenticated` (chave pública) não leem nem escrevem nada. Além disso,
  `REVOKE ALL` explícito para esses papéis (defesa em profundidade).
- A aplicação usa a **secret key** (papel `service_role`, ignora RLS) **apenas**
  no `.env` local (não versionado). Nunca use essa chave em navegador/cliente.
- Privilégios do `service_role` são concedidos explicitamente (migration 002),
  pois projetos novos não os concedem automaticamente a tabelas criadas via SQL.
- A view usa `security_invoker`, então não “vaza” dados contornando RLS.
- A função de trigger tem `search_path` fixo e `EXECUTE` revogado do público.

## Evolução prevista (sem reestruturar as tabelas principais)

| Versão | Nova tabela (exemplo) | Relação |
|---|---|---|
| V2 | `paper_scores(paper_id, strategy, score, profile_version, computed_at)` | N scores por paper, por estratégia |
| V2 | `evaluation_runs(id, strategy, k, metrics jsonb, dataset_hash, created_at)` | relatórios de avaliação |
| V3 | `paper_embeddings(paper_id, model, embedding vector(384), created_at)` + `pgvector` | N modelos por paper |
| V4 | `user_events(paper_id, kind, at, weight)` | histórico de leitura |

`paper_feedback.source='automated'` + `source_detail` (ex.: `tfidf-v1`)
acomodam classificações automáticas sem misturá-las com rótulos manuais.

## Aplicando migrations

Veja [`setup.md`](setup.md#3-aplicar-as-migrations). Para resetar um ambiente
de teste, apague as tabelas no SQL Editor e reaplique `001_initial_schema.sql`
(o script usa `IF NOT EXISTS` e pode ser reexecutado com segurança).
