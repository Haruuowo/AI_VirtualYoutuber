"""
One way to read an on/off switch from the environment (.env), so every switch accepts the same words.

    env_flag("VRCHAT_TOUCH")            # on unless set to 0 / false / no / off
    env_flag("VRCHAT_VR_MODE", False)   # off unless set to 1 / true / yes / on

Anything else (unset, empty, a typo) keeps the default.
"""
from __future__ import annotations

import os

_OFF = frozenset(("0", "false", "no", "off"))
_ON = frozenset(("1", "true", "yes", "on"))


def env_flag(name: str, default: bool = True) -> bool:
    value = (os.getenv(name) or "").strip().lower()
    if value in _OFF:
        return False
    if value in _ON:
        return True
    return default
