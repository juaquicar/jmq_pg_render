# app/cache.py
from __future__ import annotations
import os
import asyncio
from typing import Optional
from redis.asyncio import Redis  # pip install "redis>=4.5"

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

_client: Optional[Redis] = None

async def init_cache() -> Redis:
    """
    Crea un cliente Redis asíncrono singleton y verifica conexión con reintentos.
    Llama esto en el startup de FastAPI.
    """
    global _client
    if _client is None:
        _client = Redis.from_url(REDIS_URL, decode_responses=True)
        # Ping con backoff simple
        delay = 0.25
        for _ in range(12):  # ~5s total
            try:
                await _client.ping()
                break
            except Exception:
                await asyncio.sleep(delay)
                delay = min(delay * 2, 1.0)
    return _client

async def get_client() -> Redis:
    # Por si alguien usa el cliente sin pasar por startup
    return await init_cache()

async def get(key: str) -> Optional[str]:
    cli = await get_client()
    return await cli.get(key)

async def set(key: str, value: str, ttl: int = 3600) -> bool:
    cli = await get_client()
    # ex = ttl en segundos
    return await cli.set(key, value, ex=ttl)

async def delete(key: str) -> int:
    cli = await get_client()
    return await cli.delete(key)

async def close() -> None:
    global _client
    if _client is not None:
        await _client.close()
        _client = None
