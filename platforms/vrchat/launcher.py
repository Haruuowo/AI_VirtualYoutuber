"""
Starting and finding Luna's own VRChat (Profile 1): SteamVR, VRChat's saved settings, the launch
command, and her entry in the Windows volume mixer.

SAFETY: everything here acts on `--profile=1` only. The user's own VRChat is `--profile=0`
(OSC 9000 -> 9001) and is never closed, muted or sent anything. `is_luna_cmdline` is the one
place that decides which VRChat.exe is hers.
"""
from __future__ import annotations

import ctypes
import logging
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

from platforms.vrchat.world_watcher import get_target_instance_for_luna
from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.vrchat")

LUNA_PROFILE = "--profile=1"
USER_PROFILE = "--profile=0"
LUNA_OSC = "--osc=9002:127.0.0.1:9003"   # the user's own VRChat keeps 9000 -> 9001


def is_luna_cmdline(cmdline: str) -> bool:
    """True only for Luna's VRChat (--profile=1). The user's own (--profile=0) is never hers."""
    cmd = (cmdline or "").lower()
    return LUNA_PROFILE in cmd and USER_PROFILE not in cmd


def _luna_window_res() -> tuple[int, int]:
    """Luna's VRChat window size (VRCHAT_LUNA_RES, default 1280x720). Bigger = sharper chatbox OCR/vision."""
    raw = os.getenv("VRCHAT_LUNA_RES", "1280x720").lower().replace(" ", "")
    try:
        w, h = (int(v) for v in raw.split("x"))
        return max(640, w), max(360, h)
    except ValueError:
        return 1280, 720


LUNA_W, LUNA_H = _luna_window_res()


def _find_vrc_dir() -> Path | None:
    env_dir = os.getenv("VRC_INSTALL_PATH", "").strip()
    candidates = [
        Path(env_dir) if env_dir else None,
        Path(r"D:\SteamLibrary\steamapps\common\VRChat"),
        Path(r"C:\Program Files (x86)\Steam\steamapps\common\VRChat"),
        Path(r"E:\SteamLibrary\steamapps\common\VRChat"),
    ]
    for c in candidates:
        if c and (c / "launch.exe").exists():
            return c
    return None


def luna_launch_args(vrc_dir: Path, use_vr: bool, url: str | None = None) -> list[str]:
    """The one command line that starts Luna's VRChat window (optionally straight into `url`)."""
    args = [str(vrc_dir / "launch.exe"), LUNA_PROFILE]
    if not use_vr:
        args.append("--no-vr")
    args.extend([
        "-screen-width", str(LUNA_W), "-screen-height", str(LUNA_H), "-screen-fullscreen", "0",
        "--fps=30", LUNA_OSC,
    ])
    if url:
        args.append(url)
    return args


