"""
Hear ONE program instead of the whole PC (Windows "process loopback", Windows 10 2004+).

Luna's world-ears used to record the default output device, so she also heard Discord calls, videos
and music and answered them. This captures only what Luna's own VRChat (--profile=1) plays: the
players around her avatar, nothing else on the PC. The tap sits AFTER the Volume Mixer slider, so a
muted program records as silence: her VRChat is turned down to 0.1% instead (inaudible to you) and
the recording is turned back up. VRCHAT_QUIET_VOLUME=0.001 sets that level (0.0002 to 0.02).

Switch (read in vrchat_luna.py): VRCHAT_WORLD_EARS=vrchat (default) | off (no world-ears at all).
The old "all" mode (everything the PC plays, Discord included) is gone; "all" now means "vrchat".

`world_ears_mode()` and `silence_fill()` are pure; the capture itself needs Windows + comtypes.
"""
from __future__ import annotations

import ctypes
import os
import sys
import time
from typing import Callable, Iterator

RATE = 48000
CHANNELS = 2


def _quiet_volume() -> float:
    try:
        v = float(os.getenv("VRCHAT_QUIET_VOLUME", "") or 0.001)
    except ValueError:
        v = 0.001
    return min(0.02, max(0.0002, v))


# A MUTED program records as pure silence, so Luna's VRChat is turned almost all the way down
# instead, and the recording is turned back up by the same amount. It was 1%, but Kai could still
# hear his own voice coming back from her VRChat; 0.1% is 20 dB quieter. The capture is 32-bit
# float, so nothing is lost by turning it up again.
QUIET_VOLUME = _quiet_volume()
# Not the full 100x: VRChat voices are loud, and at 100x a nearby player clipped badly
QUIET_GAIN = 0.5 / QUIET_VOLUME
CHUNK_S = 0.04  # one chunk every 40 ms, silence included


def world_ears_mode(value: str | None = None) -> str:
    """'vrchat' (only Luna's VRChat) or 'off'. Anything else, the removed 'all' included, is 'vrchat'."""
    v = (value if value is not None else os.getenv("VRCHAT_WORLD_EARS", "vrchat")).strip().lower()
    if v in ("off", "false", "0", "no", "none"):
        return "off"
    return "vrchat"


def silence_fill(got_bytes: int, idle_ticks: int, rate: int = RATE, channels: int = CHANNELS) -> int:
    """
    A silent program delivers NO packets at all, so the caller would never notice a sentence ended.
    Returns how many bytes of zeros to send for this tick: one tick's worth once the program has been
    quiet for two ticks in a row, and never in the middle of real audio (that would chop words up).
    """
    if got_bytes or idle_ticks < 2:
        return 0
    return int(CHUNK_S * rate) * 2 * channels


def keep_quiet(volume, mode: str | None = None) -> bool:
    """
    Keeps one Volume Mixer entry (pycaw SimpleAudioVolume of Luna's VRChat) inaudible to the user.
    'vrchat' ears: QUIET_VOLUME and un-muted, so it can still be recorded. Otherwise: muted, as before.
    Returns True if it had to change something.
    """
    if (mode or world_ears_mode()) == "vrchat":
        if volume.GetMute() or abs(volume.GetMasterVolume() - QUIET_VOLUME) > 0.4 * QUIET_VOLUME:
            volume.SetMasterVolume(QUIET_VOLUME, None)
            volume.SetMute(0, None)
            return True
        return False
    if not volume.GetMute():
        volume.SetMute(1, None)
        return True
    return False


def feed_luna_vrchat(on_audio: Callable[[bytes], None], say: Callable[[str], None] = print,
                     retry_s: float = 5.0):
    """Runs forever (own thread): hands Luna's VRChat audio to on_audio, waiting for her VRChat to (re)open."""
    told = ""
    while True:
        pid = find_luna_vrchat_pid()
        msg = ""
        if pid is None:
            msg = "[world-ears] Luna's VRChat isn't open yet: listening starts when it is."
        else:
            try:
                say(f"[world-ears] Hearing ONLY Luna's VRChat (pid {pid}), not Discord or the rest of your PC.")
                told = ""
                for pcm in capture_process(pid, gain=QUIET_GAIN):
                    on_audio(pcm)
                msg = "[world-ears] Luna's VRChat closed: waiting for it to come back."
            except Exception as e:  # old Windows, driver hiccup...
                msg = (f"[world-ears] Couldn't record Luna's VRChat ({e}). She can't hear other players' "
                       "voices right now; your microphone and the chatbox still work. Trying again.")
        if msg and msg != told:
            say(msg)
            told = msg
        time.sleep(retry_s)


