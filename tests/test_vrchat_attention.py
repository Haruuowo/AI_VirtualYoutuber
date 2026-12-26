"""Whom she attends to in a group of two or three (no VRChat): the target lock, on its own.

One current target at a time. It cannot change while she is speaking. Outside her own speech a
switch needs the new person to have been the better choice for the dwell time (2 s), unless they
said her name or she is about to answer them; after a switch, none for the cooldown (2 s). Idle
glances never change the target. A neighbour's body is never a stand-in for the target.
"""
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
for key in ("VRCHAT_ATTENTION_DWELL_S", "VRCHAT_ATTENTION_COOLDOWN_S"):
    os.environ.pop(key, None)
from platforms.vrchat import attention  # noqa: E402
from platforms.vrchat.attention import Attention  # noqa: E402
from platforms.vrchat.head_radar import Fix  # noqa: E402
from platforms.vrchat.people import Circle, Sight  # noqa: E402

DT = 0.2
MIKA, KAI, ROB = 1, 2, 3            # the track numbers of three bodies, left to right
ALL = {MIKA: -22.0, KAI: 0.0, ROB: 22.0}
assert attention.dwell_s() == 2.0 and attention.cooldown_s() == 2.0, "the defaults"


def radar(yaw, dist=1.0):
    return Fix(right=0.0, up=0.0, forward=0.0, distance=dist, yaw_deg=yaw, pitch_deg=-5.0,
               head_radius=0.1, error=0.0, sensors=6, sure=True)


class Scene:
    """Three people in a room; the test says which bodies the detector reports each frame."""

    def __init__(self, named=True):
        self.c = Circle("Kai")
        self.c.sync(["Mika", "Rob"], True, 0.0)
        self.a = Attention(self.c)
        self.t, self.speaking, self.switches = 0.0, False, []
        self.focus = None
        self.see(ALL, 2)
        if named:
            for name, tid in (("Mika", MIKA), ("Kai", KAI), ("Rob", ROB)):
                self.c.tag(name, ALL[tid], self.t)

    def see(self, bodies, frames=1, fix=None, turning=False):
        for _ in range(frames):
            self.c.frame(self.t, [Sight(i, a) for i, a in bodies.items()], set(bodies) | self.c.tied_ids(), 0.0,
                         radar=fix, turning=turning)
            before = self.focus.key if self.focus else None
            self.focus = self.a.tick(self.t, speaking=self.speaking, turning=turning)
            after = self.focus.key if self.focus else None
            if after != before and after is not None:
                self.switches.append((self.t, after))
            self.t = round(self.t + DT, 6)
        return self.focus

    def until(self, t_end, bodies=ALL, fix=None):
        while self.t < t_end - 1e-9:
            self.see(bodies, fix=fix)
        return self.focus

    def says(self, label, to_her=True, named=False, side=None):
        self.a.spoke(self.c.heard(label, self.t, to_her=to_her, side=side), self.t, to_her, named=named)
        return self.see(ALL)

    def answers(self, label):
        self.a.answering(self.c.heard(label, self.t, to_her=True), self.t)
        return self.see(ALL)

    def name(self):
        return self.focus.name if self.focus else None


# 1. One target at a time. With nobody yet, the first person to speak to her is it at once
s = Scene()
assert s.focus is None and s.a.current() is None
f = s.says("Mika")
assert (f.name, f.why, f.place.kind, f.place.track_id, f.held) == ("Mika", "addressed", "seen", MIKA, True), f
assert s.a.current() is f
print("one current target; the first speaker has it at once OK")

