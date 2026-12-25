<p align="center">
  <img src="assets/icon.svg" width="128" height="128" alt="VCR Logo" />
</p>

<h1 align="center">VCR</h1>

<p align="center">WhatsApp Web, Discord, Zoom ve oyunlarda kullanılabilen <b>gerçek zamanlı ses değiştirici + MyInstants soundboard</b> (Linux & Windows).</p>

## Özellikler
- **Canlı Ses Değiştirici:** Pitch, Boğaz/Formant, Peter Griffin, **Ağır Çekim**, Robot, Şeytan, Telsiz, Mağara, Uzaylı, Kötü Mikrofon.
- **MyInstants Tarayıcı & Global Kısayollar:** Sesleri uygulama içinden ara, indir, `F1`-`F12` / `Numpad` / `Ctrl+...` kısayolu ata — oyunda veya Discord'da arka planda çal.
- **Peter Griffin Ses Paketi** + **İndirilenleri Otomatik İzle** + **Sürükle-Bırak**.
- **AI Ses (ModelsLab & TTS):** Kendi API anahtarınla ses dönüştürme veya metin okutma.

---

## Linux (Ubuntu / Debian) Kurulum
### Yöntem 1: `.deb` paketiyle (paylaşılabilir)
```bash
sudo apt install ./dist/vcr_1.0.0_amd64.deb
```
Uygulama menüsünden **VCR** olarak aç (veya terminalden `vcr`).

### Yöntem 2: Tek tık kurulum
```bash
./install_linux.sh
```

> **WhatsApp Web / Discord'da Kullanım:** Uygulamayı aç → üst bardaki **`Varsayılan Mic Yap`** butonuna bas. (Açık olan WhatsApp Web / Discord akışları otomatik sanal mikrofona yönlendirilir.)

---

## Windows Kurulum & `.exe` Yapma
1. [VB-CABLE](https://vb-audio.com/Cable/) sanal mikrofon sürücüsünü kur (karşı tarafın seni duyması için).
2. [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) kurulu olsun (MyInstants MP3 çözmek için).
3. **`start_windows.bat`** dosyasına çift tıkla — otomatik kurup çalıştırır.
4. Tek dosya **`VCR.exe`** üretmek için **`build_windows.bat`** çalıştır (`dist\VCR.exe` oluşur).
   - GitHub'a yükleyip `v1.0.0` etiketi atarsan **`.github/workflows/build.yml`** otomatik olarak hem **`VCR.exe`** hem **`vcr_1.0.0_amd64.deb`** paketini derler!
