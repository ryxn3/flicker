"""The declarative UI format plugins use for panels, windows and forms (pure, no Qt).

A plugin never touches Qt. It describes widgets as a list of plain dicts, e.g.

    [{"type": "heading", "text": "Mixer"},
     {"type": "slider", "id": "gain", "label": "Gain", "min": 0, "max": 200, "value": 100},
     {"type": "row", "items": [{"type": "button", "id": "reset", "label": "Reset"}]}]

``validate()`` checks a description and returns a cleaned copy with every default filled
in. It runs twice: in the plugin host (so a mistake raises ``UIError`` right where the
plugin made it) and again in the player (which never trusts the other process).
PLUGIN_AUTHORING_FOR_AI.md documents every widget; keep the two in sync.
"""
from __future__ import annotations

import math
import re
from typing import Any

from flicker.themes.icons import ICON_IDS


class UIError(ValueError):
    """A UI description (or an update to one) is invalid."""


MAX_WIDGETS = 200          # widgets in one description, rows and their children included
MAX_LIST_ITEMS = 1000
MAX_OPTIONS = 200
MAX_TEXT = 5000            # characters in a text/heading/input value
MAX_LABEL = 200            # labels, tooltips, list rows, option labels
MAX_MENU_ITEMS = 50        # entries in a control-bar button's menu
ICON_SUFFIXES = (".svg", ".png", ".ico", ".jpg", ".jpeg")
_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

_COMMON = {"type": None, "id": None, "visible": True, "enabled": True, "tooltip": ""}
# type -> {key: default}. ``None`` as a default means "required" for the keys in _REQUIRED.
WIDGETS: dict[str, dict[str, Any]] = {
    "heading": {"text": ""},
    "text": {"text": "", "muted": False, "selectable": False},
    "button": {"label": "", "icon": "", "primary": False},
    "checkbox": {"label": "", "value": False},
    "slider": {"label": "", "min": 0, "max": 100, "step": 1, "decimals": 0, "value": None,
               "suffix": "", "show_value": True},
    "number": {"label": "", "min": 0, "max": 1_000_000, "step": 1, "decimals": 0,
               "value": None, "suffix": ""},
    "dropdown": {"label": "", "options": None, "value": None},
    "input": {"label": "", "value": "", "placeholder": "", "multiline": False,
              "password": False},
    "list": {"items": None, "height": 160, "selected": None},
    "progress": {"label": "", "value": 0, "max": 100, "text": ""},
    "separator": {},
    "row": {"items": None},
}
# Widgets the user can interact with (they need an "id" and send events).
INTERACTIVE = ("button", "checkbox", "slider", "number", "dropdown", "input", "list")
# Widgets whose current value is reported in events and returned by forms.
VALUED = ("checkbox", "slider", "number", "dropdown", "input", "list")
_REQUIRED = {"dropdown": ("options",), "list": ("items",), "row": ("items",),
             "button": ("label",)}
# What a running plugin may change with update(): everything except type/id.
LIST_ITEM_KEYS = {"id", "text", "button", "icon"}


def _where(path: str, spec: dict) -> str:
    t = spec.get("type", "?")
    wid = spec.get("id")
    return f"{path} ({t}{' ' + repr(wid) if wid else ''})"


def _text(v: Any, limit: int, what: str) -> str:
    if v is None:
        return ""
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise UIError(f"{what} must be text")
    return str(v)[:limit]


