@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

rem Find the newest Python 3.9-3.13 on PATH (Kivy has no wheels for 3.14 yet)
set "PYEXE="
for %%V in (3.13 3.12 3.11 3.10 3.9) do (
  if not defined PYEXE (
    for /f "delims=" %%P in ('py -%%V -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
  )
)
if not defined PYEXE (
  for /f "delims=" %%P in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%P"
)
if not defined PYEXE (
  echo [XPT] Python not found. Install Python 3.12 from https://python.org and tick "Add to PATH".
  pause & exit /b 1
)
echo [XPT] Using Python: !PYEXE!

if not exist .venv (
  echo [XPT] Creating venv and installing Kivy ^(one time, needs internet^)...
  "!PYEXE!" -m venv .venv || (pause & exit /b 1)
  call .venv\Scripts\python -m pip install --upgrade pip
  call .venv\Scripts\pip install kivy || (echo [XPT] Kivy install failed. & pause & exit /b 1)
)
.venv\Scripts\python xpt_wifi_suite.py
