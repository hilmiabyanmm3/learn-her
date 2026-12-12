@echo off
setlocal EnableDelayedExpansion
echo ========================================================
echo  Launching Catalysis Simulation ^& Learning Platform...
echo ========================================================

:: 1. Check if Python 3 is installed
python --version >nul 2>&1
if %errorlevel% neq 0 (
    py -3 --version >nul 2>&1
    if !errorlevel! equ 0 (
        set "PYTHON_CMD=py -3"
    ) else (
        echo [INFO] Python was not detected on this system.
        echo [INFO] Attempting automatic Python 3.11 installation...

        where winget >nul 2>&1
        if !errorlevel! equ 0 (
            echo Installing Python 3.11 via winget...
            winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements --silent
        ) else (
            echo Downloading official Python 3.11 installer...
            powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe' -OutFile '%TEMP%\python-3.11.9-amd64.exe'"
            if exist "%TEMP%\python-3.11.9-amd64.exe" (
                echo Running silent Python installation...
                "%TEMP%\python-3.11.9-amd64.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0
                del "%TEMP%\python-3.11.9-amd64.exe" >nul 2>&1
            ) else (
                echo [ERROR] Failed to download Python installer. Please install Python 3.10+ manually from https://www.python.org/downloads/
                pause
                exit /b 1
            )
        )

        :: Refresh PATH in current session so newly installed Python is found immediately
        set "PATH=%LocalAppData%\Programs\Python\Python311;%LocalAppData%\Programs\Python\Python311\Scripts;%ProgramFiles%\Python311;%ProgramFiles%\Python311\Scripts;%PATH%"
        python --version >nul 2>&1
        if !errorlevel! neq 0 (
            echo [ERROR] Python installation completed, but PATH update requires restarting this terminal.
            echo Please close and re-run run_windows.bat.
            pause
            exit /b 1
        )
        set "PYTHON_CMD=python"
        echo [OK] Python successfully installed!
    )
) else (
    set "PYTHON_CMD=python"
)

for /f "tokens=*" %%v in ('%PYTHON_CMD% --version') do echo [OK] Detected %%v

:: 2. Create virtual environment if missing
if not exist ".venv" (
    echo Creating virtual environment...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

:: 3. Activate virtual environment & install dependencies
call .venv\Scripts\activate.bat
echo Installing / updating dependencies...
python -m pip install --upgrade pip
pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install required packages.
    pause
    exit /b 1
)

:: 4. Launch Streamlit application
echo Starting Streamlit application...
streamlit run Main_Menu.py
if errorlevel 1 pause