# 2. While she is speaking the target cannot change at all: not for a name, not for a new answer
#    being asked for, not for a nearer body. She finishes her line looking at who she is answering
s = Scene()
s.says("Mika")
s.answers("Mika")
s.speaking = True
s.until(3.0)
s.says("Rob", named=True)                                     # "Luna!" from Rob, mid-sentence
s.says("Kai", named=True)
s.see({KAI: 0.0, ROB: 22.0, 9: 3.0}, frames=10)               # Mika's box drops, a new body right in front
assert s.name() == "Mika" and s.focus.why == "answering", "locked"
s.until(22.0)
s.says("Rob", named=True)
s.until(30.0)                                                 # a very long answer: still locked, past every cap
assert s.name() == "Mika" and [k for _t, k in s.switches] == ["mika"], s.switches
s.speaking = False
end = s.t
s.until(end + attention.SPEAK_TAIL_S - 0.2)
assert s.name() == "Mika", "and for the short tail after her last word"
s.until(end + attention.SPEAK_TAIL_S + 0.4)
assert s.name() == "Rob", "then the one who called her name while she spoke"
print("strictly locked while she speaks, and for the tail after OK")

# 3. Outside her own speech: a switch needs the dwell time...
s = Scene()
s.says("Mika")
s.until(3.0)
t0 = s.t
s.says("Rob")                                                 # spoke to her, but did not say her name
assert s.name() == "Mika"
assert s.until(t0 + attention.dwell_s() - 0.2).name == "Mika", "not yet"
assert s.until(t0 + attention.dwell_s() + 0.4).name == "Rob", "two seconds as the better choice: now"
# ...unless they said her name...
s = Scene()
s.says("Mika")
s.until(3.0)
assert s.says("Rob", named=True).name == "Rob"
# ...or she is about to answer them
s = Scene()
s.says("Mika")
s.until(3.0)
s.says("Rob")
assert s.name() == "Mika" and s.answers("Rob").name == "Rob" and s.focus.why == "answering"
# someone else becomes the better choice during the dwell: the count starts again for them
s = Scene()
s.says("Kai")
s.until(3.0)
s.says("Mika")
s.until(4.0)
s.says("Rob")
assert s.until(5.4).name == "Kai" and s.until(6.6).name == "Rob" and [k for _t, k in s.switches] == ["kai", "rob"]
# the target speaks to her again during the dwell: the other one is no longer the better choice
s = Scene()
s.says("Kai")
s.until(3.0)
s.says("Mika")
s.until(4.0)
s.says("Kai")
assert s.until(8.0).name == "Kai" and len(s.switches) == 1
print("a switch waits for the dwell time, unless she was named or is answering them OK")

# 4. After any switch, no other switch for the cooldown: not even for her name
s = Scene()
s.says("Mika")
s.until(3.0)
s.says("Rob", named=True)
t0 = s.switches[-1][0]
s.until(t0 + 0.6)
s.says("Kai", named=True)
assert s.until(t0 + attention.cooldown_s() - 0.2).name == "Rob", "cooling down"
assert s.until(t0 + attention.cooldown_s() + 0.4).name == "Kai"
# an answer she is about to give waits for the cooldown too, but never past her first word
s = Scene()
s.says("Mika")
s.until(3.0)
s.says("Rob", named=True)
s.until(s.t + 0.4)
assert s.answers("Kai").name == "Rob"
s.speaking = True
assert s.see(ALL).name == "Kai", "her first word is for the person she answers"
# a storm: three people calling her name every 0.4 s for two minutes
s = Scene()
rng = random.Random(5)
while s.t < 120.0:
    s.says(rng.choice(["Mika", "Kai", "Rob"]), named=True)
    s.see(ALL)
gaps = [b[0] - a[0] for a, b in zip(s.switches, s.switches[1:])]
assert len(s.switches) > 20 and min(gaps) >= attention.cooldown_s() - 1e-6, min(gaps)
print(f"cooldown: {len(s.switches)} switches in a two-minute storm, never closer than {min(gaps):.1f} s OK")

