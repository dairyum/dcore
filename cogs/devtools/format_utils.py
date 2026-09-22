import json
import re


def strip_yaml_comment(line):
    """Remove a YAML comment, respecting single/double quoted strings."""
    in_s = in_d = False
    for i, ch in enumerate(line):
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif ch == "#" and not in_s and not in_d:
            return line[:i]
    return line


def yaml_scalar(s):
    s = s.strip()
    if s == "":
        return None
    if s in ("null", "Null", "NULL", "~"):
        return None
    if s in ("true", "True", "TRUE"):
        return True
    if s in ("false", "False", "FALSE"):
        return False
    if s.startswith("[") and s.endswith("]"):
        return [yaml_scalar(x) for x in s[1:-1].split(",")]
    if s.startswith("{") and s.endswith("}"):
        d = {}
        for part in s[1:-1].split(","):
            if ":" in part:
                k, v = part.split(":", 1)
                d[k.strip().strip("'\"")] = yaml_scalar(v)
        return d
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def yaml_quote(s):
    s = str(s)
    if s == "":
        return "''"
    if s in ("null", "true", "false", "~"):
        return "'" + s + "'"
    if re.match(r"^[-+]?\d+(\.\d+)?$", s):
        return s
    if any(c in s for c in ":#{}[],&*!|>%@`\"\n"):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def json_to_yaml(obj, indent=0):
    pad = "  " * indent
    if isinstance(obj, dict):
        if not obj:
            return pad + "{}\n"
        out = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                out.append(f"{pad}{k}:")
                out.append(json_to_yaml(v, indent + 1))
            else:
                out.append(f"{pad}{k}: {yaml_quote(v)}")
        return "\n".join(out).rstrip() + "\n"
    if isinstance(obj, list):
        if not obj:
            return pad + "[]\n"
        out = []
        for v in obj:
            if isinstance(v, (dict, list)):
                out.append(f"{pad}-")
                out.append(json_to_yaml(v, indent + 1).rstrip("\n"))
            else:
                out.append(f"{pad}- {yaml_quote(v)}")
        return "\n".join(out).rstrip() + "\n"
    return pad + yaml_quote(obj) + "\n"


def parse_yaml(text):
    lines = []
    for raw in text.splitlines():
        line = strip_yaml_comment(raw)
        if not line.strip():
            continue
        ind = len(line) - len(line.lstrip(" "))
        lines.append((ind, line.strip()))

    def parse_map(i, indent):
        m = {}
        while i < len(lines):
            ind, content = lines[i]
            if ind < indent:
                break
            if ind > indent:
                break
            if not content or ":" not in content:
                break
            key, rest = content.split(":", 1)
            key = key.strip()
            rest = rest.strip()
            if rest == "":
                if i + 1 < len(lines) and lines[i + 1][0] > indent:
                    val, i = parse_block(i + 1, lines[i + 1][0])
                else:
                    val = None
                    i += 1
                m[key] = val
                continue
            if rest in ("|", ">"):
                block, i = parse_block_scalar(i + 1, indent)
                m[key] = block
                continue
            m[key] = yaml_scalar(rest)
            i += 1
        return m, i

    def parse_seq(i, indent):
        arr = []
        while i < len(lines):
            ind, content = lines[i]
            if ind < indent:
                break
            if ind > indent:
                break
            if not content.startswith("- "):
                break
            rest = content[2:].strip()
            if rest == "":
                if i + 1 < len(lines) and lines[i + 1][0] > indent:
                    val, i = parse_block(i + 1, lines[i + 1][0])
                    arr.append(val)
                    continue
                arr.append(None)
                i += 1
                continue
            if ":" in rest:
                item = {}
                k2, v2 = rest.split(":", 1)
                item[k2.strip()] = yaml_scalar(v2.strip()) if v2.strip() else None
                i += 1
                child_indent = indent + 2
                while i < len(lines) and lines[i][0] >= child_indent:
                    cind, cc = lines[i]
                    if cind == child_indent and ":" in cc and not cc.startswith("- "):
                        kk, vv = cc.split(":", 1)
                        item[kk.strip()] = yaml_scalar(vv.strip()) if vv.strip() else None
                        i += 1
                    else:
                        break
                arr.append(item)
                continue
            arr.append(yaml_scalar(rest))
            i += 1
        return arr, i

    def parse_block_scalar(i, indent):
        parts = []
        while i < len(lines) and lines[i][0] > indent:
            parts.append(lines[i][1])
            i += 1
        return "\n".join(parts), i

    def parse_block(i, indent):
        if i >= len(lines):
            return None, i
        ind, content = lines[i]
        if content.startswith("- "):
            return parse_seq(i, ind)
        return parse_map(i, ind)

    obj, _ = parse_block(0, 0)
    return obj


def minify_json(text):
    return json.dumps(json.loads(text), separators=(",", ":"))


def beautify_json(text):
    return json.dumps(json.loads(text), indent=2, ensure_ascii=False)


def minify_css(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"\s+", " ", text).strip()


def sql_format_basic(sql):
    keywords = (
        "SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT",
        "JOIN", "LEFT JOIN", "RIGHT JOIN", "INNER JOIN", "OUTER JOIN", "ON", "AND", "OR",
        "INSERT INTO", "VALUES", "UPDATE", "SET", "DELETE FROM", "CREATE TABLE", "ALTER TABLE",
        "DROP TABLE", "UNION", "UNION ALL",
    )
    upper = " " + sql.strip() + " "
    for kw in sorted(keywords, key=len, reverse=True):
        upper = re.sub(rf"(?i)\b{re.escape(kw)}\b", f"\n{kw}", upper)
    upper = re.sub(r"\n\s*\(\s*", "\n(", upper)
    upper = re.sub(r"\s*,\s*", ", ", upper)
    return upper.strip()
