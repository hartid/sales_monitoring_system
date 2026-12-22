import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import config
from .db import make_pool, migrate_and_seed
from .metrics import HTTP_DURATION, HTTP_INFLIGHT, HTTP_REQUESTS, init_metrics
from .routers import admin, analytics, auth, dashboards, shops, history

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_metrics()
    app.state.pg = make_pool()
    app.state.ch = None  # создаётся при первом обращении к аналитике
    migrate_and_seed(app.state.pg)
    yield
    app.state.pg.close()


app = FastAPI(title="Sales Monitoring: portal-api", version="1.0.0", lifespan=lifespan,
              description="Регистрация, JWT-авторизация, роли admin / shop_owner / analyst / tech, "
                          "заявки пользователей и магазинов, дашборды.")
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
for r in (auth.router, shops.router, admin.router, dashboards.router, analytics.router, history.router):
    app.include_router(r)


@app.middleware("http")
async def prometheus_middleware(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)
    start, status = time.perf_counter(), 500
    HTTP_INFLIGHT.inc()
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        HTTP_INFLIGHT.dec()
        path = getattr(request.scope.get("route"), "path", "unmatched")
        HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
        HTTP_DURATION.labels(request.method, path).observe(time.perf_counter() - start)


@app.get("/health", tags=["service"])
def health():
    return {"status": "ok"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

WEB = Path(__file__).parent / "web"
app.mount("/ui", StaticFiles(directory=WEB), name="ui")


@app.get("/", include_in_schema=False)
def portal():
    return FileResponse(WEB / "index.html")
