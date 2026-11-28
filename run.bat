@echo off
title PureVoice Studio - Music-Free Vocal Extractor
cd /d "%~dp0"
echo ========================================================
echo   Starting PureVoice Studio...
echo ========================================================
echo.
call venv\Scripts\activate.bat
start http://127.0.0.1:5000
python app.py
pause
