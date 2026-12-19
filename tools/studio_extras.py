"""Local Studio utilities. Untrusted media never supplies paths or command flags."""

import difflib
import io
import re
import subprocess
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree

from dateutil import parser, tz
from PIL import Image

from tools.studio_media import StudioError, decode

UTC = timezone.utc


def timezones(arg, now):
    clock, _, zones = arg.partition("|")
    names = zones.split() or ["UTC", "America/New_York", "Europe/London", "Asia/Tokyo"]
    if not 1 <= len(names) <= 10:
        raise StudioError("Choose up to ten time zones.")
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        places = [ZoneInfo(name) for name in names]
        local = (
            parser.parse(
                clock.strip(),
                default=now.astimezone(places[0]).replace(
                    tzinfo=None, hour=0, minute=0, second=0, microsecond=0
                ),
            )
            if clock.strip()
            else now
        )
        if not local.tzinfo:
            local = local.replace(tzinfo=places[0])
            if not tz.datetime_exists(local) or tz.datetime_ambiguous(local):
                raise StudioError(
                    "This time skips or repeats during a clock change. Supply an explicit UTC offset."
                )
        return "\n".join(
            f"**{zone.key}** · {local.astimezone(zone):%a %d %b, %H:%M %Z}"
            for zone in places
        )
    except (ValueError, OverflowError, ZoneInfoNotFoundError):
        raise StudioError(
            "Use a date or time followed by | and IANA time zones."
        ) from None


def reminder(arg, now):
    when, _, body = arg.partition("|")
    match = re.fullmatch(
        r"(?:in\s+)?(\d{1,5})\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|w)\b(.*)",
        when.strip(),
        re.IGNORECASE,
    )
    if match:
        n, unit, tail = match.groups()
        delta = (
            int(n)
            * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit.lower()[0]]
        )
        due = now + timedelta(seconds=delta)
        body = (tail + " " + body).strip()
    else:
        match = re.fullmatch(
            r"(today|tomorrow)(?: at)?\s+(\d{1,2}(?::\d{2})?(?:\s*[ap]m)?)\b(.*)",
            when.strip(),
            re.IGNORECASE,
        )
        try:
            if match:
                day, clock, tail = match.groups()
                base = now.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ) + timedelta(days=int(day.lower() == "tomorrow"))
                due = parser.parse(clock, default=base)
                body = (tail + " " + body).strip()
            else:
                due = datetime.fromisoformat(when.strip())
                if not due.tzinfo:
                    due = due.replace(tzinfo=UTC)
        except (ValueError, OverflowError):
            raise StudioError(
                "Use in 20 minutes, tomorrow at 5pm, or an ISO date followed by | and a message."
            ) from None
    body = re.sub(r"^\s*(?:to\s+)?", "", body).strip()
    if not 0 < (due - now).total_seconds() <= 365 * 86400 or not 1 <= len(body) <= 1000:
        raise StudioError(
            "Choose a future time within one year and a message of 1–1,000 characters."
        )
    return due.timestamp(), body


def document(filename, data):
    ext = Path(filename).suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader

            pdf = PdfReader(io.BytesIO(data))
            if len(pdf.pages) > 40:
                raise StudioError("Limit PDFs to 40 pages.")
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        elif ext == ".docx":
            with zipfile.ZipFile(io.BytesIO(data)) as doc:
                if doc.getinfo("word/document.xml").file_size > 2_000_000:
                    raise StudioError("DOCX content is too large.")
                root = ElementTree.fromstring(doc.read("word/document.xml"))
                text = "\n".join(
                    "".join(t.text or "" for t in p.iterfind(".//{*}t"))
                    for p in root.iterfind(".//{*}p")
                )
        elif ext in (".txt", ".md", ".csv"):
            text = data.decode("utf-8-sig")
        else:
            raise StudioError("Use TXT, Markdown, CSV, PDF or DOCX.")
    except StudioError:
        raise
    except Exception as exc:
        raise StudioError(
            "Could not read the document. Use an unlocked file with selectable text."
        ) from exc
    if not text.strip() or len(text) > 60000:
        raise StudioError("Use documents with 1–60,000 readable characters.")
    return text.strip()


def compare(a, b):
    diff = list(
        difflib.unified_diff(
            a.splitlines(), b.splitlines(), "Original", "Revised", lineterm=""
        )
    )
    if not diff:
        return "No text changes found."
    return (
        f"**{sum(x.startswith('+') for x in diff[2:])} lines added · {sum(x.startswith('-') for x in diff[2:])} removed**\n```diff\n"
        + "\n".join(diff)
        + "\n```"
    )


def palette(data):
    im = decode(data)
    im.thumbnail((220, 220))
    pixels = [(r, g, b) for r, g, b, a in im.getdata() if a > 100]
    if not pixels:
        raise StudioError("No visible colors found.")
    sample = Image.new("RGB", (len(pixels), 1))
    sample.putdata(pixels)
    colors = sample.quantize(6).convert("RGB").getcolors()
    return "\n".join(
        f"`#{r:02X}{g:02X}{b:02X}` · {100 * n / len(pixels):.1f}%"
        for n, (r, g, b) in sorted(colors, reverse=True)
    )


def compress(data, ext):
    if ext in (".mp4", ".mov", ".webm", ".mkv"):
        with tempfile.TemporaryDirectory() as folder:
            src, dst = Path(folder) / ("input" + ext), Path(folder) / "compressed.mp4"
            src.write_bytes(data)
            try:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-protocol_whitelist",
                        "file",
                        "-format_whitelist",
                        "mov,matroska,webm",
                        "-i",
                        str(src),
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a:0?",
                        "-map_metadata",
                        "-1",
                        "-vf",
                        "scale='min(960,iw)':-2:force_original_aspect_ratio=decrease:force_divisible_by=2",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "veryfast",
                        "-crf",
                        "32",
                        "-threads",
                        "2",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "64k",
                        "-fs",
                        "10500000",
                        str(dst),
                    ],
                    check=True,
                    timeout=100,
                    stderr=subprocess.DEVNULL,
                )
            except (OSError, subprocess.SubprocessError):
                raise StudioError(
                    "Video compression failed. Check FFmpeg and use a shorter MP4, MOV or WebM clip."
                ) from None
            output, suffix = dst.read_bytes(), "mp4"
    else:
        image = decode(data)
        suffix = "webp"
        for size, quality in [(1920, 80), (1280, 65), (800, 50)]:
            image.thumbnail((size, size))
            buf = io.BytesIO()
            image.save(buf, format="WEBP", quality=quality)
            output = buf.getvalue()
            if len(output) < min(len(data), 9_500_000):
                break
    if not 0 < len(output) < min(len(data), 9_500_000):
        raise StudioError("Could not make this file smaller within the upload limit.")
    return suffix, output
