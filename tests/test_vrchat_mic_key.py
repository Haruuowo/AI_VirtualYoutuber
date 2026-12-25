"""Her talk key (platforms/vrchat/mic_key.py) against a pretend VRChat microphone in both of VRChat's
mic modes. No VRChat, no audio, no real waiting: time is a number the pretend VRChat counts."""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platforms.vrchat import mic_key as mk  # noqa: E402


class PretendVRChat:
    """VRChat's microphone as its OSC documentation describes it.
    ptt:    open only while the key is held (1 = held).
    toggle: every press (0 -> 1) flips mute; letting go does nothing.
    It reports her mute state only when it CHANGES, a little later (`report_delay`), like the real thing."""

    def __init__(self, mode, muted, known, report_delay=0.05, lose_first_press=False, stuck_report=None):
        self.mode, self.muted, self.key, self.now = mode, muted, 0, 0.0
        self.reported = muted if known else None
        self.report_delay, self.pending, self.sent = report_delay, [], []
        self.lose, self.stuck = lose_first_press, stuck_report

    def send(self, v):
        self.sent.append(v)
        if self.lose and v == 1:
            self.lose = False
            return
        was = self.muted
        if self.mode == "ptt":
            self.muted = v == 0
        elif v == 1 and self.key == 0:
            self.muted = not self.muted
        self.key = v
        if self.muted != was:
            self.pending.append((self.now + self.report_delay, self.muted))

    def report(self):
        if self.stuck is not None:
            return self.stuck
        while self.pending and self.pending[0][0] <= self.now:
            self.reported = self.pending.pop(0)[1]
        return self.reported

    async def sleep(self, s):
        self.now += max(0.0, s)

    def clock(self):
        return self.now


def key_for(vrc, **kw):
    return mk.MicKey(vrc.send, vrc.report, sleep=vrc.sleep, clock=vrc.clock, log=lambda *_: None, **kw)


async def reply(vrc, mic, sentences=2, synth_s=0.6):
    """One reply the way vrchat_luna.py speaks it. True if every sentence was heard from start to end."""
    heard = []
    await mic.open()
    for _ in range(sentences):
        await vrc.sleep(synth_s)        # the sentence is being synthesized
        await mic.verify()              # ...and is about to play
        heard.append(not vrc.muted)
        await vrc.sleep(0.8)            # playing
        heard.append(not vrc.muted)
    await mic.close()
    return all(heard)


async def replies(vrc, mic, n=4, **kw):
    out = []
    for _ in range(n):
        out.append(await reply(vrc, mic, **kw))
        await vrc.sleep(3.0)            # Kai talks
    return out