# 5. Her reply ends: she stays with them a moment, then they are simply where her eyes rest
s = Scene()
s.says("Mika")
s.answers("Mika")
s.speaking = True
s.until(6.0)
s.speaking = False
end = s.t
assert s.see(ALL).why == "with" and s.focus.held
assert s.until(end + attention.AFTER_REPLY_S - 0.4).held
f = s.until(end + attention.AFTER_REPLY_S + 0.6)
assert f.name == "Mika" and f.why == "rest" and not f.held, "still the current target, no longer held"
# a line that got no answer (dropped as side talk) is let go after a while
s = Scene()
s.says("Mika")
assert s.until(attention.ADDRESSED_S - 0.4).held and not s.until(attention.ADDRESSED_S + 0.6).held
# an answer that never made a sound does not hold her for ever
s = Scene()
s.says("Mika")
s.answers("Mika")
assert s.until(attention.ANSWER_START_S - 0.4).why == "answering" and not s.until(attention.ANSWER_START_S + 4.0).held
print("after her answer: a moment with them, then at rest OK")

# 6. Idle looks at the others are glances: they take turns, and never change the target
s = Scene()
s.says("Kai")
s.until(attention.ADDRESSED_S + 1.0)
order = []
for k in range(10):
    pick = s.a.next_look(s.t, [MIKA, ROB])
    order.append(pick)
    s.a.looked(pick, s.t)
    s.until(s.t + 5.0)
    assert s.name() == "Kai" and s.focus.why == "rest", "a glance is not a change of target"
assert order.count(MIKA) == 5 and order.count(ROB) == 5 and all(a != b for a, b in zip(order, order[1:])), order
assert len(s.switches) == 1
s.says("Rob", to_her=False)
assert s.name() == "Kai" and s.a.next_look(s.t, [MIKA, ROB]) == ROB, "said something, not to her: next glance, no more"
s.a.looked(ROB, s.t)
s.until(s.t + 2.0)
assert s.a.next_look(s.t, [MIKA, ROB]) == MIKA and s.a.next_look(s.t, []) is None
s2 = Scene()                                   # a body that was renumbered is the same person for taking turns
s2.a.looked(MIKA, s2.t)
s2.see({KAI: 0.0, ROB: 22.0}, frames=4)
s2.see({KAI: 0.0, ROB: 22.0, 9: -22.0}, frames=2)
assert s2.c.ties()["mika"] == 9 and s2.a.next_look(s2.t, [9, ROB]) == ROB
print("idle glances take turns and leave the target alone OK")

# 7. Her target's box drops out and the neighbour's is right there: the target is still her person
#    (where they stood a moment ago), never the neighbour
s = Scene()
s.says("Mika")
s.answers("Mika")
f = s.see({KAI: 0.0, ROB: 22.0}, frames=8)                      # 1.6 s without Mika's box
assert f.name == "Mika" and f.place.kind == "remembered" and f.place.track_id == MIKA, f
assert abs(f.bearing + 22.0) < 0.1
f = s.see({KAI: 0.0, ROB: 22.0, 9: -21.0}, frames=2)           # her body again, under a new number
assert f.name == "Mika" and f.place.kind == "seen" and f.place.track_id == 9
f = s.see({KAI: 0.0, ROB: 22.0}, frames=45)                    # gone for 9 s: she does not know where they are
assert f is None or (f.name == "Mika" and not f.place.known), "and still nobody else is 'Mika'"
assert [k for _t, k in s.switches] == ["mika"]
print("a detector dropout never hands the target to the neighbour OK")

# 8. The bearing she hands to the body code: steady for one person, a jump only with a switch
s = Scene()
s.says("Kai")
out = []
for k in range(40):                                             # the detector's box jitters 4 degrees each way
    out.append(s.see({MIKA: -22.0, KAI: 4.0 if k % 2 else -4.0, ROB: 22.0}).bearing)
