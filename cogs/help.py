import discord
from discord.ext import commands
from discord.ui import Button, View
from typing import Dict, Any
import asyncio
from tools.embeds import *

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
            "balance": {"desc": "Check your token balances", "example": "balance"},
            "balance_history": {"desc": "View your transaction history", "example": "balance_history"},
            "portfolio": {"desc": "Visual asset distribution chart", "example": "portfolio"},
            "deposit": {"desc": "Get your deposit address", "example": "deposit"},
            "withdraw": {"desc": "Withdraw tokens to external wallet", "example": "withdraw"},
            "swap <from> <to> <amount>": {"desc": "Swap one WAX token for another via Alcor", "example": "swap WAX TLM 10"},
            "swap_quote <from> <to> <amount>": {"desc": "Preview a swap without executing it", "example": "swap_quote WAX TLM 10"},
            "tip @user <amount> <token> [user2..5]": {"desc": "Send tokens to a user, role, or group — add user2-5 to split between exactly those people", "example": "tip @User 10 DTEM"},
            "tiprain": {"desc": "Start a token rain event in channel", "example": "tiprain"},
            "airdrop <amount> <token> <duration>": {"desc": "Drop tokens split between everyone who clicks Join in time", "example": "airdrop 100 DTEM 5m"},
            "triviadrop <amount> <token> [duration] [topic]": {"desc": "Multiple-choice trivia (Open Trivia DB) — correct answers split the pool", "example": "triviadrop 100 DTEM 45s Geography"},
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
                "mine": {"desc": "Mine a block and earn tokens", "example": "mine"},
                "mine_boost <hours>": {"desc": "Activate a temporary mining boost", "example": "mine_boost 2"},
                "mine_stats": {"desc": "View your mining statistics", "example": "mine_stats"},
                "mine_streak": {"desc": "View your mining streak", "example": "mine_streak"},
                "mine_leaderboard": {"desc": "View top miners", "example": "mine_leaderboard"},
                "mine_compare @user": {"desc": "Compare stats with another miner", "example": "mine_compare @User"},
                "minedash": {"desc": "Open mining dashboard", "example": "minedash"},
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
            "socialconfig": {"desc": "Configure social features (admin)", "example": "socialconfig"},
            "giveaway <token> <amount> [winners] [minutes]": {"desc": "Token giveaway with auto draw (admin)", "example": "giveaway DTEM 100 1 10"},
            "hug @user": {"desc": "Give someone a warm hug with a GIF", "example": "hug @User"},
            "pet @user": {"desc": "Pet someone gently with a GIF", "example": "pet @User"},
            "kiss @user": {"desc": "Send a kiss with a GIF", "example": "kiss @User"},
            "twitch": {"desc": "Link your Twitch account to sync wallet", "example": "twitch"},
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
            "imagine <prompt>": {"desc": "Generate an image with AI", "example": "imagine a cyberpunk city"},
            "imagine_models": {"desc": "View available AI image models", "example": "imagine_models"},
            "search <query>": {"desc": "Search the web with AI summary", "example": "search bitcoin"},
            "caption <image>": {"desc": "Have the AI describe an uploaded image", "example": "caption [attach image]"},
            "meme [topic]": {"desc": "Generate a random crypto meme with AI", "example": "meme Bitcoin"},
        }
    },
    "tokens": {
        "name": "Tokens & Sales",
        "description": "Supported tokens, sales and token info",
        "emoji": "🪙",
        "color": discord.Color.from_rgb(34, 197, 94),
        "commands": {
            "supported": {"desc": "List all supported tokens", "example": "supported"},
            "sales": {"desc": "Check latest DTEM sales on Alcor", "example": "sales"},
            "gas": {"desc": "Check gas prices on multiple chains", "example": "gas"},
            "exchange <amount> <from> <to>": {"desc": "Convert between tokens and/or real currencies (USD, EUR, local currencies...)", "example": "exchange 100 WAX USD"},
        }
    },
    "nft": {
        "name": "NFTs",
        "description": "Deposit, view and withdraw WAX NFTs — any collection welcome",
        "emoji": "🎨",
        "color": discord.Color.from_rgb(255, 20, 147),
        "commands": {
            "nft deposit": {"desc": "Get your WAX NFT deposit memo (any collection)", "example": "nft deposit"},
            "nft balance": {"desc": "View your NFT collection", "example": "nft balance"},
            "nft withdraw <asset_id> <address>": {"desc": "Send an NFT to an external WAX wallet", "example": "nft withdraw 1099511627776 wax.address"},
            "nft airdrop <asset_id> <duration>": {"desc": "Raffle off one of your NFTs to whoever joins", "example": "nft airdrop 1099511627776 5m"},
            "nft sell <asset_id> <price> <token>": {"desc": "List one of your NFTs for sale on the marketplace", "example": "nft sell 1099511627776 50 DTEM"},
            "nft unlist <asset_id>": {"desc": "Cancel your marketplace listing", "example": "nft unlist 1099511627776"},
            "nft market [collection]": {"desc": "Browse NFTs currently for sale", "example": "nft market"},
            "nft buy <asset_id>": {"desc": "Buy an NFT listed on the marketplace", "example": "nft buy 1099511627776"},
            "nft claim <asset_id>": {"desc": "Claim an unassigned NFT deposit", "example": "nft claim 1099511627776"},
            "nft info <asset_id>": {"desc": "Look up an NFT", "example": "nft info 1099511627776"},
            "nft pending": {"desc": "See unclaimed NFT deposits", "example": "nft pending"},
            "nft collections": {"desc": "See which collections are blocked, if any", "example": "nft collections"},
            "nft role set <collection> <role>": {"desc": "Auto-give a role to owners of a collection (server admin)", "example": "nft role set kushkingnfts @KushHolder"},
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
            "vouch @user [reason]": {"desc": "Vouch for someone you trust", "example": "vouch @User Fast, reliable trader"},
            "unvouch @user": {"desc": "Remove a vouch you previously gave", "example": "unvouch @User"},
            "reputation [@user]": {"desc": "View someone's vouch reputation", "example": "reputation @User"},
            "report_scam <user> <reason>": {"desc": "Report a scammer — reviewed by an admin before appearing on the public site", "example": "report_scam @User Took payment, never delivered the NFT"},
        }
    },
    "tickets": {
        "name": "Tickets & Support",
        "description": "Create and manage support tickets",
        "emoji": "🎫",
        "color": discord.Color.from_rgb(59, 130, 246),
        "commands": {
            "ticket create": {"desc": "Create a new support ticket", "example": "ticket create"},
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
        "description": "Welcome messages, birthdays and self-assignable roles for this server",
        "emoji": "🎂",
        "color": discord.Color.from_rgb(255, 173, 51),
        "commands": {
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
            "rolemenu delete <menu#>": {"desc": "Delete a role menu (admin)", "example": "rolemenu delete 1"},
        }
    },
    "dev": {
        "name": "Developer Tools",
        "description": "GitHub, registries, networking and utility commands",
        "emoji": "🛠️",
        "color": discord.Color.from_rgb(0, 150, 199),
        "commands": {
            "github user <username>": {"desc": "View a GitHub user profile", "example": "github user Kilo-Org"},
            "github repo <owner/name>": {"desc": "View GitHub repository info", "example": "github repo Kilo-Org/kilocode"},
            "github trending [language]": {"desc": "Trending GitHub repositories this week", "example": "github trending python"},
            "registry npm <package>": {"desc": "Search an npm package", "example": "registry npm express"},
            "registry pypi <package>": {"desc": "Search a Python package on PyPI", "example": "registry pypi requests"},
            "registry docker <image>": {"desc": "Search Docker Hub images", "example": "registry docker nginx"},
            "net http [method] <url>": {"desc": "Make an HTTP request", "example": "net http GET https://example.com"},
            "net headers <url>": {"desc": "Inspect HTTP response headers", "example": "net headers https://example.com"},
            "net dns <domain>": {"desc": "DNS lookup (A, AAAA, MX, NS, TXT, CNAME)", "example": "net dns example.com"},
            "net whois <domain>": {"desc": "WHOIS / ownership info for a domain", "example": "net whois example.com"},
            "net ssl <domain>": {"desc": "Inspect the SSL/TLS certificate", "example": "net ssl example.com"},
            "net domain <domain>": {"desc": "General domain info (WHOIS + DNS + IP)", "example": "net domain example.com"},
            "net ip [ip]": {"desc": "Public IP / location info", "example": "net ip 8.8.8.8"},
            "net statuscode <code>": {"desc": "Explain an HTTP status code", "example": "net statuscode 404"},
            "site <domain>": {"desc": "Website info (online, response, HTTPS, SSL)", "example": "site github.com"},
            "monitor add <url>": {"desc": "Start monitoring a website", "example": "monitor add https://example.com"},
            "monitor remove <url>": {"desc": "Stop monitoring a website", "example": "monitor remove example.com"},
            "monitor list": {"desc": "List monitored websites", "example": "monitor list"},
            "monitor stats <url>": {"desc": "Uptime stats for a monitored site", "example": "monitor stats example.com"},
            "monitor status": {"desc": "Current status of all monitored sites", "example": "monitor status"},
            "code base64 <encode|decode> <text>": {"desc": "Encode or decode Base64", "example": "code base64 encode hello"},
            "code hash <algo> <text>": {"desc": "Compute a hash (md5/sha256/etc.)", "example": "code hash sha256 hello"},
            "code uuid [mode]": {"desc": "Generate a random UUID", "example": "code uuid"},
            "code timestamp <unix>": {"desc": "Convert Unix timestamp to date / Discord format", "example": "code timestamp 1700000000"},
            "code cron <schedule>": {"desc": "Explain a cron expression and next runs", "example": "code cron */10 * * * *"},
            "code json_format <json>": {"desc": "Format / validate a JSON string", "example": "code json_format {\"a\":1}"},
            "convert url_encode <text>": {"desc": "URL-encode a string", "example": "convert url_encode hello world"},
            "convert url_decode <text>": {"desc": "URL-decode a string", "example": "convert url_decode hello%20world"},
            "convert html_escape <text>": {"desc": "Escape a string for HTML", "example": "convert html_escape <b>hi</b>"},
            "convert jwt_decode <token>": {"desc": "Decode a JWT (not validated)", "example": "convert jwt_decode header.payload"},
            "convert json_yaml <json>": {"desc": "Convert JSON to YAML", "example": "convert json_yaml {\"a\":1}"},
            "convert yaml_json <yaml>": {"desc": "Convert YAML to JSON", "example": "convert yaml_json a: 1"},
            "convert xml_json <xml>": {"desc": "Convert XML to JSON", "example": "convert xml_json <a>x</a>"},
            "convert csv_json <csv>": {"desc": "Convert CSV to JSON", "example": "convert csv_json a,b\\n1,2"},
            "convert color_convert <color>": {"desc": "Convert HEX/RGB/HSL color", "example": "convert color_convert #ff5733"},
            "convert px_rem [px] [rem] [base]": {"desc": "Convert px/rem (base 16)", "example": "convert px_rem 16"},
            "format minify <text>": {"desc": "Minify JSON or CSS", "example": "format minify {\"a\": 1}"},
            "format beautify <text>": {"desc": "Format JSON code", "example": "format beautify {\"a\":1}"},
            "format diff <before> <after>": {"desc": "Differences between two texts", "example": "format diff abc abc"},
            "format regex_test <pattern> <text>": {"desc": "Test a regex against text", "example": "format regex_test \\d+ abc123"},
            "format sql_format <sql>": {"desc": "Format an SQL query", "example": "format sql_format select * from t"},
            "format markdown_preview <text>": {"desc": "Live Markdown preview", "example": "format markdown_preview **bold**"},
            "format dockerfile_check <text>": {"desc": "Review a Dockerfile for issues", "example": "format dockerfile_check FROM python:3.12"},
            "format env_check <text>": {"desc": "Validate a .env format (no secrets shown)", "example": "format env_check A=1"},
            "sys chmod <mode>": {"desc": "Convert & explain Linux permissions", "example": "sys chmod 755"},
            "sys subnet <cidr>": {"desc": "Calculate subnet info", "example": "sys subnet 192.168.1.0/24"},
            "sys ports <query>": {"desc": "Look up common ports/services", "example": "sys ports 3306"},
            "sys mime <ext>": {"desc": "Look up a file MIME type", "example": "sys mime pdf"},
            "sys useragent <ua>": {"desc": "Analyze a User-Agent string", "example": "sys useragent Mozilla/5.0..."},
            "weather <city>": {"desc": "Current weather for a city", "example": "weather Madrid"},
            "search <query>": {"desc": "Search the web with AI summary", "example": "search bitcoin"},
            "license <name>": {"desc": "Explain a software license", "example": "license MIT"},
            "protect": {"desc": "Show anti-scam protections status", "example": "protect"},
            "protect toggle <name> <on>": {"desc": "Enable/disable a protection (admin)", "example": "protect toggle phishing true"},
            "protect all <on>": {"desc": "Enable/disable all protections (admin)", "example": "protect all true"},
            "protect_stats": {"desc": "Threats blocked in the last 30 days", "example": "protect_stats"},
        }
    }
}


