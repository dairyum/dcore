from datetime import datetime, timezone

from flask import Blueprint, jsonify, request
from pymongo.errors import DuplicateKeyError

from tools.guild_policy import changes, public_policy, read_policy


def policy_routes(collection, admin_required, current_user):
    api = Blueprint("guild_policy", __name__, url_prefix="/api/admin")

    @api.get("/guild_config")
    @admin_required
    def get_policy():
        return jsonify(public_policy(read_policy(collection)))

    @api.post("/guild_config", defaults={"single": False})
    @api.post("/guild_config/entry", defaults={"single": True})
    @admin_required
    def save_policy(single):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Expected a JSON object."), 400
        current = read_policy(collection)
        version = current["revision"]
        conflict = "Server rules changed. Reload and review before saving."
        if type(data.get("revision")) is not int or data["revision"] != version:
            return jsonify(error=conflict), 409
        try:
            policy = changes(current, data, single)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        query = {"_id": "guild_config", "revision": version}
        if not version:
            query = {"_id": "guild_config", "$or": [{"revision": 0}, {"revision": {"$exists": False}}]}
        actor = str(current_user()["user_id"])
        audit = {"by": actor, "at": datetime.now(timezone.utc), "revision": version + 1,
                 "fields": [k for k in current if k != "revision" and current[k] != policy[k]]}
        try:
            result = collection.update_one(query, {"$set": policy,
                "$push": {"audit": {"$each": [audit], "$slice": -100}}}, upsert=not version)
        except DuplicateKeyError:
            return jsonify(error=conflict), 409
        if not result.matched_count and result.upserted_id is None:
            return jsonify(error=conflict), 409
        return jsonify(status="ok", config=public_policy(policy))

    return api
