import os
import traceback
from typing import Dict, List, Optional, Set

import numpy as np
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QFont, QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from backend.engine_bridge import (
    VOICE_PRESETS,
    AudioEngineBridge,
    VoicePreset,
    decode_audio_to_pcm,
)
from backend.global_hotkeys import (
    GlobalHotkeyListener,
    normalize_combo_str,
    qt_key_event_to_combo,
)
from backend.myinstants import (
    DATA_DIR,
    MyInstantItem,
    SoundboardEntry,
    download_sound,
    fetch_instants,
    import_local_sound,
    load_library,
    save_library,
)
from backend.pipewire_manager import VIRTUAL_SINK_NAME, VIRTUAL_SOURCE_NAME, PipeWireManager
from backend.tts_client import (
    TtsConfig,
    convert_voice_modelslab,
    load_tts_config,
    save_tts_config,
    synthesize_tts,
)


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #11131a;
    color: #e6e9f2;
    font-family: 'Inter', 'Ubuntu', 'Segoe UI', sans-serif;
    font-size: 13px;
}
QFrame#TopBar, QFrame#Panel {
    background-color: #191c26;
    border: 1px solid #262b38;
    border-radius: 12px;
}
QTabWidget::pane {
    border: 1px solid #262b38;
    border-radius: 12px;
    background-color: #161922;
    padding: 8px;
}
QTabBar::tab {
    background-color: #1c202c;
    color: #9aa4bf;
    padding: 10px 22px;
    margin-right: 6px;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #5b6ef5;
    color: #ffffff;
}
QPushButton {
    background-color: #232838;
    color: #e6e9f2;
    border: 1px solid #32384d;
    border-radius: 8px;
    padding: 7px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2d3347;
    border-color: #5b6ef5;
}
QPushButton:pressed {
    background-color: #1d2130;
}
QPushButton#PrimaryBtn {
    background-color: #5b6ef5;
    border-color: #5b6ef5;
    color: #ffffff;
}
QPushButton#PrimaryBtn:hover {
    background-color: #6d7ef7;
}
QPushButton#DangerBtn {
    background-color: #d9384a;
    border-color: #d9384a;
    color: #ffffff;
}
QPushButton#DangerBtn:hover {
    background-color: #ef4457;
}
QPushButton#SuccessBtn {
    background-color: #1f9d63;
    border-color: #1f9d63;
    color: #ffffff;
}
QPushButton:checked#ToggleBtn {
    background-color: #5b6ef5;
    border-color: #7c8cff;
    color: #ffffff;
}
QPushButton:checked#MuteBtn {
    background-color: #d9384a;
    border-color: #ff5c6f;
    color: #ffffff;
}
QComboBox, QLineEdit {
    background-color: #12141c;
    border: 1px solid #2e3447;
    border-radius: 8px;
    padding: 6px 10px;
    color: #e6e9f2;
}
QComboBox:focus, QLineEdit:focus {
    border-color: #5b6ef5;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #262b38;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #5b6ef5;
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
}
QProgressBar {
    background-color: #12141c;
    border: 1px solid #262b38;
    border-radius: 5px;
    height: 10px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22c55e, stop:0.75 #eab308, stop:1 #ef4444);
    border-radius: 4px;
}
QScrollArea {
    border: none;
    background: transparent;
}
"""


class FetchInstantsWorker(QThread):
    finished_ok = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, mode: str, query: str, page: int = 1):
        super().__init__()
        self.mode = mode
        self.query = query
        self.page = page

    def run(self):
        try:
            items = fetch_instants(self.mode, self.query, self.page)
            self.finished_ok.emit(items)
        except Exception as exc:
            self.failed.emit(str(exc))


class PlayOrAddWorker(QThread):
    ready_to_play = pyqtSignal(object, object, float, bool)  # (pcm, entry_or_None, vol, preview_only)
    failed = pyqtSignal(str)

    def __init__(
        self,
        item: MyInstantItem,
        add_to_library: bool,
        play_now: bool,
        preview_only: bool,
        pcm_cache: Dict[str, np.ndarray],
    ):
        super().__init__()
        self.item = item
        self.add_to_library = add_to_library
        self.play_now = play_now
        self.preview_only = preview_only
        self.pcm_cache = pcm_cache

    def run(self):
        try:
            file_path = download_sound(self.item)
            pcm = self.pcm_cache.get(file_path)
            if pcm is None:
                pcm = decode_audio_to_pcm(file_path)
                self.pcm_cache[file_path] = pcm

            entry = None
            if self.add_to_library:
                entry = SoundboardEntry(
                    id=self.item.id,
                    title=self.item.title,
                    file_path=file_path,
                    color=self.item.color,
                    volume=1.0,
                )
            self.ready_to_play.emit(pcm if self.play_now else None, entry, 1.0, self.preview_only)
        except Exception as exc:
            self.failed.emit(f"{self.item.title}: {exc}")


class TtsWorker(QThread):
    ready = pyqtSignal(str, object, str, bool, bool)  # (file_path, pcm, text, preview_only, save_sb)
    failed = pyqtSignal(str)

    def __init__(self, cfg: TtsConfig, text: str, preview_only: bool, save_sb: bool):
        super().__init__()
        self.cfg = cfg
        self.text = text
        self.preview_only = preview_only
        self.save_sb = save_sb

    def run(self):
        try:
            path, pcm = synthesize_tts(self.cfg, self.text)
            self.ready.emit(path, pcm, self.text, self.preview_only, self.save_sb)
        except Exception as exc:
            self.failed.emit(str(exc))


class ModelsLabConvertWorker(QThread):
    ready = pyqtSignal(str, object, str, bool)  # (file_path, pcm, label, save_sb)
    failed = pyqtSignal(str)

    def __init__(self, api_key: str, audio_path: str, model_id: str, pitch: int, algorithm: str, save_sb: bool):
        super().__init__()
        self.api_key = api_key
        self.audio_path = audio_path
        self.model_id = model_id
        self.pitch = pitch
        self.algorithm = algorithm
        self.save_sb = save_sb

    def run(self):
        try:
            path, pcm = convert_voice_modelslab(
                self.api_key,
                self.audio_path,
                model_id=self.model_id,
                pitch=self.pitch,
                algorithm=self.algorithm,
            )
            self.ready.emit(path, pcm, f"🤖 {self.model_id}", self.save_sb)
        except Exception as exc:
            self.failed.emit(str(exc))


class PeterPackWorker(QThread):
    finished_entries = pyqtSignal(list)
    failed = pyqtSignal(str)

    def run(self):
        try:
            items = fetch_instants("search", "peter griffin", 1)
            blocked = ("stupid n", "hate n", "nig", "fսck", "fuck")
            entries = []
            for it in items:
                low = it.title.lower()
                if "peter" not in low and "family guy" not in low:
                    continue
                if any(b in low for b in blocked):
                    continue
                path = download_sound(it)
                entries.append(SoundboardEntry(
                    id=it.id,
                    title=it.title,
                    file_path=path,
                    color=it.color or "#eab308",
                    volume=1.0,
                ))
                if len(entries) >= 8:
                    break
            self.finished_entries.emit(entries)
        except Exception as exc:
            self.failed.emit(str(exc))


class KeyCaptureDialog(QDialog):
    """Basılan tuşu/kombinasyonu otomatik algılayan kısayol penceresi."""

    def __init__(self, title: str, current_key: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Kısayol Tuşu Ata")
        self.setFixedSize(410, 200)
        self.captured_key = current_key
        self.cleared = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        lay.setSpacing(12)

        lbl_info = QLabel(f"<b>'{title}'</b> için bir tuşa veya kombinasyona bas:")
        lbl_info.setWordWrap(True)
        lay.addWidget(lbl_info)

        self.lbl_key = QLabel(current_key if current_key else "⌨️ Bekleniyor... (örn: F1, Numpad 1, Ctrl+Q)")
        self.lbl_key.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_key.setStyleSheet(
            "background-color: #12141c; border: 2px dashed #5b6ef5; border-radius: 10px;"
            "padding: 16px; font-size: 16px; font-weight: bold; color: #8b9dff;"
        )
        lay.addWidget(self.lbl_key)

        btns = QHBoxLayout()
        btn_clear = QPushButton("Kısayolu Kaldır")
        btn_clear.setObjectName("DangerBtn")
        btn_clear.clicked.connect(self._on_clear)

        btn_cancel = QPushButton("İptal")
        btn_cancel.clicked.connect(self.reject)

        btns.addWidget(btn_clear)
        btns.addStretch()
        btns.addWidget(btn_cancel)
        lay.addLayout(btns)

    def _on_clear(self):
        self.captured_key = ""
        self.cleared = True
        self.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and not (
            event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ):
            self.reject()
            return
        combo = qt_key_event_to_combo(event.key(), event.modifiers())
        if combo:
            self.captured_key = combo
            self.cleared = False
            self.lbl_key.setText(combo)
            self.accept()


class MainWindow(QMainWindow):
    def __init__(self, pw: PipeWireManager, engine: AudioEngineBridge):
        super().__init__()
        self.pw = pw
        self.engine = engine
        self.setWindowTitle("VCR — Ses Değiştirici & Soundboard")
        self.resize(1180, 780)
        self.setStyleSheet(DARK_STYLESHEET)
        self.setAcceptDrops(True)

        self.library: List[SoundboardEntry] = load_library()
        self.tts_cfg: TtsConfig = load_tts_config()
        self.pcm_cache: Dict[str, np.ndarray] = {}
        self.active_preset_key: str = "normal"
        self.preset_buttons: Dict[str, QPushButton] = {}
        self.slider_widgets: Dict[str, QSlider] = {}
        self.slider_labels: Dict[str, QLabel] = {}
        self.workers: List[QThread] = []
        self.shortcuts: List[QShortcut] = []
        self.hotkey_map: Dict[str, SoundboardEntry] = {}
        self.last_browse_items: List[MyInstantItem] = []
        self.current_browse_mode = "tr"
        self.current_browse_page = 1
        self._watched_seen: Set[str] = set()
        self._watch_dirs = [
            d for d in (os.path.expanduser("~/Downloads"), os.path.expanduser("~/İndirilenler"))
            if os.path.isdir(d)
        ]

        self.hotkeys = GlobalHotkeyListener(self)
        self.hotkeys.triggered.connect(self._on_global_hotkey)
        self.global_hotkeys_active = self.hotkeys.start()

        self._build_ui()
        self._refresh_devices(initial=True)
        self._rebuild_soundboard_grid()
        self._setup_shortcuts()

        # Start engine
        mic = self.mic_combo.currentData() or ""
        spk = self.spk_combo.currentData() or ""
        rc = self.engine.start(mic, VIRTUAL_SINK_NAME, spk)
        if rc != 0:
            QMessageBox.critical(self, "Hata", f"Ses motoru başlatılamadı (kod={rc})")

        # Level meter & status timer
        self.meter_timer = QTimer(self)
        self.meter_timer.timeout.connect(self._update_meters)
        self.meter_timer.start(45)

        # Downloads folder watcher timer (for instant Vocalize.fm browser downloads)
        self.watch_timer = QTimer(self)
        self.watch_timer.timeout.connect(self._poll_downloads_folder)
        self.watch_timer.start(1000)

        # Auto-load TR popular MyInstants on startup
        self._search_myinstants(mode="tr", page=1)

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # --- Top Bar ---
        top = QFrame()
        top.setObjectName("TopBar")
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(14, 10, 14, 10)
        top_layout.setSpacing(8)

        row1 = QHBoxLayout()
        logo_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "icon.png")
        if os.path.exists(logo_path):
            logo_lbl = QLabel()
            logo_lbl.setPixmap(
                QPixmap(logo_path).scaled(
                    30, 30, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
            row1.addWidget(logo_lbl)
        title_lbl = QLabel("VCR")
        title_lbl.setFont(QFont("Inter", 17, QFont.Weight.Black))
        title_lbl.setStyleSheet("color: #f3f5fc; letter-spacing: 2px;")
        row1.addWidget(title_lbl)

        self.vmic_badge = QLabel("● Sanal Mic Hazır")
        self.vmic_badge.setStyleSheet(
            "background-color: #132e22; color: #34d399; border: 1px solid #1f6f4a;"
            "border-radius: 10px; padding: 4px 10px; font-weight: 600;"
        )
        row1.addWidget(self.vmic_badge)

        self.btn_set_default = QPushButton("Varsayılan Mic Yap")
        self.btn_set_default.setToolTip(
            "Sistem varsayılan mikrofonunu Sanal Mikrofon yapar (Discord/oyunlar otomatik kullanır)"
        )
        self.btn_set_default.clicked.connect(self._set_vmic_as_default)
        row1.addWidget(self.btn_set_default)

        row1.addStretch()

        self.btn_fx_toggle = QPushButton("Efektler: AÇIK")
        self.btn_fx_toggle.setObjectName("ToggleBtn")
        self.btn_fx_toggle.setCheckable(True)
        self.btn_fx_toggle.setChecked(True)
        self.btn_fx_toggle.clicked.connect(self._on_toggles_changed)
        row1.addWidget(self.btn_fx_toggle)

        self.btn_mute = QPushButton("Mic Sustur")
        self.btn_mute.setObjectName("MuteBtn")
        self.btn_mute.setCheckable(True)
        self.btn_mute.clicked.connect(self._on_toggles_changed)
        row1.addWidget(self.btn_mute)

        self.btn_hear_voice = QPushButton("Sesimi Dinle")
        self.btn_hear_voice.setObjectName("ToggleBtn")
        self.btn_hear_voice.setCheckable(True)
        self.btn_hear_voice.clicked.connect(self._on_toggles_changed)
        row1.addWidget(self.btn_hear_voice)

        self.btn_hear_sb = QPushButton("Efektleri Duy: AÇIK")
        self.btn_hear_sb.setObjectName("ToggleBtn")
        self.btn_hear_sb.setCheckable(True)
        self.btn_hear_sb.setChecked(True)
        self.btn_hear_sb.clicked.connect(self._on_toggles_changed)
        row1.addWidget(self.btn_hear_sb)

        top_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Giriş (Mic):"))
        self.mic_combo = QComboBox()
        self.mic_combo.setMinimumWidth(240)
        self.mic_combo.currentIndexChanged.connect(self._on_device_changed)
        row2.addWidget(self.mic_combo)

        row2.addWidget(QLabel("Dinleme (Hoparlör/Kulaklık):"))
        self.spk_combo = QComboBox()
        self.spk_combo.setMinimumWidth(240)
        self.spk_combo.currentIndexChanged.connect(self._on_device_changed)
        row2.addWidget(self.spk_combo)

        btn_refresh = QPushButton("🔄 Yenile")
        btn_refresh.clicked.connect(lambda: self._refresh_devices(initial=False))
        row2.addWidget(btn_refresh)

        row2.addStretch()

        # VU Meters
        row2.addWidget(QLabel("Mic:"))
        self.vu_mic = QProgressBar()
        self.vu_mic.setRange(0, 100)
        self.vu_mic.setTextVisible(False)
        self.vu_mic.setFixedWidth(95)
        row2.addWidget(self.vu_mic)

        row2.addWidget(QLabel("Giden (Sanal Mic):"))
        self.vu_out = QProgressBar()
        self.vu_out.setRange(0, 100)
        self.vu_out.setTextVisible(False)
        self.vu_out.setFixedWidth(110)
        row2.addWidget(self.vu_out)

        top_layout.addLayout(row2)

        hint = QLabel(
            "💡 WhatsApp Web / Discord / Zoom / Oyunlarda Mikrofon olarak "
            "'SesDegistirici Sanal Mikrofon' seç (veya sağ üstteki 'Varsayılan Mic Yap'a bas) — "
            "karşı taraf hem değişmiş sesini hem ağır çekim hem MyInstants seslerini duyacak!"
        )
        hint.setStyleSheet("color: #8f9bb8; font-size: 12px;")
        top_layout.addWidget(hint)

        main_layout.addWidget(top)

        # Bottom status bar (create before tabs so preset init can update it)
        self.status_lbl = QLabel("Hazır.")
        self.status_lbl.setStyleSheet("color: #8f9bb8; padding-left: 4px;")

        # --- Main Tabs ---
        self.tabs = QTabWidget()
        main_layout.addWidget(self.tabs, 1)

        self.tabs.addTab(self._build_voice_tab(), "🎭 Ses Değiştirici")
        self.tabs.addTab(self._build_soundboard_tab(), "🔊 Soundboard (Benim Seslerim)")
        self.tabs.addTab(self._build_myinstants_tab(), "🌐 MyInstants Keşfet & Ekle")
        self.tabs.addTab(self._build_tts_tab(), "🤖 AI Ses (ModelsLab & TTS)")

        main_layout.addWidget(self.status_lbl)

    def _build_voice_tab(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setSpacing(12)

        # Left: Preset cards
        left_panel = QFrame()
        left_panel.setObjectName("Panel")
        left_layout = QVBoxLayout(left_panel)
        left_layout.addWidget(QLabel("<b>Ses Efektleri (Hazır Profiller)</b>"))

        grid = QGridLayout()
        grid.setSpacing(10)
        for idx, (key, preset) in enumerate(VOICE_PRESETS.items()):
            btn = QPushButton(f"{preset.emoji}\n{preset.name}")
            btn.setToolTip(preset.desc)
            btn.setMinimumHeight(76)
            btn.setCheckable(True)
            btn.clicked.connect(lambda checked, k=key: self._apply_preset(k))
            self.preset_buttons[key] = btn
            grid.addWidget(btn, idx // 3, idx % 3)

        left_layout.addLayout(grid)
        left_layout.addStretch()
        layout.addWidget(left_panel, 3)

        # Right: Fine-tune sliders
        right_panel = QFrame()
        right_panel.setObjectName("Panel")
        right_layout = QVBoxLayout(right_panel)

        hdr = QHBoxLayout()
        hdr.addWidget(QLabel("<b>İnce Ayarlar</b>"))
        hdr.addStretch()
        btn_reset = QPushButton("Sıfırla")
        btn_reset.clicked.connect(lambda: self._apply_preset("normal"))
        hdr.addWidget(btn_reset)
        right_layout.addLayout(hdr)

        sliders_spec = [
            ("slomo_speed", "Ağır Çekim Hızı", 40, 100, 100, 100.0, "%"),
            ("pitch_semitones", "Ses Perdesi (Pitch)", -120, 120, 0, 10.0, " yarım ton"),
            ("formant_semitones", "Boğaz / Formant", -100, 100, 0, 10.0, " yarım ton"),
            ("nasal_mix", "Nazal / Çizgi Film", 0, 100, 0, 100.0, "%"),
            ("reverb_mix", "Yankı / Mağara", 0, 100, 0, 100.0, "%"),
            ("robot_mix", "Robot Modülasyonu", 0, 100, 0, 100.0, "%"),
            ("robot_freq", "Robot Frekansı", 20, 180, 55, 1.0, " Hz"),
            ("chorus_mix", "Şeytan / Çift Ses", 0, 100, 0, 100.0, "%"),
            ("drive", "Bozukluk / Drive", 0, 100, 0, 100.0, "%"),
            ("radio_mix", "Telsiz / Radyo Filtresi", 0, 100, 0, 100.0, "%"),
            ("bass_gain", "Bas (Kalınlık)", -100, 100, 0, 100.0, "%"),
            ("treble_gain", "Tiz (Parlaklık)", -100, 100, 0, 100.0, "%"),
            ("mic_gain", "Mikrofon Kazancı", 0, 250, 100, 100.0, "%"),
            ("noise_gate", "Gürültü Kapısı", 0, 100, 0, 2000.0, "%"),
        ]

        sl_scroll = QScrollArea()
        sl_scroll.setWidgetResizable(True)
        sl_inner = QWidget()
        sl_lay = QVBoxLayout(sl_inner)
        sl_lay.setContentsMargins(0, 0, 6, 0)
        sl_lay.setSpacing(6)

        for field, label, lo, hi, default, scale, unit in sliders_spec:
            row = QVBoxLayout()
            row.setSpacing(2)
            top_r = QHBoxLayout()
            lbl_name = QLabel(label)
            lbl_val = QLabel("")
            lbl_val.setStyleSheet("color: #8b9dff; font-weight: 600;")
            top_r.addWidget(lbl_name)
            top_r.addStretch()
            top_r.addWidget(lbl_val)
            row.addLayout(top_r)

            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(lo, hi)
            sl.setValue(default)
            sl.valueChanged.connect(
                lambda val, f=field, sc=scale, u=unit, lv=lbl_val: self._on_slider_changed(f, val, sc, u, lv)
            )
            self.slider_widgets[field] = sl
            self.slider_labels[field] = lbl_val
            self._update_slider_label(field, default, scale, unit, lbl_val)
            row.addWidget(sl)
            sl_lay.addLayout(row)

        sl_lay.addStretch()
        sl_scroll.setWidget(sl_inner)
        right_layout.addWidget(sl_scroll, 1)
        layout.addWidget(right_panel, 2)

        self._apply_preset("normal")
        return page

    def _build_soundboard_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        # Controls bar (2 clean rows so buttons don't get cramped)
        ctrl = QFrame()
        ctrl.setObjectName("Panel")
        ctrl_v = QVBoxLayout(ctrl)
        ctrl_v.setContentsMargins(10, 8, 10, 8)
        ctrl_v.setSpacing(6)

        c_lay = QHBoxLayout()

        btn_add_local = QPushButton("📁 Ses Ekle / Sürükle-Bırak")
        btn_add_local.setObjectName("PrimaryBtn")
        btn_add_local.clicked.connect(self._add_local_sound)
        c_lay.addWidget(btn_add_local)

        btn_go_my = QPushButton("🌐 MyInstants")
        btn_go_my.setObjectName("SuccessBtn")
        btn_go_my.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        c_lay.addWidget(btn_go_my)

        self.btn_peter_pack = QPushButton("👓 Peter Griffin Paketi")
        self.btn_peter_pack.setToolTip("MyInstants'tan popüler Peter Griffin seslerini tek tıkla indirip ekler")
        self.btn_peter_pack.clicked.connect(self._install_peter_pack)
        c_lay.addWidget(self.btn_peter_pack)

        self.btn_global_hk = QPushButton(
            "⌨️ Global Kısayollar: AÇIK" if self.global_hotkeys_active else "⌨️ Uygulama İçi Kısayol"
        )
        self.btn_global_hk.setObjectName("ToggleBtn")
        self.btn_global_hk.setCheckable(True)
        self.btn_global_hk.setChecked(True)
        self.btn_global_hk.setToolTip(
            "Açıkken atadığın kısayollar Discord veya oyundayken arka planda da çalışır!"
        )
        self.btn_global_hk.clicked.connect(self._toggle_global_hotkeys)
        c_lay.addWidget(self.btn_global_hk)

        c_lay.addStretch()

        btn_stop_all = QPushButton("⏹ Tümünü Durdur (ESC)")
        btn_stop_all.setObjectName("DangerBtn")
        btn_stop_all.clicked.connect(self.engine.stop_all_sounds)
        c_lay.addWidget(btn_stop_all)
        ctrl_v.addLayout(c_lay)

        c_lay2 = QHBoxLayout()
        self.btn_watch_dl = QPushButton("📥 İndirilenleri İzle: KAPALI")
        self.btn_watch_dl.setObjectName("ToggleBtn")
        self.btn_watch_dl.setCheckable(True)
        self.btn_watch_dl.setToolTip(
            "Açıkken tarayıcıdan (ör. vocalize.fm'den) Downloads'a indirdiğin her ses otomatik Soundboard'a eklenir!"
        )
        self.btn_watch_dl.clicked.connect(self._toggle_watch_downloads)
        c_lay2.addWidget(self.btn_watch_dl)

        self.chk_watch_autoplay = QCheckBox("İndirilince Otomatik Çal (Herkes Duysun)")
        self.chk_watch_autoplay.setChecked(True)
        c_lay2.addWidget(self.chk_watch_autoplay)

        c_lay2.addStretch()

        c_lay2.addWidget(QLabel("Soundboard Ses:"))
        self.sb_vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.sb_vol_slider.setRange(0, 150)
        self.sb_vol_slider.setValue(85)
        self.sb_vol_slider.setFixedWidth(130)
        self.sb_vol_slider.valueChanged.connect(self._on_sb_vol_changed)
        c_lay2.addWidget(self.sb_vol_slider)

        c_lay2.addWidget(QLabel("Dinleme:"))
        self.mon_vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.mon_vol_slider.setRange(0, 150)
        self.mon_vol_slider.setValue(85)
        self.mon_vol_slider.setFixedWidth(110)
        self.mon_vol_slider.valueChanged.connect(self._on_mon_vol_changed)
        c_lay2.addWidget(self.mon_vol_slider)
        ctrl_v.addLayout(c_lay2)

        layout.addWidget(ctrl)

        # Grid inside scroll area
        self.sb_scroll = QScrollArea()
        self.sb_scroll.setWidgetResizable(True)
        self.sb_container = QWidget()
        self.sb_grid = QGridLayout(self.sb_container)
        self.sb_grid.setSpacing(12)
        self.sb_scroll.setWidget(self.sb_container)
        layout.addWidget(self.sb_scroll, 1)

        tip = QLabel("💡 İpucu: Butona sol tıkla = Herkese çal | Sağ tıkla = Önizle, Kısayol Tuşu Ata, Ses Ayarla veya Sil.")
        tip.setStyleSheet("color: #8f9bb8; font-size: 12px;")
        layout.addWidget(tip)

        return page

    def _build_myinstants_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        # Search & category bar
        bar = QFrame()
        bar.setObjectName("Panel")
        b_lay = QHBoxLayout(bar)

        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("MyInstants'ta ara... (örn: recep ivedik, bruh, vine boom, fbi, ah)")
        self.search_input.returnPressed.connect(lambda: self._search_myinstants("search", 1))
        b_lay.addWidget(self.search_input, 1)

        btn_search = QPushButton("🔍 Ara")
        btn_search.setObjectName("PrimaryBtn")
        btn_search.clicked.connect(lambda: self._search_myinstants("search", 1))
        b_lay.addWidget(btn_search)

        for mode, label in [
            ("tr", "🇹🇷 Türkiye"),
            ("global", "🌍 Global"),
            ("memes", "😂 Meme"),
            ("games", "🎮 Oyun"),
        ]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, m=mode: self._search_myinstants(m, 1))
            b_lay.addWidget(btn)

        layout.addWidget(bar)

        # Results scroll area
        self.my_scroll = QScrollArea()
        self.my_scroll.setWidgetResizable(True)
        self.my_container = QWidget()
        self.my_grid = QGridLayout(self.my_container)
        self.my_grid.setSpacing(10)
        self.my_scroll.setWidget(self.my_container)
        layout.addWidget(self.my_scroll, 1)

        # Pagination
        pg_row = QHBoxLayout()
        self.btn_prev_page = QPushButton("◀ Önceki Sayfa")
        self.btn_prev_page.clicked.connect(lambda: self._change_page(-1))
        self.lbl_page = QLabel("Sayfa 1")
        self.btn_next_page = QPushButton("Sonraki Sayfa ▶")
        self.btn_next_page.clicked.connect(lambda: self._change_page(1))
        btn_stop_my = QPushButton("⏹ Sesi Durdur")
        btn_stop_my.setObjectName("DangerBtn")
        btn_stop_my.clicked.connect(self.engine.stop_all_sounds)

        pg_row.addWidget(self.btn_prev_page)
        pg_row.addWidget(self.lbl_page)
        pg_row.addWidget(self.btn_next_page)
        pg_row.addStretch()
        pg_row.addWidget(btn_stop_my)
        layout.addLayout(pg_row)

        return page

    # --- Devices & Routing ---
    def _refresh_devices(self, initial: bool = False):
        cur_mic = self.mic_combo.currentData()
        cur_spk = self.spk_combo.currentData()

        self.mic_combo.blockSignals(True)
        self.spk_combo.blockSignals(True)
        self.mic_combo.clear()
        self.spk_combo.clear()

        mics = self.pw.list_microphones()
        for m in mics:
            label = f"{m.description}" + (" (Varsayılan)" if m.is_default else "")
            self.mic_combo.addItem(label, m.name)
        if cur_mic:
            idx = self.mic_combo.findData(cur_mic)
            if idx >= 0:
                self.mic_combo.setCurrentIndex(idx)
        else:
            for i, m in enumerate(mics):
                if m.is_default:
                    self.mic_combo.setCurrentIndex(i)
                    break

        spks = self.pw.list_speakers()
        for s in spks:
            label = f"{s.description}" + (" (Varsayılan)" if s.is_default else "")
            self.spk_combo.addItem(label, s.name)
        if cur_spk:
            idx = self.spk_combo.findData(cur_spk)
            if idx >= 0:
                self.spk_combo.setCurrentIndex(idx)
        else:
            for i, s in enumerate(spks):
                if s.is_default:
                    self.spk_combo.setCurrentIndex(i)
                    break

        self.mic_combo.blockSignals(False)
        self.spk_combo.blockSignals(False)
        if not initial:
            self._on_device_changed()

    def _on_device_changed(self):
        mic = self.mic_combo.currentData() or ""
        spk = self.spk_combo.currentData() or ""
        self.engine.set_devices(mic, VIRTUAL_SINK_NAME, spk)
        self.status_lbl.setText(f"Cihazlar güncellendi: Mic -> {self.mic_combo.currentText()}")

    def _set_vmic_as_default(self):
        self.pw.set_default_source(VIRTUAL_SOURCE_NAME)
        moved = self.pw.move_streams_to_source(VIRTUAL_SOURCE_NAME)
        extra = f" ({moved} açık uygulama akışı yönlendirildi)" if moved else ""
        self.status_lbl.setText(f"✅ 'SesDegistirici Sanal Mikrofon' varsayılan yapıldı!{extra}")
        QMessageBox.information(
            self,
            "Sanal Mikrofon Aktif",
            "'SesDegistirici Sanal Mikrofon' sistem varsayılan mikrofonu olarak ayarlandı"
            f"{extra}!\n\n"
            "WhatsApp Web (Chrome/Firefox), Discord, Zoom veya oyunlar artık direkt "
            "değiştirilmiş sesini, ağır çekim efektini ve MyInstants seslerini duyacak.\n\n"
            "💡 WhatsApp Web'de sesli mesaj veya aramada mikrofonu görmezse sayfayı yenile "
            "veya tarayıcı site izinlerinden 'SesDegistirici Sanal Mikrofon' seç.\n"
            "(Uygulamayı kapattığında eski mikrofonun otomatik geri yüklenir.)",
        )

    # --- Voice DSP ---
    def _on_toggles_changed(self):
        fx_on = self.btn_fx_toggle.isChecked()
        muted = self.btn_mute.isChecked()
        hear_v = self.btn_hear_voice.isChecked()
        hear_sb = self.btn_hear_sb.isChecked()

        self.btn_fx_toggle.setText("Efektler: AÇIK" if fx_on else "Efektler: KAPALI")
        self.btn_mute.setText("Mic SUSTURULDU" if muted else "Mic Sustur")
        self.btn_hear_sb.setText("Efektleri Duy: AÇIK" if hear_sb else "Efektleri Duy: KAPALI")

        self.engine.params.enabled = 1 if fx_on else 0
        self.engine.params.mic_muted = 1 if muted else 0
        self.engine.params.monitor_voice = 1 if hear_v else 0
        self.engine.params.monitor_soundboard = 1 if hear_sb else 0
        self.engine.apply_params()

    def _apply_preset(self, key: str):
        preset = VOICE_PRESETS[key]
        self.active_preset_key = key
        for k, btn in self.preset_buttons.items():
            btn.setChecked(k == key)
            if k == key:
                btn.setStyleSheet(
                    "background-color: #2c3566; border: 2px solid #6e80ff; color: #ffffff;"
                )
            else:
                btn.setStyleSheet("")

        mapping = {
            "slomo_speed": int(round(preset.slomo_speed * 100)),
            "pitch_semitones": int(round(preset.pitch_semitones * 10)),
            "formant_semitones": int(round(preset.formant_semitones * 10)),
            "nasal_mix": int(round(preset.nasal_mix * 100)),
            "reverb_mix": int(round(preset.reverb_mix * 100)),
            "robot_mix": int(round(preset.robot_mix * 100)),
            "robot_freq": int(round(preset.robot_freq)),
            "chorus_mix": int(round(preset.chorus_mix * 100)),
            "drive": int(round(preset.drive * 100)),
            "radio_mix": int(round(preset.radio_mix * 100)),
            "bass_gain": int(round(preset.bass_gain * 100)),
            "treble_gain": int(round(preset.treble_gain * 100)),
        }
        for field, val in mapping.items():
            sl = self.slider_widgets[field]
            sl.blockSignals(True)
            sl.setValue(val)
            sl.blockSignals(False)

        scales = {
            "slomo_speed": (100.0, "%"),
            "pitch_semitones": (10.0, " yarım ton"),
            "formant_semitones": (10.0, " yarım ton"),
            "nasal_mix": (100.0, "%"),
            "reverb_mix": (100.0, "%"),
            "robot_mix": (100.0, "%"),
            "robot_freq": (1.0, " Hz"),
            "chorus_mix": (100.0, "%"),
            "drive": (100.0, "%"),
            "radio_mix": (100.0, "%"),
            "bass_gain": (100.0, "%"),
            "treble_gain": (100.0, "%"),
        }
        for field, (sc, unit) in scales.items():
            self._update_slider_label(field, mapping[field], sc, unit, self.slider_labels[field])

        self.engine.params.slomo_speed = preset.slomo_speed
        self.engine.params.pitch_semitones = preset.pitch_semitones
        self.engine.params.formant_semitones = preset.formant_semitones
        self.engine.params.nasal_mix = preset.nasal_mix
        self.engine.params.reverb_mix = preset.reverb_mix
        self.engine.params.robot_mix = preset.robot_mix
        self.engine.params.robot_freq = preset.robot_freq
        self.engine.params.chorus_mix = preset.chorus_mix
        self.engine.params.drive = preset.drive
        self.engine.params.radio_mix = preset.radio_mix
        self.engine.params.bass_gain = preset.bass_gain
        self.engine.params.treble_gain = preset.treble_gain
        self.engine.apply_params()
        self.status_lbl.setText(f"Ses profili seçildi: {preset.emoji} {preset.name}")

    def _update_slider_label(self, field: str, raw_val: int, scale: float, unit: str, lbl: QLabel):
        if field in ("pitch_semitones", "formant_semitones"):
            lbl.setText(f"{raw_val / scale:+.1f}{unit}")
        elif field == "slomo_speed":
            lbl.setText("Normal (100%)" if raw_val >= 98 else f"{raw_val}% (Ağır)")
        elif field == "noise_gate":
            lbl.setText(f"{raw_val}%")
        elif field == "robot_freq":
            lbl.setText(f"{raw_val}{unit}")
        else:
            lbl.setText(f"{raw_val}{unit}")

    def _on_slider_changed(self, field: str, raw_val: int, scale: float, unit: str, lbl: QLabel):
        self._update_slider_label(field, raw_val, scale, unit, lbl)
        setattr(self.engine.params, field, float(raw_val) / scale)
        self.engine.apply_params()

    def _on_sb_vol_changed(self, val: int):
        self.engine.params.sb_master_vol = val / 100.0
        self.engine.apply_params()

    def _on_mon_vol_changed(self, val: int):
        self.engine.params.monitor_vol = val / 100.0
        self.engine.apply_params()

    # --- Soundboard ---
    def _rebuild_soundboard_grid(self):
        while self.sb_grid.count():
            item = self.sb_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        if not self.library:
            empty = QLabel(
                "Henüz ses eklemedin!\n\n"
                "'🌐 MyInstants Keşfet & Ekle' sekmesine geçip istediğin meme/efekti ekleyebilir "
                "veya '📁 Bilgisayardan Ses Ekle' ile MP3/WAV yükleyebilirsin."
            )
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet("color: #8f9bb8; font-size: 14px; padding: 40px;")
            self.sb_grid.addWidget(empty, 0, 0)
            return

        cols = 4
        for idx, entry in enumerate(self.library):
            card = self._make_soundboard_pad(entry)
            self.sb_grid.addWidget(card, idx // cols, idx % cols)

    def _make_soundboard_pad(self, entry: SoundboardEntry) -> QWidget:
        color = entry.color or "#e94560"
        wrap = QFrame()
        wrap.setStyleSheet(
            f"""
            QFrame {{
                background-color: #1e2230;
                border: 2px solid {color};
                border-left: 10px solid {color};
                border-radius: 12px;
            }}
            QFrame:hover {{
                background-color: #252a3b;
            }}
            """
        )
        h_lay = QHBoxLayout(wrap)
        h_lay.setContentsMargins(8, 6, 8, 6)
        h_lay.setSpacing(6)

        btn = QPushButton(f"🔊 {entry.title}")
        btn.setMinimumHeight(74)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            f"""
            QPushButton {{
                background-color: transparent;
                border: none;
                font-size: 13px;
                font-weight: 700;
                text-align: left;
                padding: 4px;
            }}
            QPushButton:pressed {{
                color: {color};
            }}
            """
        )
        btn.clicked.connect(lambda _, e=entry: self._play_library_entry(e, preview_only=False))
        btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        btn.customContextMenuRequested.connect(lambda pos, b=btn, e=entry: self._sound_context_menu(b, pos, e))

        hk_label = f"⌨️ {entry.hotkey}" if entry.hotkey else "⌨️ Tuş"
        btn_hk = QPushButton(hk_label)
        btn_hk.setToolTip("Kısayol tuşu ata (Discord/oyunda da çalışır)")
        btn_hk.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_hk.setStyleSheet(
            "QPushButton { background-color: #141722; border: 1px solid #353c54; border-radius: 7px;"
            "padding: 5px 8px; font-size: 11px; color: #9fb0ff; }"
            "QPushButton:hover { border-color: #6e80ff; color: #ffffff; }"
        )
        btn_hk.clicked.connect(lambda _, e=entry: self._assign_hotkey(e))

        h_lay.addWidget(btn, 1)
        h_lay.addWidget(btn_hk)
        return wrap

    def _sound_context_menu(self, btn: QWidget, pos, entry: SoundboardEntry):
        menu = QMenu(self)
        act_prev = QAction("🎧 Önizle (Sadece Ben Duyayım)", self)
        act_prev.triggered.connect(lambda: self._play_library_entry(entry, preview_only=True))
        menu.addAction(act_prev)

        act_key = QAction("⌨️ Kısayol Tuşu Ata", self)
        act_key.triggered.connect(lambda: self._assign_hotkey(entry))
        menu.addAction(act_key)

        act_vol = QAction(f"🔊 Ses Seviyesi ({int(entry.volume * 100)}%)", self)
        act_vol.triggered.connect(lambda: self._change_entry_volume(entry))
        menu.addAction(act_vol)

        menu.addSeparator()
        act_del = QAction("🗑️ Soundboard'dan Kaldır", self)
        act_del.triggered.connect(lambda: self._remove_entry(entry))
        menu.addAction(act_del)

        menu.exec(btn.mapToGlobal(pos))

    def _assign_hotkey(self, entry: SoundboardEntry):
        prev_enabled = self.hotkeys.enabled
        self.hotkeys.enabled = False
        try:
            dlg = KeyCaptureDialog(entry.title, entry.hotkey, self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            new_key = normalize_combo_str(dlg.captured_key)
        finally:
            self.hotkeys.enabled = prev_enabled

        if new_key:
            for other in self.library:
                if other.id != entry.id and normalize_combo_str(other.hotkey) == new_key:
                    other.hotkey = ""
        entry.hotkey = new_key
        save_library(self.library)
        self._rebuild_soundboard_grid()
        self._setup_shortcuts()
        if self.last_browse_items:
            self._render_myinstants_grid(self.last_browse_items)
        if new_key:
            self.status_lbl.setText(f"⌨️ '{entry.title}' için kısayol atandı: {new_key}")
        else:
            self.status_lbl.setText(f"⌨️ '{entry.title}' kısayolu kaldırıldı.")

    def _change_entry_volume(self, entry: SoundboardEntry):
        val, ok = QInputDialog.getInt(
            self, "Ses Seviyesi", f"'{entry.title}' ses seviyesi (%):", int(entry.volume * 100), 10, 200
        )
        if not ok:
            return
        entry.volume = val / 100.0
        save_library(self.library)

    def _remove_entry(self, entry: SoundboardEntry):
        self.library = [e for e in self.library if e.id != entry.id]
        save_library(self.library)
        self._rebuild_soundboard_grid()
        self._setup_shortcuts()
        if self.last_browse_items:
            self._render_myinstants_grid(self.last_browse_items)

    def _play_library_entry(self, entry: SoundboardEntry, preview_only: bool = False):
        pcm = self.pcm_cache.get(entry.file_path)
        if pcm is None:
            try:
                self.status_lbl.setText(f"Ses hazırlanıyor: {entry.title}...")
                pcm = decode_audio_to_pcm(entry.file_path)
                self.pcm_cache[entry.file_path] = pcm
            except Exception as exc:
                QMessageBox.warning(self, "Hata", f"Ses çalınamadı: {exc}")
                return
        self.engine.play_pcm(pcm, entry.volume, preview_only=preview_only)
        tag = "Önizleniyor" if preview_only else "Herkese çalınıyor"
        self.status_lbl.setText(f"🔊 {tag}: {entry.title}")

    def _add_local_sound(self):
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Ses Dosyası Seç",
            os.path.expanduser("~"),
            "Ses Dosyaları (*.mp3 *.wav *.ogg *.flac *.m4a *.opus);;Tüm Dosyalar (*)",
        )
        if not files:
            return
        added = 0
        for f in files:
            try:
                entry = import_local_sound(f)
                if not any(e.id == entry.id for e in self.library):
                    self.library.append(entry)
                    added += 1
            except Exception as exc:
                QMessageBox.warning(self, "Hata", f"{f} eklenemedi: {exc}")
        if added:
            save_library(self.library)
            self._rebuild_soundboard_grid()
            self.status_lbl.setText(f"✅ {added} yerel ses eklendi.")

    def _toggle_global_hotkeys(self):
        if not self.global_hotkeys_active:
            self.btn_global_hk.setChecked(False)
            QMessageBox.information(
                self,
                "Bilgi",
                "Global kısayol dinleyicisi bu oturumda başlatılamadı; uygulama içi kısayollar aktif.",
            )
            return
        on = self.btn_global_hk.isChecked()
        self.hotkeys.enabled = on
        self.btn_global_hk.setText("⌨️ Global Kısayollar: AÇIK" if on else "⌨️ Global Kısayollar: KAPALI")
        self._setup_shortcuts()

    def _on_global_hotkey(self, combo: str):
        entry = self.hotkey_map.get(combo)
        if entry:
            self._play_library_entry(entry, preview_only=False)

    def _setup_shortcuts(self):
        for sc in self.shortcuts:
            sc.setParent(None)
            sc.deleteLater()
        self.shortcuts.clear()
        self.hotkey_map.clear()

        esc = QShortcut(QKeySequence("Escape"), self)
        esc.activated.connect(self.engine.stop_all_sounds)
        self.shortcuts.append(esc)

        for entry in self.library:
            norm = normalize_combo_str(entry.hotkey)
            if not norm:
                continue
            self.hotkey_map[norm] = entry
            # Use Qt local QShortcut only when global X11 listener is inactive
            if not (self.global_hotkeys_active and self.hotkeys.enabled):
                try:
                    qt_str = norm.replace("Numpad ", "Num+")
                    sc = QShortcut(QKeySequence(qt_str), self)
                    sc.activated.connect(lambda e=entry: self._play_library_entry(e, preview_only=False))
                    self.shortcuts.append(sc)
                except Exception:
                    pass

        self.hotkeys.set_hotkeys(set(self.hotkey_map.keys()))

    # --- MyInstants Browser ---
    def _search_myinstants(self, mode: str, page: int = 1):
        self.current_browse_mode = mode
        self.current_browse_page = max(1, page)
        self.lbl_page.setText(f"Sayfa {self.current_browse_page}")
        query = self.search_input.text()
        if mode == "search" and not query.strip():
            mode = "tr"
            self.current_browse_mode = "tr"

        self.status_lbl.setText("MyInstants'tan sesler yükleniyor...")
        w = FetchInstantsWorker(mode, query, self.current_browse_page)
        w.finished_ok.connect(self._on_myinstants_loaded)
        w.failed.connect(self._on_worker_error)
        w.finished.connect(lambda: self._cleanup_worker(w))
        self.workers.append(w)
        w.start()

    def _change_page(self, delta: int):
        new_page = max(1, self.current_browse_page + delta)
        self._search_myinstants(self.current_browse_mode, new_page)

    def _on_myinstants_loaded(self, items: List[MyInstantItem]):
        self.last_browse_items = items
        self._render_myinstants_grid(items)
        if items:
            self.status_lbl.setText(f"MyInstants: {len(items)} ses yüklendi (Sayfa {self.current_browse_page}).")
        else:
            self.status_lbl.setText("MyInstants: Sonuç yok.")

    def _render_myinstants_grid(self, items: List[MyInstantItem]):
        while self.my_grid.count():
            it = self.my_grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        if not items:
            lbl = QLabel("Sonuç bulunamadı.")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.my_grid.addWidget(lbl, 0, 0)
            return

        cols = 3
        for idx, item in enumerate(items):
            card = self._make_myinstant_card(item)
            self.my_grid.addWidget(card, idx // cols, idx % cols)

    def _make_myinstant_card(self, item: MyInstantItem) -> QFrame:
        card = QFrame()
        card.setObjectName("Panel")
        card.setStyleSheet(
            f"QFrame#Panel {{ background-color: #1c202c; border: 1px solid #2b3144;"
            f"border-top: 4px solid {item.color}; border-radius: 10px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        title = QLabel(item.title)
        title.setWordWrap(True)
        title.setFont(QFont("Inter", 11, QFont.Weight.Bold))
        lay.addWidget(title)

        btn_row = QHBoxLayout()
        btn_play = QPushButton("🔊 Çal")
        btn_play.setToolTip("Herkese (Sanal Mic + Sana) çal")
        btn_play.setObjectName("PrimaryBtn")
        btn_play.clicked.connect(lambda _, i=item: self._trigger_myinstant(i, add=False, play=True, preview=False))

        btn_prev = QPushButton("🎧")
        btn_prev.setToolTip("Önizle (Sadece sen duyarsın)")
        btn_prev.setFixedWidth(38)
        btn_prev.clicked.connect(lambda _, i=item: self._trigger_myinstant(i, add=False, play=True, preview=True))

        existing = next((e for e in self.library if e.id == item.id), None)
        btn_add = QPushButton("✓ Eklendi" if existing else "➕ Ekle")
        btn_add.setObjectName("SuccessBtn" if not existing else "")
        btn_add.clicked.connect(
            lambda _, i=item, b=btn_add: self._trigger_myinstant_add(i, b)
        )

        hk_txt = f"⌨️ {existing.hotkey}" if (existing and existing.hotkey) else "⌨️"
        btn_hk = QPushButton(hk_txt)
        btn_hk.setToolTip("Bu MyInstants sesini ekle ve kısayol tuşu ata (oyun/Discord'da da çalışır)")
        btn_hk.clicked.connect(lambda _, i=item: self._shortcut_for_myinstant(i))

        btn_row.addWidget(btn_play, 1)
        btn_row.addWidget(btn_prev)
        btn_row.addWidget(btn_add, 1)
        btn_row.addWidget(btn_hk)
        lay.addLayout(btn_row)
        return card

    def _shortcut_for_myinstant(self, item: MyInstantItem):
        existing = next((e for e in self.library if e.id == item.id), None)
        if existing is not None:
            self._assign_hotkey(existing)
            return
        self.status_lbl.setText(f"Kısayol için indiriliyor: {item.title}...")
        w = PlayOrAddWorker(item, True, False, False, self.pcm_cache)
        w.ready_to_play.connect(
            lambda pcm, entry, vol, prev: self._on_myinstant_ready(
                pcm, entry, vol, prev, None, assign_hotkey_after=True
            )
        )
        w.failed.connect(self._on_worker_error)
        w.finished.connect(lambda: self._cleanup_worker(w))
        self.workers.append(w)
        w.start()

    def _trigger_myinstant_add(self, item: MyInstantItem, btn: QPushButton):
        btn.setText("⏳ İndiriliyor...")
        btn.setEnabled(False)
        self._trigger_myinstant(item, add=True, play=False, preview=False, source_btn=btn)

    def _trigger_myinstant(
        self,
        item: MyInstantItem,
        add: bool,
        play: bool,
        preview: bool,
        source_btn: Optional[QPushButton] = None,
    ):
        self.status_lbl.setText(f"İndiriliyor: {item.title}...")
        w = PlayOrAddWorker(item, add, play, preview, self.pcm_cache)
        w.ready_to_play.connect(
            lambda pcm, entry, vol, prev, sb=source_btn: self._on_myinstant_ready(pcm, entry, vol, prev, sb)
        )
        w.failed.connect(self._on_worker_error)
        w.finished.connect(lambda: self._cleanup_worker(w))
        self.workers.append(w)
        w.start()

    def _on_myinstant_ready(
        self,
        pcm: Optional[np.ndarray],
        entry: Optional[SoundboardEntry],
        vol: float,
        preview_only: bool,
        source_btn: Optional[QPushButton],
        assign_hotkey_after: bool = False,
    ):
        if pcm is not None:
            self.engine.play_pcm(pcm, vol, preview_only=preview_only)
            self.status_lbl.setText("🎧 Önizleniyor..." if preview_only else "🔊 Herkese çalınıyor!")
        if entry is not None:
            saved_entry = next((e for e in self.library if e.id == entry.id), None)
            if saved_entry is None:
                self.library.append(entry)
                save_library(self.library)
                self._rebuild_soundboard_grid()
                self._setup_shortcuts()
                saved_entry = entry
            if source_btn is not None:
                source_btn.setText("✓ Eklendi")
                source_btn.setObjectName("")
                source_btn.setEnabled(True)
            if self.last_browse_items:
                self._render_myinstants_grid(self.last_browse_items)
            self.status_lbl.setText(f"✅ '{saved_entry.title}' Soundboard'a eklendi!")
            if assign_hotkey_after:
                self._assign_hotkey(saved_entry)

    def _on_worker_error(self, msg: str):
        self.status_lbl.setText(f"⚠️ Hata: {msg}")

    def _cleanup_worker(self, w: QThread):
        if w in self.workers:
            self.workers.remove(w)
        w.deleteLater()

    # --- VU Meters ---
    def _update_meters(self):
        mic_l, _, out_l = self.engine.get_levels()
        self.vu_mic.setValue(min(100, int(mic_l * 180)))
        self.vu_out.setValue(min(100, int(out_l * 140)))
        err = self.engine.get_error()
        if err:
            self.status_lbl.setText(f"⚠️ Ses motoru: {err}")

    def closeEvent(self, event):
        self.meter_timer.stop()
        self.watch_timer.stop()
        self.hotkeys.stop()
        self.engine.stop()
        self.pw.teardown()
        super().closeEvent(event)

    # --- Drag & Drop + Downloads Watcher + Peter Pack ---
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        exts = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus", ".webm")
        files = []
        for url in event.mimeData().urls():
            p = url.toLocalFile()
            if p and os.path.isfile(p) and p.lower().endswith(exts):
                files.append(p)
        if not files:
            return
        self._import_files_to_soundboard(files, autoplay_first=True)

    def _import_files_to_soundboard(self, files: List[str], autoplay_first: bool = False):
        added_entries: List[SoundboardEntry] = []
        for f in files:
            try:
                entry = import_local_sound(f)
                if not any(e.id == entry.id for e in self.library):
                    self.library.append(entry)
                    added_entries.append(entry)
                else:
                    existing = next((e for e in self.library if e.id == entry.id), None)
                    if existing:
                        added_entries.append(existing)
            except Exception as exc:
                self.status_lbl.setText(f"⚠️ {os.path.basename(f)} eklenemedi: {exc}")

        if added_entries:
            save_library(self.library)
            self._rebuild_soundboard_grid()
            self._setup_shortcuts()
            self.status_lbl.setText(f"✅ {len(added_entries)} ses Soundboard'a eklendi!")
            if autoplay_first:
                self._play_library_entry(added_entries[0], preview_only=False)

    def _toggle_watch_downloads(self):
        on = self.btn_watch_dl.isChecked()
        if on:
            # Snapshot existing files so we only auto-import newly downloaded ones
            self._watched_seen.clear()
            for d in self._watch_dirs:
                try:
                    for fn in os.listdir(d):
                        self._watched_seen.add(os.path.join(d, fn))
                except Exception:
                    pass
            self.btn_watch_dl.setText("📥 İndirilenleri İzle: AÇIK")
            self.status_lbl.setText("📥 Downloads izleniyor: tarayıcıdan indirdiğin sesler otomatik eklenecek!")
        else:
            self.btn_watch_dl.setText("📥 İndirilenleri İzle: KAPALI")

    def _poll_downloads_folder(self):
        if not hasattr(self, "btn_watch_dl") or not self.btn_watch_dl.isChecked():
            return
        exts = (".mp3", ".wav", ".ogg", ".flac", ".m4a", ".opus")
        new_files = []
        for d in self._watch_dirs:
            try:
                for fn in os.listdir(d):
                    full = os.path.join(d, fn)
                    if full in self._watched_seen:
                        continue
                    if fn.endswith((".crdownload", ".part", ".tmp")):
                        continue
                    if not fn.lower().endswith(exts) or not os.path.isfile(full):
                        self._watched_seen.add(full)
                        continue
                    if os.path.getsize(full) > 512:
                        self._watched_seen.add(full)
                        new_files.append(full)
            except Exception:
                pass
        if new_files:
            self._import_files_to_soundboard(new_files, autoplay_first=self.chk_watch_autoplay.isChecked())

    def _install_peter_pack(self):
        self.btn_peter_pack.setEnabled(False)
        self.btn_peter_pack.setText("⏳ İndiriliyor...")
        self.status_lbl.setText("MyInstants'tan Peter Griffin ses paketi indiriliyor...")
        w = PeterPackWorker()
        w.finished_entries.connect(self._on_peter_pack_ready)
        w.failed.connect(self._on_peter_pack_failed)
        w.finished.connect(lambda: self._cleanup_worker(w))
        self.workers.append(w)
        w.start()

    def _on_peter_pack_ready(self, entries: List[SoundboardEntry]):
        self.btn_peter_pack.setEnabled(True)
        self.btn_peter_pack.setText("👓 Peter Griffin Paketi")
        added = 0
        for e in entries:
            if not any(x.id == e.id for x in self.library):
                self.library.append(e)
                added += 1
        if added:
            save_library(self.library)
            self._rebuild_soundboard_grid()
            self._setup_shortcuts()
        self.status_lbl.setText(f"✅ {added} Peter Griffin sesi Soundboard'a eklendi!")

    def _on_peter_pack_failed(self, msg: str):
        self.btn_peter_pack.setEnabled(True)
        self.btn_peter_pack.setText("👓 Peter Griffin Paketi")
        self.status_lbl.setText(f"⚠️ Peter paketi hatası: {msg}")

    # --- TTS / ModelsLab AI Tab ---
    def _build_tts_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)

        cfg_panel = QFrame()
        cfg_panel.setObjectName("Panel")
        cfg_lay = QGridLayout(cfg_panel)
        cfg_lay.setSpacing(8)

        cfg_lay.addWidget(QLabel("Sağlayıcı:"), 0, 0)
        self.tts_provider = QComboBox()
        self.tts_provider.addItem("ModelsLab (Peter Griffin AI)", "modelslab")
        self.tts_provider.addItem("Vocalize.fm (API)", "vocalize")
        self.tts_provider.addItem("ElevenLabs (API)", "elevenlabs")
        self.tts_provider.addItem("Özel OpenAI-Uyumlu API", "openai_compat")
        idx = self.tts_provider.findData(self.tts_cfg.provider)
        if idx >= 0:
            self.tts_provider.setCurrentIndex(idx)
        cfg_lay.addWidget(self.tts_provider, 0, 1)

        cfg_lay.addWidget(QLabel("Model / Voice ID:"), 0, 2)
        self.tts_voice_id = QLineEdit(self.tts_cfg.voice_id or "petergriffin")
        self.tts_voice_id.setPlaceholderText("petergriffin (ModelsLab) / 15870 (Vocalize)")
        cfg_lay.addWidget(self.tts_voice_id, 0, 3)

        cfg_lay.addWidget(QLabel("API Anahtarı:"), 1, 0)
        self.tts_api_key = QLineEdit(self.tts_cfg.api_key)
        self.tts_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.tts_api_key.setPlaceholderText("ModelsLab API Key yapıştır...")
        cfg_lay.addWidget(self.tts_api_key, 1, 1)

        cfg_lay.addWidget(QLabel("Algoritma / Model:"), 1, 2)
        self.tts_model = QLineEdit(self.tts_cfg.model or "rmvpe")
        self.tts_model.setPlaceholderText("rmvpe (ModelsLab) / vocalize-tts")
        cfg_lay.addWidget(self.tts_model, 1, 3)

        self.tts_custom_url = QLineEdit(self.tts_cfg.custom_url)
        self.tts_custom_url.setPlaceholderText("Özel API URL (sadece Özel OpenAI-Uyumlu seçiliyse)")
        cfg_lay.addWidget(QLabel("Özel URL:"), 2, 0)
        cfg_lay.addWidget(self.tts_custom_url, 2, 1, 1, 2)

        btn_save_tts = QPushButton("💾 Ayarları Kaydet")
        btn_save_tts.clicked.connect(self._save_tts_settings)
        cfg_lay.addWidget(btn_save_tts, 2, 3)

        layout.addWidget(cfg_panel)

        # --- ModelsLab Mic -> Peter Griffin Voice Cover Box ---
        ml_panel = QFrame()
        ml_panel.setObjectName("Panel")
        ml_lay = QVBoxLayout(ml_panel)
        ml_lay.setSpacing(8)
        ml_lay.addWidget(QLabel("<b>🎙️ Konuş -> ModelsLab AI (petergriffin) ile Gerçek Peter Griffin'e Dönüştür</b>"))

        ml_row = QHBoxLayout()
        self.btn_ml_rec = QPushButton("🎙️ Kaydı Başlat (Konuş)")
        self.btn_ml_rec.setObjectName("PrimaryBtn")
        self.btn_ml_rec.setCheckable(True)
        self.btn_ml_rec.setMinimumHeight(44)
        self.btn_ml_rec.clicked.connect(self._toggle_modelslab_record)
        ml_row.addWidget(self.btn_ml_rec, 2)

        self.btn_ml_file = QPushButton("📁 Ses Dosyasını Peter Griffin Yap")
        self.btn_ml_file.setMinimumHeight(44)
        self.btn_ml_file.clicked.connect(self._convert_file_modelslab)
        ml_row.addWidget(self.btn_ml_file, 1)

        self.chk_ml_save_sb = QCheckBox("Soundboard'a da kaydet")
        self.chk_ml_save_sb.setChecked(True)
        ml_row.addWidget(self.chk_ml_save_sb)
        ml_lay.addLayout(ml_row)

        ml_hint = QLabel(
            "💡 'Kaydı Başlat'a basıp cümleni söyle, tekrar bas -> sesin ModelsLab (model_id: petergriffin) "
            "üzerinden gerçek Peter Griffin AI sesine dönüşüp sanal mikrofondan karşıya çalınır!"
        )
        ml_hint.setWordWrap(True)
        ml_hint.setStyleSheet("color: #8f9bb8; font-size: 12px;")
        ml_lay.addWidget(ml_hint)
        layout.addWidget(ml_panel)

        # --- Text -> Speech Box ---
        txt_panel = QFrame()
        txt_panel.setObjectName("Panel")
        txt_lay = QVBoxLayout(txt_panel)
        txt_lay.addWidget(QLabel("<b>🗣️ Metin -> Ses (Yazdığını Sanal Mikrofondan Okut)</b>"))

        self.tts_text = QPlainTextEdit()
        self.tts_text.setPlaceholderText("Buraya yaz: Hey Lois, remember the time...")
        self.tts_text.setStyleSheet(
            "background-color: #12141c; border: 1px solid #2e3447; border-radius: 8px; padding: 8px;"
        )
        txt_lay.addWidget(self.tts_text, 1)

        btn_row = QHBoxLayout()
        self.btn_tts_play = QPushButton("🔊 Oku (Herkes Duysun)")
        self.btn_tts_play.setObjectName("PrimaryBtn")
        self.btn_tts_play.clicked.connect(lambda: self._run_tts(preview=False, save_sb=False))

        self.btn_tts_prev = QPushButton("🎧 Önizle")
        self.btn_tts_prev.clicked.connect(lambda: self._run_tts(preview=True, save_sb=False))

        self.btn_tts_save = QPushButton("➕ Oku ve Soundboard'a Kaydet")
        self.btn_tts_save.setObjectName("SuccessBtn")
        self.btn_tts_save.clicked.connect(lambda: self._run_tts(preview=False, save_sb=True))

        btn_row.addWidget(self.btn_tts_play, 2)
        btn_row.addWidget(self.btn_tts_prev, 1)
        btn_row.addWidget(self.btn_tts_save, 2)
        txt_lay.addLayout(btn_row)

        layout.addWidget(txt_panel, 1)
        return page

    def _collect_tts_cfg(self) -> TtsConfig:
        return TtsConfig(
            provider=self.tts_provider.currentData() or "modelslab",
            api_key=self.tts_api_key.text().strip(),
            voice_id=self.tts_voice_id.text().strip() or "petergriffin",
            custom_url=self.tts_custom_url.text().strip(),
            model=self.tts_model.text().strip() or "rmvpe",
        )

    def _save_tts_settings(self):
        self.tts_cfg = self._collect_tts_cfg()
        save_tts_config(self.tts_cfg)
        self.status_lbl.setText("💾 AI / API ayarları kaydedildi.")

    def _toggle_modelslab_record(self):
        self._save_tts_settings()
        if self.btn_ml_rec.isChecked():
            if not self.tts_cfg.api_key:
                self.btn_ml_rec.setChecked(False)
                QMessageBox.warning(
                    self,
                    "ModelsLab API Anahtarı Gerekli",
                    "ModelsLab kullanmak için yukarıdaki 'API Anahtarı' kutusuna kendi ModelsLab API key'ini gir.",
                )
                return
            rc = self.engine.rec_start()
            if rc != 0:
                self.btn_ml_rec.setChecked(False)
                QMessageBox.warning(self, "Hata", "Mikrofon kaydı başlatılamadı.")
                return
            self.btn_ml_rec.setText("⏹ Kaydı Bitir & Peter Griffin Yap!")
            self.btn_ml_rec.setStyleSheet("background-color: #d9384a; border-color: #ff5c6f; color: #fff;")
            self.status_lbl.setText("🔴 Konuş... Bitince tekrar butona bas!")
        else:
            self.btn_ml_rec.setStyleSheet("")
            self.btn_ml_rec.setText("⏳ Dönüştürülüyor...")
            self.btn_ml_rec.setEnabled(False)
            wav_path = os.path.join(DATA_DIR, "mic_clip_rec.wav")
            frames = self.engine.rec_stop_wav(wav_path)
            if frames <= 2400:
                self.btn_ml_rec.setEnabled(True)
                self.btn_ml_rec.setText("🎙️ Kaydı Başlat (Konuş)")
                self.status_lbl.setText("⚠️ Kayıt çok kısa, tekrar dene.")
                return
            self._start_modelslab_convert(wav_path)

    def _convert_file_modelslab(self):
        self._save_tts_settings()
        if not self.tts_cfg.api_key:
            QMessageBox.warning(
                self,
                "ModelsLab API Anahtarı Gerekli",
                "Önce yukarıdaki kutuya kendi ModelsLab API key'ini gir.",
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Dönüştürülecek Ses", os.path.expanduser("~"),
            "Ses Dosyaları (*.mp3 *.wav *.ogg *.flac *.m4a);;Tüm Dosyalar (*)",
        )
        if not path:
            return
        self.btn_ml_rec.setEnabled(False)
        self.btn_ml_file.setEnabled(False)
        self._start_modelslab_convert(path)

    def _start_modelslab_convert(self, audio_path: str):
        model_id = self.tts_cfg.voice_id or "petergriffin"
        algo = self.tts_cfg.model if self.tts_cfg.model in ("rmvpe", "crepe", "pm", "harvest") else "rmvpe"
        self.status_lbl.setText(f"⏳ ModelsLab AI dönüştürüyor ({model_id})...")
        w = ModelsLabConvertWorker(
            self.tts_cfg.api_key,
            audio_path,
            model_id=model_id,
            pitch=0,
            algorithm=algo,
            save_sb=self.chk_ml_save_sb.isChecked(),
        )
        w.ready.connect(self._on_modelslab_ready)
        w.failed.connect(self._on_modelslab_failed)
        w.finished.connect(lambda: self._cleanup_worker(w))
        self.workers.append(w)
        w.start()

    def _on_modelslab_ready(self, path: str, pcm: np.ndarray, label: str, save_sb: bool):
        self.btn_ml_rec.setEnabled(True)
        self.btn_ml_rec.setText("🎙️ Kaydı Başlat (Konuş)")
        self.btn_ml_file.setEnabled(True)
        self.pcm_cache[path] = pcm
        self.engine.play_pcm(pcm, 1.0, preview_only=False)
        self.status_lbl.setText(f"🔊 {label} dönüştürüldü ve herkese çalınıyor!")
        if save_sb:
            uid = os.path.splitext(os.path.basename(path))[0]
            if not any(e.id == uid for e in self.library):
                self.library.append(SoundboardEntry(
                    id=uid,
                    title=f"{label} #{len(self.library)+1}",
                    file_path=path,
                    color="#f59e0b",
                    volume=1.0,
                ))
                save_library(self.library)
                self._rebuild_soundboard_grid()
                self._setup_shortcuts()

    def _on_modelslab_failed(self, msg: str):
        self.btn_ml_rec.setEnabled(True)
        self.btn_ml_rec.setText("🎙️ Kaydı Başlat (Konuş)")
        self.btn_ml_file.setEnabled(True)
        self.status_lbl.setText(f"⚠️ ModelsLab Hatası: {msg}")
        QMessageBox.warning(self, "ModelsLab Hatası", msg)

    def _run_tts(self, preview: bool, save_sb: bool):
        self._save_tts_settings()
        text = self.tts_text.toPlainText().strip()
        if not text:
            QMessageBox.warning(self, "Uyarı", "Lütfen okunacak bir metin yaz.")
            return
        if not self.tts_cfg.api_key:
            QMessageBox.warning(
                self,
                "API Anahtarı Gerekli",
                "TTS API kullanmak için API Anahtarı girmelisin.\n\n"
                "Anahtarın yoksa tarayıcıdan indirdiğin sesleri Soundboard'a sürükleyip bırakabilir "
                "veya '📥 İndirilenleri İzle' özelliğini kullanabilirsin.",
            )
            return

        self.btn_tts_play.setEnabled(False)
        self.btn_tts_prev.setEnabled(False)
        self.btn_tts_save.setEnabled(False)
        self.status_lbl.setText("⏳ TTS sesi üretiliyor...")
        w = TtsWorker(self.tts_cfg, text, preview, save_sb)
        w.ready.connect(self._on_tts_ready)
        w.failed.connect(self._on_tts_failed)
        w.finished.connect(lambda: self._cleanup_worker(w))
        self.workers.append(w)
        w.start()

    def _on_tts_ready(self, path: str, pcm: np.ndarray, text: str, preview: bool, save_sb: bool):
        self.btn_tts_play.setEnabled(True)
        self.btn_tts_prev.setEnabled(True)
        self.btn_tts_save.setEnabled(True)
        self.pcm_cache[path] = pcm
        self.engine.play_pcm(pcm, 1.0, preview_only=preview)
        self.status_lbl.setText("🎧 TTS önizleniyor..." if preview else "🔊 TTS herkese okunuyor!")
        if save_sb:
            short = (text[:28] + "...") if len(text) > 28 else text
            uid = os.path.splitext(os.path.basename(path))[0]
            if not any(e.id == uid for e in self.library):
                self.library.append(SoundboardEntry(
                    id=uid,
                    title=f"🗣️ {short}",
                    file_path=path,
                    color="#eab308",
                    volume=1.0,
                ))
                save_library(self.library)
                self._rebuild_soundboard_grid()
                self._setup_shortcuts()

    def _on_tts_failed(self, msg: str):
        self.btn_tts_play.setEnabled(True)
        self.btn_tts_prev.setEnabled(True)
        self.btn_tts_save.setEnabled(True)
        self.status_lbl.setText(f"⚠️ TTS Hatası: {msg}")
        QMessageBox.warning(self, "TTS Hatası", msg)
