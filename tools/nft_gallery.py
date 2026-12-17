"""Render six collection cards at a time, with a featured layout for one NFT."""
import asyncio
from collections import OrderedDict
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import logging
import math
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, ImageDraw, ImageOps

from tools.faucet_card_gen import ROOT, _font, _fit_font
from tools.provider_access import provider_request

log = logging.getLogger(__name__)
PAGE_SIZE = 6
WIDTH = 1080
GATEWAYS = ("https://gateway.pinata.cloud/ipfs/", "https://ipfs.io/ipfs/")
THUMB_DIR = ROOT / ".dcore-live" / "nft-thumbnails"
THUMB_LIMIT = 128
GATEWAY_DELAY = 1.25
BACKUP_DELAY = 0.85
ART_TIMEOUT = 10.0
MEDIA_LIMIT = 12 * 1024 * 1024
CARD_ICON = ROOT / "assets/help/emojis/dcore_nft.png"
CID = re.compile(r"(?:Qm[1-9A-HJ-NP-Za-km-z]{44}|b[a-z2-7]{40,100})(?:/[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,120}){0,5}")


def ipfs_path(raw):
    """Only use content IDs, never fetch a URL supplied by NFT metadata directly."""
    if not isinstance(raw, str) or len(raw) > 768:
        return None
    value = raw.strip()
    if value.startswith("ipfs://"):
        value = value[7:].removeprefix("ipfs/")
    elif value.startswith(("https://", "http://")):
        try:
            value = urlsplit(value).path.partition("/ipfs/")[2]
        except ValueError:
            return None
    return value if CID.fullmatch(value) else None


def media_fields(nft):
    raw = nft.get("data") or {}
    if not isinstance(raw, dict):
        raw = {}
    template = raw.get("template") or {}
    fields = [nft, raw, raw.get("data"), raw.get("immutable_data"),
              template.get("immutable_data") if isinstance(template, dict) else None]
    result = {}
    for item in fields:
        if not isinstance(item, dict):
            continue
        for key in ("img", "image", "video", "imgback", "rarity"):
            if isinstance(item.get(key), str) and item[key].strip():
                result.setdefault(key, item[key].strip())
    return result


def sources(fields):
    for key in ("img", "image", "video", "imgback"):
        path = ipfs_path(fields.get(key))
        if path:
            yield path, key == "video"


def video_frame(raw):
    executable = shutil.which(os.getenv("FFMPEG_EXECUTABLE") or "ffmpeg")
    if not executable:
        return None
    if raw[4:8] == b'ftyp':
        container = 'mov'
    elif raw.startswith(bytes.fromhex('1a45dfa3')):
        container = 'matroska'
    else:
        return None
    temp = ROOT / '.dcore-live'
    temp.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=temp) as folder:
        path = Path(folder) / "asset.bin"
        path.write_bytes(raw)
        for offset in ("0.55", "0"):
            result = subprocess.run(
                [executable, "-v", "error", "-nostdin", "-threads", "1", "-max_alloc", "67108864",
                 "-protocol_whitelist", "file", "-f", container, "-ss", offset, "-i", str(path),
                 "-an", "-sn", "-dn", "-frames:v", "1", "-vf", "scale=512:600:force_original_aspect_ratio=decrease",
                 "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode == 0 and result.stdout:
                return result.stdout
    return None


def decode(raw, video=False):
    if video or raw[4:8] == b'ftyp':
        raw = video_frame(raw)
        if not raw:
            return None
    with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "GIF", "WEBP")) as image:
        if image.width * image.height > 18_000_000:
            return None
        image.thumbnail((512, 600), Image.Resampling.LANCZOS)
        return ImageOps.exif_transpose(image).convert("RGBA")


def thumbnail_path(key):
    path, video = key
    digest = sha256(f"v1:{int(video)}:{path}".encode()).hexdigest()
    return THUMB_DIR / (digest + ".png")


def read_thumbnail(key):
    try:
        with Image.open(thumbnail_path(key), formats=("PNG",)) as image:
            if image.width <= 512 and image.height <= 600:
                return image.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        pass
    return None


