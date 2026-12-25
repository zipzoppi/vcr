@echo off
chcp 65001 >nul
title VCR Windows .EXE Derleyici
cd /d "%~dp0"

python -m pip install --upgrade pip
python -m pip install -r requirements-windows.txt pyinstaller

pyinstaller ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name "VCR" ^
  --icon "assets\icon.ico" ^
  --add-data "assets;assets" ^
  main.py

echo.
echo [TAMAMLANDI] dist\VCR.exe hazir!
echo Paylasmak icin sadece dist\VCR.exe dosyasini gonder (Windows kullanicilari icin VB-CABLE + ffmpeg onerilir).
pause
