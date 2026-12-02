# Starts the API (port 8000) and the Streamlit UI (port 8501). Ctrl+C stops the UI; close the API window to stop it.
$root = Split-Path $PSScriptRoot -Parent
Set-Location $root
Start-Process -WindowStyle Minimized -FilePath ".\.venv\Scripts\python.exe" -ArgumentList "-m","uvicorn","backend.app.main:app","--port","8000"
Start-Sleep 4
Set-Location "$root\frontend"
& "..\.venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501
