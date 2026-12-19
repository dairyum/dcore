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
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, ImageChops, ImageDraw, ImageOps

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
CARD_ICON = ROOT / "dashboard/public/orbit/mark.png"
GALLERY_ART = ROOT / "assets/nft-market/lunar-gallery.png"
MARKET_ART = ROOT / "assets/nft-market/orbital-market.png"
GALLERY_COLOR = 0xFF994C
ORANGE = f"#{GALLERY_COLOR:06x}"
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

    async def render(self, cards, page, pages, *, market=False, heading=None):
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
            return await asyncio.to_thread(draw_gallery, cards, page, pages, market=market, heading=heading)


@lru_cache(maxsize=1)
def emblem():
    with Image.open(CARD_ICON) as source:
        return source.convert("RGBA")


def brand_mark(canvas, x, y, size):
    # Match the dashboard's mix-blend-mode: screen on the dark logo tile.
    icon = emblem().resize((size, size), Image.Resampling.LANCZOS).convert("RGB")
    area = canvas.crop((x, y, x + size, y + size))
    canvas.paste(ImageChops.screen(area, icon), (x, y))


@lru_cache(maxsize=6)
def background(height, market=False):
    with Image.open(MARKET_ART if market else GALLERY_ART) as source:
        if market and height > 700:
            # Align the freighter with the header and the dock with the last row.
            scene = ImageOps.fit(source.convert("RGB"), (WIDTH, 608), Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (WIDTH, height), "#030303")
            canvas.paste(scene.crop((0, 0, WIDTH, 304)), (0, 0))
            canvas.paste(scene.crop((0, 304, WIDTH, 608)), (0, height - 304))
            return canvas
        return ImageOps.fit(source.convert("RGB"), (WIDTH, height), Image.Resampling.LANCZOS,
                            centering=(1, .5))


def gallery_title(d, name):
    """Keep the real name visible on two lines before resorting to an ellipsis."""
    text = " ".join(str(name).split())[:120] or "Untitled"
    width = 512
    for size in range(56, 37, -2):
        font = _font(size)
        if d.textlength(text, font=font) <= width:
            label(d, 492, 193, text, size, width)
            return
        choices = [i for i, char in enumerate(text) if char == " "
                   and max(d.textlength(text[:i], font=font), d.textlength(text[i+1:], font=font)) <= width]
        if choices:
            split = min(choices, key=lambda i: abs(i - len(text)/2))
            for line, y in zip((text[:split], text[split+1:]), (193-size*.55, 193+size*.55)):
                label(d, 492, int(y), line, size, width)
            return
    label(d, 492, 193, text, 50, width)


def label(d, x, y, text, size, width, color='#f6f6f5', *, anchor='lm'):
    text = ' '.join(str(text).split())[:90]
    font = _fit_font(d, text, size, width)
    if font.size < size * .74:
        font = _font(int(size * .74))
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
    return {'Selected': ORANGE, 'Keep': '#f4c68a', 'Available': '#84dbaf', 'Listed': ORANGE}.get(state, '#c3c5c9')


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
    d.text((x, y), text, font=font, anchor='lm', fill=ORANGE)


