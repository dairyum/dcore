"""Offline Mongo double with nested fields and rollback for financial failure tests."""
from copy import deepcopy
from types import SimpleNamespace
from threading import RLock

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from social_fakes import Cursor

MISSING = object()


def get(row, path):
    for key in path.split('.'):
        if not isinstance(row, dict) or key not in row:
            return MISSING
        row = row[key]
    return row


def set_path(row, path, value):
    parts = path.split('.')
    for key in parts[:-1]:
        row = row.setdefault(key, {})
    row[parts[-1]] = deepcopy(value)


def matches(row, query):
    for key, wanted in query.items():
        if key == '$or':
            if not any(matches(row, item) for item in wanted):
                return False
            continue
        if key == '$and':
            if not all(matches(row, item) for item in wanted):
                return False
            continue
        value = get(row, key)
        if isinstance(wanted, dict) and any(op.startswith('$') for op in wanted):
            for op, target in wanted.items():
                if op == '$exists' and (value is not MISSING) != target:
                    return False
                if op == '$nin' and value in target:
                    return False
                if op == '$ne' and value == target:
                    return False
                if op == '$in' and value not in target:
                    return False
                if op == '$type' and target == 'string' and not isinstance(value, str):
                    return False
                if op in ('$gte', '$gt', '$lte', '$lt'):
                    if value is MISSING or not {'$gte': lambda: value >= target, '$gt': lambda: value > target,
                        '$lte': lambda: value <= target, '$lt': lambda: value < target}[op]():
                        return False
        elif wanted is None:
            if value is not MISSING and value is not None:
                return False
        elif value != wanted:
            return False
    return True


class Collection:
    def __init__(self):
        self.docs = {}

    def insert_one(self, row, **kwargs):
        row = deepcopy(row)
        row.setdefault('_id', str(len(self.docs) + 1))
        if row['_id'] in self.docs:
            raise DuplicateKeyError('duplicate')
        self.docs[row['_id']] = row
        return SimpleNamespace(inserted_id=row['_id'])

    def find(self, query=None, projection=None, **kwargs):
        return Cursor([deepcopy(row) for row in self.docs.values() if matches(row, query or {})])

    def count_documents(self, query):
        return len(self.find(query))

    def find_one(self, query, projection=None, **kwargs):
        return next(iter(self.find(query)), None)

    def delete_many(self, query, **kwargs):
        ids = [key for key, row in self.docs.items() if matches(row, query)]
        for key in ids:
            del self.docs[key]
        return SimpleNamespace(deleted_count=len(ids))

    def delete_one(self, query, **kwargs):
        key = next((key for key, row in self.docs.items() if matches(row, query)), None)
        if key is None:
            return SimpleNamespace(deleted_count=0)
        del self.docs[key]
        return SimpleNamespace(deleted_count=1)

    def update_one(self, query, update, upsert=False, **kwargs):
        row = next((row for row in self.docs.values() if matches(row, query)), None)
        new = row is None
        if new:
            if not upsert:
                return SimpleNamespace(matched_count=0, modified_count=0)
            row = {key: value for key, value in query.items() if not key.startswith('$') and not isinstance(value, dict)}
            row.setdefault('_id', str(len(self.docs) + 1))
            if row['_id'] in self.docs:
                raise DuplicateKeyError('duplicate')
        old = deepcopy(row)
        for op, values in update.items():
            if op == '$set' or (op == '$setOnInsert' and new):
                for field, value in values.items():
                    set_path(row, field, value)
            if op == '$inc':
                for field, value in values.items():
                    current = get(row, field)
                    set_path(row, field, (0 if current is MISSING else current) + value)
            if op == '$max':
                for field, value in values.items():
                    current = get(row, field)
                    if current is MISSING or value > current:
                        set_path(row, field, value)
            if op == '$addToSet':
                for field, value in values.items():
                    current = get(row, field)
                    if current is MISSING:
                        set_path(row, field, [value])
                    elif value not in current:
                        current.append(deepcopy(value))
        self.docs[row['_id']] = row
        return SimpleNamespace(matched_count=int(not new), modified_count=int(old != row), upserted_id=row['_id'] if new else None)

    def find_one_and_update(self, query, update, return_document=None, **kwargs):
        old = self.find_one(query)
        self.update_one(query, update, **kwargs)
        return self.find_one({'_id': old['_id']}) if old and return_document == ReturnDocument.AFTER else old

    def create_index(self, *args, **kwargs):
        pass


class Database(dict):
    def __init__(self):
        super().__init__()
        self.lock = RLock()

    def __getitem__(self, key):
        if key not in self:
            self[key] = Collection()
        return dict.__getitem__(self, key)


async def transaction(db, operation):
    with db.lock:
        previous = {key: deepcopy(collection.docs) for key, collection in db.items()}
        try:
            return operation(None)
        except Exception:
            for key in list(db):
                db[key].docs = previous.get(key, {})
            raise
