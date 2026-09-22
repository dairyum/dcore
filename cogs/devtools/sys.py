import ipaddress
import logging
import re

import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

PORT_SERVICES = {
    20: "ftp-data", 21: "ftp", 22: "ssh", 23: "telnet", 25: "smtp", 53: "dns",
    67: "dhcp", 69: "tftp", 80: "http", 110: "pop3", 123: "ntp", 139: "netbios",
    143: "imap", 161: "snmp", 389: "ldap", 443: "https", 445: "smb", 465: "smtps",
    514: "syslog", 587: "smtp-submission", 636: "ldaps", 993: "imaps", 995: "pop3s",
    1080: "socks-proxy", 1433: "mssql", 1521: "oracle", 1701: "l2tp", 1723: "pptp",
    2375: "docker", 3000: "http-alt/dev", 3306: "mysql", 3389: "rdp", 5000: "http-alt",
    5432: "postgresql", 5900: "vnc", 6379: "redis", 8000: "http-alt", 8080: "http-proxy",
    8443: "https-alt", 8888: "http-dev", 9000: "php-fpm/portainer", 9090: "prometheus",
    9200: "elasticsearch", 11211: "memcached", 15672: "rabbitmq-mgmt", 25565: "minecraft",
    27017: "mongodb", 6378: "redis-cluster", 32100: "syncthing",
}
SYM_TO_OCT = {"r": 4, "w": 2, "x": 1}

MIME_TYPES = {
    "html": "text/html", "htm": "text/html", "css": "text/css", "js": "text/javascript",
    "mjs": "text/javascript", "json": "application/json", "xml": "application/xml",
    "txt": "text/plain", "md": "text/markdown", "csv": "text/csv", "pdf": "application/pdf",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
    "svg": "image/svg+xml", "webp": "image/webp", "ico": "image/x-icon", "bmp": "image/bmp",
    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg", "flac": "audio/flac",
    "mp4": "video/mp4", "webm": "video/webm", "mov": "video/quicktime",
    "zip": "application/zip", "gz": "application/gzip", "tar": "application/x-tar",
    "7z": "application/x-7z-compressed", "rar": "application/vnd.rar",
    "doc": "application/msword", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "exe": "application/x-msdownload", "dll": "application/x-msdownload", "sh": "application/x-sh",
    "py": "text/x-python", "java": "text/x-java-source", "c": "text/x-c", "h": "text/x-c",
    "cpp": "text/x-c++src", "go": "text/x-go", "rs": "text/x-rust", "toml": "application/toml",
    "yaml": "application/yaml", "yml": "application/yaml", "wasm": "application/wasm",
    "woff": "font/woff", "woff2": "font/woff2", "ttf": "font/ttf", "otf": "font/otf",
}


class SysOpsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.hybrid_group(name="sys", description="🖥️ Sysadmin tools (chmod, subnet, ports...)", fallback="menu")
    async def sys(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🖥️ Sys Tools",
            description="• `/sys chmod <mode>` · `/sys subnet <cidr>`\n• `/sys ports <query>` · `/sys mime <ext>` · `/sys useragent <ua>`",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        await ctx.send(embed=embed, ephemeral=True)

    # ---------- chmod ----------
    @sys.command(name="chmod", description="🔐 Convert & explain Linux permission modes")
    @app_commands.describe(mode="Octal (755) or symbolic (rwxr-xr-x)")
    async def chmod(self, ctx: commands.Context, mode: str):
        await ctx.defer()
        try:
            if re.fullmatch(r"[0-7]{3,4}", mode):
                digits = mode[-3:]
                sym = "".join(self._oct_to_sym(int(d)) for d in digits)
                octal = mode
            elif re.fullmatch(r"(r|-)(w|-)(x|-)(r|-)(w|-)(x|-)(r|-)(w|-)(x|-)", mode):
                sym = mode
                nums = [self._sym_to_oct(grp) for grp in (mode[0:3], mode[3:6], mode[6:9])]
                octal = "".join(str(n) for n in nums)
            else:
                raise ValueError("use a valid octal (e.g. 755) or symbolic (e.g. rwxr-xr-x) mode")
        except ValueError as e:
            await self._err(ctx, str(e))
            return

        digits = octal[-3:]
        embed = discord.Embed(
            title="🔐 chmod",
            description=f"**Octal:** `{octal}`  ·  **Symbolic:** `{sym}`",
            color=discord.Color.from_rgb(0, 240, 255),
        )
        name_map = {"User (owner)": 0, "Group": 1, "Others": 2}
        for label in name_map:
            d = digits[name_map[label]]
            s = sym[name_map[label] * 3:name_map[label] * 3 + 3]
            bits = ", ".join(p for p, on in zip(("r", "w", "x"), s) if on != "-")
            embed.add_field(name=f"{label} · {d} ({s})", value=bits if bits else "no permissions", inline=True)
        await ctx.send(embed=embed)

    def _sym_to_oct(self, grp):
        total = 0
        for i, ch in enumerate(grp):
            if ch != "-":
                total += [4, 2, 1][i]
        return total

    def _oct_to_sym(self, num):
        bits = [4, 2, 1]
        out = []
        for b in bits:
            out.append("-" if num < b else "r" if b == 4 else "w" if b == 2 else "x")
            num = num % b if num >= b else num
        return "".join(out)

    # ---------- subnet ----------
    @sys.command(name="subnet", description="🧮 Calculate subnet information")
    @app_commands.describe(cidr="CIDR, e.g. 192.168.1.0/24")
    async def subnet(self, ctx: commands.Context, cidr: str):
        await ctx.defer()
        try:
            net = ipaddress.ip_network(cidr, strict=False)
        except ValueError as e:
            await self._err(ctx, f"Invalid CIDR: {e}")
            return
        mask = net.netmask
        if net.version == 4:
            total = 1 << (32 - net.prefixlen)
            hosts = total - 2 if total >= 2 else 0
            usable = f"{net.network_address + 1} → {net.broadcast_address - 1}" if hosts else "n/a"
            broadcast = str(net.broadcast_address)
        else:
            hosts = 2 ** (128 - net.prefixlen)
            usable = "n/a"
            broadcast = "n/a"
        embed = discord.Embed(title=f"🧮 Subnet — {cidr}", color=discord.Color.from_rgb(0, 240, 255))
        embed.add_field(name="Network", value=str(net.network_address), inline=True)
        embed.add_field(name="Mask", value=str(mask), inline=True)
        embed.add_field(name="Prefix", value=f"/{net.prefixlen}", inline=True)
        embed.add_field(name="Total hosts", value=str(hosts), inline=True)
        embed.add_field(name="Usable hosts", value=str(usable), inline=True)
        embed.add_field(name="Broadcast", value=broadcast, inline=True)
        if net.version == 4 and hosts:
            embed.add_field(name="First / Last", value=usable if hosts else "n/a", inline=False)
        await ctx.send(embed=embed)

    # ---------- ports ----------
    @sys.command(name="ports", description="🔌 Look up common ports and services")
    @app_commands.describe(query="Port number or service name (e.g. 3306 or mysql)")
    async def ports(self, ctx: commands.Context, query: str):
        await ctx.defer()
        q = query.strip().lower()
        matches = []
        if q.isdigit():
            port = int(q)
            svc = PORT_SERVICES.get(port)
            matches.append((port, svc or "Unknown service"))
            if not svc:
                await ctx.send(embed=discord.Embed(
                    title="🔌 Port", description=f"Port `{port}` — not in the common list.", color=discord.Color.blue()
                ))
                return
        else:
            for port, svc in PORT_SERVICES.items():
                if q in svc or q == svc.split("/")[0]:
                    matches.append((port, svc))
        if not matches:
            await ctx.send(embed=discord.Embed(
                title="🔌 Ports", description=f"No known service matches `{q}`.", color=discord.Color.red()
            ))
            return
        embed = discord.Embed(title="🔌 Ports", color=discord.Color.from_rgb(0, 240, 255))
        for port, svc in matches[:12]:
            embed.add_field(name=f"{port}", value=svc, inline=True)
        await ctx.send(embed=embed)

    # ---------- mime ----------
    @sys.command(name="mime", description="📂 Look up the MIME type of a file extension")
    @app_commands.describe(ext="Extension or filename (e.g. pdf or file.pdf)")
    async def mime(self, ctx: commands.Context, ext: str):
        await ctx.defer()
        e = ext.rsplit(".", 1)[-1].lower() if "." in ext else ext.lower()
        mime_type = MIME_TYPES.get(e)
        if not mime_type:
            await ctx.send(embed=discord.Embed(
                title="📂 MIME", description=f"No MIME type known for `.{e}`.", color=discord.Color.red()
            ))
            return
        emb = discord.Embed(title="📂 MIME Type", color=discord.Color.from_rgb(0, 240, 255))
        emb.add_field(name="Extension", value=f"`.{e}`", inline=True)
        emb.add_field(name="MIME", value=f"`{mime_type}`", inline=True)
        await ctx.send(embed=emb)

    # ---------- useragent ----------
    @sys.command(name="useragent", description="🧭 Analyze a User-Agent string")
    @app_commands.describe(ua="User-Agent string")
    async def useragent(self, ctx: commands.Context, ua: str):
        await ctx.defer()
        browser = "Unknown"
        b_patterns = [
            ("Chrome", r"Chrome/([\d.]+)"), ("Firefox", r"Firefox/([\d.]+)"),
            ("Safari", r"Safari/([\d.]+)"), ("Edge", r"Edg/([\d.]+)"),
            ("Opera", r"OPR/([\d.]+)"), ("Brave", r"Brave/([\d.]+)"),
            ("IE", r"MSIE ([\d.]+)"),
        ]
        for name, pat in b_patterns:
            m = re.search(pat, ua)
            if m:
                browser = f"{name} {m.group(1)}"
                if name == "Safari" and "Chrome/" in ua:
                    browser = "Chrome-like (Safari)"
                break

        os_name = "Unknown"
        os_patterns = [
            ("Windows", r"Windows NT ([\d.]+)"), ("macOS", r"Mac OS X ([\d_.]+)"),
            ("Linux", r"X11; Linux"), ("Android", r"Android ([\d.]+)"),
            ("iOS", r"iPhone OS ([\d_]+)"), ("iOS", r"like Mac OS X"), ("iPadOS", r"iPad;"),
        ]
        for name, pat in os_patterns:
            if re.search(pat, ua):
                m = re.search(pat, ua)
                ver = m.group(1).replace("_", ".") if m and m.groups() else ""
                os_name = f"{name} {ver}".strip()
                break

        mobile = "📱 Mobile" if re.search(r"Mobile|Android", ua) else "🖥️ Desktop/Other"
        embed = discord.Embed(title="🧭 User-Agent", color=discord.Color.from_rgb(0, 240, 255))
        embed.add_field(name="Browser", value=browser, inline=True)
        embed.add_field(name="OS", value=os_name, inline=True)
        embed.add_field(name="Device", value=mobile, inline=False)
        embed.add_field(name="Full UA", value=f"```\n{ua[:900]}```", inline=False)
        await ctx.send(embed=embed)

    async def _err(self, ctx, msg):
        await ctx.send(embed=discord.Embed(title="❌ Sys", description=msg, color=discord.Color.red()))
