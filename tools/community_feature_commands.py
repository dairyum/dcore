"""Command catalog entries shared by Discord help and the dashboard."""

COMMUNITY_FEATURE_COMMANDS = {
    "feedback submit <type> <title> <details>": {
        "desc": "Send a private suggestion or bug report to this server's team.",
        "example": "feedback submit type:suggestion title:Event calendar details:Add a weekly view",
    },
    "feedback mine [feedback_id]": {
        "desc": "Privately review your feedback and its status. DCORE sends status changes by DM.",
        "example": "feedback mine",
    },
    "feedback queue [status] [feedback_id]": {
        "desc": "Review this server's private feedback queue (staff).",
        "example": "feedback queue",
    },
    "feedback update <feedback_id> <status> [note]": {
        "desc": "Set a report to Under review, Planned or Shipped and optionally explain the decision (staff).",
        "example": "feedback update feedback_id:<id> status:Planned",
    },
    "checklist view": {
        "desc": "Privately view your server's welcome checklist, acknowledge rules and select a language.",
        "example": "checklist view",
    },
    "checklist setup [rules_channel] [languages] [require_wallet] [require_deposit] [require_wax] [reset_rules]": {
        "desc": "Configure server rules, language choices and DCORE onboarding steps (Manage Server).",
        "example": "checklist setup rules_channel:#rules languages:English,Spanish require_wallet:true",
    },
    "checklist disable": {
        "desc": "Hide the server checklist and keep its saved progress (Manage Server).",
        "example": "checklist disable",
    },
    "showcase browse [exhibition_id]": {
        "desc": "Browse your server's NFT exhibitions and the pieces members choose to share.",
        "example": "showcase browse",
    },
    "showcase create <title> [description]": {
        "desc": "Open a community exhibition for member submissions (Manage Server).",
        "example": "showcase create title:NovoPangea collection",
    },
    "showcase add <exhibition_id> <asset_id>": {
        "desc": "Display an NFT from your DCORE inventory in a server exhibition.",
        "example": "showcase add exhibition_id:<id> asset_id:<asset>",
    },
    "showcase mine [exhibition_id]": {
        "desc": "Find your contributions in current or closed exhibitions.",
        "example": "showcase mine",
    },
    "showcase remove <exhibition_id> <asset_id>": {
        "desc": "Remove one of your contributions from an exhibition.",
        "example": "showcase remove exhibition_id:<id> asset_id:<asset>",
    },
    "showcase close <exhibition_id>": {
        "desc": "Close a server exhibition (Manage Server).",
        "example": "showcase close exhibition_id:<id>",
    },
}
