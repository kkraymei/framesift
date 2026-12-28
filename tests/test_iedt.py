"""Developing RAW files through IEDT, against a stand-in that keeps IEDT's rules for plans."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
from test_heic import record, snapshot
from test_i18n import CHINESE, texts
from test_ui import drain, make_scene

from framesift import app as app_module
from framesift import i18n, iedt
from framesift.app import MainWindow
from framesift.iedt import IedtError
from framesift.iedt_dialog import CHOOSE, IedtDialog
from framesift.storage import Store

# Speaks IEDT's command line. The contents of a RAW file say what should happen to it.
STAND_IN = '''
import hashlib, json, sys, time
from pathlib import Path

here, arguments = Path(__file__).parent, sys.argv[1:]
with (here / "calls.txt").open("a", encoding="utf-8") as calls:
    calls.write(json.dumps(arguments) + "\\n")

def answer(status_code=0, **values):
    print(json.dumps(values))
    sys.exit(status_code)

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

if arguments[0] == "status":
    answer(edit=None if (here / "no-edit").exists() else "Edit.exe", busy=(here / "busy").exists())
if arguments[0] == "batch":
    assert "--apply" not in arguments and "--silent" in arguments
    file = Path(arguments[arguments.index("--plan") + 1])
    raws = sorted(Path(arguments[1]).glob("*.ARW"))
    assert raws and not file.exists()
    file.write_text(json.dumps(arguments))
    ok = not (here / "full").exists()
    answer(code=digest(file)[:6], disk={"ok": ok, "needBytes": 3_000_000_000, "freeBytes": 9_000_000_000},
           damaged=["RAW file is incomplete: " + p.name for p in raws if p.read_bytes() == b"damaged"])
file = Path(arguments[1])
approval = file.with_name(file.name + ".approved")
if arguments[0] == "approve":
    if arguments[2:] != ["--code", digest(file)[:6]]:
        answer(2, error="Code does not match this plan's digest prefix. Nothing approved.")
    approval.write_text(digest(file))
    answer(status="approved")
assert arguments[0] == "apply" and arguments[2:] == ["--apply"]
if not approval.exists() or approval.read_text() != digest(file):
    answer(2, error="Plan is not approved.")
batch = json.loads(file.read_text())
out, suffix = Path(batch[2]), batch[batch.index("--format") + 1]
out.mkdir()
items = [{"Index": i, "Input": str(p), "Output": str(out / (p.stem + "." + suffix)), "Status": "pending",
          "Error": None, "LookSkipped": False} for i, p in enumerate(sorted(Path(batch[1]).glob("*.ARW")))]

def journal():
    for _ in range(50):
        try:
            (out / "tmp").write_text(json.dumps({"Items": items}))
            (out / "tmp").replace(out / ".iedt-batch.json")
            return
        except PermissionError:
            time.sleep(0.01)

for item in items:
    item["Status"] = "running"
    journal()
    content = Path(item["Input"]).read_bytes()
    time.sleep(0.3 if content.startswith(b"slow") else 0.02)
    if content in (b"damaged", b"edit open"):
        item["Status"] = "failed"
        item["Error"] = {b"damaged": "RAW file is incomplete: x", b"edit open": "Please close Sony Edit first | Edit PID 0"}[content]
        journal()
        if content == b"edit open":
            answer(2, error="Batch stopped at x: " + item["Error"])
        continue
    Path(item["Output"]).write_bytes(b"developed " + content)
    item["Status"], item["LookSkipped"] = "done", content == b"old camera" and any(a.startswith("look=") for a in batch)
    journal()
time.sleep(0.2)  # Edit takes a moment to close
bad = [item for item in items if item["Status"] != "done"]
answer(2, error="some failed") if bad else answer(state="completed")
'''


@pytest.fixture(scope="module")
def application():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def program(tmp_path, monkeypatch):
    folder = tmp_path / "iedt"
    folder.mkdir()
    script = folder / "iedt.py"
    script.write_text(STAND_IN, encoding="utf-8")
    monkeypatch.setattr(iedt, "_command", lambda program, *rest: [sys.executable, str(program), *map(str, rest)])
    monkeypatch.setattr(iedt, "POLL", 0.02)
    return script


def raw(path: Path, content: bytes) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return record(path)


def calls(program: Path) -> list[list[str]]:
    return [json.loads(line) for line in (program.parent / "calls.txt").read_text(encoding="utf-8").splitlines()]


def files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_develops_the_raw_files_into_the_same_subfolders(tmp_path, program):
    photos, out = tmp_path / "照片", tmp_path / "out"
    pair = raw(photos / "b" / "one.arw", b"second")
    (photos / "b" / "one.JPG").write_bytes(b"jpeg")
    pair.update(primary=str(photos / "b" / "one.JPG"), paths=[str(photos / "b" / "one.JPG"), *pair["paths"]])
    records = [raw(photos / "a" / "one.ARW", b"first"), pair, raw(photos / "old 1.ARW", b"old camera"),
               raw(photos / "broken.ARW", b"damaged"), raw(photos / "canon.CR3", b"other")]
    before, steps = snapshot(photos), []
    plan = iedt.prepare(program, records, photos, out, "jpg", "FL")
    assert (len(plan.names), plan.damaged, plan.need, plan.free) == (4, 1, 3_000_000_000, 9_000_000_000)
    assert [call[0] for call in calls(program)] == ["status", "batch"]  # nothing approved or developed yet
    assert not list(out.rglob("*.jpg"))
    report = iedt.develop(plan, progress=lambda *step: steps.append(step))
    assert files(out) == {"a/one.jpg": b"developed first", "b/one.jpg": b"developed second", "old 1.jpg": b"developed old camera"}
    assert report == {"developed": 3, "failed": [("broken.ARW", "RAW 文件不完整或已损坏。")], "plain": 1,
                      "cancelled": False, "error": ""}
    assert snapshot(photos) == before
    assert {total for _, total, _ in steps} == {4} and [done for done, *_ in steps] == sorted(done for done, *_ in steps)
    assert steps[-1] == (4, 4, "正在收尾…")
    assert [call[0] for call in calls(program)] == ["status", "batch", "approve", "apply"]
    batch = calls(program)[1]
    assert batch[batch.index("--set") + 1] == "look=FL" and "--reuse" in batch


def test_settings_file_and_camera_settings(tmp_path, program):
    records = [raw(tmp_path / "photos" / "a.ARW", b"x")]
    template = tmp_path / "my look.XML"
    with pytest.raises(IedtError, match="找不到设置文件"):
        iedt.prepare(program, records, tmp_path / "photos", tmp_path / "out", recipe=str(template))
    template.write_text("<xml/>")
    iedt.develop(iedt.prepare(program, records, tmp_path / "photos", tmp_path / "out", "tif", str(template)))
    iedt.develop(iedt.prepare(program, records, tmp_path / "photos", tmp_path / "plain"))
    with_file, plain = (call for call in calls(program) if call[0] == "batch")
    assert with_file[with_file.index("--preset") + 1] == str(template)
    assert "--reuse" not in with_file and "--set" not in with_file  # IEDT refuses reuse with a settings file
    assert "--preset" not in plain and "--set" not in plain
    assert set(files(tmp_path / "out")) == {"a.tif"} and set(files(tmp_path / "plain")) == {"a.jpg"}


def test_a_plan_changed_after_it_was_shown_is_not_run(tmp_path, program):
    plan = iedt.prepare(program, [raw(tmp_path / "photos" / "a.ARW", b"x")], tmp_path / "photos", tmp_path / "out")
    plan.file.write_text(plan.file.read_text() + " ")
    with pytest.raises(IedtError):
        iedt.develop(plan)
    assert "apply" not in [call[0] for call in calls(program)] and not (tmp_path / "out").exists()


def test_cancelling_finishes_the_current_photo(tmp_path, program):
    photos, cancel = tmp_path / "photos", threading.Event()
    records = [raw(photos / f"{n}.ARW", b"slow %d" % n) for n in range(6)]
    assert iedt.prepare(program, records, photos, tmp_path / "none", cancelled=lambda: True) is None
    assert not (tmp_path / "none").exists()

    def progress(done, _total, _text):
        if done == 1:
            cancel.set()

    report = iedt.develop(iedt.prepare(program, records, photos, tmp_path / "out"), cancel.is_set, progress)
    assert report["cancelled"] and not report["error"] and not report["failed"]
    assert files(tmp_path / "out") == {f"{n}.jpg": b"developed slow %d" % n for n in range(report["developed"])}
    assert 1 <= report["developed"] < 6


def test_reasons_a_job_cannot_start_or_go_on(tmp_path, program):
    photos, out = tmp_path / "photos", tmp_path / "out"
    good = raw(photos / "a.ARW", b"x")

    def refused(records, match, target=out, error=IedtError):
        with pytest.raises(error, match=match):
            iedt.prepare(program, records, photos, target)
        assert not out.exists()

    refused([raw(photos / "a.CR3", b"x")], "没有索尼 ARW")
    refused([raw(photos / "bad.ARW", b"damaged")], "不完整")
    refused([good], "overlap", photos / "out", ValueError)
    for sign, match in (("busy", "先关闭索尼 Edit"), ("no-edit", "没有找到"), ("full", "需要 3.0 GB，可用 9.0 GB")):
        (program.parent / sign).touch()
        refused([good], match)
        (program.parent / sign).unlink()
    (tmp_path / "empty.py").write_text("")
    with pytest.raises(IedtError, match="iedt.exe"):
        iedt.prepare(tmp_path / "empty.py", [good], photos, out)

    stopping = [good, raw(photos / "b.ARW", b"edit open"), raw(photos / "c.ARW", b"x")]
    report = iedt.develop(iedt.prepare(program, stopping, photos, out))
    assert (report["developed"], report["error"]) == (1, "请先关闭索尼 Edit，再重新导出。")
    assert set(files(out)) == {"a.jpg"}


@pytest.mark.skipif(sys.platform != "win32", reason="IEDT runs on Windows")
def test_find_prefers_the_chosen_program(tmp_path):
    chosen = tmp_path / "iedt.exe"
    assert iedt.find(str(chosen)) != chosen
    chosen.touch()
    assert iedt.find(str(chosen)) == chosen


@pytest.fixture
def window(application, tmp_path, program, monkeypatch):
    photos = tmp_path / "photos"
    photos.mkdir()
    make_scene(photos / "a.jpg")
    make_scene(photos / "b.jpg", blur=3)
    monkeypatch.setattr(iedt, "find", lambda saved=None: program)
    window = MainWindow(Store(tmp_path / "data"))
    window.show()
    window.set_root(photos)
    window.start_scan()
    drain(application, window)
    (photos / "a.ARW").write_bytes(b"x")  # as if it had been scanned as a pair
    first = next(r for r in window.records if r["primary"].endswith("a.jpg"))
    first["paths"] = [*first["paths"], str(photos / "a.ARW")]
    yield window
    window.close()


def test_nothing_is_approved_before_the_user_agrees(application, window, program, tmp_path, monkeypatch):
    shown, asked, agree = [], [], [False]
    monkeypatch.setattr(app_module, "alert", lambda parent, title, text="": shown.append((title, text)))
    monkeypatch.setattr(app_module, "confirm", lambda parent, title, text, *_: (asked.append(text), agree[0])[1])
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    monkeypatch.setattr(IedtDialog, "exec", lambda self: (self._use("FL"), self.accept(), self.result())[2])
    before = snapshot(window.root)
    window.export_iedt()
    assert window.busy
    drain(application, window)
    assert "照片：1 张 ARW" in asked[0] and "创意外观 FL · JPEG" in asked[0] and "3.0 GB" in asked[0]
    assert {call[0] for call in calls(program)} == {"status", "batch"}
    assert not (tmp_path / "FrameSift RAW").exists() and not shown and not window.busy

    agree[0] = True
    window.export_iedt()
    drain(application, window)
    assert files(tmp_path / "FrameSift RAW") == {"a.jpg": b"developed x"}
    assert shown == [("RAW 显影完成", f"输出：{tmp_path / 'FrameSift RAW'}\n已显影 1 张")]
    assert snapshot(window.root) == before and not window.busy

    (program.parent / "busy").touch()
    window.export_iedt()
    drain(application, window)
    assert shown[-1] == ("无法显影", "请先关闭索尼 Edit，再重新导出。")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_: str(window.root))
    window.export_iedt()
    assert shown[-1][0] == "无法导出" and not window.busy


def test_dialog_choices(application, window, tmp_path, monkeypatch):
    template = tmp_path / "mine.xml"
    template.write_text("<xml/>")
    dialog = IedtDialog(window)
    assert dialog.export.isEnabled() and "1 张 ARW" in dialog.note.text() and "跳过" in dialog.note.text()
    dialog._use("FL")
    for answer, expected in (("", "FL"), (str(template), str(template))):
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_, answer=answer: (answer, ""))
        dialog.recipe.setCurrentIndex(dialog.recipe.findData(CHOOSE))
        dialog._choose_recipe(0)
        assert dialog.recipe.currentData() == expected
    dialog.form.setCurrentIndex(1)
    dialog.accept()
    again = IedtDialog(window)
    assert (again.recipe.currentData(), again.recipe.currentText(), again.form.currentData()) == (str(template), "mine.xml", "tif")
    template.unlink()
    assert IedtDialog(window).recipe.currentData() == ""  # the file is gone, so back to the camera's settings

    other = next(r["id"] for r in window.records if r["primary"].endswith("b.jpg"))
    window.gallery.select([other])
    alone = IedtDialog(window, selected=True)
    assert len(alone.records()) == 1 and not alone.export.isEnabled()
    monkeypatch.setattr(iedt, "find", lambda saved=None: None)
    missing = IedtDialog(window)
    assert not missing.export.isEnabled() and "iedt.exe" in missing.note.text()
    assert missing.result() != QDialog.DialogCode.Accepted


def test_dialog_in_english(application, window):
    i18n.use("en")
    try:
        assert not [text for text in texts(IedtDialog(window)) if CHINESE.search(text)]
    finally:
        i18n.use("zh")
