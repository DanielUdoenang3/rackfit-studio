import asyncio
import logging
import time
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartParser

from app.api.router.admin.auth import admin_auth_router
from app.api.router.admin.clothsy import admin_clothsy_router
from app.api.router.admin.product import admin_product_router
from app.api.router.admin.try_on import admin_try_on_router
from app.api.router.product import product_router
from app.api.router.session_media import session_media_router
from app.api.router.status import status_router
from app.api.router.try_on import try_on_router
from app.services.providers import close_provider
from app.services.worker import finish_jobs
from app.utils.cache import close_cache, init_cache
from app.utils.failures import failure_envelope
from app.utils.middleware import BodyLimitMiddleware
from app.utils.settings import settings

# Keep uploads in memory: Starlette writes parts over 1 MB to a temporary file by default,
# and a shopper's photo must never touch the disk (Rule 3). BodyLimitMiddleware caps the size.
MultiPartParser.spool_max_size = 12 * 1024 * 1024

# Configure logging. Never log photos, cookies, keys, request bodies or network addresses (Rule 9).
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_cache()
    worker = asyncio.create_task(finish_jobs()) if settings.RUN_WORKER else None
    logger.info("Photo try-on mode: %s", settings.photo_mode)
    try:
        yield
    finally:
        if worker:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
        await close_provider()
        await close_cache()


app = FastAPI(
    title="RackFit Studio API",
    description="Photo try-on, product catalogue and admin dashboard API for RackFit Studio.",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
    lifespan=lifespan,
)

# The shop calls this API through Next.js on its own address, so it needs no CORS.
# CORS is only for browser apps that call the API directly, such as the admin dashboard.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(BodyLimitMiddleware)


@app.middleware("http")
async def response_headers(request: Request, call_next):
    start_time = time.time()
    response = await call_next(request)
    process_time = time.time() - start_time
    response.headers["X-Process-Time"] = f"{process_time:.4f}"
    # Every JSON reply carries Cache-Control: no-store (pictures set their own).
    if "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    logger.info("Request: %s %s - %s - Time: %.4fs", request.method, request.url.path, response.status_code, process_time)
    return response


# ─── Errors: every error leaves in the same envelope as error_response() ────────

def _envelope(status_code: int, message: str, data=None) -> dict:
    return {"status": "failure", "status_code": status_code, "message": message, "data": data or {}}


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if isinstance(exc.detail, dict) and "status" in exc.detail:
        content = exc.detail  # Already built by error_response() or Failure
    else:
        content = _envelope(exc.status_code, str(exc.detail))
    return JSONResponse(status_code=exc.status_code, content=content, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/v1/try-ons"):
        return JSONResponse(status_code=400, content=failure_envelope("INVALID_REQUEST"))
    errors = [
        {"field": ".".join(str(part) for part in error["loc"][1:]), "message": error["msg"]}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content=_envelope(422, "Validation error.", {"errors": errors}))


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content=failure_envelope("INTERNAL"), headers={"Cache-Control": "no-store"})


# ─── Routers ────────────────────────────────────────────────────────────────────

app.include_router(try_on_router, prefix="/api/v1")
app.include_router(session_media_router, prefix="/api/v1")
app.include_router(status_router, prefix="/api/v1")
app.include_router(product_router, prefix="/api/v1")
app.include_router(admin_auth_router, prefix="/api/v1/admin")
app.include_router(admin_product_router, prefix="/api/v1/admin")
app.include_router(admin_try_on_router, prefix="/api/v1/admin")
app.include_router(admin_clothsy_router, prefix="/api/v1/admin")


@app.get("/")
def root():
    return {"message": "Welcome to RackFit Studio Backend"}