async def main():
    # ── 1. Push to Talk: held for the whole reply, let go after it ────────────────────────────────
    vrc = PretendVRChat("ptt", muted=True, known=True)
    mic = key_for(vrc)
    assert await replies(vrc, mic) == [True] * 4
    assert vrc.sent == [1, 0] * 4, vrc.sent
    assert vrc.muted, "between replies her mic is closed again"
    vrc = PretendVRChat("ptt", muted=True, known=False)     # a fresh start: VRChat has not reported yet
    assert await replies(vrc, key_for(vrc)) == [True] * 4 and vrc.sent == [1, 0] * 4
    print("push to talk OK")

    # ── 2. Toggle, mic open (what happened on 2026-12-25): she must not mute herself ──────────────
    vrc = PretendVRChat("toggle", muted=False, known=True)
    mic = key_for(vrc)
    assert await replies(vrc, mic) == [True] * 4, "every reply is heard, not every other one"
    assert vrc.sent == [], f"an open mic is left alone, but she sent {vrc.sent}"
    assert not vrc.muted
    # the same after a fresh brain start, before VRChat has reported anything
    vrc = PretendVRChat("toggle", muted=False, known=False)
    mic = key_for(vrc)
    assert await replies(vrc, mic) == [True] * 4, "the first reply is rescued before its audio starts"
    assert mic.fixes == 1 and not vrc.muted
    print("toggle, mic open OK")

    # ── 3. Toggle, mic muted: one press opens it, and it stays open ───────────────────────────────
    for known in (True, False):
        vrc = PretendVRChat("toggle", muted=True, known=known)
        mic = key_for(vrc)
        assert await replies(vrc, mic) == [True] * 4, known
        assert vrc.sent == [1, 0], (known, vrc.sent)
        assert mic.fixes == 0 and not vrc.muted
    print("toggle, mic muted OK")

    # ── 4. VRChat is slow to report: a stale "muted" must not be acted on ─────────────────────────
    vrc = PretendVRChat("toggle", muted=True, known=True, report_delay=0.25)
    mic = key_for(vrc)
    assert await reply(vrc, mic, synth_s=0.0), "heard"
    assert vrc.sent == [1, 0], f"no second press on old news, but she sent {vrc.sent}"
    print("slow report OK")

    # ── 5. A press VRChat never saw (Push to Talk): pressed again before the audio ────────────────
    vrc = PretendVRChat("ptt", muted=True, known=True, lose_first_press=True)
    mic = key_for(vrc)
    assert await reply(vrc, mic) and mic.fixes == 1
    assert vrc.sent == [1, 0, 1, 0] and vrc.muted
    print("lost press OK")

    # ── 6. A report that never changes: she gives up after MAX_FIXES, and still lets go ───────────
    vrc = PretendVRChat("ptt", muted=True, known=True, stuck_report=True)
    mic = key_for(vrc)
    await reply(vrc, mic, sentences=5)
    assert mic.fixes == mk.MAX_FIXES, mic.fixes
    assert vrc.sent[-1] == 0 and not mic.held
    await reply(vrc, mic)
    assert mic.fixes == 2 * mk.MAX_FIXES, "the limit is per reply"
    # no report at all: exactly the old press and release
    vrc = PretendVRChat("toggle", muted=False, known=False, stuck_report=None)
    vrc.report = lambda: None
    mic = key_for(vrc)
    await replies(vrc, mic, n=2)
    assert vrc.sent == [1, 0, 1, 0] and mic.fixes == 0
    print("bad reports OK")

    # ── 7. Off switch: VRCHAT_MIC_CHECK=false is the old behaviour, wrong in Toggle mode ──────────
    vrc = PretendVRChat("toggle", muted=False, known=True)
    assert await replies(vrc, key_for(vrc, check=False)) == [False, True, False, True], "the bug, kept behind the switch"
    assert vrc.sent == [1, 0] * 4
    vrc = PretendVRChat("ptt", muted=True, known=True)
    assert await replies(vrc, key_for(vrc, check=False)) == [True] * 4 and vrc.sent == [1, 0] * 4
    os.environ.pop("VRCHAT_MIC_CHECK", None)
    assert mk.enabled() is True
    os.environ["VRCHAT_MIC_CHECK"] = "false"
    assert mk.enabled() is False
    vrc = PretendVRChat("toggle", muted=False, known=True)
    await reply(vrc, key_for(vrc))
    assert vrc.sent == [1, 0], "with no check given, the setting decides"
    os.environ.pop("VRCHAT_MIC_CHECK", None)
    print("off switch OK")

    # ── 8. Trouble: a send or a report that raises never stops her talking ────────────────────────
    def boom(*_):
        raise OSError("socket gone")
    vrc = PretendVRChat("ptt", muted=True, known=True)
    mic = mk.MicKey(boom, boom, sleep=vrc.sleep, clock=vrc.clock, log=lambda *_: None)
    await mic.open()
    await mic.verify()
    await mic.close()
    assert not mic.held
    # two presses in a row are always a release apart, far enough for VRChat to see both
    vrc = PretendVRChat("toggle", muted=False, known=False)
    times = []
    orig = vrc.send
    vrc.send = lambda v: (times.append((vrc.now, v)), orig(v))[1]
    await reply(vrc, key_for(vrc))
    assert [v for _, v in times] == [1, 0, 1, 0]
    assert times[2][0] - times[1][0] >= mk.TAP_GAP_S - 1e-9, "release and press again must not land in one VRChat frame"
    print("trouble OK")

    print("\nALL MIC KEY CHECKS PASSED")


asyncio.run(main())
