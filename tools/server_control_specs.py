"""Allowlisted server-management actions shared by the website and bot worker."""
import math


def field(name, label, kind="text", required=True, **options):
    return {"name": name, "label": label, "type": kind, "required": required, **options}


ROLE = field("role", "Reward role", "role")
COLLECTION = field("collection_name", "WAX collection", default="novopangeaio", max_length=12)
POOL = field("pool_id", "Alcor WAX pool ID", "integer", min=1, max=9007199254740991)
SID = field("schedule_id", "Rain schedule", "schedule")
ACTIONS = {}


def action(key, section, label, command, fields, permissions=("manage_guild",), description=""):
    ACTIONS[key] = {"id": key, "section": section, "label": label, "command": command,
                    "fields": fields, "permissions": list(permissions), "description": description}


action("nft.set", "Holder roles", "Configure NFT holder role", "nft role set", [
    COLLECTION, ROLE, field("min_count", "Minimum NFTs", "integer", default=1, min=1, max=10000),
    field("template_id", "Template ID (optional)", required=False, pattern=r"[0-9]{1,20}"),
    field("source", "Where to check ownership", "choice", choices=["both", "wallet", "vault"], default="both")],
    ("manage_guild", "manage_roles"), "External wallets must be verified in the member's DCORE passport. Ownership is rechecked hourly. Choose Verified WAX wallet to require NFTs in that external account.")
action("nft.remove", "Holder roles", "Remove NFT holder rule", "nft role remove", [COLLECTION],
       ("manage_guild", "manage_roles"), "Stops managing the rule. Members keep their current roles.")
action("lp.set", "Holder roles", "Configure liquidity role", "lp_role set", [
    POOL, ROLE, field("min_usd", "Minimum principal in USD", "number", default=0, min=0, max=1000000000),
    field("in_range_only", "Count only positions in range", "boolean", default=False)],
    ("manage_guild", "manage_roles"), "Checks open WAX Alcor positions in the verified wallet hourly. Pending fees are excluded. The role is removed when the configured requirements are no longer met; API outages keep the current role until verification succeeds.")
action("lp.remove", "Holder roles", "Remove liquidity rule", "lp_role remove", [POOL],
       ("manage_guild", "manage_roles"), "Stops managing the rule. Members keep their current roles.")
action("security.save", "Protection", "Configure anti-raid", None, [
    field("enabled", "Enable anti-raid", "boolean", default=False),
    field("threshold", "Joins needed to trigger", "integer", default=8, min=2, max=1000),
    field("window", "Detection window in seconds", "integer", default=15, min=3, max=300),
    field("duration", "Lockdown duration in seconds", "integer", default=600, min=30, max=86400),
    field("alerts", "Alert channel", "channel", required=False),
    field("quarantine", "Quarantine role", "role", required=False)], ("administrator",),
    "Permissions and quarantine setup are checked before protection can be enabled.")
action("security.simulate", "Protection", "Simulate an arrival pattern", "antiraid simulate", [
    field("joins", "Number of joins", "integer", default=10, min=1, max=10000),
    field("seconds", "Seconds between first and last join", "integer", default=15, min=1, max=86400)],
    ("administrator",), "Shows a preview using evenly spaced arrivals.")
action("tickets.setup", "Support", "Configure tickets", "ticket setup", [
    field("category", "Private ticket category", "category"),
    field("support_role", "Support team role", "role"),
    field("log_channel", "Transcript channel", "channel", required=False)],
    description="Select the category and team allowed to handle tickets.")
action("tickets.panel", "Support", "Publish a ticket button", "ticket panel",
       [field("channel", "Publish in", "channel")], description="Posts a ticket-opening panel in the selected channel.")
action("tickets.sla", "Support", "Set unanswered-ticket alert", "ticket sla",
       [field("minutes", "Minutes before alert", "integer", default=60, min=1, max=10080)])
action("mining.set", "Economy", "Set server mining rewards", "mine_config", [
    field("token", "Reward token", "token"),
    field("min_reward", "Minimum reward", "number", min=0, max=1000000),
    field("max_reward", "Maximum reward", "number", min=0, max=1000000)], ("administrator",),
    "Rewards are paid from the bot vault when funds are available.")
action("mining.reset", "Economy", "Reset mining rewards", "mine_config_reset", [],
       ("administrator",), "Restores the global random mining reward configuration.")
