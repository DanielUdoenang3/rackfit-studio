# RackFit Studio API

FastAPI backend for RackFit Studio: photo try-on through Clothsy AI, the product catalogue,
and the admin dashboard API.

- **PostgreSQL** is the main database (products, try-ons, credit history, admins).
- **Redis** is optional and only makes limits, locks and caches faster. Without it, or if it
  is down at startup, the same work runs in PostgreSQL.
- **Cloudinary** stores garment pictures.

## Setup

```bash
pip install -r requirements.txt          # or: uv sync
cp .env.example .env                     # then fill in DATABASE_URL, SECRET_KEY, SESSION_SECRET, ...
alembic upgrade head                     # create the tables
python -m app.scripts.create_admin --email you@example.com --first-name You --last-name Name --super
make run                                 # http://127.0.0.1:8000/docs
```

## Project layout

```
app/
  api/router/       routes (APIRouter + add_api_route), registered in app/main.py
  api/controller/   thin controllers: read the request, call a service
  services/         business logic (try_on.py, quota.py, photo.py, product.py, worker.py, admin/...)
  services/__init__.py   shared dependencies: admin auth, shopper session, origin check
  services/providers/    Clothsy client and the simulated provider
  models/  schema/  utils/
  docs/             frontend integration guides
alembic/            migrations
tests/              pytest suite
```

## Tests

Needs a throwaway PostgreSQL database; Redis, Clothsy and Cloudinary are mocked.

```bash
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/rackfit_test pytest
```

Every test that touches limits or locks runs twice: once against Redis, once against the
PostgreSQL fallback.

## Frontend guides

- `app/docs/TRY_ON_API_NEXTJS_GUIDE.md`: shop frontend (photo try-on, products)
- `app/docs/ADMIN_API_GUIDE.md`: admin dashboard