class ModernHelpMenu(View):
    """Menu de ayuda interactivo: Select de categorias + paginacion por seccion."""

    def __init__(self, ctx, prefix: str, section_usage=None, cmd_usage=None):
        super().__init__(timeout=120)
        self.ctx = ctx
        self.original_user = ctx.author
        self.prefix = prefix
        self.section_usage = section_usage or {}
        self.cmd_usage = cmd_usage or {}
        self.section_order = sorted(
            COMMAND_SECTIONS.keys(),
            key=lambda k: self.section_usage.get(k, 0),
            reverse=True
        )
        self.current_section = None
        self.page = 0
        self.per_page = 7
        self.initial_embed = self._create_home_embed()
        self._add_select()
        self._add_pagination()
        self._update_pagination()

    def _cmd_usage(self, cmd_key: str) -> int:
        total = self.cmd_usage.get(cmd_key, 0)
        if not total and " " in cmd_key:
            total = self.cmd_usage.get(cmd_key.split(" ")[0], 0)
        return total or 0

    def _fmt(self, n: int) -> str:
        n = int(n or 0)
        if n >= 1000000:
            return f"{n / 1000000:.1f}M"
        if n >= 1000:
            return f"{n / 1000:.1f}k"
        return str(n)

    def _pages_for_section(self, key: str) -> int:
        cmds = list(COMMAND_SECTIONS[key]['commands'].items())
        return max(1, (len(cmds) + self.per_page - 1) // self.per_page)

    def _create_home_embed(self) -> discord.Embed:
        embed = discord.Embed(
            color=EMBED_COLOR,
            timestamp=discord.utils.utcnow()
        )
        embed.set_author(
            name="⚡ DTEMPEST COMMAND CENTER ⚡",
            icon_url=self.ctx.bot.user.avatar.url if self.ctx.bot.user.avatar else None
        )
        embed.set_thumbnail(url=THUMBNAIL_URL)

        welcome_text = (
            f"### 👋 Hello, {self.original_user.mention}!\n"
            f"```yaml\n"
            f"Slash Prefix: /\n"
            f"Categories: {len(COMMAND_SECTIONS)}\n"
            f"Commands: {sum(len(sec['commands']) for sec in COMMAND_SECTIONS.values())}+\n"
            f"Status: 🟢 Online\n"
            f"```\n"
        )
        embed.description = welcome_text

        categories_text = ""
        for key in self.section_order:
            data = COMMAND_SECTIONS[key]
            cmd_count = len(data['commands'])
            usage = self._fmt(self.section_usage.get(key, 0))
            usage_badge = f" · 🔥{usage}" if self.section_usage.get(key) else ""
            categories_text += f"{data['emoji']} **{data['name']}** · `{cmd_count} cmds`{usage_badge}\n"

        embed.add_field(
            name="📂 Available Categories",
            value=categories_text,
            inline=True
        )

        info_text = (
            "```fix\n"
            "+ Select menu navigation\n"
            "+ Paginated commands\n"
            "+ Sorted by real usage\n"
            "+ Slash command support\n"
            "```"
        )
        embed.add_field(
            name="✨ Features",
            value=info_text,
            inline=True
        )

        embed.add_field(
            name="💡 Quick Tip",
            value=f"> Use the **dropdown below** to explore each category.\n"
                  f"> Try `/help_search <query>` anytime!\n"
                  f"> ⏱️ Menu active for **2 minutes**.",
            inline=False
        )

        embed.set_footer(
            text=f"DTEMPEST • Requested by {self.original_user.name}",
            icon_url=self.original_user.display_avatar.url
        )
        return embed

    def _create_section_embed(self, key: str, page: int = 0) -> discord.Embed:
        data = COMMAND_SECTIONS[key]
        embed = discord.Embed(
            title=f"{data['emoji']} {data['name'].upper()}",
            color=data['color'],
            timestamp=discord.utils.utcnow()
        )
        embed.set_author(
            name="DTEMPEST Command Center",
            icon_url=self.ctx.bot.user.avatar.url if self.ctx.bot.user.avatar else None
        )
        embed.set_thumbnail(url=THUMBNAIL_URL)

        cmds = list(data['commands'].items())
        pages = self._pages_for_section(key)
        start = page * self.per_page
        page_cmds = cmds[start:start + self.per_page]

        embed.description = (
            f"**{data['description']}**\n"
            f"```diff\n"
            f"+ {len(cmds)} commands | Page {page + 1}/{pages}\n"
            f"+ Use /command for slash commands\n"
            f"```"
        )

        lines = []
        for cmd, info in page_cmds:
            usage = self._cmd_usage(cmd)
            badge = f"  ·  🔥 {self._fmt(usage)}" if usage else ""
            base_name = cmd.split(" ", 1)[0]
            entry = f"**`/{cmd}`**{badge}\n{info['desc']}"
            # Only show a usage example when it's actually different from the
            # bare command name — for no-arg commands ("balance", "faucet",
            # ...) the "example" is just the command repeated, so skip it.
            if info.get('example') and info['example'] not in (cmd, base_name):
                entry += f"\n`/{info['example']}`"
            lines.append(entry)

        embed.add_field(name="📋 Commands", value="\n\n".join(lines), inline=False)

        tips = {
            "economy": "💡 Use /faucet every hour for free tokens",
            "mining": "💡 Upgrade efficiency first for best returns",
            "leveling": "💡 Chat and mine — both feed the same level",
            "stats": "💡 Counters refresh every 10 minutes — Discord's own rate limit for channel renames",
            "games": "💡 Win games to earn bonus tokens",
            "social": "💡 Suggestions help improve the community",
            "ai": "💡 AI can answer crypto and gaming questions",
            "tokens": "💡 Check /sales for latest DTEM trades",
            "nft": "💡 Any WAX collection is accepted — get your memo with /nft deposit first",
            "reputation": "💡 Vouch for someone before you trust a trade with them",
            "tickets": "💡 Provide detailed info for faster support",
            "airdrops": "💡 Be quick — airdrops are time-limited",
            "admin": "🔒 These commands require administrator permissions",
            "network": "💡 Use /help_search to find any command",
            "dev": "🔧 Try /github_repo to explore any project, or /site to inspect a website",
        }
        embed.add_field(
            name="\u200b",
            value=f"> {tips.get(key, '💡 Use these commands wisely')}",
            inline=False
        )

        embed.set_footer(
            text=f"{data['name']} • Use 🏠 to return home • {FOOTER_TEXT}",
            icon_url=self.original_user.display_avatar.url
        )
        return embed

    def _add_select(self):
        select = discord.ui.Select(
            placeholder="🔎 Choose a category...",
            custom_id="help_category_select"
        )
        for key in self.section_order:
            data = COMMAND_SECTIONS[key]
            usage = self.section_usage.get(key, 0)
            select.add_option(
                label=f"{data['name']} ({len(data['commands'])})"[:100],
                emoji=data['emoji'],
                value=key,
                description=f"{self._fmt(usage)} total uses" if usage else "No usage yet"
            )
        select.callback = self._select_callback
        self.add_item(select)

    async def _select_callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_user.id:
            await interaction.response.send_message("❌ This menu is not for you.", ephemeral=True)
            return
        self.current_section = interaction.data['values'][0]
        self.page = 0
        self._update_pagination()
        await interaction.response.edit_message(
            embed=self._create_section_embed(self.current_section, 0),
            view=self
        )

    def _add_pagination(self):
        self.prev_btn = Button(emoji="◀️", style=discord.ButtonStyle.secondary)
        self.prev_btn.callback = self._prev_page
        self.page_btn = Button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True)
        self.home_btn = Button(emoji="🏠", label="Home", style=discord.ButtonStyle.success)
        self.home_btn.callback = self._home
        self.next_btn = Button(emoji="▶️", style=discord.ButtonStyle.secondary)
        self.next_btn.callback = self._next_page
        for b in (self.prev_btn, self.page_btn, self.home_btn, self.next_btn):
            self.add_item(b)

    def _update_pagination(self):
        if not self.current_section:
            self.prev_btn.disabled = True
            self.next_btn.disabled = True
            self.page_btn.label = f"{len(self.section_order)} categories"
        else:
            pages = self._pages_for_section(self.current_section)
            self.prev_btn.disabled = self.page == 0
            self.next_btn.disabled = self.page >= pages - 1
            self.page_btn.label = f"{self.page + 1}/{pages}"

    async def _prev_page(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_user.id:
            await interaction.response.send_message("❌ This menu is not for you.", ephemeral=True)
            return
        if self.page > 0:
            self.page -= 1
            self._update_pagination()
            await interaction.response.edit_message(
                embed=self._create_section_embed(self.current_section, self.page),
                view=self
            )

    async def _next_page(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_user.id:
            await interaction.response.send_message("❌ This menu is not for you.", ephemeral=True)
            return
        pages = self._pages_for_section(self.current_section)
        if self.page < pages - 1:
            self.page += 1
            self._update_pagination()
            await interaction.response.edit_message(
                embed=self._create_section_embed(self.current_section, self.page),
                view=self
            )

    async def _home(self, interaction: discord.Interaction):
        if interaction.user.id != self.original_user.id:
            await interaction.response.send_message("❌ This menu is not for you.", ephemeral=True)
            return
        self.current_section = None
        self.page = 0
        self._update_pagination()
        await interaction.response.edit_message(embed=self._create_home_embed(), view=self)

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True

        timeout_embed = discord.Embed(
            title="⏱️ Menu Expired",
            description="The help menu has expired.\nUse `/help` to open it again.",
            color=discord.Color.red()
        )
        timeout_embed.set_footer(text=FOOTER_TEXT)

        try:
            await self.message.edit(embed=timeout_embed, view=self)
        except discord.HTTPException:
            pass

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.original_user.id:
            await interaction.response.send_message(
                "❌ This menu is only for the command author.",
                ephemeral=True
            )
            return False
        return True


class HelpCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.config_prefix = "."

    async def cog_load(self):
        self.config_prefix = await load_prefix(self.bot)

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
        description="📖 Modern and interactive help menu for DTEMPEST Bot"
    )
    async def help(self, ctx: commands.Context):
        prefix = self.config_prefix
        section_usage, cmd_usage = await self._load_usage()
        view = ModernHelpMenu(ctx, prefix, section_usage, cmd_usage)
        view.message = await ctx.send(embed=view.initial_embed, view=view)

    @commands.hybrid_command(
        name="help_search",
        description="🔍 Search for commands"
    )
    async def help_search(self, ctx: commands.Context, *, query: str):
        query_lower = query.lower()
        results = []

        for section_key, section_data in COMMAND_SECTIONS.items():
            for cmd_name, cmd_info in section_data['commands'].items():
                if (query_lower in cmd_name.lower() or
                    query_lower in cmd_info.get('desc', '').lower()):
                    results.append({
                        'name': cmd_name,
                        'desc': cmd_info.get('desc', ''),
                        'example': cmd_info.get('example', ''),
                        'category': section_data['name'],
                        'emoji': section_data['emoji']
                    })

        if not results:
            embed = discord.Embed(
                title="🔍 Search Results",
                description=f"No commands found for **'{query}'**",
                color=discord.Color.red()
            )
            embed.add_field(
                name="💡 Tips",
                value="• Try different keywords\n• Use general terms like 'mine', 'token', 'wallet'\n• Check the spelling",
                inline=False
            )
            await ctx.send(embed=embed, ephemeral=True)
            return

        embed = discord.Embed(
            title=f"🔍 Search Results for '{query}'",
            description=f"Found **{len(results)}** commands",
            color=EMBED_COLOR
        )

        for i, result in enumerate(results[:10], 1):
            embed.add_field(
                name=f"{result['emoji']} {result['name']}",
                value=f"{result['desc']}\n📝 Example: `/{result['example']}`\n📁 Category: {result['category']}",
                inline=False
            )

        if len(results) > 10:
            embed.set_footer(text=f"Showing 10 of {len(results)} results. • {FOOTER_TEXT}")

        await ctx.send(embed=embed, ephemeral=True)

    @commands.hybrid_command(
        name="help_tutorial",
        description="📚 Interactive tutorial for new users"
    )
    async def help_tutorial(self, ctx: commands.Context):
        view = TutorialView(ctx, self.config_prefix)
        view.message = await ctx.send(embed=view.initial_embed, view=view)


class TutorialView(View):
    def __init__(self, ctx, prefix: str):
        super().__init__(timeout=300)
        self.ctx = ctx
        self.prefix = prefix
        self.current_step = 0
        self.tutorial_steps = [
            {
                'title': '🎯 Welcome to DTEMPEST Bot!',
                'description': 'This tutorial will guide you through the basics.',
                'content': (
                    "**What is DTEMPEST?**\n"
                    "A multifunctional Discord bot for token management, games, and economy.\n\n"
                    "**Key Features:**\n"
                    "• 💰 Multi-chain token system (WAX, ETH, BNB, Polygon)\n"
                    "• ⛏️ Mining system to earn tokens\n"
                    "• 🎮 Fun games to play\n"
                    "• 🤖 AI chat and image generation\n"
                    "• 🪂 Airdrop events\n"
                    "• 🔐 Secure wallet integration"
                ),
                'footer': 'Step 1/5 • Click Next to continue'
            },
            {
                'title': '💳 Setting Up Your Wallet',
                'description': 'Learn how to manage your tokens',
                'content': (
                    "**Getting Started:**\n\n"
                    "1. Use `/balance` to check your token balance\n"
                    "2. Use `/deposit` to get deposit addresses for different chains\n"
                    "3. Use `/withdraw` to transfer tokens out\n"
                    "4. Use `/faucet` every hour for free tokens\n"
                    "5. Use `/vote` on Top.gg for bonus rewards\n\n"
                    "**Supported Chains:** WAX, Ethereum, BNB, Polygon, Base"
                ),
                'footer': 'Step 2/5 • Click Next to continue'
            },
            {
                'title': '⛏️ Mining System',
                'description': 'Earn tokens through mining',
                'content': (
                    "**Start Mining:**\n\n"
                    "1. Use `/mine` to mine blocks\n"
                    "2. Use `/mine_boost` for temporary 2x rewards\n"
                    "3. Check `/mine_leaderboard` to see top miners\n\n"
                    "**Tips:** Mine daily to build your streak!"
                ),
                'footer': 'Step 3/5 • Click Next to continue'
            },
            {
                'title': '🤖 AI & Images',
                'description': 'Chat with AI and generate images',
                'content': (
                    "**AI Commands:**\n\n"
                    "• `/ai <message>` — Chat with DTEMPEST AI\n"
                    "• `/ai_clear` — Clear conversation\n"
                    "• `/chat <message>` — Talk to DTempestV0\n"
                    "• `/imagine <prompt>` — Generate AI images\n"
                    "• `/imagine_models` — View available models\n\n"
                    "**Tips:** AI can answer crypto and gaming questions!"
                ),
                'footer': 'Step 4/5 • Click Next to continue'
            },
            {
                'title': '🚀 Quick Reference',
                'description': 'Essential commands at a glance',
                'content': (
                "**Essential Commands:**\n\n"
                "**Wallet:** `/balance` · `/deposit` · `/withdraw` · `/tip`\n"
                "**Mining:** `/mine` · `/mine_boost` · `/mine_stats`\n"
                "**Free Tokens:** `/faucet` · `/vote` · `/tiprain`\n"
                "**Social:** `/poll create` · `/suggest` · `/giveaway` · `/announce`\n"
                "**AI:** `/ai` · `/imagine` · `/chat` · `/search`\n"
                "**Tools:** `/site` · `/monitor` · `/code base64` · `/code cron`\n"
                "**Dev:** `/github repo` · `/registry npm` · `/registry pypi` · `/registry docker`\n"
                "**Help:** `/help` · `/help_search` · `/help_tutorial`"
            ),
                'footer': 'Step 5/5 • Tutorial Complete! 🎉'
            }
        ]
        self.initial_embed = self._create_tutorial_embed()
        self._add_navigation_buttons()

    def _create_tutorial_embed(self) -> discord.Embed:
        step = self.tutorial_steps[self.current_step]
        embed = discord.Embed(
            title=step['title'],
            description=step['description'],
            color=EMBED_COLOR,
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name='\u200b', value=step['content'], inline=False)
        embed.set_footer(text=step['footer'] + f" • {FOOTER_TEXT}")
        embed.set_thumbnail(url=THUMBNAIL_URL)
        return embed

    def _add_navigation_buttons(self):
        self.clear_items()

        prev_button = Button(
            label='Previous',
            style=discord.ButtonStyle.secondary,
            emoji='⬅️',
            custom_id='tutorial_prev'
        )
        prev_button.callback = self.prev_step
        self.add_item(prev_button)

        home_button = Button(
            label='Home',
            style=discord.ButtonStyle.primary,
            emoji='🏠',
            custom_id='tutorial_home'
        )
        home_button.callback = self.go_home
        self.add_item(home_button)

        next_button = Button(
            label='Next',
            style=discord.ButtonStyle.success,
            emoji='➡️',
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


async def setup(bot):
    await bot.add_cog(HelpCog(bot))
