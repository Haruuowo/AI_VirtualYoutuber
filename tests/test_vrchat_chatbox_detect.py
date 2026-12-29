"""The chat bubble detector (platforms/vrchat/chatbox_detect.py): text she reads only counts as chat when it
sits in a chat bubble the detector found. Off by default, a print-only mode, and with the model missing or
failing she reads chat exactly as before. No VRChat; the real model is only run on a blank frame, if it is there.
"""
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platforms.vrchat import chatbox_detect as cd  # noqa: E402

for key in ("VRCHAT_CHATBOX_DETECT", "VRCHAT_CHATBOX_DETECT_DEVICE", "VRCHAT_CHATBOX_DETECT_MODEL"):
    os.environ.pop(key, None)

# 1. The switch: off unless asked for
assert cd.mode() == "off"
for value, want in (("true", "on"), ("on", "on"), ("1", "on"), ("log", "log"), ("LOG", "log"),
                    ("false", "off"), ("", "off"), ("junk", "off")):
    os.environ["VRCHAT_CHATBOX_DETECT"] = value
    assert cd.mode() == want, (value, cd.mode())
os.environ.pop("VRCHAT_CHATBOX_DETECT")
print("switch OK")

# 2. The picture the model wants: long side 1280, grey padding to a multiple of 32, blue-green-red, 0..255
rgb = np.zeros((540, 960, 3), dtype=np.uint8)
rgb[:, :, 0] = 200                                           # a red picture
tensor, ratio = cd.letterbox(rgb)
assert tensor.shape == (1, 3, 736, 1280) and tensor.dtype == np.float32, tensor.shape
assert abs(ratio - 1280 / 960) < 1e-6
assert tensor[0, 2, 10, 10] == 200 and tensor[0, 0, 10, 10] == 0, "red is the last channel for this model"
assert tensor[0, :, 730, 10].tolist() == [114.0, 114.0, 114.0], "the padding is grey 114"
tall, r2 = cd.letterbox(np.zeros((1000, 500, 3), dtype=np.uint8))
assert tall.shape == (1, 3, 1280, 640) and abs(r2 - 1.28) < 1e-6
small, r3 = cd.letterbox(np.zeros((90, 1280, 3), dtype=np.uint8))
assert small.shape == (1, 3, 96, 1280) and r3 == 1.0
print("picture OK")

# 3. The model's answer: only sure boxes, one per bubble, in the frame's own pixels
out = np.zeros((1, 4, 6), dtype=np.float32)
out[0, 0] = [640, 200, 400, 100, 0.95, 0.95]                 # a bubble (score 0.90)
out[0, 1] = [650, 205, 400, 100, 0.90, 0.90]                 # the same bubble again, less sure
out[0, 2] = [200, 600, 100, 40, 0.80, 0.60]                  # not sure enough (0.48)
out[0, 3] = [1000, 600, 200, 60, 0.90, 0.90]                 # a second bubble
boxes = cd.boxes_from(out, ratio=2.0)
assert len(boxes) == 2, boxes
assert boxes[0][:4] == (220.0, 75.0, 420.0, 125.0) and abs(boxes[0][4] - 0.9025) < 1e-4, boxes[0]
assert boxes[1][:4] == (450.0, 285.0, 550.0, 315.0)
assert cd.boxes_from(np.zeros((1, 0, 6), dtype=np.float32), 1.0) == []
assert cd.boxes_from(np.zeros((1, 5, 6), dtype=np.float32), 1.0) == []
print("answer OK")

# 4. Is this text in a bubble?
bubble = (220.0, 75.0, 420.0, 125.0, 0.9)
assert cd.inside((240, 85, 400, 115), [bubble])
assert cd.inside((215, 80, 425, 120), [bubble]), "text that reaches the bubble's edge is still in it"
assert not cd.inside((240, 140, 400, 160), [bubble]), "a name tag under the bubble is not in it"
assert not cd.inside((600, 85, 700, 115), [bubble]) and not cd.inside((240, 85, 400, 115), [])
print("inside OK")


# 5. Her chat reading: untouched when off, filtered when on, only reported in log mode
class Fake:
    def __init__(self, boxes):
        self.boxes, self.calls = boxes, 0

    def find(self, rgb):
        self.calls += 1
        return self.boxes


