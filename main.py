#!/usr/bin/env python3
import os
import signal
import sys

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QMessageBox

if getattr(sys, "frozen", False):
    ROOT_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
else:
    ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from ui.main_window import MainWindow


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("VCR")

    for rel in ("assets/icon.png", "assets/icon.svg"):
        icon_path = os.path.join(ROOT_DIR, rel)
        if os.path.exists(icon_path):
            app.setWindowIcon(QIcon(icon_path))
            break

    if sys.platform == "win32":
        from backend.windows_audio import WindowsAudioEngine, WindowsAudioManager

        pw = WindowsAudioManager()
        if not pw.setup_virtual_mic():
            QMessageBox.critical(
                None,
                "Ses Hatası",
                "sounddevice / PortAudio başlatılamadı. Lütfen 'pip install sounddevice' çalıştırın.",
            )
            sys.exit(1)
        engine = WindowsAudioEngine()
    else:
        from backend.engine_bridge import AudioEngineBridge
        from backend.pipewire_manager import PipeWireManager

        pw = PipeWireManager()
        if not pw.setup_virtual_mic():
            QMessageBox.critical(
                None,
                "PipeWire Hatası",
                "Sanal mikrofon oluşturulamadı (pactl module-null-sink / module-remap-source başarısız).",
            )
            sys.exit(1)

        so_path = os.path.join(ROOT_DIR, "engine", "audio_engine.so")
        engine = AudioEngineBridge(so_path)

    win = MainWindow(pw, engine)

    def handle_sig(*_):
        win.close()
        app.quit()

    signal.signal(signal.SIGINT, handle_sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_sig)

    win.show()
    ret = app.exec()
    engine.stop()
    pw.teardown()
    sys.exit(ret)


if __name__ == "__main__":
    main()
