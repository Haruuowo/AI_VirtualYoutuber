"""A sentence too long for the graphics card's voice memory is still spoken in her voice (no model, no audio)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from luna.rvc_infer.converter import embed_with_cpu_fallback  # noqa: E402


class Sess:
    def __init__(self, provider, fail=False):
        self.provider, self.fail, self.runs = provider, fail, 0

    def get_providers(self):
        return [self.provider, "CPUExecutionProvider"] if self.provider != "CPUExecutionProvider" else [self.provider]

    def run(self, outs, feeds):
        self.runs += 1
        if self.fail:
            raise RuntimeError("Non-zero status code returned while running Conv node. Name:'Conv_76' "
                               "Available memory of 1466112 is smaller than requested bytes of 44990464")
        return [np.full((1, 3, 768), 1.0 if self.provider == "CPUExecutionProvider" else 2.0, dtype=np.float32)]


x = np.zeros((1, 1, 16000), dtype=np.float32)
said, made = [], []

# 1. Normal sentence: the GPU answers, no CPU session is ever built
gpu, box = Sess("CUDAExecutionProvider"), [None]
out = embed_with_cpu_fallback(gpu, x, box, lambda: made.append(1) or Sess("CPUExecutionProvider"), said.append)
assert out[0, 0, 0] == 2.0 and box[0] is None and not made and not said

# 2. Long sentence: the GPU runs out of memory -> same input on the CPU, one line in the console
gpu = Sess("CUDAExecutionProvider", fail=True)
out = embed_with_cpu_fallback(gpu, x, box, lambda: made.append(1) or Sess("CPUExecutionProvider"), said.append)
assert out[0, 0, 0] == 1.0 and len(made) == 1 and len(said) == 1 and "CPU" in said[0]
cpu = box[0]
out = embed_with_cpu_fallback(gpu, x, box, lambda: made.append(1) or Sess("CPUExecutionProvider"), said.append)
assert len(made) == 1 and cpu.runs == 2, "the CPU session is built once and kept"

# 3. Already on the CPU: a failure there is a real error and is not hidden
only_cpu = Sess("CPUExecutionProvider", fail=True)
try:
    embed_with_cpu_fallback(only_cpu, x, [None], lambda: made.append(1), said.append)
    raise SystemExit("should have raised")
except RuntimeError:
    pass
assert len(made) == 1
print("ALL VOICE FALLBACK CHECKS PASSED")
