import base64
import hashlib
import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass
from typing import Optional, Tuple

import numpy as np
import requests

from backend.engine_bridge import decode_audio_to_pcm
from backend.myinstants import DATA_DIR, SOUNDS_DIR, ensure_dirs

TTS_CONFIG_FILE = os.path.join(DATA_DIR, "tts_config.json")


@dataclass
class TtsConfig:
    provider: str = "modelslab"  # "modelslab" | "vocalize" | "elevenlabs" | "openai_compat"
    api_key: str = ""
    voice_id: str = "petergriffin"
    custom_url: str = "https://api.vocalize.fm/v1/audio/speech"
    model: str = "rmvpe"


def load_tts_config() -> TtsConfig:
    ensure_dirs()
    if not os.path.exists(TTS_CONFIG_FILE):
        return TtsConfig()
    try:
        with open(TTS_CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return TtsConfig(**{k: v for k, v in data.items() if k in TtsConfig.__dataclass_fields__})
    except Exception:
        return TtsConfig()


def save_tts_config(cfg: TtsConfig) -> None:
    ensure_dirs()
    with open(TTS_CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(asdict(cfg), f, ensure_ascii=False, indent=2)


def _poll_modelslab_output(data: dict, api_key: str, timeout_s: int = 90) -> str:
    """Resolve ModelsLab immediate or async fetch_result audio URL."""
    status = str(data.get("status", "")).lower()
    if status == "error" or status == "failed":
        raise RuntimeError(data.get("message") or data.get("messege") or str(data))

    def extract_url(d: dict) -> Optional[str]:
        for key in ("output", "links", "proxy_links", "future_links"):
            val = d.get(key)
            if isinstance(val, list) and val:
                if isinstance(val[0], str) and val[0].startswith("http"):
                    return val[0]
            elif isinstance(val, str) and val.startswith("http"):
                return val
        return None

    out_url = extract_url(data)
    if status == "success" and out_url:
        return out_url

    fetch_url = data.get("fetch_result")
    if not fetch_url:
        if out_url:
            return out_url
        raise RuntimeError(f"ModelsLab beklenmeyen yanıt: {json.dumps(data)[:250]}")

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        time.sleep(1.5)
        r = requests.post(fetch_url, json={"key": api_key}, timeout=20)
        if r.status_code >= 400:
            continue
        res = r.json()
        st = str(res.get("status", "")).lower()
        if st in ("error", "failed"):
            raise RuntimeError(res.get("message") or res.get("messege") or str(res))
        u = extract_url(res)
        if st == "success" and u:
            return u
    raise RuntimeError("ModelsLab zaman aşımına uğradı.")


def convert_voice_modelslab(
    api_key: str,
    wav_or_audio_path: str,
    model_id: str = "petergriffin",
    pitch: int = 0,
    algorithm: str = "rmvpe",
) -> Tuple[str, np.ndarray]:
    """Convert recorded mic clip (or local audio file) using ModelsLab voice_cover API."""
    ensure_dirs()
    key = api_key.strip()
    if not key:
        raise ValueError("ModelsLab API anahtarı gerekli (modelslab.com hesabından alabilirsin).")
    if not os.path.exists(wav_or_audio_path):
        raise FileNotFoundError("Ses kaydı bulunamadı.")

    # Convert to compact MP3 so base64 upload is tiny & fast
    mp3_tmp = os.path.join(DATA_DIR, "mic_upload_tmp.mp3")
    cmd = [
        "ffmpeg", "-v", "error", "-y", "-i", wav_or_audio_path,
        "-ac", "1", "-ar", "44100", "-b:a", "96k", mp3_tmp,
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=20)
    src_for_b64 = mp3_tmp if (res.returncode == 0 and os.path.exists(mp3_tmp)) else wav_or_audio_path

    with open(src_for_b64, "rb") as f:
        b64_audio = base64.b64encode(f.read()).decode("ascii")

    payload = {
        "key": key,
        "init_audio": b64_audio,
        "base64": True,
        "model_id": (model_id or "petergriffin").strip(),
        "algorithm": (algorithm or "rmvpe").strip(),
        "pitch": int(pitch),
    }

    resp = requests.post("https://modelslab.com/api/v6/voice/voice_cover", json=payload, timeout=45)
    if resp.status_code >= 400:
        raise RuntimeError(f"ModelsLab HTTP {resp.status_code}: {resp.text[:250]}")

    data = resp.json()
    audio_url = _poll_modelslab_output(data, key)

    dl = requests.get(audio_url, timeout=30)
    dl.raise_for_status()
    uid = hashlib.md5(f"ml:{model_id}:{audio_url}".encode()).hexdigest()[:12]
    dest = os.path.join(SOUNDS_DIR, f"ml_{model_id}_{uid}.mp3")
    with open(dest, "wb") as f:
        f.write(dl.content)

    pcm = decode_audio_to_pcm(dest)
    return dest, pcm


def synthesize_tts(cfg: TtsConfig, text: str) -> Tuple[str, np.ndarray]:
    """Call configured TTS API, save MP3 to sounds dir, and decode to stereo 48kHz PCM."""
    ensure_dirs()
    clean_text = text.strip()
    if not clean_text:
        raise ValueError("Metin boş olamaz.")
    if not cfg.api_key.strip():
        raise ValueError("API anahtarı gerekli (ayarlardan girin).")

    voice_id = cfg.voice_id.strip() or "petergriffin"
    uid = hashlib.md5(f"{cfg.provider}:{voice_id}:{clean_text}".encode()).hexdigest()[:12]
    dest = os.path.join(SOUNDS_DIR, f"tts_{uid}.mp3")

    if cfg.provider == "modelslab":
        key = cfg.api_key.strip()
        payload = {
            "key": key,
            "prompt": clean_text,
            "voice_id": voice_id,
            "language": "english",
        }
        resp = requests.post("https://modelslab.com/api/v6/voice/text_to_audio", json=payload, timeout=45)
        if resp.status_code >= 400:
            raise RuntimeError(f"ModelsLab HTTP {resp.status_code}: {resp.text[:250]}")
        out_url = _poll_modelslab_output(resp.json(), key)
        dl = requests.get(out_url, timeout=30)
        dl.raise_for_status()
        with open(dest, "wb") as f:
            f.write(dl.content)
        pcm = decode_audio_to_pcm(dest)
        return dest, pcm

    if cfg.provider == "elevenlabs":
        url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
        headers = {
            "xi-api-key": cfg.api_key.strip(),
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "text": clean_text,
            "model_id": cfg.model.strip() or "eleven_multilingual_v2",
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
    elif cfg.provider == "vocalize":
        url = "https://api.vocalize.fm/v1/tts/stream"
        headers = {
            "Authorization": f"Bearer {cfg.api_key.strip()}",
            "Content-Type": "application/json",
        }
        payload = {
            "voice_id": voice_id,
            "text": clean_text,
            "model": cfg.model.strip() or "vocalize-tts",
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=30)
        if resp.status_code in (404, 405):
            resp = requests.post(
                "https://api.vocalize.fm/v1/audio/speech",
                headers=headers,
                json={"model": payload["model"], "voice": voice_id, "input": clean_text},
                timeout=30,
            )
    else:
        url = cfg.custom_url.strip()
        if not url:
            raise ValueError("Özel API URL'si boş.")
        headers = {
            "Authorization": f"Bearer {cfg.api_key.strip()}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": cfg.model.strip() or "tts-1",
            "voice": voice_id,
            "input": clean_text,
        }
        resp = requests.post(url, headers=headers, json=payload, timeout=30)

    if resp.status_code >= 400:
        msg = resp.text[:300].strip()
        raise RuntimeError(f"API hatası ({resp.status_code}): {msg}")

    content_type = resp.headers.get("Content-Type", "").lower()
    if "application/json" in content_type or len(resp.content) < 256:
        raise RuntimeError(f"Beklenen ses verisi gelmedi: {resp.text[:250]}")

    with open(dest, "wb") as f:
        f.write(resp.content)

    pcm = decode_audio_to_pcm(dest)
    return dest, pcm
