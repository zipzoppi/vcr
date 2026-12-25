import ctypes
import os
import subprocess
from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np


class DspParams(ctypes.Structure):
    _fields_ = [
        ("enabled", ctypes.c_int),
        ("mic_muted", ctypes.c_int),
        ("monitor_voice", ctypes.c_int),
        ("monitor_soundboard", ctypes.c_int),
        ("mic_gain", ctypes.c_float),
        ("noise_gate", ctypes.c_float),
        ("pitch_semitones", ctypes.c_float),
        ("formant_semitones", ctypes.c_float),
        ("bass_gain", ctypes.c_float),
        ("treble_gain", ctypes.c_float),
        ("radio_mix", ctypes.c_float),
        ("robot_mix", ctypes.c_float),
        ("robot_freq", ctypes.c_float),
        ("chorus_mix", ctypes.c_float),
        ("drive", ctypes.c_float),
        ("reverb_mix", ctypes.c_float),
        ("nasal_mix", ctypes.c_float),
        ("slomo_speed", ctypes.c_float),
        ("sb_master_vol", ctypes.c_float),
        ("monitor_vol", ctypes.c_float),
    ]


@dataclass
class VoicePreset:
    key: str
    name: str
    emoji: str
    desc: str
    pitch_semitones: float = 0.0
    formant_semitones: float = 0.0
    bass_gain: float = 0.0
    treble_gain: float = 0.0
    radio_mix: float = 0.0
    robot_mix: float = 0.0
    robot_freq: float = 55.0
    chorus_mix: float = 0.0
    drive: float = 0.0
    reverb_mix: float = 0.0
    nasal_mix: float = 0.0
    slomo_speed: float = 1.0


VOICE_PRESETS: Dict[str, VoicePreset] = {
    "normal": VoicePreset("normal", "Normal", "🎙️", "Doğal sesin (efektsiz)"),
    "agir_cekim": VoicePreset(
        "agir_cekim", "Ağır Çekim", "🐢", "Gerçek zamanlı yavaşlatılmış ağır çekim konuşma",
        pitch_semitones=-2.8, formant_semitones=-1.5, bass_gain=0.25, reverb_mix=0.15, slomo_speed=0.60
    ),
    "peter": VoicePreset(
        "peter", "Peter Griffin", "👓", "Kalın boğaz (formant) + neşeli perde + nazal ton",
        pitch_semitones=1.8, formant_semitones=-3.6, bass_gain=0.35, treble_gain=-0.25, nasal_mix=0.80, drive=0.06
    ),
    "kalin": VoicePreset(
        "kalin", "Kalın / Derin", "🗿", "Koyu, kalın erkek/gigachad sesi",
        pitch_semitones=-4.5, formant_semitones=-3.5, bass_gain=0.45, treble_gain=-0.15
    ),
    "ince": VoicePreset(
        "ince", "Sincap / İnce", "🐿️", "Yüksek perdeli eğlenceli ses",
        pitch_semitones=7.5, formant_semitones=7.5, bass_gain=-0.35, treble_gain=0.35
    ),
    "kadin": VoicePreset(
        "kadin", "İnce (Kadın)", "👩", "Daha ince ve parlak ton",
        pitch_semitones=4.8, formant_semitones=3.2, bass_gain=-0.35, treble_gain=0.4
    ),
    "erkek": VoicePreset(
        "erkek", "Kalın (Erkek)", "🧔", "Daha kalın ve tok ton",
        pitch_semitones=-3.8, formant_semitones=-2.6, bass_gain=0.4, treble_gain=-0.2
    ),
    "robot": VoicePreset(
        "robot", "Robot", "🤖", "Metalik sibernetik ses",
        pitch_semitones=-1.0, formant_semitones=-1.0, robot_mix=0.88, robot_freq=62.0, drive=0.15
    ),
    "seytan": VoicePreset(
        "seytan", "Şeytan / Canavar", "😈", "Karanlık, yankılı korkunç ses",
        pitch_semitones=-6.5, formant_semitones=-5.5, bass_gain=0.6, chorus_mix=0.75, drive=0.35, reverb_mix=0.45
    ),
    "telsiz": VoicePreset(
        "telsiz", "Telsiz / Polis", "📻", "Askeri telsiz / walkie-talkie",
        radio_mix=0.95, drive=0.42, treble_gain=0.25
    ),
    "magara": VoicePreset(
        "magara", "Mağara / Yankı", "🕳️", "Geniş yankılı mağara akustiği",
        reverb_mix=0.82, chorus_mix=0.2
    ),
    "uzayli": VoicePreset(
        "uzayli", "Uzaylı", "👽", "Frekans modülasyonlu uzaylı sesi",
        pitch_semitones=2.5, formant_semitones=2.5, robot_mix=0.65, robot_freq=115.0, chorus_mix=0.65, reverb_mix=0.35
    ),
    "vader": VoicePreset(
        "vader", "Karanlık Maske", "🪖", "Maskeli kalın nefes/radyo sesi",
        pitch_semitones=-4.8, formant_semitones=-4.0, bass_gain=0.5, radio_mix=0.45, robot_mix=0.25, robot_freq=42.0, reverb_mix=0.25
    ),
    "bozuk": VoicePreset(
        "bozuk", "Kötü Mikrofon", "💥", "Meme mikrofon / aşırı doygunluk",
        radio_mix=0.55, drive=0.95, bass_gain=0.5
    ),
}


