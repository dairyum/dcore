"""Shared defaults and validation for Discord admission rules."""
import re

GUILD_CONFIG_DEFAULTS = {
    "whitelisted": [1360699488309612795, 1432036336805613610, 1404016122059030538, 1391117963721048084,
                    1412231199367102618, 1356306196990001222, 1339542145778061364, 1293270336627802132,
                    1317400671414124644, 1355972684810555512, 1370115651796078653,
                    1280704703440879687, 1300165225848242318],
    "blacklisted": [663058054182469664, 1324150758194548828],
    "minimum_members": 100,
    "bye_message": "BYE BYE"
}


LISTS = ("whitelisted", "blacklisted")


def guild_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{16,18}", value) or int(value) >= 2**63:
        raise ValueError("Enter a valid Discord server ID as text.")
    return int(value)


def read_policy(collection):
    doc = collection.find_one({"_id": "guild_config"})
    if doc is None:
        doc = GUILD_CONFIG_DEFAULTS
    return {**{key: sorted({int(i) for i in doc.get(key, [])}) for key in LISTS},
            "minimum_members": doc.get("minimum_members", 100),
            "bye_message": doc.get("bye_message", "BYE BYE"),
            "revision": doc.get("revision", 0)}


def public_policy(policy):
    return {**policy, **{key: list(map(str, policy[key])) for key in LISTS}}


def changes(policy, data, single):
    result = dict(policy)
    if single:
        key, action = data.get("list"), data.get("action")
        if key not in LISTS or action not in ("add", "remove"):
            raise ValueError("Select an access list and action.")
        entries = set(policy[key])
        item = guild_id(data.get("guild_id"))
        if action == "add":
            entries.add(item)
        else:
            entries.discard(item)
        result[key] = sorted(entries)
    else:
        for key in LISTS:
            if key in data:
                if not isinstance(data[key], list):
                    raise ValueError("Expected a list of server IDs.")
                result[key] = sorted({guild_id(v) for v in data[key]})
        minimum = data.get("minimum_members", policy["minimum_members"])
        message = data.get("bye_message", policy["bye_message"])
        if type(minimum) is not int or not 1 <= minimum <= 100000000:
            raise ValueError("Enter a whole number between 1 and 100000000.")
        if not isinstance(message, str) or len(message) > 2000:
            raise ValueError("Use at most 2000 characters for the departure message.")
        result.update(minimum_members=minimum, bye_message=message)
    if set(result[LISTS[0]]).intersection(result[LISTS[1]]):
        raise ValueError("A server cannot be both allowed and blocked.")
    result["revision"] += 1
    return result
