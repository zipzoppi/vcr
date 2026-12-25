import hashlib
import json
import os
import re
import shutil
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional
from urllib.parse import quote_plus

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.myinstants.com"
DATA_DIR = os.path.expanduser("~/.local/share/ses-degistirici")
SOUNDS_DIR = os.path.join(DATA_DIR, "sounds")
LIBRARY_FILE = os.path.join(DATA_DIR, "library.json")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

PLAY_RE = re.compile(r"play\(\s*'([^']+)'")
COLOR_RE = re.compile(r"background-color\s*:\s*(#[0-9a-fA-F]{3,8})")


@dataclass
class MyInstantItem:
    id: str
    title: str
    audio_url: str
    color: str = "#ff3b30"
    page_url: str = ""


@dataclass
class SoundboardEntry:
    id: str
    title: str
    file_path: str
    color: str = "#e94560"
    volume: float = 1.0
    hotkey: str = ""


def ensure_dirs() -> None:
    os.makedirs(SOUNDS_DIR, exist_ok=True)


def _parse_instants_html(html: str) -> List[MyInstantItem]:
    soup = BeautifulSoup(html, "html.parser")
    items: List[MyInstantItem] = []
    for card in soup.select(".instant"):
        btn = card.select_one("button.small-button")
        link = card.select_one("a.instant-link")
        if not btn or not link:
            continue
        onclick = btn.get("onclick", "")
        m = PLAY_RE.search(onclick)
        if not m:
            continue
        rel_audio = m.group(1)
        audio_url = rel_audio if rel_audio.startswith("http") else f"{BASE_URL}{rel_audio}"
        title = link.get_text(strip=True) or "İsimsiz Ses"
        href = link.get("href", "")
        page_url = f"{BASE_URL}{href}" if href.startswith("/") else href

        color = "#e94560"
        circle = card.select_one(".circle")
        if circle:
            cm = COLOR_RE.search(circle.get("style", ""))
            if cm:
                color = cm.group(1)

        item_id = hashlib.md5(audio_url.encode()).hexdigest()[:12]
        items.append(MyInstantItem(
            id=item_id,
            title=title,
            audio_url=audio_url,
            color=color,
            page_url=page_url,
        ))
    return items


def fetch_instants(mode: str = "tr", query: str = "", page: int = 1) -> List[MyInstantItem]:
    if mode == "search" and query.strip():
        url = f"{BASE_URL}/en/search/?name={quote_plus(query.strip())}&page={page}"
    elif mode == "global":
        url = f"{BASE_URL}/en/index/us/?page={page}"
    elif mode == "memes":
        url = f"{BASE_URL}/en/categories/memes/?page={page}"
    elif mode == "games":
        url = f"{BASE_URL}/en/categories/games/?page={page}"
    else:
        url = f"{BASE_URL}/en/index/tr/?page={page}"

    resp = requests.get(url, headers=HEADERS, timeout=12)
    resp.raise_for_status()
    return _parse_instants_html(resp.text)


def download_sound(item: MyInstantItem) -> str:
    ensure_dirs()
    ext = os.path.splitext(item.audio_url.split("?")[0])[1] or ".mp3"
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", item.title.lower()).strip("_")[:40]
    filename = f"{safe_name}_{item.id}{ext}"
    dest = os.path.join(SOUNDS_DIR, filename)
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return dest
    resp = requests.get(item.audio_url, headers=HEADERS, timeout=15)
    resp.raise_for_status()
    with open(dest, "wb") as f:
        f.write(resp.content)
    return dest


def import_local_sound(src_path: str) -> SoundboardEntry:
    ensure_dirs()
    base = os.path.basename(src_path)
    title = os.path.splitext(base)[0]
    uid = hashlib.md5(f"{src_path}:{os.path.getsize(src_path)}".encode()).hexdigest()[:12]
    ext = os.path.splitext(base)[1] or ".mp3"
    dest = os.path.join(SOUNDS_DIR, f"local_{uid}{ext}")
    if not os.path.exists(dest):
        shutil.copy2(src_path, dest)
    return SoundboardEntry(id=uid, title=title, file_path=dest, color="#3b82f6", volume=1.0)


def load_library() -> List[SoundboardEntry]:
    ensure_dirs()
    if not os.path.exists(LIBRARY_FILE):
        return []
    try:
        with open(LIBRARY_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        entries = []
        for row in raw:
            if os.path.exists(row.get("file_path", "")):
                entries.append(SoundboardEntry(**row))
        return entries
    except Exception:
        return []


def save_library(entries: List[SoundboardEntry]) -> None:
    ensure_dirs()
    with open(LIBRARY_FILE, "w", encoding="utf-8") as f:
        json.dump([asdict(e) for e in entries], f, ensure_ascii=False, indent=2)
