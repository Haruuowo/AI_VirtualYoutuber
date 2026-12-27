"""
Live VRChat World & Player Awareness via VRChat's local output logs.

VRChat writes real-time events to:
    %LocalAppData%Low/VRChat/VRChat/output_log_*.txt

By tailing the latest log file (100% read-only and safe — the same method used
by VRCX), Luna automatically knows:
    * What VRChat world she just entered ("The Black Cat", "VRChat Home", etc.)
    * Which players are currently in the room with her
    * When someone new joins or leaves, so she can greet or react on her own!
    * Which account she herself is logged in as. She is told that name tag is hers, so "are you
      LunaBotPastry?" gets a yes. VRCHAT_OWN_TAG=false leaves that sentence out.
"""
import asyncio
import logging
import os
import re
import threading
import time
from collections import deque
from pathlib import Path

from platforms.vrchat.flags import env_flag

log = logging.getLogger("luna.vrchat.world")

def remember_join(world: "VRChatWorldState", memory, name: str) -> None:
    """Someone joined: remember them as a friend, unless it is Luna herself. Her own account was
    once saved as "Friend LunaBotPastry"; an entry like that is dropped here, so it also goes when
    the running brain still holds it in memory."""
    own = world.luna_account
    if own and world.is_self(own):
        memory.forget_friend(own)
    if not world.is_self(name):
        memory.remember_friend(name, world=world.snapshot().get("world", ""))


# Strong refs so fire-and-forget event tasks aren't garbage-collected mid-run
_event_tasks: set[asyncio.Task] = set()


def _on_event_done(task: asyncio.Task):
    _event_tasks.discard(task)
    if not task.cancelled() and task.exception() is not None:
        log.error("VRChat event handler failed", exc_info=task.exception())


def _fire_event(on_event, kind: str, value: str):
    """Runs the handler as its own task so slow handlers never stall log tailing."""
    task = asyncio.create_task(on_event(kind, value))
    _event_tasks.add(task)
    task.add_done_callback(_on_event_done)

RE_ROOM = re.compile(r"\[Behaviour\] (?:Joining or Creating Room|Entering Room): (.+)")
RE_WORLD_ID = re.compile(r"\[Behaviour\] Joining (wrld_[^\r\n]+)")
RE_INVITE_WORLD = re.compile(r"Received Notification: <Notification [^>]*type:\s*invite[^>]*worldId=(wrld_[^,}\s]+)")
RE_JOIN = re.compile(r"\[Behaviour\] OnPlayerJoined ([^\r\n(]+)")
RE_LEFT = re.compile(r"\[Behaviour\] OnPlayerLeft ([^\r\n(]+)")
RE_LOCAL = re.compile(r'Initialized PlayerAPI "([^"]+)" is local')
# The mic her VRChat really uses (it falls back to device 0 = your real mic if the chosen one is missing)
RE_MIC = re.compile(r"uSpeak: SetInputDevice \d+ \(\d+ total\) '([^']+)'")


def _name_key(name: str) -> str:
    """
    Comparison key for player names: plain ASCII letters/digits, lowercase.
    'kairuǃ' (U+01C3 is a *letter* look-alike for '!') and 'kairu!' both -> 'kairu'.
    Non-Latin names (e.g. Japanese) fall back to all their letters so they still compare.
    """
    import unicodedata
    low = unicodedata.normalize("NFKD", (name or "").lower())
    ascii_key = "".join(ch for ch in low if ch.isascii() and ch.isalnum())
    return ascii_key or "".join(ch for ch in low if ch.isalnum())

# Shared Friends+ (~hidden) instance of Kai's Home world so both accounts can join without Invite-Only blocks
SHARED_DEFAULT_INSTANCE = os.getenv(
    "VRCHAT_SHARED_INSTANCE",
    "wrld_79e079c1-9548-48e7-a16e-e4836e1fd922:77777~hidden(usr_2df6f681-876a-43d1-a3ca-4886540811fe)~region(jp)",
)


