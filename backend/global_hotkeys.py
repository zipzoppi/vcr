import os
import threading
import time
from typing import Dict, Optional, Set

from PyQt6.QtCore import QObject, Qt, pyqtSignal

try:
    from Xlib import X, XK, display
    from Xlib.ext import record
    from Xlib.protocol import rq
    HAS_XLIB = True
except Exception:
    HAS_XLIB = False


MODIFIER_KEYSYMS = {
    "Control_L", "Control_R",
    "Shift_L", "Shift_R",
    "Alt_L", "Alt_R", "Meta_L", "Meta_R",
    "Super_L", "Super_R",
    "ISO_Level3_Shift", "Caps_Lock", "Num_Lock",
}

KEYSYM_ALIASES = {
    "space": "Space",
    "Return": "Enter",
    "KP_Enter": "Numpad Enter",
    "Escape": "Escape",
    "BackSpace": "Backspace",
    "Tab": "Tab",
    "Delete": "Delete",
    "Insert": "Insert",
    "Home": "Home",
    "End": "End",
    "Prior": "PageUp",
    "Next": "PageDown",
    "Pause": "Pause",
    "Scroll_Lock": "ScrollLock",
    "KP_0": "Numpad 0", "KP_Insert": "Numpad 0",
    "KP_1": "Numpad 1", "KP_End": "Numpad 1",
    "KP_2": "Numpad 2", "KP_Down": "Numpad 2",
    "KP_3": "Numpad 3", "KP_Next": "Numpad 3",
    "KP_4": "Numpad 4", "KP_Left": "Numpad 4",
    "KP_5": "Numpad 5", "KP_Begin": "Numpad 5",
    "KP_6": "Numpad 6", "KP_Right": "Numpad 6",
    "KP_7": "Numpad 7", "KP_Home": "Numpad 7",
    "KP_8": "Numpad 8", "KP_Up": "Numpad 8",
    "KP_9": "Numpad 9", "KP_Prior": "Numpad 9",
    "KP_Add": "Numpad +",
    "KP_Subtract": "Numpad -",
    "KP_Multiply": "Numpad *",
    "KP_Divide": "Numpad /",
    "KP_Decimal": "Numpad .", "KP_Delete": "Numpad .",
    "Up": "Up", "Down": "Down", "Left": "Left", "Right": "Right",
    "grave": "`", "minus": "-", "equal": "=", "bracketleft": "[", "bracketright": "]",
    "semicolon": ";", "apostrophe": "'", "comma": ",", "period": ".", "slash": "/",
    "backslash": "\\",
}


def normalize_combo_str(raw: str) -> str:
    """Normalize user-typed or saved shortcut string to canonical format."""
    if not raw:
        return ""
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    mods = []
    key = ""
    for p in parts:
        low = p.lower()
        if low in ("ctrl", "control"):
            if "Ctrl" not in mods:
                mods.append("Ctrl")
        elif low == "alt":
            if "Alt" not in mods:
                mods.append("Alt")
        elif low == "shift":
            if "Shift" not in mods:
                mods.append("Shift")
        elif low in ("super", "meta", "win"):
            if "Super" not in mods:
                mods.append("Super")
        else:
            if len(p) == 1:
                key = p.upper()
            elif low.startswith("f") and low[1:].isdigit():
                key = p.upper()
            elif low == "space":
                key = "Space"
            elif low == "escape":
                key = "Escape"
            else:
                key = p
    if not key:
        return ""
    ordered = [m for m in ("Ctrl", "Alt", "Shift", "Super") if m in mods]
    return "+".join(ordered + [key])


def qt_key_event_to_combo(key: int, modifiers: Qt.KeyboardModifier) -> str:
    """Convert a PyQt6 QKeyEvent into the canonical shortcut string."""
    if key in (
        Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
        Qt.Key.Key_Meta, Qt.Key.Key_AltGr, Qt.Key.Key_CapsLock, Qt.Key.Key_NumLock,
    ):
        return ""

    mods = []
    if modifiers & Qt.KeyboardModifier.ControlModifier:
        mods.append("Ctrl")
    if modifiers & Qt.KeyboardModifier.AltModifier:
        mods.append("Alt")
    if modifiers & Qt.KeyboardModifier.ShiftModifier:
        mods.append("Shift")
    if modifiers & Qt.KeyboardModifier.MetaModifier:
        mods.append("Super")

    is_keypad = bool(modifiers & Qt.KeyboardModifier.KeypadModifier)

    qt_special = {
        Qt.Key.Key_Space: "Space",
        Qt.Key.Key_Return: "Enter",
        Qt.Key.Key_Enter: "Numpad Enter",
        Qt.Key.Key_Escape: "Escape",
        Qt.Key.Key_Backspace: "Backspace",
        Qt.Key.Key_Tab: "Tab",
        Qt.Key.Key_Delete: "Delete",
        Qt.Key.Key_Insert: "Insert",
        Qt.Key.Key_Home: "Home",
        Qt.Key.Key_End: "End",
        Qt.Key.Key_PageUp: "PageUp",
        Qt.Key.Key_PageDown: "PageDown",
        Qt.Key.Key_Pause: "Pause",
        Qt.Key.Key_ScrollLock: "ScrollLock",
        Qt.Key.Key_Up: "Up",
        Qt.Key.Key_Down: "Down",
        Qt.Key.Key_Left: "Left",
        Qt.Key.Key_Right: "Right",
    }
    for fn in range(1, 13):
        qt_special[getattr(Qt.Key, f"Key_F{fn}")] = f"F{fn}"

    key_name = ""
    if is_keypad and Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
        key_name = f"Numpad {key - Qt.Key.Key_0}"
    elif is_keypad and key in (Qt.Key.Key_Plus, Qt.Key.Key_Minus, Qt.Key.Key_Asterisk, Qt.Key.Key_Slash, Qt.Key.Key_Period):
        kp_map = {
            Qt.Key.Key_Plus: "Numpad +",
            Qt.Key.Key_Minus: "Numpad -",
            Qt.Key.Key_Asterisk: "Numpad *",
            Qt.Key.Key_Slash: "Numpad /",
            Qt.Key.Key_Period: "Numpad .",
        }
        key_name = kp_map[key]
    elif key in qt_special:
        key_name = qt_special[key]
    elif 33 <= key <= 126:
        key_name = chr(key).upper()

    if not key_name:
        return ""
    return "+".join(mods + [key_name])


