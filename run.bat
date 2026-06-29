@echo off
cd /d "%~dp0"
set PYTHON=C:\Users\lenovo\AppData\Local\Programs\Python\Python312\pythonw.exe

echo [%date% %time%] AutoDial launching... >> "%APPDATA%\AutoDial\launch.log"

"%PYTHON%" "%~dp0autodial.py" 2>&1 >> "%APPDATA%\AutoDial\stderr.log"

echo [%date% %time%] AutoDial exited with code %errorlevel% >> "%APPDATA%\AutoDial\launch.log"
