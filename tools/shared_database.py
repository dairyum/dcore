"""Discord and the dashboard each own a client for the same MongoDB database."""
import os
from pathlib import Path

import certifi
from pymongo import MongoClient

PROJECT_ENV = Path(__file__).resolve().parents[1] / ".env"


def open_database():
    uri = os.getenv("MONGO_URI")
    if not uri:
        raise RuntimeError("Set MONGO_URI in the project .env before starting DCORE.")
    name = os.getenv("MONGO_DB") or "tempest"
    return MongoClient(uri, tlsCAFile=certifi.where())[name]
