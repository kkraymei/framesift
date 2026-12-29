"""Run a library scan, and the analysis that follows it, in a process of its own.

Scan threads inside the window's process compete with it for Python's interpreter lock: every
drawing call may then wait for several of them, so a repaint of 5 ms took 100. A separate process
leaves the window alone, runs at a lower priority than whatever the user is doing, gives all its
memory back when it ends, and a photo that crashes a decoder ends the scan instead of the program.

Imports stay light: the child sets thread limits here before NumPy and OpenCV are loaded.
"""

from __future__ import annotations

import multiprocessing
import os
import queue
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .i18n import tr

SEND_INTERVAL = 0.1  # seconds between messages, so a fast scan sends few large ones
SEND_LIMIT = 32  # records per message; unpacking one holds the interpreter lock for a moment
BREATHER = 0.004  # seconds left to the window after each message
START_TIMEOUT = 60  # seconds until a child that never reports is given up


def enabled() -> bool:
    return os.environ.get("FRAMESIFT_SCAN_PROCESS") != "0"


def _step_back() -> None:
    """Let the window and the user's other programs go first."""
    try:
        if sys.platform == "win32":
            import ctypes

            kernel = ctypes.WinDLL("kernel32")
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(5)
    except (OSError, AttributeError):
        pass  # a scan at normal priority still works


def _deliver(channel, messages: queue.SimpleQueue, cancel) -> None:
    """Send what the scan reports, a tenth of a second's worth at a time."""
    pause = threading.Event()
    finished = False
    while not finished:
        records, progress, end = [], None, None
        message = messages.get()
        while True:
            kind, value = message
            if kind == "record":
                records.append(value)
            elif kind == "progress":
                progress = value  # only the latest is worth showing
            else:
                end, finished = message, True
            if finished or len(records) >= SEND_LIMIT:
                break
            try:
                message = messages.get_nowait()
            except queue.Empty:
                break
        try:
            channel.send(("update", (records, progress)))
            if end:
                channel.send(end)
        except OSError:  # the window is gone: finish the current photos and leave
            cancel.set()
            return
        if len(records) < SEND_LIMIT:
            pause.wait(SEND_INTERVAL)


def _work(channel, cancel, options: dict) -> None:
    _step_back()
    # The scan already works on several photos at once; more threads for each only add overhead.
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    import cv2

    cv2.setNumThreads(1)
    from . import accel
    from .scanner import complete_root, scan

    options = dict(options)
    accel.set_enabled(options.pop("accelerate", True))  # chosen in the window, not known here
    finishing = options.pop("finishing", False)
    channel.send(("started", None))
    messages: queue.SimpleQueue = queue.SimpleQueue()
    sender = threading.Thread(target=_deliver, args=(channel, messages, cancel))
    sender.start()
    try:
        def progress(*values):
            messages.put(("progress", values))

        if finishing:
            result = complete_root(
                cancel=cancel, progress=progress, ready=lambda *late: messages.put(("record", late)), **options,
            )
        else:
            result = scan(
                cancel=cancel, progress=progress, ready=lambda record: messages.put(("record", record)), **options,
            )[1:]
        messages.put(("done", result))
    except Exception as exc:
        messages.put(("failed", f"{type(exc).__name__}: {exc}"))
    sender.join()
    channel.close()


def run(
    root: Path,
    data_dir: Path,
    mode: str,
    recursive: bool,
    cancel: threading.Event,
    progress: Callable[[int, int, str], None],
    ready: Callable[[list[dict]], None],
    sensitivity: float = 1.0,
    recognize: bool = True,
    defer: bool = False,
) -> tuple[list[dict], list[str], bool]:
    """``scanner.scan`` in a child process; ``ready`` receives lists of finished records.

    Falls back to a scan in this process where no child can be started."""
    options = {
        "root": root, "data_dir": data_dir, "mode": mode, "recursive": recursive,
        "sensitivity": sensitivity, "recognize": recognize, "defer": defer,
    }
    if enabled():
        try:
            return _supervise({**options, "accelerate": _accelerate()}, cancel, progress, ready)
        except _NotStarted:
            pass
    from .scanner import scan

    return scan(cancel=cancel, progress=progress, ready=lambda record: ready([record]), **options)


def complete(
    root: Path,
    data_dir: Path,
    mode: str,
    cancel: threading.Event,
    progress: Callable[[int, int], None],
    ready: Callable[[list[tuple[str, dict]]], None],
    recognize: bool = True,
) -> tuple[list[str], int]:
    """``scanner.complete_root`` in a child process; ``ready`` receives lists of photo IDs with
    their new fields. Returns the errors and how many photos remain."""
    options = {"root": root, "data_dir": data_dir, "mode": mode, "recognize": recognize}
    if enabled():
        try:
            return _supervise({**options, "accelerate": _accelerate(), "finishing": True}, cancel, progress, ready)[1:]
        except _NotStarted:
            pass
    from .scanner import complete_root

    return complete_root(cancel=cancel, progress=progress, ready=lambda *late: ready([late]), **options)


def _accelerate() -> bool:
    from . import accel

    return accel.enabled()


class _NotStarted(Exception):
    pass


def _supervise(options: dict, cancel, progress, ready):
    context = multiprocessing.get_context("spawn")  # the same everywhere, and safe beside Qt's threads
    receiver, sender = context.Pipe(duplex=False)
    stop = context.Event()
    process = context.Process(target=_work, args=(sender, stop, options), name="framesift-scan", daemon=True)
    try:
        process.start()
    except OSError as exc:
        receiver.close()
        sender.close()
        raise _NotStarted from exc
    sender.close()  # only the child holds it now, so its end is noticed here
    records: list[dict] = []
    started, waited = False, 0.0
    try:
        while True:
            if cancel.is_set():
                stop.set()
            if not receiver.poll(SEND_INTERVAL):
                waited += SEND_INTERVAL
                if not started and waited > START_TIMEOUT:
                    raise _NotStarted
                continue
            try:
                kind, value = receiver.recv()
            except (EOFError, OSError):
                if not started:
                    raise _NotStarted from None
                process.join(5)
                raise RuntimeError(
                    tr("扫描意外中断（代码 {0}）。已完成的结果已保存，可以重新扫描。", process.exitcode)
                ) from None
            if kind == "started":
                started = True
            elif kind == "update":
                finished, step = value
                if finished:
                    records.extend(finished)
                    ready(finished)
                    time.sleep(BREATHER)
                if step:
                    progress(*step)
            elif kind == "failed":
                raise RuntimeError(value)
            else:
                errors, stopped = value
                return records, errors, stopped
    finally:
        stop.set()
        process.join(10 if started else 0)
        if process.is_alive():
            process.terminate()
            process.join()
        receiver.close()
