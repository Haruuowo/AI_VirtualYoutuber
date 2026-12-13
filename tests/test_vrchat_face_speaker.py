"""Face whoever is talking: nametag positions -> lock her eyes on the speaker (no VRChat, no OCR model)."""
import asyncio
import sys
import time
import types
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402
from platforms.vrchat.vision import parse_chatbox_ocr  # noqa: E402

W = 640
LEFT, RIGHT = (60, 80, 180, 320), (420, 60, 560, 330)   # two people in view; RIGHT is bigger/closer


# 1. The chatbox OCR pass also reports where each player's nametag is
def ocr_box(x1, y1, x2, y2):
    return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]


result = [(ocr_box(80, 60, 160, 76), "leafygreeens", 0.93), (ocr_box(450, 40, 540, 56), "DumAlcoholicPa3", 0.9),
          (ocr_box(300, 200, 340, 214), "EXIT", 0.9)]
tags = []
parse_chatbox_ocr(result, np.zeros((412, W), dtype=np.uint8), 480, W, ["leafygreeens", "DumAlcoholicPa3"], tags)
got = {name: round(ox, 2) for name, ox, _ in tags}
assert got == {"leafygreeens": -0.62, "DumAlcoholicPa3": 0.55}, got
print("nametag positions OK", got)


class OSC:
    def __init__(self):
        self.turns = []
        self._move_lock = asyncio.Lock()
        self.vr_tracker = types.SimpleNamespace(head_yaw=lambda: 0.0)
    async def turn(self, speed, duration):
        self.turns.append(speed)


def make_luna(players=("leafygreeens", "DumAlcoholicPa3")):
    luna = object.__new__(vl.LunaInVRChat)
    luna.use_vr, luna.osc, luna._bg_tasks = True, OSC(), set()
    luna.face_speaker_enabled, luna._nametag_seen, luna._facing = True, {}, ("", 0.0)
    luna._approach_goal, luna._ema_ox = None, 0.3
    luna.world = types.SimpleNamespace(
        main_account="DumAlcoholicPa3", wrong_account=lambda: False,
        snapshot=lambda: {"players": list(players)},
        is_self=lambda n: n.lower() == "kairu!",
        is_host_account=lambda n: n.lower() in ("dumalcoholicpa3", "kai"))
    pt = PersonTracker()
    pt.update([LEFT, RIGHT], time.time(), W)
    pt.target(time.time(), W)
    luna.person_tracker = pt
    return luna


async def main():
    # 2. She starts locked on the closest person; a friend talks -> she locks onto the friend
    luna = make_luna()
    pt = luna.person_tracker
    assert pt.get(pt.locked_id).box == RIGHT
    luna.note_nametags(tags, head_yaw=0.0)
    assert await luna.face_speaker("leafygreeens")
    assert pt.get(pt.locked_id).box == LEFT and luna._ema_ox is None
    print("locks onto the friend who spoke OK")

    # 3. "Kai" (mic) maps to his account's nametag; the 3 s cooldown stops flip-flopping
    assert await luna.face_speaker("Kai") and pt.get(pt.locked_id).box == RIGHT
    assert not await luna.face_speaker("Kai"), "cooldown"
    print("host name -> main account nametag OK")

    # 4. Her head turned since the nametag was read: the bearing is corrected for it
    luna = make_luna()
    luna.note_nametags([("leafygreeens", 0.1, 0.0)], head_yaw=17.0)   # body bearing = 0.1 - 0.5 = -0.4
    luna.osc.vr_tracker.head_yaw = lambda: -6.8                       # now: -0.4 - 0.2 = -0.6 in view
    assert await luna.face_speaker("leafygreeens") and luna.person_tracker.get(luna.person_tracker.locked_id).box == LEFT
    print("head-turn corrected OK")

    # 5. Chat bubble position works even with no nametag read
    luna = make_luna()
    assert await luna.face_speaker("Someone nearby (chatbox)", offset_x=-0.6)
    assert luna.person_tracker.get(luna.person_tracker.locked_id).box == LEFT
    print("bubble position OK")

    # 6. Speaker out of view: turn toward the side they were last seen on; unknown speaker: do nothing
    luna = make_luna()
    luna._nametag_seen["leafygreeens"] = (-0.9, time.time() - 4.0)   # seen to her left 4 s ago
    assert not await luna.face_speaker("leafygreeens") and luna.osc.turns == [-0.5]
    luna._facing = ("", 0.0)                                         # (past the 3 s cooldown)
    assert not await luna.face_speaker("leafygreeens") and luna.osc.turns == [-0.5], \
        "one turn per sighting: that bearing was wrong the moment she turned"
    luna = make_luna()
    luna._nametag_seen["leafygreeens"] = (-0.9, time.time() - 8.0)   # too old to trust
    assert not await luna.face_speaker("leafygreeens") and not luna.osc.turns
    luna = make_luna()
    assert not await luna.face_speaker("Someone nearby") and not luna.osc.turns
    assert not await luna.face_speaker("never seen them") and not luna.osc.turns
    print("turns toward an off-screen speaker OK")

    # 7. Off switch, wrong account, and the push() path
    luna = make_luna()
    luna.note_nametags(tags, 0.0)
    luna.face_speaker_enabled = False
    assert not await luna.face_speaker("leafygreeens")
    luna.face_speaker_enabled = True
    luna.world.wrong_account = lambda: True
    assert not await luna.face_speaker("leafygreeens")
    luna.world.wrong_account = lambda: False
    luna.events = asyncio.PriorityQueue()
    luna._on_heard(vl.LunaEvent(priority=vl.P_CHAT, kind="chat", user="leafygreeens", text="hi luna", heard=True))
    await asyncio.sleep(0.01)
    assert luna.events.qsize() == 1 and luna.person_tracker.get(luna.person_tracker.locked_id).box == LEFT
    print("switches + heard hook OK")

    # 8. Alone with Kai: no nametag read, an old bearing off to the side, but he is standing right there.
    #    She looks at the body she can see instead of turning away to search (the 14 Dec spin).
    luna = make_luna(players=("DumAlcoholicPa3",))
    luna._nametag_seen["dumalcoholicpa3"] = (0.9, time.time() - 5.0)
    assert await luna.face_speaker("Kai") and not luna.osc.turns
    assert luna.person_tracker.get(luna.person_tracker.locked_id).box == RIGHT, "the closest body"
    luna = make_luna(players=("DumAlcoholicPa3",))
    luna.person_tracker = PersonTracker()                             # nobody in view at all
    luna._nametag_seen["dumalcoholicpa3"] = (0.9, time.time() - 5.0)
    assert not await luna.face_speaker("Kai") and luna.osc.turns == [0.5], "then she does turn to find him"
    print("alone with Kai: no searching while he is in view OK")

asyncio.run(main())
print("\nALL FACE-SPEAKER CHECKS PASSED")
