@echo off
cd /d "%~dp0"
echo ============================================
echo   OpenVP-Studio - Free Virtual Production
echo ============================================
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4 Address"') do echo   PC LAN IP:%%a
echo   Control Room:     http://localhost:8765
echo   iPhone Companion: http://^<PC-LAN-IP^>:8765/companion
echo ============================================
".venv\Scripts\python.exe" -m uvicorn openvp.server:app --host 0.0.0.0 --port 8765
pause
