"""Persistent learning attempts, exactly-once Academy points and real NFT awards."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import secrets

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from tools.academy_content import COURSE_VERSION, MODULES, SCENARIOS


def utcnow():
    return datetime.now(timezone.utc)


class AcademyStore:
    def __init__(self, db):
        self.db = db
        self.progress = db['academy_progress']
        self.attempts = db['academy_attempts']
        self.certificates = db['academy_certificates']
        self.nfts = db['user_nfts']

    def indexes(self):
        self.attempts.create_index('expires_at', expireAfterSeconds=86400)
        # Atomic reservation cannot award two NFTs for the same certificate, even across bot processes.
        self.nfts.create_index('academy_certificate', unique=True, sparse=True)

    @staticmethod
    def key(user_id):
        return f'{COURSE_VERSION}:{user_id}'

    def get(self, user_id):
        key = self.key(user_id)
        self.progress.update_one({'_id': key}, {'$setOnInsert': {'user_id': str(user_id), 'version': COURSE_VERSION,
            'revision': 0, 'modules': [], 'scenarios': [], 'points': 0, 'started_at': utcnow()}}, upsert=True)
        return self.progress.find_one({'_id': key})

    @staticmethod
    def eligible(progress):
        return ({m['id'] for m in MODULES} <= set(progress['modules']) and
                {s['id'] for s in SCENARIOS} <= set(progress['scenarios']))

    def start(self, user_id, kind, content_id):
        bank = MODULES if kind == 'module' else SCENARIOS if kind == 'scenario' else []
        content = next((entry for entry in bank if entry['id'] == content_id), None)
        if not content:
            raise ValueError('Choose a valid module or training scenario.')
        progress = self.get(user_id)
        if kind == 'module':
            index = next(i for i, module in enumerate(MODULES) if module['id'] == content_id)
            if not {m['id'] for m in MODULES[:index]} <= set(progress['modules']):
                raise ValueError('Complete the earlier modules to unlock this quiz.')
        attempt = {'_id': secrets.token_hex(12), 'user_id': str(user_id), 'version': COURSE_VERSION,
            'kind': kind, 'content_id': content_id, 'index': 0, 'answers': [], 'correct': 0,
            'status': 'active', 'expires_at': utcnow() + timedelta(minutes=15)}
        self.attempts.insert_one(attempt)
        return attempt

    def content(self, attempt):
        bank = MODULES if attempt['kind'] == 'module' else SCENARIOS
        return next(item for item in bank if item['id'] == attempt['content_id'])

    def answer(self, user_id, attempt_id, expected_index, selected):
        attempt = self.attempts.find_one({'_id': attempt_id, 'user_id': str(user_id)})
        if not attempt or attempt['version'] != COURSE_VERSION:
            raise PermissionError('This training session belongs to another user or course version.')
        if attempt['status'] != 'active' or attempt['expires_at'] <= utcnow():
            if attempt['status'] == 'passed':
                self.record_pass(attempt)  # Repair a crash between final answer and progress update.
            raise ValueError('This session has ended. Start a new quiz or scenario.')
        if attempt['index'] != expected_index:
            raise ValueError('That answer was already recorded. Use the current question.')
        content = self.content(attempt)
        questions = content['questions'] if attempt['kind'] == 'module' else content['steps']
        question = questions[expected_index]
        if type(selected) is not int or not 0 <= selected < len(question['options']):
            raise ValueError('Choose one of the displayed answers.')
        correct = selected == question['answer']
        answers = attempt['answers'] + [selected]
        score = attempt['correct'] + int(correct)
        finished = len(answers) == len(questions)
        status = ('passed' if score == len(questions) else 'failed') if finished else 'active'
        result = self.attempts.update_one({'_id': attempt_id, 'user_id': str(user_id), 'index': expected_index,
            'status': 'active', 'expires_at': {'$gt': utcnow()}}, {'$set': {'answers': answers, 'index': expected_index + 1,
                'correct': score, 'status': status}})
        if not result.matched_count:
            raise ValueError('That answer was already recorded or the session expired.')
        attempt.update(answers=answers, index=expected_index + 1, correct=score, status=status)
        new_points = self.record_pass(attempt) if status == 'passed' else 0
        return attempt, correct, question['explanation'], new_points

    def record_pass(self, attempt):
        if attempt.get('status') != 'passed' or attempt.get('version') != COURSE_VERSION:
            raise ValueError('Only a passed attempt can award progress.')
        field, points = ('modules', 100) if attempt['kind'] == 'module' else ('scenarios', 40)
        self.get(attempt['user_id'])
        result = self.progress.update_one({'_id': self.key(attempt['user_id']), field: {'$ne': attempt['content_id']}},
            {'$addToSet': {field: attempt['content_id']}, '$inc': {'points': points, 'revision': 1}, '$set': {'updated_at': utcnow()}})
        if result.modified_count:
            progress = self.get(attempt['user_id'])
            if self.eligible(progress):
                self.certificate(attempt['user_id'])
            return points
        return 0

    def reconcile(self, user_id):
        # Completed sessions remain recoverable across restarts and temporary database errors.
        for attempt in self.attempts.find({'user_id': str(user_id), 'version': COURSE_VERSION, 'status': 'passed'}):
            self.record_pass(attempt)
        return self.get(user_id)

    def certificate(self, user_id):
        progress = self.get(user_id)
        if not self.eligible(progress):
            raise ValueError('Complete all six modules and all six training scenarios to earn your certificate.')
        key = self.key(user_id)
        certificate_id = 'DCORE-' + sha256(key.encode()).hexdigest()[:20].upper()
        self.certificates.update_one({'_id': key}, {'$setOnInsert': {'certificate_id': certificate_id,
            'user_id': str(user_id), 'version': COURSE_VERSION, 'earned_at': utcnow(), 'status': 'earned',
            'claim_until': datetime(1970, 1, 1, tzinfo=timezone.utc)}}, upsert=True)
        return self.certificates.find_one({'_id': key})

    def claim(self, user_id):
        certificate = self.certificate(user_id)
        key, now, token = certificate['_id'], utcnow(), secrets.token_hex(12)
        lock = self.certificates.find_one_and_update({'_id': key, 'claim_until': {'$lte': now}},
            {'$set': {'claim_until': now + timedelta(seconds=90), 'claim_token': token}}, return_document=ReturnDocument.AFTER)
        if lock is None:
            raise ValueError('A certificate claim is already being processed. Try again shortly.')
        try:
            nft = self.nfts.find_one({'academy_certificate': key})
            if not nft:
                try:
                    nft = self.nfts.find_one_and_update({'status': 'academy_stock', 'user_id': None, 'academy_version': COURSE_VERSION},
                        {'$set': {'status': 'deposited', 'user_id': str(user_id), 'academy_certificate': key,
                            'academy_awarded_at': now}}, return_document=ReturnDocument.AFTER)
                except DuplicateKeyError:
                    nft = self.nfts.find_one({'academy_certificate': key})
                    if not nft:
                        raise
            if not nft:
                self.certificates.update_one({'_id': key}, {'$set': {'status': 'awaiting_stock'}})
                return None
            self.certificates.update_one({'_id': key}, {'$set': {'status': 'awarded', 'asset_id': nft['asset_id']}})
            return nft
        finally:
            self.certificates.update_one({'_id': key, 'claim_token': token},
                {'$set': {'claim_until': datetime(1970, 1, 1, tzinfo=timezone.utc)}})

    def stock(self, owner_id, asset_id, verified):
        # Only an NFT already assigned to the bot owner may be donated to the certificate pool.
        if verified.get('asset_id') != asset_id or not verified.get('custodian'):
            raise ValueError('NFT verification did not match the requested asset.')
        result = self.nfts.update_one({'asset_id': asset_id, 'user_id': str(owner_id), 'status': 'deposited'},
            {'$set': {'status': 'academy_stock', 'user_id': None, 'academy_version': COURSE_VERSION,
                'academy_stock_owner': str(owner_id), 'academy_stock_at': utcnow(),
                'owner': verified['custodian'], 'collection': verified['collection'], 'template_id': verified['template_id']}})
        if not result.modified_count:
            raise ValueError('Deposit this certificate NFT into your own bot NFT wallet first. Locked or already assigned NFTs cannot be stocked.')


def verify_certificate_nft(asset_id):
    """Read-only chain index verification. Never signs or broadcasts a transaction."""
    import os
    import re
    import requests
    from cogs.nft import WAX_ACCOUNT
    collection = os.getenv('ACADEMY_NFT_COLLECTION', '')
    template = os.getenv('ACADEMY_NFT_TEMPLATE_ID', '')
    if not collection or not template.isdigit():
        raise ValueError('Set ACADEMY_NFT_COLLECTION and ACADEMY_NFT_TEMPLATE_ID before loading certificate stock.')
    if not re.fullmatch(r'[1-9][0-9]{0,19}', asset_id):
        raise ValueError('Enter a numeric AtomicAssets asset ID.')
    data = None
    for root in ('https://wax.api.atomicassets.io/atomicassets/v1', 'https://wax-atomic-api.eosphere.io/atomicassets/v1'):
        try:
            response = requests.get(f'{root}/assets/{asset_id}', timeout=12)
            response.raise_for_status()
            payload = response.json()
            if payload.get('success') and payload.get('data'):
                data = payload['data']
                break
        except (requests.RequestException, ValueError):
            continue
    if not data:
        raise ValueError('Could not verify this NFT on WAX. Try again later.')
    if str(data.get('asset_id')) != asset_id or data.get('owner') != WAX_ACCOUNT or data.get('collection', {}).get('collection_name') != collection or str((data.get('template') or {}).get('template_id')) != template:
        raise ValueError('The asset must be held by the bot’s WAX account and match the configured certificate collection and template.')
    return {'asset_id': asset_id, 'collection': collection, 'template_id': template, 'custodian': WAX_ACCOUNT}
