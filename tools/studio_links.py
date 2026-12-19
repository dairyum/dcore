"""Short URLs with an explicit destination preview. No server-side URL fetching."""

import re
import time
from urllib.parse import urlsplit


def valid_url(url):
    if len(url) > 1500 or not re.fullmatch(r"https://[!-~]+", url) or "\\" in url:
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host or parsed.username is not None or parsed.port not in (None, 443):
            return False
        if not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63}", host):
            return False
        return not host.endswith((".local", ".internal", ".localhost"))
    except ValueError:
        return False


def link_routes(db):
    from flask import Blueprint, abort, redirect, render_template_string, request

    routes = Blueprint("studio_links", __name__)

    @routes.route("/s/<code>", methods=["GET", "POST"])
    def visit(code):
        links = db["studio_links"]
        query = {"_id": code, "expires": {"$gt": time.time()}}
        row = links.find_one(query)
        if not row or not valid_url(row["url"]):
            abort(404)
        if request.method == "POST":
            if not links.update_one(query, {"$inc": {"clicks": 1}}).matched_count:
                abort(404)
            return redirect(row["url"], 303)
        return render_template_string(
            """<!doctype html><meta charset=utf-8>
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <meta name="referrer" content="no-referrer"><title>DCORE · External link</title>
        <body style="background:#161718;color:white;font:18px system-ui;max-width:36em;margin:12vh auto;padding:24px">
        <strong style="color:#ff984f">DCORE</strong><h1>Leaving DCORE</h1>
        <p>Check this address before continuing. Never share a wallet recovery phrase.</p>
        <p style="overflow-wrap:anywhere" dir="ltr">{{ url }}</p>
        <form method="post"><button style="background:#ff984f;padding:12px;border:0;border-radius:8px">
        Continue to {{ host }}</button></form>""",
            url=row["url"],
            host=urlsplit(row["url"]).hostname,
        )

    return routes
