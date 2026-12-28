from PIL import Image

from frameshift.scanner import scan
from frameshift.storage import Store


def test_subject_cache_and_manual_override_preserve_ratings(tmp_path):
    root = tmp_path / "photos"
    root.mkdir()
    Image.new("RGB", (300, 200), "#404040").save(root / "one.jpg")
    records, _, _ = scan(root, tmp_path / "cache")
    identity = records[0]["id"]
    store = Store(tmp_path / "cache")
    store.rate(identity, 4)
    subject = {"primary": "人物", "action": "站立", "version": "test"}
    store.save_subject(identity, subject)
    store.override_subject(identity, {"primary": "动物", "action": ""})
    value = store.records(root)[0]
    assert value["subject"] == subject and value["subject_override"]["primary"] == "动物"
    assert value["rating"] == 4
    store.override_subject(identity, None)
    assert store.records(root)[0]["subject_override"] is None
    store.close()
