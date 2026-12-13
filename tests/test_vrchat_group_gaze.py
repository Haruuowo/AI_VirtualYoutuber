"""Group gaze: with several people around she looks at the right one, holds it, and glances politely
(no VRChat, no YOLO: boxes are fed straight into the tracker, time and randomness are fixed)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat.group_gaze import GroupGaze, ROLES, group_gaze_enabled  # noqa: E402
from platforms.vrchat.person_tracker import PersonTracker  # noqa: E402

W, H, DT = 640, 360, 0.1
L = (60, 80, 160, 320)      # three people standing near her: left, middle (a bit closer), right
M = (270, 60, 370, 320)
R = (480, 80, 580, 320)
FAR = (40, 150, 80, 260)    # someone small, far off to the left


def off(box, dx=0.0):
    """Screen offset (-1..1) of a box centre, i.e. where that person's nametag would be read."""
    return ((box[0] + box[2]) / 2.0 + dx) / (W / 2.0) - 1.0


class Sim:
    """One tracker + GroupGaze fed at 10 Hz. log = (t, box she looks at or None, glancing, lock_changed)."""

    def __init__(self, boxes, rng=lambda: 0.5, glance=True):
        self.pt = PersonTracker()
        self.gg = GroupGaze(self.pt, rng)
        self.boxes, self.t, self.glance, self.log = list(boxes), 0.0, glance, []

    def step(self, n=1, **kw):
        kw.setdefault("allow_glance", self.glance)
        for _ in range(n):
            self.pt.update(self.boxes, self.t, W)
            tr = self.gg.target(self.t, W, H, **kw)
            self.log.append((self.t, tr.box if tr else None, self.gg.glancing, self.pt.lock_changed))
            self.t = round(self.t + DT, 6)
        return self.log[-1][1]

    def until(self, t_end, **kw):
        while self.t < t_end - 1e-9:
            self.step(**kw)
        return self.log[-1][1]

    def rows(self, t0, t1=1e9):
        return [r for r in self.log if t0 - 1e-9 <= r[0] < t1 - 1e-9]

    def seen(self, t0, t1=1e9):
        return {r[1] for r in self.rows(t0, t1)}

    def ask(self, who, box, role, dx=0.0):
        return self.gg.look_at(who, None if box is None else off(box, dx), W, self.t, role)

    def tid(self, box):
        return next(t.id for t in self.pt.tracks if t.box == box)


def glances(rows, home):
    """Runs of consecutive frames spent looking away from `home`: [(first frame t, last frame t, box), ...]."""
    out, cur = [], None
    for t, box, _g, _c in rows:
        if box != home and box is not None:
            cur = [t, t, box] if cur is None else [cur[0], t, box]
        elif cur is not None:
            out.append(tuple(cur))
            cur = None
    return out + ([tuple(cur)] if cur else [])


# 1. Nobody asked for anything and there's one person worth looking at: exactly the tracker's behaviour
def test_same_as_tracker_alone():
    A, C = (280, 60, 360, 300), FAR           # the scenes of tests/test_vrchat_tracker.py
    walker = [[C, A]] * 3
    for k in range(12):
        x = k * 50
        w = (x, 30, x + 110, 330)
        walker.append([C, w] if x < A[2] and x + 110 > A[0] and 260 < x + 110 < 420 else [C, A, w])
    walker += [[C, A]] * 3
    shifted = [tuple(v + (200 if i % 2 == 0 else 0) for i, v in enumerate(b)) for b in (C, A)]
    scenes = {
        "initial lock": ([[C, A]] * 3, None),
        "walker crossing": (walker, None),
        "head turn": ([[C, A]] * 3 + [shifted] * 3, [0, 0, 0, 200, 0, 0]),
        "head turn, no shift": ([[C, A]] * 3 + [shifted] * 3, None),
        "brief dropout": ([[C, A]] * 3 + [[C]] * 2 + [[C, A]] * 2, None),
        "leaves for good": ([[C, A]] * 3 + [[C]] * 30 + [[]] * 20 + [[C]] * 3, None),
    }

    def replay(frames, shift, wrap):
        pt = PersonTracker()
        gg = GroupGaze(pt, rng=lambda: 0.0)
        out = []
        for k, boxes in enumerate(frames):
            now = k * 0.2
            pt.update(boxes, now, W, shift[k] if shift else 0.0)
            t = gg.target(now, W, H) if wrap else pt.target(now, W)
            out.append((t.id if t else None, pt.lock_changed, pt.locked_id))
        return out

    for name, (frames, shift) in scenes.items():
        plain, wrapped = replay(frames, shift, False), replay(frames, shift, True)
        assert plain == wrapped, (name, plain, wrapped)
    assert any(c for _i, c, _l in replay(*scenes["leaves for good"], True)[1:]), "re-lock is reported"


