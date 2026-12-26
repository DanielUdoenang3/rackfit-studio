# RackFit Studio API

Backend for **RackFit Studio**, a clothing store where shoppers browse a 3D rack, compare sizes
on an avatar, and see garments on a photo of themselves.

This service powers the parts that need a server:

- **Photo try-on**: takes a shopper's photo and a garment, has [Clothsy AI](https://clothsyai.fabricvton.com)
  render the result, and serves it back safely.
- **Product catalogue**: products, colourways and garment pictures for the shop.
- **Admin dashboard API**: product management, try-on monitoring and Clothsy credits.

Built with **FastAPI**, **PostgreSQL**, optional **Redis**, and **Cloudinary**.

---

## Contents

- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [API overview](#api-overview)
- [How photo try-on works](#how-photo-try-on-works)
- [Caching](#caching)
- [Background worker](#background-worker)
- [Project structure](#project-structure)
- [Testing](#testing)
- [Deployment](#deployment)
- [Security and privacy](#security-and-privacy)
- [Troubleshooting](#troubleshooting)
- [Frontend guides](#frontend-guides)

---

## Architecture

```
                         ┌──────────────────────────── RackFit Studio API ───────────────────────────┐
Shop (Next.js) ─/api/v1─▶│  routers → controllers → services                                         │
  same-origin rewrite    │                                                                           │──▶ Clothsy AI
                         │  PostgreSQL ── main database: products, try-ons, credit history, admins   │    (try-on rendering)
Admin dashboard ────────▶│  Redis ─────── speed: limits, locks, caches  (falls back to PostgreSQL)    │
  JWT, CORS              │  Cloudinary ── garment pictures                                           │
                         │  Worker ────── finishes unwatched try-ons, sleeps when idle               │
                         └───────────────────────────────────────────────────────────────────────────┘
```

- **PostgreSQL is the source of truth.** Redis only makes things faster. If Redis is not
  configured, is down at startup, or fails while running, the same work moves to PostgreSQL
  automatically and returns to Redis when it recovers.
- The **shop** calls the API through a Next.js rewrite on its own address, so cookies stay
  `SameSite=Strict` and no CORS is needed. The **admin dashboard** calls the API directly.

## Tech stack

| Concern | Choice |
|---|---|
| Framework | FastAPI, Uvicorn, Python 3.13 |
| Database | PostgreSQL (SQLAlchemy 2, Alembic migrations), works with Neon |
| Cache | Redis (optional), PostgreSQL fallback |
| Images | Pillow (photo cleaning), Cloudinary (garment storage) |
| Try-on provider | Clothsy AI REST API (httpx) |
| Auth | JWT (python-jose) for admins, signed HttpOnly cookie for shoppers, bcrypt |
| Tests | pytest, pytest-asyncio, fakeredis, respx |

---

## Getting started

### Prerequisites

- Python 3.13+
- PostgreSQL 14+ (local, or a hosted database such as Neon)
- Redis 6+ (optional but recommended)
- A Clothsy AI API key and a Cloudinary account (optional for local development: see
  `PHOTO_PROVIDER=simulated`)

### 1. Install

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt          # or: uv sync
```

### 2. Configure

```bash
cp .env.example .env
```

Fill in at least `DATABASE_URL`, `SECRET_KEY` and `SESSION_SECRET`. Generate each secret with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

> Put comments in `.env` on their own line. `KEY=value  # comment` makes the comment part of the value.

### 3. Create the database tables

```bash
alembic upgrade head        # or: make migrate
```

### 4. Create the first admin

```bash
python -m app.scripts.create_admin --email you@example.com --first-name Ada --last-name Obi --super
```

The password is asked for on the terminal. Further admins are created from the dashboard.

### 5. Run

```bash
make run                    # uvicorn app.main:app --reload
```

- API docs (Swagger): <http://127.0.0.1:8000/docs>. Click **Authorize** and sign in with your
  admin email (as *username*) and password.
- Health: <http://127.0.0.1:8000/api/v1/health>

To work without a Clothsy key, set `PHOTO_PROVIDER=simulated`: try-ons finish after two seconds
with a clearly labelled test picture, and Clothsy is never called.

---

## Configuration

All settings are read from the environment (or `.env`) at startup. Restart after changing them.

| Variable | Default | Description |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` switches the shopper cookie to `__Host-rackfit` + `Secure` |
| `DATABASE_URL` | **required** | PostgreSQL URL (`postgres://` is accepted) |
| `REDIS_URL` | *(empty)* | Redis URL. Empty = use PostgreSQL for limits, locks and caches |
| `SECRET_KEY` | **required** | ≥ 32 chars. Signs admin JWTs |
| `SESSION_SECRET` | **required** | ≥ 32 chars. Signs the anonymous shopper cookie. Must differ from `SECRET_KEY` |
| `JWT_ALGORITHM` | `HS256` | |
| `ACCESS_TOKEN_EXPIRES_IN` | `3600` | Admin access token lifetime, seconds |
| `REFRESH_TOKEN_EXPIRES_IN` | `604800` | Admin refresh token lifetime, seconds |
| `PUBLIC_ORIGINS` | `http://localhost:3000,http://localhost:3210` | Shop addresses allowed to start/clear try-ons. Others get `403` |
| `CORS_ORIGINS` | same as above | Browser apps that call the API directly (the admin dashboard) |
| `TRUST_FORWARDED_FOR` | `true` | Read the visitor's address from `X-Forwarded-For`. Only when a trusted proxy sets it |
| `PHOTO_PROVIDER` | `clothsy` | `clothsy` or `simulated` |
| `CLOTHSY_API_KEY` | *(empty)* | Without it, photo try-on reports mode `off` |
| `CLOTHSY_BASE_URL` | `https://api.clothsyai.fabricvton.com/api/v1` | |
| `CLOTHSY_POLLS_PER_MINUTE` | `50` | Status-check budget for the whole Clothsy account |
| `TRYON_SESSION_DAILY_LIMIT` | `6` | Try-ons per browser per day (UTC) |
| `TRYON_CLIENT_DAILY_LIMIT` | `20` | Try-ons per network address per day |
| `TRYON_GLOBAL_DAILY_LIMIT` | `35` | Try-ons for the whole site per day. Protects credits |
| `TRYON_GLOBAL_MINUTE_LIMIT` | `8` | Starts per minute for the whole site. Keep below Clothsy's 12 |
| `RUN_WORKER` | `true` | Run the background worker inside the API process |
| `CLOUDINARY_URL` | *(empty)* | `cloudinary://<api_key>:<api_secret>@<cloud_name>`. Needed for garment uploads |
| `CLOUDINARY_FOLDER` | `rackfit/garments` | Folder for garment pictures |

---

## API overview

All routes are under `/api/v1`. Every JSON reply uses the same envelope:

```json
{ "status": "success", "status_code": 200, "message": "...", "data": { } }
{ "status": "failure", "status_code": 429, "message": "...", "data": { "code": "RATE_LIMITED", "retryable": true } }
```

### Shop

| Method | Path | Description |
|---|---|---|
| `GET` | `/products` | Active products with colourways (cached, ETag) |
| `GET` | `/products/{id}` | One product (cached, ETag) |
| `GET` | `/photo-status` | Try-on mode (`live` / `simulated` / `off`) and tries left today |
| `POST` | `/try-ons` | Start a try-on (multipart: photo, variant, consent, idempotency key) |
| `GET` | `/try-ons/{id}` | Poll a try-on |
| `GET` | `/try-ons/{id}/image` | The finished picture (image bytes) |
| `DELETE` | `/session-media` | Forget every try-on of this browser |
| `GET` | `/health` | Uptime check (database and cache) |

### Admin (Bearer token)

| Method | Path | Description |
|---|---|---|
| `POST` | `/admin/auth/login` | Sign in (JSON) |
| `POST` | `/admin/auth/refresh` | New tokens from a refresh token |
| `GET` `PATCH` | `/admin/auth/profile` | Own profile |
| `POST` | `/admin/auth/change-password` | Change own password |
| `GET` `POST` | `/admin/auth/admins` | List / create admins (super admin) |
| `POST` | `/admin/auth/admins/{id}/activate` · `/deactivate` | Enable / disable an admin (super admin) |
| `GET` `POST` | `/admin/products` | List / create products |
| `GET` `PATCH` `DELETE` | `/admin/products/{id}` | Read / update / delete a product |
| `POST` | `/admin/products/{id}/colourways` | Add a colourway |
| `PATCH` `DELETE` | `/admin/products/{id}/colourways/{colourway}` | Update / delete a colourway |
| `POST` `DELETE` | `/admin/products/{id}/colourways/{colourway}/garment-image` | Upload / remove the garment picture |
| `GET` | `/admin/try-ons` | Try-on list with filters |
| `GET` | `/admin/try-ons/stats` | Daily statistics, credits, speed |
| `GET` | `/admin/clothsy/account` | Clothsy credits left |

Full request and response details: [frontend guides](#frontend-guides) and `/docs`.

---

## How photo try-on works

1. The shop sends the photo, the `variant_id` (`product.colour`), consent and a random
   idempotency key to `POST /try-ons`.
2. The API checks the request, **redraws the photo** as a clean JPEG (removing location and
   hidden data), claims the idempotency key, and counts the try against the limits.
3. It uploads the photo and the garment picture to Clothsy, starts the job, and answers at once
   with a `pending` job.
4. The browser polls every 2.5 s; the background worker also moves jobs along. Each job asks
   Clothsy at most every 2 seconds (less often when many jobs run).
5. When ready, the browser loads the picture from this API, which streams it from Clothsy unchanged.

Guarantees, each covered by tests:

| Rule | What it means |
|---|---|
| One key, one job | Repeating a request (double-click, retry) never creates a second job or spends a second credit |
| Photos are never stored | The photo lives in memory for one request; never on disk, in a database or in logs |
| Jobs belong to one browser | Another session gets `404`, exactly as if the job did not exist |
| Origin check | `POST` / `DELETE` from anywhere but `PUBLIC_ORIGINS` get `403` |
| Count first, then check | Two requests cannot both take the last try |
| Fair refunds | A try is given back only when nothing was spent (Clothsy refused or failed) |
| Clothsy-only links | Result pictures are fetched only from Clothsy's own domain, without redirects |
| Private details stay private | Clothsy's key, job ids, links and error text never reach the browser |
| Honest labels | Simulated results say so; only real Clothsy results report `live` |

---

## Caching

Every cache read and write goes through one layer (`app/utils/cache.py`):

- **Redis when available, PostgreSQL otherwise.** If Redis fails while running, the API switches
  to PostgreSQL at once and tries Redis again every 30 seconds. A Redis outage never takes the
  site down.
- **Cache-aside with stampede protection.** When a value expires, one request rebuilds it while
  the others wait briefly, so a burst of traffic causes one database query, not hundreds.
- **"Not found" is cached too**, so requests for unknown ids cannot hammer the database.
- **Instant invalidation.** Every admin change clears the affected caches.

| What | Where | Lifetime | Cleared by |
|---|---|---|---|
| Product list | `GET /products` | 5 min | Any product, colourway or picture change |
| Single product | `GET /products/{id}` | 5 min (404s: 1 min) | Changes to that product, or creating it |
| Try-on variant lookup | `POST /try-ons` | 5 min | Changes to that product |
| Garment upload id at Clothsy | `POST /try-ons` | 19 h | A new garment picture; Clothsy rejecting the id |
| Running-job count | `GET /try-ons/{id}` | 5 s | Expires |
| Admin statistics | `GET /admin/try-ons/stats` | 60 s per `days` | Expires (`today` is always live) |
| Clothsy balance | `GET /admin/clothsy/account` | 30 s | Expires |
| Browser / CDN | product replies | `max-age=60`, `stale-while-revalidate=300`, `ETag` → `304` | Content change |

Personal data is never cached publicly: try-on, photo-status and session-media replies are
always `Cache-Control: no-store`.

---

## Background worker

Runs inside the API process (`RUN_WORKER=true`):

- **Finishes try-ons nobody is watching**: collects results, gives back failed tries, and marks
  jobs `TIMED_OUT` after 4 minutes, even if the shopper closed the tab.
- **Sleeps when idle**: with no try-on running it sends **no database queries**, so a serverless
  database (Neon) can scale to zero. Starting a try-on wakes it.
- **Housekeeping** after each busy spell: sweeps expired cache rows (PostgreSQL cache) and
  anonymises try-ons older than 23 hours.

Several API processes can run it at once: a per-job lock stops them from asking Clothsy twice.

---

## Project structure

```
app/
├── main.py                     App, middleware, error envelope, router registration, lifespan
├── api/
│   ├── router/                 APIRouter + add_api_route (paths, docs)
│   │   └── admin/
│   └── controller/             Thin controllers: read the request, call a service
│       └── admin/
├── services/
│   ├── __init__.py             Shared dependencies: admin auth, shopper session, origin check
│   ├── try_on.py               The life of a try-on (the ten rules live here)
│   ├── quota.py                Daily and per-minute limits
│   ├── photo.py                Photo and garment picture cleaning
│   ├── product.py              Public catalogue + variant lookup (cached)
│   ├── session.py              Signed anonymous sessions
│   ├── worker.py · wakeup.py   Background worker
│   ├── health.py
│   ├── providers/              Clothsy client, simulated provider
│   └── admin/                  Admin auth, products, try-on statistics
├── models/                     SQLAlchemy models
├── schema/                     Pydantic request schemas
├── utils/                      Settings, database, cache, failures, Cloudinary, tokens, middleware
├── scripts/create_admin.py
└── docs/                       Frontend integration guides
alembic/                        Migrations
tests/                          pytest suite
```

Adding an endpoint follows the same pattern: a service function in `services/`, a thin
controller in `api/controller/`, a route in `api/router/`, and `app.include_router(...)` in
`main.py`.

---

## Testing

The suite needs a throwaway PostgreSQL database (it is wiped). Redis, Clothsy and Cloudinary
are mocked, so no real calls are made and no credits are used.

```bash
pip install -r requirements-dev.txt
createdb rackfit_test
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/rackfit_test pytest
```

Every test that touches limits, locks or caches runs twice: once on Redis and once on the
PostgreSQL fallback. The suite covers the integration guide's required cases: concurrent
identical requests, refunds, clearing mid-upload, cross-session access, photo location removal,
bad files, look-alike Clothsy domains, tampered cookies, the worker, and caching under a Redis
outage.

---

## Deployment

1. Set the environment variables (see [Configuration](#configuration)) with
   `ENVIRONMENT=production`, real secrets, and your shop's address in `PUBLIC_ORIGINS`.
2. Run migrations on each release: `alembic upgrade head` (`make prod` does this, then starts the server).
3. Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT` (or the provided `Dockerfile`).
4. Build the shop with `RACKFIT_API_ORIGIN` pointing at this service (see the Next.js guide).

Recommendations:

- **Keep the service private.** Only the Next.js server and the admin dashboard should reach it.
  The platform or load balancer in front must *replace* `X-Forwarded-For`, not append to it.
- **Same region as the database.** Each query across regions adds tens of milliseconds.
- **Neon:** use the pooled connection string. The worker sleeps when idle so compute can scale to
  zero. Point uptime monitors at `GET /` (no database), or check `/api/v1/health` at most every
  30 minutes, or Neon will never sleep.
- **Redis** removes almost all database reads on hot paths; any managed Redis works.
- Every proxy between the browser and this API must accept ~4.3 MB bodies and wait ≥ 60 s.

---

## Security and privacy

- Shopper photos are processed in memory only and never stored or logged.
- Shopper sessions are random, signed, HttpOnly, `SameSite=Strict` cookies that say nothing about the person.
- Network addresses are only used as one-way fingerprints for limits, never stored.
- Admin passwords are hashed with bcrypt; a wrong email and a wrong password get the same answer.
- Secrets come from the environment only. Never commit `.env`, and never prefix a secret with `NEXT_PUBLIC_`.
- Uploads are size-limited before parsing and decoded by Pillow (never trusted by file name).

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| App exits with `SESSION_SECRET must be set...` | Add `SESSION_SECRET` / `SECRET_KEY` (≥ 32 chars) to `.env` |
| `... looks like a comment` at startup | A `# comment` is on the same line as a value in `.env` |
| Shoppers get `403 FORBIDDEN` | The shop's address is missing from `PUBLIC_ORIGINS` (exact scheme and host, no trailing `/`) |
| Admin dashboard shows CORS errors | Its address is missing from `CORS_ORIGINS` |
| Every poll answers `401 SESSION_REQUIRED` in production | The site is not on HTTPS, so the `Secure` cookie is dropped |
| `photo-status` says `off` | `CLOTHSY_API_KEY` is empty while `PHOTO_PROVIDER=clothsy` |
| Garment upload answers `503` | `CLOUDINARY_URL` is not set |
| Health shows `"cache": "postgres (redis unavailable)"` | Redis is down or `REDIS_URL` is wrong; the site keeps working on PostgreSQL |
| Neon compute never sleeps | An uptime monitor is calling `/api/v1/health` too often |

---

## Frontend guides

- [`app/docs/TRY_ON_API_NEXTJS_GUIDE.md`](app/docs/TRY_ON_API_NEXTJS_GUIDE.md): shop frontend:
  setup, products, photo try-on, errors, React hook, scenarios, go-live checklist
- [`app/docs/ADMIN_API_GUIDE.md`](app/docs/ADMIN_API_GUIDE.md): admin dashboard: auth,
  products, garment pictures, statistics, scenarios
