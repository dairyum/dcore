"""Server-scoped website API. The bot executes queued actions after live permission checks."""
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from flask import Blueprint, current_app, jsonify, request, g

from tools.server_control_specs import ACTIONS, validate_payload
from tools.server_audit import begin_change, end_change, restore_preview

ID = re.compile(r"[0-9]{15,22}")


def job_json(row):
    return {"id": row["_id"], "action": row["action"], "status": row["status"],
            "created": row["created"].replace(tzinfo=timezone.utc).isoformat(), "results": row.get("results", []),
            "error": row.get("error")}


def create_server_control_blueprint(db, get_user, require_guild, metadata, allowed_origins=()):
    bp = Blueprint("server_control", __name__)

    def access(guild_id):
        user = get_user()
        if not user:
            return None, (jsonify(error="Sign in with Discord."), 401)
        if not ID.fullmatch(guild_id or "") or not require_guild(user["user_id"], guild_id):
            return None, (jsonify(error="You cannot manage that server."), 403)
        return user, None

    @bp.before_app_request
    def capture_legacy_settings():
        if request.method not in ("POST", "PUT", "DELETE"):
            return
        path = request.path
        kind = "welcome" if path == "/api/server-config/welcome" else (
            "rolemenu" if path.startswith("/api/server-config/rolemenus") else None)
        if not kind:
            return
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return
        guild_id = str(body.get("guild_id") or request.args.get("guild_id", ""))
        user, error = access(guild_id)
        if error:
            return error
        try:
            g.config_audit = (user, begin_change(db, kind, guild_id))
        except ValueError as exc:
            return jsonify(error=str(exc)), 409

    @bp.after_app_request
    def record_legacy_settings(response):
        saved = getattr(g, "config_audit", None)
        if saved:
            g.config_audit = None
            user, change = saved
            end_change(db, change, user["user_id"], user.get("username", user["user_id"]),
                           request.method + " " + request.path, "dashboard")
        return response

    def public_values(value):
        if isinstance(value, list):
            return [public_values(item) for item in value]
        if isinstance(value, dict):
            return {key: str(item) if item is not None and (key.endswith("_id") or key in ("channel", "role"))
                    else public_values(item) for key, item in value.items()}
        return value

    @bp.get("/api/server-config/monitor")
    def monitor():
        guild_id = request.args.get("guild_id", "")
        _, error = access(guild_id)
        if error:
            return error
        panel = request.args.get("panel", "verifications")
        query = {"guild_id": guild_id}
        cursor = request.args.get("before")
        if panel == "history":
            if cursor:
                query["created"] = {"$lt": cursor}
            rows = list(db["server_config_history"].find(query).sort("created", -1).limit(31))
            return jsonify(rows=[public_values({"id": row["_id"], **{key: row.get(key) for key in (
                "kind", "key", "before", "after", "actor_id", "actor_name", "action", "source", "created", "restorable")}})
                for row in rows[:30]], next_cursor=rows[29]["created"] if len(rows) > 30 else None)
        if panel == "permissions":
            row = db["server_permission_reports"].find_one({"_id": guild_id}, {"_id": 0})
            return jsonify(report=row)
        if panel != "verifications":
            return jsonify(error="Unknown server panel."), 400
        if cursor:
            query["checked_at"] = {"$lt": cursor}
        term = request.args.get("q", "").strip()[:80]
        if term:
            query["$or"] = [{"user_id": term}, {"member_name": {"$regex": re.escape(term), "$options": "i"}}]
        rows = list(db["holder_verifications"].find(query).sort("checked_at", -1).limit(51))
        events = list(db["holder_verification_events"].find(query).sort("checked_at", -1).limit(30))
        fields = ("user_id", "member_name", "role_id", "state", "reason", "policies", "checked_at")
        return jsonify(run=db["holder_verification_runs"].find_one({"_id": guild_id}, {"_id": 0}),
                       rows=[{key: row.get(key) for key in fields} for row in rows[:50]],
                       more=len(rows) > 50,
                       next_cursor=rows[49]["checked_at"] if len(rows) > 50 else None,
                       events=[{key: row.get(key) for key in fields} for row in events])

    @bp.get("/api/server-config/restore-preview/<history_id>")
    def preview_restore(history_id):
        guild_id = request.args.get("guild_id", "")
        _, error = access(guild_id)
        if error:
            return error
        try:
            row = restore_preview(db, guild_id, history_id)
        except ValueError as exc:
            return jsonify(error=str(exc)), 409
        return jsonify(history_id=history_id, kind=row["kind"], current=public_values(row["after"]), target=public_values(row["before"]))

    @bp.get("/api/server-config/control")
    def overview():
        guild_id = request.args.get("guild_id", "")
        user, error = access(guild_id)
        if error:
            return error
        try:
            data = metadata(user["user_id"], guild_id)
        except PermissionError:
            return jsonify(error="Your server permissions changed. Refresh the server list."), 403
        except Exception:
            current_app.logger.exception("Could not read server control metadata")
            return jsonify(error="Discord server details are temporarily unavailable. Try again shortly."), 503
        resources = {}
        ids = {"role_id", "channel_id", "role", "asset_id", "channel", "category_id", "support_role_id", "log_channel_id"}
        def visible(row, fields):
            return {field: (str(row[field]) if row.get(field) is not None and field in ids else row.get(field))
                    for field in fields}
        sources = {
            "nft_roles": ("nft_guild_roles", {"guild_id": guild_id},
                ["collection", "role_id", "min_count", "template_id", "source"]),
            "lp_roles": ("alcor_guild_roles", {"guild_id": guild_id},
                ["pool_id", "role_id", "min_usd", "in_range_only", "pair"]),
            "rains": ("rain_schedules", {"guild_id": guild_id},
                ["channel_id", "token_symbol", "amount_per_event", "winners_count", "window_minutes",
                 "interval_minutes", "next_run", "current_window_end", "active", "paused"]),
            "products": ("community_shop_products", {"guild": int(guild_id)},
                ["name", "kind", "price", "token", "stock", "active", "role", "asset_id"]),
            "launches": ("novo_launches", {"guild": int(guild_id)},
                ["name", "starts", "price", "requirements", "url", "cancelled", "channel"]),
        }
        for key, (collection, query, fields) in sources.items():
            rows = db[collection].find(query, {field: 1 for field in fields}).limit(30)
            resources[key] = [{"id": str(row["_id"]), **visible(row, fields)} for row in rows]
        for name, collection, query, fields in (
            ("mining", "config_mine", {"guild_id": guild_id}, ["token_symbol", "min_reward", "max_reward"]),
            ("tickets", "ticket_config", {"guild_id": guild_id}, ["category_id", "support_role_id", "log_channel_id", "sla_minutes", "enabled"]),
            ("store", "nft_stores", {"_id": guild_id}, ["name", "channel", "banner", "collections"]),
            ("prefix", "server_prefixes", {"guild_id": guild_id}, ["prefix"]),
        ):
            row = db[collection].find_one(query, {field: 1 for field in fields}) or {}
            resources[name] = visible(row, fields)
        guardian = db["guardian_config"].find_one({"_id": guild_id}, {"antiraid": 1}) or {}
        resources["security"] = guardian.get("antiraid", {})
        for key in ("alert_channel_id", "quarantine_role_id"):
            if resources["security"].get(key) is not None:
                resources["security"][key] = str(resources["security"][key])
        heartbeat = db["server_control_health"].find_one({"_id": "worker"}) or {}
        last = heartbeat.get("last_seen")
        online = bool(last and (datetime.now(timezone.utc) - last.replace(tzinfo=timezone.utc)).total_seconds() < 60)
        recent = list(db["server_control_jobs"].find(
            {"guild_id": guild_id, "action": {"$not": {"$regex": "^preview\\."}}}).sort("created", -1).limit(10))
        return jsonify({**data, "resources": resources,
                        "actions": [{key: value for key, value in spec.items() if key != "command"}
                                    for spec in ACTIONS.values() if not spec["id"].startswith("preview.")],
                        "worker_online": online, "jobs": [job_json(row) for row in recent]})

    @bp.post("/api/server-config/actions")
    def create_job():
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="Send a JSON object."), 400
        guild_id = str(body.get("guild_id", ""))
        user, error = access(guild_id)
        if error:
            return error
        origin = request.headers.get("Origin")
        if request.headers.get("X-DCORE-Action") != "1" or (
                origin and origin not in allowed_origins and urlsplit(origin).netloc != request.host):
            return jsonify(error="Open this action from the DCORE dashboard."), 403
        action_id, request_id = body.get("action"), body.get("request_id")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9-]{32,36}", request_id):
            return jsonify(error="Missing request reference. Reload the form."), 400
        try:
            payload = validate_payload(action_id, body.get("payload"))
        except (ValueError, TypeError) as exc:
            return jsonify(error=str(exc)), 400
        jobs = db["server_control_jobs"]
        key = f"{user['user_id']}:{request_id}"
        previous = jobs.find_one({"_id": key})
        if previous:
            if (previous["guild_id"], previous["action"], previous["payload"]) != (guild_id, action_id, payload):
                return jsonify(error="This request reference belongs to another action."), 409
            return jsonify(job=job_json(previous))
        if jobs.count_documents({"guild_id": guild_id, "actor_id": str(user["user_id"]),
                                  "status": {"$in": ["queued", "processing"]}}) >= 10:
            return jsonify(error="Wait for your current actions to finish."), 429
        now = datetime.now(timezone.utc)
        jobs.update_one({"_id": key}, {"$setOnInsert": {
            "guild_id": guild_id, "actor_id": str(user["user_id"]), "actor_name": str(user.get("username", user["user_id"]))[:100], "action": action_id,
            "payload": payload, "status": "queued", "created": now, "expires": now + timedelta(minutes=10),
        }}, upsert=True)
        return jsonify(job=job_json(jobs.find_one({"_id": key}))), 202

    @bp.get("/api/server-config/actions/<job_id>")
    def read_job(job_id):
        guild_id = request.args.get("guild_id", "")
        user, error = access(guild_id)
        if error:
            return error
        row = db["server_control_jobs"].find_one({"_id": job_id, "guild_id": guild_id})
        if not row or (row.get("action", "").startswith("preview.") and row.get("actor_id") != str(user["user_id"])):
            return jsonify(error="Action not found in this server."), 404
        return jsonify(job=job_json(row))

    return bp
