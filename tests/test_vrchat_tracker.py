"""Lock-on tracking: she keeps looking at the same person through crossings, head turns and dropouts."""
import asyncio
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402

W, DT = 640, 0.2
A = (280, 60, 360, 300)   # the person she's talking to, centre
C = (40, 150, 80, 260)    # someone small far off to the left


def run(frames, shift=None, pt=None, t0=0.0):
    """frames: list of box lists. Returns (tracker, [target id or None per frame])."""
    pt = pt or PersonTracker()
    ids = []
    for k, boxes in enumerate(frames):
        now = t0 + k * DT
        pt.update(boxes, now, W, shift[k] if shift else 0.0)
        t = pt.target(now, W)
        ids.append(t.id if t else None)
    return pt, ids


# 1. Locks onto the closest/central person, not the far one
pt, ids = run([[C, A]] * 3)
a_id = ids[0]
assert pt.get(a_id).box == A and len(set(ids)) == 1
print("initial lock OK")

# 2. Someone bigger walks right across in front of her: she never switches to them
frames = [[C, A]] * 3
for k in range(12):
    x = 0 + k * 50                     # walker moves left -> right, 110 px wide, closer (taller)
    walker = (x, 30, x + 110, 330)
    if x < A[2] and x + 110 > A[0] and 260 < x + 110 < 420:
        frames.append([C, walker])      # A fully hidden behind the walker
    else:
        frames.append([C, A, walker])
frames += [[C, A]] * 3
pt, ids = run(frames)
a_id = ids[0]
assert all(i in (a_id, None) for i in ids), ids
assert None in ids and ids[-1] == a_id, "hidden for a moment, then found again"
print("walker crossing in front OK", ids)

# 3. Her head snaps 200 px to the side in one frame: with the head-turn shift she keeps the same ID
shifted = [tuple(v + (200 if i % 2 == 0 else 0) for i, v in enumerate(b)) for b in (C, A)]
pt, ids = run([[C, A]] * 3 + [shifted] * 3, shift=[0, 0, 0, 200, 0, 0])
assert len(set(ids)) == 1, ids
pt, ids_blind = run([[C, A]] * 3 + [shifted] * 3)
assert len(set(ids_blind)) > 1, "without the head shift it would think it's a new person"
print("head turn keeps lock OK")

# 4. YOLO drops her for 2 frames: no switch, same person after
pt, ids = run([[C, A]] * 3 + [[C]] * 2 + [[C, A]] * 2)
assert ids[3:5] == [None, None] and ids[-1] == ids[0], ids
print("brief dropout OK")

# 5. She leaves for good: after ~2 s Luna locks onto the other person (once)
pt, ids = run([[C, A]] * 3 + [[C]] * 14)
assert ids[0] != ids[-1] and pt.get(ids[-1]).box == C, ids
assert ids[3:12] == [None] * 9, "waits ~2 s before giving up on her person"
print("re-lock after leaving OK")

# 6. lock_nearest (for 'look at whoever is talking' later)
pt, _ = run([[C, A]])
assert pt.get(pt.lock_nearest(-0.8, W)).box == C
print("lock_nearest OK")


# 7. Agent wiring: offsets from the locked box, no fallback while she's waiting for her person
async def agent():
    luna = object.__new__(vl.LunaInVRChat)
    luna.use_vr, luna.person_tracker, luna._trk_last_yaw = False, PersonTracker(), None
    scene = {"boxes": [C, A]}
    vl.detect_avatars_yolo = lambda img: [b + (0.9,) for b in scene["boxes"]]
    fallback = []
    vl.detect_nametag_2d = lambda img: fallback.append(1) or (True, 0.0, 0.0, 0.5)
    img = Image.fromarray(np.zeros((360, W, 3), dtype=np.uint8))
    found, ox, oy, hr, new = await luna._locate_locked(img, 0.0)
    assert found and new and abs(ox) < 0.05 and abs(hr - 240 / 360) < 1e-6, (found, ox, hr, new)
    found, *_rest, new = await luna._locate_locked(img, 0.0)
    assert found and not new
    scene["boxes"] = [C]
    found, *_ = await luna._locate_locked(img, 0.0)
    assert not found and not fallback, "waits for her person instead of jumping to C or the nametag guess"
    luna.person_tracker = PersonTracker()
    scene["boxes"] = []
    found, *_ = await luna._locate_locked(img, 0.0)
    assert found and fallback, "nobody tracked at all -> nametag fallback still works"
    print("agent wiring OK")

asyncio.run(agent())
print("\nALL TRACKER CHECKS PASSED")