def decode_audio_to_pcm(file_path: str) -> np.ndarray:
    """Decode any audio file via ffmpeg into stereo float32 @ 48000Hz numpy array (N, 2)."""
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-i", file_path,
        "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", "48000", "pipe:1"
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=30)
    if res.returncode != 0 or not res.stdout:
        raise RuntimeError(f"Ses çözülemedi: {res.stderr.decode(errors='ignore')}")
    arr = np.frombuffer(res.stdout, dtype=np.float32)
    frames = len(arr) // 2
    if frames == 0:
        raise RuntimeError("Ses dosyası boş")
    return np.ascontiguousarray(arr[: frames * 2].reshape(frames, 2), dtype=np.float32)


class AudioEngineBridge:
    def __init__(self, so_path: str):
        if not os.path.exists(so_path):
            raise FileNotFoundError(f"Ses motoru bulunamadı: {so_path}")
        self.lib = ctypes.CDLL(so_path)

        self.lib.eng_start.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
        self.lib.eng_start.restype = ctypes.c_int

        self.lib.eng_stop.argtypes = []
        self.lib.eng_stop.restype = None

        self.lib.eng_set_devices.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p]
        self.lib.eng_set_devices.restype = None

        self.lib.eng_set_params.argtypes = [ctypes.POINTER(DspParams)]
        self.lib.eng_set_params.restype = None

        self.lib.eng_play_pcm.argtypes = [
            ctypes.POINTER(ctypes.c_float), ctypes.c_size_t, ctypes.c_float, ctypes.c_int
        ]
        self.lib.eng_play_pcm.restype = ctypes.c_int

        self.lib.eng_stop_all_sounds.argtypes = []
        self.lib.eng_stop_all_sounds.restype = None

        self.lib.eng_active_sound_count.argtypes = []
        self.lib.eng_active_sound_count.restype = ctypes.c_int

        self.lib.eng_get_levels.argtypes = [
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float),
        ]
        self.lib.eng_get_levels.restype = None

        self.lib.eng_get_error.argtypes = []
        self.lib.eng_get_error.restype = ctypes.c_char_p

        self.lib.eng_rec_start.argtypes = []
        self.lib.eng_rec_start.restype = ctypes.c_int

        self.lib.eng_rec_stop_wav.argtypes = [ctypes.c_char_p]
        self.lib.eng_rec_stop_wav.restype = ctypes.c_int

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

    def start(self, mic_dev: str, vmic_sink: str, monitor_sink: str) -> int:
        rc = self.lib.eng_start(
            mic_dev.encode() if mic_dev else None,
            vmic_sink.encode() if vmic_sink else None,
            monitor_sink.encode() if monitor_sink else None,
        )
        self.apply_params()
        return rc

    def stop(self) -> None:
        self.lib.eng_stop()

    def set_devices(self, mic_dev: str, vmic_sink: str, monitor_sink: str) -> None:
        self.lib.eng_set_devices(
            mic_dev.encode() if mic_dev else None,
            vmic_sink.encode() if vmic_sink else None,
            monitor_sink.encode() if monitor_sink else None,
        )

    def apply_params(self) -> None:
        self.lib.eng_set_params(ctypes.byref(self.params))

    def play_pcm(self, pcm: np.ndarray, volume: float = 1.0, preview_only: bool = False) -> int:
        ptr = pcm.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        return self.lib.eng_play_pcm(ptr, pcm.shape[0], float(volume), 1 if preview_only else 0)

    def stop_all_sounds(self) -> None:
        self.lib.eng_stop_all_sounds()

    def active_sound_count(self) -> int:
        return self.lib.eng_active_sound_count()

    def get_levels(self) -> Tuple[float, float, float]:
        m, s, o = ctypes.c_float(0.0), ctypes.c_float(0.0), ctypes.c_float(0.0)
        self.lib.eng_get_levels(ctypes.byref(m), ctypes.byref(s), ctypes.byref(o))
        return float(m.value), float(s.value), float(o.value)

    def get_error(self) -> str:
        raw = self.lib.eng_get_error()
        return raw.decode(errors="ignore") if raw else ""

    def rec_start(self) -> int:
        return self.lib.eng_rec_start()

    def rec_stop_wav(self, wav_path: str) -> int:
        return self.lib.eng_rec_stop_wav(wav_path.encode())
