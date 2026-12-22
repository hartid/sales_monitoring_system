import logging
from contextlib import asynccontextmanager

import time

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg_pool import ConnectionPool
from pymongo import ASCENDING, MongoClient

from . import config
from .metrics import HTTP_DURATION, HTTP_INFLIGHT, HTTP_REQUESTS, init_metrics
from .routers import router
from .storage import EventPublisher

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_metrics()
    app.state.pg = ConnectionPool(config.PG_DSN, min_size=1, max_size=10, open=True, timeout=30)
    mongo = MongoClient(config.MONGO_URI, tz_aware=True, serverSelectionTimeoutMS=10000)
    products = mongo[config.MONGO_DB]["products"]
    products.create_index([("shop_id", ASCENDING), ("product_id", ASCENDING)], unique=True)
    products.create_index([("ingested_at", ASCENDING)])
    app.state.mongo_products = products
    app.state.publisher = EventPublisher(config.KAFKA_BOOTSTRAP, config.TOPIC_EVENTS)
    yield
    app.state.pg.close()
    mongo.close()


app = FastAPI(title="Sales Monitoring: ingest-api", version="1.0.0", lifespan=lifespan)
app.include_router(router)


@app.get("/health", tags=["service"])
def health():
    return {"status": "ok"}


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
        route = request.scope.get("route")
        path = getattr(route, "path", "unmatched")  # шаблон пути, а не фактический URL (малая кардинальность)
        HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
        HTTP_DURATION.labels(request.method, path).observe(time.perf_counter() - start)


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
