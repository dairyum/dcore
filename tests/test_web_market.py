import asyncio
import unittest
from unittest.mock import patch
from flask import Flask
from pymongo.errors import OperationFailure

from economy_fakes import Collection, Database, transaction
from tools import nft_web_market as market


class Assets(Collection):
    def update_one(self, query, update, **kwargs):
        result = super().update_one(query, update, **kwargs)
        if result.modified_count and "_id" in query:
            row = self.docs[query["_id"]]
            for field in update.get("$unset", {}):
                row.pop(field, None)
            for field, item in update.get("$push", {}).items():
                row.setdefault(field, []).append(item)
        return result


class WebMarket(unittest.TestCase):
    def setUp(self):
        self.db = db = Database()
        db["user_nfts"] = Assets()
        self.user = {"user_id": "2"}
        self.app = Flask(__name__)
        self.app.secret_key = "local-test-key"
        self.app.register_blueprint(market.market_routes(db, lambda: self.user, ""))
        self.client = self.app.test_client()
        self.listing = "a"*32
        db["user_nfts"].insert_one({"asset_id": "101", "listing_id": self.listing,
            "user_id": "1", "name": "Sample", "status": "market_locked", "list_price": 4.5,
            "list_token": "WAX", "collection": "alpha", "image": "ipfs://test", "private": "hidden"})
        db["tokens"].insert_one({"symbol": "WAX"})
        for owner in ("1", "2", "3"):
            db["wallets"].insert_one({"user_id": owner, "WAX": 10})
        runner = patch.object(market, "commit", lambda db, q: asyncio.run(
            transaction(db, lambda session: market.settle(db, q, session))))
        runner.start()
        self.addCleanup(runner.stop)

    def post(self, action="review", **data):
        return self.client.post("/api/nft-market/"+action, json=data or {"listing_id": self.listing},
            headers={"Origin": "http://localhost", "X-DCORE-Market": "1"})

    def balance(self, uid):
        return self.db["wallets"].find_one({"user_id": uid})["WAX"]

    def test_public_and_private(self):
        self.user = None
        result = self.client.get("/api/nft-market").get_json()
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["img"], "https://ipfs.io/ipfs/test")
        self.assertNotIn("user_id", result["items"][0])
        self.assertNotIn("hidden", str(result))
        self.assertEqual(self.post().status_code, 401)
        self.db["nft_config"].insert_one({"_id":"blocked_collections", "collections":["alpha"]})
        self.assertEqual(self.client.get("/api/nft-market").get_json()["total"], 0)

    def test_confirm_once_against_another_buyer(self):
        quote = self.post().get_json()["quote"]
        self.user["user_id"] = "3"
        competing = self.post().get_json()["quote"]
        self.assertEqual(self.post("buy", quote=quote).status_code, 403)
        self.user["user_id"] = "2"
        sale = self.post("buy", quote=quote, price=0, buyer="3")
        self.assertEqual(sale.status_code, 200)
        self.assertEqual(self.post("buy", quote=quote).get_json(), sale.get_json())
        self.user["user_id"] = "3"
        self.assertEqual(self.post("buy", quote=competing).status_code, 409)
        self.assertEqual([self.balance(str(i)) for i in range(1,4)], [14.5, 5.5, 10])
        row = self.db["user_nfts"].find_one({})
        self.assertEqual(row["user_id"], "2")
        self.assertEqual(row["status"], "deposited")
        self.assertNotIn("listing_id", row)
        self.assertEqual(row["nft_history"][0]["receipt"], sale.get_json()["receipt"])
        self.assertEqual(self.db["transactions"].count_documents({}), 1)
        self.assertEqual(self.db["nft_role_refresh"].find_one({})["users"], ["2", "1"])

    def test_origin_self_tamper_and_change(self):
        self.assertEqual(self.client.post("/api/nft-market/buy", json={},
            headers={"Origin":"https://wrong.example", "X-DCORE-Market":"1"}).status_code, 403)
        self.user["user_id"] = "1"
        self.assertEqual(self.post().status_code, 409)
        self.user["user_id"] = "2"
        quote = self.post().get_json()["quote"]
        self.assertEqual(self.post("buy", quote="invalid").status_code, 409)
        self.db["user_nfts"].update_one({}, {"$set":{"list_price":5}})
        self.assertEqual(self.post("buy", quote=quote).status_code, 409)
        self.assertEqual(self.balance("2"), 10)

    def test_insufficient_and_expired(self):
        quote = self.post().get_json()["quote"]
        self.db["wallets"].update_one({"user_id":"2"}, {"$set":{"WAX":1}})
        self.assertEqual(self.post("buy", quote=quote).status_code, 409)
        self.db["wallets"].update_one({"user_id":"2"}, {"$set":{"WAX":10}})
        with patch("itsdangerous.timed.TimestampSigner.get_timestamp", return_value=4102444800):
            self.assertEqual(self.post("buy", quote=quote).status_code, 409)
        self.assertEqual(self.balance("2"), 10)

    def test_receipt_failure_rolls_back(self):
        quote = self.post().get_json()["quote"]
        with patch.object(self.db["transactions"], "insert_one", side_effect=OperationFailure("offline")):
            self.assertEqual(self.post("buy", quote=quote).status_code, 503)
        self.assertEqual(self.balance("1"), 10)
        self.assertEqual(self.balance("2"), 10)
        self.assertEqual(self.db["user_nfts"].find_one({})["status"], "market_locked")
        self.assertFalse(self.db["nft_role_refresh"].find_one({}))
