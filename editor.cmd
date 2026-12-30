@echo off
rem Start the panel editor and open it in a browser.
rem
rem Close this window, or press Ctrl+C in it, to stop the editor. That is also
rem how you test the handover: an exported app routes its frames through the
rem editor while this is running, and takes the panel itself within a second of
rem the editor going away.
setlocal
cd /d "%~dp0"

set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo Could not find the virtual environment at:
  echo   %PY%
  echo.
  echo Create it with:  python -m venv .venv
  echo Then install:    .venv\Scripts\python -m pip install -r requirements.txt
  echo.
  pause
  exit /b 1
)

echo Starting the editor on http://127.0.0.1:8765
echo Close this window to stop it.
echo.
rem Open the browser a moment later, in the background. Opening it first shows
rem a connection error, because uvicorn has not finished binding the port yet.
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start "" http://127.0.0.1:8765"
"%PY%" -m uvicorn app.backend.main:app --port 8765
