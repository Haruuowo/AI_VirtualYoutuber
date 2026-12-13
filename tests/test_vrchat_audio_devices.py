"""VB-Cable found even after Windows renames it (no audio hardware needed)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna.audio_devices import find_output_device, vb_cable_mic_name  # noqa: E402


def dev(name, ins=0, outs=0):
    return {"name": name, "max_input_channels": ins, "max_output_channels": outs}


CLASSIC = [dev("Microphone Array (Realtek(R) Audio)", ins=2), dev("Headphones (Realtek(R) Audio)", outs=2),
           dev("CABLE Input (VB-Audio Virtual Cable)", outs=2), dev("CABLE Output (VB-Audio Virtual Cable)", ins=2)]
# What this PC shows today: re-enumerated "2-" cable, MME names cut at 31 chars, VB-Audio Point alongside
RENAMED = [dev("Microphone Array (Realtek(R) Au", ins=2), dev("CABLE Output (2- VB-Audio Virtu", ins=16),
           dev("Headphones (Realtek(R) Audio)", outs=2), dev("CABLE In 16 Ch (2- VB-Audio Vir", outs=16),
           dev("Speakers (2- VB-Audio Virtual C", outs=16), dev("Output (VB-Audio Point)", outs=16),
           dev("CABLE Output (2- VB-Audio Virtual Cable)", ins=2), dev("CABLE Output (VB-Audio Point)", ins=16)]

# 1. Classic names: unchanged behaviour
assert find_output_device("CABLE Input", CLASSIC) == (2, "CABLE Input (VB-Audio Virtual Cable)")
assert vb_cable_mic_name(CLASSIC) == "CABLE Output (VB-Audio Virtual Cable)"
print("classic names OK")

# 2. Renamed cable: 'CABLE Input' -> its 'Speakers' endpoint (not headphones, not VB-Audio Point)
assert find_output_device("CABLE Input", RENAMED) == (4, "Speakers (2- VB-Audio Virtual C")
assert vb_cable_mic_name(RENAMED) == "CABLE Output (2- VB-Audio Virtual Cable)", "full, untruncated name"
print("renamed cable OK")

# 3. Only the 16-channel endpoint left -> still the cable
only16 = [d for d in RENAMED if not d["name"].startswith("Speakers")]
assert find_output_device("CABLE Input", only16)[1].startswith("CABLE In 16 Ch")
print("16-channel fallback OK")

# 4. Other queries keep plain substring matching; nothing found -> None
assert find_output_device("Headphones", RENAMED) == (2, "Headphones (Realtek(R) Audio)")
assert find_output_device("Speakers", RENAMED)[0] == 4
assert find_output_device("CABLE Input", [dev("Headphones", outs=2)]) == (None, None)
assert find_output_device("", RENAMED) == (None, None)
assert vb_cable_mic_name([dev("Microphone", ins=2)]) is None
print("plain matching OK")

print("\nALL AUDIO DEVICE TESTS PASSED")


# ── Her VRChat's real mic, read from its log: warn when it isn't VB-Cable ──
import io  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402

import platforms.vrchat.vrchat_luna as vl  # noqa: E402
from luna.audio_devices import is_vb_cable_mic  # noqa: E402
from platforms.vrchat.world_watcher import RE_MIC  # noqa: E402

line = "2026.12.03 21:42:32 Debug      -  uSpeak: SetInputDevice 0 (3 total) 'Microphone Array (Realtek(R) Audio)'"
assert RE_MIC.search(line).group(1) == "Microphone Array (Realtek(R) Audio)"
assert is_vb_cable_mic("CABLE Output (2- VB-Audio Virtual Cable)") and is_vb_cable_mic("CABLE Output (VB-Audio Virtual Cable)")
assert not is_vb_cable_mic("Microphone Array (Realtek(R) Audio)") and not is_vb_cable_mic("CABLE Output (VB-Audio Point)")

luna = object.__new__(vl.LunaInVRChat)
out = io.StringIO()
with redirect_stdout(out):
    assert not luna._check_luna_mic("Microphone Array (Realtek(R) Audio)")
    assert not luna._check_luna_mic("Microphone Array (Realtek(R) Audio)")  # same device: no repeat
first = out.getvalue()
assert first.count("broadcasts YOUR voice") == 1 and "Settings > Audio > Microphone" in first, first
out = io.StringIO()
with redirect_stdout(out):
    assert luna._check_luna_mic("CABLE Output (2- VB-Audio Virtual Cable)")
assert "reaches VRChat again" in out.getvalue()
print("wrong-mic warning OK")