def _num(v: Any, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise UIError(f"{what} must be a number")
    return v


def _bool(v: Any, what: str) -> bool:
    if not isinstance(v, bool):
        raise UIError(f"{what} must be true or false")
    return v


def check_icon(icon: Any, what: str = "icon") -> str:
    """"" , a built-in icon id (flicker.themes.icons.ICON_IDS) or a relative path to an
    image file inside the plugin folder."""
    if icon in (None, ""):
        return ""
    if not isinstance(icon, str):
        raise UIError(f"{what} must be text")
    if icon in ICON_IDS:
        return icon
    p = icon.replace("\\", "/")
    if p.lower().endswith(ICON_SUFFIXES):
        if p.startswith("/") or re.match(r"^[A-Za-z]:", p) or ".." in p.split("/"):
            raise UIError(f"{what} \"{icon}\" must be a path inside your plugin folder")
        return p
    raise UIError(f"{what} \"{icon}\" is neither a built-in icon ({', '.join(ICON_IDS)}) "
                  f"nor a .svg/.png/.ico/.jpg file in your plugin folder")


def options(raw: Any, what: str = "options") -> list[list]:
    """["a", "b"] | [["Label", value], ...] | [{"label": .., "value": ..}] -> [[label, value]]"""
    if not isinstance(raw, list) or not raw:
        raise UIError(f"{what} must be a non-empty list")
    if len(raw) > MAX_OPTIONS:
        raise UIError(f"{what}: at most {MAX_OPTIONS} options")
    out = []
    for o in raw:
        if isinstance(o, dict):
            label, value = o.get("label", o.get("value")), o.get("value")
        elif isinstance(o, (list, tuple)) and len(o) == 2:
            label, value = o
        else:
            label = value = o
        if value is None or not isinstance(value, (str, int, float, bool)):
            raise UIError(f"{what}: each option needs a text/number value (got {o!r})")
        out.append([_text(label, MAX_LABEL, f"{what} label"), value])
    return out


def _list_items(raw: Any, what: str) -> list[dict]:
    if not isinstance(raw, list):
        raise UIError(f"{what} must be a list")
    if len(raw) > MAX_LIST_ITEMS:
        raise UIError(f"{what}: at most {MAX_LIST_ITEMS} rows")
    out, seen = [], set()
    for i, e in enumerate(raw):
        if isinstance(e, str):
            e = {"id": e, "text": e}
        if not isinstance(e, dict):
            raise UIError(f"{what}[{i}] must be a dict like {{\"id\": ..., \"text\": ...}}")
        bad = set(e) - LIST_ITEM_KEYS
        if bad:
            raise UIError(f"{what}[{i}]: unknown keys {sorted(bad)} "
                          f"(known: {sorted(LIST_ITEM_KEYS)})")
        rid = e.get("id")
        if not isinstance(rid, (str, int)) or isinstance(rid, bool) or rid == "":
            raise UIError(f"{what}[{i}] needs an \"id\" (text or number)")
        if rid in seen:
            raise UIError(f"{what}: row id {rid!r} is used twice")
        seen.add(rid)
        out.append({"id": rid, "text": _text(e.get("text", rid), MAX_LABEL, f"{what}[{i}].text"),
                    "button": _text(e.get("button", ""), 40, f"{what}[{i}].button"),
                    "icon": check_icon(e.get("icon"), f"{what}[{i}].icon")})
    return out


def _clean_widget(spec: Any, path: str, ids: set, count: list, in_row: bool) -> dict:
    if not isinstance(spec, dict):
        raise UIError(f"{path} must be a dict with a \"type\"")
    t = spec.get("type")
    if t not in WIDGETS:
        raise UIError(f"{path}: unknown widget type {t!r} (known: {', '.join(WIDGETS)})")
    where = _where(path, spec)
    defaults = {**_COMMON, **WIDGETS[t]}
    unknown = set(spec) - set(defaults)
    if unknown:
        raise UIError(f"{where}: unknown keys {sorted(unknown)} "
                      f"(known for {t}: {sorted(set(defaults) - {'type'})})")
    count[0] += 1
    if count[0] > MAX_WIDGETS:
        raise UIError(f"a description may have at most {MAX_WIDGETS} widgets")
    w = {**defaults, **spec}
    for key in _REQUIRED.get(t, ()):
        if spec.get(key) in (None, ""):
            raise UIError(f"{where} needs \"{key}\"")
    wid = w["id"]
    if wid is not None:
        if not isinstance(wid, str) or not _ID.match(wid):
            raise UIError(f"{where}: id must be 1-64 letters, digits, '_', '.', ':' or '-'")
        if wid in ids:
            raise UIError(f"{where}: id {wid!r} is used twice")
        ids.add(wid)
    elif t in INTERACTIVE:
        raise UIError(f"{where} needs an \"id\" so you can tell its events apart")
    for key in ("visible", "enabled"):
        w[key] = _bool(w[key], f"{where}.{key}")
    w["tooltip"] = _text(w["tooltip"], MAX_LABEL, f"{where}.tooltip")
    if "label" in w:
        w["label"] = _text(w["label"], MAX_LABEL, f"{where}.label")

    if t in ("heading", "text"):
        w["text"] = _text(w["text"], MAX_TEXT, f"{where}.text")
        for k in ("muted", "selectable"):
            if k in w:
                w[k] = _bool(w[k], f"{where}.{k}")
    elif t == "button":
        w["icon"] = check_icon(w["icon"], f"{where}.icon")
        w["primary"] = _bool(w["primary"], f"{where}.primary")
    elif t == "checkbox":
        w["value"] = _bool(w["value"], f"{where}.value")
    elif t in ("slider", "number"):
        lo, hi = _num(w["min"], f"{where}.min"), _num(w["max"], f"{where}.max")
        if hi <= lo:
            raise UIError(f"{where}: max must be greater than min")
        step = _num(w["step"], f"{where}.step")
        if step <= 0:
            raise UIError(f"{where}: step must be greater than 0")
        dec = w["decimals"]
        if isinstance(dec, bool) or not isinstance(dec, int) or not 0 <= dec <= 6:
            raise UIError(f"{where}: decimals must be a whole number 0-6")
        v = lo if w["value"] is None else _num(w["value"], f"{where}.value")
        v = min(max(v, lo), hi)
        w.update(min=lo, max=hi, step=step, value=round(v, dec) if dec else v)
        if not dec:
            if any(float(x) != int(x) for x in (lo, hi, step, v)):
                raise UIError(f"{where}: use \"decimals\" for non-whole numbers")
            w.update(min=int(lo), max=int(hi), step=int(step), value=int(round(v)))
        w["suffix"] = _text(w["suffix"], 20, f"{where}.suffix")
        if "show_value" in w:
            w["show_value"] = _bool(w["show_value"], f"{where}.show_value")
    elif t == "dropdown":
        w["options"] = options(w["options"], f"{where}.options")
        values = [o[1] for o in w["options"]]
        if w["value"] is None:
            w["value"] = values[0]
        elif w["value"] not in values:
            raise UIError(f"{where}: value {w['value']!r} is not one of the options")
    elif t == "input":
        w["value"] = _text(w["value"], MAX_TEXT, f"{where}.value")
        w["placeholder"] = _text(w["placeholder"], MAX_LABEL, f"{where}.placeholder")
        for k in ("multiline", "password"):
            w[k] = _bool(w[k], f"{where}.{k}")
        if w["multiline"] and w["password"]:
            raise UIError(f"{where}: an input can't be multiline and password")
    elif t == "list":
        w["items"] = _list_items(w["items"], f"{where}.items")
        h = w["height"]
        if isinstance(h, bool) or not isinstance(h, int) or not 40 <= h <= 1000:
            raise UIError(f"{where}: height must be a whole number of pixels, 40-1000")
        if w["selected"] is not None and w["selected"] not in [r["id"] for r in w["items"]]:
            w["selected"] = None            # the row went away: nothing selected
    elif t == "progress":
        if w["value"] is not None:
            w["value"] = _num(w["value"], f"{where}.value")
        mx = _num(w["max"], f"{where}.max")
        if mx <= 0:
            raise UIError(f"{where}: max must be greater than 0")
        w["max"] = mx
        if w["value"] is not None:
            w["value"] = min(max(w["value"], 0), mx)
        w["text"] = _text(w["text"], MAX_LABEL, f"{where}.text")
    elif t == "row":
        if in_row:
            raise UIError(f"{where}: rows can't contain rows")
        if not isinstance(w["items"], list):
            raise UIError(f"{where}.items must be a list of widgets")
        w["items"] = [_clean_widget(c, f"{where}.items[{i}]", ids, count, True)
                      for i, c in enumerate(w["items"])]
    return w


def validate(items: Any, path: str = "items") -> list[dict]:
    """Check a UI description; return a cleaned deep copy with all defaults filled in.
    Raises UIError with a message naming the widget at fault."""
    if not isinstance(items, list):
        raise UIError(f"{path} must be a list of widgets")
    ids: set = set()
    count = [0]
    return [_clean_widget(spec, f"{path}[{i}]", ids, count, False)
            for i, spec in enumerate(items)]


def walk(items: list[dict]):
    """Every widget, row children included (depth first)."""
    for w in items:
        yield w
        if w.get("type") == "row":
            yield from w.get("items", [])


def find(items: list[dict], widget_id: str) -> dict | None:
    return next((w for w in walk(items) if w.get("id") == widget_id), None)


def value_of(w: dict) -> Any:
    return w.get("selected") if w["type"] == "list" else w.get("value")


def values(items: list[dict]) -> dict:
    """{id: current value} for every widget that has a value."""
    return {w["id"]: value_of(w) for w in walk(items) if w["type"] in VALUED}


def apply_update(items: list[dict], widget_id: str, props: dict) -> tuple[list[dict], dict]:
    """Change some properties of one widget. Returns (new cleaned description, the
    widget's new cleaned spec). The whole description is re-validated, so an update can
    never produce something ``validate`` would reject."""
    if not isinstance(props, dict) or not props:
        raise UIError("update needs at least one property, e.g. update(\"x\", text=\"...\")")
    if "type" in props or "id" in props:
        raise UIError("update can't change a widget's type or id; use set() instead")
    target = find(items, widget_id)
    if target is None:
        raise UIError(f"no widget with id {widget_id!r}")
    if target["type"] == "list" and "value" in props:
        props = {**{k: v for k, v in props.items() if k != "value"}, "selected": props["value"]}

    def patch(ws):
        out = []
        for w in ws:
            w = dict(w)
            if w.get("id") == widget_id:
                w.update(props)
            elif w.get("type") == "row":
                w["items"] = patch(w["items"])
            out.append(w)
        return out
    new = validate(patch(items))
    return new, find(new, widget_id)


def menu_entries(raw: Any, what: str = "menu") -> list[dict]:
    """Entries of a control-bar button's drop-down menu:
    [{"id": "a", "label": "A", "checkable": False, "checked": False}, "-" (separator)]"""
    if not isinstance(raw, list) or not raw:
        raise UIError(f"{what} must be a non-empty list")
    if len(raw) > MAX_MENU_ITEMS:
        raise UIError(f"{what}: at most {MAX_MENU_ITEMS} entries")
    out, seen = [], set()
    for i, e in enumerate(raw):
        if e == "-" or e == {"separator": True}:
            out.append({"separator": True})
            continue
        if not isinstance(e, dict):
            raise UIError(f"{what}[{i}] must be a dict or \"-\" (separator)")
        bad = set(e) - {"id", "label", "checkable", "checked", "enabled"}
        if bad:
            raise UIError(f"{what}[{i}]: unknown keys {sorted(bad)}")
        eid = e.get("id")
        if not isinstance(eid, str) or not _ID.match(eid) or eid in seen:
            raise UIError(f"{what}[{i}] needs a unique text \"id\"")
        seen.add(eid)
        out.append({"id": eid, "label": _text(e.get("label", eid), MAX_LABEL, f"{what}[{i}]"),
                    "checkable": _bool(e.get("checkable", False), f"{what}[{i}].checkable"),
                    "checked": _bool(e.get("checked", False), f"{what}[{i}].checked"),
                    "enabled": _bool(e.get("enabled", True), f"{what}[{i}].enabled")})
    return out
