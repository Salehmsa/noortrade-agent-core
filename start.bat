@echo off
REM start.bat - opens a PowerShell window in this folder with .venv activated

cd /d "%~dp0"

if not exist ".venv\Scripts\Activate.ps1" (
    echo ERROR: .venv not found in this folder.
    echo Run:  py -3.12 -m venv .venv  then  .venv\Scripts\pip install -r requirements-dev.txt
    pause
    exit /b 1
)

powershell -NoExit -ExecutionPolicy Bypass -Command "& { & '.\.venv\Scripts\Activate.ps1'; Write-Host ''; Write-Host '  NoorTrade Agent - environment ready' -ForegroundColor Green; Write-Host ''; Write-Host '  python -m noortrade_agent \"your question\"' -ForegroundColor Gray; Write-Host '  python -m noortrade_agent --lang both \"your question\"' -ForegroundColor Gray; Write-Host '  uvicorn api.main:app --port 8000      (API, docs at /docs)' -ForegroundColor Gray; Write-Host '  pytest                                 (tests, no API key needed)' -ForegroundColor Gray; Write-Host '' }"
