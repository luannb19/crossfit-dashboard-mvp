# InsightFlow

Monorepo do projeto InsightFlow.

## Dashboard Streamlit (CrossFit)

Dois apps Streamlit no mesmo repo:

1. **Box individual (com aquisição):** `crossfit_dashboard.py`
2. **Comparativo de franquias (sem aquisição):** `franchise_dashboard.py`

### Rodar localmente

```bash
pip install -r requirements.txt
streamlit run crossfit_dashboard.py
# ou
streamlit run franchise_dashboard.py
```

### Dados multi-box (franquias)

Os Parquets versionados ficam em `data/boxes/`.

Para carregar as 14 boxes a partir da pasta local `~/Downloads/SFRC`:

```bash
python scripts/ingest_sfrc_boxes.py --source ~/Downloads/SFRC
```

Se a pasta SFRC não estiver disponível nesta máquina, dá para gerar um seed de demonstração a partir dos CSVs já existentes:

```bash
python scripts/seed_boxes_from_local_csv.py
```

Depois do ingest/seed:

```bash
git add data/boxes
git commit -m "update franchise box data"
git push
```

### Deploy Streamlit Cloud

Crie **dois apps** no [share.streamlit.io](https://share.streamlit.io) apontando para o mesmo repo `luannb19/crossfit-dashboard-mvp`.

| App | Branch | Main file path |
|---|---|---|
| Dashboard box | `main` | `crossfit_dashboard.py` |
| Comparativo franquias | `main` (após merge do PR) ou `cursor/franchise-comparison-dash-6659` | `franchise_dashboard.py` |

Passos para o comparativo de franquias:

1. Abra [share.streamlit.io](https://share.streamlit.io) e faça login com GitHub
2. **Create app** → **Yup, I have an app**
3. Repository: `luannb19/crossfit-dashboard-mvp`
4. Branch: `cursor/franchise-comparison-dash-6659` (ou `main` depois do merge)
5. Main file path: `franchise_dashboard.py`
6. App URL (opcional): `sfrc-franquias` (ou similar)
7. Advanced settings (opcional) — Secrets:

```toml
password = "superforce123"
```

8. Deploy

Requirements: `requirements.txt` (inclui `pyarrow`, `lxml`, `html5lib`).
Config compartilhada: `.streamlit/config.toml`.

## 📦 Estrutura

insightflow/
├─ apps/
│  └─ gestor-dashboard/      # Frontend do gestor (Vite + React + Tailwind)
├─ backend/                  # API (Express + Prisma + Swagger)
├─ .gitignore
└─ README.md

---

## ✅ Pré-requisitos

- Node 20+
- Docker + Docker Compose
- (Opcional) pnpm (`npm i -g pnpm`)

---

## 🚀 Subindo o ambiente local

### 1) Banco de dados (Docker)

`docker-compose.yml` na raiz:

```yaml
version: "3.9"
services:
  db:
    image: postgres:15
    container_name: insightflow-db
    restart: unless-stopped
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: insightflow
    ports:
      - "5432:5432"
    volumes:
      - dbdata:/var/lib/postgresql/data
volumes:
  dbdata:

---
```

### 2) Backend (API)

Crie `backend/.env` baseado em:

```env
DATABASE_URL="postgresql://postgres:postgres@localhost:5432/insightflow?schema=public"
JWT_SECRET="dev_secret_change_me"
PORT=4000
NODE_ENV=development

cd backend
npm install
npx prisma migrate dev
npm run seed   # se existir script de seed
npm run dev    # http://localhost:4000
```
Health Check
curl -s http://localhost:4000/health


## Front End
VITE_API_URL=http://localhost:4000
VITE_GESTOR_TOKEN= # opcional em dev



## rode
cd apps/gestor-dashboard
npm install
npm run dev    # http://localhost:5173


## Autenticação Gestor
curl -s -X POST http://localhost:4000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"gestor@insightflow.com","password":"123456"}'

Usar o token retornado como Bearer
export TOKEN='SEU_TOKEN_AQUI'
curl -s "http://localhost:4000/analytics/assiduidade-top?limit=10" \
  -H "Authorization: Bearer $TOKEN" | jq
 


## Scripts uteis

.PHONY: dev db-up db-down seed

dev:
	@cd backend && npm run dev & \
	cd apps/gestor-dashboard && npm run dev

db-up:
	docker compose up -d

db-down:
	docker compose down -v

seed:
	cd backend && npx prisma migrate dev && npm run seed


## Convenções

Branches: main (estável), feature/*, fix/*
Commits: Conventional Commits (feat: ..., fix: ..., chore: ...)
PRs: sempre via Pull Request
Env: nunca comitar .env (use .env.example)

##🗺️ Roadmap curto

Filtros globais (DateRangePicker) no dashboard
Snapshot de KPIs (alunos ativos, ocupação média, churn)
App do Aluno (login, agenda, presenças)
Site público (landing + leads)
/auth/refresh + cookies httpOnly (backend)

## Backend (Node/Express/TypeScript)

### Rodando local
```bash
cd backend
cp .env.example .env   # ajuste JWT_SECRET e DATABASE_URL se quiser
npm install
npm run dev
# http://localhost:4000

Scripts úteis
npm run typecheck — Checagem TS
npm run lint — ESLint (flat config)
npm test — Vitest
npm run build — build TypeScript
Endpoints de saúde
GET /health → { ok: true }
GET /health/db → { ok: true, db: { available: true|false } }
GET /health/secure
401 sem token
200 com Authorization: Bearer <jwt> (assinado com JWT_SECRET)
CI
GitHub Actions sobe Postgres no job do backend
prisma generate + migrate deploy (quando schema provider = postgresql)
Vitest roda no backend


