"""
Luna's Eyes in VRChat — Real-Time Window Capture, Vision LLM Scene Understanding,
and Visual Target Tracking / Wall Avoidance.
"""
import asyncio
import base64
import ctypes
from ctypes import wintypes
import io
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import cv2
import httpx
import numpy as np
from PIL import Image, ImageGrab

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
PW_RENDERFULLCONTENT = 0x00000002
BI_RGB = 0

# Explicit 64-bit Win32 handle types so pointers > 32-bit never truncate
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowDC.argtypes = [wintypes.HWND]
user32.GetWindowDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.PrintWindow.restype = wintypes.BOOL

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL

DEBUG_FRAME_PATH = Path(__file__).resolve().parent / "last_eye_view.jpg"
log = logging.getLogger("luna.vrchat.vision")


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


gdi32.GetDIBits.argtypes = [
    wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
    ctypes.c_void_p, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int


def find_vrchat_windows() -> list[tuple[int, tuple[int, int, int, int], int]]:
    """
    Returns all visible non-minimized VRChat windows as [(hwnd, (l, t, r, b), area), ...],
    sorted from smallest area to largest. Use find_luna_window() to pick Luna's.
    """
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def enum_cb(hwnd, _lparam):
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if title.lower() == "vrchat":
            rc = RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
                w = max(0, rc.right - rc.left)
                h = max(0, rc.bottom - rc.top)
                if w > 200 and h > 200:
                    found.append((int(hwnd), (rc.left, rc.top, rc.right, rc.bottom), w * h))
        return True

    user32.EnumWindows(enum_cb, 0)
    found.sort(key=lambda item: item[2])
    return found


user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
_PID_IS_LUNA: dict[int, bool] = {}


def _is_luna_window(hwnd: int) -> bool | None:
    """True if the window is Luna's VRChat (--profile=1), False if it's another profile (yours),
    None if the process command line can't be read. Known answers are cached per PID."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    p = int(pid.value)
    if p not in _PID_IS_LUNA:
        try:
            import psutil
            cmd = " ".join(psutil.Process(p).cmdline()).lower()
            if not cmd:
                return None  # unreadable: don't cache
            _PID_IS_LUNA[p] = "--profile=1" in cmd
        except Exception:
            return None  # unknown (e.g. access denied): don't cache
    return _PID_IS_LUNA[p]


def pick_luna_window(wins: list, is_luna) -> tuple | None:
    """
    Luna's window from VRChat windows sorted smallest first. `is_luna(hwnd)` -> True / False / None.
    Never a window known to be another profile (your own VRChat): with Luna's closed, she sees nothing
    rather than your screen. Unknown windows are only guessed (smallest) when 2+ VRChat windows exist.
    """
    unknown = []
    for win in wins:
        who = is_luna(win[0])
        if who:
            return win
        if who is None:
            unknown.append(win)
    return unknown[0] if unknown and len(wins) >= 2 else None


def find_luna_window():
    """Luna's VRChat window (the --profile=1 process), or None if it isn't open."""
    return pick_luna_window(find_vrchat_windows(), _is_luna_window)


def _capture_hwnd_printwindow(hwnd: int, width: int, height: int) -> Image.Image | None:
    """Captures a window via Win32 PrintWindow even if another window overlaps it."""
    hwnd_dc = user32.GetWindowDC(hwnd)
    if not hwnd_dc:
        return None
    mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
    bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, width, height)
    old = gdi32.SelectObject(mem_dc, bmp)
    try:
        ok = user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT)
        if not ok:
            return None
        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB
        buf = ctypes.create_string_buffer(width * height * 4)
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0)
        if lines != height:
            return None
        arr = np.frombuffer(buf, dtype=np.uint8).reshape((height, width, 4))
        rgb = arr[:, :, [2, 1, 0]]  # BGRA -> RGB
        if float(rgb.std()) < 4.0:
            return None
        return Image.fromarray(rgb, "RGB")
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, hwnd_dc)


_NO_WINDOW_WARN_S = 60.0
_last_no_window_warn = 0.0


def _warn_no_luna_window():
    """Once a minute at most: her eyes are off because her VRChat (--profile=1) isn't open."""
    global _last_no_window_warn
    now = time.time()
    if now - _last_no_window_warn >= _NO_WINDOW_WARN_S:
        _last_no_window_warn = now
        print("[eyes] Luna's VRChat window (--profile=1) isn't open: her eyes are off until it is "
              "(start_vrchat.bat opens it)")


def capture_luna_vrchat_frame(max_w: int = 384, max_h: int = 216, save_debug: bool = True) -> Image.Image | None:
    """
    Captures Luna's VRChat window (identified by its --profile=1 process, else the smaller window),
    saves a debug copy to `platforms/vrchat/last_eye_view.jpg`, and returns a resized PIL Image
    (default 384x216 for low-token Vision LLM calls, or full window size for crisp OCR).
    """
    win = find_luna_window()
    if win is None:
        # Do NOT fall back to full-desktop grab (which captures VS Code / black terminal!)
        _warn_no_luna_window()
        return None

    hwnd, (l, t, r, b), _ = win
    w, h = r - l, b - t
    img = None
    try:
        img = _capture_hwnd_printwindow(hwnd, w, h)
    except Exception:
        img = None
    if img is None:
        try:
            img = ImageGrab.grab(bbox=(l, t, r, b))
        except Exception:
            return None

    resized = img.resize((max_w, max_h), Image.Resampling.BILINEAR)
    if save_debug:
        try:
            resized.save(DEBUG_FRAME_PATH, format="JPEG", quality=78)
        except Exception:
            pass
    return resized


def is_facing_blank_wall(img: Image.Image) -> bool:
    """Fast OpenCV heuristic (<2 ms): checks if the center of Luna's view is a flat wall."""
    arr = np.asarray(img)
    h, w, _ = arr.shape
    crop = arr[int(h * 0.2):int(h * 0.8), int(w * 0.25):int(w * 0.75)]
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(gray, 50, 150)
    edge_ratio = float(np.count_nonzero(edges)) / float(edges.size)
    std_val = float(gray.std())
    return edge_ratio < 0.008 and std_val < 18.0


_YOLO_MODEL = None
_YOLO_LOCK = threading.Lock()
_YOLO_WEIGHTS = Path(__file__).resolve().parents[2] / "yolov8n.pt"


def _get_yolo():
    """Lazy-loads and warms up YOLOv8-nano once so per-frame tracking runs in ~32 ms."""
    global _YOLO_MODEL
    if _YOLO_MODEL is not None:
        return _YOLO_MODEL
    with _YOLO_LOCK:
        if _YOLO_MODEL is None:
            from ultralytics import YOLO
            model = YOLO(str(_YOLO_WEIGHTS))
            model.predict(
                np.zeros((216, 384, 3), dtype=np.uint8),
                classes=[0, 15, 16, 77],
                conf=0.18,
                imgsz=384,
                verbose=False,
            )
            _YOLO_MODEL = model
    return _YOLO_MODEL


def detect_avatars_yolo(img: Image.Image) -> list[tuple[float, float, float, float, float]]:
    """
    Runs local YOLOv8-nano avatar detection on `img` (~32 ms at 384px, 0 API tokens).
    Includes COCO classes [0, 15, 16, 77] (person + stylized kemono/chibi avatars) at conf>=0.18,
    and filters out Luna's own 3rd-person head/shoulders at the bottom-center of the frame.
    Returns bounding boxes [(x1, y1, x2, y2, conf), ...] sorted largest/closest first.
    """
    model = _get_yolo()
    w, h = img.size
    results = model.predict(
        np.asarray(img),
        classes=[0, 15, 16, 77],
        conf=0.12,
        imgsz=480,
        verbose=False,
    )
    boxes: list[tuple[float, float, float, float, float]] = []
    for res in results:
        if res.boxes is None:
            continue
        for box in res.boxes:
            x1, y1, x2, y2 = (float(v) for v in box.xyxy[0].tolist())
            bw, bh = x2 - x1, y2 - y1
            cx = (x1 + x2) / 2.0
            # Filter out Luna's own 3rd-person local avatar head/shoulders in bottom-center
            if y1 > h * 0.50 and y2 > h * 0.92 and (w * 0.33 < cx < w * 0.67) and (bw >= bh * 0.80):
                continue
            conf = float(box.conf[0].item()) if box.conf is not None else 0.5
            boxes.append((x1, y1, x2, y2, conf))
    boxes.sort(key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True)
    return boxes


def _detect_vrchat_nametag_2d(img: Image.Image) -> tuple[bool, float, float, float]:
    """
    Fallback player detector when YOLOv8 misses dark-clothed anime avatars:
    spots VRChat's glowing golden/blue/green/white floating nametag pill in the upper
    65% of the frame and returns (found, offset_x, offset_y, est_height_ratio).
    """
    try:
        arr = np.asarray(img)
        h, w, _ = arr.shape
        roi_top = int(h * 0.08)
        roi = arr[roi_top:int(h * 0.65), :, :]
        hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
        # VRChat friend nametags glow bright yellow/gold, cyan/blue, or green on dark translucent pill
        mask_gold = cv2.inRange(hsv, np.array([15, 110, 150]), np.array([38, 255, 255]))
        mask_cyan = cv2.inRange(hsv, np.array([85, 100, 150]), np.array([125, 255, 255]))
        mask = cv2.bitwise_or(mask_gold, mask_cyan)
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 3))
        closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        best = None
        best_area = 0.0
        for cnt in contours:
            x, y, bw, bh = cv2.boundingRect(cnt)
            if bw < 28 or bh < 8 or bh > h * 0.16:
                continue
            aspect = bw / float(max(1, bh))
            if aspect < 2.0 or aspect > 12.0:
                continue
            area = float(bw * bh)
            if area > best_area:
                best_area = area
                best = (x, y, bw, bh)
        if best is not None:
            x, y, bw, bh = best
            cx = x + bw / 2.0
            # Avatar's face is right below the floating nametag pill
            cy = roi_top + y + bh + bh * 1.4
            offset_x = (cx - (w / 2.0)) / (w / 2.0)
            offset_y = (cy - (h / 2.0)) / (h / 2.0)
            est_h = min(0.85, max(0.25, (bw / float(w)) * 2.4))
            return (
                True,
                float(max(-1.0, min(1.0, offset_x))),
                float(max(-1.0, min(1.0, offset_y))),
                float(est_h),
            )
    except Exception:
        pass
    return (False, 0.0, 0.0, 0.0)