# 2. A far / tiny box is not someone to look at (unless it's the only one there)
def test_far_box_ignored():
    s = Sim([FAR, M, R])
    s.step()
    assert {t.box for t in s.gg.eligible(H)} == {M, R}
    assert s.ask("stranger", FAR, "addressed") is None, "a nametag over the far box locks nobody"
    plain = PersonTracker()
    plain.update([FAR, M, R], 0.0, W)
    assert plain.get(plain.lock_nearest(off(FAR), W)).box == FAR, "the tracker alone would have"
    s.until(30.0)
    assert s.seen(0) == {M, R}, "glances go to the person nearby, never to the far box"

    # Lock lost: a wide flat box (taller than nothing, 'bigger' than the person) is not picked
    flat, person = (0, 300, 400, 360), (500, 100, 570, 300)
    s = Sim([flat, person])
    assert s.step() == person
    plain = PersonTracker()
    plain.update([flat, person], 0.0, W)
    assert plain.target(0.0, W).box == flat, "the tracker alone goes for the bigger box"

    s = Sim([FAR])                             # alone: the small box is still a person
    assert s.step() == FAR and s.log[-1][3]
    assert s.ask("far friend", FAR, "addressed") == s.tid(FAR)


# 3. The person she is answering beats the person who addressed her
def test_answering_beats_addressed():
    s = Sim([L, M, R], glance=False)
    assert s.step() == M
    assert s.ask("lia", L, "addressed") == s.tid(L)
    assert s.step() == L and s.log[-1][3], "hard switch"
    assert s.ask("rob", R, "answering") == s.tid(R), "higher role: no waiting for lia's 4 s"
    assert s.step() == R and s.log[-1][3]
    assert s.ask("lia", None, "addressed") == s.tid(L) and s.gg.home_id == s.tid(R)
    t0 = s.t
    s.until(10.0)
    assert s.seen(t0) == {R} and not any(r[3] for r in s.rows(t0)), "held for the whole reply"

    s.gg.reply_done(s.t)                       # t = 10.0 -> tail until 11.5
    s.until(10.5)
    s.ask("lia", None, "addressed")
    s.until(11.4)
    assert s.seen(10.0) == {R}, "1.5 s tail after the reply"
    s.until(11.8)
    assert s.log[-1][1] == L and sum(r[3] for r in s.rows(11.4)) == 1

    s.until(12.0)                              # reply_done never comes: the 20 s cap frees her
    s.ask("rob", None, "answering")
    s.until(31.0)
    s.ask("lia", None, "addressed")
    s.until(31.9)
    assert s.seen(12.1) == {R}
    s.until(32.3)
    assert s.log[-1][1] == L


