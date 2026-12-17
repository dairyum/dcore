"""Filtered, owner-scoped transaction history."""
import asyncio
import csv
import io
import math
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import discord
from bson.decimal128 import Decimal128
from pymongo.errors import PyMongoError
from tools.operation_receipts import explorer_url


CSV_MAX_BYTES = 8 * 1024 * 1024
CSV_MAX_ROWS = 50_000
CSV_HEADERS = ("timestamp_utc", "type", "token", "amount", "network", "status",
               "transaction_id", "operation_reference", "received_token", "received_amount")
CSV_FIELDS = ("_id", "type", "token", "amount", "blockchain", "network", "status", "tx_hash",
              "tx_id", "transaction_id", "operation_id", "from_token", "from_amount", "to_token", "to_amount")


class HistoryExportTooLarge(ValueError):
    pass


def history_query(user_id, token=None, kind=None, since=None, until=None):
    query = {"user_id": str(user_id)}
    if kind:
        query["type"] = kind.strip().lower()
    if token:
        symbol = token.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,12}", symbol):
            raise ValueError("Enter a valid token symbol.")
        query["$or"] = [{"token": symbol}, {"token.symbol": symbol}]
        if not kind or query["type"] in ("swap", "swap_refund"):
            query["$or"].extend([{"from_token": symbol}, {"to_token": symbol}])
    dates = {}
    for label, value, operator in (("since", since, "$gte"), ("until", until, "$lt")):
        if value:
            try:
                parsed = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                raise ValueError("Use YYYY-MM-DD for dates (UTC).") from None
            dates[operator] = parsed + timedelta(days=1) if label == "until" else parsed
    if "$gte" in dates and "$lt" in dates and dates["$gte"] >= dates["$lt"]:
        raise ValueError("The start date must not be after the end date.")
    if dates:
        query["$expr"] = {"$and": [
            {operator: [history_date(), value]} for operator, value in dates.items()
        ] + [{"$ne": [history_date(), None]}]}
    return query


def history_date():
    return {"$convert": {"input": "$timestamp", "to": "date", "onError": None, "onNull": None}}


def token_symbol(row):
    token = row.get("token") or row.get("from_token", "")
    return str(token.get("symbol", "") if isinstance(token, dict) else token)[:20]


def amount_text(row):
    try:
        amount = float(row.get("amount", row.get("from_amount", 0)))
        return f"{amount:,.8f}".rstrip("0").rstrip(".") if math.isfinite(amount) else "Unknown"
    except (TypeError, ValueError):
        return "Unknown"


def history_csv_text(value):
    text = "" if value is None else str(value)
    first = text.lstrip(" \t\r\n\v\f\ufeff")
    if text.startswith(("\t", "\r", "\n")) or first.startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + text
    return text


def history_csv_amount(value):
    if value is None:
        return ""
    try:
        parsed = value.to_decimal() if isinstance(value, Decimal128) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        return ""
    return str(parsed) if parsed.is_finite() else ""


def history_transaction(row):
    return row.get("tx_id") or row.get("transaction_id") or row.get("tx_hash")


def history_network(row):
    token = row.get("token")
    network = row.get("blockchain") or row.get("network")
    if not network and isinstance(token, dict):
        network = token.get("blockchain") or token.get("network")
    # Historical Alcor journal entries identify their WAX pool but omit the network.
    if not network and row.get("pool_id") and row.get("type") in ("swap", "swap_refund"):
        network = "wax"
    return network


def history_csv(collection, query, max_bytes, max_rows=CSV_MAX_ROWS):
    """Stream the filtered ledger into one bounded UTF-8 CSV."""
    timestamp, fields = "__history_at", {field: 1 for field in (*CSV_FIELDS, "pool_id", "timestamp")}
    pipeline = [
        {"$match": query}, {"$project": fields}, {"$addFields": {timestamp: history_date()}},
        {"$sort": {timestamp: -1, "_id": -1}}, {"$limit": max_rows + 1},
    ]
    count = 0
    with io.TextIOWrapper(io.BytesIO(), encoding="utf-8-sig", newline="", write_through=True) as output:
        writer = csv.writer(output, quoting=csv.QUOTE_ALL)
        writer.writerow(CSV_HEADERS)
        with collection.aggregate(pipeline, allowDiskUse=True, batchSize=250, maxTimeMS=15_000) as cursor:
            for row in cursor:
                count += 1
                if count > max_rows:
                    raise HistoryExportTooLarge
                date = row.get(timestamp)
                if isinstance(date, datetime):
                    date = date.replace(tzinfo=timezone.utc) if date.tzinfo is None else date.astimezone(timezone.utc)
                kind = row.get("type")
                received = kind == "swap"
                writer.writerow((
                    date.isoformat() if isinstance(date, datetime) else "", history_csv_text(kind),
                    history_csv_text(token_symbol(row)), history_csv_amount(row.get("amount", row.get("from_amount"))),
                    history_csv_text(history_network(row)), history_csv_text(row.get("status")),
                    history_csv_text(history_transaction(row)), history_csv_text(row.get("operation_id") or row.get("_id")),
                    history_csv_text(row.get("to_token")) if received else "",
                    history_csv_amount(row.get("to_amount")) if received else "",
                ))
                if output.buffer.tell() > max_bytes:
                    raise HistoryExportTooLarge
        return output.buffer.getvalue(), count