def _detect_vrchat_nametag_offset(img: Image.Image) -> tuple[bool, float, float]:
    """Backward-compatible wrapper returning (found, offset_x, est_height_ratio)."""
    found, ox, _, est_h = _detect_vrchat_nametag_2d(img)
    return (found, ox, est_h)


def box_offsets(box, w: float, h: float) -> tuple[float, float, float]:
    """(offset_x, offset_y, height_ratio) for a person box: aims at the face (upper ~22% of the box)."""
    x1, y1, x2, y2 = box[:4]
    ox = ((x1 + x2) / 2.0 - w / 2.0) / (w / 2.0)
    oy = (y1 + (y2 - y1) * 0.22 - h / 2.0) / (h / 2.0)
    return (float(max(-1.0, min(1.0, ox))), float(max(-1.0, min(1.0, oy))),
            float(max(0.0, min(1.0, (y2 - y1) / float(h)))))


def detect_nametag_2d(img: Image.Image) -> tuple[bool, float, float, float]:
    """Public name for the glowing-nametag fallback (dark / stylized avatars YOLO misses)."""
    return _detect_vrchat_nametag_2d(img)


def track_target_person_2d(img: Image.Image, prefer_x: float | None = None) -> tuple[bool, float, float, float]:
    """
    Finds the closest avatar/person in Luna's VRChat camera view using YOLOv8-nano,
    with a VRChat glowing nametag pill fallback for dark/stylized anime avatars.
    Returns (found, offset_x, offset_y, height_ratio):
        found:        True only when an actual character/person is visible (never walls/posters!)
        offset_x:     [-1.0 left .. 0.0 center .. +1.0 right]
        offset_y:     [-1.0 top (look up) .. 0.0 eye-level .. +1.0 bottom (look down)]
        height_ratio: fraction of frame height [0.0 .. 1.0] occupied by the avatar
    """
    try:
        boxes = detect_avatars_yolo(img)
    except Exception:
        boxes = []
    if not boxes:
        return _detect_vrchat_nametag_2d(img)

    w, h = img.size
    x1, y1, x2, y2, _ = boxes[0]
    if prefer_x is not None and len(boxes) > 1:
        # Keep looking at the person she was already tracking (not whoever is biggest this frame),
        # unless they're now much smaller than the closest avatar
        big = (x2 - x1) * (y2 - y1)
        near = [b for b in boxes if (b[2] - b[0]) * (b[3] - b[1]) >= 0.35 * big]
        x1, y1, x2, y2, _ = min(near, key=lambda b: abs(((b[0] + b[2]) / 2.0 - w / 2.0) / (w / 2.0) - prefer_x))
    cx = (x1 + x2) / 2.0
    # Aim at the upper ~22% of the avatar bounding box (face / eyes, not chest/legs!)
    cy = y1 + (y2 - y1) * 0.22
    offset_x = (cx - (w / 2.0)) / (w / 2.0)
    offset_y = (cy - (h / 2.0)) / (h / 2.0)
    height_ratio = (y2 - y1) / float(h)
    return (
        True,
        float(max(-1.0, min(1.0, offset_x))),
        float(max(-1.0, min(1.0, offset_y))),
        float(max(0.0, min(1.0, height_ratio))),
    )


