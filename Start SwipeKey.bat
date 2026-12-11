@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw "%~dp0swipekey.py" & exit /b)
where pyw >nul 2>nul && (start "" pyw "%~dp0swipekey.py" & exit /b)
echo Python was not found. Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH").
pause
