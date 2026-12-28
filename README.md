# RackFit Studio API

Backend for **RackFit Studio**, a clothing store where shoppers browse a 3D rack, compare sizes
on an avatar, and see garments on a photo of themselves.

This service powers the parts that need a server:

- **Customer accounts**: email codes, sign-in, profile, saved measurements and saved pieces.
- **Shop**: stock per colour and size, cart, checkout with Paystack, orders and order emails.
- **Community lookbook**: shoppers design tees, publish them, like, report and try them on.
- **Photo try-on**: takes a shopper's photo and a garment, has [Clothsy AI](https://clothsyai.fabricvton.com)
  render the result, and serves it back safely.
- **Product catalogue**: products in the shop's own catalogue contract (sizes, garment
  measurements, fit ease bands, 3D asset info, rights), colourways and pictures, managed by admins.
- **Admin dashboard API**: products, stock, orders, customers, designs, settings, try-on monitoring.

Built with **FastAPI**, **PostgreSQL**, optional **Redis**, **Cloudinary**, **Paystack** and **Resend**.

---

## Contents

- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [API overview](#api-overview)
- [Products](#products)
- [How checkout works](#how-checkout-works)
- [How photo try-on works](#how-photo-try-on-works)
- [Caching](#caching)
- [Background workers](#background-workers)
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
                         │  PostgreSQL ── main database: products, customers, orders, designs        │──▶ Paystack
Admin dashboard ────────▶│  Redis ─────── speed: limits, locks, caches  (falls back to PostgreSQL)    │──▶ Resend (email)
  JWT, CORS              │  Cloudinary ── garment pictures and shoppers' designs                     │
                         │  Workers ───── unwatched try-ons, unpaid orders; asleep when idle         │
Paystack ──webhook──────▶│                                                                           │
                         └───────────────────────────────────────────────────────────────────────────┘
```

- **PostgreSQL is the source of truth.** Redis only makes things faster. If Redis is not
  configured, is down at startup, or fails while running, the same work moves to PostgreSQL
  automatically and returns to Redis when it recovers.
- The **shop** calls the API through a Next.js rewrite on its own address, so sign-in
  cookies belong to the shop and no CORS is needed. The **admin dashboard** calls the API directly.

## Tech stack

| Concern | Choice |
|---|---|
| Framework | FastAPI, Uvicorn, Python 3.13 |
| Database | PostgreSQL (SQLAlchemy 2, Alembic migrations), works with Neon |
| Cache | Redis (optional), PostgreSQL fallback |
| Images | Pillow (cleaning every upload), Cloudinary (storage) |
| Payments | Paystack (httpx), webhook + verify |
| Email | Resend, Jinja2 templates |
| Try-on provider | Clothsy AI REST API (httpx) |
| Auth | JWT (python-jose): Bearer for admins, HttpOnly cookies or Bearer for customers; bcrypt |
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

### 4. Load the catalogue (optional)

If the shop already has products, import them (and their garment pictures) in one step:

```bash
python -m app.scripts.import_catalogue catalogue.json --garments ./garments
```

See [Products](#products) for the file format.

### 5. Create the first admin

```bash
python -m app.scripts.create_admin --email you@example.com --first-name Ada --last-name Obi --super
```

The password is asked for on the terminal. Further admins are created from the dashboard.

### 6. Open the shop

Checkout stays closed until an admin sets the delivery fee, products are priced in `NGN`, and stock
is entered. See "Opening the shop for the first time" in the [admin guide](app/docs/ADMIN_API_GUIDE.md).

### 7. Run

```bash
make run                    # uvicorn app.main:app --reload
```

- API docs (Swagger): <http://127.0.0.1:8000/docs>. Click **Authorize** and sign in with your
  admin email (as *username*) and password.
- Health: <http://127.0.0.1:8000/api/v1/health>

To work without a Clothsy key, set `PHOTO_PROVIDER=simulated`: try-ons finish after two seconds
with a clearly labelled test picture, and Clothsy is never called. Without `RESEND_API_KEY`, no email
is sent and, in development only, codes are written to the log so sign-up can still be tested.

---

## Configuration

All settings are read from the environment (or `.env`) at startup. Restart after changing them.

| Variable | Default | Description |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` makes the sign-in cookies `Secure` and never logs email codes |
| `DATABASE_URL` | **required** | PostgreSQL URL (`postgres://` is accepted) |
| `REDIS_URL` | *(empty)* | Redis URL. Empty = use PostgreSQL for limits, locks and caches |
| `SECRET_KEY` | **required** | ≥ 32 chars. Signs admin and customer tokens |
| `SESSION_SECRET` | **required** | ≥ 32 chars. Protects emailed codes and address fingerprints. Must differ from `SECRET_KEY` |
| `JWT_ALGORITHM` | `HS256` | |
| `ACCESS_TOKEN_EXPIRES_IN` | `3600` | Access token lifetime, seconds |
| `REFRESH_TOKEN_EXPIRES_IN` | `604800` | Refresh token lifetime, seconds |
| `PUBLIC_ORIGINS` | `http://localhost:3000,http://localhost:3210` | Shop addresses allowed to make changes with a customer's cookie. Others get `403` |
| `CORS_ORIGINS` | same as above | Browser apps that call the API directly (the admin dashboard) |
| `TRUST_FORWARDED_FOR` | `true` | Read the visitor's address from `X-Forwarded-For`. Only when a trusted proxy sets it |
| `PHOTO_PROVIDER` | `clothsy` | `clothsy` or `simulated` |
| `CLOTHSY_API_KEY` | *(empty)* | Without it, photo try-on reports mode `off` |
| `CLOTHSY_BASE_URL` | `https://api.clothsyai.fabricvton.com/api/v1` | |
| `CLOTHSY_POLLS_PER_MINUTE` | `50` | Status-check budget for the whole Clothsy account |
| `TRYON_SESSION_DAILY_LIMIT` | `6` | Try-ons per customer per day (UTC) |
| `TRYON_CLIENT_DAILY_LIMIT` | `20` | Try-ons per network address per day |
| `TRYON_GLOBAL_DAILY_LIMIT` | `35` | Try-ons for the whole site per day. Protects credits |
| `TRYON_GLOBAL_MINUTE_LIMIT` | `8` | Starts per minute for the whole site. Keep below Clothsy's 12 |
| `RUN_WORKER` | `true` | Run the background worker inside the API process |
| `CLOUDINARY_URL` | *(empty)* | `cloudinary://<api_key>:<api_secret>@<cloud_name>`. Needed for garment uploads |
| `CLOUDINARY_FOLDER` | `rackfit/garments` | Folder for garment pictures. Designs go to `rackfit/designs` |
| `PAYSTACK_SECRET_KEY` | *(empty)* | `sk_test_...` or `sk_live_...`. Without it checkout answers `503` |
| `PAYSTACK_CALLBACK_URL` | `FRONTEND_URL/payment/verify` | Where Paystack returns the shopper |
| `ORDER_HOLD_MINUTES` | `60` | How long an unpaid order keeps its stock |
| `RESEND_API_KEY` | *(empty)* | Without it no email is sent |
| `RESEND_EMAIL` | *(empty)* | The sender, on a domain verified in Resend |
| `FRONTEND_URL` | `http://localhost:3000` | The shop's address, for links in emails |

The delivery fee is **not** here: admins set it in the dashboard (`PATCH /admin/settings`).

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
| `GET` | `/products?category=` | Active products in the catalogue shape (cached, ETag) |
| `GET` | `/products/{id}` | One product (cached, ETag) |
| `POST` | `/auth/register` · `/verify-email` · `/resend-otp` | Create an account and confirm the email |
| `POST` | `/auth/login` · `/refresh` · `/logout` | Sign in, renew, sign out |
| `POST` | `/auth/forgot-password` · `/verify-reset-otp` · `/reset-password` · `/change-password` | Passwords |
| `GET` `PATCH` | `/me` | Own details |
| `GET` `PUT` `DELETE` | `/me/measurements` | Saved body measurements |
| `GET` `POST` `DELETE` | `/me/saved` (+ `/sync`, `/{product}/{colour}`) | Saved pieces |
| `GET` `DELETE` | `/cart` | The cart, with live prices and stock |
| `POST` `PATCH` `DELETE` | `/cart/items` · `/cart/items/{id}` | Change the cart |
| `POST` `GET` | `/orders` · `/orders/{id}` | Check out, own orders |
| `POST` | `/orders/{id}/pay` · `/cancel` | Pay later, cancel while unpaid |
| `POST` | `/payments/verify` | Check a payment after Paystack returns |
| `POST` | `/webhooks/paystack` | Paystack only (signed) |
| `GET` `POST` `PATCH` `DELETE` | `/designs` · `/designs/{id}` (+ `/publish`, `/unpublish`) | Own designs |
| `GET` | `/lookbook` · `/lookbook/{id}` | Published designs, open to everyone |
| `PUT` `DELETE` `POST` | `/lookbook/{id}/like` · `/report` | Like, report |
| `GET` | `/photo-status` | Try-on mode (`live` / `simulated` / `off`) and tries left today |
| `POST` | `/try-ons` | Start a try-on (multipart: photo, variant, consent, idempotency key) |
| `GET` | `/try-ons/{id}` | Poll a try-on |
| `GET` | `/try-ons/{id}/image` | The finished picture (image bytes) |
| `DELETE` | `/session-media` | Remove own try-ons |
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
| `POST` | `/admin/products/import` | Create or replace many products at once |
| `GET` `PATCH` `DELETE` | `/admin/products/{id}` | Read / update / delete a product |
| `POST` | `/admin/products/{id}/colourways` | Add a colourway |
| `PATCH` `DELETE` | `/admin/products/{id}/colourways/{colourway}` | Update / delete a colourway |
| `POST` `DELETE` | `/admin/products/{id}/colourways/{colourway}/garment-image` | Upload / remove the garment picture (photo try-on) |
| `POST` `DELETE` | `/admin/products/{id}/colourways/{colourway}/picture` | Upload / remove a colour picture (shop display) |
| `GET` `PATCH` | `/admin/settings` | Delivery fee, design approval, what is connected |
| `GET` `PUT` `POST` | `/admin/products/{id}/stock` (+ `/adjust`) · `/admin/stock/low` | Stock |
| `GET` | `/brands/{id}` | A brand and its size charts |
| `GET` `POST` `PATCH` `PUT` `DELETE` | `/admin/brands` (+ `/{id}`, `/{id}/sizes`) | Brands and size charts |
| `GET` `PATCH` | `/admin/orders` · `/admin/orders/{id}` | Orders and their status |
| `POST` | `/admin/orders/{id}/refund` | Record a refund made by hand |
| `GET` | `/admin/customers` | Customers |
| `GET` `POST` | `/admin/designs` · `/admin/designs/{id}/review` | Reported and published designs |
| `GET` | `/admin/try-ons` | Try-on list with filters |
| `GET` | `/admin/try-ons/stats` | Daily statistics, credits, speed |
| `GET` | `/admin/clothsy/account` | Clothsy credits left |

Full request and response details: [frontend guides](#frontend-guides) and `/docs`.

---

## Products

Products are stored and served in **exactly the shape of the shop's catalogue contract**,
`productSchema` in the frontend's `src/domain/catalog/schema.ts`. The shop can parse API replies with
its own schema, and every component keeps working unchanged. `app/schema/product.py` is the server's
copy of that contract, with every one of its rules (unique ids, default/compare/fitted sizes that
exist, `fit` needing a critical ease band, no `photo` mode for shoes and accessories, measurement
ranges, lowercase hex colours). **Keep the two in step** when the contract changes.

| Part | Storage |
|---|---|
| Product fields (name, category, summary, material, stretch, price, flags, modes) | Columns |
| Sizes with garment measurements, ease bands, asset, rights | JSONB, validated on every write |
| Colourways | Rows (each owns pictures and is used by photo try-on) |
| Garment pictures (Clothsy) and colour pictures (shop) | Cloudinary |

Rules worth knowing:

- A colour's `photo` is **computed**: `true` exactly when it has a garment picture.
- Optional fields are left out of replies, never `null` (zod's `.optional()` refuses `null`).
- Hidden products (`isActive: false`) are never served to the shop.
- 3D files (GLB) still ship with the frontend; `asset.kind`, `asset.version` and `fittedSizeIds`
  tell the renderer which to load.

**Import file format.** `catalogue.json` is a list of products in the catalogue shape (or
`{"products": [...]}`). Garment pictures go in a folder, one per colour, named
`<product id>.<colour id>.png` (or `.jpg` / `.webp`). Importing is all-or-nothing and safe to
repeat: existing products are replaced, and existing colours keep their pictures.

**Upgrading an older database.** Migration `0002` converts products created before this
contract. They are **hidden** until an admin has reviewed the filled-in values (sizes become
`estimated` with no measurements, unknown categories become `tops`, rights become "To be confirmed").

---

## How checkout works

```
cart ──POST /orders──▶ processing ──Paystack──▶ paid ──▶ shipped ──▶ delivered
                       (stock set aside)          │
                            └──1 hour unpaid──▶ cancelled (stock returns)
```

1. `POST /orders` copies the cart into an order, takes the stock and starts a Paystack payment, all
   from the database's own prices. Nothing the browser says about money is trusted.
2. Payment is confirmed in three ways, and the first one wins: Paystack's signed webhook, the shop
   calling `/payments/verify`, or the worker asking before it cancels an unpaid order.
3. The confirmation email is sent by whichever confirmed it, exactly once. **No unpaid order is ever emailed.**

| Rule | How |
|---|---|
| The last piece is sold once | One conditional `UPDATE ... WHERE quantity >= n`; tested with ten simultaneous buyers |
| One order per checkout | A lock on the customer, plus an optional idempotency key |
| Paid means paid | Amount and currency must match what was due; otherwise the order is flagged |
| Nothing is lost | Paid late, paid twice or paid wrongly sets `attention` for an admin |
| Dollars are never charged as naira | Only products priced in `NGN` can be bought |
| Old orders never change | Names and prices are copied into the order |

Refunds are made by hand in Paystack and recorded in the dashboard.

---

## How photo try-on works

1. The shop sends the photo, the `variant_id` (`product.colour`), consent and a random
   idempotency key to `POST /try-ons`.
2. The API checks the request, **redraws the photo** as a clean JPEG (removing location and
   hidden data), claims the idempotency key, and counts the try against the limits.
   Only signed-in customers can start one. To try another piece on the same photo, the shop sends the
   earlier try-on's id instead of the photo.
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
| Jobs belong to one customer | Anyone else gets `404`, exactly as if the job did not exist |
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
| Product list (per category) | `GET /products` | 5 min | Any product, stock or picture change, and every order |
| Community lookbook page | `GET /lookbook` | 30 s | Any design published, changed or hidden |
| Single product | `GET /products/{id}` | 5 min (404s: 1 min) | Changes to that product, or creating it |
| Try-on variant lookup | `POST /try-ons` | 5 min | Changes to that product |
| Garment upload id at Clothsy | `POST /try-ons` | 19 h | A new garment picture; Clothsy rejecting the id |
| Running-job count | `GET /try-ons/{id}` | 5 s | Expires |
| Admin statistics | `GET /admin/try-ons/stats` | 60 s per `days` | Expires (`today` is always live) |
| Clothsy balance | `GET /admin/clothsy/account` | 30 s | Expires |
| Browser / CDN | product replies | `max-age=60`, `stale-while-revalidate=300`, `ETag` → `304` | Content change |

Personal data is never cached: accounts, carts, orders, try-on, photo-status and session-media replies are
always `Cache-Control: no-store`.

---

## Background workers

Two run inside the API process (`RUN_WORKER=true`).

**Orders:** when an unpaid order's hold ends, it asks Paystack once more, then cancels it and returns the
stock. If Paystack cannot be reached it waits five minutes and asks again, rather than cancel an
order that may be paid. Between orders it sleeps, sending no queries.

**Photo try-on:**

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
│   │   ├── customer/           Auth, profile, cart, orders, payments
│   │   └── admin/
│   └── controller/             Thin controllers: read the request, call a service
│       ├── customer/
│       └── admin/
├── services/
│   ├── __init__.py             Shared dependencies: admin and customer auth, origin check
│   ├── try_on.py               The life of a try-on (the ten rules live here)
│   ├── quota.py                Daily and per-minute limits
│   ├── photo.py                Photo and garment picture cleaning
│   ├── brand.py                Brands and size charts
│   ├── product.py              Public catalogue (catalogue-contract shape) + variant lookup
│   ├── customer/               Accounts, cookies, profile, saved pieces, cart
│   ├── orders.py               The life of an order: checkout, settling payments
│   ├── order_worker.py         Closes unpaid orders (woken by order_wakeup.py)
│   ├── paystack.py · email.py  Paystack client, Resend emails
│   ├── stock.py · designs.py · shop_settings.py
│   ├── worker.py · wakeup.py   Background worker
│   ├── health.py
│   ├── providers/              Clothsy client, simulated provider
│   └── admin/                  Admin auth, products, orders, try-on statistics
├── models/                     SQLAlchemy models
├── schema/                     Pydantic schemas (product.py mirrors the frontend's catalogue contract, replies.py describes answers)
├── utils/                      Settings, database, cache, failures, Cloudinary, tokens, middleware
├── templates/emails/           Email templates (Jinja2)
├── scripts/                    create_admin.py, import_catalogue.py, open_shop.py, check_shop.py, populate_db.py
└── docs/                       Frontend integration guides
alembic/                        Migrations
tests/                          pytest suite
```

Adding an endpoint follows the same pattern: a service function in `services/`, a thin
controller in `api/controller/`, a route in `api/router/`, and `app.include_router(...)` in
`main.py`.

---

## Testing

The suite needs a throwaway PostgreSQL database (it is wiped). Redis, Clothsy, Cloudinary,
Paystack and Resend are mocked, so no real calls are made and no credits are used.

```bash
pip install -r requirements-dev.txt
createdb rackfit_test
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/rackfit_test pytest
```

Every test that touches limits, locks or caches runs twice: once on Redis and once on the
PostgreSQL fallback. The suite covers the integration guide's required cases: concurrent
identical requests, refunds, clearing mid-upload, cross-customer access, photo location removal,
bad files, look-alike Clothsy domains, the workers, and caching under a Redis outage. For the shop it
covers simultaneous buyers, lost and repeated webhooks, forged signatures, wrong amounts, late and
double payments, code guessing, and access to other people's data.

---

## Deployment

1. Set the environment variables (see [Configuration](#configuration)) with
   `ENVIRONMENT=production`, real secrets, and your shop's address in `PUBLIC_ORIGINS`.
2. Run migrations on each release: `alembic upgrade head` (`make prod` does this, then starts the server).
3. Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT` (or the provided `Dockerfile`).
4. In the Paystack dashboard, set the webhook to `https://<your shop>/api/v1/webhooks/paystack`.
5. Build the shop with `RACKFIT_API_ORIGIN` pointing at this service (see the Next.js guide).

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
- Customers sign in with HttpOnly cookies that page scripts cannot read. A change made with a cookie must
  also come from `PUBLIC_ORIGINS`. Changing a password signs out every device.
- Emailed codes are stored only as keyed digests, last 10 minutes and allow 5 tries. Sign-in, codes and uploads are rate-limited.
- Card details never touch this service: shoppers type them on Paystack's own page.
- Webhooks are accepted only with Paystack's signature.
- Body measurements are saved only on request, can be deleted, and are never shown to admins.
- Try-ons are unlinked from their customer after 23 hours.
- Network addresses are only used as one-way fingerprints for limits, never stored.
- Passwords are hashed with bcrypt; a wrong email and a wrong password get the same answer.
- Secrets come from the environment only. Never commit `.env`, and never prefix a secret with `NEXT_PUBLIC_`.
- Uploads are size-limited before parsing and decoded by Pillow (never trusted by file name).

---

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| App exits with `SESSION_SECRET must be set...` | Add `SESSION_SECRET` / `SECRET_KEY` (≥ 32 chars) to `.env` |
| `... looks like a comment` at startup | A `# comment` is on the same line as a value in `.env` |
| `CHECKOUT_CLOSED` at checkout | No delivery fee yet: `PATCH /admin/settings` |
| `PIECE_NOT_FOUND` for every piece | The products table is empty. Run `app/scripts/open_shop.py` (Scenario 8 in the admin guide) |
| `NOT_PRICED` in the cart | The price is still a sample (`placeholder: true`) or is not in `NGN` |
| Everything is sold out | Stock starts at 0. Enter it with `PUT /admin/products/{id}/stock` |
| No emails arrive | `RESEND_API_KEY` or `RESEND_EMAIL` is missing, or the sender's domain is not verified in Resend. See the log |
| Orders stay `processing` after paying | The webhook address is not set in Paystack, and the shop's `/payment/verify` page does not call the API |
| Shoppers get `403 FORBIDDEN` | The shop's address is missing from `PUBLIC_ORIGINS` (exact scheme and host, no trailing `/`) |
| Admin dashboard shows CORS errors | Its address is missing from `CORS_ORIGINS` |
| Shoppers are signed out at once in production | The site is not on HTTPS, so the `Secure` cookies are dropped |
| `photo-status` says `off` | `CLOTHSY_API_KEY` is empty while `PHOTO_PROVIDER=clothsy` |
| Garment upload answers `503` | `CLOUDINARY_URL` is not set |
| Health shows `"cache": "postgres (redis unavailable)"` | Redis is down or `REDIS_URL` is wrong; the site keeps working on PostgreSQL |
| Neon compute never sleeps | An uptime monitor is calling `/api/v1/health` too often |

---

## Frontend guides

- [`app/docs/SHOP_API_NEXTJS_GUIDE.md`](app/docs/SHOP_API_NEXTJS_GUIDE.md): shop frontend: accounts,
  measurements, cart, checkout, orders, designs and the lookbook
- [`app/docs/TRY_ON_API_NEXTJS_GUIDE.md`](app/docs/TRY_ON_API_NEXTJS_GUIDE.md): shop frontend:
  setup, products, photo try-on, errors, React hook, scenarios, go-live checklist
- [`app/docs/ADMIN_API_GUIDE.md`](app/docs/ADMIN_API_GUIDE.md): admin dashboard: auth,
  products, stock, orders, settings, designs, statistics, scenarios
