"""Small deterministic Mongo test double for offline integration tests."""
from copy import deepcopy
from threading import RLock
from types import SimpleNamespace
import re
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

MISSING = object()


def expr(value, doc):
    if isinstance(value, str) and value.startswith('$'):
        return doc.get(value[1:])
    if isinstance(value, list):
        return [expr(item, doc) for item in value]
    if not isinstance(value, dict): return value
    key, args = next(iter(value.items()))
    args = expr(args, doc)
    if key == '$ifNull': return args[1] if args[0] is None else args[0]
    if key == '$round': return round(args[0], args[1])
    if key == '$subtract': return args[0] - args[1]
    if key == '$add': return sum(args)
    if key == '$gte': return args[0] >= args[1]
    if key == '$setUnion': return list(dict.fromkeys(args[0] + args[1]))
    raise AssertionError('Unsupported expression: ' + key)


def matches(doc, query):
    for key, wanted in query.items():
        if key == '$or':
            if not any(matches(doc, item) for item in wanted): return False
            continue
        if key == '$and':
            if not all(matches(doc, item) for item in wanted): return False
            continue
        if key == '$expr':
            if not expr(wanted, doc): return False
            continue
        value = doc.get(key, MISSING)
        if isinstance(wanted, dict):
            for op, target in wanted.items():
                if op == '$exists' and (value is not MISSING) != target: return False
                if op == '$ne' and ((target in value) if isinstance(value, list) else value == target): return False
                if op == '$in' and value not in target: return False
                if op in ('$gte', '$gt', '$lte', '$lt'):
                    if value is MISSING: return False
                    if not {'$gte': lambda: value >= target, '$gt': lambda: value > target,
                            '$lte': lambda: value <= target, '$lt': lambda: value < target}[op](): return False
                if op == '$regex' and (value is MISSING or not re.search(target, str(value), re.I if wanted.get('$options') == 'i' else 0)): return False
        elif value != wanted:
            return False
    return True


class Cursor(list):
    def sort(self, key, direction=1):
        fields = key if isinstance(key, list) else [(key, direction)]
        result = list(self)
        for name, order in reversed(fields):
            result.sort(key=lambda row: row.get(name, ''), reverse=order < 0)
        return Cursor(result)
    def skip(self, size): return Cursor(self[size:])
    def limit(self, size): return Cursor(self[:size])


class Collection:
    def __init__(self):
        self.docs = {}
        self.lock = RLock()
    def insert_one(self, doc):
        with self.lock:
            row = deepcopy(doc)
            row.setdefault('_id', str(len(self.docs) + 1))
            if row['_id'] in self.docs: raise DuplicateKeyError('duplicate')
            self.docs[row['_id']] = row
            return SimpleNamespace(inserted_id=row['_id'])
    def find(self, query=None, projection=None):
        return Cursor([self.project(row, projection) for row in self.docs.values() if matches(row, query or {})])
    def find_one(self, query, projection=None):
        return next(iter(self.find(query, projection)), None)
    def project(self, row, projection):
        row = deepcopy(row)
        if not projection: return row
        includes = [key for key, value in projection.items() if value and key != '_id']
        if includes:
            row = {key: value for key, value in row.items() if key in includes or (key == '_id' and projection.get('_id', 1))}
        return {key: value for key, value in row.items() if projection.get(key, 1)}
    def apply(self, row, update, new=False):
        if isinstance(update, list):
            for stage in update:
                values = {key: expr(value, row) for key, value in stage['$set'].items()}
                row.update(values)
            return
        for op, values in update.items():
            if op == '$set' or (op == '$setOnInsert' and new): row.update(deepcopy(values))
            elif op == '$inc':
                for key, value in values.items(): row[key] = row.get(key, 0) + value
            elif op == '$addToSet':
                for key, value in values.items():
                    if value not in row.setdefault(key, []): row[key].append(value)
    def update_one(self, query, update, upsert=False):
        with self.lock:
            found = next((row for row in self.docs.values() if matches(row, query)), None)
            if found is None and upsert:
                found = {key: value for key, value in query.items() if not key.startswith('$') and not isinstance(value, dict)}
                found.setdefault('_id', str(len(self.docs) + 1))
                self.apply(found, update, True)
                self.insert_one(found)
                return SimpleNamespace(matched_count=0, modified_count=0)
            if found is None: return SimpleNamespace(matched_count=0, modified_count=0)
            old = deepcopy(found); self.apply(found, update)
            return SimpleNamespace(matched_count=1, modified_count=int(found != old))
    def find_one_and_update(self, query, update, upsert=False, return_document=False):
        with self.lock:
            old = self.find_one(query)
            self.update_one(query, update, upsert)
            return self.find_one({'_id': old['_id']}) if old and return_document == ReturnDocument.AFTER else old
    def delete_one(self, query):
        with self.lock:
            row = self.find_one(query)
            if row: self.docs.pop(row['_id'])
    def create_index(self, *args, **kwargs): pass


class Database(dict):
    def __getitem__(self, key):
        if key not in self: self[key] = Collection()
        return dict.__getitem__(self, key)
