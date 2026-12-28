"""Develop Sony RAW files with Sony's own rendering, through IEDT (sony-imaging-edge-cli).

IEDT drives the installed Imaging Edge Edit and writes only what someone has approved: it records
a plan bound to the exact files and settings, takes an approval for that plan, and runs it once.
``prepare`` makes the plan, the interface shows what it holds, and ``develop`` approves and runs it
after the user agreed. Nothing here may call ``develop`` without that.

IEDT reads one flat folder, so the chosen files are first copied into a working folder inside the
new export folder. That keeps the photo folder untouched, and the finished pictures are then sorted
into the same subfolders as the originals.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .i18n import tr
from .storage import inside

LOOKS = ("ST", "PT", "NT", "VV", "VV2", "FL", "IN", "SH", "BW", "SE")
FORMATS = ("jpg", "tif")
WORKING = ".framesift-iedt"
POLL = 0.5  # seconds between looks at IEDT's journal
FINISH = 120  # seconds a cancelled job may take to complete the photo it is on
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class IedtError(RuntimeError):
    """A reason the job cannot go on, in words for the user."""


@dataclass
class Plan:
    program: Path
    destination: Path
    file: Path
    code: str  # proves which plan was approved
    names: dict[str, Path]  # working name -> path of the RAW below the photo folder
    suffix: str
    need: int = 0  # bytes
    free: int = 0
    damaged: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)

    @property
    def working(self) -> Path:
        return self.destination / WORKING


def find(saved: str | None = None) -> Path | None:
    """The chosen iedt.exe, or the one in the project folder next to this program's."""
    if sys.platform != "win32":
        return None
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
    nearby = [folder / "sony-imaging-edge-cli" / "iedt.exe" for folder in here.parents[:5]]
    return next((path for path in ([Path(saved)] if saved else []) + nearby if path.is_file()), None)


def sony_raw(record: dict) -> Path | None:
    return next((Path(name) for name in record["paths"] if name.lower().endswith(".arw")), None)


def explain(text: str) -> str:
    """IEDT's errors are for programmers. Say what to do about the common ones."""
    for sign, reason in (
        ("Please close Sony Edit", tr("请先关闭索尼 Edit，再重新导出。")),
        ("Busy", tr("IEDT 正在处理其他任务，请稍后再试。")),
        ("Missing Sony Edit", tr("没有找到索尼 Imaging Edge Desktop 的 Edit。请先安装。")),
        ("Select a local output folder", tr("Edit 的导出位置不在本机硬盘上。请先在 Edit 中手动导出一次到本机硬盘。")),
        ("Unsupported Edit menu", tr("IEDT 不支持这个版本或语言的 Edit。")),
        ("Look unavailable", tr("这台相机不支持所选的创意外观。")),
        ("RAW file", tr("RAW 文件不完整或已损坏。")),
        ("Not enough disk space", tr("磁盘空间不足。")),
    ):
        if sign in text:
            return reason
    return text.split(" | Edit PID")[0].strip() or tr("IEDT 没有说明原因。")


def _command(program: Path, *arguments) -> list[str]:
    return [str(program), *map(str, arguments)]


def _answer(output: bytes) -> dict:
    """The JSON object IEDT ends its output with."""
    lines = output.decode("utf-8", "replace").strip().splitlines()
    try:
        answer = json.loads(lines[-1])
        if isinstance(answer, dict):
            return answer
    except (IndexError, ValueError):
        pass
    raise IedtError(tr("IEDT 没有正常返回结果。请确认选择的是 iedt.exe。"))


def _ask(program: Path, *arguments) -> dict:
    try:
        run = subprocess.run(
            _command(program, *arguments), stdin=subprocess.DEVNULL, capture_output=True, creationflags=_NO_WINDOW
        )
    except OSError as error:
        raise IedtError(tr("无法运行 IEDT：{0}", error)) from error
    answer = _answer(run.stdout)
    if answer.get("error"):
        raise IedtError(explain(str(answer["error"])))
    return answer


def discard(plan: Plan | Path) -> None:
    """Remove the working folder, and the export folder if nothing was written to it."""
    destination = plan.destination if isinstance(plan, Plan) else plan
    working = destination / WORKING
    for _ in range(20):  # Edit can hold its files for a moment after it was stopped
        shutil.rmtree(working, ignore_errors=True)
        if not working.exists():
            break
        time.sleep(0.25)
    with suppress(OSError):
        destination.rmdir()