def track_target_person(img: Image.Image) -> tuple[bool, float, float]:
    """Backward-compatible 3-tuple wrapper around `track_target_person_2d`."""
    found, ox, _, hr = track_target_person_2d(img)
    return (found, ox, hr)


def find_target_horizontal_offset(img: Image.Image) -> float:
    """Backward-compatible wrapper around `track_target_person`."""
    found, offset, _ = track_target_person(img)
    return offset if found else 0.0


def vision_change_skip_enabled() -> bool:
    """VRCHAT_VISION_CHANGE_SKIP=true (default): background looks skip the cloud when nothing changed."""
    return os.getenv("VRCHAT_VISION_CHANGE_SKIP", "true").lower() not in ("false", "0", "no")


def frame_signature(img: Image.Image) -> np.ndarray:
    """Tiny 32x18 grayscale copy of a frame (0..1): enough to tell 'same view' from 'something changed'."""
    small = img.convert("L").resize((32, 18), Image.Resampling.BILINEAR)
    return np.asarray(small, dtype=np.float32) / 255.0


class SceneChangeGate:
    """
    Decides whether a background look is worth a cloud vision call.

    The scene counts as changed when at least `threshold` of the 32x18 cells moved by more than
    CELL_DELTA in brightness (someone walked in, she turned, the world changed). Every `max_age_s`
    she looks again anyway, so a slow change is never missed for long.

    VRCHAT_VISION_DIFF         fraction of cells that must change (default 0.10)
    VRCHAT_VISION_MAX_SKIP_S   longest she goes without a real look (default 180)
    """
    CELL_DELTA = 0.10

    def __init__(self, threshold: float | None = None, max_age_s: float | None = None):
        self.threshold = float(threshold if threshold is not None else os.getenv("VRCHAT_VISION_DIFF", "0.10") or 0.10)
        self.max_age_s = float(max_age_s if max_age_s is not None
                               else os.getenv("VRCHAT_VISION_MAX_SKIP_S", "180") or 180)
        self._sig: np.ndarray | None = None
        self._ts = 0.0

    def change(self, sig: np.ndarray) -> float:
        """Fraction of cells that changed since the last real look (1.0 if there was none)."""
        if self._sig is None or self._sig.shape != sig.shape:
            return 1.0
        return float(np.mean(np.abs(sig - self._sig) > self.CELL_DELTA))

    def worth_a_look(self, sig: np.ndarray, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if now - self._ts >= self.max_age_s:
            return True
        return self.change(sig) >= self.threshold

    def mark(self, sig: np.ndarray, now: float | None = None):
        self._sig = sig
        self._ts = time.time() if now is None else now


def _parse_vision_json(raw: str) -> dict:
    """Extracts `{"scene": ..., "steer": ...}` even if wrapped in markdown or <think> tags."""
    cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL).strip()
    m = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if m:
        try:
            data = json.loads(m.group(0))
            return {
                "scene": str(data.get("scene", "")).strip(),
                "steer": str(data.get("steer", "look_around")).strip(),
                "source": "cloud",
            }
        except Exception:
            pass
    return {"scene": cleaned[:200], "steer": "look_around", "source": "cloud"}