swing = max(abs(b - a) for a, b in zip(out[10:], out[11:]))
assert swing <= 4.1, f"8 degrees of jitter in, {swing:.1f} out"
f = s.see({MIKA: -22.0, KAI: 30.0, ROB: 22.0}, turning=True)    # her own body turned: followed at once
assert abs(f.bearing - 30.0) < 0.1
s = Scene()
rng, prev, jumps = random.Random(2), None, []
while s.t < 120.0:
    if rng.random() < 0.3:
        s.says(rng.choice(["Mika", "Kai", "Rob"]), named=rng.random() < 0.5)
    f = s.see({i: a + rng.uniform(-3, 3) for i, a in ALL.items()})
    if prev is not None and f is not None and abs(f.bearing - prev) > 12.0:
        jumps.append(s.t)
    prev = f.bearing if f is not None else None
assert jumps and min(b - a for a, b in zip(jumps, jumps[1:])) >= attention.cooldown_s() - DT - 1e-6
assert len(jumps) <= len(s.switches)
print(f"the bearing is steady: jitter halved, {len(jumps)} jumps in two minutes, each one a switch OK")

# 9. Kai speaks (his microphone) from beside her, out of view: the radar says where he is
s = Scene(named=False)
s.c.tag("Mika", ALL[MIKA], s.t)
s.c.tag("Rob", ALL[ROB], s.t)
two = {MIKA: -22.0, ROB: 22.0}
s.see(two, frames=3, fix=radar(-105.0, 0.9))
s.a.spoke(s.c.heard("Kai", s.t, to_her=True), s.t, True)
f = s.see(two, fix=radar(-105.0, 0.9))
assert f.name == "Kai" and f.place.kind == "radar" and abs(f.place.bearing + 105.0) < 0.1 and f.place.distance == 0.9
f = s.see(two, frames=3, fix=radar(-60.0, 0.9), turning=True)   # she turns toward him
assert abs(f.bearing + 60.0) < 0.1, "the place is read fresh every frame"
f = s.see({MIKA: -22.0, ROB: 22.0, 7: -30.0}, frames=2, fix=radar(-30.0, 0.9))
assert f.place.kind == "seen" and f.place.track_id == 7
print("someone beside her is placed by the radar, then by their body OK")

# 10. A voice she can neither name nor place changes nothing; one whose side is clear is that body
s = Scene()
s.says("Kai")
s.until(3.0)
s.says("Someone nearby", named=True)
s.says("Dana", named=True)                                      # a name that is not in the room
assert s.until(8.0).name == "Kai" and len(s.switches) == 1
s = Scene(named=False)
s.c.tag("Kai", 0.0, s.t)
f = s.says("Someone nearby", side=-1)
assert f.name is None and f.place.kind == "seen" and f.place.track_id == MIKA and f.key == f"#{MIKA}"
f = s.see({KAI: 0.0, ROB: 22.0}, frames=4)
assert f.place.kind in ("seen", "remembered") and f.place.track_id == MIKA, "their box blinked: not the neighbour"
print("an unplaced voice changes nothing; a voice with a clear side is the body on that side OK")

# 11. The target leaves the room: nobody
s = Scene()
s.says("Rob")
s.c.sync(["Mika"], True, s.t)
assert s.see({MIKA: -22.0, KAI: 0.0}) is None
print("someone who left is let go OK")

# 12. The two times come from the environment
os.environ["VRCHAT_ATTENTION_DWELL_S"], os.environ["VRCHAT_ATTENTION_COOLDOWN_S"] = "0.5", "junk"
assert attention.dwell_s() == 0.5 and attention.cooldown_s() == 2.0
s = Scene()
s.says("Mika")
s.until(3.0)
t0 = s.t
s.says("Rob")
assert s.until(t0 + 0.9).name == "Rob"
os.environ.pop("VRCHAT_ATTENTION_DWELL_S"), os.environ.pop("VRCHAT_ATTENTION_COOLDOWN_S")
print("dwell and cooldown are settings OK")

print("\nALL ATTENTION CHECKS PASSED")
