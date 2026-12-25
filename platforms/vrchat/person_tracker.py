"""
Lock-on person tracking for Luna's eyes.

YOLO gives boxes per frame with no identity. PersonTracker links them into tracks (IDs) across
frames, accounting for her own head turning (the whole scene slides sideways in her camera), and
keeps her LOCKED on one person: someone walking past or stepping in front doesn't steal her
attention. If the locked person disappears for longer than `lose_after_s` she picks someone new
(the closest, most central). No extra dependencies (Ultralytics' tracker would pip-install `lap`).

Her own BODY turning slides the whole scene too, by more than a head turn and without a known
angle. Two rules keep the lock through it: while she is turning (`turning=True`) a box may move
much further between frames, and when she knows of one person and sees one box, it is that person.

Always on (the old biggest-box-each-frame mode and VRCHAT_LOCK_ON were removed). Group gaze on
top of it has its own switch: VRCHAT_GROUP_GAZE=false.

The numbers are not people: on real avatars the detector keeps dropping and re-finding the same
body. eye_contact.py decides when a new number is her person again (`adopt`) and asks for her
person to be remembered longer than anyone else (`keep_id`); VRCHAT_EYE_CONTACT=false turns both off.
"""
from __future__ import annotations

from dataclasses import dataclass, field

Box = tuple[float, float, float, float]  # x1, y1, x2, y2 (pixels)


def _iou(a: Box, b: Box) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _area(b: Box) -> float:
    return max(1.0, (b[2] - b[0]) * (b[3] - b[1]))


@dataclass
class Track:
    id: int
    box: Box
    last_seen: float
    hits: int = 1
    vx: float = 0.0          # centre velocity, px/s (smoothed)
    seen_now: bool = True    # matched in the latest frame
    first_seen: float = field(default=0.0)

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2.0


