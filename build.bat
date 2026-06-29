@echo off
set PYTHON=C:\Users\lenovo\AppData\Local\Programs\Python\Python312\python.exe
echo ============================================
echo  AutoDial - Build EXE
echo ============================================
echo.

cd /d "%~dp0"

if not exist "%PYTHON%" (
    echo [ERROR] Python not found at %PYTHON%
    pause
    exit /b 1
)

echo Building, please wait...
"%PYTHON%" -m PyInstaller --onefile --windowed --name AutoDial autodial.py

if %errorlevel% equ 0 (
    echo.
    echo Build successful!
    echo Output: dist\AutoDial.exe
) else (
    echo.
    echo Build failed. Run install_deps.bat first.
)
echo.
pause
