"""Investment Compass HTTP composition root."""

import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api import chat, fundamentals, market, profile, research, settings
from api.lifecycle import lifespan

logger = logging.getLogger(__name__)
VERSION = "0.2.0"


async def health():
    return {
        "code": 0,
        "message": "success",
        "data": {
            "service": "finagentos-python",
            "status": "ok",
            "version": VERSION,
        },
    }


async def ready():
    """Probe real dependencies without issuing a paid model request."""
    from shared.database import engine
    from shared.config import settings
    from redis import asyncio as aioredis
    from fastapi.concurrency import run_in_threadpool
    import httpx
    import os

    def check_db():
        with engine.connect() as db:
            if db.exec_driver_sql("SELECT DATABASE()").scalar_one() != "investment_compass":
                return False
            for sql in (
                "SELECT available_at FROM stock_financial_version LIMIT 0",
                "SELECT thread_id FROM conversation LIMIT 0",
                "SELECT symbol FROM market_data LIMIT 0",
            ):
                db.exec_driver_sql(sql)
            return True

    checks = {
        "mysql": False,
        "redis_stack": False,
        "java": False,
        "model_configured": bool(settings.DEEPSEEK_API_KEY),
    }
    try:
        checks["mysql"] = await run_in_threadpool(check_db)
    except Exception:
        logger.warning("数据库未就绪")
    try:
        async with aioredis.from_url(settings.REDIS_URL, decode_responses=True, socket_timeout=2) as client:
            modules = await client.module_list()
            checks["redis_stack"] = {"search", "rejson"} <= {m["name"].lower() for m in modules}
    except Exception:
        logger.warning("Redis Stack 未就绪")
    try:
        base = os.getenv("JAVA_API_BASE_URL", "http://127.0.0.1:8879/api").rstrip("/")
        async with httpx.AsyncClient(timeout=4, trust_env=False) as client:
            response = await client.get(base + "/watchlist/list")
            checks["java"] = response.is_success and response.json().get("code") == 0
    except Exception:
        logger.warning("Java 服务未就绪")
    ok = all(checks.values())
    return JSONResponse(status_code=200 if ok else 503, content={"code": 0 if ok else -1, "data": checks})


async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error on %s", request.url.path)
    return JSONResponse(content={"code": -1, "message": "服务暂时不可用", "data": None}, status_code=500)


def create_app() -> FastAPI:
    app = FastAPI(title="FinAgentOS - Python Service", version=VERSION, lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    app.add_exception_handler(Exception, global_exception_handler)
    app.get("/health")(health)
    app.get("/ready")(ready)
    for module in (profile, market, chat, research, fundamentals, settings):
        app.include_router(module.router)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8002)
