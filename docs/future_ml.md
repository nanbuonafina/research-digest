# Roadmap de IA/ML (V2–V4)

A V1 é deliberadamente sem ML. Ela produz, todo dia, os dados que as próximas
versões precisam: **papers** (corpus), **digests enviados com posição e score**
(o que a estratégia atual escolheu), **feedback manual com justificativa**
(rótulos) e **versões do perfil** (o que se buscava em cada momento).

Princípios que a arquitetura já garante:

1. Coletor não conhece ranking; digest não conhece modelo.
2. Score (`Ranker`), seleção (`SelectionEngine`) e avaliação (`evaluation`) são separados.
3. Dados originais dos papers são imutáveis (só atualizações do arXiv).
4. Feedback é append-only; rótulos manuais (`source='manual'`) e automáticos (`'automated'`) não se misturam.
5. Qualquer estratégia pode rodar sobre o mesmo conjunto de papers (offline).
6. Cada digest grava `selection_strategy`; cada item, `score` e `matched_keywords`.

## V2 — Ranking com TF-IDF

**Onde:** novo `src/ranking/tfidf.py` implementando `Ranker`.

```python
class TfidfRanker:
    name, version = "tfidf", "1"

    def __init__(self, max_features: int = 50_000):
        self.vectorizer = TfidfVectorizer(
            ngram_range=(1, 2),
            sublinear_tf=True,
            stop_words="english",
            max_features=max_features,
        )

    def rank(self, papers, context):
        docs = [f"{p.title}. {p.title}. {p.abstract}" for p in papers]  # título com peso 2
        matrix = self.vectorizer.fit_transform(docs + [context.profile_text or ""])
        sims = cosine_similarity(matrix[-1], matrix[:-1]).ravel()
        scored = [ScoredPaper(p, float(s)) for p, s in zip(papers, sims)]
        return sorted(
            scored, key=lambda s: (-s.score, -s.paper.published_at.timestamp(), s.paper.arxiv_id)
        )
```

- Dependência: `scikit-learn` (adicionar em `pyproject.toml`).
- A consulta é o próprio `profiles/interest_profile.md` (já chega via
  `RankingContext.profile_text`). Opcionalmente, use o centróide dos papers
  marcados como relevantes no feedback (Rocchio: `q = α·perfil + β·relevantes − γ·irrelevantes`).
- Plugar: em `src/workflows/context.py::build_context`,
  `selection_engine=BaselineSelectionEngine(ranker=TfidfRanker())`, de
  preferência por uma variável `SELECTION_STRATEGY=baseline|tfidf`.
- Persistir scores (opcional): tabela `paper_scores(paper_id, strategy,
  score, profile_version, computed_at)` — nova migration `002_*.sql`.

## V2 — Evals

**Dataset:** `paper_feedback` com `source='manual'` (último rótulo por paper).
Mínimo útil: ~100–200 rótulos, com pelo menos 20–30% positivos. Use
`feedback-template` diariamente para rotular os papers recebidos — e também
alguns **não** selecionados (para medir recall, é preciso rotular fora do top-K).

**Contratos:** `src/evaluation/interfaces.py` (`LabeledSet`, `RankedList`,
`Metric`, `Evaluator`).

**Métricas** (para cada estratégia, sobre o mesmo conjunto de candidatos):

| Métrica | Definição (K = `DIGEST_MAX_PAPERS`) |
|---|---|
| Precision@K | relevantes no top-K / K (só conta papers rotulados) |
| Recall@K | relevantes no top-K / total de relevantes rotulados |
| F1@K | média harmônica das duas |
| NDCG@K | `DCG@K / IDCG@K`, `DCG = Σ rel_i / log2(i+1)` — sensível à ordem |
| MRR | `1 / posição do primeiro relevante` |

**Protocolo:**

1. Congelar um snapshot: candidatos de N dias + rótulos (`dataset_hash`).
2. Rodar `baseline/keyword-1`, `tfidf-1`, ... sobre o mesmo snapshot.
3. Separar treino/teste **por tempo** (rótulos antigos → treino; recentes →
   teste) para não vazar informação.