# 4. Minimum hold, and the one request that waits its turn
def test_min_hold_and_pending_request():
    s = Sim([L, M, R], glance=False)
    s.step()                                   # t=0: M
    s.ask("lia", L, "heard")                   # t=0.1 -> hold until 1.6
    s.until(0.6)
    assert s.log[-1][1] == L
    assert s.ask("rob", R, "heard") == s.tid(R) and s.gg.home_id == s.tid(L), "equal role must wait"
    s.until(1.6)
    assert s.seen(0.1) == {L}, "at least 1.5 s on lia"
    s.until(1.9)
    assert s.log[-1][1] == R and sum(r[3] for r in s.rows(1.5)) == 1, "then the waiting request"

    s.until(10.0)                              # all holds long over
    s.ask("mia", M, "addressed")               # -> hold until 14.0
    s.until(10.5)
    s.ask("rob", None, "addressed")            # waits... and is 3.5 s old when the hold ends
    s.until(16.0)
    assert s.seen(10.0) == {M}, "a stale request is dropped"
    assert s.ask("lia", None, "heard") == s.tid(L)
    assert s.step() == L, "hold expired: even a lower role switches her"


# 5. A name is bound to a body only when a box is really near that nametag
def test_bind_distance():
    s = Sim([L, R], glance=False)              # centres at x=110 and x=530
    home = s.step()
    assert s.ask("ghost", L, "addressed", dx=180) is None, "0.28 of the frame away: nobody"
    assert s.step() == home and not s.log[-1][3] and "ghost" not in s.gg.bindings
    assert s.ask("rob", R, "addressed", dx=-150) == s.tid(R), "0.23 away: that's him"
    assert s.step() == R and s.gg.bindings == {"rob": s.tid(R)}
    assert GroupGaze(PersonTracker()).look_at("x", 0.0, W, 0.0) is None, "nobody in view"


# 6. Once bound, the name finds the same body again without a nametag
def test_binding_reused():
    s = Sim([L, M, R], glance=False)
    s.step()
    lia = s.ask("Lia", L, "heard")
    s.until(5.0)
    s.ask("mia", M, "addressed")
    s.until(10.0)
    assert s.log[-1][1] == M
    assert s.ask("LIA", None, "addressed") == lia == s.tid(L)
    assert s.step() == L
    assert s.ask("never seen", None, "addressed") is None

    s.boxes = [M, R]                           # lia walks away; her track is forgotten after 3 s
    s.until(s.t + 3.5)
    assert "lia" not in s.gg.bindings and s.ask("lia", None, "addressed") is None
    s.boxes = [L, M, R]                        # somebody new stands where she was: not "lia"
    s.step(3)
    assert s.tid(L) != lia and s.ask("lia", None, "addressed") is None


# 7. Answering someone she can't place: she keeps her eyes where they are, and holds
def test_unknown_answering_holds():
    s = Sim([L, M, R], glance=False)
    s.step()
    s.ask("mia", M, "addressed")
    s.until(1.0)
    assert s.ask("someone", None, "answering") == s.tid(M) and s.gg.answering
    s.until(6.0)                               # past mia's own 4 s
    assert s.ask("lia", L, "addressed") == s.tid(L)
    s.until(12.0)
    assert s.seen(1.0) == {M} and not any(r[3] for r in s.rows(1.0)), "eyes never moved"
    for role in ("addressed", "heard"):
        assert s.ask("someone", None, role) is None
    assert s.gg.look_at(None, None, W, s.t) is None and s.gg.look_at("", None, W, s.t, "heard") is None
    assert s.gg.home_id == s.tid(M)


# 8. Listening: a glance at the others every few seconds, then back to her person
def test_listening_glances():
    s = Sim([L, M, R, FAR])                    # rng 0.5 -> every 5.5 s, for 1.6 s
    s.until(32.0)
    gl = glances(s.log, M)
    assert len(gl) >= 3, gl
    for a, b, box in gl:
        assert 1.2 - DT - 1e-6 <= b - a <= 2.0 + 1e-6 and box in (L, R), (a, b, box)   # sampled at 10 Hz
    for (_a, b, _x), (a2, _b2, _y) in zip(gl, gl[1:]):
        assert 4.0 - 1e-6 <= a2 - b <= 7.0 + DT + 1e-6, "home for 4-7 s between glances"
    assert {g[2] for g in gl} == {L, R}, "everyone gets a look, the far box never"
    assert s.log[-1][1] == M and s.gg.home_id == s.tid(M)
    assert all(g == (box != M) for _t, box, g, _c in s.log), "glancing flag"
    assert [c for *_r, c in s.log] == [True] + [False] * (len(s.log) - 1), "glances are soft switches"

    # Whoever was just heard is the next one she glances at (taking turns would pick the other)
    last = gl[-1][2]
    while s.gg.glancing:
        s.step()
    s.ask("mia", M, "addressed")
    t0 = s.t
    s.until(t0 + 0.5)
    s.ask("noisy", last, "heard")              # too early in mia's hold: dropped as a switch
    s.until(t0 + 12.0)
    nxt = glances(s.rows(t0), M)
    assert nxt and nxt[0][2] == last and nxt[0][0] >= t0 + 4.0, nxt


