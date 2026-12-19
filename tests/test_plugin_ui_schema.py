"""The declarative plugin UI format (flicker.plugins.ui_schema) and manifest additions."""
import json

import pytest

from flicker.plugins import manifest, ui_schema as ui
from flicker.plugins.ui_schema import UIError


def test_every_widget_type_validates_with_defaults_filled_in():
    items = ui.validate([
        {"type": "heading", "text": "Title"},
        {"type": "text", "text": "Body", "muted": True},
        {"type": "button", "id": "b", "label": "Go", "icon": "play"},
        {"type": "checkbox", "id": "c", "label": "On"},
        {"type": "slider", "id": "s", "min": 0, "max": 10, "value": 4},
        {"type": "number", "id": "n", "value": 2.5, "decimals": 1},
        {"type": "dropdown", "id": "d", "options": ["a", ["Bee", "b"], {"label": "C", "value": 3}]},
        {"type": "input", "id": "i", "placeholder": "type"},
        {"type": "list", "id": "l", "items": ["x", {"id": 2, "text": "Two", "button": "Del"}]},
        {"type": "progress", "id": "p", "value": None},
        {"type": "separator"},
        {"type": "row", "items": [{"type": "button", "id": "r1", "label": "One"}]},
    ])
    by_id = {w.get("id"): w for w in ui.walk(items)}
    assert by_id["b"]["enabled"] is True and by_id["b"]["visible"] is True
    assert by_id["c"]["value"] is False
    assert by_id["s"]["value"] == 4 and by_id["s"]["step"] == 1
    assert by_id["n"]["value"] == 2.5
    assert by_id["d"]["options"] == [["a", "a"], ["Bee", "b"], ["C", 3]]
    assert by_id["d"]["value"] == "a"                        # first option by default
    assert by_id["l"]["items"][0] == {"id": "x", "text": "x", "button": "", "icon": ""}
    assert by_id["p"]["value"] is None                       # busy bar
    assert "r1" in by_id                                     # row children are walked
    assert ui.values(items) == {"c": False, "s": 4, "n": 2.5, "d": "a", "i": "", "l": None}
    json.dumps(items)                                        # travels as JSON
    assert ui.validate(items) == items                       # idempotent


@pytest.mark.parametrize("items, msg", [
    ("not a list", "must be a list"),
    ([{"type": "blink"}], "unknown widget type"),
    ([{"type": "button", "label": "x"}], "needs an \"id\""),
    ([{"type": "button", "id": "a", "label": "x"}, {"type": "checkbox", "id": "a"}],
     "used twice"),
    ([{"type": "button", "id": "a", "lable": "x"}], "unknown keys ['lable']"),
    ([{"type": "slider", "id": "s", "min": 5, "max": 5}], "max must be greater"),
    ([{"type": "slider", "id": "s", "max": 1, "step": 0.1}], "decimals"),
    ([{"type": "dropdown", "id": "d", "options": ["a"], "value": "z"}], "not one of"),
    ([{"type": "dropdown", "id": "d", "options": []}], "non-empty list"),
    ([{"type": "checkbox", "id": "c", "value": "yes"}], "true or false"),
    ([{"type": "row", "items": [{"type": "row", "items": []}]}], "can't contain rows"),
    ([{"type": "list", "id": "l", "items": [{"id": 1}, {"id": 1}]}], "used twice"),
    ([{"type": "button", "id": "b", "label": "x", "icon": "../evil.svg"}], "inside your plugin"),
    ([{"type": "button", "id": "b", "label": "x", "icon": "rocket"}], "neither a built-in"),
    ([{"type": "input", "id": "i", "multiline": True, "password": True}], "multiline and"),
    ([{"type": "button", "id": "bad id!", "label": "x"}], "id must be"),
])
def test_invalid_descriptions_name_the_problem(items, msg):
    with pytest.raises(UIError) as e:
        ui.validate(items)
    assert msg in str(e.value)


def test_too_many_widgets():
    with pytest.raises(UIError, match="at most"):
        ui.validate([{"type": "separator"}] * (ui.MAX_WIDGETS + 1))


def test_values_are_clamped_and_text_is_capped():
    w = ui.validate([{"type": "slider", "id": "s", "min": 0, "max": 10, "value": 99},
                     {"type": "text", "text": "x" * (ui.MAX_TEXT + 50)}])
    assert w[0]["value"] == 10 and len(w[1]["text"]) == ui.MAX_TEXT


def test_apply_update_merges_and_revalidates():
    items = ui.validate([{"type": "text", "id": "t", "text": "a"},
                         {"type": "row", "items": [
                             {"type": "progress", "id": "p", "value": 1}]},
                         {"type": "list", "id": "l", "items": ["a", "b"]}])
    new, spec = ui.apply_update(items, "p", {"value": 50, "text": "half"})
    assert spec["value"] == 50 and spec["text"] == "half"
    assert ui.find(new, "p")["value"] == 50 and ui.find(items, "p")["value"] == 1
    _, spec = ui.apply_update(items, "l", {"value": "b"})     # value == selected for lists
    assert spec["selected"] == "b"
    with pytest.raises(UIError, match="no widget"):
        ui.apply_update(items, "zz", {"text": "x"})
    with pytest.raises(UIError, match="type or id"):
        ui.apply_update(items, "t", {"type": "heading"})
    with pytest.raises(UIError, match="unknown keys"):
        ui.apply_update(items, "t", {"colour": "red"})


def test_menu_entries_and_icons():
    entries = ui.menu_entries([{"id": "a", "label": "A"}, "-", {"id": "b", "checkable": True}])
    assert entries[1] == {"separator": True} and entries[2]["label"] == "b"
    with pytest.raises(UIError):
        ui.menu_entries([{"id": "a"}, {"id": "a"}])
    assert ui.check_icon("info") == "info"
    assert ui.check_icon("icons\\star.png") == "icons/star.png"
    with pytest.raises(UIError):
        ui.check_icon("C:/Windows/x.png")


# ------------------------------------------------------------------------- manifest
def _manifest(tmp_path, **fields):
    folder = tmp_path / fields.get("id", "demo")
    folder.mkdir(exist_ok=True)
    (folder / "main.py").write_text("def activate(api): pass\n", "utf-8")
    data = {"id": "demo", "name": "Demo", "version": "1.0", **fields}
    return manifest.parse(json.dumps(data), folder), folder


def test_clipboard_permission_is_known_and_needs_approval(tmp_path):
    m, _ = _manifest(tmp_path, permissions=["clipboard"])
    assert m.permissions == ["clipboard"] and m.sensitive == ["clipboard"]
    assert "clipboard" in manifest.PERMISSIONS


def test_manifest_icon_and_unknown_fields(tmp_path):
    folder = tmp_path / "demo"
    folder.mkdir()
    (folder / "icon.svg").write_text("<svg/>", "utf-8")
    m, _ = _manifest(tmp_path, icon="icon.svg", colour="red")
    assert m.icon == "icon.svg"
    assert any("colour" in w for w in m.warnings)
    m, _ = _manifest(tmp_path, icon="missing.png")
    assert m.icon == "" and any("not found" in w for w in m.warnings)
    for bad, msg in (("../x.svg", "inside"), ("icon.txt", ".svg, .png")):
        with pytest.raises(manifest.ManifestError, match=msg):
            _manifest(tmp_path, icon=bad)
