"""
Connection cache for MCP client instances.

Avoids reconnecting to the same MCP server on every request by caching
MultiServerMCPClient instances keyed by user_id. Automatically invalidates
when server configurations change and reconnects on stale connections.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("mcp.cache")

# Default TTL for cached connections (seconds)
DEFAULT_CACHE_TTL = 1800  # 30 minutes


@dataclass
class CacheEntry:
    """A single cached MCP client with its metadata."""

    client: object  # MultiServerMCPClient instance
    config_hash: str
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    ttl: float = DEFAULT_CACHE_TTL

    @property
    def is_expired(self) -> bool:
        return (time.time() - self.last_used) > self.ttl

    def touch(self) -> None:
        """Update last_used timestamp."""
        self.last_used = time.time()


class ConnectionCache:
    """
    Thread-safe cache for MCP client connections.

    Keyed by user_id. Each entry stores a MultiServerMCPClient
    along with a hash of the config that produced it, so config
    changes automatically trigger reconnection.
    """

    def __init__(self, ttl: float = DEFAULT_CACHE_TTL) -> None:
        self._cache: dict[str, CacheEntry] = {}
        self._lock = asyncio.Lock()
        self._ttl = ttl

    @staticmethod
    def _hash_config(config: dict) -> str:
        """Deterministic hash of a server config dict."""
        serialized = json.dumps(config, sort_keys=True, default=str)
        return hashlib.sha256(serialized.encode()).hexdigest()[:16]

    async def get(
        self, user_id: str, config: dict
    ) -> Optional[object]:
        """
        Return cached client if it exists, matches current config,
        and hasn't expired. Returns None otherwise.
        """
        async with self._lock:
            entry = self._cache.get(user_id)
            if entry is None:
                return None

            config_hash = self._hash_config(config)

            # Config changed — invalidate
            if entry.config_hash != config_hash:
                logger.info(
                    "Config changed for user %s — invalidating cached client",
                    user_id,
                )
                await self._close_entry(entry)
                del self._cache[user_id]
                return None

            # TTL expired
            if entry.is_expired:
                logger.info(
                    "Cache entry expired for user %s — evicting",
                    user_id,
                )
                await self._close_entry(entry)
                del self._cache[user_id]
                return None

            entry.touch()
            return entry.client

    async def put(
        self, user_id: str, client: object, config: dict
    ) -> None:
        """Store a client in the cache, replacing any existing entry."""
        async with self._lock:
            # Close existing connection if any
            existing = self._cache.get(user_id)
            if existing:
                await self._close_entry(existing)

            self._cache[user_id] = CacheEntry(
                client=client,
                config_hash=self._hash_config(config),
                ttl=self._ttl,
            )
            logger.info("Cached MCP client for user %s", user_id)

    async def invalidate(self, user_id: str) -> None:
        """Force-remove cached client for a user (e.g. after config change)."""
        async with self._lock:
            entry = self._cache.pop(user_id, None)
            if entry:
                await self._close_entry(entry)
                logger.info("Invalidated cached MCP client for user %s", user_id)

    async def invalidate_all(self) -> None:
        """Clear all cached connections."""
        async with self._lock:
            for uid, entry in list(self._cache.items()):
                await self._close_entry(entry)
            self._cache.clear()
            logger.info("Invalidated all cached MCP clients")

    async def cleanup_expired(self) -> int:
        """
        Evict all expired entries. Returns count of evicted entries.
        Can be called periodically from a background task.
        """
        evicted = 0
        async with self._lock:
            expired_keys = [
                uid for uid, entry in self._cache.items() if entry.is_expired
            ]
            for uid in expired_keys:
                entry = self._cache.pop(uid)
                await self._close_entry(entry)
                evicted += 1

        if evicted:
            logger.info("Cleaned up %d expired MCP cache entries", evicted)
        return evicted

    @staticmethod
    async def _close_entry(entry: CacheEntry) -> None:
        """Safely close a cached client connection."""
        try:
            client = entry.client
            # MultiServerMCPClient supports async context manager
            if hasattr(client, "__aexit__"):
                await client.__aexit__(None, None, None)
            elif hasattr(client, "close"):
                await client.close()
        except Exception as e:
            logger.warning("Error closing cached MCP client: %s", e)

    @property
    def size(self) -> int:
        return len(self._cache)


# Module-level singleton
connection_cache = ConnectionCache()
