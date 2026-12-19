"""Command catalog entries shared by Discord help and the dashboard."""

COMMUNITY_FEATURE_COMMANDS = {
    "access [@member]": {
        "text_only": True,
        "desc": "Review effective grants, roles and direct bot admin access privately (Manage Server, text command).",
        "example": "access @Member",
    },
    "quiet set <start> <end> [offset] [category]": {
        "text_only": True,
        "desc": "Bundle price and NFT alerts after your quiet hours. Use quiet to view settings and quiet off to disable (text command).",
        "example": "quiet set 22:00 08:00 UTC-05:00 all",
    },
    "checkin <session_id>": {
        "text_only": True,
        "desc": "Mark attendance for a confirmed session. Organizers can open, close and report attendance (text command).",
        "example": "checkin open SESSION_ID 15",
    },
    "incident open <title>": {
        "text_only": True,
        "desc": "Open a private staff room for an incident. Record notes, review a draft and publish an approved update (text command).",
        "example": "incident open Delayed deposits",
    },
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