def log_owner(path: Path) -> str | None:
    """Returns the account name that wrote this VRChat log (the 'local' player)."""
    owner = None
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                m = RE_LOCAL.search(line)
                if m:
                    owner = m.group(1).strip()
    except OSError:
        pass
    return owner


def pick_luna_log(folder: Path) -> Path | None:
    """
    With two VRChat windows open, both write logs to the same folder.
    Pick Luna's log by matching 'Arg: --profile=1' first, then VRCHAT_LUNA_USER.
    """
    if not folder.exists():
        return None
    logs = sorted(folder.glob("output_log_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    recent = [p for p in logs if time.time() - p.stat().st_mtime < 6 * 3600][:5] or logs[:1]
    if not recent:
        return None
    for p in recent:
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")[:8000]
            if "Arg: --profile=1" in head:
                return p
        except OSError:
            pass
    luna_user = os.getenv("VRCHAT_LUNA_USER", "").strip().lower()
    main_user = os.getenv("VRCHAT_MAIN_USER", "").strip().lower()
    owners = [(p, (log_owner(p) or "").lower()) for p in recent]
    for p, owner in owners:
        if luna_user and owner == luna_user:
            return p
    for p, owner in owners:
        if main_user and owner and owner != main_user:
            return p
    return recent[0]


def pick_main_user_log(folder: Path) -> Path | None:
    """Finds your main VRChat account's log file (Profile 0 / DumAlcoholicPa3)."""
    if not folder.exists():
        return None
    logs = sorted(folder.glob("output_log_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)[:5]
    for p in logs:
        try:
            head = p.read_text(encoding="utf-8", errors="ignore")[:8000]
            if "Arg: --profile=0" in head:
                return p
        except OSError:
            pass
    main_user = os.getenv("VRCHAT_MAIN_USER", "DumAlcoholicPa3").strip().lower()
    for p in logs:
        owner = (log_owner(p) or "").lower()
        if owner == main_user:
            return p
    return None


def get_target_instance_for_luna(folder: Path | None = None) -> str:
    """
    Returns the exact `wrld_...:instance` URL that Luna should join:
      1. If your main account (DumAlcoholicPa3) is currently in a Friends / Friends+ / Public
         instance (`not ~private`), returns that exact instance so Luna joins you directly.
      2. Otherwise returns `SHARED_DEFAULT_INSTANCE` (a Friends+ `~hidden` room where both
         you and Luna can join freely without needing VR menu invite clicks).
    """
    folder = folder or default_vrc_log_dir()
    main_log = pick_main_user_log(folder)
    if main_log:
        try:
            text = main_log.read_text(encoding="utf-8", errors="ignore")
            matches = RE_WORLD_ID.findall(text)
            if matches:
                latest_world = matches[-1].strip()
                if "~private(" not in latest_world:
                    return latest_world
        except OSError:
            pass
    return SHARED_DEFAULT_INSTANCE


def default_vrc_log_dir() -> Path:
    appdata = os.getenv("APPDATA", "")
    if appdata:
        return Path(appdata).parent / "LocalLow" / "VRChat" / "VRChat"
    return Path.home() / "AppData" / "LocalLow" / "VRChat" / "VRChat"


class VRChatWorldState:
    """
    Shared situational awareness for Luna's brain in VRChat.
    Implements `get_prompt_context()` so `luna.brain.AIHandler` injects it
    into every LLM prompt automatically.
    """

    def __init__(self, self_name: str = "Luna"):
        self._lock = threading.Lock()
        self.self_name = self_name
        # Luna's own account names, compared by letters/digits only: VRChat logs her name as
        # "kairuǃ" (U+01C3 look-alike) while .env says "kairu!", so exact matching missed it and
        # she counted HERSELF as another player.
        self._self_keys = {k for k in (_name_key(self_name), _name_key(os.getenv("VRCHAT_LUNA_USER", ""))) if k}
        self.world_name: str = "VRChat World"
        self.current_instance_id: str = ""
        self.players: set[str] = set()
        self.behavior_mode: str = "roam"       # Default: full freedom to explore, approach friends, and chat (say 'chill' anytime to stay put!)
        self.last_action: str = "looking at Kai"
        self.visual_scene: str = ""
        self.visual_scene_ts: float = 0.0
        self.visual_source: str = ""          # "cloud" (real description) or "local" (rough guess)
        self.recent_events: deque[str] = deque(maxlen=5)
        # Account name -> what Luna should call them (Kai's main account shows up as a player in logs)
        self.host_name = os.getenv("VRCHAT_HOST_NAME", "Kai").strip() or "Kai"
        # Which account Luna's VRChat window (Profile 1) is logged into, read from its log
        self._luna_account: str = ""
        self.luna_log_is_profile1: bool = False
        self.main_account = os.getenv("VRCHAT_MAIN_USER", "DumAlcoholicPa3").strip()
        self.on_gone = None   # called with the names she is no longer with: they left, or she did (visits.py)

    def set_world(self, name: str):
        with self._lock:
            self.world_name = name.strip()
            gone = list(self.players)
            self.players.clear()
            self.recent_events.append(f"Entered world '{self.world_name}'")
        if self.on_gone is not None and gone:
            self.on_gone(gone)

    def is_self(self, name: str) -> bool:
        """True if `name` is Luna's own account (robust to look-alike punctuation): the names she
        was started with, or the account her own log says her window is logged in as."""
        key = _name_key(name)
        return bool(key) and (key in self._self_keys or key == _name_key(self._own_account()))

    def _own_account(self) -> str:
        """The account her log names, unless that is Kai's: then it is his log read by mistake, or
        her window on his account (wrong_account() silences her), and he must stay a player."""
        mine = self._luna_account
        return "" if _name_key(mine) == _name_key(self.main_account) else mine

    @property
    def luna_account(self) -> str:
        """The account her VRChat window is logged in as, from her own log ("" until it says)."""
        return self._luna_account

    @luna_account.setter
    def luna_account(self, name: str):
        # Her log lists her among the players who joined BEFORE the line that names her, and .env
        # may still name an older account. Then she was in her own player list: a voice in the room
        # was pinned on her as "the only other player" and she answered herself by name. So the
        # name her log gives is her from here on, and it comes back out of the room.
        self._luna_account = (name or "").strip()
        if not self.is_self(self._luna_account):
            return
        with self._lock:
            for player in [p for p in self.players if self.is_self(p)]:
                self.players.discard(player)
                kept = [e for e in self.recent_events if e != f"{player} joined the room"]
                self.recent_events.clear()
                self.recent_events.extend(kept)

    @property
    def self_names(self) -> list[str]:
        names = (self.self_name, os.getenv("VRCHAT_LUNA_USER", ""), self._own_account())
        return [n for n in dict.fromkeys(names) if n]

    def player_joined(self, name: str) -> bool:
        clean = name.strip()
        if not clean or self.is_self(clean):
            return False
        with self._lock:
            is_new = clean not in self.players
            self.players.add(clean)
            if is_new:
                self.recent_events.append(f"{clean} joined the room")
            return is_new

    def player_left(self, name: str):
        clean = name.strip()
        with self._lock:
            if clean in self.players:
                self.players.discard(clean)
                self.recent_events.append(f"{clean} left the room")
        if self.on_gone is not None:
            self.on_gone([clean])

    def set_behavior(self, mode: str, action: str | None = None):
        with self._lock:
            self.behavior_mode = mode
            if action:
                self.last_action = action

    def record_action(self, action: str):
        with self._lock:
            self.last_action = action

    def set_visual_scene(self, scene: str, source: str = "cloud"):
        with self._lock:
            if scene:
                self.visual_scene = scene.strip()
                self.visual_scene_ts = time.time()
                self.visual_source = source

    def wrong_account(self) -> bool:
        """True if Luna's own window (a confirmed --profile=1 log) is logged into Kai's main account.
        Then anything she says or does would happen AS Kai, so the brain must stay silent."""
        return (self.luna_log_is_profile1 and bool(self.luna_account) and bool(self.main_account)
                and self.luna_account.strip().lower() == self.main_account.strip().lower())

    def is_host_account(self, name: str) -> bool:
        return bool(name) and name.strip().lower() in (self.main_account.lower(), self.host_name.lower())

    def is_host_player(self, account: str) -> bool:
        """For a name that comes from VRChat itself (the player list, a name tag, a chat bubble):
        his account is him. Someone whose VRChat name is the name she calls him ('Kai') is only
        taken for him while his own account is not in the room."""
        name, main = (account or "").strip().lower(), self.main_account.strip().lower()
        if not name or name == main:
            return bool(name)
        if name != self.host_name.lower():
            return False
        return main not in {p.strip().lower() for p in self.snapshot()["players"]}

    def display_name(self, name: str) -> str:
        """How Luna should refer to a player account (Kai's main account -> 'Kai'; a new account's
        four extra characters are left off: 'FaN514 5f16' -> 'FaN514')."""
        if self.is_host_player(name):
            return self.host_name
        from platforms.vrchat.people import call_name
        shown = call_name(name)
        return f"{shown} (a different player)" if shown.strip().lower() == self.host_name.lower() else shown

    def other_players(self) -> list[str]:
        """Players in the room who are NOT Kai (and not Luna)."""
        return [p for p in self.snapshot()["players"] if not self.is_host_player(p)]

    def fresh_scene(self, max_age_s: float = 40.0) -> tuple[str, float] | None:
        """(description, age_s) of a recent CLOUD vision description, or None if stale / only a rough guess."""
        with self._lock:
            age = time.time() - self.visual_scene_ts
            if self.visual_scene and self.visual_source == "cloud" and age <= max_age_s:
                return self.visual_scene, age
        return None

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "world": self.world_name,
                "players": sorted(self.players),
                "mode": self.behavior_mode,
                "last_action": self.last_action,
                "visual_scene": self.visual_scene,
                "events": list(self.recent_events),
            }

    def get_prompt_context(self) -> str:
        """
        Compact PERCEPTION block: only things Luna actually knows, with freshness, so she doesn't
        invent details. Kai's main account is shown as Kai; stale or guess-only vision is left out.
        """
        snap = self.snapshot()
        names = [self.display_name(p) for p in snap["players"]]
        kai_here = self.host_name in names
        others = [n for n in names if n != self.host_name]
        if others:
            people = ", ".join(others[:10]) + (f" (plus {self.host_name})" if kai_here else "")
        else:
            people = f"just {self.host_name}" if kai_here else "nobody else right now"
        events = "; ".join(self.display_name_text(e) for e in snap["events"][-3:]) or "nothing new"
        scene = self.fresh_scene()
        if scene:
            sight = f"what you saw {int(scene[1])}s ago: \"{scene[0]}\""
        else:
            sight = "you haven't looked around recently, so you don't know details of what's in front of you"
        mode = {"roam": "roaming around", "follow": f"following {self.host_name}",
                "chill": "staying in one spot"}.get(snap["mode"], snap["mode"])
        mine = self._own_account() if env_flag("VRCHAT_OWN_TAG", True) else ""
        tag = f"Your own VRChat account, the name tag over your head, is \"{mine}\": that is you, Luna. " if mine else ""
        return (
            f"[PERCEPTION - the only things you know right now. World: \"{snap['world']}\". {tag}"
            f"Others in the room: {people} (you don't know where anyone is standing unless Sight says so). "
            f"Recent: {events}. Sight: {sight}. You are {mode}. "
            f"Never invent what you see, where people are, who said something, or past events; "
            f"if you don't know, say so playfully or ask.]"
        )

    def display_name_text(self, text: str) -> str:
        """Replaces Kai's account name inside event strings ('DumAlcoholicPa3 joined' -> 'Kai joined')."""
        if self.main_account and self.main_account in text:
            text = text.replace(self.main_account, self.host_name)
        from platforms.vrchat.people import call_name
        for player in self.snapshot()["players"]:
            if player in text and call_name(player) != player:
                text = text.replace(player, call_name(player))
        return text


async def watch_vrchat_logs(state: VRChatWorldState, on_event, log_dir: Path | None = None):
    """
    Background task that watches VRChat's latest output_log_*.txt and calls:
        await on_event(kind, value)
    where kind is 'world_change' or 'player_join'.
    """
    folder = log_dir or default_vrc_log_dir()
    current_path: Path | None = None
    file_obj = None
    last_pick = 0.0

    try:
        while True:
            # Re-check which log is Luna's every 10s (a new window/login creates a new log).
            newest = current_path
            if time.time() - last_pick > 10 or current_path is None:
                newest = await asyncio.to_thread(pick_luna_log, folder)
                last_pick = time.time()
            if newest and newest != current_path:
                print(f"[vrchat] reading log: {newest.name} (account: {log_owner(newest) or 'not logged in yet'})")
                if file_obj:
                    try:
                        file_obj.close()
                    except Exception:
                        pass
                current_path = newest
                state.luna_account = ""
                try:
                    head = current_path.read_text(encoding="utf-8", errors="ignore")[:8000]
                    state.luna_log_is_profile1 = "Arg: --profile=1" in head
                except OSError:
                    state.luna_log_is_profile1 = False
                file_obj = current_path.open("r", encoding="utf-8", errors="ignore")
                mic = ""
                # Pre-scan existing file for current world & players without firing old events
                on_gone, state.on_gone = state.on_gone, None   # what an existing log tells is not happening now
                for line in file_obj:
                    m_room = RE_ROOM.search(line)
                    if m_room:
                        state.set_world(m_room.group(1))
                    m_wid = RE_WORLD_ID.search(line)
                    if m_wid:
                        state.current_instance_id = m_wid.group(1).strip()
                    m_join = RE_JOIN.search(line)
                    if m_join:
                        state.player_joined(m_join.group(1))
                    m_left = RE_LEFT.search(line)
                    if m_left:
                        state.player_left(m_left.group(1))
                    m_local = RE_LOCAL.search(line)
                    if m_local:
                        state.luna_account = m_local.group(1).strip()
                    m_mic = RE_MIC.search(line)
                    if m_mic:
                        mic = m_mic.group(1).strip()
                state.on_gone = on_gone
                if state.luna_log_is_profile1 and mic:
                    _fire_event(on_event, "mic_device", mic)  # what her VRChat is using right now

            if file_obj:
                line = file_obj.readline()
                joined: list[str] = []
                while line:
                    m_room = RE_ROOM.search(line)
                    if m_room:
                        world = m_room.group(1).strip()
                        state.set_world(world)
                        _fire_event(on_event, "world_change", world)
                    m_wid = RE_WORLD_ID.search(line)
                    if m_wid:
                        state.current_instance_id = m_wid.group(1).strip()
                    m_inv = RE_INVITE_WORLD.search(line)
                    if m_inv:
                        invited_world = m_inv.group(1).strip()
                        _fire_event(on_event, "invite_received", invited_world)
                    m_join = RE_JOIN.search(line)
                    if m_join:
                        player = m_join.group(1).strip()
                        if state.player_joined(player):
                            joined.append(player)
                    m_left = RE_LEFT.search(line)
                    if m_left:
                        state.player_left(m_left.group(1).strip())
                    m_local = RE_LOCAL.search(line)
                    if m_local:
                        state.luna_account = m_local.group(1).strip()
                    m_mic = RE_MIC.search(line)
                    if m_mic and state.luna_log_is_profile1:
                        _fire_event(on_event, "mic_device", m_mic.group(1).strip())
                    line = file_obj.readline()
                # Her log lists her own join just before the line that says who she is, so joins
                # are only passed on once these lines are read: she is never told she joined.
                for player in joined:
                    if not state.is_self(player):
                        _fire_event(on_event, "player_join", player)

            await asyncio.sleep(1.0)
    finally:
        if file_obj:
            try:
                file_obj.close()
            except Exception:
                pass
