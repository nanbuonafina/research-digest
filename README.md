<div align="center">

# 📚 Research Digest

**Curadoria científica pessoal: papers do arXiv selecionados para você, todos os dias, no seu e-mail.**

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Supabase](https://img.shields.io/badge/Supabase-PostgreSQL-3FCF8E?logo=supabase&logoColor=white)](https://supabase.com/)
[![arXiv](https://img.shields.io/badge/arXiv-API-B31B1B?logo=arxiv&logoColor=white)](https://info.arxiv.org/help/api/index.html)
[![Resend](https://img.shields.io/badge/E--mail-Resend-000000?logo=resend&logoColor=white)](https://resend.com/)
[![Pydantic](https://img.shields.io/badge/Pydantic-v2-E92063?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
<br>
[![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)](tests)
[![Coverage](https://img.shields.io/badge/coverage-93%25-brightgreen)](tests)
[![Ruff](https://img.shields.io/badge/code%20style-ruff-D7FF64?logo=ruff&logoColor=black)](https://docs.astral.sh/ruff/)
[![Windows](https://img.shields.io/badge/scheduler-Windows%20Task%20Scheduler-0078D4?logo=windows&logoColor=white)](docs/operations.md#agendamento-windows-task-scheduler)
[![Version](https://img.shields.io/badge/version-V1-blueviolet)](docs/future_ml.md)

[Visão geral](#visao-geral) · [Como funciona](#como-funciona) · [Tecnologias](#tecnologias) · [Início rápido](#inicio-rapido) · [Documentação](#documentacao) · [Roadmap](#roadmap)

</div>

---

<a id="visao-geral"></a>

## 🔭 Visão geral

O **Research Digest** coleta diariamente os papers mais recentes de tecnologia
publicados no **arXiv**, guarda os metadados no **Supabase**, seleciona os mais
alinhados aos seus interesses e envia um **digest por e-mail**, sem precisar de
ninguém depois de configurado.

Ele existe para:

- 🧠 manter contato frequente com pesquisas recentes em IA, ML e engenharia de software;
- 🔎 descobrir trabalhos relevantes sem garimpar o arXiv manualmente;
- 📖 criar o hábito diário de leitura de papers;
- 🗄️ construir uma base histórica de **papers + feedback** para treinar, nas
  próximas versões, um sistema de recomendação próprio.

> A V1 é deliberadamente **sem Machine Learning**: a seleção é determinística
> (categorias, palavras-chave, data). A arquitetura já está preparada para
> trocar o motor de seleção por TF-IDF, embeddings ou um recomendador, sem
> reescrever o pipeline.

<a id="como-funciona"></a>

## ⚙️ Como funciona

```mermaid
flowchart LR
    A[arXiv API] --> B[Collector]
    B --> C[Normalizer]
    C --> D[Deduplicator]
    D --> E[(Supabase<br>PostgreSQL)]
    E --> F[Selection Engine]
    F --> G[Digest Generator]
    G --> H[Markdown<br>data/digests]
    G --> I[HTML e-mail]
    I --> J[Resend] --> K[📬 Caixa de entrada]
```

| | |
|---|---|
| 🛰️ **Coleta** | API oficial do arXiv: 8 categorias de CS, filtros por palavra-chave, paginação, rate limit, retries com backoff e janela de sobreposição contra perda de papers |
| 🧹 **Processamento** | Validação com Pydantic, normalização e deduplicação que respeita as versões do arXiv |
| 🎯 **Seleção** | Motor determinístico e substituível (`SelectionEngine`): categorias, palavras-chave, data, papers ainda não enviados, limite diário |
| ✉️ **Digest** | Markdown arquivado + HTML responsivo para celular, com resumo condensado de cada paper |
| 🔁 **Confiabilidade** | Um digest por dia, nunca marcado como enviado sem confirmação do provedor, nunca reenviado automaticamente |
| 🗂️ **Histórico** | Coletas, digests, tentativas de envio, feedback manual e versões do perfil de interesses |
| ⏰ **Automação** | CLI com comandos independentes e tarefa diária no Windows Task Scheduler |

<a id="tecnologias"></a>

## 🧰 Tecnologias

| Camada | Tecnologia |
|---|---|
| Linguagem | **Python 3.12** com type hints |
| Banco de dados | **Supabase** (PostgreSQL) via `supabase-py`, migrations SQL versionadas e RLS |
| Fonte de dados | **arXiv API** (Atom) com `httpx` e `defusedxml` |
| Validação e configuração | **Pydantic v2** e `pydantic-settings` |
| Templates | **Jinja2** (Markdown, HTML e texto) |
| E-mail | **Resend** (API HTTP) atrás da interface `EmailProvider` |
| Agendamento | **Windows Task Scheduler** + PowerShell (pronto para Cloud Run Jobs) |
| Qualidade | **pytest**, `respx`, **Ruff**, logs estruturados em JSON |

<a id="inicio-rapido"></a>

## 🚀 Início rápido

```powershell
python -m uv venv --python 3.12 .venv
python -m uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
Copy-Item .env.example .env   # preencha Supabase, Resend e destinatário
```

Aplique as migrations de [`migrations/`](migrations) no SQL Editor do Supabase e rode:

```powershell
.venv\Scripts\python -m src.main check   # valida configuração e conexões
.venv\Scripts\python -m src.main daily   # coleta → digest → e-mail
.\scripts\setup_scheduler.ps1            # agenda a execução diária
```

O passo a passo completo está em [`docs/setup.md`](docs/setup.md).

<a id="documentacao"></a>

## 📖 Documentação

| Documento | Conteúdo |
|---|---|
| [`docs/setup.md`](docs/setup.md) | Instalação, Supabase, migrations, Resend, primeira execução |
| [`docs/operations.md`](docs/operations.md) | Comandos, agendamento, logs, reprocessamento, reenvio, troubleshooting |
| [`docs/architecture.md`](docs/architecture.md) | Camadas, módulos, fluxo de dados, decisões técnicas, pontos de extensão |
| [`docs/database.md`](docs/database.md) | Modelo entidade-relacionamento, tabelas, índices e segurança |
| [`docs/future_ml.md`](docs/future_ml.md) | Roadmap de TF-IDF, avaliações, embeddings e recomendações |

<a id="roadmap"></a>

## 🗺️ Roadmap

- [x] **V1**: coleta, persistência, seleção determinística, digest, e-mail, histórico e feedback
- [ ] **V2**: ranking com TF-IDF e avaliações (Precision@K, Recall@K, NDCG@K)
- [ ] **V3**: embeddings, busca semântica e pgvector
- [ ] **V4**: recomendações personalizadas a partir do histórico e do feedback

<div align="center">
<sub>Metadados dos papers cortesia do <a href="https://arxiv.org">arXiv</a>.</sub>
</div>
