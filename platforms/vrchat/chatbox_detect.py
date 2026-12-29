"""
Is that text really a chat bubble? A small detector finds VRChat chat bubbles in Luna's view.

Her chat reading (vision.read_chatbox_bubbles) reads every piece of text in her window and then guesses which
pieces are somebody's chat bubble. Signs, menus and posters in a world can pass that guess. This module asks a
detector trained for exactly one thing, "where are the chat bubbles in this VRChat frame", and keeps only the
text that sits inside a bubble it found.

The model is "vrct-vox-chatbox-detector" by kein5 (Hugging Face, MIT licence; YOLOX-Tiny, base weights
Apache-2.0 by Megvii): one 20 MB ONNX file, not in git. Put it at
    data/models/chatbox/vrct_vox_chatbox_yolox_tiny.onnx        (or name another file in VRCHAT_CHATBOX_DETECT_MODEL)
It only finds the boxes; reading the text is still her own text reader. It was trained in one test world with
VRChat's default bubble look, so far-away bubbles or odd lighting can be missed: hence the print-only mode.

It runs only on frames where her reader found something that could be chat, so most frames cost nothing.

VRCHAT_CHATBOX_DETECT=false   (default) off: she reads chat exactly as before
VRCHAT_CHATBOX_DETECT=log     nothing changes, but her console says which text it would have dropped
VRCHAT_CHATBOX_DETECT=true    text outside every detected bubble is not chat
VRCHAT_CHATBOX_DETECT_DEVICE=gpu   run it on the graphics card (about 25 ms a frame instead of about 500 ms on the
                                   processor, for some video memory); default cpu
With the model file missing or failing she reads chat as before, and says so once.

The picture maths here is pure (tests/test_vrchat_chatbox_detect.py); only Detector touches the model.
"""
from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Callable

import numpy as np

log = logging.getLogger("luna.chatbox_detect")

MODEL = Path(__file__).resolve().parents[2] / "data" / "models" / "chatbox" / "vrct_vox_chatbox_yolox_tiny.onnx"
LONG_SIDE = 1280          # the size the model was trained at
PAD = 114.0               # grey padding, as in training
SCORE_MIN = 0.7           # the model author's own settings
NMS_IOU = 0.65
EDGE = 0.08               # text may reach this share of the bubble's size past its edge

Box = tuple[float, float, float, float, float]      # x1, y1, x2, y2, score (frame pixels)


def mode() -> str:
    """off | log | on, from VRCHAT_CHATBOX_DETECT (anything unknown is off)."""
    value = (os.getenv("VRCHAT_CHATBOX_DETECT") or "").strip().lower()
    if value == "log":
        return "log"
    return "on" if value in ("1", "true", "yes", "on") else "off"


def model_path() -> Path:
    return Path(os.getenv("VRCHAT_CHATBOX_DETECT_MODEL") or MODEL)


def letterbox(rgb: np.ndarray, long_side: int = LONG_SIDE) -> tuple[np.ndarray, float]:
    """A frame (H, W, 3 RGB, 0..255) as the model wants it: long side `long_side`, padded at the bottom and
    right with grey to a multiple of 32, blue-green-red, float 0..255, shape (1, 3, H, W). Also the scale used."""
    import cv2
    h, w = rgb.shape[:2]
    ratio = long_side / float(max(h, w))
    nh, nw = max(1, round(h * ratio)), max(1, round(w * ratio))
    resized = rgb if (nh, nw) == (h, w) else cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_LINEAR)
    ph, pw = -(-nh // 32) * 32, -(-nw // 32) * 32
    canvas = np.full((ph, pw, 3), PAD, dtype=np.float32)
    canvas[:nh, :nw, :] = resized[:, :, ::-1]
    return np.ascontiguousarray(canvas.transpose(2, 0, 1)[None]), ratio


def _iou(a, b) -> float:
    iw = min(a[2], b[2]) - max(a[0], b[0])
    ih = min(a[3], b[3]) - max(a[1], b[1])
    if iw <= 0 or ih <= 0:
        return 0.0
    inter = iw * ih
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def boxes_from(output: np.ndarray, ratio: float, score_min: float = SCORE_MIN, iou: float = NMS_IOU) -> list[Box]:
    """The model's answer ([1, n, 6] = centre x, centre y, width, height, objectness, class score, in the
    letterboxed picture) as chat bubble boxes in the frame's own pixels, surest first, one per bubble."""
    rows = np.asarray(output, dtype=np.float32).reshape(-1, 6)
    if rows.size == 0:
        return []
    scores = rows[:, 4] * rows[:, 5]
    rows, scores = rows[scores >= score_min], scores[scores >= score_min]
    found: list[Box] = []
    for i in np.argsort(-scores, kind="stable"):
        cx, cy, w, h = (float(v) / ratio for v in rows[i, :4])
        box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2, float(scores[i]))
        if all(_iou(box, kept) <= iou for kept in found):
            found.append(box)
    return found


