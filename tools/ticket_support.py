"""Private handoff summaries and owner-scoped operation lookup."""
import re
import discord


REPLIES = {
    "deposit": {
        "trace": "Please share the network, token and public transaction hash. Never send your recovery phrase.",
        "confirmations": "We are checking network confirmations. Keep the original receipt and avoid sending a second deposit.",
    },
    "withdraw": {
        "pending": "We are checking your withdrawal status. Please do not repeat the withdrawal while it is pending.",
        "receipt": "Open /ticket receipts and link your withdrawal using /ticket operation. Never send a private key.",
    },
    "nft": {
        "purchase": "Please link your purchase from /ticket receipts and share the asset ID. We will check delivery.",
        "inventory": "Check /nft balance and the active listings in /nft market. Tell us which asset is missing.",
    },
    "general": {
        "details": "Which command did you run, what did you expect and what happened? Remove secrets from screenshots.",
        "handoff": "Another moderator will review the case. Please keep updates in this ticket.",
    },
}


def lookup(db, uid, reference):
    if not reference or len(reference) > 100:
        return
    if reference.startswith("nft-"):
        row = db["transactions"].find_one({"type": "nft_sale", "from": str(uid), "tx_hash": reference[4:]})
        if row:
            return {"kind": "nft", "network": "DCORE", "amount": row["amount"], "token": row["token"],
                    "status": row["status"], "assets": row.get("asset_ids", [])}
        return
    return db["wallet_operation_receipts"].find_one({"user_id": str(uid), "_id": reference})


def describe(row):
    ids = ", ".join(map(str, row.get("assets", [])))[:160]
    status = "reversed" if row.get("reversed_by") else row["status"]
    return (f'{row["kind"]} · {row["amount"]} {row["token"]} · {row["network"]} · {status}'
            + (f" · NFT {ids}" if ids else ""))


def excerpt(text):
    text = " ".join(str(text or "").split())
    if re.search(r"password|seed phrase|private key|recovery phrase|contraseña|frase semilla", text, re.I):
        return "[sensitive message omitted]"
    return discord.utils.escape_markdown(re.sub(r"https?://\S+|\S{40,}", "[reference]", text))[:235]


async def summary(channel, ticket):
    lines = [f'**{ticket.get("category", "general")}** · {excerpt(ticket.get("reason")) or "No intake"}']
    try:
        messages = [m async for m in channel.history(limit=100) if not m.author.bot and m.content]
    except discord.HTTPException:
        return lines[0] + "\nHistory unavailable. Check Read Message History."
    lines.append(f"{len(messages)} messages with text · {len({m.author.id for m in messages})} participants")
    owner = ticket["user_id"]
    for label, subset in (("Requester", [m for m in messages if str(m.author.id) == owner]),
                          ("Others", [m for m in messages if str(m.author.id) != owner])):
        if subset:
            lines.append(f"Latest · {label} · {excerpt(subset[0].content)}")
    question = next((m for m in messages if "?" in m.content), None)
    if question:
        lines.append("Latest question · " + excerpt(question.content))
    lines.append("Awaiting staff" if ticket.get("awaiting_staff_response") else "Staff has responded")
    return "\n".join(lines)
