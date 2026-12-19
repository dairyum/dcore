import discord
from discord.ext import commands
from discord.ui import Button, View
import asyncio
from tools.embeds import FOOTER_TEXT
from tools.help_ui import ModernHelpMenu, search_embed
from tools.studio_catalog import TOOLS, GAMES, EXTRAS
from tools.help_branding import COLOR, emoji, help_files, prepare_emojis
from tools.community_feature_commands import COMMUNITY_FEATURE_COMMANDS

async def load_prefix(bot):
    try:
        if hasattr(bot, '_prefix_cache') and 'default' in bot._prefix_cache:
            return bot._prefix_cache['default']
        if hasattr(bot, 'prefixes_collection'):
            loop = asyncio.get_event_loop()
            doc = await loop.run_in_executor(
                None,
                lambda: bot.prefixes_collection.find_one({"_id": "default_prefix"})
            )
            if doc:
                return doc.get("prefix", ".")
    except:
        pass
    return "."

COMMAND_SECTIONS = {
    "economy": {
        "name": "Economy & Wallet",
        "description": "Manage your tokens, deposits, withdrawals and tips",
        "emoji": "💎",
        "color": discord.Color.from_rgb(88, 101, 242),
        "commands": {
            "help": {"desc": "Open the command guide. Choose Start here to set up your wallet and get deposit details", "example": "help"},
            "register <wax_account>": {"desc": "Link an existing external WAX account to your Discord profile", "example": "register myaccount.wam"},
            "balance": {"desc": "Search balances, show only NOVO, filter by network, sort by amount or value, hide zero balances and mask amounts for screenshots", "example": "balance"},
            "balance_history [page] [token] [kind] [since] [until]": {"desc": "Filter your movements by token, type and UTC dates (YYYY-MM-DD). View details or choose Download CSV to export the filtered history privately", "example": "balance_history token:WAX kind:deposit since:2026-11-01 until:2026-11-05"},
            "wallet_history [filters]": {"desc": "Private history of deposits, withdrawals, tips and NFT purchases. Filter with since=, until=, token=, network=, status= or kind= (text command)", "example": "wallet_history token=NOVO network=wax status=credited"},
            "wallet_health": {"desc": "Bot administrators can privately review unresolved withdrawals, deposit reviews and Discord log failures (text command)", "example": "wallet_health"},
            "portfolio": {"desc": "Visual asset distribution: smaller holdings are grouped as Others; assets without quotes are listed separately", "example": "portfolio"},
            "deposit": {"desc": "Get your deposit address and memo when required. Confirmed deposits have a status receipt", "example": "deposit"},
            "withdraw": {"desc": "Withdraw tokens to an external wallet and track the operation from its receipt", "example": "withdraw"},
            "swap <from> <to> <amount> [route]": {"desc": "Swap WAX tokens via Alcor. Choose best (up to three pools) or direct. The persistent receipt compares the quote to the irreversible result", "example": "swap from_token:WAX to_token:NOVO amount:10 route:best"},
            "swap_quote <from> <to> <amount> [route]": {"desc": "Preview the pools and expected amount for a direct or multi-pool WAX swap", "example": "swap_quote from_token:WAX to_token:NOVO amount:10 route:direct"},
            "balancebot [reconciliation]": {"desc": "View the bot's holdings. The bot administrator or owner can privately export the latest treasury reconciliation or run a new snapshot", "example": "balancebot reconciliation:latest"},
            "tip @user <amount> <token> [user2..5]": {"desc": "Send tokens to a user, role, or group — add user2-5 to split between exactly those people", "example": "tip @User 10 NOVO"},
            "pay send <user> <amount> <token> <concept>": {"desc": "Send a formal payment with a receipt", "example": "pay send user:@User amount:25 token:NOVO concept:Artwork"},
            "pay request <payer> <amount> <token> <concept> [expires_in]": {"desc": "Ask someone to review, confirm or decline a payment before it expires. The deadline is in minutes", "example": "pay request payer:@User amount:25 token:NOVO concept:Artwork expires_in:1440"},
            "pay requests [request_id]": {"desc": "Privately view your sent and received payment requests and their status", "example": "pay requests"},
            "gift @user <amount> <token> [message]": {"desc": "Send a token gift with an illustrated card and a personal message. Gift DMs follow your tipdm preference.", "example": "gift @User 10 NOVO Happy birthday!"},
            "tipdm [on|off|status]": {"desc": "Control private notifications for incoming tips: off disables DMs, on enables them, and status (or no option) shows your setting. Applies across all servers, including anonymous tips. Channel mentions stay enabled.", "example": "tipdm off"},
            "tiprain": {"desc": "Start a token rain event in channel", "example": "tiprain"},
            "airdrop <amount> <token> <duration>": {"desc": "Drop tokens split between everyone who clicks Join in time", "example": "airdrop 100 NOVO 5m"},
            "triviadrop <amount> <token> [duration] [topic] [difficulty] [rounds] [budget_id]": {"desc": "Run 1–10 trivia rounds with a confirmed amount from your wallet or an authorized NOVO event budget", "example": "triviadrop amount:100 token:NOVO rounds:5"},
            "faucet": {"desc": "Claim free random tokens (1h cooldown)", "example": "faucet"},
            "vote": {"desc": "Vote on Top.gg for token rewards", "example": "vote"},
        }
    },
        "mining": {
            "name": "Mining System",
            "description": "Mine blocks and climb the leaderboard",
            "emoji": "⛏️",
            "color": discord.Color.from_rgb(255, 184, 77),
            "commands": {
                "mine": {"desc": "Mine tokens, find collectibles and discover critical blocks for workshop credits", "example": "mine"},
                "mine_upgrades": {"desc": "Simulate 24h production and compare GPU, CPU, RAM and cooling upgrades in NOVO", "example": "mine_upgrades"},
                "mine_upgrade <upgrade_type>": {"desc": "Choose GPU, CPU, RAM or Cooling to preview and confirm a hardware upgrade paid in NOVO", "example": "mine_upgrade CPU"},
                "mine_boost [hours]": {"desc": "See the free server XP drive or buy a personal boost for 1–24 hours", "example": "mine_boost 2"},
                "mine_stats": {"desc": "Chart production over 7, 15 or 30 days", "example": "mine_stats 15"},
                "mine_streak": {"desc": "Check your mining streak, automatic shields and next XP milestone", "example": "mine_streak"},
                "mine_leaderboard": {"desc": "Rank miners by week, month, season or all time", "example": "mine_leaderboard season"},
                "mine_compare @user": {"desc": "Compare rigs and recommended upgrades", "example": "mine_compare @User"},
                "minedash": {"desc": "Choose a station, spend workshop credits, prestige, craft decor and view trophies", "example": "minedash"},
            }
        },
    "leveling": {
        "name": "Leveling",
        "description": "One level for everything — chatting AND mining both count",
        "emoji": "📈",
        "color": discord.Color.from_rgb(46, 204, 113),
        "commands": {
            "rank [@user]": {"desc": "View your (or someone else's) level card", "example": "rank"},
            "leaderboard": {"desc": "Top 10 most active members by level/XP", "example": "leaderboard"},
            "levelrole set <level> <role>": {"desc": "Auto-give a role at a level (server admin)", "example": "levelrole set 5 @Pioneer"},
            "levelrole remove <level>": {"desc": "Stop auto-granting a role at a level (server admin)", "example": "levelrole remove 5"},
            "levelrole list": {"desc": "View this server's level auto-role config", "example": "levelrole list"},
        }
    },
    "stats": {
        "name": "Server Stats",
        "description": "Live-updating voice channel counters, configurable per server",
        "emoji": "📊",
        "color": discord.Color.from_rgb(52, 152, 219),
        "commands": {
            "serverstats add <type>": {"desc": "Add a live stat counter channel (admin)", "example": "serverstats add members"},
            "serverstats remove <channel>": {"desc": "Remove a stat counter channel (admin)", "example": "serverstats remove #members-1-520"},
            "serverstats list": {"desc": "View this server's configured stat counters", "example": "serverstats list"},
        }
    },
    "social": {
        "name": "Social & Community",
        "description": "Polls, suggestions, reports and announcements",
        "emoji": "💬",
        "color": discord.Color.from_rgb(255, 215, 0),
        "commands": {
            "poll create": {"desc": "Create a new poll", "example": "poll create"},
            "poll close": {"desc": "Close an active poll", "example": "poll close"},
            "poll results": {"desc": "View poll results", "example": "poll results"},
            "poll list": {"desc": "List active polls", "example": "poll list"},
            "suggest <idea>": {"desc": "Submit a suggestion", "example": "suggest Add more games"},
            "suggestions": {"desc": "View all suggestions", "example": "suggestions"},
            "report @user": {"desc": "Report a user to moderators", "example": "report @User spam"},
            "reports": {"desc": "View recent reports (mod)", "example": "reports"},
            "announce": {"desc": "Send a styled announcement", "example": "announce"},
            "announceadapt <announcement> [link]": {"desc": "Create English-ready announcement variants for every platform (admin)", "example": "announceadapt DCORE maintenance starts in one hour https://status.example.com"},
            "socialconfig": {"desc": "Configure social features (admin)", "example": "socialconfig"},
            "giveaway <token> <amount> [winners] [duration] [required_role] [min_days] [holder_collection] [min_nfts]": {"desc": "Create a persistent giveaway with optional role, membership-age and verified WAX NFT requirements. Rules are shown before publishing and checked again before prizes. Duration is in minutes (admin)", "example": "giveaway token:NOVO amount:100 winners:2 duration:60 required_role:@Members min_days:7 holder_collection:novopangeaio min_nfts:1"},
            "hug @user": {"desc": "Give someone a warm hug with a GIF", "example": "hug @User"},
            "pet @user": {"desc": "Pet someone gently with a GIF", "example": "pet @User"},
            "kiss @user": {"desc": "Send a kiss with a GIF", "example": "kiss @User"},
            "glossary <term>": {"desc": "Explain crypto terms in English and Spanish", "example": "glossary slippage"},
            "academy": {"desc": "Open Crypto Academy: six modules, quizzes and saved learning progress", "example": "academy"},
            "academy lesson / quiz [module]": {"desc": "Read an unlocked lesson or take its quiz to advance", "example": "academy lesson 1"},
            "academy progress / leaderboard": {"desc": "View Academy XP, completed modules and the top learners", "example": "academy progress"},
            "academy certificate / claim": {"desc": "Graduate after six modules and six scenarios; claim a WAX certificate NFT when stocked", "example": "academy certificate"},
            "academy verify <certificate_id>": {"desc": "Check a DCORE course completion record", "example": "academy verify DCORE-<certificate-id>"},
            "academy stock <asset_id>": {"desc": "Bot owner: donate a deposited certificate NFT to graduation stock", "example": "academy stock 1099511627776"},
            "academy sources": {"desc": "Open the official references behind the learning content", "example": "academy sources"},
            "scamtest [start|progress]": {"desc": "Practice phishing detection in six fictional scenarios with feedback", "example": "scamtest start support"},
            "remindme [time] [message] [days] [timezone]": {"desc": "Set a one-time reminder or a weekly schedule in your time zone. Pause, skip or edit a weekly reminder from its DM", "example": "remindme time:18:30 message:Check the agenda days:Mon,Wed,Fri timezone:America/Bogota"},
            "twitch": {"desc": "Link your Twitch account to sync wallet", "example": "twitch"},
            "cinema start": {"desc": "Start a YouTube watch party and open the synchronized web room", "example": "cinema start"},
            "cinema add <url>": {"desc": "Add a YouTube video to the shared watch queue", "example": "cinema add https://youtu.be/M7lc1UVf-VE"},
            "cinema queue / vote <number>": {"desc": "See the queue and vote for what plays next", "example": "cinema vote 2"},
            "cinema next / pause / resume / stop": {"desc": "Host controls for the watch party", "example": "cinema pause"},
            "radio start / add <url> / queue": {"desc": "Play a collaborative YouTube playlist in your voice channel", "example": "radio start"},
            "radio join / leave": {"desc": "Join or leave the DJ lineup; turns rotate every hour", "example": "radio join"},
            "radio choose <number>": {"desc": "Current DJ: choose the next queued track", "example": "radio choose 2"},
            "radio next / pause / resume / stop": {"desc": "Host and current DJ playback controls", "example": "radio next"},
            "social link <platform> <identity>": {"desc": "Verify a Farcaster FID or Kick user ID and share your DCORE wallet", "example": "social link farcaster 12345"},
            "social overlay [create|revoke]": {"desc": "Get or revoke a private OBS browser source for Twitch tip alerts", "example": "social overlay create"},
            "social live @streamer #channel": {"desc": "Announce a linked Twitch streamer going live (server admin)", "example": "social live @Streamer #streams"},
            "social live_off @streamer": {"desc": "Disable this streamer’s live alerts (server admin)", "example": "social live_off @Streamer"},
        }
    },
    "ai": {
        "name": "AI & Images",
        "description": "Chat with AI and generate images",
        "emoji": "🤖",
        "color": discord.Color.from_rgb(168, 85, 247),
        "commands": {
            "ai <message>": {"desc": "Chat with DTEMPEST AI", "example": "ai What is crypto?"},
            "ai_clear": {"desc": "Clear AI conversation history", "example": "ai_clear"},
            "ai_status": {"desc": "Check AI agent status", "example": "ai_status"},
            "chat <message>": {"desc": "Talk to DTempestV0 (Arcee AI)", "example": "chat Hello"},
            "imagine <prompt>": {"desc": "Generate images with style and size tags", "example": "imagine [wide] [anime] a cyberpunk city"},
            "imagine_models": {"desc": "View available AI image models", "example": "imagine_models"},
            "caption <image>": {"desc": "Have the AI describe an uploaded image", "example": "caption [attach image]"},
            **{name: {"desc": desc, "example": example} for name, (desc, example) in {**TOOLS, **GAMES, **EXTRAS}.items()},
        }
    },
    "tokens": {
        "name": "Tokens & Sales",
        "description": "Supported tokens, sales and token info",
        "emoji": "🪙",
        "color": discord.Color.from_rgb(34, 197, 94),
        "commands": {
            "supported [token] [network]": {"desc": "Browse supported tokens or view a network-specific card with the contract, deposit memo and available operations", "example": "supported token:NOVO network:wax"},
            "price [token] [period]": {"desc": "Real historical chart with 1h/24h/7d controls, source and timestamps. Create USD crossing alerts or manage/cancel them with My alerts; checks are periodic and DMs must be open", "example": "price NOVO 7d"},
            "sales": {"desc": "Check latest NOVO sales on Alcor", "example": "sales"},
            "gas": {"desc": "Check gas prices on multiple chains", "example": "gas"},
            "wax": {"desc": "Public WAX account resources, tokens, NFT count and recent actions (text command)", "example": "wax myaccount.wam"},
            "resources": {"desc": "CPU, NET and RAM available on WAX (text command)", "example": "resources myaccount.wam"},
            "ram": {"desc": "WAX RAM market estimate in KiB and daily observed price history (text command)", "example": "ram 16"},
            "tx": {"desc": "Inspect WAX transaction actions and verify irreversible block status (text command)", "example": "tx TRANSACTION_ID"},
            "contract": {"desc": "Read the public ABI of a WAX contract (text command)", "example": "contract eosio.token"},
            "holders": {"desc": "Show the indexed holder sample and its share of reported supply (text command)", "example": "holders eosio.token WAX"},
            "tokencheck": {"desc": "Read token supply, maximum and issuer from the specified WAX contract (text command)", "example": "tokencheck eosio.token WAX"},
            "pools": {"desc": "Explore Alcor pools by symbol with liquidity, volume and fees (text command)", "example": "pools NOVO"},
            "slippage": {"desc": "Compare 2–4 amounts using live swap quotes (text command)", "example": "slippage WAX NOVO 1 10 100"},
            "permissions": {"desc": "Inspect public WAX authorities, keys and thresholds (text command)", "example": "permissions myaccount.wam"},
            "exchange <amount> <from> <to>": {"desc": "Convert between tokens and/or real currencies (USD, EUR, local currencies...)", "example": "exchange 100 WAX USD"},
            "lp_role set <pool_id> <role> [min_usd] [in_range_only]": {"desc": "Configure a role for open WAX Alcor liquidity positions owned by a verified passport account. The USD minimum excludes pending fees (Manage Server and Manage Roles)", "example": "lp_role set pool_id:<your Alcor WAX pool ID> role:@LiquidityProvider min_usd:25 in_range_only:False"},
            "lp_role list": {"desc": "View this server's Alcor WAX pool roles, capital minimums and range requirements", "example": "lp_role list"},
            "lp_role check": {"desc": "Refresh your roles now using your verified WAX account. DCORE also checks liquidity hourly, removes roles when pool requirements are no longer met, and keeps them if Alcor verification is unavailable", "example": "lp_role check"},
            "lp_role status [role]": {"desc": "Privately see when your own eligibility was last checked, the wallet used and the reason for the result", "example": "lp_role status"},
            "lp_role remove <pool_id>": {"desc": "Stop managing a pool's role. Existing member roles are kept for manual management (admin)", "example": "lp_role remove <pool ID>"},
        }
    },
    "nft": {
        "name": "NFTs",
        "description": "Manage WAX NFTs, browse stores, trade, give gifts and run raffles",
        "emoji": "🎨",
        "color": discord.Color.from_rgb(255, 20, 147),
        "commands": {
            "nft deposit": {"desc": "Get your permanent WAX NFT memo. Reuse it for each transfer to the vault.", "example": "nft deposit"},
            "nft profile": {"desc": "Opt into a public collector showcase or view a member", "example": "nft profile public:True"},
            "preview [outside]": {"desc": "Privately see what others see on your NFT profile, creator page and passport (text command)", "example": "preview outside"},
            "cart add <asset_ids>": {"desc": "Add up to five NFT listings priced in the same token. Use cart to review and confirm, cart remove to edit (text command)", "example": "cart add 1099511627776"},
            "auction": {"desc": "Browse NFT auctions, open a timed auction or bid with reserved wallet funds (text command)", "example": "auction open 1099511627776 100 NOVO 24"},
            "coupon": {"desc": "Create discounts for your listings or review a discounted cart privately (text command)", "example": "coupon make 15 48 3 1099511627776"},
            "listuntil": {"desc": "Set when your active NFT listing expires and returns to your inventory (text command)", "example": "listuntil 1099511627776 24h"},
            "nft store wish": {"desc": "Manage private asset or template listing alerts", "example": "nft store wish action:add kind:template target:12345"},
            "nft offer trade": {"desc": "Propose a direct exchange of 1–5 assets on each side", "example": "nft offer trade member:@User give:123 receive:456"},
            "nft offer respond": {"desc": "Review and accept or cancel a trade", "example": "nft offer respond trade_id:ID action:accept"},
            "nft offer counter": {"desc": "Propose new terms and expiry", "example": "nft offer counter offer_id:ID price:10 token:WAX hours:12"},
            "nft launch calendar": {"desc": "Monthly calendar with personal reminders", "example": "nft launch calendar month:2027-01"},
            "nft launch remind": {"desc": "Set your own lead time in minutes or cancel with zero", "example": "nft launch remind launch_id:ID minutes:30"},
            "nft balance": {"desc": "Open View details to pin favorites. Group NFTs by template. Mark copies Keep to exclude them from batch sales, gifts and bundles. Select up to 20 unprotected copies", "example": "nft balance"},
            "nft withdraw <asset_id> <address>": {"desc": "Send an NFT to an external WAX wallet", "example": "nft withdraw 1099511627776 wax.address"},
            "nft airdrop <asset_id> <duration> [public_profile]": {"desc": "Raffle off one NFT. Enable public_profile to display it on your creator page", "example": "nft airdrop 1099511627776 5m"},
            "nft raffle <assets> <winners> <minutes> [role] [public_profile]": {"desc": "Preview and run a multi-prize raffle. Enter comma-separated NFT IDs with an optional entry role and creator page visibility", "example": "nft raffle assets:1099511627776,1099511627777 winners:2 minutes:15 role:@Members"},
            "nft gift <asset_id> <recipient>": {"desc": "Gift an NFT with an optional private surprise card and message", "example": "nft gift 1099511627776 @User"},
            "nft sell <asset_id> <price> <token>": {"desc": "List one of your NFTs for sale on the marketplace", "example": "nft sell 1099511627776 50 NOVO"},
            "nft unlist <asset_id>": {"desc": "Cancel your marketplace listing", "example": "nft unlist 1099511627776"},
            "nft market [collection] [token] [min_price] [max_price]": {"desc": "Combine collection, token, price, rarity, template and max_age_days filters", "example": "nft market collection:kushkingnfts token:NOVO min_price:10 max_price:100"},
            "nft buy <asset_id>": {"desc": "Buy an NFT listed on the marketplace", "example": "nft buy 1099511627776"},
            "floor <collection> [token]": {"desc": "Compare up to five comma-separated collections and observed floor prices by day", "example": "floor collection:novopangeaio token:WAX"},
            "nft store profile [public]": {"desc": "Get your public creator link. Set public to True to publish or False to hide your page", "example": "nft store profile public:True"},
            "nft store browse [creator]": {"desc": "Open the server's store or a creator's catalog and select a listing to preview or buy", "example": "nft store browse creator:@Creator"},
            "nft store setup <name> <channel> [banner] [featured]": {"desc": "Choose a cover, description, featured collections and up to five featured product IDs (admin)", "example": "nft store setup name:NovoPangea Collectibles channel:#nft-store featured:kushkingnfts"},
            "nft store publish <collection> <assets> <price> <token>": {"desc": "List multiple NFTs from one collection at the same price per NFT. Separate asset IDs with commas", "example": "nft store publish kushkingnfts 1099511627776,1099511627777 50 NOVO"},
            "nft store price <asset_id> <price> <token>": {"desc": "Change the price or payment token of one of your active listings", "example": "nft store price 1099511627776 40 NOVO"},
            "nft offer make <asset_id> <price> <token>": {"desc": "Make an offer valid for 1 to 168 hours (default 24)", "example": "nft offer make 1099511627776 35 NOVO"},
            "nft offer list": {"desc": "View your active incoming and outgoing offers and their IDs", "example": "nft offer list"},
            "nft offer accept <offer_id>": {"desc": "Confirm the latest terms as buyer or seller", "example": "nft offer accept <id from nft offer list>"},
            "nft offer reject <offer_id>": {"desc": "Decline an incoming offer or cancel your own offer", "example": "nft offer reject <id from nft offer list>"},
            "nft bundle create <name> <assets> <price> <token>": {"desc": "List 2–20 comma-separated NFT IDs together for one total price", "example": "nft bundle create name:Starter Pack assets:1099511627776,1099511627777 price:100 token:NOVO"},
            "nft bundle browse": {"desc": "See recent bundles, their total prices and purchase IDs", "example": "nft bundle browse"},
            "nft bundle buy <bundle_id>": {"desc": "Buy all NFTs in one bundle after reviewing its total price", "example": "nft bundle buy <id from nft bundle browse>"},
            "nft bundle cancel <bundle_id>": {"desc": "Close one of your bundles and release its NFTs back to your inventory", "example": "nft bundle cancel <your bundle ID>"},
            "nft follow <collection> [delivery]": {"desc": "Get listing alerts immediately or in the daily 00:00 UTC summary. Use the same command to change delivery", "example": "nft follow collection:novopangeaio delivery:daily"},
            "nft unfollow <collection>": {"desc": "Turn off DMs about listings for a collection", "example": "nft unfollow kushkingnfts"},
            "nft history": {"desc": "View recorded deposits, sales, gifts, raffle prizes and pending NFT withdrawals", "example": "nft history"},
            "nft launch create <name> <starts> <price> <requirements> <url> [templates] [advance_minutes] [required_role]": {"desc": "Publish a launch countdown with its announced price, project link and optional novopangeaio template IDs. Use an ISO date with timezone (admin)", "example": "nft launch create name:Winter Launch starts:2026-12-01T18:00:00-05:00 price:100 NOVO requirements:WAX account url:https://wax.atomichub.io/explorer/collection/wax-mainnet/novopangeaio"},
            "nft launch list": {"desc": "See upcoming launches in this server and their IDs", "example": "nft launch list"},
            "nft launch show <launch_id>": {"desc": "Open the countdown card and toggle a private reminder before the start", "example": "nft launch show <id from nft launch list>"},
            "nft launch cancel <launch_id>": {"desc": "Cancel a launch and its pending reminders (admin)", "example": "nft launch cancel <launch ID>"},
            "nft launch checkin <launch_id>": {"desc": "Record a check-in in your passport during the first 24 hours of a launch", "example": "nft launch checkin <launch ID>"},
            "nft passport show [member]": {"desc": "See your collection, event check-ins and achievements, or the sections another member chooses to share", "example": "nft passport show"},
            "nft passport link <account>": {"desc": "Start WAX ownership verification using an NFT transfer with a unique memo. The NFT becomes part of your DCORE inventory after confirmation", "example": "nft passport link myaccount.wam"},
            "nft passport confirm": {"desc": "Verify the NFT transfer, claim the deposited NFT and link the source WAX account (requires MongoDB transactions)", "example": "nft passport confirm"},
            "nft passport unlink": {"desc": "Remove your external WAX account from the passport and make it private", "example": "nft passport unlink"},
            "nft passport privacy <public> [collection] [events] [achievements] [account]": {"desc": "Choose whether your passport is public and which sections others may see. Unselected sections remain private", "example": "nft passport privacy public:True collection:True achievements:True"},
            "nft album define <set_id> <name> <templates>": {"desc": "Define an official album using 1–20 novopangeaio template IDs separated by commas (project owner)", "example": "nft album define set_id:starter name:Starter Album templates:<template ID>,<template ID>"},
            "nft album sets": {"desc": "List the albums defined by the NovoPangea project", "example": "nft album sets"},
            "nft album show [set_id]": {"desc": "See the templates you hold and the missing pieces. Includes DCORE inventory and your verified external WAX account", "example": "nft album show starter"},
            "nft album follow <set_id>": {"desc": "Get DMs when active AtomicMarket listings appear for templates missing from your album", "example": "nft album follow starter"},
            "nft album unfollow <set_id>": {"desc": "Turn off missing-piece alerts for an album", "example": "nft album unfollow starter"},
            "nft claim <asset_id>": {"desc": "Recheck a deposit by asset ID. The transfer memo must match your account.", "example": "nft claim 1099511627776"},
            "nft info <asset_id>": {"desc": "Look up an NFT", "example": "nft info 1099511627776"},
            "nft pending": {"desc": "Check your own pending NFT deposits", "example": "nft pending"},
            "nft collections": {"desc": "See which collections are blocked, if any", "example": "nft collections"},
            "nft role set <collection_name> <role> [min_count] [template_id] [source]": {"desc": "Configure a holder role by collection, optional template and minimum count. Source is both, wallet or vault. External WAX accounts must be verified through passport (Manage Server and Manage Roles)", "example": "nft role set collection_name:novopangeaio role:@NovoHolder min_count:1 source:both"},
            "nft role check": {"desc": "Refresh your NFT holder and liquidity role eligibility now. DCORE also rechecks automatically every hour and removes roles when requirements are no longer met", "example": "nft role check"},
            "nft role status [role]": {"desc": "Privately inspect the latest holder verification and see which requirements you still need to meet", "example": "nft role status"},
            "nft role remove <collection>": {"desc": "Stop auto-granting a role for a collection (server admin)", "example": "nft role remove kushkingnfts"},
            "nft role list": {"desc": "View this server's NFT auto-role config", "example": "nft role list"},
        }
    },
    "reputation": {
        "name": "Reputation",
        "description": "Vouch for people you trust — useful before a trade",
        "emoji": "🤝",
        "color": discord.Color.from_rgb(46, 204, 113),
        "commands": {
            "vouch <user> [reason] [transaction] [feedback]": {"desc": "Vouch for someone or attach a verified review to a completed payment or NFT sale you took part in", "example": "vouch user:@User transaction:<receipt>"},
            "unvouch <user> [transaction]": {"desc": "Remove your normal vouch or your own verified review for a transaction", "example": "unvouch user:@User"},
            "reputation [user]": {"desc": "View a member's reputation and verified reviews. Payment amounts stay private", "example": "reputation user:@User"},
            "report_scam <user> <reason>": {"desc": "Report a scammer — reviewed by an admin before appearing on the public site", "example": "report_scam @User Took payment, never delivered the NFT"},
        }
    },
    "tickets": {
        "name": "Tickets & Support",
        "description": "Find wallet receipts and get help with an operation",
        "emoji": "🎫",
        "color": discord.Color.from_rgb(59, 130, 246),
        "commands": {
            "ticket create": {"desc": "Choose deposit, withdrawal, NFT or general support and complete the matching form", "example": "ticket create"},
            "ticket assign @member": {"desc": "Assign or reassign the current open ticket to a support team member. Staff can also use Take ticket", "example": "ticket assign @Support"},
            "ticket summary": {"desc": "Private staff handoff with recent messages and linked status", "example": "ticket summary"},
            "ticket reply": {"desc": "Preview incident replies and publish one in the ticket", "example": "ticket reply deposit trace"},
            "health networks": {"desc": "Check blockchain provider responses and latency", "example": "health networks"},
            "security history": {"desc": "Private operations or administrator change history", "example": "security history"},
            "security warnings": {"desc": "Review member warnings (admin)", "example": "security warnings @User"},
            "server_stats compare": {"desc": "Compare activity, retention and growth (admin)", "example": "server_stats compare 7"},
            "server_stats info": {"desc": "Show server information", "example": "server_stats info"},
            "antiraid status": {"desc": "Live risk indicators and lockdown state (admin)", "example": "antiraid status"},
            "scamguard check": {"desc": "Inspect a link without visiting it (admin)", "example": "scamguard check example.org"},
            "scamguard false_positive": {"desc": "Record or review false positives (admin)", "example": "scamguard false_positive"},
            "rolemenu preview": {"desc": "Check permissions and requirements before selecting roles", "example": "rolemenu preview 1"},
            "welcome preferences": {"desc": "Personalize your public welcome", "example": "welcome preferences es nft collector"},
            "welcome translation": {"desc": "Set a localized greeting (admin)", "example": "welcome translation es Hola {mention}"},
            "ticket receipts": {"desc": "Find recent wallet and NFT purchase references", "example": "ticket receipts"},
            "ticket operation <reference>": {"desc": "Link your wallet receipt or NFT purchase to support", "example": "ticket operation <reference from ticket receipts>"},
            "ticket close": {"desc": "Close your open ticket", "example": "ticket close"},
            "ticket add @user": {"desc": "Add user to ticket channel", "example": "ticket add @User"},
            "ticket remove @user": {"desc": "Remove user from ticket", "example": "ticket remove @User"},
            "ticket tickets": {"desc": "View your tickets", "example": "ticket tickets"},
            "ticket search <query>": {"desc": "Search closed ticket transcripts (staff)", "example": "ticket search payment issue"},
            "ticket satisfaction": {"desc": "View CSAT ratings for this server (staff)", "example": "ticket satisfaction"},
            "ticket setup": {"desc": "Setup ticket system (admin)", "example": "ticket setup"},
            "ticket panel": {"desc": "Send ticket panel to channel (admin)", "example": "ticket panel"},
            "ticket sla <minutes>": {"desc": "Set the unanswered-ticket alert threshold (admin)", "example": "ticket sla 60"},
        }
    },
    "community": {
        "name": "Community",
        "description": "Server onboarding, feedback, events, roles and rewards",
        "emoji": "🎂",
        "color": discord.Color.from_rgb(255, 173, 51),
        "commands": {
            **COMMUNITY_FEATURE_COMMANDS,
            "jobs": {"desc": "Browse community jobs, post a title, HTTPS application link and description; use a reference for details (text)", "example": "jobs post Artist https://example.com Portfolio required"},
            "bounty": {"desc": "Reserve NOVO for a task; submit work, approve a member or cancel an empty bounty (text)", "example": "bounty open 100 Design a banner"},
            "partners": {"desc": "Browse the server's official partner directory; administrators can add or remove links (text)", "example": "partners"},
            "snapshot": {"desc": "Capture/export an indexed WAX holder sample with digest and chain observations (text, admin to capture)", "example": "snapshot take token eosio.token WAX"},
            "governance": {"desc": "Create role- or holder-snapshot-based proposals and vote once (text)", "example": "governance open role ROLE_ID 24 Next event?"},
            "fundraise": {"desc": "Reserve NOVO contributions until the funding target is reached or the campaign is cancelled (text)", "example": "fundraise open 1000 Community event"},
            "translate": {"desc": "Translate supplied text using the configured AI provider (text)", "example": "translate Spanish Hello everyone"},
            "gamestatus": {"desc": "Check configured public TCP game-service reachability (text)", "example": "gamestatus"},
            "verify": {"desc": "Look up an exact link, account or contract in the server's official directory (text)", "example": "verify https://example.com"},
            "roadmap": {"desc": "Browse project milestones and progress; admins can add and update them (text)", "example": "roadmap"},
            "agenda [event_type] [remind_before]": {"desc": "Browse upcoming server events, open their cards, and set private reminders", "example": "agenda event_type:sessions remind_before:15"},
            "challenge list": {"desc": "See open trivia and NFT album challenges", "example": "challenge list"},
            "challenge create <title> <kind> <reward> <slots>": {"desc": "Fund a trivia or album challenge from your wallet or an authorized NOVO event budget", "example": "challenge create title:Trivia week kind:trivia reward:5 slots:10"},
            "challenge progress <challenge_id>": {"desc": "Check your progress and available reward", "example": "challenge progress challenge_id:<id>"},
            "challenge claim <challenge_id>": {"desc": "Claim your funded reward after completing a challenge", "example": "challenge claim challenge_id:<id>"},
            "challenge close <challenge_id>": {"desc": "Close the challenge and release unused rewards", "example": "challenge close challenge_id:<id>"},
            "session list": {"desc": "Find upcoming sessions you can access", "example": "session list"},
            "session create <title> <starts> <capacity>": {"desc": "Publish an event with limited places and a waitlist", "example": "session create title:Game night starts:2026-12-04T19:00:00-05:00 capacity:12"},
            "session join <reference>": {"desc": "Join a session or get a place on its waitlist", "example": "session join reference:<id>"},
            "session leave <reference>": {"desc": "Give up a booked or waiting place", "example": "session leave reference:<id>"},
            "session status <reference>": {"desc": "Check your place, waitlist or invitation", "example": "session status reference:<id>"},
            "session end <reference>": {"desc": "Close a session early", "example": "session end reference:<id>"},
            "session cancel <reference>": {"desc": "Cancel a session you manage", "example": "session cancel reference:<id>"},
            "poll list": {"desc": "List current polls in channels you can access", "example": "poll list"},
            "poll create <question> <options>": {"desc": "Post a scheduled poll with an optional voting role. Separate options with a vertical bar", "example": "poll create question:Next event? options:Trivia | Tournament"},
            "poll vote <reference> <option>": {"desc": "Set or change your private vote", "example": "poll vote reference:<id> option:1"},
            "poll results <reference>": {"desc": "Show the results after a poll closes", "example": "poll results reference:<id>"},
            "poll close <reference>": {"desc": "End voting and reveal the results", "example": "poll close reference:<id>"},
            "poll cancel <reference>": {"desc": "Cancel a poll without publishing results", "example": "poll cancel reference:<id>"},
            "achievements view [member]": {"desc": "View your progress or another member's featured badges", "example": "achievements view"},
            "achievements feature <badge> [enabled]": {"desc": "Choose whether an earned badge appears on your profile", "example": "achievements feature badge:first_block enabled:true"},
            "achievements refresh [album_id]": {"desc": "Refresh your achievements and optionally verify a completed album", "example": "achievements refresh album_id:<set-id>"},
            "budget list [budget_id]": {"desc": "See available, committed and paid NOVO for your server's event budgets", "example": "budget list"},
            "budget create <name> <amount> [organizer_role]": {"desc": "Fund a NOVO budget and choose an organizer role", "example": "budget create name:Trivia season amount:100 organizer_role:@Events"},
            "budget add <budget_id> <amount>": {"desc": "Add more NOVO to a budget you funded", "example": "budget add budget_id:<id> amount:25"},
            "budget close <budget_id>": {"desc": "Close a fully settled budget and return unused NOVO to its original funder", "example": "budget close budget_id:<id>"},
            "protect": {"desc": "Show anti-scam protections status", "example": "protect"},
            "protect toggle <name> <on>": {"desc": "Enable/disable a protection (admin)", "example": "protect toggle phishing true"},
            "protect all <on>": {"desc": "Enable/disable all protections (admin)", "example": "protect all true"},
            "protect_stats": {"desc": "Threats blocked in the last 30 days", "example": "protect_stats"},
            "shop browse": {"desc": "Browse the reward catalog, check eligibility and use Notify me on sold-out rewards", "example": "shop browse"},
            "shop configure <product_id>": {"desc": "Set per-member limits, opening/closing dates with timezone, image URL and low-stock DM threshold. Omitted options keep their current values; 0 disables a limit/alert and clear removes dates/image (admin)", "example": "shop configure product_id:<id> max_per_member:1 low_stock:3"},
            "shop redeem <product_id>": {"desc": "Review and buy a community reward with tokens from your DCORE wallet", "example": "shop redeem <id from shop browse>"},
            "shop orders": {"desc": "Check the delivery status of your redemptions or rewards you've sold", "example": "shop orders"},
            "shop add <name> <kind> <price> <token> [stock] [role] [asset_id] [required_role] [rules]": {"desc": "Publish a role, event or NFT reward. Event access uses a role. NFT rewards require an owned asset ID and stock of 1 (admin)", "example": "shop add name:Tournament Pass kind:event price:25 token:NOVO stock:10 role:@Tournament"},
            "shop remove <product_id>": {"desc": "Close a reward listing and return any unsold NFT to its owner's inventory (admin)", "example": "shop remove <id from shop browse>"},
            "shop restock <product_id> [quantity] [asset_id]": {"desc": "Restock your reward and notify subscribers. For NFT rewards, reserve one matching asset (admin)", "example": "shop restock product_id:<id from shop browse> quantity:5"},
            "earns": {"desc": "Browse Discord communities where you can earn tokens", "example": "earns"},
            "rain_schedule create <channel> <token> <amount_per_event> <winners> <window_minutes> <interval_minutes>": {"desc": "Create recurring activity rewards funded by the shared bot vault (admin, prefix command)", "example": "rain_schedule create #general NOVO 10 3 10 60"},
            "rain_schedule list": {"desc": "See this server's active, paused and cancelled activity rains (admin)", "example": "rain_schedule list"},
            "rain_schedule calendar": {"desc": "See upcoming rounds, shared vault balances and funding warnings (admin)", "example": "rain_schedule calendar"},
            "rain_schedule pause <schedule_id>": {"desc": "Pause future rounds while allowing an open round to finish normally (admin)", "example": "rain_schedule pause rs_abc123"},
            "rain_schedule resume <schedule_id>": {"desc": "Resume future rounds for a paused schedule (admin)", "example": "rain_schedule resume rs_abc123"},
            "rain_schedule edit <schedule_id> [amount] [winners] [window_minutes] [interval_minutes]": {"desc": "Change the prize, winner count or timing between rounds (admin, prefix command)", "example": "rain_schedule edit rs_abc123 20 3 10 60"},
            "rain_schedule cancel <schedule_id>": {"desc": "Stop an activity-rain schedule in this server (admin)", "example": "rain_schedule cancel rs_abc123"},
            "antiraid wizard <alerts> <quarantine>": {"desc": "Choose a community profile, review the proposed protection and validate permissions before enabling it (admin)", "example": "antiraid wizard #security @Quarantine"},
            "antiraid simulate [joins] [seconds]": {"desc": "Preview a uniformly spaced arrival pattern against current settings and inspect missing permissions (admin)", "example": "antiraid simulate 15 10"},
            "welcome setup": {"desc": "Configure welcome messages for new members (admin)", "example": "welcome setup #general"},
            "welcome toggle": {"desc": "Enable/disable welcome messages (admin)", "example": "welcome toggle"},
            "welcome test": {"desc": "Preview the current welcome message", "example": "welcome test"},
            "birthday set <month> <day>": {"desc": "Set your birthday (month and day only)", "example": "birthday set 9 15"},
            "birthday remove": {"desc": "Clear your saved birthday", "example": "birthday remove"},
            "birthday view [@user]": {"desc": "Check a user's birthday", "example": "birthday view @User"},
            "birthday upcoming": {"desc": "See the next upcoming birthdays in this server", "example": "birthday upcoming"},
            "birthday setup": {"desc": "Configure birthday announcements for this server (admin)", "example": "birthday setup #general"},
            "rolemenu create <title> <style>": {"desc": "Create a self-assignable role menu — buttons or dropdown (admin)", "example": "rolemenu create Pick your games dropdown"},
            "rolemenu addrole <menu#> <role>": {"desc": "Add a role option to a menu (admin)", "example": "rolemenu addrole 1 @Gamer 🎮"},
            "rolemenu removerole <menu#> <role>": {"desc": "Remove a role option from a menu (admin)", "example": "rolemenu removerole 1 @Gamer"},
            "rolemenu post <menu#>": {"desc": "Post a role menu to a channel (admin)", "example": "rolemenu post 1 #roles"},
            "rolemenu list": {"desc": "List this server's role menus (admin)", "example": "rolemenu list"},
            "rolemenu rules <menu#>": {"desc": "Allow just one role from the menu and optionally require a role outside it. clear_required removes the prerequisite (admin)", "example": "rolemenu rules menu_number:1 exclusive:True required_role:@Member"},
            "rolemenu approval <menu_number> <enabled> [question]": {"desc": "Require staff approval and an optional short answer before assigning roles", "example": "rolemenu approval menu_number:1 enabled:true question:Why would you like to join?"},
            "rolemenu review [application_id]": {"desc": "Privately approve or reject role applications from this server", "example": "rolemenu review"},
            "rolemenu applications [application_id]": {"desc": "Check the status of your own role applications", "example": "rolemenu applications"},
            "rolemenu delete <menu#>": {"desc": "Delete a role menu (admin)", "example": "rolemenu delete 1"},
        }
    },
}


class HelpCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_prefix = "."
        self._emoji_task = None

    async def cog_load(self):
        self.config_prefix = await load_prefix(self.bot)
        if self.bot.is_ready():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    @commands.Cog.listener()
    async def on_ready(self):
        if self._emoji_task is None or self._emoji_task.done():
            self._emoji_task = asyncio.create_task(prepare_emojis(self.bot))

    async def cog_unload(self):
        if self._emoji_task is not None and not self._emoji_task.done():
            self._emoji_task.cancel()

    async def _load_usage(self):
        """Carga el uso real de comandos desde command_usage para ordenar categorias."""
        section_usage = {}
        cmd_usage = {}
        if not hasattr(self.bot, 'command_usage_collection'):
            return section_usage, cmd_usage
        loop = asyncio.get_event_loop()
        try:
            rows = await loop.run_in_executor(
                None,
                lambda: list(self.bot.command_usage_collection.aggregate([
                    {"$group": {"_id": "$command", "total": {"$sum": "$count"}}}
                ]))
            )
        except Exception:
            rows = []
        usage = {r["_id"]: r["total"] for r in rows}
        cmd_usage = usage
        for key, data in COMMAND_SECTIONS.items():
            total = 0
            for cname in data.get('commands', {}):
                total += usage.get(cname, 0) or usage.get(cname.split(" ")[0], 0)
            section_usage[key] = total
        return section_usage, cmd_usage

    @commands.hybrid_command(
        name="help",
        description="Explore DCORE commands, examples and quick-start guides"
    )
    async def help(self, ctx: commands.Context):
        if ctx.interaction:
            await ctx.defer()
        prefix = ctx.clean_prefix if ctx.interaction is None else self.config_prefix
        section_usage, cmd_usage = await self._load_usage()
        view = ModernHelpMenu(ctx, prefix, section_usage, cmd_usage, sections=COMMAND_SECTIONS)
        files = help_files()
        try:
            view.message = await ctx.send(embed=view.initial_embed, view=view, files=files)
        except discord.Forbidden:
            view.artwork = False
            view.message = await ctx.send(embed=view.initial_embed, view=view)
        finally:
            for file in files:
                file.close()

    @commands.hybrid_command(
        name="help_search",
        description="🔍 Search for commands"
    )
    async def help_search(self, ctx: commands.Context, *, query: str):
        prefix = ctx.clean_prefix if ctx.interaction is None else self.config_prefix
        await ctx.send(embed=search_embed(ctx, COMMAND_SECTIONS, query, prefix), ephemeral=True)

    @commands.hybrid_command(
        name="help_tutorial",
        description="📚 Interactive tutorial for new users"
    )
    async def help_tutorial(self, ctx: commands.Context):
        view = TutorialView(ctx, self.config_prefix)
        files = help_files()
        try:
            view.message = await ctx.send(embed=view.initial_embed, view=view, files=files)
        except discord.Forbidden:
            view.artwork = False
            view.message = await ctx.send(embed=view._create_tutorial_embed(), view=view)
        finally:
            for file in files:
                file.close()