frame = np.zeros((540, 960, 3), dtype=np.uint8)
chat = {"text": "hello luna", "conf": 0.9, "box": (240, 85, 400, 115), "author": "Kai"}
sign = {"text": "WELCOME TO THE BAR", "conf": 0.9, "box": (600, 300, 800, 330), "author": None}
said = []

fake = Fake([bubble])
assert cd.filter_bubbles([chat, sign], frame, detector=fake, say=said.append) == [chat, sign] and fake.calls == 0, "off"
os.environ["VRCHAT_CHATBOX_DETECT"] = "true"
assert cd.filter_bubbles([chat, sign], frame, detector=fake, say=said.append) == [chat] and fake.calls == 1
assert any("WELCOME TO THE BAR" in line for line in said), said
assert cd.filter_bubbles([], frame, detector=fake, say=said.append) == [] and fake.calls == 1, "nothing read: nothing to check"
none = Fake(None)
assert cd.filter_bubbles([chat, sign], frame, detector=none, say=said.append) == [chat, sign], "no model: as before"


class Broken:
    def find(self, rgb):
        raise RuntimeError("boom")


assert cd.filter_bubbles([chat, sign], frame, detector=Broken(), say=said.append) == [chat, sign], "a crash: as before"
os.environ["VRCHAT_CHATBOX_DETECT"] = "log"
said.clear()
cd._reported.clear()                                         # a fresh start: nothing reported yet
fake = Fake([bubble])
assert cd.filter_bubbles([chat, sign], frame, detector=fake, say=said.append) == [chat, sign], "log mode drops nothing"
assert len(said) == 1 and "would" in said[0] and "WELCOME TO THE BAR" in said[0], said
cd.filter_bubbles([chat, sign], frame, detector=fake, say=said.append)
assert len(said) == 1, "the same text is reported once, not every frame"
os.environ.pop("VRCHAT_CHATBOX_DETECT")
print("filter OK")

# 6. The model file: missing = said once, and None (she reads as before)
os.environ["VRCHAT_CHATBOX_DETECT_MODEL"] = str(Path(__file__).parent / "no_such_model.onnx")
said.clear()
det = cd.Detector(say=said.append)
assert det.find(frame) is None and det.find(frame) is None
assert len(said) == 1 and "no_such_model.onnx" in said[0], said
os.environ.pop("VRCHAT_CHATBOX_DETECT_MODEL")

# a model that answers: the real pipeline around a stand-in for the network
det = cd.Detector(run=lambda tensor: out, say=said.append)
found = det.find(frame)
r = 1280 / 960
assert len(found) == 2 and abs(found[0][0] - (640 - 200) / r) < 1e-3, found
print("model file OK")

# 7. The real model, if it is on this PC: a blank frame holds no chat bubble
if cd.model_path().is_file():
    assert cd.Detector(say=said.append).find(frame) == [], "a black frame has no bubble"
    print("real model OK")
else:
    print("real model not on this PC: skipped")

# 8. Wired into her eyes: read_chatbox_bubbles passes what it read through the detector
from platforms.vrchat import vision  # noqa: E402
from PIL import Image  # noqa: E402

ocr_lines = [
    ([[240, 85], [400, 85], [400, 115], [240, 115]], "hello luna", 0.95),
    ([[600, 300], [800, 300], [800, 330], [600, 330]], "open all night", 0.95),
]
vision._OCR_ENGINE = lambda crop: (ocr_lines, None)
pixels = np.full((540, 960, 3), 40, dtype=np.uint8)              # a dark frame ...
pixels[85:115:3, 240:400] = 255                                   # ... with white text on it in two places,
pixels[300:330:3, 600:800] = 255                                  # which is all her reader asks of a bubble
img = Image.fromarray(pixels)
before = [b["text"] for b in vision.read_chatbox_bubbles(img)]
os.environ["VRCHAT_CHATBOX_DETECT"] = "true"
cd._DETECTOR = Fake([bubble])
after = [b["text"] for b in vision.read_chatbox_bubbles(img)]
os.environ.pop("VRCHAT_CHATBOX_DETECT")
cd._DETECTOR = None
assert sorted(before) == ["hello luna", "open all night"], before
assert after == ["hello luna"], "text outside every bubble is not chat"
print("wired into her eyes OK")

print("ALL CHATBOX DETECT CHECKS PASSED")