def inside(text_box, bubbles: list[Box], edge: float = EDGE) -> bool:
    """True if the middle of a piece of text lies in one of the bubbles and the text is not much wider than it."""
    x1, y1, x2, y2 = (float(v) for v in text_box[:4])
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    for bx1, by1, bx2, by2, *_ in bubbles:
        mx, my = (bx2 - bx1) * edge, (by2 - by1) * edge
        if bx1 <= cx <= bx2 and by1 <= cy <= by2 and x1 >= bx1 - mx and x2 <= bx2 + mx and y1 >= by1 - my and y2 <= by2 + my:
            return True
    return False


class Detector:
    """The model, loaded the first time it is needed. find() gives the bubbles in a frame, or None when the
    model cannot be used (missing file, no ONNX runtime, a crash): the caller then reads chat as before."""

    def __init__(self, run: Callable[[np.ndarray], np.ndarray] | None = None, say: Callable[[str], None] = print):
        self._run = run                 # tests pass a stand-in for the network
        self._say = say
        self._dead = False
        self._lock = threading.Lock()

    def _load(self):
        path = model_path()
        if not path.is_file():
            raise FileNotFoundError(f"the model file is not there: {path}")
        import onnxruntime as ort
        providers = ["CPUExecutionProvider"]
        if (os.getenv("VRCHAT_CHATBOX_DETECT_DEVICE") or "cpu").strip().lower() in ("gpu", "cuda"):
            try:
                import torch  # noqa: F401  (its CUDA libraries come onto the DLL path with it)
            except Exception:
                pass
            providers.insert(0, "CUDAExecutionProvider")
        options = ort.SessionOptions()
        options.log_severity_level = 4
        options.intra_op_num_threads = 2        # leave the processor to VRChat and her voice
        session = ort.InferenceSession(str(path), sess_options=options, providers=providers)
        name = session.get_inputs()[0].name
        self._run = lambda tensor: session.run(None, {name: tensor})[0]

    def find(self, rgb: np.ndarray) -> list[Box] | None:
        with self._lock:
            if self._dead:
                return None
            try:
                if self._run is None:
                    self._load()
                tensor, ratio = letterbox(rgb)
                return boxes_from(self._run(tensor), ratio)
            except Exception as e:
                self._dead = True
                self._say(f"[chatbox] the chat bubble detector is not usable ({e}); reading chat as before")
                return None


_DETECTOR: Detector | None = None
_reported: set[str] = set()


def filter_bubbles(bubbles: list[dict], rgb: np.ndarray, detector=None, say: Callable[[str], None] = print) -> list[dict]:
    """What her reader took for chat bubbles (vision.parse_chatbox_ocr dicts with a "box"), minus the text that
    sits in no detected bubble. Off, no model, or nothing read: the list comes back unchanged."""
    global _DETECTOR
    how = mode()
    if how == "off" or not bubbles:
        return bubbles
    if detector is None:
        if _DETECTOR is None:
            _DETECTOR = Detector(say=say)
        detector = _DETECTOR
    try:
        found = detector.find(rgb)
    except Exception:
        log.debug("chat bubble detector failed", exc_info=True)
        found = None
    if found is None:
        return bubbles
    kept = [b for b in bubbles if inside(b["box"], found)]
    for b in bubbles:
        if b in kept or b["text"] in _reported:
            continue
        if len(_reported) > 300:
            _reported.clear()
        _reported.add(b["text"])
        verb = "would not count" if how == "log" else "not counted"
        say(f"[chatbox] {verb} as chat (in no chat bubble, {len(found)} bubble(s) seen): \"{b['text'][:60]}\"")
    return bubbles if how == "log" else kept