class VRChatVision:
    """
    Gives Luna real-time visual perception of her VRChat window.
    Uses Gemini (GEMINI_VISION_MODEL, default gemini-flash-lite-latest) with Groq qwen3.8-27b as fallback,
    with an automatic <20 ms zero-token local YOLOv8-nano fallback so she always
    tracks real characters without locking onto walls or burning cloud tokens.
    """

    def __init__(self):
        self.gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
        # Which cloud model describes the scene: auto (Gemini if keyed, else Groq), gemini, groq, or local
        self.provider = os.getenv("VISION_PROVIDER", "auto").strip().lower()
        if self.provider == "groq":
            self.gemini_key = ""          # keep Gemini's free quota for other uses
        elif self.provider == "local":
            self.gemini_key = ""
        self.gemini_model = (os.getenv("GEMINI_VISION_MODEL", "") or "gemini-flash-lite-latest").strip()
        self.api_key = os.getenv("GROQ_API_KEY", "").strip()
        self.model = os.getenv("VISION_MODEL", "qwen/qwen3.8-27b").strip()
        self.last_scene: str = ""
        self.last_steer: str = "wander_step"
        self.last_seen_ts: float = 0.0
        self._cloud_cooldown_until: float = 0.0
        # Background looks skip the cloud while the view hasn't changed (on-demand questions never do)
        self.change_gate = SceneChangeGate() if vision_change_skip_enabled() else None
        self.last_source: str = "local"
        self.cloud_calls = 0
        self.cloud_skipped = 0
        self._hog = cv2.HOGDescriptor()
        self._hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    @staticmethod
    def _describe_palette(arr: np.ndarray) -> str:
        mean_rgb = arr.mean(axis=(0, 1))
        r, g, b = float(mean_rgb[0]), float(mean_rgb[1]), float(mean_rgb[2])
        brightness = (r + g + b) / 3.0
        light_desc = "bright" if brightness > 150 else ("dim, moody" if brightness < 65 else "cozy")
        if b > r + 22 and b > g + 15:
            tone = "blue-lit"
        elif r > b + 25 and r > g + 15:
            tone = "warm red/amber-toned"
        elif g > r + 20 and g > b + 20:
            tone = "green-tinted"
        elif abs(r - b) < 18 and r > 110 and b > 110 and g < r - 15:
            tone = "neon purple/pink"
        else:
            tone = "neutral-toned"
        return f"{light_desc} {tone}"

    def _analyze_local_opencv(self, img: Image.Image) -> dict:
        res = self._analyze_local_opencv_raw(img)
        res["source"] = "local"  # rough heuristic guess, not a real description
        return res

    def _analyze_local_opencv_raw(self, img: Image.Image) -> dict:
        """
        Instant (~15 ms, 0 API tokens) YOLOv8-nano character detector + OpenCV room analyzer.
        Detects real avatars, counts them, gauges distance, and chooses non-twitchy steering.
        """
        arr = np.asarray(img)
        h, w, _ = arr.shape
        gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        palette = self._describe_palette(arr)

        if is_facing_blank_wall(img):
            edges = cv2.Canny(gray, 50, 150)
            left_e = np.count_nonzero(edges[:, : w // 2])
            right_e = np.count_nonzero(edges[:, w // 2 :])
            steer = "turn_left" if left_e > right_e else "turn_right"
            return {"scene": f"Close to a flat wall in a {palette} room; turning toward open space.", "steer": steer}

        # 1. Prefer YOLOv8-nano real humanoid detection (only fall back to HOG if ultralytics import fails)
        yolo_boxes = None
        try:
            yolo_boxes = detect_avatars_yolo(img)
        except Exception:
            yolo_boxes = None

        if yolo_boxes is not None:
            if yolo_boxes:
                x1, y1, x2, y2, _ = yolo_boxes[0]
                cx = ((x1 + x2) / 2.0 - (w / 2.0)) / (w / 2.0)
                height_ratio = (y2 - y1) / float(h)
                count = len(yolo_boxes)
                who = "1 avatar" if count == 1 else f"{count} avatars"

                if cx < -0.20:
                    pos, steer = "on the left side of my view", "turn_left"
                elif cx > 0.20:
                    pos, steer = "on the right side of my view", "turn_right"
                elif height_ratio < 0.25:
                    pos, steer = "ahead across the room", "curious_approach"
                elif height_ratio > 0.78:
                    pos, steer = "right up close in front of me", "step_back"
                else:
                    pos, steer = "right in front of me at conversational distance", "stay"

                return {"scene": f"I see {who}, closest is {pos} in this {palette} room.", "steer": steer}
        else:
            rects, _ = self._hog.detectMultiScale(gray, winStride=(8, 8), padding=(16, 16), scale=1.08)
            if len(rects) > 0:
                x, y, bw, bh = max(rects, key=lambda rect: rect[2] * rect[3])
                cx = (x + bw / 2.0) / float(w)
                size_ratio = (bw * bh) / float(w * h)
                if cx < 0.36:
                    return {"scene": f"I see an avatar on the left side of my view in this {palette} space.", "steer": "turn_left"}
                if cx > 0.64:
                    return {"scene": f"I see an avatar on the right side of my view in this {palette} space.", "steer": "turn_right"}
                if size_ratio > 0.22:
                    return {"scene": f"An avatar is standing right in front of me up close in this {palette} room.", "steer": "stay"}
                return {"scene": f"I see an avatar ahead in the center of this {palette} room.", "steer": "curious_approach"}

        # 2. Open room context when no avatar is visible in frame
        edges = cv2.Canny(gray[int(h * 0.15) : int(h * 0.85), :], 45, 140)
        third = w // 3
        e_left = int(np.count_nonzero(edges[:, :third]))
        e_mid = int(np.count_nonzero(edges[:, third : 2 * third]))
        e_right = int(np.count_nonzero(edges[:, 2 * third :]))

        if e_mid >= e_left and e_mid >= e_right and e_mid > 350:
            return {"scene": f"Looking across an open {palette} VRChat room with details straight ahead.", "steer": "wander_step"}
        if e_left > e_right * 1.35:
            return {"scene": f"Open {palette} room with more detail to my left.", "steer": "turn_left"}
        if e_right > e_left * 1.35:
            return {"scene": f"Open {palette} room with more detail to my right.", "steer": "turn_right"}
        return {"scene": f"Standing in a {palette} VRChat area with open space around me.", "steer": "wander_step"}

    @staticmethod
    def _encode_jpeg_b64(img: Image.Image, quality: int = 72) -> str:
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality)
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @staticmethod
    def _build_vision_prompt(question: str | None) -> str:
        if question:
            return (
                f"You are Luna's eyes inside VRChat (first-person view). The user asked: \"{question}\"\n"
                "Describe specifically what you see in this VRChat screenshot (any player avatars, their hair/clothes/colors, "
                "nametags, mirrors, signs, furniture, lighting, or walls), and pick a movement from: "
                "[turn_left, turn_right, curious_approach, step_back, wander_step, look_around, stay].\n"
                "Return ONLY valid JSON: {\"scene\": \"...\", \"steer\": \"...\"}"
            )
        return (
            "You are Luna's eyes inside VRChat (first-person game view). "
            "1) In 1 specific sentence, describe what is visible in front of you (any avatars and where they are on screen: left/center/right/close + what they look like, or the room/mirror/wall ahead). "
            "2) Pick ONE movement from [turn_left, turn_right, curious_approach, step_back, wander_step, look_around, stay]: "
            "- If facing a close wall, corner, or obstacle -> turn_left or turn_right\n"
            "- If an avatar/person is on the left side of the screen -> turn_left\n"
            "- If an avatar/person is on the right side of the screen -> turn_right\n"
            "- If an avatar/person is near the center at medium distance -> curious_approach\n"
            "- If an avatar/person is already centered close in front of you -> stay\n"
            "- If open room with no one visible -> wander_step or look_around\n"
            "Return ONLY valid JSON: {\"scene\": \"...\", \"steer\": \"...\"}"
        )

    def _call_gemini_vision_sync(self, b64: str, prompt: str) -> dict:
        # Key in a header, never in the URL: URLs end up in httpx's INFO log and in error messages
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.gemini_model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/jpeg", "data": b64}}]}],
            "generationConfig": {"temperature": 0.25, "maxOutputTokens": 180},
        }
        r = httpx.post(url, json=payload, headers={"x-goog-api-key": self.gemini_key}, timeout=8.0)
        r.raise_for_status()
        data = r.json()
        raw = data["candidates"][0]["content"]["parts"][0]["text"]
        return _parse_vision_json(raw)

    def _redact(self, text: str) -> str:
        for secret in (self.gemini_key, self.api_key):
            if secret:
                text = text.replace(secret, "<key>")
        return re.sub(r"([?&]key=)[^&\s']+", r"\1<key>", text)

    def _call_vision_sync(self, img: Image.Image, question: str | None = None) -> dict:
        b64 = self._encode_jpeg_b64(img)
        prompt = self._build_vision_prompt(question)

        # Prefer Gemini when GEMINI_API_KEY is configured (free looks/day); on failure, Groq vision below
        if self.gemini_key:
            try:
                return self._call_gemini_vision_sync(b64, prompt)
            except Exception as e:
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status in (400, 401, 403, 404):
                    # Model retired / key refused: it won't fix itself mid-session, stop paying the round trip
                    print(f"[vision] Gemini '{self.gemini_model}' unusable (HTTP {status}); using "
                          f"{'Groq vision' if self.api_key else 'local eyes'} for this session. "
                          f"Set GEMINI_VISION_MODEL in .env (e.g. gemini-flash-lite-latest).")
                    self.gemini_key = ""
                elif status == 429:
                    raise  # quota: look() puts the cloud on cooldown
                else:
                    print(f"[vision] Gemini failed ({self._redact(str(e))[:120]}); trying Groq vision")
                if not self.api_key or self.provider == "gemini":
                    raise

        if not self.api_key or self.provider in ("local", "gemini"):
            # local: never call a cloud model; gemini chosen but no key: don't silently use Groq
            return self._analyze_local_opencv(img)

        from groq import Groq
        client = Groq(api_key=self.api_key)

        # IMPORTANT: reasoning_effort='none' prevents qwen3.8-27b from exhausting max_tokens inside <think> tags!
        resp = None
        for attempt in range(2):
            try:
                resp = client.chat.completions.create(
                    model=self.model,
                    max_tokens=160,
                    temperature=0.25,
                    reasoning_effort="none",
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                            ],
                        }
                    ],
                )
                break
            except Exception as e:
                if attempt == 0 and ("429" in str(e) or "rate_limit" in str(e)):
                    time.sleep(1.3)
                    continue
                raise
        raw = (resp.choices[0].message.content or "").strip()
        return _parse_vision_json(raw)

    async def look(self, question: str | None = None, background: bool = False) -> dict:
        """
        Captures Luna's VRChat window and analyzes what she sees.
        Uses fast local YOLOv8-nano (<20 ms, 0 tokens) immediately if cloud vision is on cooldown.
        background=True (idle refresh, not someone asking): reuses the last description instead of a
        cloud call when the view hasn't changed (SceneChangeGate). The result then has "cached": True.
        """
        img = await asyncio.to_thread(capture_luna_vrchat_frame)
        if img is None:
            return {"scene": "", "steer": "look_around", "wall": False, "source": "none"}

        wall = await asyncio.to_thread(is_facing_blank_wall, img)
        cloud_ready = time.time() >= self._cloud_cooldown_until
        sig = None
        if self.change_gate is not None and cloud_ready:
            sig = frame_signature(img)
            if background and question is None and self.last_scene and not self.change_gate.worth_a_look(sig):
                self.cloud_skipped += 1
                if self.cloud_skipped % 20 == 0:
                    log.info("vision: %d cloud looks, %d skipped (view unchanged)", self.cloud_calls, self.cloud_skipped)
                steer = "turn_right" if wall and self.last_steer in ("wander_step", "curious_approach", "walk_forward") \
                    else self.last_steer
                return {"scene": self.last_scene, "steer": steer, "wall": wall,
                        "source": self.last_source, "cached": True}

        if not cloud_ready:
            res = await asyncio.to_thread(self._analyze_local_opencv, img)
        else:
            try:
                self.cloud_calls += 1
                res = await asyncio.to_thread(self._call_vision_sync, img, question)
                if sig is not None and res.get("source") == "cloud" and res.get("scene"):
                    self.change_gate.mark(sig)  # only a real description counts as "looked at this view"
            except Exception as e:
                err_s = str(e)
                if "429" in err_s or "rate_limit" in err_s or "RESOURCE_EXHAUSTED" in err_s:
                    cooldown = 900.0 if ("TPD" in err_s or "tokens per day" in err_s) else 35.0
                    self._cloud_cooldown_until = time.time() + cooldown
                    print("[eyes] Cloud vision quota reached — switched to Local YOLOv8 Eyes (0ms lag)!")
                else:
                    print(f"[vision] {self._redact(str(e))[:200]}")
                res = await asyncio.to_thread(self._analyze_local_opencv, img)

        steer = res.get("steer", "look_around")
        if wall and steer in ("wander_step", "curious_approach", "walk_forward"):
            steer = "turn_right"
        if steer not in ("turn_left", "turn_right", "curious_approach", "step_back", "wander_step", "look_around", "stay", "happy_hop"):
            steer = "look_around"

        scene = res.get("scene", "")
        if scene:
            self.last_scene = scene
            self.last_steer = steer
            self.last_seen_ts = time.time()
            self.last_source = res.get("source", "local")
        return {"scene": scene, "steer": steer, "wall": wall, "source": res.get("source", "local")}