4. Gravar relatório (`evaluation_runs`) e um Markdown em `data/evals/`.
5. Comando sugerido: `python -m src.main evaluate --strategies baseline,tfidf --k 10`.

## V3 — Embeddings e busca semântica

**Contratos:** `src/embeddings/interfaces.py` (`Embedder`, `EmbeddingStore`).

1. Habilitar `pgvector` no Supabase (`create extension vector;`).
2. Migration `00X_paper_embeddings.sql`:

```sql
create table public.paper_embeddings (
    paper_id   uuid not null references public.papers(id) on delete cascade,
    model      text not null,
    embedding  vector(384) not null,
    created_at timestamptz not null default now(),
    primary key (paper_id, model)
);
create index on public.paper_embeddings using hnsw (embedding vector_cosine_ops);
alter table public.paper_embeddings enable row level security;
```

3. `Embedder` com `sentence-transformers` (ex.: `all-MiniLM-L6-v2`, 384 dims,
   roda em CPU) sobre `title + abstract`.
4. Novo comando `embed` (idempotente: `EmbeddingStore.missing()`), executado
   no `daily` após a coleta. Uma função SQL `match_papers(query vector, k)`
   exposta via RPC faz a busca por similaridade.
5. `EmbeddingRanker`: similaridade de cosseno com o embedding do perfil e/ou
   centróide dos papers relevantes. Avaliar contra TF-IDF com o mesmo protocolo.

## V4 — Recomendações personalizadas

**Contrato:** `src/recommendations/interfaces.py` (`UserSignal`, `Recommender`).

- **Sinais:** feedback (positivo/negativo), papers enviados, e futuramente
  abertos/lidos (ex.: links com redirecionamento rastreável ou marcação manual).
  Tabela `user_events(paper_id, kind, at, weight)`.
- **Perfil dinâmico:** combinar o embedding do perfil textual (versões em
  `interest_profiles`) com a média ponderada (decaimento temporal) dos papers
  relevantes recentes; penalizar similares aos irrelevantes.
- **Modelo supervisionado:** com rótulos suficientes, um classificador simples
  (regressão logística sobre embeddings + features como categoria e idade)
  gera `P(relevante)`; grave como `paper_feedback.source='automated'` com
  `source_detail='logreg-v1'` ou em `paper_scores`.
- **Diversidade/exploração:** MMR para evitar papers quase idênticos e uma
  pequena fração de exploração para não “fechar” o perfil.
- **Integração:** um `RecommenderSelectionEngine` que satisfaz `SelectionEngine`;
  o restante do pipeline (digest, e-mail, histórico) não muda.

## Como usar o feedback hoje

```sql
-- dataset rotulado (último rótulo manual por paper)
select distinct on (p.arxiv_id)
       p.arxiv_id, p.title, p.abstract, p.categories, f.is_relevant, f.reason, f.created_at
from paper_feedback f join papers p on p.id = f.paper_id
where f.source = 'manual'
order by p.arxiv_id, f.created_at desc;
```

```sql
-- precisão da estratégia atual nos digests enviados
select dh.selection_strategy,
       count(*) filter (where f.is_relevant) ::float / nullif(count(f.*), 0) as precision_labeled
from digest_papers dp
join digest_history dh on dh.id = dp.digest_id and dh.status = 'sent'
left join lateral (
    select is_relevant from paper_feedback
    where paper_id = dp.paper_id and source = 'manual'
    order by created_at desc limit 1
) f on true
group by 1;
```

## Checklist para cada nova estratégia

- [ ] Implementa `Ranker` ou `SelectionEngine`, determinística dado o mesmo input/semente.
- [ ] `name`/`version` novos (gravados em `selection_strategy`).
- [ ] Avaliada contra a baseline no mesmo snapshot (Precision@K, NDCG@K).
- [ ] Configurável por variável de ambiente; baseline continua disponível.
- [ ] Novas tabelas em nova migration; nenhuma alteração destrutiva em `papers`.
