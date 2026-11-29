import datetime
import re

_TZ = re.compile(r"(Z|[+-]\d\d:\d\d)$")


def parse_ts(s):
    """Parse F1 / ISO timestamps (e.g. 2026-11-29T16:46:26.0212995Z) into epoch seconds, assuming UTC."""
    if not s:
        return None
    s = _TZ.sub("", s)
    if "." in s:
        head, frac = s.split(".", 1)
        s = f"{head}.{(frac + '000000')[:6]}"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt.replace(tzinfo=datetime.timezone.utc).timestamp()


def merge(target, update):
    """Apply one live-timing delta to target and return the result.

    F1 sends partial updates: dicts merge key by key, and a dict with numeric keys
    ("0", "1", ...) updates items of a list. "_deleted" lists keys to remove.
    """
    if not isinstance(update, dict):
        return update
    if isinstance(target, list):
        for k, v in update.items():
            if not k.isdigit():
                continue
            i = int(k)
            while len(target) <= i:
                target.append(None)
            target[i] = merge(target[i], v)
        return target
    if not isinstance(target, dict):
        target = {}
    deleted = update.get("_deleted")
    if isinstance(deleted, list):
        for k in deleted:
            target.pop(str(k), None)
    for k, v in update.items():
        if k == "_deleted":
            continue
        target[k] = merge(target.get(k), v) if isinstance(v, dict) else v
    return target


def items(x):
    """Iterate (index, value) over a list, or over a dict with numeric keys."""
    if isinstance(x, list):
        return list(enumerate(x))
    if isinstance(x, dict):
        return sorted(((int(k), v) for k, v in x.items() if k.isdigit()), key=lambda kv: kv[0])
    return []


def seq(x):
    return [v for _, v in items(x)]


def seconds(s):
    """'+0.663' -> 0.663, '1:26.852' -> 86.852; anything else (e.g. '1L', 'LAP 29') -> None."""
    if not isinstance(s, str):
        return None
    s = s.strip().lstrip("+")
    try:
        if ":" in s:
            m, sec = s.split(":", 1)
            return int(m) * 60 + float(sec)
        return float(s)
    except ValueError:
        return None


def hex_rgb(h, default=(200, 200, 200)):
    try:
        h = h.lstrip("#")
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except (AttributeError, ValueError, IndexError):
        return default
