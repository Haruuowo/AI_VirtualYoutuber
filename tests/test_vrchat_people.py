"""Who is around her: names, bodies and voices tied together as well as the evidence allows (no VRChat).

Angles are degrees to her right. `sight(id, angle)` is one body in her view this frame (angle from
where her head points); a nametag read over a body ties a name to it; the head radar gives the
nearest head, in view or not.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("VRCHAT_GROUP_TALK", None)
from platforms.vrchat import people  # noqa: E402
from platforms.vrchat.head_radar import Fix  # noqa: E402
from platforms.vrchat.people import Circle, Sight, call_name  # noqa: E402

DT = 0.2


def radar(yaw, dist=1.2, sure=True):
    return Fix(right=0.0, up=0.0, forward=0.0, distance=dist, yaw_deg=yaw, pitch_deg=-5.0,
               head_radius=0.1, error=0.0, sensors=6, sure=sure)


def room(*guests, kai=True):
    c = Circle("Kai")
    c.sync(list(guests), kai, 0.0)
    return c


def watch(c, t, bodies, frames=1, head_yaw=0.0, fix=None, turning=False):
    """Feed `frames` perception frames of the same bodies ({track id: angle}). Returns the time after."""
    for _ in range(frames):
        c.frame(t, [Sight(i, a, True) for i, a in bodies.items()], set(bodies) | c.tied_ids(), head_yaw,
                radar=fix, turning=turning)
        t = round(t + DT, 6)
    return t


# 1. The room: Kai (her creator) and the guests the log names; a guest who leaves is forgotten
c = room("Mika", "sea biscuit fda7")
assert [p.name for p in c.present()] == ["Kai", "Mika", "sea biscuit fda7"] and c.size == 3
c.sync(["Mika"], True, 5.0)
assert [p.name for p in c.present()] == ["Kai", "Mika"] and c.get("sea biscuit fda7") is None
c.sync(["Mika"], False, 6.0)
assert c.get("Kai") is None and c.size == 1
print("the room follows who joins and leaves OK")

# 2. A nametag read over a body ties that name to that body, and to no other
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -20.0, 2: 0.0, 3: 21.0}, frames=2)
assert c.ties() == {}, "three bodies, no names yet"
c.tag("Mika", -19.0, t)
c.tag("Kai", 1.0, t)
assert c.ties() == {"mika": 1, "kai": 2}
c.tag("Rob", 11.0, t)                       # a tag half way between two bodies names neither
assert "rob" not in c.ties()
t = watch(c, t, {1: -20.0, 2: 0.0, 3: 21.0}, frames=6)
assert c.ties() == {"mika": 1, "kai": 2, "rob": 3}, "two of three are named: the third body is the third person"
assert c.get("Rob").tie == "only"
c.tag("Rob", -20.0, t)                      # a later tag that contradicts a guess wins
assert c.ties()["rob"] == 1 and "mika" not in c.ties()
c = room("Mika")
t = watch(c, 0.0, {1: 0.0, 2: 14.0}, frames=2)       # two people nearly one behind the other
c.tag("Mika", 8.0, t)
assert c.ties() == {}, "a tag that could be either's names neither"
c.tag("Mika", 13.0, t)
assert c.ties() == {"mika": 2}
print("nametags tie names to bodies; the last unnamed body is the last unnamed person OK")

# 3. The detector renumbers a body (head-only box, a dropout): the name stays on the body in that
#    place, and never moves to the neighbour 19 degrees (about 110 px) away
c = room("Mika")
t = watch(c, 0.0, {1: -10.0, 2: 9.0}, frames=2)
c.tag("Kai", -10.0, t)
c.tag("Mika", 9.0, t)
t = watch(c, t, {2: 9.0}, frames=7)                       # Kai's box drops out...
assert c.ties()["kai"] == 1 and c.place(c.get("Kai"), t).kind == "remembered"
t = watch(c, t, {2: 9.0, 7: -9.0}, frames=2)              # ...and comes back under a new number
assert c.ties() == {"kai": 7, "mika": 2} and c.place(c.get("Kai"), t).kind == "seen"
t = watch(c, t, {7: -9.0}, frames=3)                      # Mika drops out; a NEW box appears between them
t = watch(c, t, {7: -9.0, 8: 1.0}, frames=3)
assert c.ties()["mika"] == 2, "a box 8 degrees from where she stood, and as near to Kai, is not taken for her"
t = watch(c, t, {7: -9.0, 9: 10.5}, frames=2)
assert c.ties()["mika"] == 9
# both drop out; only the neighbour's box returns: Kai's name does not move onto it
t = watch(c, t, {}, frames=10)
t = watch(c, t, {11: 10.0}, frames=3)
assert c.ties().get("kai") == 7 and c.ties()["mika"] == 11, c.ties()
assert c.place(c.get("Kai"), t).kind == "remembered"
t = watch(c, t, {11: 10.0}, frames=50)                    # ten seconds unseen: no place is claimed for him
assert c.place(c.get("Kai"), t).kind == "unknown" and "kai" not in c.ties()
print("a renumbered body keeps its name; a neighbour never inherits it OK")

# 4. Her own body turning slides everybody by the same angle: remembered places move with the people
#    she can still see, so the right name is waiting when a hidden body shows again
c = room("Mika")
t = watch(c, 0.0, {1: -12.0, 2: 10.0}, frames=2)
c.tag("Kai", -12.0, t)
c.tag("Mika", 10.0, t)
t = watch(c, t, {2: 10.0}, frames=2)                      # Kai's box is out when she starts to turn
for step in range(1, 6):                                  # she turns 20 degrees to her left: all slide right
    t = watch(c, t, {2: 10.0 + 4.0 * step}, turning=True)
assert abs(c.get("Kai").bearing - 8.0) < 1.5, c.get("Kai").bearing
t = watch(c, t, {2: 30.0, 5: 8.0}, frames=2)
assert c.ties() == {"kai": 5, "mika": 2}
# ...but with nobody in view to measure the turn by, remembered places are dropped, not guessed
c = room("Mika")
t = watch(c, 0.0, {1: -12.0, 2: 10.0}, frames=2)
c.tag("Kai", -12.0, t)
c.tag("Mika", 10.0, t)
t = watch(c, t, {}, frames=3, turning=True)
t = watch(c, t, {5: -12.0, 6: 10.0}, frames=3)
assert c.ties() == {}, "after a blind turn she does not pretend to know who is who"
print("places follow her own turns, and are dropped after a blind one OK")

# 5. The radar: the nearest head, exactly, also when it is not in her view
c = room("Mika")
t = watch(c, 0.0, {1: 5.0}, frames=2)
c.tag("Mika", 5.0, t)
t = watch(c, t, {1: 5.0}, frames=2, fix=radar(-105.0, 0.9))    # Mika is in view; a head 105 deg to her left
kai = c.get("Kai")
assert c.place(kai, t).kind == "radar" and abs(c.place(kai, t).bearing + 105.0) < 0.1, "the only person it can be"
assert c.place(kai, t).distance == 0.9 and c.place(kai, t).track_id is None
# her head turned 30 degrees left: the same head reads 75 left of her head, still 105 left of her body
t = watch(c, t, {1: 35.0}, head_yaw=30.0, fix=radar(-75.0, 0.9))
assert abs(c.place(kai, t).bearing + 105.0) < 0.1
# two people unaccounted for: the head could be either, so it is nobody's
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: 5.0}, frames=2)
c.tag("Mika", 5.0, t)
t = watch(c, t, {1: 5.0}, frames=2, fix=radar(-105.0, 0.9))
assert c.place(c.get("Kai"), t).kind == "unknown" and c.place(c.get("Rob"), t).kind == "unknown"
# sensors that disagree (two heads at once) are not used
c = room("Mika")
t = watch(c, 0.0, {1: 5.0}, frames=2)
c.tag("Mika", 5.0, t)
t = watch(c, t, {1: 5.0}, frames=2, fix=radar(-105.0, 0.9, sure=False))
assert c.place(c.get("Kai"), t).kind == "unknown"
# the radar head walks into her view: the body that appears there is the same person
c = room("Mika")
t = watch(c, 0.0, {1: 25.0}, frames=2)
c.tag("Mika", 25.0, t)
for yaw in (-100.0, -80.0, -60.0, -45.0, -30.0):
    t = watch(c, t, {1: 25.0}, fix=radar(yaw, 1.0))
t = watch(c, t, {1: 25.0, 4: -24.0}, frames=2, fix=radar(-24.0, 1.0))
assert c.ties() == {"mika": 1, "kai": 4} and c.get("Kai").tie == "radar"
# the nearest head jumps to someone else (40 degrees in one step): the name does not jump with it
t = watch(c, t, {1: 25.0}, frames=2, fix=radar(110.0, 1.4))
assert c.get("Kai").bearing < 0.0 and c.radar_owner() is None
print("the radar places the one person not in view, and nobody when it could be two OK")

# 6. Who spoke: a name, a voice letter, or nobody she can tell
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -20.0, 2: 21.0}, frames=2)
c.tag("Mika", -20.0, t)
h = c.heard("Mika", t, to_her=True)
assert h.person.name == "Mika" and h.place.kind == "seen" and h.place.track_id == 1 and h.how == "name"
h = c.heard("Kai", t, to_her=True)                         # his microphone: certainly him, wherever he is
assert h.person.host and h.place.kind == "unknown"
h = c.heard("Someone nearby", t, to_her=True)
assert h.person is None and h.place.kind == "unknown" and h.how == "unknown"
h = c.heard("Someone nearby (voice A)", t, to_her=True)
assert h.person is not None and h.person.name == "" and h.place.kind == "unknown" and h.how == "voice"
assert c.heard("Someone nearby (voice A)", t + 5, to_her=False).person is h.person, "the same voice, the same entry"
assert c.heard("Dana", t, to_her=True).person is None, "a name that is not in the room is nobody"
assert c.get("Mika").to_her_ts == t and c.get("Rob").spoke_ts < 0
assert c.size == 3, "a voice letter is one of the guests, not an extra person"
print("a heard line is tied to a person only when the label says who OK")

# 7. Which side a voice came from (her two ears), used only where it settles who it was
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -25.0, 2: 0.0, 3: 24.0}, frames=2)
c.tag("Kai", 0.0, t)
h = c.heard("Someone nearby", t, to_her=True, side=-1)     # from her left: the one guest-sized body there
assert h.person is None and h.place.kind == "seen" and h.place.track_id == 1 and h.how == "side"
h = c.heard("Someone nearby", t, to_her=True, side=+1)
assert h.place.track_id == 3
c.tag("Rob", 24.0, t)
assert c.heard("Someone nearby", t, to_her=True, side=+1).person.name == "Rob", "and the name, when that body has one"
t = watch(c, t, {1: -25.0, 2: 0.0}, frames=20)             # Rob walked off: not everyone is accounted for
assert c.heard("Someone nearby", t, to_her=True, side=-1).place.kind == "unknown", \
    "one guest is somewhere unseen: the voice from the left may be theirs"
t = watch(c, t, {1: -25.0, 2: 0.0}, frames=2, fix=radar(100.0, 1.1))   # ...the radar finds a head to her right
h = c.heard("Someone nearby", t, to_her=True, side=+1)
assert h.place.kind == "radar" and abs(h.place.bearing - 100.0) < 0.1, h
h = c.heard("Someone nearby", t, to_her=True, side=-1)
assert h.place.kind == "seen" and h.place.track_id == 1
c2 = room("Mika", "Rob")
t2 = watch(c2, 0.0, {1: 15.0, 2: 0.0, 3: 30.0}, frames=2)
c2.tag("Kai", 0.0, t2)
assert c2.heard("Someone nearby", t2, to_her=True, side=+1).place.kind == "unknown", "two bodies on that side"
assert c2.heard("Someone nearby", t2, to_her=True, side=-1).place.kind == "unknown", "and nobody on the other"
print("the side a voice came from picks a body only when it leaves one candidate OK")

# 7b. Which body is Kai's: his own microphone says WHEN he speaks, her ears say from which side.
#     The one person on that side is him; never when it could be two, never onto a named guest
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -25.0, 2: 0.0, 3: 24.0}, frames=3)
assert c.host_spoke(-1, t) == "tied" and c.ties() == {"kai": 1} and c.get("Kai").tie == "voice"
assert c.host_spoke(-1, t + 5) == "confirmed"
assert c.host_spoke(0, t) == "" and c.host_spoke(None, t) == "", "no clear side: nothing"
t = watch(c, t, {1: -25.0, 2: 0.0, 3: 24.0}, frames=5)
assert c.heard("Kai", t, to_her=True).place.track_id == 1, "his next line is tied to his own body"
# his body is renumbered by the detector: still his, and still only on his voice's word
t = watch(c, t, {2: 0.0, 3: 24.0}, frames=4)
t = watch(c, t, {2: 0.0, 3: 24.0, 8: -24.0}, frames=3)
assert c.ties()["kai"] == 8 and c.get("Kai").by_voice
# not confirmed again: after a while it is nobody's (he may have walked off, people may have swapped)
t0 = t
t = watch(c, t, {2: 0.0, 3: 24.0, 8: -24.0}, frames=int((people.VOICE_TIE_S - 8.0) / DT))
assert c.ties().get("kai") == 8
c.host_spoke(-1, t)                                   # confirmed in time: the clock starts again
t = watch(c, t, {2: 0.0, 3: 24.0, 8: -24.0}, frames=int((people.VOICE_TIE_S - 2.0) / DT))
assert c.ties().get("kai") == 8
t = watch(c, t, {2: 0.0, 3: 24.0, 8: -24.0}, frames=20)
assert "kai" not in c.ties(), "it decays"
# a nametag read is better evidence and does not decay
c.tag("Kai", -24.0, t)
t = watch(c, t, {2: 0.0, 3: 24.0, 8: -24.0}, frames=int(2 * people.VOICE_TIE_S / DT))
assert c.ties()["kai"] == 8 and not c.get("Kai").by_voice
# two people on that side, or the one there has a guest's name: no claim, the guess she had stays
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -30.0, 2: -14.0, 3: 24.0}, frames=3)
assert c.host_spoke(-1, t) == "" and c.ties() == {}, "two bodies on her left"
c.tag("Rob", 24.0, t)
assert c.host_spoke(+1, t) == "" and c.ties() == {"rob": 3}, "that body is Rob's"
c.tag("Kai", -30.0, t)
t = watch(c, t, {1: -30.0, 3: 24.0, 5: 0.0}, frames=3)     # his tag says left; a voice "from the middle" is no side
assert c.host_spoke(0, t) == "" and c.ties()["kai"] == 1
# his name is on a body she can SEE elsewhere: one contrary reading is not enough, two in a row are
c = room("Mika")
t = watch(c, 0.0, {1: -25.0, 2: 24.0}, frames=3)
c.host_spoke(-1, t)
assert c.ties() == {"kai": 1}
assert c.host_spoke(+1, t + 2) == "pending" and c.ties()["kai"] == 1
assert c.host_spoke(-1, t + 4) == "confirmed"
assert c.host_spoke(+1, t + 6) == "pending", "the count started over"
assert c.host_spoke(+1, t + 9) == "tied" and c.ties() == {"kai": 2}, "they swapped places"
# beside her, out of view: the head her sensors feel on that side is his
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -10.0, 2: 5.0}, frames=3, fix=radar(100.0, 0.9))
assert c.place(c.get("Kai"), t).kind == "unknown", "two bodies with no names and a head: it could be anyone's"
assert c.host_spoke(+1, t) == "radar"
assert c.place(c.get("Kai"), t).kind == "radar" and abs(c.place(c.get("Kai"), t).bearing - 100.0) < 0.1
c2 = Circle("Kai")
c2.sync(["Mika"], False, 0.0)
assert c2.host_spoke(-1, 0.0) == "", "he is not in the room"
# three people in the room but she can only account for two: he may be the one she cannot see
c = room("Mika", "Rob")
t = watch(c, 0.0, {1: -25.0, 2: 10.0}, frames=3)
assert c.host_spoke(-1, t) == "" and c.ties() == {}, "the body on her left may be a guest's, with Kai further round"
print("Kai's body is the one person on the side his own voice came from, and that wears off OK")

# 8. What to call someone: VRChat's four-character tag at the end of a new account's name is not said
assert call_name("FaN514 5f16") == "FaN514" and call_name("sea biscuit fda7") == "sea biscuit"
assert call_name("Mika") == "Mika" and call_name("Kai") == "Kai" and call_name("dead beef") == "dead beef"
assert call_name("a1b2") == "a1b2" and call_name("") == "" and call_name("Someone nearby") == "Someone nearby"
print("names are said without VRChat's account tag OK")

# 9. Nothing here is kept: no file, and a guest who leaves takes their entry with them
assert not [n for n in dir(people) if n.lower().startswith(("save", "dump", "write"))]
src = Path(people.__file__).read_text(encoding="utf-8")
assert "open(" not in src and "json" not in src and "pickle" not in src, "the circle lives in memory only"
os.environ["VRCHAT_GROUP_TALK"] = "false"
assert not people.enabled()
os.environ.pop("VRCHAT_GROUP_TALK")
assert people.enabled()
print("memory only, and an off switch OK")

print("\nALL PEOPLE CHECKS PASSED")
