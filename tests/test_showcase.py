from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

from cogs.showcase import GalleryView, NFTShowcase, ownership_version
from economy_fakes import Database
from social_fakes import Cursor


EXHIBITION = "a" * 32
GUILD = 12345
CHANNEL = 4321
OWNER = 341
ASSET = "1099512000000"


def scope(guild_id=GUILD, *, visible=True):
    channel = NS(id=CHANNEL, permissions_for=lambda _: NS(view_channel=visible))
    return NS(id=guild_id, channels=[channel], threads=[],
              get_channel_or_thread=lambda channel_id: channel if channel_id == CHANNEL else None)


class ShowcaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db = Database()
        self.cog = NFTShowcase(NS(db=db))
        self.row = {"_id": EXHIBITION, "guild_id": str(GUILD), "channel_id": str(CHANNEL),
                    "owner_id": "9", "title": "Holiday gallery", "state": "open"}
        self.cog.exhibitions.insert_one(self.row)
        self.asset = {"asset_id": ASSET, "user_id": str(OWNER), "name": "Winter Star",
                      "status": "deposited", "collection": "winterstars",
                      "image": "https://example.com/winter.png", "list_price": 999,
                      "nft_history": [{"kind": "deposit", "from": None, "to": str(OWNER), "at": "1"}]}
        self.cog.inventory.insert_one(self.asset)

    def test_only_opted_in_nfts_appear_and_nfts_are_never_mutated(self):
        before = self.cog.inventory.find_one({"asset_id": ASSET})
        self.assertIsNone(self.cog.entries.find_one({}))
        self.assertIn("currently own", self.cog.submit(self.row, ASSET, "someone else"))
        self.assertIn("on display", self.cog.submit(self.row, ASSET, str(OWNER)))
        self.assertIn("on display", self.cog.submit(self.row, ASSET, str(OWNER)))
        submissions = list(self.cog.entries.find({}))
        self.assertEqual(len(submissions), 1)
        self.assertEqual(self.cog.visible(submissions)[0][1], before)
        self.assertEqual(self.cog.inventory.find_one({"asset_id": ASSET}), before)

    def test_showcase_hides_transferred_withdrawn_and_reacquired_assets(self):
        self.cog.submit(self.row, ASSET, str(OWNER))
        entries = list(self.cog.entries.find({}))
        self.cog.inventory.update_one({"asset_id": ASSET}, {"$set": {"status": "withdraw_pending"}})
        self.assertFalse(self.cog.visible(entries))
        self.cog.inventory.update_one({"asset_id": ASSET}, {"$set": {"status": "deposited", "user_id": "999"}})
        self.assertFalse(self.cog.visible(entries))
        self.cog.inventory.update_one({"asset_id": ASSET}, {"$set": {
            "user_id": str(OWNER), "nft_history": [*self.asset["nft_history"],
                {"kind": "gift", "from": "999", "to": str(OWNER), "at": "2"}],
        }})
        self.assertFalse(self.cog.visible(entries), "An earlier opt-in cannot reappear after a transfer.")
        self.cog.submit(self.row, ASSET, str(OWNER))
        self.assertTrue(self.cog.visible(list(self.cog.entries.find({}))))

    def test_legacy_ownership_and_integer_asset_ids(self):
        asset = {"_id": "legacy", "asset_id": int(ASSET) + 1, "owner": OWNER, "status": "claimed"}
        self.cog.inventory.insert_one(asset)
        self.assertIn("on display", self.cog.submit(self.row, str(asset["asset_id"]), str(OWNER)))
        self.assertIsNone(ownership_version({**asset, "user_id": "999"}, str(OWNER)))
        self.assertIsNone(ownership_version({**asset, "status": "pending_claim"}, str(OWNER)))

    def test_concurrent_close_cleans_up_an_in_flight_submission(self):
        with patch.object(self.cog.exhibitions, "find_one", side_effect=[self.row, None]):
            self.assertIn("closed", self.cog.submit(self.row, ASSET, str(OWNER)))
        self.assertIsNone(self.cog.entries.find_one({}))

    async def test_gallery_scope_is_checked_for_each_read(self):
        owner = NS(id=OWNER)
        self.assertIsNone(await self.cog.lookup(scope(GUILD + 1), owner, EXHIBITION))
        self.assertIsNone(await self.cog.lookup(scope(visible=False), owner, EXHIBITION))
        self.assertIsNotNone(await self.cog.lookup(scope(), owner, EXHIBITION))
        self.cog.exhibitions.update_one({"_id": EXHIBITION}, {"$set": {"state": "closed"}})
        self.assertIsNone(await self.cog.lookup(scope(), owner, EXHIBITION))

    async def test_only_the_exhibitor_can_remove_even_after_close(self):
        self.cog.submit(self.row, ASSET, str(OWNER))
        self.cog.exhibitions.update_one({"_id": EXHIBITION}, {"$set": {"state": "closed"}})
        ctx = NS(author=NS(id=999), guild=scope(), defer=AsyncMock(), send=AsyncMock())
        await NFTShowcase.remove.callback(self.cog, ctx, EXHIBITION, ASSET)
        self.assertIsNotNone(self.cog.entries.find_one({}))
        ctx.author.id, ctx.guild = OWNER, None
        await NFTShowcase.remove.callback(self.cog, ctx, EXHIBITION, ASSET)
        self.assertIsNone(self.cog.entries.find_one({}))
        self.assertIsNotNone(self.cog.inventory.find_one({"asset_id": ASSET}))

    async def test_viewer_shows_art_and_refreshes_against_live_submissions(self):
        self.cog.submit(self.row, ASSET, str(OWNER))
        member = NS(id=OWNER)
        view = GalleryView(self.cog, EXHIBITION, OWNER)
        with patch.object(Cursor, "__enter__", lambda self: iter(self), create=True), \
             patch.object(Cursor, "__exit__", lambda *args: None, create=True):
            card = await view.render(scope(), member)
            self.assertEqual(card.image.url, "https://example.com/winter.png")
            self.assertNotIn("999", repr(card.to_dict()))
            self.cog.entries.delete_one({"asset_id": ASSET})
            refreshed = await view.render(scope(), member)
        self.assertIsNone(refreshed.image.url)
        self.assertEqual(refreshed.description, "There are no NFTs on display yet.")

    async def test_expired_viewer_clears_the_displayed_piece(self):
        view = GalleryView(self.cog, EXHIBITION, OWNER)
        view.message = NS(edit=AsyncMock())
        await view.on_timeout()
        arguments = view.message.edit.await_args.kwargs
        self.assertIsNone(arguments["view"])
        self.assertIsNone(arguments["embed"].image.url)
        self.assertEqual(arguments["embed"].title, "Exhibition viewer expired")


if __name__ == "__main__":
    unittest.main()
