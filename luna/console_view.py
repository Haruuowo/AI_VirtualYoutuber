"""
What Luna's console shows. By default only the conversation and anything that needs a person's attention:
what she heard, what she said, warnings, errors and the start-up banner. The running detail (radar, eyes,
timings, clips the microphone threw away, steps, turns, queue) is left out of the window.

Nothing is lost: every line still goes to data/logs/luna_<date>_<time>.log (luna/console_log.py), and
Luna_Details.bat opens a second window that follows that file.

  LUNA_CONSOLE_VIEW=all        show every line in her console, as before (default: chat)
  LUNA_CONSOLE_COLOR=false     no colour on the two speakers' lines
  typing  details  in her console switches between the two views while she runs.

A line is hidden only when its tag is listed in DETAIL_TAGS below, so a new kind of line shows up until
somebody decides it is chatter. With LUNA_CONSOLE_LOG=false there is no log file to keep the detail, so the
console shows everything.
"""
from __future__ import annotations

import os
import re
import sys
import threading

# Tags that are running commentary, not something to act on. "[mic] (..." is a clip she threw away.
DETAIL_TAGS = frozenset({"radar", "eyes", "latency", "legs", "turn", "queue", "group", "walls", "will", "solo"})

_TAG = re.compile(r"\s*\[([^\]]+)\](.*)", re.S)
_HEARD = re.compile(r"\[[^\]]* heard [^\]]*\]")
# Lines that come through Python logging start with "[INFO logger.name] "; the real tag is after it.
# Only INFO and DEBUG are looked through: a warning or an error is always shown.
_LOGGED = re.compile(r"\s*\[(?:INFO|DEBUG) [\w.]+\] ")
_LUNA_FIRST = re.compile(r"luna\b[^\[>]*\[[^\]]*\] > ")
_LUNA_NEXT = re.compile(r"\s+\[[^\]]*\] > ")

COLORS = {"them": "\x1b[96m", "luna": "\x1b[95m"}     # bright cyan / bright magenta
RESET = "\x1b[0m"

_mode = "chat"


def kind(line: str) -> str:
    """'them' (a line she heard), 'luna' (a line she said), 'detail' (chatter) or 'other' (always shown)."""
    if _HEARD.match(line):
        return "them"
    if _LUNA_FIRST.match(line) or _LUNA_NEXT.match(line):
        return "luna"
    m = _TAG.match(_LOGGED.sub("", line, count=1))
    if m:
        tag = m.group(1).strip().lower()
        if tag in DETAIL_TAGS or (tag == "mic" and m.group(2).startswith(" (")):
            return "detail"
    return "other"


def mode_from_env() -> str:
    return "all" if os.getenv("LUNA_CONSOLE_VIEW", "chat").strip().lower() == "all" else "chat"


def current_mode() -> str:
    return _mode


def set_mode(mode: str):
    global _mode
    _mode = "all" if mode == "all" else "chat"


def command(text: str) -> str | None:
    """Typed in her console: 'details' switches the view. Returns the line to print, or None (not a command)."""
    if text.strip().lower() not in ("details", "detail"):
        return None
    set_mode("chat" if _mode == "all" else "all")
    if _mode == "all":
        return "[log] showing everything in this window (type details again for the conversation only)"
    return "[log] showing the conversation only (the rest is in the log file; type details for everything)"


def color_ok(stream) -> bool:
    """True when this stream is a real console that will draw colour codes instead of printing them."""
    if os.getenv("LUNA_CONSOLE_COLOR", "true").strip().lower() in ("0", "false", "no", "off"):
        return False
    try:
        if not stream.isatty():
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-12 if stream is sys.__stderr__ else -11)
        seen = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(seen)):
            return False
        return bool(kernel32.SetConsoleMode(handle, seen.value | 0x0004))    # virtual terminal processing
    except Exception:
        return False


class View:
    """Turns the text written to the console into the text to show. mode=None follows `details`."""

    def __init__(self, mode: str | None = None, color: bool = False):
        self._fixed, self._color = mode, color
        self._buf = ""
        self._through = False        # the start of this line is already on screen: the rest follows as is
        self._last_blank = False
        self._lock = threading.Lock()

    def _line(self, line: str) -> str:
        body = line[:-1] if line.endswith("\n") else line
        if (self._fixed or _mode) == "all":
            what = kind(body) if self._color else "other"
        else:
            what = kind(body)
            if what == "detail":
                return ""
            if not body.strip():
                if self._last_blank:
                    return ""          # hidden lines must not leave a stack of empty ones
                self._last_blank = True
                return line
        self._last_blank = False
        if self._color and what in COLORS:
            return f"{COLORS[what]}{body}{RESET}" + ("\n" if line.endswith("\n") else "")
        return line

    def feed(self, text: str) -> str:
        out = []
        with self._lock:
            self._buf += text
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                line += "\n"
                if self._through:
                    self._through = False
                    self._last_blank = False
                    out.append(line)
                else:
                    out.append(self._line(line))
        return "".join(out)

    def pending(self) -> str:
        """Called on flush: an unfinished line (the 'you > ' prompt) has to appear now."""
        with self._lock:
            if not self._buf or self._through:
                rest, self._buf = self._buf, ""
                return rest
            if (self._fixed or _mode) != "all" and kind(self._buf) == "detail":
                return ""
            rest, self._buf = self._buf, ""
            self._through = True
            return rest
