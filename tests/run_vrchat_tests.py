"""
Runs every offline Luna/VRChat test suite (no VRChat, no audio device, no API calls).

    python tests/run_vrchat_tests.py

For the live grounding check that DOES call Groq, run scripts/eval_hallucination.py separately.
"""
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITES = ["test_phase1.py"] + sorted(p.name for p in HERE.glob("test_vrchat_*.py"))


def main() -> int:
    failed = []
    for name in SUITES:
        t0 = time.time()
        proc = subprocess.run([sys.executable, str(HERE / name)], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300)
        ok = proc.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {name}  ({time.time() - t0:.1f}s)")
        if not ok:
            failed.append(name)
            print("\n".join(("    " + line) for line in (proc.stdout + proc.stderr).strip().splitlines()[-15:]))
    print(f"\n{len(SUITES) - len(failed)}/{len(SUITES)} suites passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
