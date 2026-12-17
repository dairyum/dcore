"""Run alongside dashboard/app.py, twitch_bot.py and tg.py.
Consumes only signed events already persisted by the dashboard webhook routes.
No services are started on import.
"""
import asyncio
import logging
import os
import uuid
from datetime import timedelta

import certifi
from dotenv import load_dotenv
from pymongo import MongoClient, ReturnDocument

from tools.social.security import utcnow
from tools.social.wallet import transfer
from tools.social.farcaster import FarcasterService
from tools.social.kick import KickService
from tools.service_health import start_heartbeat

log = logging.getLogger('social_worker')


async def process_job(db, job, farcaster, kick):
    if job['platform'] == 'farcaster':
        # Persist result before publication, so a reply retry never re-runs the command.
        if 'reply' not in job:
            text = await asyncio.to_thread(farcaster.process, job['payload'])
            await asyncio.to_thread(db['social_inbox'].update_one, {'_id': job['_id']}, {'$set': {'reply': text}})
        else:
            text = job['reply']
        await asyncio.to_thread(farcaster.reply, job['payload']['hash'], text)
    elif job['platform'] == 'kick':
        await kick.process(job['payload'])


async def reconcile(db):
    # Any debit interrupted before its credit is resumed by its original operation ID.
    pending = await asyncio.to_thread(lambda: list(db['transactions'].find(
        {'status': 'pending', 'platform': {'$in': ['twitch', 'kick', 'farcaster']}, 'event_id': {'$exists': True}}).limit(100)))
    for receipt in pending:
        token = await asyncio.to_thread(db['tokens'].find_one, {'symbol': receipt['token']})
        if token:
            try:
                await asyncio.to_thread(transfer, db, receipt['event_id'], receipt['from'], receipt['to'],
                    receipt['amount'], token, platform=receipt['platform'], kind=receipt['type'], extra=receipt.get('extra'))
            except ValueError:
                pass
            except Exception:
                log.exception('A social receipt remains pending')


async def run(db):
    owner = uuid.uuid4().hex
    farcaster, kick = FarcasterService(db), KickService(db)
    heartbeat = start_heartbeat(db, 'social', detail_fn=lambda: 'Farcaster / Kick event worker')
    try:
        while True:
            try:
                now = utcnow()
                job = await asyncio.to_thread(db['social_inbox'].find_one_and_update,
                    {'$or': [{'state': {'$in': ['pending', 'retry']}, 'retry_at': {'$exists': False}},
                             {'state': 'retry', 'retry_at': {'$lte': now}},
                             {'state': 'processing', 'lease_until': {'$lte': now}}]},
                    {'$set': {'state': 'processing', 'owner': owner, 'lease_until': now + timedelta(minutes=5)},
                     '$inc': {'attempts': 1}}, return_document=ReturnDocument.AFTER)
                if job:
                    try:
                        await process_job(db, job, farcaster, kick)
                        await asyncio.to_thread(db['social_inbox'].update_one, {'_id': job['_id'], 'owner': owner},
                                                {'$set': {'state': 'done', 'finished_at': utcnow()}})
                    except Exception:
                        log.exception('Social event deferred for retry')
                        await asyncio.to_thread(db['social_inbox'].update_one, {'_id': job['_id'], 'owner': owner},
                            {'$set': {'state': 'retry', 'retry_at': utcnow() + timedelta(seconds=min(300, 5 * 2 ** min(job['attempts'], 6)))}})
                await reconcile(db)
                await kick.resume_airdrops_on_startup()
            except Exception:
                log.exception('Social worker iteration failed')
            await asyncio.sleep(2)
    finally:
        heartbeat.cancel()
        for task in kick._countdowns.values():
            task.cancel()
        await kick.engine.close()
        farcaster.http.close()


async def main():
    load_dotenv()
    logging.basicConfig(level=logging.INFO)
    client = MongoClient(os.environ['MONGO_URI'], tlsCAFile=certifi.where())
    db = client[os.getenv('MONGO_DB_NAME') or os.getenv('MONGO_DB', 'tempest')]
    db['social_link_codes'].create_index('expires_at', expireAfterSeconds=0)
    db['social_inbox'].create_index([('state', 1), ('retry_at', 1), ('lease_until', 1)])
    db['overlay_tokens'].create_index('digest', unique=True)
    db['overlay_events'].create_index([('recipient_id', 1), ('platform', 1), ('timestamp', 1)])
    try:
        await run(db)
    finally:
        client.close()


if __name__ == '__main__':
    asyncio.run(main())
