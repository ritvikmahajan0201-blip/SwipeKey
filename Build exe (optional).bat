@echo off
cd /d "%~dp0"
python -m pip install pyinstaller
python -m PyInstaller --noconsole --onefile --name SwipeKey --add-data "words.txt;." --add-data "hinglish.txt;." --add-data "swipekey.ico;." --icon swipekey.ico swipekey.py
echo.
echo Done: your app is in the "dist" folder as SwipeKey.exe
pause
