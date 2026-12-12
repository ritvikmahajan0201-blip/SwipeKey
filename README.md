# SwipeKey ⌨️✨

*When you are too lazy to type, try SwipeKey.*

A swipe-to-type on-screen keyboard for Windows: glide your mouse across the letters and the word appears in any app (WhatsApp, Chrome, Word...), just like Gboard on Android.

## Features
- **Swipe typing** with a shape-matching decoder + word frequencies (40k English words)
- **Hinglish support**: ~580 common Romanized Hindi words (kya, hai, nahi, kaise...), with English / Hinglish / Both modes
- **Learns new words** instantly after you type them once
- **Works in every app**: never steals focus; types through Windows `SendInput`
- **Animated glowing swipe trail** with sparks and 5 styles (Rainbow, Neon, Fire, Ice, Gold)
- Android-style suggestion bar, key pop-ups, auto-capitalisation, contractions (dont → don't)
- **Open it instantly**: click the mouse scroll wheel anywhere (single or double click, configurable)
- **Taskbar integration**: tray icon, pin-able taskbar button, `Ctrl+Alt+K` hotkey, start with Windows
- Pure Python + tkinter, no dependencies

## Install
1. Install [Python 3](https://www.python.org/downloads/) (tick *Add python.exe to PATH*).
2. Double-click **`Install SwipeKey (taskbar + tray).bat`**.

Or just run `pythonw swipekey.py`. After updating, run `Restart SwipeKey.bat` to close old copies and start the new one. To build a standalone `.exe`, run `Build exe (optional).bat`.

## Usage
- Hold the left mouse button on the first letter, glide through the word, release.
- Wrong word? Click another suggestion to swap it. Backspace after a swipe deletes the whole word.
- 🌐 `EN·HI` key switches language; ✦ changes the trail style.
