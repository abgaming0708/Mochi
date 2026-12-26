import json

from backend.settings import DEFAULTS, Settings, deep_merge


def test_defaults_when_file_missing(tmp_path):
    s = Settings(tmp_path / "settings.json")
    assert s.get("user_name") == DEFAULTS["user_name"]
    assert s.get("prayer.method") == "auto"
    assert s.get("location.mode") == "ask"
    assert s.get("does.not.exist", "x") == "x"


def test_corrupted_file_is_backed_up_and_defaults_used(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("{ this is not json", encoding="utf-8")
    s = Settings(f)
    assert s.all() == DEFAULTS
    backups = list(tmp_path.glob("settings.corrupt-*.json"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{ this is not json"


def test_non_object_root_counts_as_corrupted(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text("[1, 2, 3]", encoding="utf-8")
    assert Settings(f).all() == DEFAULTS


def test_partial_file_is_merged_with_defaults(tmp_path):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"theme": "light", "prayer": {"school": 0}}), encoding="utf-8")
    s = Settings(f)
    assert s.get("theme") == "light"
    assert s.get("prayer.school") == 0
    assert s.get("prayer.method") == "auto"     # filled from defaults
    assert s.get("hotkeys.toggle_island") == "ctrl+alt+m"


def test_update_saves_atomically(tmp_path):
    f = tmp_path / "settings.json"
    s = Settings(f)
    s.update({"user_name": "Mochi"})
    assert json.loads(f.read_text(encoding="utf-8"))["user_name"] == "Mochi"
    assert not (tmp_path / "settings.json.tmp").exists()
    assert Settings(f).get("user_name") == "Mochi"


def test_get_returns_copies(tmp_path):
    s = Settings(tmp_path / "settings.json")
    loc = s.get("location")
    loc["name"] = "Changed"
    assert s.get("location.name") == ""


def test_deep_merge_does_not_mutate():
    a = {"x": {"y": 1}}
    b = deep_merge(a, {"x": {"z": 2}})
    assert a == {"x": {"y": 1}} and b == {"x": {"y": 1, "z": 2}}