def draw_gallery(cards, page, pages, *, market=False, heading=None):
    count = len(cards)
    store = 'price' in cards[0]
    cols = 2 if count in (2,4) else 3
    height = 608 if count == 1 else 151 + 510 * math.ceil(count / cols)
    image = background(height, market).copy()
    heading = heading or ('NFT Market' if market else ('NFT Store' if store else 'My NFTs'))
    d = ImageDraw.Draw(image)
    if count == 1:
        card = cards[0]
        nft = card['nft']
        d.rounded_rectangle((40, 38, 442, 570), 26, fill='#18191b', outline='#48494b', width=2)
        d.rounded_rectangle((51, 49, 431, 559), 18, fill='#0e0f10')
        artwork(image, card, 56, 54, 370, 500)
        brand_mark(image, 483, 49, 65)
        if market:
            label(d, 555, 81, heading, 32, 215)
        else:
            label(d, 555, 81, 'DCORE', 32, 135)
            label(d, 688, 81, '/   ' + heading, 29, 212, '#babbbd')
        gallery_title(d, nft.get('name') or 'Untitled')
        label(d, 493, 283, nft.get('collection') or 'Unknown collection', 34, 530, ORANGE)
        d.line((493, 327, 1021, 327), fill='#37383a', width=2)
        template = nft.get('template_id')
        details = [('Mint', f"#{nft.get('mint') or '—'}"),
                   ('Template', template if template not in (None, '0', '-1', 0, -1) else '—')]
        if not store and card['copies'] > 1:
            details[0] = ('Available', f"{card['available']} / {card['copies']}")
        for x, (key, value) in zip((493, 756), details):
            label(d, x, 368, key, 27, 225, '#b5b6b8')
            label(d, x, 417, value, 42, 255)
        if store:
            if market:
                d.rounded_rectangle((492, 456, 1021, 530), 16, fill='#18191b', outline='#3b3c3e', width=2)
            price_label(d, 513 if market else 494, 493, card['price'], 45, 487 if market else 520)
        else:
            accent = state_color(card['state'])
            right = 1021 if card['copies'] > 1 or card.get('rarity') else 570 + int(d.textlength(card['state'], font=_font(29)))
            d.rounded_rectangle((492, 467, right, 533), 16, fill='#18191b', outline='#3b3c3e', width=2)
            d.ellipse((514, 493, 528, 507), fill=accent)
            label(d, 544, 499, card['state'], 29, 221, accent)
            if card['copies'] > 1:
                label(d, 999, 499, f"{card['copies']} copies", 28, 220, '#dededf', anchor='rm')
            elif card.get('rarity'):
                label(d, 999, 499, card['rarity'].title(), 28, 220, '#dededf', anchor='rm')
    else:
        brand_mark(image, 34, 25, 76)
        label(d, 121, 62, heading, 49, 500)
        label(d, 548 if market else 709, 63, f'{page + 1}  /  {pages}', 32, 140, ORANGE, anchor='rm')
        for i, card in enumerate(cards):
            nft = card['nft']
            line, column = divmod(i,cols)
            n = min(cols, count-line*cols)
            w = 386 if cols == 2 else 316
            x = (WIDTH-(w+24)*n+24)//2 + column*(w+24)
            y = 135 + line*510
            state = card.get('state')
            accent = state_color(state)
            border = accent if state in ('Selected','Keep') else '#414245'
            d.rounded_rectangle((x,y,x+w,y+484),22,fill='#1b1c1e',outline=border,width=4 if state=='Selected' else 2)
            d.rounded_rectangle((x+11,y+11,x+w-11,y+347),14,fill='#101112')
            artwork(image, card, x+15, y+14, w-30,330)
            label(d,x+18,y+378,nft.get('name') or 'Untitled',36,w-36)
            if store:
                mint = str(nft.get('mint') or '—')
                label(d,x+18,y+416,nft.get('collection') or 'Unknown collection',26,w-129,'#bcbec2')
                label(d,x+w-17,y+416,f'#{mint}',25,88,'#ffac6d',anchor='rm')
                price_label(d,x+18,y+456,card['price'],32,w-36)
                continue
            label(d,x+18,y+416,nft.get('collection') or 'Unknown collection',27,w-36,'#bcbec2')
            badge = f"×{card['copies']}" if card['copies'] > 1 else f"#{nft.get('mint') or str(nft['asset_id'])[-5:]}"
            label(d,x+18,y+456,state,26,w-135,accent)
            label(d,x+w-17,y+456,badge,28,109,'#efefee',anchor='rm')
    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=93, subsampling=0)
    buffer.seek(0)
    return buffer
