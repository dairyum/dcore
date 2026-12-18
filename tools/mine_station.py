"""Private controls for the expedition. Personal themes have no token value."""
import asyncio
from pathlib import Path

import discord

from tools.mine_expedition import LOOT, PRESTIGE, GOAL
from tools.nft_actions import confirm, interaction_context

ART = Path(__file__).resolve().parents[1] / "assets" / "mine-stations"
SCENES = {
    "geode": "Geode · copper rig, cyan lamps & scout",
    "frostline": "Frostline · ice drill & penguin",
    "aurum": "Aurum · golden rig & trophy gallery",
    "classic": "Workshop · installed hardware & decor",
}


def team_text(count):
    if count >= GOAL:
        return f"**+25% XP active** · {count} blocks · ends at 00:00 UTC"
    return f"**{count}/{GOAL} blocks** · unlock +25% mining XP for this server until 00:00 UTC"


def expedition_tier(blocks):
    return ("Scout", "Digger", "Surveyor", "Foreman", "Deep miner", "Master")[min(5, blocks // 10)]


def station_info(embed, record):
    finds = record.get("finds", {})
    if all(finds.get(key) for key in LOOT):
        embed.description = ((embed.description or "") + "\n**Master collector** · Complete expedition set").strip()
    blocks = record.get("expedition", 0)
    tier = expedition_tier(blocks)
    embed.add_field(name=f"Prestige {record.get('prestige', 0)} · {tier}",
        value=f"{blocks}/{PRESTIGE} expedition blocks · {record.get('shields', 0)}/3 shields · "
              f"{record.get('workshop_credits', 0)} workshop credits", inline=False)
    embed.add_field(name="Collection", value=" · ".join(f"{label} ×{finds.get(key, 0)}"
                    for key, label in LOOT.items()), inline=False)
    embed.add_field(name="Station", value=SCENES.get(record.get("station"), SCENES["geode"]), inline=False)


def change_station(collection, uid, action, prestige):
    query = {"user_id": uid}
    update = {}
    if action == "prestige":
        query["expedition"] = {"$gte": PRESTIGE}
        if prestige:
            query["prestige"] = prestige
        else:
            query["$or"] = [{"prestige": 0}, {"prestige": {"$exists": False}}]
        update = {"$inc": {"prestige": 1}, "$set": {"expedition": 0, "station": "aurum"}}
    elif action == "craft":
        query.update(frostline={"$ne": True}, workshop_credits={"$gte": 10})
        update = {"$inc": {"workshop_credits": -10}, "$set": {"frostline": True, "station": "frostline"}}
    elif action == "shield":
        query.update(workshop_credits={"$gte": 5}, shields={"$lt": 3})
        update = {"$inc": {"workshop_credits": -5, "shields": 1}}
    elif action in SCENES:
        if action == "frostline":
            query["frostline"] = True
        if action == "aurum":
            query["prestige"] = {"$gte": 1}
        update = {"$set": {"station": action}}
    else:
        return False
    result = collection.update_one(query, update, upsert=action in ("classic", "geode"))
    return bool(result.matched_count or getattr(result, "upserted_id", None) is not None)


class StationView(discord.ui.View):
    def __init__(self, cog, uid, record):
        super().__init__(timeout=180)
        self.cog, self.uid = cog, uid
        self.prestige = record.get("prestige", 0)
        credits = record.get("workshop_credits", 0)
        for scene in SCENES:
            locked = (scene == "aurum" and not self.prestige) or (scene == "frostline" and not record.get("frostline"))
            self.option(scene, SCENES[scene].split(" · ")[0], locked or scene == record.get("station", "geode"), 0)
        if not record.get("frostline"):
            self.option("craft", "Unlock Frostline · 10 credits", credits < 10, 1)
        self.option("shield", "Shield · 5 credits", credits < 5 or record.get("shields", 0) >= 3, 1)
        self.option("prestige", "Prestige", record.get("expedition", 0) < PRESTIGE, 1)

    async def interaction_check(self, interaction):
        if str(interaction.user.id) == self.uid:
            return True
        await interaction.response.send_message("Open your own /minedash.", ephemeral=True)
        return False

    def option(self, action, label, disabled, row):
        button = discord.ui.Button(label=label, disabled=disabled, row=row,
            style=discord.ButtonStyle.primary if row else discord.ButtonStyle.secondary)

        async def click(interaction):
            await interaction.response.defer(ephemeral=True, thinking=True)
            ctx = interaction_context(interaction)
            if action == "prestige" and not await confirm(ctx, discord.Embed(
                title=f"Start prestige {self.prestige + 1}?",
                description="Reset this expedition to 0 blocks and equip Aurum permanently. "
                            "Keep tokens, lifetime blocks, XP, streak, collection, upgrades and rankings.")):
                return
            ok = await asyncio.to_thread(change_station, self.cog.bot.mining_collection, self.uid, action, self.prestige)
            if not ok:
                await ctx.send("Requirements changed. Reopen your station.", ephemeral=True)
                return
            self.stop()
            await open_station(ctx, self.cog)

        button.callback = click
        self.add_item(button)


async def open_station(ctx, cog):
    from tools.mine_decor import room_decorations
    from tools.mine_panels import draw_station, send_panel
    from tools.nft_gallery import GALLERY_COLOR

    uid = str(ctx.author.id)
    record, progress = await cog.room_progress(uid)
    embed = discord.Embed(title="DCORE · Station & prestige", color=GALLERY_COLOR,
        description="Critical blocks grant 5 cosmetic credits while the daily pool lasts. "
                    "Unlock Frostline for 10 credits or prestige after 50 blocks for Aurum. "
                    "Use Workshop to see equipped decorations.")
    details = embed.copy()
    station_info(details, record)
    await send_panel(ctx, embed, details, "dcore-station.jpg", draw_station, ctx.author.display_name,
                     record.get("upgrades") or {}, record, room_decorations(record, progress),
                     ephemeral=True, view=StationView(cog, uid, record))