# 9. No glances while she speaks, when the caller forbids them, or one-on-one
def test_no_glance_when():
    for boxes, kw in (([L, M, R], {"speaking": True}), ([L, M, R], {"allow_glance": False}),
                      ([M, FAR], {}), ([M], {})):
        s = Sim(boxes)
        s.until(25.0, **kw)
        assert s.seen(0) == {M} and not any(r[2] for r in s.log), (boxes, kw)
    s = Sim([L, M, R])                         # a glance in progress ends the moment she speaks
    s.until(7.5)
    assert s.gg.glancing
    assert s.step(speaking=True) == M and not s.gg.glancing and not s.log[-1][3]
    s = Sim([L, M, R])                         # ...and none while a hold is active
    s.step()
    s.ask("mia", M, "answering")
    s.until(19.0)
    assert s.seen(0) == {M}


# 10. Her own sentence: partner at the start and at the end, one short glance in a long one
def test_sentence_lookback():
    for r in (0.0, 0.5, 0.999):
        for dur in (3.0, 4.0, 8.0):
            s = Sim([L, M, R], rng=lambda r=r: r)
            s.step()
            s.ask("mia", M, "answering")
            s.until(1.0)
            s.gg.sentence(s.t, dur)
            s.until(1.0 + dur, speaking=True)
            gl = glances(s.rows(1.0), M)
            assert len(gl) == 1, (r, dur, gl)
            a, b, box = gl[0]
            assert a >= 1.0 + 0.8 - 1e-6 and b < 1.0 + dur - 0.8 + 1e-6, "partner at both ends"
            assert b - a <= 1.2 + 1e-6 and box in (L, R), (a, b)
            assert not any(c for *_r, c in s.rows(1.0)), "soft"
            assert all(g == (bx != M) for _t, bx, g, _c in s.rows(1.0))
            s.gg.reply_done(s.t)
            s.until(s.t + 1.4)
            assert s.log[-1][1] == M

    s = Sim([L, M, R])                         # short sentences: eyes stay on her partner
    s.step()
    s.ask("mia", M, "answering")
    for _ in range(5):
        s.gg.sentence(s.t, 2.9)
        s.until(s.t + 2.9, speaking=True)
    assert s.seen(0) == {M}
    s.gg.sentence(s.t, 6.0)                    # the caller can forbid the mid-sentence glance too
    s.until(s.t + 6.0, speaking=True, allow_glance=False)
    assert s.seen(0) == {M}
    s = Sim([M, FAR])                          # nobody else to glance at
    s.step()
    s.gg.sentence(s.t, 6.0)
    s.until(7.0, speaking=True)
    assert s.seen(0) == {M}


# 11. Her partner leaves: after the tracker's 2 s she picks someone eligible, as a hard switch
def test_partner_lost():
    s = Sim([L, M, FAR], glance=False)
    s.step()
    s.ask("lia", L, "answering")
    s.until(1.0)
    assert s.log[-1][1] == L
    s.boxes = [M, FAR]                         # lia last seen at t=0.9
    s.until(2.8)
    assert s.seen(1.0) == {None}, "waits for her, no jumping"
    s.until(3.2)
    assert s.log[-1][1] == M and sum(r[3] for r in s.rows(2.8)) == 1
    assert s.gg.home_id == s.tid(M) and s.gg.role == 0 and not s.gg.answering
    s.until(6.0)
    assert s.seen(3.1) == {M} and "lia" not in s.gg.bindings

    s.boxes = []                               # everybody gone, then only the far one comes back
    s.until(10.0)
    assert s.log[-1][1] is None and s.gg.home_id is None and s.pt.locked_id is None
    s.boxes = [FAR]
    assert s.step() == FAR and s.log[-1][3]