_OCR_ENGINE = None
_OCR_LOCK = threading.Lock()

_UI_NOISE_TEXTS = {
    "visitor", "new user", "user", "known user", "trusted user", "nuisance",
    "friends", "friend", "vrchat", "menu", "mute", "unmute", "fps", "ping",
    "...", "..", ".", "afk", "loading", "offline", "online",
}
_SHORT_VALID_CHAT = {"hi", "hey", "yo", "sup", "bye", "yes", "no", "ok", "okay", "lol", "lmao", "wut", "why", "who", "how"}


def _get_ocr():
    """Lazy-loads local RapidOCR (ONNXRuntime CPU, 0 VRAM, 0 API tokens)."""
    global _OCR_ENGINE
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    with _OCR_LOCK:
        if _OCR_ENGINE is None:
            from rapidocr_onnxruntime import RapidOCR
            _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


_ocr_log = logging.getLogger("luna.vrchat.ocr")


def _name_key(text: str) -> str:
    # Same comparison as the world state (handles look-alikes such as "kairuǃ" vs "kairu!")
    from platforms.vrchat.world_watcher import _name_key as world_name_key
    return world_name_key(text)


def _match_player_name(text: str, known_names: dict[str, str]) -> str | None:
    """Returns the real player name if OCR'd `text` looks like one of the known nametags."""
    key = _name_key(text)
    if len(key) < 3 or not known_names:
        return None
    if key in known_names:
        return known_names[key]
    import difflib
    best = difflib.get_close_matches(key, list(known_names), n=1, cutoff=0.8)
    if best:
        return known_names[best[0]]
    for k, real in known_names.items():  # OCR often clips a long nametag
        if len(key) >= 4 and (key in k or k in key):
            return real
    return None


