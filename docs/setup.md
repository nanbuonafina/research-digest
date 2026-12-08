# Configuração (setup)

Tempo estimado: 20–30 minutos. Tudo usa planos gratuitos.

## 0. Pré-requisitos

- Windows 10/11 com PowerShell 5.1+ (já incluído).
- Git.
- Python **3.12** (3.13 também é suportado). A forma mais simples é via
  [uv](https://docs.astral.sh/uv/), que instala o Python certo sem afetar o do sistema:

```powershell
python -m pip install --user uv
```

## 1. Instalar o projeto

```powershell
git clone https://github.com/nanbuonafina/research-digest.git
```

```powershell
cd research-digest
```

```powershell
python -m uv venv --python 3.12 .venv
```

```powershell
python -m uv pip install --python .venv\Scripts\python.exe -r requirements-dev.txt
```

(Sem uv: `py -3.12 -m venv .venv` e `.venv\Scripts\python -m pip install -r requirements-dev.txt`.)

Crie o arquivo de configuração a partir do modelo:

```powershell
Copy-Item .env.example .env
```

## 2. Criar o projeto Supabase

1. Acesse <https://supabase.com/dashboard> e crie uma conta (plano **Free**).
2. **New project** → escolha nome (ex.: `research-digest`), senha do banco
   (guarde-a no seu gerenciador de senhas) e região próxima (ex.: `South America (São Paulo)`).
3. Quando o projeto estiver pronto: **Project Settings → API Keys**.
4. Copie para o `.env`:
   - `SUPABASE_URL` = *Project URL* (ex.: `https://abcd1234.supabase.co`)
   - `SUPABASE_SECRET_KEY` = **secret key** (`sb_secret_...`). É o equivalente,
     no novo sistema de chaves do Supabase, da antiga chave `service_role`.
     Projetos antigos podem usar `SUPABASE_SERVICE_ROLE_KEY` com a chave
     *service_role* (JWT `eyJ...`, aba **Legacy API Keys**).
   - A *publishable key* não é usada pela aplicação.

> ⚠️ A service_role/secret key ignora RLS e dá acesso total ao banco.
> Ela fica **somente** no `.env` local (que está no `.gitignore`). Nunca a
> coloque em código, issues, prints ou no navegador.

Limites do plano Free relevantes: 500 MB de banco e pausa do projeto após
~1 semana sem atividade (a execução diária mantém o projeto ativo). Veja a
estimativa de volume em [`operations.md`](operations.md#volume-e-limites).

## 3. Aplicar as migrations

**Opção A — SQL Editor (recomendada):**

1. No painel do Supabase: **SQL Editor → New query**.
2. Cole o conteúdo de [`migrations/001_initial_schema.sql`](../migrations/001_initial_schema.sql) e clique em **Run**.
   Repita com [`migrations/002_service_role_grants.sql`](../migrations/002_service_role_grants.sql)
   (concede à chave do backend os privilégios nas tabelas; sem ela a aplicação
   recebe `permission denied (42501)`).
3. Confira em **Table Editor** as tabelas `papers`, `collection_runs`,
   `digest_history`, `digest_papers`, `digest_deliveries`, `paper_feedback`,
   `interest_profiles`, `schema_migrations`.

**Opção B — psql**, com a *connection string* de **Project Settings → Database**:

```powershell
psql "postgresql://postgres.<ref>:<senha>@aws-0-<região>.pooler.supabase.com:5432/postgres" -f migrations/001_initial_schema.sql
```

(e o mesmo para `002_service_role_grants.sql`)

O script é idempotente (pode ser executado de novo sem erro). Migrations
futuras seguirão a numeração `002_...sql`, aplicadas em ordem.

## 4. Configurar o provedor de e-mail (Resend)

1. Crie uma conta em <https://resend.com> (plano **Free**: 3.000 e-mails/mês,
   100/dia — o digest usa 1 por dia).
2. **API Keys → Create API Key** com permissão *Sending access*. Copie para
   `RESEND_API_KEY` no `.env` (começa com `re_`).
3. Remetente (`EMAIL_FROM`):
   - **Para testar rapidamente:** `Research Digest <onboarding@resend.dev>`.
     Com esse remetente o Resend só entrega para o **e-mail da sua própria
     conta Resend**, então use esse endereço em `EMAIL_TO`.
   - **Para uso contínuo/qualquer destinatário:** em **Domains → Add Domain**,
     cadastre um domínio seu, adicione os registros DNS (SPF/DKIM) indicados e
     aguarde a verificação. Depois use, por exemplo,
     `Research Digest <digest@seudominio.com>`.
4. `EMAIL_TO` = endereço que recebe o digest (vários separados por vírgula).

## 5. Revisar as demais configurações

No `.env` (todas têm padrão razoável; veja os comentários em `.env.example`):

| Variável | Para que serve |
|---|---|
| `ARXIV_CATEGORIES` | Categorias coletadas. |
| `ARXIV_KEYWORDS` | Palavras-chave aplicadas **na consulta** ao arXiv (vazio = tudo das categorias). Reduz volume. |
| `ARXIV_LOOKBACK_DAYS` | Janela da primeira coleta. |
| `ARXIV_OVERLAP_HOURS` | Sobreposição com a última coleta bem-sucedida (padrão 96 h, cobre o atraso de anúncio do arXiv). |
| `SELECTION_KEYWORDS` / `SELECTION_KEYWORD_MODE` | Palavras-chave do motor de seleção; `boost` só reordena, `all` exige ao menos uma. |
| `SELECTION_CATEGORIES` | Categorias elegíveis para o digest (vazio = as da coleta). |
| `DIGEST_MAX_PAPERS`, `DIGEST_LOOKBACK_DAYS`, `DIGEST_SEND_EMPTY` | Tamanho, janela de elegibilidade e envio de digest vazio. |
| `SCHEDULER_TIME`, `APP_TIMEZONE` | Horário diário (fuso `America/Recife`). |
| `LOG_LEVEL`, `LOG_DIR` | Logs. |

## 6. Validar conexões

```powershell
.venv\Scripts\python -m src.main check
```

Saída esperada:

```
Configuration: OK
Supabase: reachable, migrations applied
E-mail: configured
arXiv API: reachable (... results in cs.AI)
```

(O `check` valida a configuração do e-mail, mas não envia nada.)

## 7. Primeira coleta

Opcional — testar sem gravar nada:

```powershell
.venv\Scripts\python -m src.main collect --dry-run
```

Coleta real (incremental: últimos `ARXIV_LOOKBACK_DAYS` dias):

```powershell
.venv\Scripts\python -m src.main collect
```

Carga histórica (ex.: últimos 14 dias — leva alguns minutos pelo rate limit):

```powershell
.venv\Scripts\python -m src.main collect --days 14
```

## 8. Primeiro digest e envio de teste

```powershell
.venv\Scripts\python -m src.main generate-digest
```

```powershell
.venv\Scripts\python -m src.main send-digest
```

O Markdown fica em `data/digests/AAAA-MM-DD.md` (e uma cópia `.html`).
Confira o status geral:

```powershell
.venv\Scripts\python -m src.main status
```

## 9. Sincronizar o perfil de interesses

```powershell
.venv\Scripts\python -m src.main profile-sync
```

(O `daily` faz isso automaticamente; uma nova versão só é criada quando o
arquivo muda.)

## 10. Agendar a execução diária

Veja [`operations.md`](operations.md#agendamento-windows-task-scheduler).

## 11. Testes de integração (opcional)

Com `.env` configurado e a migration aplicada:

```powershell
$env:RUN_INTEGRATION = "1"; .venv\Scripts\python -m pytest tests/integration -v
```

Para incluir o envio real de um e-mail de teste, defina também
`$env:RUN_EMAIL_TEST = "1"`. Para testar o bloqueio de leitura pública (RLS),
defina `$env:SUPABASE_ANON_KEY` com a chave *anon/publishable*.
