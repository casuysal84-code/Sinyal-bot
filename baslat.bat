@echo off
cd /d "%~dp0"
title SinyalBot
python --version >nul 2>&1
if errorlevel 1 (
  echo Python kurulu degil ya da PATH'e eklenmemis.
  pause
  exit /b
)
if exist konu.txt goto basla
set /p KONU=ntfy konu adini yaz ve Enter'a bas: 
>konu.txt echo %KONU%
del state.json >nul 2>&1
:basla
python signal_bot_live.py
echo Bot durdu. 10 saniye sonra yeniden basliyor...
timeout /t 10 >nul
goto basla