def find_luna_vrchat_pid() -> int | None:
    """PID of Luna's VRChat (--profile=1). Never returns the user's own (--profile=0)."""
    try:
        import psutil
    except Exception:
        return None
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            if (proc.info["name"] or "").lower() != "vrchat.exe":
                continue
            cmd = " ".join(proc.info["cmdline"] or []).lower()
            if "--profile=1" in cmd and "--profile=0" not in cmd:
                return proc.pid
        except Exception:
            continue
    return None


def capture_process(pid: int, should_stop: Callable[[], bool] = lambda: False,
                    rate: int = RATE, channels: int = CHANNELS, gain: float = 1.0) -> Iterator[bytes]:
    """
    Yields 16-bit PCM chunks (~40 ms each, zeros while the program is quiet) of everything `pid` and
    its child processes play, made `gain` times louder (captured as float, so turning a program that
    was turned almost all the way down back up loses no quality). Ends when the process exits or should_stop() is true; raises OSError
    if Windows can't open the tap (older Windows, bad pid).
    """
    if sys.platform != "win32":
        raise OSError("process loopback is Windows only")
    import threading

    import comtypes
    import numpy as np
    import psutil
    from comtypes import COMMETHOD, GUID, HRESULT, COMObject, IUnknown
    from ctypes import POINTER, byref, c_void_p, wintypes

    class WAVEFORMATEX(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                    ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                    ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD),
                    ("cbSize", wintypes.WORD)]

    class LoopbackParams(ctypes.Structure):  # AUDIOCLIENT_ACTIVATION_PARAMS
        _fields_ = [("ActivationType", ctypes.c_int),       # 1 = process loopback
                    ("TargetProcessId", wintypes.DWORD),
                    ("ProcessLoopbackMode", ctypes.c_int)]  # 0 = this process tree only

    class PROPVARIANT(ctypes.Structure):                    # only the VT_BLOB shape
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                    ("r3", ctypes.c_ushort), ("cbSize", ctypes.c_ulong), ("pBlobData", c_void_p)]

    class IAudioClient(IUnknown):
        _iid_ = GUID("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
        _methods_ = [
            COMMETHOD([], HRESULT, "Initialize", (["in"], ctypes.c_int, "mode"),
                      (["in"], wintypes.DWORD, "flags"), (["in"], ctypes.c_longlong, "buffer"),
                      (["in"], ctypes.c_longlong, "period"), (["in"], POINTER(WAVEFORMATEX), "fmt"),
                      (["in"], c_void_p, "session")),
            COMMETHOD([], HRESULT, "GetBufferSize", (["out"], POINTER(ctypes.c_uint32), "n")),
            COMMETHOD([], HRESULT, "GetStreamLatency", (["out"], POINTER(ctypes.c_longlong), "t")),
            COMMETHOD([], HRESULT, "GetCurrentPadding", (["out"], POINTER(ctypes.c_uint32), "n")),
            COMMETHOD([], HRESULT, "IsFormatSupported", (["in"], ctypes.c_int, "mode"),
                      (["in"], POINTER(WAVEFORMATEX), "fmt"), (["in"], c_void_p, "closest")),
            COMMETHOD([], HRESULT, "GetMixFormat", (["in"], c_void_p, "fmt")),
            COMMETHOD([], HRESULT, "GetDevicePeriod", (["in"], c_void_p, "d"), (["in"], c_void_p, "m")),
            COMMETHOD([], HRESULT, "Start"),
            COMMETHOD([], HRESULT, "Stop"),
            COMMETHOD([], HRESULT, "Reset"),
            COMMETHOD([], HRESULT, "SetEventHandle", (["in"], wintypes.HANDLE, "h")),
            COMMETHOD([], HRESULT, "GetService", (["in"], POINTER(GUID), "iid"),
                      (["out"], POINTER(POINTER(IUnknown)), "service")),
        ]

    class IAudioCaptureClient(IUnknown):
        _iid_ = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetBuffer", (["out"], POINTER(c_void_p), "data"),
                      (["out"], POINTER(ctypes.c_uint32), "frames"), (["out"], POINTER(wintypes.DWORD), "flags"),
                      (["in"], c_void_p, "devpos"), (["in"], c_void_p, "qpcpos")),
            COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], ctypes.c_uint32, "frames")),
            COMMETHOD([], HRESULT, "GetNextPacketSize", (["out"], POINTER(ctypes.c_uint32), "frames")),
        ]

    class IActivateOperation(IUnknown):
        _iid_ = GUID("{72A22D78-CDE4-431D-B8CC-843A71199B6D}")
        _methods_ = [COMMETHOD([], HRESULT, "GetActivateResult", (["out"], POINTER(HRESULT), "result"),
                               (["out"], POINTER(POINTER(IUnknown)), "iface"))]

    class ICompletionHandler(IUnknown):
        _iid_ = GUID("{41D949AB-9862-444A-80F6-C261334DA5EB}")
        _methods_ = [COMMETHOD([], HRESULT, "ActivateCompleted", (["in"], POINTER(IActivateOperation), "op"))]

    class IAgileObject(IUnknown):  # marker: "call me from any thread" (Windows refuses the handler without it)
        _iid_ = GUID("{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")
        _methods_ = []

    done = threading.Event()

    class Handler(COMObject):
        _com_interfaces_ = [ICompletionHandler, IAgileObject]

        def ActivateCompleted(self, op):
            done.set()
            return 0

    co_inited = True
    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        co_inited = False  # this thread already has COM set up another way: fine, use it as it is
    client = capture = None
    try:
        params = LoopbackParams(1, pid, 0)
        pv = PROPVARIANT(vt=65, cbSize=ctypes.sizeof(params), pBlobData=ctypes.addressof(params))  # VT_BLOB
        activate = ctypes.windll.mmdevapi.ActivateAudioInterfaceAsync
        activate.restype = ctypes.c_long
        activate.argtypes = [wintypes.LPCWSTR, POINTER(GUID), POINTER(PROPVARIANT),
                             POINTER(ICompletionHandler), POINTER(POINTER(IActivateOperation))]
        handler = Handler()
        op = POINTER(IActivateOperation)()
        hr = activate("VAD\\Process_Loopback", byref(IAudioClient._iid_), byref(pv),
                      handler.QueryInterface(ICompletionHandler), byref(op))
        if hr != 0:
            raise OSError(f"ActivateAudioInterfaceAsync failed (0x{hr & 0xFFFFFFFF:08X})")
        if not done.wait(5.0):
            raise OSError("process loopback activation timed out")
        result, unk = op.GetActivateResult()
        if result != 0 or not unk:
            raise OSError(f"process loopback refused (0x{result & 0xFFFFFFFF:08X})")
        client = unk.QueryInterface(IAudioClient)

        block = channels * 4   # 32-bit float in (no quality lost when the program is turned way down)
        fmt = WAVEFORMATEX(3, channels, rate, rate * block, block, 32, 0)
        # shared mode, LOOPBACK | AUTOCONVERTPCM | SRC_DEFAULT_QUALITY, 200 ms buffer
        client.Initialize(0, 0x00020000 | 0x80000000 | 0x08000000, 2_000_000, 0, byref(fmt), None)
        capture = client.GetService(byref(IAudioCaptureClient._iid_)).QueryInterface(IAudioCaptureClient)
        client.Start()

        proc = psutil.Process(pid)
        idle_ticks = 0
        last_alive_check = time.monotonic()
        while not should_stop():
            time.sleep(CHUNK_S)
            parts: list[bytes] = []
            while capture.GetNextPacketSize():
                data, frames, flags = capture.GetBuffer(None, None)
                n = frames * block
                parts.append(bytes(n) if (flags & 0x2) or not data else ctypes.string_at(data, n))  # 0x2 = silent
                capture.ReleaseBuffer(frames)
            raw = np.frombuffer(b"".join(parts), dtype=np.float32)
            # 16-bit PCM out; tanh = loud voices get squashed gently instead of clipping
            got = (np.tanh(raw * gain) * 32767.0).astype(np.int16).tobytes()
            idle_ticks = 0 if got else idle_ticks + 1
            chunk = got or bytes(silence_fill(0, idle_ticks, rate, channels))
            now = time.monotonic()
            if chunk:
                yield chunk
            if now - last_alive_check > 2.0:
                last_alive_check = now
                if not proc.is_running():
                    return
    finally:
        try:
            if client is not None:
                client.Stop()
        except Exception:
            pass
        capture = client = None
        if co_inited:
            comtypes.CoUninitialize()


if __name__ == "__main__":  # python -m platforms.vrchat.process_audio [pid]  -> loudness meter for 6 s
    import numpy as np
    target = int(sys.argv[1]) if len(sys.argv) > 1 else find_luna_vrchat_pid()
    print("capturing pid", target)
    t_end = time.time() + 6.0
    peak, total = 0.0, 0
    for pcm in capture_process(target, lambda: time.time() > t_end):
        a = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        peak = max(peak, float(np.sqrt(np.mean(a * a))) if len(a) else 0.0)
        total += len(pcm)
    print(f"bytes {total} ({total / (RATE * CHANNELS * 2):.1f} s of audio), loudest chunk rms {peak:.4f}")