def parse_chatbox_ocr(result, gray: np.ndarray, frame_h: int, frame_w: int,
                      known_names: list[str] | None = None, tags_out: list | None = None) -> list[dict]:
    """
    Turns raw RapidOCR results into chatbox bubbles:
      [{"text", "conf" (lowest line confidence), "box": (x1, y1, x2, y2), "author": name or None}, ...]
    Pixel thresholds are tuned at 480p and scaled with the frame height.
    If `tags_out` is a list, every recognised player nametag is appended to it as
    (name, offset_x [-1 left .. +1 right], top_y_px), so callers know where each player is.
    """
    scale = max(0.5, frame_h / 480.0)
    names = {_name_key(n): n for n in (known_names or []) if _name_key(n)}
    lines: list[dict] = []
    name_tags: list[tuple[str, float, float, float]] = []  # (name, center_x, top_y, width)
    other_lines: list[tuple[float, float]] = []            # (center_x, top_y) of non-bubble text
    for item in result or []:
        box, text, conf = item[0], str(item[1]).strip(), float(item[2])
        if not text:
            continue
        xs = [int(pt[0]) for pt in box]
        ys = [int(pt[1]) for pt in box]
        player = _match_player_name(text, names)
        if player and conf >= 0.5:
            name_tags.append((player, (min(xs) + max(xs)) / 2.0, float(min(ys)), float(max(xs) - min(xs))))
            continue  # a nametag is never chat text
        if conf < 0.62:
            _ocr_log.debug("rejected (low conf %.2f): %r", conf, text)
            other_lines.append(((min(xs) + max(xs)) / 2.0, float(min(ys))))
            continue
        low = re.sub(r"\s+", " ", text).strip().lower()
        if low in _UI_NOISE_TEXTS or set(low) <= {".", " ", "-", "_"}:
            continue
        pad = int(6 * scale)
        x1, x2 = max(0, min(xs) - pad), min(frame_w, max(xs) + pad)
        y1, y2 = max(0, min(ys) - pad), min(gray.shape[0], max(ys) + pad)
        if x2 <= x1 or y2 <= y1:
            continue
        patch = gray[y1:y2, x1:x2]
        # VRChat chatbox signature: bright white text (p95 > 185) on dark translucent bubble (p25 < 105)
        p95, p25 = float(np.percentile(patch, 95)), float(np.percentile(patch, 25))
        if p95 < 185.0 or p25 > 105.0:
            _ocr_log.debug("rejected (not bubble-coloured p95=%.0f p25=%.0f): %r", p95, p25, text)
            other_lines.append(((min(xs) + max(xs)) / 2.0, float(min(ys))))  # e.g. an unknown nametag pill
            continue
        lines.append({"y": float(min(ys)), "x": float(min(xs)), "text": text, "conf": conf,
                      "box": [min(xs), min(ys), max(xs), max(ys)]})

    if tags_out is not None:
        half_w = max(1.0, frame_w / 2.0)
        tags_out.extend((name, float(max(-1.0, min(1.0, (ncx - half_w) / half_w))), ny)
                        for name, ncx, ny, _nw in name_tags)
    if not lines:
        return []

    # Merge vertically adjacent lines belonging to the same multi-line chatbox bubble
    lines.sort(key=lambda it: (it["y"], it["x"]))
    groups: list[list[dict]] = [[lines[0]]]
    for ln in lines[1:]:
        last = groups[-1][-1]
        if abs(ln["y"] - last["y"]) <= 28.0 * scale and abs(ln["x"] - groups[-1][0]["x"]) <= 90.0 * scale:
            groups[-1].append(ln)
        else:
            groups.append([ln])

    bubbles: list[dict] = []
    for g in groups:
        text = re.sub(r"\s+", " ", " ".join(ln["text"] for ln in g)).strip()
        low = text.lower()
        if low in _UI_NOISE_TEXTS or (len(text) < 4 and low not in _SHORT_VALID_CHAT):
            continue
        bx1 = min(ln["box"][0] for ln in g)
        by1 = min(ln["box"][1] for ln in g)
        bx2 = max(ln["box"][2] for ln in g)
        by2 = max(ln["box"][3] for ln in g)
        # The writer's nametag floats just BELOW their chatbox bubble, roughly centred under it
        author = None
        best_dy = 1e9
        cx = (bx1 + bx2) / 2.0
        reach_x = (bx2 - bx1) * 0.75 + 20 * scale

        def _below(ncx: float, ny: float) -> float | None:
            dy = ny - by2
            return dy if (-4 * scale <= dy <= 140.0 * scale and abs(ncx - cx) <= reach_x) else None

        for name, ncx, ny, nw in name_tags:
            dy = ny - by2
            if -4 * scale <= dy <= 140.0 * scale and abs(ncx - cx) <= max(bx2 - bx1, nw) * 0.75 + 20 * scale:
                if dy < best_dy:
                    author, best_dy = name, dy
        # Some non-bubble text right under it (an unknown player's nametag) = it's floating over a player
        tag_below = author is not None or any(_below(ox, oy) is not None for ox, oy in other_lines)
        bubbles.append({"text": text, "conf": min(ln["conf"] for ln in g),
                        "box": (bx1, by1, bx2, by2), "author": author, "tag_below": tag_below})
    return bubbles