def kill_other_luna_brains():
    """Ensures only one vrchat_luna.py process runs at a time."""
    if sys.platform != "win32":
        return
    my_pid = os.getpid()
    cmd = (
        f"Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%'\" | "
        f"Where-Object {{ $_.ProcessId -ne {my_pid} -and $_.CommandLine -match 'vrchat_luna' }} | "
        f"ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True)


def _find_vrstartup() -> Path | None:
    """SteamVR's vrstartup.exe in the usual Steam libraries (or next to VRC_INSTALL_PATH's library)."""
    roots = [Path(r"C:\Program Files (x86)\Steam"), Path(r"D:\SteamLibrary"), Path(r"E:\SteamLibrary")]
    env_dir = os.getenv("VRC_INSTALL_PATH", "").strip()
    if env_dir:
        roots.insert(0, Path(env_dir).parent.parent.parent)  # <library>/steamapps/common/VRChat -> <library>
    for root in roots:
        exe = root / "steamapps" / "common" / "SteamVR" / "bin" / "win64" / "vrstartup.exe"
        if exe.exists():
            return exe
    return None


def _steamvr_running() -> bool:
    res = subprocess.run(["tasklist", "/FI", "IMAGENAME eq vrserver.exe", "/NH"], capture_output=True, text=True)
    return "vrserver.exe" in res.stdout.lower()


def vr_fallback_enabled() -> bool:
    """VRCHAT_VR_FALLBACK=true (default): if SteamVR can't start, run Luna in Desktop mode instead."""
    return env_flag("VRCHAT_VR_FALLBACK")


def _ensure_steamvr_running(wait_s: float = 25.0) -> bool:
    """Starts SteamVR (vrstartup.exe) with driver_luna Virtual HMD + Hands. True once vrserver is up."""
    if sys.platform != "win32":
        return False
    try:
        from platforms.vrchat.openvr_driver.install_driver import ensure_steamvr_chaperone
        ensure_steamvr_chaperone()
    except Exception as e:
        print(f"[steamvr] Chaperone note: {e}")
    if _steamvr_running():
        print("[steamvr] SteamVR (vrserver.exe) is already running with driver_luna!")
        return True
    vrstartup = _find_vrstartup()
    if vrstartup is None:
        print("[steamvr] SteamVR is not installed (vrstartup.exe not found).")
        return False
    print("[steamvr] Starting SteamVR with Luna's Virtual 6-DOF HMD + Hand Controllers...")
    subprocess.Popen([str(vrstartup)], cwd=str(vrstartup.parent))
    time.sleep(4.5)
    deadline = time.time() + max(0.0, wait_s - 4.5)
    while not _steamvr_running():
        if time.time() > deadline:
            print("[steamvr] SteamVR did not start in time.")
            return False
        time.sleep(1.0)
    return True


def configure_vrchat_registry_for_luna():
    """
    Ensures VRChat's Windows Registry PlayerPrefs are configured so Luna works
    seamlessly in SteamVR Mode:
      1. VRC_HOME_ACCESS_TYPE = 1 (Friends+ / ~hidden Home instance so you can 1-click
         'Join' her from your Desktop Social menu without ever needing an invite!)
      2. VRC_MAIN_MENU_MOVEMENT_LOCKED = 0 (So VRChat's startup MainMenuLiveNow popup
         never locks her walking/turning!)
      3. VRC_INPUT_MIC_DEVICE_NAME_VR = 'CABLE Output (VB-Audio Virtual Cable)'
      4. UI.Settings.Osc = 1 & VRC_INPUT_OSC = 1
      5. Disable VRChat noise suppression & noise gate so Gawr Gura RVC speech never clips!
    """
    if sys.platform != "win32":
        return
    try:
        import winreg
        k = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\VRChat\VRChat",
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        )
        winreg.SetValueEx(k, "VRC_HOME_ACCESS_TYPE_h350155342", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "VRC_MAIN_MENU_MOVEMENT_LOCKED_h1046269715", 0, winreg.REG_DWORD, 0)
        winreg.SetValueEx(k, "UI.Settings.Osc_h1043380067", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "VRC_INPUT_OSC_h1104161515", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "VRC_INPUT_COMFORT_TURNING_h2182102264", 0, winreg.REG_DWORD, 0)
        winreg.SetValueEx(k, "VRC_INPUT_MIC_NOISE_SUPPRESSION_h2093770996", 0, winreg.REG_DWORD, 0)
        # The cable's real current name: Windows may have renamed it ("CABLE Output (2- VB-Audio ...)").
        # A name VRChat can't find makes it fall back to device 0 = your real mic on HER avatar.
        try:
            from luna.audio_devices import query_devices, vb_cable_mic_name
            cable_name = vb_cable_mic_name(query_devices())
        except Exception:
            cable_name = None
        if not cable_name:
            print("[audio] VB-Cable's 'CABLE Output' mic not found: Luna's VRChat may fall back to your real mic!")
        cable_bytes = (cable_name or "CABLE Output (VB-Audio Virtual Cable)").encode("utf-8") + b"\x00"
        real_mic_bytes = b"Microphone Array (Realtek(R) Audio)\x00"
        winreg.SetValueEx(k, "VRC_INPUT_MIC_DEVICE_NAME_VR_h2729556311", 0, winreg.REG_BINARY, cable_bytes)
        winreg.SetValueEx(k, "VRC_INPUT_MIC_DEVICE_NAME_Desktop_h2596021377", 0, winreg.REG_BINARY, real_mic_bytes)
        winreg.CloseKey(k)

        # Unity PlayerPrefs stores floats as 8-byte IEEE-754 doubles under REG_DWORD (4)
        advapi32 = ctypes.windll.advapi32
        hkey = ctypes.c_void_p()
        rc = advapi32.RegOpenKeyExW(0x80000001, r"Software\VRChat\VRChat", 0, 0x0002, ctypes.byref(hkey))
        if rc == 0:
            try:
                zero_double = struct.pack("<d", 0.0)
                buf = ctypes.create_string_buffer(zero_double, 8)
                advapi32.RegSetValueExW(
                    hkey,
                    "VRC_INPUT_MIC_NOISE_GATE_h1714811770",
                    0,
                    4,  # REG_DWORD (Unity 8-byte float storage)
                    buf,
                    8,
                )
            finally:
                advapi32.RegCloseKey(hkey)
    except Exception as e:
        print(f"[registry] Note: could not update VRChat prefs: {e}")


