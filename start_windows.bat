@echo off
chcp 65001 >nul
title VCR - Ses Degistirici & MyInstants
cd /d "%~dp0"

echo ========================================
echo   VCR - Ses Degistirici ^& Soundboard
echo ========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [HATA] Python bulunamadi!
    echo https://www.python.org/downloads/ adresinden Python 3.10+ kurun.
    echo Kurulumda "Add Python to PATH" kutusunu isaretleyin.
    pause
    exit /b 1
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
    echo [BILGI] ffmpeg bulunamadi ^(MyInstants MP3 cozmek icin gerekli^).
    echo Indirmek icin: https://www.gyan.dev/ffmpeg/builds/
    echo.
)

if not exist ".venv" (
    echo [1/2] Sanal ortam olusturuluyor...
    python -m venv .venv
)

echo [2/2] Gerekli paketler kontrol ediliyor...
call ".venv\Scripts\activate.bat"
python -m pip install -q --upgrade pip
python -m pip install -q -r requirements-windows.txt

echo.
echo [NOT] Discord / WhatsApp'in sesi duymasi icin VB-CABLE onerilir:
echo       https://vb-audio.com/Cable/
echo       ^(Karsidaki uygulamada mikrofon olarak "CABLE Output" secin^)
echo.
echo VCR baslatiliyor...
python main.py
if errorlevel 1 pause