def bubble_over_avatar(box: tuple, avatar_boxes: list[tuple]) -> bool:
    """True if a chat bubble box sits above (roughly over the head of) one of the detected avatars."""
    bx1, by1, bx2, by2 = box[:4]
    cx = (bx1 + bx2) / 2.0
    for ax1, ay1, ax2, ay2, *_ in avatar_boxes:
        aw, ah = ax2 - ax1, ay2 - ay1
        if ax1 - 0.6 * aw <= cx <= ax2 + 0.6 * aw and ay1 - 1.3 * ah <= by2 <= ay1 + 0.35 * ah:
            return True
    return False


def read_chatbox_bubbles(img: Image.Image, known_names: list[str] | None = None,
                         tags_out: list | None = None) -> list[dict]:
    """
    Detects and reads VRChat floating chatbox bubbles (white text inside dark rounded rectangles)
    from a capture of Luna's VRChat window, and names the writer when their nametag is visible
    under the bubble. See parse_chatbox_ocr() for the returned dicts (and `tags_out`).
    """
    if img is None:
        return []
    arr = np.asarray(img)
    h, w, _ = arr.shape
    crop = arr[: int(h * 0.86), :, :]  # crop out the bottom HUD strip
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    try:
        result, _ = _get_ocr()(crop)
    except Exception:
        _ocr_log.debug("OCR failed", exc_info=True)
        return []
    return parse_chatbox_ocr(result, gray, h, w, known_names, tags_out)


