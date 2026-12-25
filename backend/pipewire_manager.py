import json
import subprocess
from dataclasses import dataclass
from typing import List, Optional

VIRTUAL_SINK_NAME = "SesDegistirici_Mix"
VIRTUAL_SOURCE_NAME = "SesDegistirici_Mic"
VIRTUAL_SOURCE_DESC = "SesDegistirici Sanal Mikrofon"


@dataclass
class AudioDevice:
    name: str
    description: str
    is_default: bool = False


class PipeWireManager:
    def __init__(self):
        self.sink_module_id: Optional[str] = None
        self.source_module_id: Optional[str] = None
        self._prev_default_source: Optional[str] = None

    def _run(self, args: List[str]) -> str:
        res = subprocess.run(args, capture_output=True, text=True, timeout=5)
        return res.stdout.strip()

    def get_default_source(self) -> str:
        return self._run(["pactl", "get-default-source"])

    def get_default_sink(self) -> str:
        return self._run(["pactl", "get-default-sink"])

    def set_default_source(self, source_name: str) -> None:
        subprocess.run(["pactl", "set-default-source", source_name], capture_output=True, timeout=5)

    def move_streams_to_source(self, source_name: str, skip_app_name: str = "SesDegistirici") -> int:
        """Move active recording streams (e.g. WhatsApp/Chrome/Firefox/Discord) to source_name."""
        raw = self._run(["pactl", "-f", "json", "list", "source-outputs"])
        moved = 0
        try:
            items = json.loads(raw)
        except Exception:
            return 0
        for item in items:
            idx = item.get("index")
            props = item.get("properties") or {}
            app_name = str(props.get("application.name", ""))
            if skip_app_name and skip_app_name.lower() in app_name.lower():
                continue
            if idx is None:
                continue
            res = subprocess.run(
                ["pactl", "move-source-output", str(idx), source_name],
                capture_output=True,
                timeout=5,
            )
            if res.returncode == 0:
                moved += 1
        return moved

    def cleanup_orphans(self) -> None:
        out = self._run(["pactl", "list", "short", "modules"])
        to_unload = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3:
                mod_id, _, args = parts[0], parts[1], parts[2]
                if VIRTUAL_SINK_NAME in args or VIRTUAL_SOURCE_NAME in args:
                    to_unload.append(mod_id)
        for mod_id in reversed(to_unload):
            subprocess.run(["pactl", "unload-module", mod_id], capture_output=True, timeout=5)

    def setup_virtual_mic(self) -> bool:
        self.cleanup_orphans()
        cur_def = self.get_default_source()
        if cur_def and cur_def != VIRTUAL_SOURCE_NAME and not cur_def.endswith(".monitor"):
            self._prev_default_source = cur_def

        res1 = subprocess.run(
            [
                "pactl",
                "load-module",
                "module-null-sink",
                f"sink_name={VIRTUAL_SINK_NAME}",
                f"sink_properties=device.description=\"{VIRTUAL_SINK_NAME}\"",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res1.returncode != 0:
            return False
        self.sink_module_id = res1.stdout.strip()

        res2 = subprocess.run(
            [
                "pactl",
                "load-module",
                "module-remap-source",
                f"master={VIRTUAL_SINK_NAME}.monitor",
                f"source_name={VIRTUAL_SOURCE_NAME}",
                f"source_properties=device.description=\"{VIRTUAL_SOURCE_DESC}\"",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res2.returncode != 0:
            self.teardown()
            return False
        self.source_module_id = res2.stdout.strip()
        return True

    def teardown(self) -> None:
        if self._prev_default_source and self.get_default_source() == VIRTUAL_SOURCE_NAME:
            self.set_default_source(self._prev_default_source)
        if self.source_module_id:
            subprocess.run(["pactl", "unload-module", self.source_module_id], capture_output=True, timeout=5)
            self.source_module_id = None
        if self.sink_module_id:
            subprocess.run(["pactl", "unload-module", self.sink_module_id], capture_output=True, timeout=5)
            self.sink_module_id = None
        self.cleanup_orphans()

    def list_microphones(self) -> List[AudioDevice]:
        default_src = self.get_default_source()
        raw = self._run(["pactl", "-f", "json", "list", "sources"])
        devices: List[AudioDevice] = []
        try:
            items = json.loads(raw)
        except Exception:
            return devices
        for item in items:
            name = item.get("name", "")
            if not name or name.endswith(".monitor"):
                continue
            if name in (VIRTUAL_SOURCE_NAME, f"{VIRTUAL_SINK_NAME}.monitor"):
                continue
            desc = item.get("description") or name
            devices.append(AudioDevice(name=name, description=desc, is_default=(name == default_src)))
        return devices

    def list_speakers(self) -> List[AudioDevice]:
        default_sink = self.get_default_sink()
        raw = self._run(["pactl", "-f", "json", "list", "sinks"])
        devices: List[AudioDevice] = []
        try:
            items = json.loads(raw)
        except Exception:
            return devices
        for item in items:
            name = item.get("name", "")
            if not name or name == VIRTUAL_SINK_NAME:
                continue
            desc = item.get("description") or name
            devices.append(AudioDevice(name=name, description=desc, is_default=(name == default_sink)))
        return devices
