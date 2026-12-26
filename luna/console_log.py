"""
Keeps a copy of everything Luna's console shows in data/logs/luna_<date>_<time>.log, with a
timestamp on every line, so a bad session can be read back afterwards ("she answered twice at 03:21").

Local only (data/logs/ is gitignored). Keeps the newest 12 files. Off: LUNA_CONSOLE_LOG=false.

The file gets every line. What the console window itself shows is decided by luna/console_view.py
(the conversation only by default; LUNA_CONSOLE_VIEW=all for everything).
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[1] / "data" / "logs"
KEEP_FILES = 12


class _Tee:
    """Writes to the real console AND the log file; never lets a logging problem break a print()."""

    def __init__(self, stream, sink: "_Sink", view=None):
        self._stream, self._sink, self._view = stream, sink, view

    def write(self, text):
        try:
            self._sink.write(text)
        except Exception:
            pass
        if self._view is None:
            return self._stream.write(text)
        try:
            shown = self._view.feed(text)
        except Exception:
            shown = text
        if shown:
            self._stream.write(shown)
        return len(text)

    def flush(self):
        try:
            self._sink.flush()
        except Exception:
            pass
        if self._view is not None:
            try:
                rest = self._view.pending()
            except Exception:
                rest = ""
            if rest:
                self._stream.write(rest)
        return self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _Sink:
    def __init__(self, path: Path, clock=time.time):
        self._file = open(path, "a", encoding="utf-8", errors="replace")
        self._lock = threading.Lock()
        self._at_line_start = True
        self._clock = clock

    def write(self, text: str):
        if not text:
            return
        with self._lock:
            for piece in text.splitlines(keepends=True):
                if self._at_line_start and piece.strip():
                    self._file.write(time.strftime("%H:%M:%S ", time.localtime(self._clock())))
                self._file.write(piece)
                self._at_line_start = piece.endswith("\n")
            if self._at_line_start:     # a finished line goes to disk now: the file is read while she runs
                self._file.flush()

    def flush(self):
        with self._lock:
            self._file.flush()


def prune(log_dir: Path = LOG_DIR, keep: int = KEEP_FILES):
    files = sorted(log_dir.glob("luna_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            pass


def start_console_log(log_dir: Path = LOG_DIR) -> Path | None:
    """Call once, before logging is configured. Returns the log file's path (None when off)."""
    if os.getenv("LUNA_CONSOLE_LOG", "true").lower() in ("0", "false", "no", "off"):
        return None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / time.strftime("luna_%Y-%m-%d_%H-%M-%S.log")
        sink = _Sink(path)
        from luna import console_view
        console_view.set_mode(console_view.mode_from_env())
        sys.stdout = _Tee(sys.stdout, sink, console_view.View(color=console_view.color_ok(sys.stdout)))
        sys.stderr = _Tee(sys.stderr, sink, console_view.View(color=console_view.color_ok(sys.stderr)))
        prune(log_dir)
        return path
    except Exception:
        return None