class FilteredHistoryView(discord.ui.View):
    def __init__(self, ctx, cog, query, page=1, per_page=5):
        super().__init__(timeout=300)
        self.ctx, self.cog, self.query = ctx, cog, query
        self.page, self.per_page = max(1, page), per_page
        self.lock = asyncio.Lock()
        self.export_lock = asyncio.Lock()
        self.count = 0

    async def interaction_check(self, interaction):
        if interaction.user.id == self.ctx.author.id:
            return True
        await interaction.response.send_message("Open your own /balance_history.", ephemeral=True)
        return False

    async def download_csv(self, interaction):
        if not await self.interaction_check(interaction):
            return
        if self.export_lock.locked():
            await interaction.response.send_message("An export is already being prepared.", ephemeral=True)
            return
        async with self.export_lock:
            await interaction.response.defer(ephemeral=True, thinking=True)
            max_bytes = min(getattr(interaction, "filesize_limit", None) or CSV_MAX_BYTES, CSV_MAX_BYTES)
            try:
                data, count = await asyncio.to_thread(history_csv, self.cog.transactions_collection, self.query, max_bytes)
            except HistoryExportTooLarge:
                await interaction.followup.send(
                    "This export is too large. Narrow the date range or choose a token and try again.", ephemeral=True)
                return
            except PyMongoError:
                await interaction.followup.send(
                    "Transaction history is temporarily unavailable. Try exporting again shortly.", ephemeral=True)
                return
            if not count:
                await interaction.followup.send("No movements match these filters.", ephemeral=True)
                return
            with io.BytesIO(data) as buffer:
                file = discord.File(buffer, filename="dcore-transaction-history.csv")
                try:
                    await interaction.followup.send(f"Exported {count:,} matching movements.", file=file, ephemeral=True)
                except discord.HTTPException as exc:
                    if exc.status not in (403, 413):
                        raise
                    message = ("DCORE needs permission to attach files in this channel." if exc.status == 403 else
                               "Discord could not attach this export. Narrow the filters and try again.")
                    await interaction.followup.send(message, ephemeral=True)
                finally:
                    file.close()

    async def render(self):
        col = self.cog.transactions_collection
        self.count = await asyncio.to_thread(col.count_documents, self.query)
        pages = max(1, math.ceil(self.count / self.per_page))
        self.page = min(self.page, pages)
        rows = await asyncio.to_thread(lambda: list(col.aggregate([
            {"$match": self.query}, {"$addFields": {"__history_at": history_date()}},
            {"$sort": {"__history_at": -1, "_id": -1}},
            {"$skip": (self.page - 1) * self.per_page}, {"$limit": self.per_page},
        ])))
        embed = discord.Embed(title="Transaction History",
            description=f"Page {self.page}/{pages} · {self.count} matching movements", color=discord.Color.blurple())
        for row in rows:
            date = row.get("__history_at")
            when = date.strftime("%Y-%m-%d %H:%M UTC") if isinstance(date, datetime) else "Date unavailable"
            embed.add_field(name=f"{str(row.get('type', 'Movement')).title()} · {when}"[:256],
                value=f"**{amount_text(row)} {token_symbol(row)}**\n{str(row.get('description') or '')[:350]}", inline=False)
        if not rows:
            embed.description = "No movements match these filters."
        self.clear_items()
        for label, target in (("First", 1), ("Previous", self.page - 1), ("Next", self.page + 1), ("Last", pages)):
            button = discord.ui.Button(label=label, disabled=target < 1 or target > pages or target == self.page)
            async def move(interaction, target=target):
                await interaction.response.defer()
                async with self.lock:
                    self.page = target
                    updated = await self.render()
                    await interaction.edit_original_response(embed=updated, view=self)
            button.callback = move
            self.add_item(button)
        if rows:
            download = discord.ui.Button(label="Download CSV", style=discord.ButtonStyle.primary, row=0)
            download.callback = self.download_csv
            self.add_item(download)
            picker = discord.ui.Select(placeholder="Open movement details", row=1, options=[
                discord.SelectOption(label=f"{str(row.get('type', 'Movement'))[:25]} · {amount_text(row)} {token_symbol(row)}"[:100],
                                     value=str(index)) for index, row in enumerate(rows)
            ])
            async def detail(interaction):
                await interaction.response.defer(ephemeral=True, thinking=True)
                row = rows[int(interaction.data["values"][0])]
                current = await asyncio.to_thread(col.find_one, {"$and": [self.query, {"_id": row["_id"]}]})
                if not current:
                    await interaction.followup.send("That movement is no longer available.", ephemeral=True)
                    return
                card = discord.Embed(title="Movement details", color=discord.Color.blurple(),
                    description=f"**{amount_text(current)} {token_symbol(current)}**")
                fields = (("Type", current.get("type")), ("Status", current.get("status")),
                          ("Network", history_network(current)),
                          ("From", current.get("from")), ("To", current.get("to")),
                          ("Transaction", history_transaction(current)),
                          ("Details", current.get("description")))
                for name, value in fields:
                    if value is not None:
                        card.add_field(name=name, value=str(value)[:900] or "—", inline=False)
                view = discord.ui.View()
                url = explorer_url(history_network(current), history_transaction(current))
                if url:
                    view.add_item(discord.ui.Button(label="Open explorer", url=url))
                await interaction.followup.send(embed=card, view=view if view.children else None, ephemeral=True)
            picker.callback = detail
            self.add_item(picker)
        return embed