action("prefix.set", "General", "Change command prefix", "prefix set",
       [field("new_prefix", "Prefix", max_length=5, pattern=r"[^\s]{1,5}")])
action("prefix.reset", "General", "Reset command prefix", "prefix reset", [])
action("rain.create", "Activity rain", "Create recurring activity rain", "rain_schedule create", [
    field("channel", "Activity channel", "channel"), field("token", "Reward token", "token"),
    field("amount_per_event", "Prize per round", "number", min=0.00000001, max=1000000),
    field("winners", "Winners", "integer", default=3, min=1, max=10),
    field("window_minutes", "Activity window in minutes", "integer", default=10, min=1, max=120),
    field("interval_minutes", "Minutes between rounds", "integer", default=60, min=5, max=10080),
    field("notify_role", "Role to notify", "role", required=False),
    field("reminder_minutes_before", "Reminder before close in minutes", "integer", required=False, min=1, max=119)],
    ("administrator",), "Uses the shared bot vault. The prize is divided among the most active members.")
for key, label in (("pause", "Pause future rounds"), ("resume", "Resume rounds"), ("cancel", "Cancel a rain schedule")):
    action(f"rain.{key}", "Activity rain", label, f"rain_schedule {key}", [SID], ("administrator",),
           "Pausing lets the currently open round finish normally." if key == "pause" else "")
action("rain.edit", "Activity rain", "Edit a schedule between rounds", "rain_schedule edit", [
    SID, field("amount", "Prize per round", "number", required=False, min=0.00000001, max=1000000),
    field("winners", "Winners", "integer", required=False, min=1, max=10),
    field("window_minutes", "Activity window in minutes", "integer", required=False, min=1, max=120),
    field("interval_minutes", "Minutes between rounds", "integer", required=False, min=5, max=10080)],
    ("administrator",))
action("rain.calendar", "Activity rain", "Check vault budget and upcoming rounds", "rain_schedule calendar", [],
       ("administrator",), "Shows current shared vault funding and the next scheduled rounds.")
action("store.setup", "NFT stores", "Configure and publish the server store", "nft store setup", [
    field("name", "Store name", max_length=100), field("channel", "Store channel", "channel"),
    field("banner", "HTTPS banner URL", required=False, max_length=400),
    field("featured", "Featured WAX collections, comma-separated", required=False, max_length=140)],
    description="Publishes a persistent View Store button for your community.")
action("shop.add", "Rewards shop", "Publish a community reward", "shop add", [
    field("name", "Product name", max_length=80),
    field("kind", "Reward type", "choice", choices=["role", "event", "nft"], default="role"),
    field("price", "Price per redemption", max_length=40), field("token", "Payment token", "token"),
    field("stock", "Stock", "integer", default=1, min=1, max=10000),
    field("role", "Role or event access role", "role", required=False),
    field("asset_id", "Your DCORE NFT asset ID", required=False, pattern=r"[0-9]{1,20}"),
    field("required_role", "Eligibility role", "role", required=False),
    field("rules", "Redemption rules", required=False, max_length=250)], ("manage_guild", "manage_roles"),
    "Payments go to the administrator who publishes the reward. An NFT must belong to that administrator.")
action("shop.remove", "Rewards shop", "Close a reward listing", "shop remove",
       [field("product_id", "Product", "product")], description="Releases an unsold NFT. Confirmed redemptions can still finish.")
action("shop.restock", "Rewards shop", "Restock a reward", "shop restock", [
    field("product_id", "Product", "product"),
    field("quantity", "Units to add", "integer", default=1, min=1, max=10000),
    field("asset_id", "Matching NFT asset ID (NFT rewards only)", required=False, pattern=r"[0-9]{1,20}")],
    description="Add stock to your own reward and notify subscribed members when it opens.")
GIVEAWAY_FIELDS = [
    field("post_channel", "Publish in", "channel"),
    field("token", "Prize token", "token"),
    field("amount", "Total prize", "number", min=0.00000001, max=1000000),
    field("winners", "Winners", "integer", default=1, min=1, max=50),
    field("duration", "Duration in minutes", "integer", default=10, min=1, max=1440),
    field("required_role", "Eligibility role", "role", required=False),
    field("min_days", "Minimum server membership days", "integer", default=0, min=0, max=3650),
    field("holder_collection", "Required WAX collection (optional)", required=False, max_length=12, pattern=r"[a-z1-5.]{1,12}"),
    field("min_nfts", "Minimum NFTs if a collection is required", "integer", default=1, min=1, max=10000),
]
action("giveaway.publish", "Giveaways", "Preview and publish a token giveaway", None, GIVEAWAY_FIELDS,
       ("administrator",), "Publishing reserves the prize from your DCORE wallet.")