# 12. Somebody standing right in front of her for a second
def test_someone_in_front():
    close, aside, small = (240, 80, 400, 300), (460, 80, 620, 300), (290, 120, 350, 270)
    s = Sim([close, L])
    assert not s.gg.someone_in_front(0.0)
    s.until(0.9)
    assert not s.gg.someone_in_front(s.log[-1][0]), "not yet a full second"
    s.until(1.3)
    assert s.gg.someone_in_front(s.log[-1][0])
    assert not s.gg.someone_in_front(s.log[-1][0] + 5.0), "stale when target() stopped being called"
    s.boxes = [aside, L]                       # steps aside: no longer in front, at once
    s.step()
    assert not s.gg.someone_in_front(s.log[-1][0])
    s.boxes = [close, L]                       # comes back: the second starts over
    s.step(5)
    assert not s.gg.someone_in_front(s.log[-1][0])
    s.step(10)
    assert s.gg.someone_in_front(s.log[-1][0])

    dwarfed = [(260, 100, 380, 270), (240, 0, 640, 360)]      # central, but tiny next to someone at the side
    for boxes in ([small], [L], dwarfed):                     # too far / off to the side / not eligible
        s = Sim(boxes)
        s.until(3.0)
        assert not s.gg.someone_in_front(s.log[-1][0]), boxes


# 13. Off switch
def test_off_switch():
    old = os.environ.pop("VRCHAT_GROUP_GAZE", None)
    try:
        assert group_gaze_enabled(), "on by default"
        for value, want in (("false", False), ("0", False), ("no", False), ("FALSE", False),
                            ("true", True), ("1", True)):
            os.environ["VRCHAT_GROUP_GAZE"] = value
            assert group_gaze_enabled() is want, value
    finally:
        os.environ.pop("VRCHAT_GROUP_GAZE", None)
        if old is not None:
            os.environ["VRCHAT_GROUP_GAZE"] = old
    assert ROLES == {"heard": 1, "addressed": 2, "answering": 3}


# 14. Nothing fed yet, calls in any order: never raises
def test_safe_on_empty():
    gg = GroupGaze(PersonTracker())
    gg.reply_done(0.0)
    gg.sentence(0.0, 5.0)
    gg.sentence(0.0, None)
    assert not gg.someone_in_front(0.0) and not gg.glancing
    for role in ("heard", "addressed", "answering", "nonsense"):
        assert gg.look_at("x", 0.3, W, 0.0, role) is None and gg.look_at("x", None, W, 0.0, role) is None
    assert gg.look_at(None, None, 0.0, 0.0) is None
    assert gg.target(0.0, 0.0, 0.0) is None and gg.target(1.0, W, H, speaking=True) is None
    gg.tracker.update([(300, 100, 330, 200), (0, 300, 400, 340)], 2.0, W)   # nobody eligible: the tracker decides
    assert gg.target(2.0, 0.0, 0.0) is not None
    assert gg.eligible() == [] and gg.target(2.1, W) is not None


def main():
    tests = [test_same_as_tracker_alone, test_far_box_ignored, test_answering_beats_addressed,
             test_min_hold_and_pending_request, test_bind_distance, test_binding_reused,
             test_unknown_answering_holds, test_listening_glances, test_no_glance_when,
             test_sentence_lookback, test_partner_lost, test_someone_in_front, test_off_switch,
             test_safe_on_empty]
    for test in tests:
        test()
        print(f"{test.__name__[5:].replace('_', ' ')} OK")
    print("\nALL GROUP-GAZE CHECKS PASSED")


if __name__ == "__main__":
    main()
