"""Offline release checks across Discord controls, persistent state and providers."""
import asyncio
from datetime import datetime, timedelta, timezone
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from cogs.giveaway import Giveaway, GiveawayAction
from cogs.nft import NFTWallet
from economy_fakes import Collection, MISSING, get
from tools.holder_roles import HolderRoles


TOKENS = [{"symbol": "NOVO", "precision": 4}]


def pipeline_value(value, row):
    """Evaluate the Mongo expressions used by the two settlement pipelines."""
    if isinstance(value, str) and value.startswith("$"):
        field = get(row, value[1:])
        return None if field is MISSING else field
    if isinstance(value, list):
        return [pipeline_value(item, row) for item in value]
    if not isinstance(value, dict):
        return value
    operation, arguments = next(iter(value.items()))
    if operation == "$literal":
        return arguments
    if operation == "$cond":
        condition, success, failure = arguments
        return pipeline_value(success if pipeline_value(condition, row) else failure, row)
    left, right = pipeline_value(arguments, row)
    match operation:
        case "$ifNull":
            return left if left is not None else right
        case "$eq":
            return left == right
        case "$gte":
            return left >= right
        case "$in":
            return left in right
        case "$subtract":
            return left - right
        case "$add":
            return left + right
        case "$setDifference":
            return [item for item in left if item not in right]
        case "$setUnion":
            return list(dict.fromkeys(left + right))
        case _:
            raise AssertionError(f"Unsupported Mongo test expression: {operation}")


class ReleaseCollection(Collection):
    def __init__(self):
        super().__init__()
        self.lock = RLock()

    def find(self, query=None, projection=None, **kwargs):
        with self.lock:
            return super().find(query, projection, **kwargs)

    def distinct(self, field, query):
        return list({row[field] for row in self.find(query) if field in row})

    def update_one(self, query, update, upsert=False, **kwargs):
        with self.lock:
            if isinstance(update, list):
                for stage in update:
                    row = self.find_one(query)
                    if row is None and not upsert:
                        return super().update_one(query, {}, **kwargs)
                    values = {key: pipeline_value(value, row or {}) for key, value in stage["$set"].items()}
                    result = super().update_one(query, {"$set": values}, upsert=upsert, **kwargs)
                return result
            original = self.find_one(query) if "$push" in update or "$unset" in update else None
            normal = {name: values for name, values in update.items() if name not in ("$push", "$unset")}
            result = super().update_one(query, normal, upsert=upsert, **kwargs)
            if original is not None:
                row = self.docs[original["_id"]]
                for key, value in update.get("$push", {}).items():
                    row.setdefault(key, []).append(value)
                for key in update.get("$unset", {}):
                    row.pop(key, None)
                result.modified_count = int(row != original)
            return result

    def find_one_and_update(self, query, update, **kwargs):
        with self.lock:
            return super().find_one_and_update(query, update, **kwargs)


class ReleaseDatabase(dict):
    def __missing__(self, key):
        self[key] = ReleaseCollection()
        return self[key]

def offline_bot(db, **methods):
    return SimpleNamespace(db=db, wallets_collection=db["wallets"], transactions_collection=db["transactions"],
                           tokens=TOKENS, **methods)


