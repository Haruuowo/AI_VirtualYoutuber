"""Brain-only restart: a --resume brain gets the last launch's flags back (no deaf statue)."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import platforms.vrchat.vrchat_luna as vl  # noqa: E402

p = Path(tempfile.mkdtemp()) / "last.json"

# Bare --resume with nothing saved -> the standard VR + ears flags
assert vl.resolve_launch_flags(["--resume"], p) == ["--resume", "--vr", "--listen"]

# A normal launch is remembered and reused, values included; explicit flags are kept
launch = ["--vr", "--listen", "--world-ears", "CABLE-B Output", "--chill"]
assert vl.resolve_launch_flags(launch, p) == launch
got = vl.resolve_launch_flags(["--resume"], p)
assert got == ["--resume"] + launch, got
got = vl.resolve_launch_flags(["--vr", "--listen", "--resume"], p)
assert got.count("--vr") == 1 and got.count("--listen") == 1 and "CABLE-B Output" in got, got

# A desktop launch stays desktop on resume; --list-devices never overwrites the saved launch
vl.resolve_launch_flags(["--listen"], p)
vl.resolve_launch_flags(["--list-devices"], p)
assert vl.resolve_launch_flags(["--resume"], p) == ["--resume", "--listen"]
print("resume flags OK")
print("\nALL RESTART CHECKS PASSED")
