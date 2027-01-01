@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Stopping old server.py if running on port 18765...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*server.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul
echo Starting Card Price Dashboard on http://127.0.0.1:18765 ...
python server.py --open
pause
