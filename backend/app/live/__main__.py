"""`python -m app.live`: the live worker process."""

from __future__ import annotations

import asyncio
import logging
import signal

from redis.asyncio import Redis

from app.config import get_settings
from app.db.session import make_engine, make_sessionmaker
from app.live.worker import LiveWorker
from app.logging_setup import configure_logging


async def main() -> None:
    s = get_settings()
    configure_logging(s.log_level)
    engine = make_engine(s.database_url)
    redis = Redis.from_url(s.redis_url)
    w = LiveWorker(s, make_sessionmaker(engine), redis)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: setattr(w, "stopping", True))
    logging.getLogger("openclipper.live").info("live worker started")
    try:
        await w.run()
    finally:
        await redis.delete("live:heartbeat")
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
