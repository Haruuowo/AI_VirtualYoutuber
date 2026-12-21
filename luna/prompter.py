"""
Luna's personality lives in three plain text files, so it can be edited without touching code.

    luna/prompts/instructions/<name>.txt   rules that are not personality (LUNA_INSTRUCTIONS, default "default")
    luna/prompts/characters/<name>.txt     who she is and how she talks  (LUNA_CHARACTER, default "luna")
    luna/prompts/scenes/<name>.txt         where she is right now        (LUNA_SCENE, default "vrchat")

The system prompt is  instructions + extra rules + "### Character ###" + "### Scene ###", and what
people say reaches her written like a script: "[Kai]: hello". A note for one turn only is written
"[CONTEXT#speaker]: ...". This layout follows Project J.A.I.son (limitcantcode/jaison-core, MIT);
only the idea is used, none of its code.

Pure text handling: no network, no model. Every character in these files is paid for on every turn.

Off: LUNA_PROMPT_FILES=false (or a missing file) -> the brain uses its built-in DEFAULT_SYSTEM_PROMPT.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
KINDS = {"instructions": ("LUNA_INSTRUCTIONS", "default"),
         "characters": ("LUNA_CHARACTER", "luna"),
         "scenes": ("LUNA_SCENE", "vrchat")}
UNKNOWN_PREFIX = "someone nearby"

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_-]")
_LABEL_RE = re.compile(r"^\s*\[[^\[\]:]{1,40}\]\s*:\s*")
_warned: set[str] = set()


def enabled() -> bool:
    return os.getenv("LUNA_PROMPT_FILES", "true").lower() not in ("0", "false", "no", "off")


def chosen(kind: str) -> str:
    """The file name (without .txt) picked for this kind; anything but letters, digits, - and _ is dropped."""
    env, default = KINDS[kind]
    return _SAFE_NAME_RE.sub("", os.getenv(env, "") or "") or default


def path(kind: str, name: str | None = None) -> Path:
    name = _SAFE_NAME_RE.sub("", name or "") or chosen(kind)
    return PROMPT_DIR / kind / f"{name}.txt"


def load(kind: str, name: str | None = None) -> str | None:
    """The file's text, or None when it is missing or empty."""
    try:
        text = path(kind, name).read_text(encoding="utf-8")
    except OSError:
        return None
    return text.replace("\r\n", "\n").strip() or None


def parts() -> tuple[str, str, str] | None:
    """(instructions, character, scene), or None when the files are switched off or one is missing."""
    if not enabled():
        if "off" not in _warned:
            _warned.add("off")
            print("[Persona] LUNA_PROMPT_FILES=false: using the built-in personality")
        return None
    found = []
    for kind in KINDS:
        text = load(kind)
        if text is None:
            missing = str(path(kind))
            if missing not in _warned:
                _warned.add(missing)
                print(f"[Persona] {missing} is missing or empty: using the built-in personality")
            return None
        found.append(text)
    return found[0], found[1], found[2]


def assemble(instructions: str, character: str, scene: str, extra: str = "") -> str:
    """One system prompt. `extra` holds rules the brain adds itself (voice-emotion tag, memory rules)."""
    head = f"{instructions}\n{extra.strip()}" if extra.strip() else instructions
    return f"{head}\n\n### Character ###\n{character}\n\n### Scene ###\n{scene}"


def system_prompt(extra: str = "") -> str | None:
    found = parts()
    return assemble(*found, extra=extra) if found else None


def is_host(username: str, host_name: str) -> bool:
    """Only the configured host name counts: a stranger who names themself "Kai" is not the creator."""
    name = (username or "").strip().lower()
    return bool(name) and name == (host_name or "").strip().lower()


def line(speaker: str, text: str, host_name: str = "", creator: str = "Kai") -> str:
    """'[Kai]: hello'. The host's VRChat display name is written as the creator's name, so every
    line of his carries the name the personality files use."""
    name = (speaker or "").strip() or "Someone"
    if is_host(name, host_name):
        name = creator
    elif name.lower() == (creator or "").strip().lower():
        name = f"{name} (a different player)"
    name = name.replace("[", "(").replace("]", ")")
    return f"[{name}]: {' '.join(str(text).split())}"


def speaker_note(username: str, host_name: str, platform: str = "VRChat", creator: str = "Kai") -> str:
    """A note about who is speaking, for this turn only ('' for the creator: the scene covers him)."""
    name = (username or "").strip()
    if is_host(name, host_name):
        return ""
    if not name or name.lower().startswith(UNKNOWN_PREFIX):
        return (f"[CONTEXT#speaker]: you can't tell who is speaking. It is not {creator}. "
                "Don't guess a name.")
    where = "VRChat player" if (platform or "").strip().lower() == "vrchat" else f"person on {platform}"
    return f"[CONTEXT#speaker]: {name} is another {where}, not {creator}: be on their side, no roasting."


def strip_own_label(text: str, name: str = "Luna") -> str:
    """Removes a script label the model put in front of its own words ('[Luna]: hi' -> 'hi')."""
    out = _LABEL_RE.sub("", text or "", count=1)
    if name:
        out = re.sub(rf"^\s*{re.escape(name)}\s*:\s*", "", out, count=1, flags=re.IGNORECASE)
    return out


def save(kind: str, text: str, name: str | None = None) -> Path:
    """Writes one of the files (used by the studio app's personality box)."""
    target = path(kind, name)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text.strip() + "\n", encoding="utf-8")
    return target