MEMBER = field("member_id", "Discord member ID", pattern=r"[0-9]{15,22}")
action("preview.giveaway", "Giveaways", "Check giveaway eligibility", None, [*GIVEAWAY_FIELDS, MEMBER],
       ("administrator",))
action("preview.shop", "Rewards shop", "Check reward eligibility", None, [*ACTIONS["shop.add"]["fields"], MEMBER],
       ("manage_guild", "manage_roles"))
action("preview.rolemenu", "General", "Check role menu eligibility", None, [
    field("menu_id", "Role menu", pattern=r"[a-f0-9]{24}"), MEMBER,
    field("option_id", "Role option", required=False, pattern=r"[0-9]{15,22}"),
])
action("launch.create", "Launches", "Publish a launch countdown", "nft launch create", [
    field("post_channel", "Publish in", "channel"),
    field("name", "Launch name", max_length=100),
    field("starts", "Launch date with timezone", max_length=50, placeholder="2026-12-01T18:00:00-05:00"),
    field("price", "Announced price", max_length=100, placeholder="100 NOVO"),
    field("requirements", "Participation requirements", "textarea", max_length=500),
    field("url", "HTTPS project link", max_length=400),
    field("templates", "novopangeaio template IDs, comma-separated", required=False, max_length=420),
    field("advance_minutes", "Reminder before launch in minutes", "integer", default=60, min=1, max=10080),
    field("required_role", "Check-in role", "role", required=False)], description="Members can subscribe to a private reminder from the Discord card.")
action("launch.cancel", "Launches", "Cancel a launch and reminders", "nft launch cancel",
       [field("launch_id", "Launch", "launch")])
action("welcome.preview", "General", "Preview the welcome message", "welcome test", [],
       description="Returns the bot's welcome preview in this dashboard.")
action("verification.run", "Verifications", "Check holders now", None, [],
       ("manage_guild", "manage_roles"), "Queues this server's NFT and liquidity checks. Current holders are checked first.")
action("permissions.scan", "Bot permissions", "Check bot permissions", None, [],
       description="Inspects configured roles and channels and explains how to fix missing permissions.")
action("config.restore", "Configuration history", "Restore previous settings", None,
       [field("history_id", "History reference", pattern=r"[a-f0-9]{32}")],
       description="Restores the selected previous values after checking current settings and permissions.")


def validate_payload(action_id, payload):
    import re
    spec = ACTIONS.get(action_id)
    if not spec or not isinstance(payload, dict):
        raise ValueError("Unknown server action.")
    fields = {item["name"]: item for item in spec["fields"]}
    if set(payload) - set(fields):
        raise ValueError("Unexpected action fields.")
    result = {}
    for name, definition in fields.items():
        value = payload.get(name, definition.get("default"))
        if value is None or value == "":
            if definition["required"]:
                raise ValueError(f"{definition['label']} is required.")
            continue
        kind = definition["type"]
        if kind == "boolean":
            if not isinstance(value, bool):
                raise ValueError(f"{definition['label']} must be a checkbox value.")
        elif kind in ("integer", "number"):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{definition['label']} must be a finite number.")
            if kind == "integer" and value != int(value):
                raise ValueError(f"{definition['label']} must be a whole number.")
            value = int(value) if kind == "integer" else float(value)
            if value < definition["min"] or value > definition["max"]:
                raise ValueError(f"{definition['label']} is outside the allowed range.")
        else:
            if not isinstance(value, str):
                raise ValueError(f"{definition['label']} must be text.")
            value = value.strip()
            if len(value) > definition.get("max_length", 200):
                raise ValueError(f"{definition['label']} is too long.")
            if kind in ("role", "channel", "category") and not re.fullmatch(r"[0-9]{15,22}", value):
                raise ValueError("Choose a valid server role or channel.")
            if kind == "choice" and value not in definition["choices"]:
                raise ValueError(f"Choose a valid {definition['label']}.")
            if definition.get("pattern") and not re.fullmatch(definition["pattern"], value):
                raise ValueError(f"Invalid {definition['label']}.")
        result[name] = value
    return result
