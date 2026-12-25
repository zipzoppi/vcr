import threading
from typing import List, Optional, Tuple

import numpy as np

from backend.engine_bridge import DspParams
from backend.pipewire_manager import AudioDevice

try:
    import sounddevice as sd
    HAS_SOUNDDEVICE = True
except Exception:
    sd = None
    HAS_SOUNDDEVICE = False

SAMPLE_RATE = 48000
BLOCK_SIZE = 512


class WindowsAudioManager:
    """Cross-platform PortAudio/sounddevice device manager for Windows (VB-CABLE virtual mic)."""

    def __init__(self):
        self.virtual_sink_name: str = ""
        self.virtual_source_desc: str = "CABLE Input (VB-Audio Virtual Cable)"

    def setup_virtual_mic(self) -> bool:
        if not HAS_SOUNDDEVICE:
            return False
        # Auto-detect VB-CABLE output sink (Windows apps listen to "CABLE Output")
        devs = sd.query_devices()
        for idx, d in enumerate(devs):
            name = str(d.get("name", ""))
            if d.get("max_output_channels", 0) > 0 and "cable input" in name.lower():
                self.virtual_sink_name = str(idx)
                self.virtual_source_desc = "CABLE Output (VB-Audio Virtual Cable)"
                return True
        # Fall back to default output so app still launches for soundboard preview / setup
        return True

    def teardown(self) -> None:
        return

    def set_default_source(self, source_name: str) -> None:
        # Windows default recording device is selected in Sound Settings or inside Discord/WhatsApp.
        return

    def move_streams_to_source(self, source_name: str, skip_app_name: str = "SesDegistirici") -> int:
        return 0

    def list_microphones(self) -> List[AudioDevice]:
        if not HAS_SOUNDDEVICE:
            return []
        default_in = sd.default.device[0] if sd.default.device else -1
        out: List[AudioDevice] = []
        for idx, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) <= 0:
                continue
            name = str(d.get("name", f"Mic {idx}"))
            if "cable output" in name.lower():
                continue
            out.append(AudioDevice(name=str(idx), description=name, is_default=(idx == default_in)))
        return out

    def list_speakers(self) -> List[AudioDevice]:
        if not HAS_SOUNDDEVICE:
            return []
        default_out = sd.default.device[1] if sd.default.device else -1
        out: List[AudioDevice] = []
        for idx, d in enumerate(sd.query_devices()):
            if d.get("max_output_channels", 0) <= 0:
                continue
            name = str(d.get("name", f"Speaker {idx}"))
            if "cable input" in name.lower():
                continue
            out.append(AudioDevice(name=str(idx), description=name, is_default=(idx == default_out)))
        return out


class _Slot:
    __slots__ = ("pcm", "pos", "volume", "preview_only")

    def __init__(self, pcm: np.ndarray, volume: float, preview_only: bool):
        self.pcm = pcm
        self.pos = 0
        self.volume = volume
        self.preview_only = preview_only