class TutorialView(View):
    def __init__(self, ctx, prefix: str):
        super().__init__(timeout=300)
        self.ctx = ctx
        self.prefix = prefix
        self.current_step = 0
        self.artwork = True
        self.message = None
        self.tutorial_steps = [
            {'title': 'Meet your DCORE companion', 'description': 'Your wallet, rewards and creative tools in one place.',
             'content': 'Choose a category in `/help`. Pick a command to see its usage and example.', 'footer': 'Quick start 1/5'},
            {'title': 'Set up your wallet', 'description': 'Check your balance, then choose a network.',
             'content': '`/balance` Check your tokens\n`/deposit` Get your deposit instructions\n`/withdraw` Send tokens out\n\nFollow the address and memo instructions shown by `/deposit`.', 'footer': 'Quick start 2/5'},
            {'title': 'Earn tokens', 'description': 'Start small and build your progress.',
             'content': '`/mine` Mine and earn rewards\n`/mine_stats` Check your progress\n`/faucet` Claim available tokens\n`/vote` Get voting rewards', 'footer': 'Quick start 3/5'},
            {'title': 'Create something', 'description': 'Ask a question or turn an idea into an image.',
             'content': '`/ai <message>` Ask the AI\n`/imagine <prompt>` Create an image\n`/ai_clear` Start a fresh conversation', 'footer': 'Quick start 4/5'},
            {'title': 'Share, your way', 'description': 'Send a tip and choose your notification settings.',
             'content': '`/tip @user 10 NOVO` Send a tip\n`/tipdm off` Disable incoming tip DMs\n`/tipdm on` Restore tip DMs\n\nChannel mentions stay enabled.', 'footer': 'Quick start 5/5'},
        ]
        self.initial_embed = self._create_tutorial_embed()
        self._add_navigation_buttons()

    def _create_tutorial_embed(self) -> discord.Embed:
        step = self.tutorial_steps[self.current_step]
        embed = discord.Embed(
            title=step['title'],
            description=step['description'],
            color=COLOR
        )
        embed.add_field(name='\u200b', value=step['content'], inline=False)
        embed.set_footer(text=step['footer'] + f" • {FOOTER_TEXT}")
        if self.artwork:
            embed.set_thumbnail(url='attachment://dcore-mascot.png')
        return embed

    def _add_navigation_buttons(self):
        self.clear_items()

        prev_button = Button(
            label='Previous',
            style=discord.ButtonStyle.secondary,
            emoji=emoji(self.ctx.bot, 'previous'),
            custom_id='tutorial_prev'
        )
        prev_button.callback = self.prev_step
        self.add_item(prev_button)

        home_button = Button(
            label='Home',
            style=discord.ButtonStyle.primary,
            emoji=emoji(self.ctx.bot, 'home'),
            custom_id='tutorial_home'
        )
        home_button.callback = self.go_home
        self.add_item(home_button)

        next_button = Button(
            label='Next',
            style=discord.ButtonStyle.success,
            emoji=emoji(self.ctx.bot, 'next'),
            custom_id='tutorial_next'
        )
        next_button.callback = self.next_step
        self.add_item(next_button)

        self.children[0].disabled = (self.current_step == 0)
        self.children[2].disabled = (self.current_step == len(self.tutorial_steps) - 1)

    async def prev_step(self, interaction: discord.Interaction):
        if self.current_step > 0:
            self.current_step -= 1
            self._add_navigation_buttons()
            await interaction.response.edit_message(embed=self._create_tutorial_embed(), view=self)

    async def next_step(self, interaction: discord.Interaction):
        if self.current_step < len(self.tutorial_steps) - 1:
            self.current_step += 1
            self._add_navigation_buttons()
            await interaction.response.edit_message(embed=self._create_tutorial_embed(), view=self)

    async def go_home(self, interaction: discord.Interaction):
        self.current_step = 0
        self._add_navigation_buttons()
        await interaction.response.edit_message(embed=self._create_tutorial_embed(), view=self)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message('Open your own quick-start guide with /help_tutorial.', ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        embed = self._create_tutorial_embed()
        embed.set_footer(text='DCORE · Guide ended · Open /help_tutorial to continue')
        if self.message:
            try:
                await self.message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass


async def setup(bot):
    await bot.add_cog(HelpCog(bot))
