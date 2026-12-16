"""Own background services only while the web application is running."""
import logging
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from redis import asyncio as aioredis

from services import cancel_registry
from shared.config import settings
from shared.database import engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from services import quote_publisher, sync_scheduler

    async with AsyncExitStack() as resources:
        resources.callback(engine.dispose)
        try:
            client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
            resources.push_async_callback(client.aclose)
            await client.ping()
        except Exception as exc:
            logger.warning("Redis unavailable (%s), using local cancellation", type(exc).__name__)
            client = None

        cancel_registry.bind_redis(client)
        resources.callback(cancel_registry.bind_redis, None)
        if client is not None:
            quote_publisher.start(client)
            resources.callback(quote_publisher.stop)

        sync_scheduler.start_scheduler()
        resources.callback(sync_scheduler.stop_scheduler)
        yield