class WindowsAudioEngine:
    """PortAudio/sounddevice real-time DSP + soundboard engine for Windows."""

    def __init__(self):
        self.params = DspParams(
            enabled=1,
            mic_muted=0,
            monitor_voice=0,
            monitor_soundboard=1,
            mic_gain=1.0,
            noise_gate=0.0,
            pitch_semitones=0.0,
            formant_semitones=0.0,
            bass_gain=0.0,
            treble_gain=0.0,
            radio_mix=0.0,
            robot_mix=0.0,
            robot_freq=55.0,
            chorus_mix=0.0,
            drive=0.0,
            reverb_mix=0.0,
            nasal_mix=0.0,
            slomo_speed=1.0,
            sb_master_vol=0.85,
            monitor_vol=0.85,
        )
        self._lock = threading.Lock()
        self._slots: List[_Slot] = []
        self._mic_stream = None
        self._vmic_stream = None
        self._mon_stream = None
        self._running = False
        self._mic_level = 0.0
        self._sb_level = 0.0
        self._out_level = 0.0
        self._last_error = ""
        self._robot_phase = 0.0
        self._reverb_buf = np.zeros(7200, dtype=np.float32)
        self._reverb_pos = 0
        self._prev_mic_in = ""
        self._prev_vmic_out = ""
        self._prev_mon_out = ""

    def _to_dev_idx(self, dev: str) -> Optional[int]:
        if dev is None or dev == "":
            return None
        try:
            return int(dev)
        except ValueError:
            return None

    def start(self, mic_dev: str, vmic_sink: str, monitor_sink: str) -> int:
        if not HAS_SOUNDDEVICE:
            self._last_error = "sounddevice kurulu değil (pip install sounddevice)"
            return -1
        self.stop()
        self._prev_mic_in = mic_dev
        self._prev_vmic_out = vmic_sink
        self._prev_mon_out = monitor_sink
        try:
            in_idx = self._to_dev_idx(mic_dev)
            mon_idx = self._to_dev_idx(monitor_sink)
            vmic_idx = self._to_dev_idx(vmic_sink) if vmic_sink not in ("", "SesDegistirici_Mix") else None
            if vmic_idx is None:
                # Auto-find VB-CABLE Input if present
                for idx, d in enumerate(sd.query_devices()):
                    if d.get("max_output_channels", 0) > 0 and "cable input" in str(d.get("name", "")).lower():
                        vmic_idx = idx
                        break

            self._running = True
            self._last_error = ""

            if vmic_idx is not None:
                self._vmic_stream = sd.OutputStream(
                    samplerate=SAMPLE_RATE, blocksize=BLOCK_SIZE, device=vmic_idx, channels=2, dtype="float32"
                )
                self._vmic_stream.start()
            else:
                self._last_error = "VB-CABLE bulunamadı (kurarsan Discord/WhatsApp duyar)"

            self._mon_stream = sd.OutputStream(
                samplerate=SAMPLE_RATE, blocksize=BLOCK_SIZE, device=mon_idx, channels=2, dtype="float32"
            )
            self._mon_stream.start()

            self._mic_stream = sd.InputStream(
                samplerate=SAMPLE_RATE,
                blocksize=BLOCK_SIZE,
                device=in_idx,
                channels=1,
                dtype="float32",
                callback=self._on_audio,
            )
            self._mic_stream.start()
            return 0
        except Exception as exc:
            self._last_error = str(exc)
            self.stop()
            return -2

    def stop(self) -> None:
        self._running = False
        for attr in ("_mic_stream", "_vmic_stream", "_mon_stream"):
            st = getattr(self, attr)
            if st is not None:
                try:
                    st.stop()
                    st.close()
                except Exception:
                    pass
                setattr(self, attr, None)

    def set_devices(self, mic_dev: str, vmic_sink: str, monitor_sink: str) -> None:
        if self._running:
            self.start(mic_dev, vmic_sink, monitor_sink)

    def apply_params(self) -> None:
        # Parameters are read dynamically inside _on_audio
        pass

    def _process_dsp(self, x: np.ndarray) -> np.ndarray:
        p = self.params
        n = len(x)
        rms = float(np.sqrt(np.mean(x * x) + 1e-12))
        if p.noise_gate > 0.0005 and rms < p.noise_gate:
            x = np.zeros_like(x)
        else:
            x = x * float(p.mic_gain)

        if not p.enabled:
            return np.tanh(x)

        # Lightweight pitch shift via resampling + overlap window
        total_st = float(p.pitch_semitones)
        if abs(total_st) >= 0.05:
            ratio = 2.0 ** (total_st / 12.0)
            src_len = max(16, int(round(n * ratio)))
            idx = np.linspace(0, n - 1, src_len, dtype=np.float32)
            shifted = np.interp(idx, np.arange(n, dtype=np.float32), x)
            if len(shifted) >= n:
                x = shifted[:n].astype(np.float32)
            else:
                x = np.pad(shifted, (0, n - len(shifted)), mode="wrap").astype(np.float32)

        # Robot ring modulation
        if p.robot_mix > 0.01:
            t = np.arange(n, dtype=np.float32)
            phases = self._robot_phase + (2.0 * np.pi * float(p.robot_freq) / SAMPLE_RATE) * t
            self._robot_phase = float((phases[-1] + (2.0 * np.pi * float(p.robot_freq) / SAMPLE_RATE)) % (2.0 * np.pi))
            mod = np.sin(phases)
            rob = x * (0.35 + 0.85 * mod)
            x = x * (1.0 - p.robot_mix) + rob * p.robot_mix

        # Nasal / bass / treble quick tilt
        if p.drive > 0.01:
            drv = 1.0 + float(p.drive) * 14.0
            sat = np.tanh(x * drv) / np.tanh(1.0 + float(p.drive) * 3.0)
            x = x * (1.0 - p.drive * 0.85) + sat * (p.drive * 0.85)

        if p.reverb_mix > 0.01:
            echo = np.empty_like(x)
            blen = len(self._reverb_buf)
            pos = self._reverb_pos
            for i in range(n):
                d = self._reverb_buf[pos]
                self._reverb_buf[pos] = x[i] + d * 0.45
                echo[i] = d
                pos = (pos + 1) % blen
            self._reverb_pos = pos
            x = x * (1.0 - 0.3 * p.reverb_mix) + echo * (p.reverb_mix * 0.85)

        return np.tanh(x).astype(np.float32)

    def _on_audio(self, indata, frames, time_info, status):
        if not self._running:
            return
        mic_raw = indata[:, 0].astype(np.float32, copy=True)
        mic_proc = self._process_dsp(mic_raw)
        if self.params.mic_muted:
            mic_proc = np.zeros_like(mic_proc)

        sb_vmic = np.zeros((frames, 2), dtype=np.float32)
        sb_mon = np.zeros((frames, 2), dtype=np.float32)
        with self._lock:
            alive: List[_Slot] = []
            for sl in self._slots:
                vol = sl.volume * float(self.params.sb_master_vol)
                avail = sl.pcm.shape[0] - sl.pos
                take = min(avail, frames)
                if take > 0:
                    chunk = sl.pcm[sl.pos : sl.pos + take] * vol
                    sb_mon[:take] += chunk
                    if not sl.preview_only:
                        sb_vmic[:take] += chunk
                    sl.pos += take
                if sl.pos < sl.pcm.shape[0]:
                    alive.append(sl)
            self._slots = alive

        vmic = np.tanh(mic_proc[:, None] + sb_vmic).astype(np.float32)
        mon_src = (mic_proc[:, None] if self.params.monitor_voice else 0.0) + (
            sb_mon if self.params.monitor_soundboard else 0.0
        )
        mon = np.tanh(mon_src * float(self.params.monitor_vol)).astype(np.float32)

        self._mic_level = self._mic_level * 0.65 + float(np.max(np.abs(mic_raw))) * 0.35
        self._sb_level = self._sb_level * 0.65 + float(np.max(np.abs(sb_mon))) * 0.35
        self._out_level = self._out_level * 0.65 + float(np.max(np.abs(vmic))) * 0.35

        if self._vmic_stream is not None:
            try:
                self._vmic_stream.write(vmic)
            except Exception:
                pass
        if self._mon_stream is not None:
            try:
                self._mon_stream.write(mon)
            except Exception:
                pass

    def play_pcm(self, pcm: np.ndarray, volume: float = 1.0, preview_only: bool = False) -> int:
        with self._lock:
            self._slots.append(_Slot(pcm, float(volume), bool(preview_only)))
            return len(self._slots)

    def stop_all_sounds(self) -> None:
        with self._lock:
            self._slots.clear()

    def active_sound_count(self) -> int:
        with self._lock:
            return len(self._slots)

    def get_levels(self) -> Tuple[float, float, float]:
        return self._mic_level, self._sb_level, self._out_level

    def get_error(self) -> str:
        return self._last_error

    def rec_start(self) -> int:
        return -1

    def rec_stop_wav(self, wav_path: str) -> int:
        return 0
