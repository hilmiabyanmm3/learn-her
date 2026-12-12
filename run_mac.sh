#!/bin/bash
set -e

echo "========================================================"
echo " Launching Catalysis Simulation & Learning Platform..."
echo "========================================================"

# 1. Check if Python 3 is installed; install automatically if missing
if ! command -v python3 >/dev/null 2>&1; then
    echo "[INFO] Python 3 was not detected on this system."
    if command -v brew >/dev/null 2>&1; then
        echo "[INFO] Installing Python 3.11 via Homebrew..."
        brew install python@3.11
        export PATH="/opt/homebrew/opt/python@3.11/bin:/usr/local/opt/python@3.11/bin:$PATH"
    else
        echo "[INFO] Downloading official Python 3.11 macOS installer..."
        PKG_PATH="/tmp/python-3.11.9-macos11.pkg"
        curl -fL "https://www.python.org/ftp/python/3.11.9/python-3.11.9-macos11.pkg" -o "$PKG_PATH"
        echo "[INFO] Installing Python 3.11 (administrator password may be required)..."
        sudo installer -pkg "$PKG_PATH" -target /
        rm -f "$PKG_PATH"
        export PATH="/Library/Frameworks/Python.framework/Versions/3.11/bin:$PATH"
    fi

    if ! command -v python3 >/dev/null 2>&1; then
        echo "[ERROR] Python 3 installation failed. Please install Python 3.10+ from https://www.python.org/downloads/"
        exit 1
    fi
    echo "[OK] Python 3 successfully installed!"
fi

echo "[OK] Detected $(python3 --version)"

# 2. Create virtual environment if missing
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi

# 3. Activate virtual environment & install dependencies
source .venv/bin/activate
echo "Installing / updating dependencies..."
python -m pip install --upgrade pip
pip install -r requirements.txt

# 4. Launch Streamlit application
echo "Starting Streamlit application..."
streamlit run Main_Menu.py