class GlobalHotkeyListener(QObject):
    """Background X11 RECORD global hotkey listener (works in Discord / games)."""
    triggered = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._local_dpy = None
        self._rec_dpy = None
        self._ctx = None
        self._keysym_map: Dict[int, str] = {}
        self._registered: Set[str] = set()
        self._last_fired: Dict[str, float] = {}
        self._lock = threading.Lock()
        self.enabled = True

    def is_supported(self) -> bool:
        return HAS_XLIB and bool(os.environ.get("DISPLAY")) and os.environ.get("QT_QPA_PLATFORM") != "offscreen"

    def set_hotkeys(self, combos: Set[str]) -> None:
        with self._lock:
            self._registered = {normalize_combo_str(c) for c in combos if c}
            self._registered.discard("")

    def start(self) -> bool:
        if self._running:
            return True
        if not self.is_supported():
            return False
        try:
            self._local_dpy = display.Display()
            self._rec_dpy = display.Display()
            if not self._rec_dpy.has_extension("RECORD"):
                self._close_displays()
                return False

            # Build reverse keysym lookup table
            for name in dir(XK):
                if name.startswith("XK_"):
                    val = getattr(XK, name)
                    if isinstance(val, int) and val != 0:
                        self._keysym_map[val] = name[3:]

            self._ctx = self._rec_dpy.record_create_context(
                0,
                [record.AllClients],
                [{
                    "core_requests": (0, 0),
                    "core_replies": (0, 0),
                    "ext_requests": (0, 0, 0, 0),
                    "ext_replies": (0, 0, 0, 0),
                    "delivered_events": (0, 0),
                    "device_events": (X.KeyPress, X.KeyRelease),
                    "errors": (0, 0),
                    "client_started": False,
                    "client_died": False,
                }],
            )
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, daemon=True)
            self._thread.start()
            return True
        except Exception:
            self._close_displays()
            return False

    def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        try:
            if self._local_dpy and self._ctx is not None:
                self._local_dpy.record_disable_context(self._ctx)
                self._local_dpy.flush()
        except Exception:
            pass
        if self._thread:
            self._thread.join(timeout=1.5)
            self._thread = None
        self._close_displays()

    def _close_displays(self) -> None:
        for d in (self._rec_dpy, self._local_dpy):
            if d is not None:
                try:
                    d.close()
                except Exception:
                    pass
        self._rec_dpy = None
        self._local_dpy = None
        self._ctx = None

    def _run_loop(self) -> None:
        try:
            self._rec_dpy.record_enable_context(self._ctx, self._on_event)
            self._rec_dpy.record_free_context(self._ctx)
        except Exception:
            pass

    def _keycode_to_name(self, keycode: int) -> str:
        if not self._local_dpy:
            return ""
        ks = self._local_dpy.keycode_to_keysym(keycode, 0)
        name = self._keysym_map.get(ks, "")
        if not name:
            ks1 = self._local_dpy.keycode_to_keysym(keycode, 1)
            name = self._keysym_map.get(ks1, "")
        if not name or name in MODIFIER_KEYSYMS:
            return ""
        if name in KEYSYM_ALIASES:
            return KEYSYM_ALIASES[name]
        if len(name) == 1:
            return name.upper()
        return name

    def _on_event(self, reply) -> None:
        if not self._running or not self.enabled:
            return
        if reply.category != record.FromServer or reply.client_swapped:
            return
        data = reply.data
        while len(data):
            event, data = rq.EventField(None).parse_binary_value(
                data, self._rec_dpy.display, None, None
            )
            if event.type != X.KeyPress:
                continue
            key_name = self._keycode_to_name(event.detail)
            if not key_name:
                continue

            mods = []
            st = event.state
            if st & X.ControlMask:
                mods.append("Ctrl")
            if st & X.Mod1Mask:
                mods.append("Alt")
            if st & X.ShiftMask:
                mods.append("Shift")
            if st & X.Mod4Mask:
                mods.append("Super")

            combo = "+".join(mods + [key_name])
            with self._lock:
                matched = combo in self._registered
                if matched:
                    now = time.monotonic()
                    if now - self._last_fired.get(combo, 0.0) < 0.22:
                        matched = False
                    else:
                        self._last_fired[combo] = now
            if matched:
                self.triggered.emit(combo)