class PersonTracker:
    def __init__(self, lose_after_s: float = 2.0, forget_after_s: float = 3.0, max_jump: float = 0.22,
                 turn_jump: float = 0.6, lone_gap_s: float = 1.5):
        self.lose_after_s = lose_after_s      # locked person unseen this long -> pick someone else
        self.forget_after_s = forget_after_s  # any track unseen this long is dropped
        self.max_jump = max_jump              # max centre move between frames, fraction of frame width
        self.turn_jump = turn_jump            # the same, while her own body is turning
        self.lone_gap_s = lone_gap_s          # "the one person she knows": seen at most this long ago
        self.tracks: list[Track] = []
        self.locked_id: int | None = None
        self.lock_changed = False             # True on the frame a new person was locked
        self.keep_id: int | None = None       # this track is remembered for keep_s instead (eye_contact.py)
        self.keep_s = 0.0
        self._next_id = 1
        self._last_t: float | None = None

    # ── association ────────────────────────────────────────────────────────

    def update(self, boxes: list, now: float, frame_w: float, shift_px: float = 0.0,
               turning: bool = False) -> list[Track]:
        """Feed one frame of detections. `shift_px` = how far the scene slid right since the last
        frame because her head turned left (+) / right (-). `turning` = her body is turning."""
        max_jump = self.turn_jump if turning else self.max_jump
        dt = 0.0 if self._last_t is None else max(0.0, min(1.0, now - self._last_t))
        self._last_t = now
        dets = [tuple(float(v) for v in b[:4]) for b in boxes]
        preds: list[Box] = []
        for tr in self.tracks:
            unseen = now - tr.last_seen
            move = shift_px + tr.vx * min(dt, 0.5) * (1.0 if unseen < 0.6 else 0.0)
            x1, y1, x2, y2 = tr.box
            preds.append((x1 + move, y1, x2 + move, y2))
            tr.seen_now = False

        pairs = []
        for ti, p in enumerate(preds):
            pcx, pa = (p[0] + p[2]) / 2.0, _area(p)
            for di, d in enumerate(dets):
                ratio = _area(d) / pa
                if not 0.45 < ratio < 2.2:
                    continue  # a much closer/farther body is a different person
                dist = abs((d[0] + d[2]) / 2.0 - pcx) / max(1.0, frame_w)
                iou = _iou(p, d)
                if iou < 0.1 and dist > max_jump:
                    continue
                pairs.append((iou + 0.5 * (1.0 - dist / max(max_jump, 1e-6)), ti, di))
        if not pairs and len(dets) == 1:
            # She knows of one person and sees one box of about that size: the same person, however
            # far the box moved. Losing them here meant 2 s of looking at nothing, then a "new" person.
            live = [ti for ti, tr in enumerate(self.tracks) if now - tr.last_seen < self.lone_gap_s]
            if len(live) == 1 and 0.45 < _area(dets[0]) / _area(preds[live[0]]) < 2.2:
                pairs.append((0.0, live[0], 0))
        used_t, used_d = set(), set()
        for _score, ti, di in sorted(pairs, reverse=True):
            if ti in used_t or di in used_d:
                continue
            used_t.add(ti); used_d.add(di)
            tr, d = self.tracks[ti], dets[di]
            gap = max(1e-3, now - tr.last_seen)
            new_cx = (d[0] + d[2]) / 2.0
            if gap < 0.6:
                residual = new_cx - (preds[ti][0] + preds[ti][2]) / 2.0  # what the prediction missed
                tr.vx = max(-frame_w, min(frame_w, tr.vx + 0.5 * residual / gap))
            else:
                tr.vx = 0.0
            tr.box, tr.last_seen, tr.seen_now = d, now, True
            tr.hits += 1
        for di, d in enumerate(dets):
            if di not in used_d:
                self.tracks.append(Track(self._next_id, d, now, first_seen=now))
                self._next_id += 1
        # Unmatched tracks keep their predicted (head-shifted) position so they can be re-found
        for ti, tr in enumerate(self.tracks[:len(preds)]):
            if not tr.seen_now:
                tr.box = preds[ti]
        self.tracks = [t for t in self.tracks if now - t.last_seen < (
            max(self.forget_after_s, self.keep_s) if t.id == self.keep_id else self.forget_after_s)]
        return self.tracks

    def adopt(self, person_id: int, track: Track) -> None:
        """`track` is the person known as `person_id` (the caller decided so): it takes over that
        number, and the stale track that carried it is dropped."""
        self.tracks = [t for t in self.tracks if t is track or t.id != person_id]
        track.id, track.hits = person_id, max(track.hits, 2)

    # ── lock-on ────────────────────────────────────────────────────────────

    def get(self, track_id: int | None) -> Track | None:
        return next((t for t in self.tracks if t.id == track_id), None)

    def target(self, now: float, frame_w: float) -> Track | None:
        """The person she's locked on, if visible this frame. Returns None (without switching) while
        the locked person is briefly hidden; picks someone new once they've been gone a while."""
        self.lock_changed = False
        locked = self.get(self.locked_id)
        if locked is not None and now - locked.last_seen < self.lose_after_s:
            return locked if locked.seen_now else None
        visible = [t for t in self.tracks if t.seen_now]
        if not visible:
            self.locked_id = None
            return None

        def appeal(t: Track) -> float:  # closest and most central
            off = abs(t.cx - frame_w / 2.0) / (frame_w / 2.0)
            return _area(t.box) * (1.0 - 0.5 * min(1.0, off))

        best = max(visible, key=appeal)
        self.locked_id, self.lock_changed = best.id, True
        return best

    def lock_nearest(self, offset_x: float, frame_w: float) -> int | None:
        """Lock onto the visible person closest to a screen offset (-1..1), e.g. a known speaker."""
        visible = [t for t in self.tracks if t.seen_now]
        if not visible:
            return None
        x = (offset_x + 1.0) * frame_w / 2.0
        self.locked_id = min(visible, key=lambda t: abs(t.cx - x)).id
        self.lock_changed = True
        return self.locked_id

    def any_live(self, now: float) -> bool:
        return any(now - t.last_seen < self.lose_after_s for t in self.tracks)