def prepare(
    program: Path,
    records: list[dict],
    source_root: Path,
    destination: Path,
    form: str = "jpg",
    recipe: str = "",
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int, str], None] = lambda *_: None,
) -> Plan | None:
    """Copy the RAW files and record a plan. Develops nothing. None when cancelled.

    ``recipe`` is empty for the camera's settings, a Creative Look, or the path of a settings
    file saved by Edit.
    """
    root, destination = Path(source_root).resolve(strict=True), Path(destination)
    if inside(destination, root) or inside(root, destination):
        raise ValueError("Source and destination must not overlap (ancestor relation)")
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Destination already exists: {destination}")
    template = recipe.lower().endswith(".xml")
    if template and not Path(recipe).is_file():
        raise IedtError(tr("找不到设置文件：{0}", recipe))
    state = _ask(program, "status")
    if not state.get("edit"):
        raise IedtError(explain("Missing Sony Edit"))
    if state.get("busy"):
        raise IedtError(explain("Please close Sony Edit"))

    sources = [path for path in map(sony_raw, records) if path]
    if not sources:
        raise IedtError(tr("这些照片没有索尼 ARW 文件。"))
    raws, out = destination / WORKING / "raw", destination / WORKING / "out"
    raws.mkdir(parents=True)
    plan = Plan(program, destination, destination / WORKING / "plan.json", "", {}, form)
    try:
        for number, source in enumerate(sources, 1):
            if cancelled():
                discard(plan)
                return None
            progress(number - 1, len(sources), tr("正在复制 {0}", source.name))
            relative, name = source.relative_to(root), f"{number:05}"
            try:
                if shutil.disk_usage(raws).free < source.stat().st_size + (1 << 29):
                    raise IedtError(explain("Not enough disk space"))
                shutil.copyfile(source, raws / f"{name}.ARW")
            except OSError as error:  # this photo only
                (raws / f"{name}.ARW").unlink(missing_ok=True)
                plan.failed.append((str(relative), error.strerror or str(error)))
            else:
                plan.names[name] = relative
        if not plan.names:
            raise IedtError(tr("无法读取这些 RAW：{0}", plan.failed[0][1]))
        progress(0, len(sources), tr("正在核对照片…"))
        settings = ("--preset", recipe) if template else ("--set", f"look={recipe}") if recipe else ()
        # One Edit for the whole batch saves its start for every photo. Not offered with a settings file.
        reuse = () if template else ("--reuse",)
        made = _ask(program, "batch", raws, out, "--format", form, *settings, *reuse, "--silent", "--plan", plan.file)
        plan.code = made["code"]
        disk = made.get("disk") or {}
        plan.need, plan.free = disk.get("needBytes", 0), disk.get("freeBytes", 0)
        plan.damaged = len(made.get("damaged") or ())
        if disk and not disk.get("ok"):
            raise IedtError(tr("磁盘空间不足：需要 {0:.1f} GB，可用 {1:.1f} GB。", plan.need / 1e9, plan.free / 1e9))
        if plan.damaged == len(plan.names):
            raise IedtError(explain("RAW file"))
    except BaseException:
        discard(plan)
        raise
    return plan


def _journal(plan: Plan, last: list[dict]) -> list[dict]:
    """IEDT's record of each photo. It replaces the file as a whole, so a failed read can wait."""
    try:
        return json.loads((plan.working / "out" / ".iedt-batch.json").read_bytes())["Items"]
    except (OSError, ValueError, KeyError):
        return last


def _name(plan: Plan, item: dict) -> Path:
    return plan.names[re.split(r"[\\/]", item["Input"])[-1].rsplit(".", 1)[0]]


def develop(
    plan: Plan,
    cancelled: Callable[[], bool] = lambda: False,
    progress: Callable[[int, int, str], None] = lambda *_: None,
) -> dict:
    """Approve and run a plan the user has agreed to, once.

    Cancelling lets the current photo finish, so no half-written picture is left anywhere.
    """
    total, items, shown = len(plan.names), [], None
    report = {"developed": 0, "failed": list(plan.failed), "plain": 0, "cancelled": False, "error": ""}
    try:
        _ask(plan.program, "approve", plan.file, "--code", plan.code)
        with (plan.working / "result.txt").open("wb") as output, (plan.working / "log.txt").open("wb") as log:
            process = subprocess.Popen(
                _command(plan.program, "apply", plan.file, "--apply"),
                stdin=subprocess.DEVNULL, stdout=output, stderr=log, creationflags=_NO_WINDOW,
                env={**os.environ, "IEDT_QUEUE_TIMEOUT_MS": "60000"},
            )
            finishing, deadline = None, 0.0
            try:
                while process.poll() is None:
                    items = _journal(plan, items)
                    current = next((item for item in items if item["Status"] == "running"), None)
                    done = sum(item["Status"] in ("done", "failed") for item in items)
                    if cancelled():
                        if not report["cancelled"]:
                            report["cancelled"] = True
                            finishing, deadline = current and current["Index"], time.monotonic() + FINISH
                            progress(done, total, tr("正在停止，先完成当前照片…"))
                        if finishing is None or current is None or current["Index"] != finishing or time.monotonic() > deadline:
                            break
                    elif shown != (state := (done, current and current["Index"])):
                        shown = state
                        waiting = tr("正在收尾…") if done else tr("正在启动索尼 Edit…")
                        progress(done, total, _name(plan, current).name if current else waiting)
                    time.sleep(POLL)
            finally:
                if process.poll() is None:
                    process.kill()  # IEDT's Edit ends with it
                process.wait()
        items = _journal(plan, items)
        for item in items:
            relative = _name(plan, item)
            if item["Status"] == "done":
                target = (plan.destination / relative).with_suffix(f".{plan.suffix}")
                target.parent.mkdir(parents=True, exist_ok=True)
                (plan.working / "out" / Path(item["Output"]).name).rename(target)
                report["developed"] += 1
                report["plain"] += bool(item.get("LookSkipped"))
            elif item["Status"] == "failed":
                report["failed"].append((str(relative), explain(item.get("Error") or "")))
        if not report["cancelled"] and process.returncode:
            error = explain(str(_answer((plan.working / "result.txt").read_bytes()).get("error") or ""))
            if not items:
                raise IedtError(error)
            if any(item["Status"] in ("pending", "running") for item in items):  # it gave up on the rest
                report["error"] = explain(next((i["Error"] for i in reversed(items) if i.get("Error")), "") or error)
        return report
    finally:
        discard(plan)
