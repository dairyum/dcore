# tools/service_health.py - Lightweight liveness heartbeat for background
# services (Telegram/Twitch/Reddit bots) so the public status page can tell
# they're alive without exposing anything about how they're implemented.
import asyncio
import logging
from datetime import datetime, timezone

logger = logging.getLogger("service_health")

HEARTBEAT_COLLECTION = "service_heartbeats"


async def _heartbeat_loop(db, service_id, interval, detail_fn):
    loop = asyncio.get_event_loop()
    while True:
        try:
            detail = detail_fn() if detail_fn else None
            update = {"updated_at": datetime.now(timezone.utc).isoformat()}
            if detail:
                update["detail"] = detail
            await loop.run_in_executor(
                None,
                lambda: db[HEARTBEAT_COLLECTION].update_one({"_id": service_id}, {"$set": update}, upsert=True)
            )
        except Exception as e:
            logger.warning(f"Heartbeat failed for {service_id}: {e}")
        await asyncio.sleep(interval)


def start_heartbeat(db, service_id, interval=60, detail_fn=None):
    """Fire-and-forget background task that keeps `service_id`'s liveness
    marker fresh in Mongo. `detail_fn` is an optional zero-arg callable
    returning a short status string (e.g. "3 channels")."""
    return asyncio.create_task(_heartbeat_loop(db, service_id, interval, detail_fn))