# VRChat's own menus (Quick Menu, Launch Pad, world/instance pages, settings). When one is open in
# her window, every label in it looks like a "bubble"; none of it is someone talking.
MENU_BUBBLE_COUNT = 4  # real chatboxes almost never show 4+ separate bubbles in one frame
_MENU_TEXT_RE = re.compile(
    r"help\.vrchat\.com|don'?t\s*panic|things\s*not\s*working|sorted\s*by|create\s*new\s*instance|"
    r"who\s*can\s*join|instance\s*name|about\s*this\s*world|\binstances\b|friends\+|"
    r"\bquick\s*menu\b|\blaunch\s*pad\b",
    re.IGNORECASE,
)


def looks_like_vrchat_menu(texts: list[str]) -> bool:
    """True when the frame's text is VRChat UI (menu open), not chat bubbles."""
    texts = [t for t in texts if t and t.strip()]
    if len(texts) >= MENU_BUBBLE_COUNT:
        return True
    return any(_MENU_TEXT_RE.search(t) for t in texts)


def is_visual_question(text: str) -> bool:
    """Returns True if the user is asking Luna to look at or describe something visually."""
    low = text.lower()
    return bool(
        re.search(
            r"\b(what do you see|look at|can you see|see me|my avatar|what am i wearing|"
            r"how do i look|rate my avatar|what is in front|where am i|"
            r"look here|watch this|in the mirror|what color|describe|around you)\b",
            low,
        )
    )
