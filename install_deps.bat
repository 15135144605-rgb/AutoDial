@echo off
set PYTHON=C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe
echo ============================================
echo  AutoDial - Install Dependencies
echo ============================================
echo.

if not exist "%PYTHON%" (
    echo [ERROR] Python not found at %PYTHON%
    pause
    exit /b 1
)

echo [1/3] Installing pystray...
"%PYTHON%" -m pip install pystray

echo.
echo [2/3] Pillow already installed, skip.

echo.
echo [3/3] Installing pyinstaller...
"%PYTHON%" -m pip install pyinstaller

echo.
echo Done!
echo.
echo To run:   run.bat
echo To build: build.bat
echo.
pause