def discord_click(user_id, client=None):
    return SimpleNamespace(
        user=SimpleNamespace(id=user_id, bot=False),
        client=client,
        response=SimpleNamespace(defer=AsyncMock(), edit_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )


class ReleaseFlows(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = ReleaseDatabase()

    def wallet(self, user_id, amount):
        self.db["wallets"].insert_one({"_id": str(user_id), "user_id": str(user_id), "NOVO": amount})

    def amount(self, user_id):
        return self.db["wallets"].find_one({"user_id": str(user_id)})["NOVO"]

    async def test_nft_two_confirmations_charge_and_settle_once(self):
        self.wallet(42, 50)
        self.wallet(99, 0)
        cog = object.__new__(NFTWallet)
        cog.bot, cog.wallets, cog.user_nfts = offline_bot(self.db), self.db["wallets"], self.db["user_nfts"]
        cog._sync_user_nft_roles, cog._notify_sale, cog._log_nft_sale = AsyncMock(), AsyncMock(), AsyncMock()
        cog.user_nfts.insert_one({"_id": "asset", "asset_id": "100", "user_id": "99", "name": "Release NFT",
                                  "status": "market_locked", "listed_at": "2026-01-01T00:00:00+00:00",
                                  "listing_id": "listing", "list_price": 8, "list_token": "NOVO"})
        confirmations = asyncio.Queue()
        messages = [SimpleNamespace(edit=AsyncMock()) for _ in range(2)]

        def buyer_context(message):
            async def send(*, embed, view, ephemeral):
                self.assertTrue(ephemeral)
                await confirmations.put(view)
                return message

            return SimpleNamespace(author=SimpleNamespace(id=42), guild=SimpleNamespace(id=7),
                                   channel=SimpleNamespace(id=10), send=send)

        with patch("cogs.nft.get_token_price", AsyncMock(return_value=None)), \
             patch("tools.event_webhooks.dispatch_event", AsyncMock()) as webhook:
            purchases = [asyncio.create_task(NFTWallet.nft_buy.callback(cog, buyer_context(message), "100"))
                         for message in messages]
            try:
                first = await asyncio.wait_for(confirmations.get(), 5)
                second = await asyncio.wait_for(confirmations.get(), 5)
                await asyncio.gather(first.confirm.callback(discord_click(42)), second.confirm.callback(discord_click(42)))
                await asyncio.wait_for(asyncio.gather(*purchases), 5)
            finally:
                for purchase in purchases:
                    purchase.cancel()
                await asyncio.gather(*purchases, return_exceptions=True)

        self.assertEqual((self.amount(42), self.amount(99)), (42, 8))
        asset = cog.user_nfts.find_one({"_id": "asset"})
        self.assertEqual((asset["status"], asset["user_id"]), ("deposited", "42"))
        self.assertNotIn("purchase", asset)
        self.assertEqual([entry["kind"] for entry in asset["nft_history"]], ["sale"])
        self.assertEqual(len(self.db["transactions"].find({"type": "nft_sale", "amount": 8})), 1)
        failures = [message.edit.call_args.kwargs["content"] for message in messages
                    if message.edit.call_args.kwargs["content"]]
        self.assertEqual(len(failures), 1)
        self.assertIn("Nothing was charged", failures[0])
        webhook.assert_awaited_once()

    async def test_open_giveaway_accepts_entries_and_pays_once_after_restart(self):
        self.wallet(1, 20)
        self.wallet(2, 0)
        self.wallet(3, 0)
        giveaway_id = "a" * 32
        message = SimpleNamespace(id=55, edit=AsyncMock())
        channel = SimpleNamespace(id=10, send=AsyncMock(return_value=message), get_partial_message=Mock(return_value=message))

        def start_process():
            bot = offline_bot(self.db, is_ready=lambda: True, get_channel=lambda _: channel,
                              get_partial_messageable=lambda _: channel)
            worker = Giveaway(bot)
            bot.get_cog = Mock(return_value=worker)
            return bot, worker

        async def click_old_button(component, user_id, bot):
            click = discord_click(user_id, bot)
            match = component.template.fullmatch(component.custom_id)
            self.assertIsNotNone(match)
            button = await GiveawayAction.from_custom_id(click, component.item, match)
            await button.callback(click)

        class Clock(datetime):
            current = datetime(2026, 1, 1, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz=None):
                return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

        with patch("cogs.giveaway.datetime", Clock), patch("cogs.giveaway.get_token_price", AsyncMock(return_value=0)):
            original_bot, original = start_process()
            context = SimpleNamespace(author=SimpleNamespace(id=1), channel=channel, guild=SimpleNamespace(id=7),
                                      send=AsyncMock())
            await original.start_giveaway(context, "NOVO", 10, 2, 10, giveaway_id)
            join, end = channel.send.call_args.kwargs["view"].children
            await click_old_button(join, 2, original_bot)
            self.assertEqual(self.amount(1), 10)
            self.assertEqual(original.records.find_one({"_id": giveaway_id})["joined"], ["2"])

            restarted_bot, restarted = start_process()
            Clock.current += timedelta(minutes=1)
            await restarted.reconcile()
            self.assertEqual(restarted.records.find_one({"_id": giveaway_id})["state"], "open")
            await click_old_button(join, 3, restarted_bot)
            await click_old_button(end, 1, restarted_bot)
            await restarted.reconcile()
            self.assertEqual(restarted.records.find_one({"_id": giveaway_id})["state"], "settling")
            await restarted.reconcile()
            await restarted.reconcile()

        final = restarted.records.find_one({"_id": giveaway_id})
        self.assertEqual(final["state"], "completed")
        self.assertEqual(set(final["winners"]), {"2", "3"})
        self.assertEqual((self.amount(1), self.amount(2), self.amount(3)), (10, 5, 5))
        self.assertEqual(len(self.db["transactions"].find({"type": "giveaway"})), 3)
        channel.send.assert_awaited_once()

    async def test_holder_sweep_preserves_role_during_alcor_failure_and_retries(self):
        self.db["alcor_guild_roles"].insert_one({"_id": "1:7", "guild_id": "1", "role_id": "10",
                                               "pool_id": 7, "min_usd": 100})
        self.db["novo_passports"].insert_one({"_id": "42", "wax_account": "waxwallet.wam", "verified": True})

        class Role(SimpleNamespace):
            def __lt__(self, other):
                return self.id < other.id

        role = Role(id=10, name="Liquidity", managed=False, is_default=lambda: False,
                    permissions=SimpleNamespace(administrator=False))
        member = SimpleNamespace(id=42, bot=False, display_name="Member", roles=[role],
                                 add_roles=AsyncMock(), remove_roles=AsyncMock())
        role.members = [member]
        guild = SimpleNamespace(id=1, get_member=lambda _: member, get_role=lambda _: role,
                                me=SimpleNamespace(guild_permissions=SimpleNamespace(manage_roles=True), top_role=Role(id=20)))
        service = HolderRoles(offline_bot(self.db, get_guild=lambda _: guild), None)
        response = SimpleNamespace(status=503, json=AsyncMock(return_value=[]))
        request = AsyncMock()
        request.__aenter__.return_value = response
        session = SimpleNamespace(closed=False, get=Mock(return_value=request))
        clock = Mock(return_value=1000)

        with patch("tools.holder_roles.aiohttp.ClientSession", return_value=session), \
             patch("tools.holder_roles.time", SimpleNamespace(monotonic=clock)):
            await service.sweep()
            row = self.db["holder_verifications"].find_one({"guild_id": "1", "user_id": "42"})
            self.assertEqual((row["state"], row["reason"]), ("unknown", "api_unavailable"))
            member.remove_roles.assert_not_awaited()
            member.add_roles.assert_not_awaited()

            clock.return_value = 4600
            response.status = 200
            await service.sweep()

        member.remove_roles.assert_awaited_once()
        response.json.assert_awaited_once()
        row = self.db["holder_verifications"].find_one({"guild_id": "1", "user_id": "42"})
        self.assertEqual((row["state"], row["reason"]), ("removed", "no_open_liquidity"))


if __name__ == "__main__":
    unittest.main()