def save_thumbnail(key, image):
    # Cache only public IPFS artwork, never a user's rendered inventory.
    THUMB_DIR.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=THUMB_DIR) as folder:
        temp = Path(folder) / "thumb.png"
        image.save(temp)
        temp.replace(thumbnail_path(key))
    files = list(THUMB_DIR.glob("*.png"))
    if len(files) > THUMB_LIMIT:
        for old in sorted(files, key=lambda file: file.stat().st_mtime)[:-THUMB_LIMIT]:
            old.unlink(missing_ok=True)


class GalleryMedia:
    """Share only public artwork. Ownership and selection are rendered anew."""
    def __init__(self, api):
        self.api = api
        self.cache = OrderedDict()
        self.fields = OrderedDict()
        self.requests = asyncio.Semaphore(3)
        self.render_slots = asyncio.Semaphore(2)
        self.pending = {}

    async def _metadata(self, rows):
        result = {str(row['asset_id']): media_fields(row) for row in rows}
        missing = []
        for aid, fields in result.items():
            if not any(sources(fields)):
                if aid in self.fields:
                    fields.update(self.fields[aid])
                elif aid.isascii() and aid.isdigit():
                    missing.append(aid)
        if missing and self.api:
            try:
                data = await asyncio.wait_for(self.api('/assets', {'ids': ','.join(missing),
                                                                   'limit': len(missing)}), 5)
                for nft in data:
                    aid = str(nft.get('asset_id'))
                    if aid in missing:
                        fields = media_fields(nft)
                        if any(sources(fields)):
                            self.fields[aid] = fields
                            result[aid].update(fields)
                while len(self.fields) > 512:
                    self.fields.popitem(last=False)
            except Exception as exc:
                log.info("NFT metadata fallback unavailable (%s)", type(exc).__name__)
        return result

    async def _gateway(self, session, gateway, key):
        path, video = key
        try:
            async with self.requests:
                async with provider_request(session, "get", gateway + path, allow_redirects=False) as response:
                    if response.status != 200 or (response.content_length or 0) > MEDIA_LIMIT:
                        return None
                    content = bytearray()
                    async for chunk in response.content.iter_chunked(65536):
                        content.extend(chunk)
                        if len(content) > MEDIA_LIMIT:
                            return None
                return await asyncio.to_thread(decode, content, video)
        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, SyntaxError,
                Image.DecompressionBombError, subprocess.SubprocessError) as exc:
            log.debug("NFT gateway %s unavailable (%s)", gateway, type(exc).__name__)
            return None

    async def _download(self, key):
        # Only start a second request if the first one fails or stalls.
        timeout = aiohttp.ClientTimeout(total=18 if key[1] else 9, connect=4, sock_read=9)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            first = asyncio.create_task(self._gateway(session, GATEWAYS[0], key))
            jobs = [first]
            try:
                done, _ = await asyncio.wait(jobs, timeout=GATEWAY_DELAY)
                if done and first.result() is not None:
                    return first.result()
                jobs.append(asyncio.create_task(self._gateway(session, GATEWAYS[1], key)))
                for task in asyncio.as_completed(jobs):
                    image = await task
                    if image is not None:
                        return image
            finally:
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)
        return None

    async def _fetch(self, key):
        image = await asyncio.to_thread(read_thumbnail, key)
        if image is None:
            image = await self._download(key)
            if image is None:
                return None
            try:
                await asyncio.to_thread(save_thumbnail, key, image)
            except OSError:
                log.debug("NFT thumbnail disk cache unavailable", exc_info=True)
        self.cache[key] = image
        while len(self.cache) > 48:
            self.cache.popitem(last=False)
        return image

    def _request(self, key):
        if key not in self.pending:
            task = self.pending[key] = asyncio.create_task(self._fetch(key))
            def finished(job):
                self.pending.pop(key, None)
                if not job.cancelled() and job.exception():
                    log.warning("NFT thumbnail failed (%s)", type(job.exception()).__name__)
            task.add_done_callback(finished)
        return self.pending[key]

    async def _art(self, fields):
        keys = list(dict.fromkeys(sources(fields)))
        pending = set()
        deadline = asyncio.get_running_loop().time() + ART_TIMEOUT
        while keys or pending:
            if keys:
                key = keys.pop(0)
                if key in self.cache:
                    self.cache.move_to_end(key)
                    return self.cache[key]
                pending.add(self._request(key))
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            # Keep the video request alive while loading its backup image.
            wait = min(BACKUP_DELAY, remaining / (len(keys) + 1)) if keys else remaining
            done, pending = await asyncio.wait(pending, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if not task.cancelled() and not task.exception() and task.result() is not None:
                    return task.result()
        # Shared downloads can still warm the cache for the next refresh.
        if pending:
            log.info("NFT artwork still loading after %.1fs, using placeholder", ART_TIMEOUT)
        return None

    async def render(self, cards, page, pages):
        fields = await self._metadata([c['nft'] for c in cards])
        async def populate(card):
            metadata = fields[str(card['nft']['asset_id'])]
            card['rarity'] = metadata.get('rarity', '')
            try:
                card['art'] = await self._art(metadata)
            except Exception as exc:
                log.info("NFT thumbnail fallback (%s)", type(exc).__name__)
        await asyncio.gather(*(populate(card) for card in cards))
        async with self.render_slots:
            return await asyncio.to_thread(draw_gallery, cards, page, pages)


@lru_cache(maxsize=1)
def emblem():
    with Image.open(CARD_ICON) as source:
        return source.convert("RGBA")


@lru_cache(maxsize=4)
def background(height):
    # Indigo and cyan light behind the collection. Generate at low resolution,
    # then add crisp stars, orbital lines and facets at the output resolution.
    small = Image.new('RGB', (135, height // 8))
    pixels = []
    for y in range(small.height):
        for x in range(small.width):
            u, v = x / 135, y / small.height
            glow = math.exp(-((u - .14)**2 * 10 + (v - .4)**2 * 3))
            aqua = math.exp(-((u - 1)**2 * 9 + (v - .9)**2 * 4))
            pixels.append((int(7 + 47 * glow), int(11 + 17 * glow + 38 * aqua), int(30 + 79 * glow + 51 * aqua)))
    small.putdata(pixels)
    canvas = small.resize((WIDTH, height), Image.Resampling.BICUBIC)
    d = ImageDraw.Draw(canvas, 'RGBA')
    rand = random.Random(37)
    for _ in range(height // 2):
        x, y = rand.randrange(WIDTH), rand.randrange(height)
        r = rand.choice([1, 1, 1, 2])
        d.ellipse((x-r, y-r, x+r, y+r), fill=(185, 207, 255, rand.randrange(25, 148)))
    for radius in (295, 311, 425, 503):
        cx, cy = 215, height // 2
        d.ellipse((cx-radius, cy-radius, cx+radius, cy+radius), outline=(175, 156, 255, 38), width=2)
    for x, y, r in [(44, 144, 9), (WIDTH-57, 65, 13), (WIDTH-103, 113, 6), (53, height-61, 8)]:
        d.polygon([(x,y-r),(x+2,y-2),(x+r,y),(x+2,y+2),(x,y+r),(x-2,y+2),(x-r,y),(x-2,y-2)],fill=(162,225,255,208))
    return canvas


def label(d, x, y, text, size, width, color='#f6f6ff', *, display=False, anchor='lm'):
    text = ' '.join(str(text).split())[:90]
    font = _fit_font(d, text, size, width, display)
    if font.size < size * .74:
        font = _font(int(size * .74), display)
        while text and d.textlength(text + '…', font=font) > width:
            text = text[:-1]
        text += '…'
    d.text((x, y), text, font=font, fill=color, anchor=anchor)


def artwork(canvas, card, x, y, w, h):
    art = card.get('art')
    if art is None:
        art = emblem()
        w, h, x, y = w//2, h//2, x+w//4, y+h//4
    art = ImageOps.contain(art, (w,h), Image.Resampling.LANCZOS)
    canvas.paste(art, (x+(w-art.width)//2, y+(h-art.height)//2), art)


def state_color(state):
    return {'Selected':'#64edfc', 'Keep':'#ffd38f', 'Available':'#63f4c4', 'Listed':'#c4a1ff'}.get(state, '#ffc883')


def listing_price(nft):
    amount = nft.get('list_price')
    token = nft.get('list_token')
    if not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount <= 0 or not token:
        return 'Price unavailable'
    return f"{str(amount).removesuffix('.0')} {token}"


def price_label(d, x, y, text, size, width):
    # Never truncate or round a purchase amount to make it fit a card.
    font = _fit_font(d, text, size, width)
    if font.size < 23 or d.textlength(text, font=font) > width:
        text = 'View price'
        font = _font(28)
    d.text((x, y), text, font=font, anchor='lm', fill='#63f4c4')


def draw_gallery(cards, page, pages):
    count = len(cards)
    store = 'price' in cards[0]
    cols = 2 if count in (2,4) else 3
    height = 608 if count == 1 else 151 + 510 * math.ceil(count / cols)
    image = background(height).copy()
    d = ImageDraw.Draw(image)
    if count == 1:
        card = cards[0]
        nft = card['nft']
        d.rounded_rectangle((63, 43, 452, 565), 26, fill='#11172f', outline='#a38cff', width=4)
        d.rounded_rectangle((73, 53, 442, 555), 18, fill='#060a19', outline='#564481', width=2)
        artwork(image, card, 82, 60, 352, 488)
        icon = emblem().resize((56,58), Image.Resampling.LANCZOS)
        image.paste(icon, (507, 83), icon)
        label(d, 582, 111, 'DCORE   /   NFT STORE' if store else 'DCORE   /   MY NFTS', 28, 396, '#bbbcf8')
        name = nft.get('name') or 'Untitled'
        label(d, 505, 211, name, 85, 510, display=True)
        label(d, 509, 282, nft.get('collection') or 'Unknown collection', 39, 507, '#84dcfe')
        d.line((510, 333, 1008, 333), fill='#38466a', width=2)
        template = nft.get('template_id')
        details = [('MINT', f"#{nft.get('mint') or '—'}"), ('TEMPLATE', template if template not in (None,'0','-1') else '—')]
        if not store and card['copies'] > 1:
            details[0] = ('AVAILABLE', f"{card['available']} / {card['copies']}")
        for x, (key, value) in zip([510, 748], details):
            label(d, x, 381, key, 25, 210, '#a9b5d4')
            label(d, x, 430, value, 43, 235)
        if store:
            price_label(d, 510, 515, card['price'], 49, 500)
        else:
            accent = state_color(card['state'])
            d.ellipse((510, 510, 526, 526), fill=accent)
            label(d, 543, 517, card['state'], 31, 240, accent)
            if card['copies'] > 1:
                label(d, 1007, 517, f"{card['copies']} copies", 31, 211, '#dcdbff', anchor='rm')
            elif card.get('rarity'):
                label(d, 1007, 517, card['rarity'].upper(), 30, 213, '#d5b1ff', anchor='rm')
    else:
        icon = emblem().resize((72,74), Image.Resampling.LANCZOS)
        image.paste(icon,(43,28),icon)
        label(d, 138, 61, 'NFT Store' if store else 'My NFTs', 56, 500, display=True)
        label(d, 965, 65, f'{page + 1}   /   {pages}', 34, 290, '#cfdbfd', anchor='rm')
        for i, card in enumerate(cards):
            nft = card['nft']
            line, column = divmod(i,cols)
            n = min(cols, count-line*cols)
            w = 386 if cols == 2 else 316
            x = (WIDTH-(w+24)*n+24)//2 + column*(w+24)
            y = 135 + line*510
            state = card.get('state')
            accent = state_color(state)
            border = accent if state in ('Selected','Keep') else '#655d98'
            d.rounded_rectangle((x,y,x+w,y+484),22,fill='#101a34',outline=border,width=4 if state=='Selected' else 2)
            d.rounded_rectangle((x+11,y+11,x+w-11,y+347),14,fill='#080d21')
            artwork(image, card, x+15, y+14, w-30,330)
            label(d,x+18,y+378,nft.get('name') or 'Untitled',36,w-36,display=True)
            if store:
                mint = str(nft.get('mint') or '—')
                label(d,x+18,y+416,nft.get('collection') or 'Unknown collection',26,w-129,'#b4c4ea')
                label(d,x+w-17,y+416,f'#{mint}',25,88,'#d5b1ff',anchor='rm')
                price_label(d,x+18,y+456,card['price'],32,w-36)
                continue
            label(d,x+18,y+416,nft.get('collection') or 'Unknown collection',27,w-36,'#b4c4ea')
            badge = f"×{card['copies']}" if card['copies'] > 1 else f"#{nft.get('mint') or str(nft['asset_id'])[-5:]}"
            label(d,x+18,y+456,state,26,w-135,accent)
            label(d,x+w-17,y+456,badge,28,109,'#ecf4ff',anchor='rm')
    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=93, subsampling=0)
    buffer.seek(0)
    return buffer