def mute_luna_vrchat_process(muted_pids: set[int]) -> list[int]:
    """
    Finds ONLY Luna's VRChat.exe process (--profile=1) in Windows Volume Mixer and mutes it
    so the user never hears duplicate audio from her game tab. Strictly skips --profile=0!
    """
    if sys.platform != "win32":
        return []
    newly_muted: list[int] = []
    co_inited = False
    try:
        import comtypes
        import psutil
        from pycaw.pycaw import AudioUtilities

        comtypes.CoInitialize()
        co_inited = True

        for session in AudioUtilities.GetAllSessions():
            proc = session.Process
            if proc is None:
                continue
            try:
                pid = proc.pid
                name = (proc.name() or "").lower()
                if name != "vrchat.exe":
                    continue
                if not is_luna_cmdline(" ".join(proc.cmdline())):
                    continue
                vol = session.SimpleAudioVolume
                if vol is None:
                    continue
                from platforms.vrchat.process_audio import keep_quiet
                if keep_quiet(vol):  # muted, or almost silent when her ears record this VRChat on its own
                    newly_muted.append(pid)
                muted_pids.add(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            except Exception:
                log.debug("auto-mute: skipped an audio session", exc_info=True)
                continue
    except Exception:
        log.debug("auto-mute: could not enumerate audio sessions", exc_info=True)
    finally:
        if co_inited:
            try:
                import comtypes
                comtypes.CoUninitialize()
            except Exception:
                pass
    return newly_muted


def _kill_luna_profile1_vrchat():
    """Closes ONLY Luna's Profile 1 VRChat window (never touches your Profile 0 main window)."""
    if sys.platform != "win32":
        return
    cmd = (
        "Get-CimInstance Win32_Process -Filter \"Name = 'VRChat.exe'\" | "
        "Where-Object { $_.CommandLine -match '--profile=1' } | "
        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True)


def travel_luna_to_instance(target_instance: str, use_vr: bool = True):
    """
    Called ONLY when you explicitly send Luna an Invite in VRChat (or type 'join').
    Relaunches ONLY Luna's Profile 1 VRChat window directly into `vrchat://launch?id=<target_instance>`.
    Never loops and never touches your Profile 0 main window!
    """
    configure_vrchat_registry_for_luna()
    if use_vr:
        _ensure_steamvr_running()
    vrc_dir = _find_vrc_dir()
    if not vrc_dir:
        return
    url = target_instance if target_instance.startswith("vrchat://") else f"vrchat://launch?id={target_instance}"
    print(f"\n[invite-accepted] Joining your invited world -> {url}")
    _kill_luna_profile1_vrchat()
    time.sleep(2.0)
    subprocess.Popen(luna_launch_args(vrc_dir, use_vr, url), cwd=str(vrc_dir))


def _is_luna_profile1_running() -> bool:
    """Checks live VRChat.exe command lines so Profile 0 is never mistaken for Luna's Profile 1."""
    if sys.platform != "win32":
        return False
    try:
        import psutil
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                if (proc.info["name"] or "").lower() != "vrchat.exe":
                    continue
                if is_luna_cmdline(" ".join(proc.info["cmdline"] or [])):
                    return True
            except Exception:
                continue
    except Exception:
        log.warning("Could not check for Luna's VRChat window", exc_info=True)
    return False


def ensure_luna_vrchat_window(use_vr: bool = True) -> bool:
    """
    Launches ONLY Luna's VRChat window (Profile 1, OSC port 9002) ONCE if it isn't
    already open. If your main account (DumAlcoholicPa3) is already in a room,
    she spawns straight into your room on startup!

    Returns the mode actually used: False if VR was asked for but SteamVR couldn't start
    and VRCHAT_VR_FALLBACK let her drop to Desktop mode.
    """
    configure_vrchat_registry_for_luna()
    if use_vr and not _ensure_steamvr_running() and vr_fallback_enabled():
        print("[steamvr] Falling back to DESKTOP MODE: no hugs or live hand/head moves, "
              "only her face and fingers. (VRCHAT_VR_FALLBACK=false to disable)")
        use_vr = False
    vrc_dir = _find_vrc_dir()
    if not vrc_dir:
        return use_vr
    target_instance = get_target_instance_for_luna()
    luna_args = luna_launch_args(vrc_dir, use_vr, f"vrchat://launch?id={target_instance}" if target_instance else None)

    if not _is_luna_profile1_running():
        mode_lbl = "6-DOF STEAMVR MODE" if use_vr else "Desktop Mode"
        print(f"[launcher] Opening LUNA's VRChat window (Profile 1, {mode_lbl}, {LUNA_W}x{LUNA_H}, OSC 9002) -> {target_instance}")
        subprocess.Popen(luna_args, cwd=str(vrc_dir))
    else:
        print("[launcher] Luna's VRChat window (Profile 1) is already open!")
    return use_vr
