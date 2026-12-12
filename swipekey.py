#!/usr/bin/env python3
"""
SwipeKey - a swipe-to-type on-screen keyboard for Windows (English + Hinglish).

* Hold the left mouse button on the first letter, glide over the letters
  of the word, and let go: the word is typed into whatever app you were
  using (WhatsApp, Chrome, Word...).
* Click keys normally to type letter by letter.
* 🌐 key switches English / Hinglish / Both.   ✦ changes the swipe-trail style.
* The keyboard never steals focus from your app.

Needs only Python 3 (with tkinter, included in the python.org installer).
Run with:   pythonw swipekey.py
"""
import os
import sys
import json
import math
import time
import random
import bisect
import heapq
import colorsys
from collections import defaultdict

import socket
import queue
import threading
import tkinter as tk

IS_WIN = sys.platform == "win32"
APP = "SwipeKey"
VERSION = "1.4"


# --------------------------------------------------------------------------
# Paths / settings
# --------------------------------------------------------------------------
def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def data_dir():
    root = os.environ.get("APPDATA") or os.path.expanduser("~")
    d = os.path.join(root, APP)
    os.makedirs(d, exist_ok=True)
    return d


SETTINGS_FILE = os.path.join(data_dir(), "settings.json")


def _log_path():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "swipekey.log")


def log(msg):
    """Append a line to swipekey.log next to the app (for troubleshooting)."""
    try:
        p = _log_path()
        if os.path.exists(p) and os.path.getsize(p) > 200_000:
            os.replace(p, p + ".old")
        with open(p, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def _excepthook(t, v, tb):
    import traceback
    log("ERROR " + "".join(traceback.format_exception(t, v, tb)))


sys.excepthook = _excepthook


def load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f)
    except Exception:
        pass


# --------------------------------------------------------------------------
# Keyboard geometry (in "key units": one key is 1 wide, ROW_H tall)
# --------------------------------------------------------------------------
ROW_H = 1.25
LETTER_ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"]
ROW_OFFSETS = [0.0, 0.5, 1.5]


def letter_centers():
    c = {}
    for r, (row, off) in enumerate(zip(LETTER_ROWS, ROW_OFFSETS)):
        for i, ch in enumerate(row):
            c[ch] = (off + i + 0.5, (r + 0.5) * ROW_H)
    return c


# --------------------------------------------------------------------------
# Swipe decoder (shape matching + word frequency + language mode)
# --------------------------------------------------------------------------
BETA = 0.11   # weight of word frequency (zipf scale ~1..8)
GAMMA = 0.9   # penalty for letters the path never came near
NEAR = 0.55   # how close (in key units) the path must pass a letter

LANG_MODES = ["both", "en", "hi"]
LANG_NAMES = {"both": "English + Hinglish", "en": "English", "hi": "Hinglish"}
LANG_SHORT = {"both": "EN·HI", "en": "EN", "hi": "HI"}


def path_len(p):
    return sum(math.dist(p[i], p[i + 1]) for i in range(len(p) - 1))


def resample(p, n):
    """Resample a polyline to n points evenly spaced along its length."""
    if len(p) == 1:
        return [p[0]] * n
    total = path_len(p)
    if total == 0:
        return [p[0]] * n
    step = total / (n - 1)
    pts = list(p)
    out = [pts[0]]
    acc = 0.0
    i = 1
    while i < len(pts):
        d = math.dist(pts[i - 1], pts[i])
        if d > 0 and acc + d >= step:
            t = (step - acc) / d
            q = (pts[i - 1][0] + t * (pts[i][0] - pts[i - 1][0]),
                 pts[i - 1][1] + t * (pts[i][1] - pts[i - 1][1]))
            out.append(q)
            pts.insert(i, q)
            acc = 0.0
        else:
            acc += d
        i += 1
    while len(out) < n:
        out.append(pts[-1])
    return out[:n]


class SwipeDecoder:
    def __init__(self, centers, n=32):
        self.c = centers
        self.n = n
        self.freq = {}                       # word -> base zipf
        self.src = defaultdict(set)          # word -> {"en","hi","user"}
        self.by_first = defaultdict(dict)    # first key -> {word: keyseq}
        self._ideal = {}
        self._ilen = {}
        self.sorted_words = []
        self._dirty = True
        self.mode = "both"
        self.eff = {}                        # word -> zipf for current mode (None = hidden)

    def add(self, word, z, src="en"):
        keys = [ch for ch in word.lower() if ch in self.c]
        if not keys:
            return
        seq = [keys[0]] + [b for a, b in zip(keys, keys[1:]) if b != a]
        self.src[word].add(src)
        if self.freq.get(word, -1) < z:
            self.freq[word] = z
        self.by_first[seq[0]][word] = "".join(seq)
        self._dirty = True
        self.eff[word] = self._eff(word)

    def _eff(self, w):
        z = self.freq[w]
        s = self.src[w]
        if "user" in s:
            return max(z, 5.3)
        if self.mode == "en" and "en" not in s:
            return None
        if self.mode == "hi" and "hi" in s:
            return z + 0.8
        return z

    def set_mode(self, mode):
        self.mode = mode
        self.eff = {w: self._eff(w) for w in self.freq}

    def ideal(self, seq):
        r = self._ideal.get(seq)
        if r is None:
            pts = [self.c[k] for k in seq]
            r = resample(pts, self.n)
            self._ideal[seq] = r
            self._ilen[seq] = path_len(pts)
        return r

    def decode(self, pts, k=5):
        if len(pts) < 2:
            return []
        user = resample(pts, self.n)
        ulen = path_len(pts)
        s, e = pts[0], pts[-1]
        R = 1.3
        firsts = [ch for ch, p in self.c.items() if math.dist(p, s) < R]
        lasts = {ch for ch, p in self.c.items() if math.dist(p, e) < R}
        n = self.n
        eff = self.eff
        scored = []
        for f in firsts:
            for w, seq in self.by_first[f].items():
                if seq[-1] not in lasts or len(seq) < 2:
                    continue
                z = eff.get(w)
                if z is None:
                    continue
                ideal = self.ideal(seq)
                il = self._ilen[seq]
                if il > ulen * 1.7 + 1.5 or il < ulen * 0.4 - 1.5:
                    continue
                d = 0.0
                for (ax, ay), (bx, by) in zip(user, ideal):
                    d += math.hypot(ax - bx, ay - by)
                d /= n
                scored.append((d - BETA * z, d, w, seq))
        best = heapq.nsmallest(50, scored)
        dense = resample(pts, 80)
        out = []
        for _, d, w, seq in best:
            cov = 0.0
            for ch in set(seq):
                cx, cy = self.c[ch]
                m = math.sqrt(min((cx - x) ** 2 + (cy - y) ** 2 for x, y in dense))
                if m > NEAR:
                    cov += m - NEAR
            out.append((d + GAMMA * cov - BETA * eff[w], w))
        out.sort()
        return [w for _, w in out[:k]]

    def complete(self, prefix, k=3):
        if self._dirty:
            self.sorted_words = sorted(self.freq)
            self._dirty = False
        p = prefix.lower()
        i = bisect.bisect_left(self.sorted_words, p)
        cands = []
        while i < len(self.sorted_words) and self.sorted_words[i].startswith(p):
            w = self.sorted_words[i]
            z = self.eff.get(w)
            if z is not None:
                cands.append((z, w))
            i += 1
        return [w for _, w in heapq.nlargest(k, cands)]


def load_words(dec, path, default_z=None, src="en"):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            w = parts[0].lower()
            try:
                z = float(parts[1]) if len(parts) > 1 else default_z
            except ValueError:
                z = default_z
            if z is not None:
                dec.add(w, z, src)


# --------------------------------------------------------------------------
# Sending keystrokes to the focused app (Windows SendInput)
# --------------------------------------------------------------------------
if IS_WIN:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)

    INPUT_KEYBOARD = 1
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    VK_BACK, VK_RETURN, VK_SHIFT, VK_TAB = 0x08, 0x0D, 0x10, 0x09

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    class _UNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _UNION)]

    def _key(vk=0, scan=0, flags=0):
        i = INPUT()
        i.type = INPUT_KEYBOARD
        i.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

    def _send(inputs):
        if not inputs:
            return
        arr = (INPUT * len(inputs))(*inputs)
        user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    class Sender:
        def __init__(self):
            self.own_hwnd = None
            self.target = None

        def track(self):
            fg = user32.GetForegroundWindow()
            if fg and fg != self.own_hwnd and fg != getattr(self, "ignore", None):
                self.target = fg

        def _ensure_target(self):
            if self.own_hwnd and user32.GetForegroundWindow() == self.own_hwnd and self.target:
                user32.SetForegroundWindow(self.target)
                time.sleep(0.03)

        def text(self, s):
            self._ensure_target()
            ins = []
            data = s.encode("utf-16-le")
            for j in range(0, len(data), 2):
                cu = int.from_bytes(data[j:j + 2], "little")
                ins.append(_key(scan=cu, flags=KEYEVENTF_UNICODE))
                ins.append(_key(scan=cu, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
            _send(ins)

        def vk(self, code, times=1):
            self._ensure_target()
            ins = []
            for _ in range(times):
                ins += [_key(code), _key(code, flags=KEYEVENTF_KEYUP)]
            _send(ins)

        def backspace(self, n=1):
            if n > 0:
                self.vk(VK_BACK, n)

        def enter(self):
            self.vk(VK_RETURN)

        def tab(self):
            self.vk(VK_TAB)

    def make_noactivate(root):
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        root.update_idletasks()
        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        get = user32.GetWindowLongPtrW if hasattr(user32, "GetWindowLongPtrW") else user32.GetWindowLongW
        set_ = user32.SetWindowLongPtrW if hasattr(user32, "SetWindowLongPtrW") else user32.SetWindowLongW
        get.restype = ctypes.c_ssize_t
        get.argtypes = [wintypes.HWND, ctypes.c_int]
        set_.restype = ctypes.c_ssize_t
        set_.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        style = get(hwnd, GWL_EXSTYLE)
        set_(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW)
        return hwnd

    # ---------------------------------------------------------------- tray icon
    import threading

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                    ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
                    ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD),
                    ("dwStateMask", wintypes.DWORD), ("szInfo", wintypes.WCHAR * 256),
                    ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
                    ("dwInfoFlags", wintypes.DWORD), ("guidItem", GUID),
                    ("hBalloonIcon", wintypes.HICON)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                    ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                    ("time", wintypes.DWORD), ("pt", POINT)]

    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.GetParent.argtypes = [wintypes.HWND]
    user32.GetParent.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    user32.LoadIconW.restype = wintypes.HICON
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                       wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, wintypes.HWND, wintypes.LPVOID]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    LowLevelMouseProc = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

    class MSLLHOOKSTRUCT(ctypes.Structure):
        _fields_ = [("pt", POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, LowLevelMouseProc, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]

    WH_MOUSE_LL = 14
    WM_MBUTTONDOWN, WM_MBUTTONUP = 0x0207, 0x0208
    LLMHF_INJECTED = 0x1
    DOUBLE_CLICK_S = 0.4

    WM_APP_TRAY = 0x8000 + 1
    WM_APP_QUIT = 0x8000 + 2
    WM_HOTKEY = 0x0312
    WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
    NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
    NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 0x10

    class Tray(threading.Thread):
        """Notification-area (system tray) icon running its own message loop.
        Events go to `post(cmd)`; the menu is built from `menu_items()`."""

        def __init__(self, icon_path, post, menu_items):
            super().__init__(daemon=True)
            self.icon_path = icon_path
            self.post = post
            self.menu_items = menu_items
            self.mclick_mode = "single"     # "single" | "double" | "off"
            self._last_mdown = 0.0
            self._swallow_up = False
            self._events_logged = 0
            self.hwnd = None
            self.ready = threading.Event()

        def run(self):
            try:
                self._run()
            except Exception:
                import traceback
                log("ERROR in tray thread: " + traceback.format_exc())
                self.ready.set()

        def _run(self):
            self._proc = WNDPROC(self._wndproc)
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = "SwipeKeyTrayWnd"
            user32.RegisterClassW(ctypes.byref(wc))
            self.hwnd = user32.CreateWindowExW(0, "SwipeKeyTrayWnd", "SwipeKey", 0,
                                               0, 0, 0, 0, None, None, hinst, None)
            self.msg_created = user32.RegisterWindowMessageW("TaskbarCreated")
            self.hicon = user32.LoadImageW(None, self.icon_path, 1, 0, 0, 0x10 | 0x40) \
                if os.path.exists(self.icon_path) else None
            if not self.hicon:
                self.hicon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
            self._add()
            # Ctrl+Alt+K  (MOD_ALT=1, MOD_CONTROL=2, MOD_NOREPEAT=0x4000)
            self.hotkey_ok = bool(user32.RegisterHotKey(self.hwnd, 1, 0x1 | 0x2 | 0x4000, ord("K")))
            # middle mouse button (scroll-wheel click) -> show/hide keyboard
            self._mproc = LowLevelMouseProc(self._mouse_hook)
            self.mhook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mproc,
                                                  kernel32.GetModuleHandleW(None), 0)
            if not self.mhook:
                err = ctypes.get_last_error()
                self.mhook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mproc, None, 0)
                log(f"mouse hook retry without module handle (first error {err}) -> {bool(self.mhook)}")
            log(f"tray icon added; hotkey Ctrl+Alt+K ok={self.hotkey_ok}; "
                f"scroll-wheel hook ok={bool(self.mhook)} (error {ctypes.get_last_error()})")
            self.ready.set()
            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))

        def _nid(self):
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            return nid

        def _add(self):
            nid = self._nid()
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_APP_TRAY
            nid.hIcon = self.hicon
            nid.szTip = f"SwipeKey {VERSION} - scroll-wheel click or Ctrl+Alt+K"
            shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

        def balloon(self, title, text):
            if not self.hwnd:
                return
            nid = self._nid()
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = title[:63]
            nid.szInfo = text[:255]
            nid.dwInfoFlags = 0x4  # NIIF_USER (use our icon)
            shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

        def stop(self):
            if self.hwnd:
                user32.PostMessageW(self.hwnd, WM_APP_QUIT, 0, 0)

        def _menu(self):
            items = self.menu_items()
            menu = user32.CreatePopupMenu()
            for i, it in enumerate(items, start=1):
                if it is None:
                    user32.AppendMenuW(menu, 0x800, 0, None)          # separator
                else:
                    label, _cmd, checked = it
                    user32.AppendMenuW(menu, 0x8 if checked else 0, i, label)
            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self.hwnd)   # required so the menu closes properly
            cmd = user32.TrackPopupMenu(menu, 0x0100 | 0x0020, pt.x, pt.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, 0, 0, 0)
            user32.DestroyMenu(menu)
            if cmd and items[cmd - 1]:
                self.post(items[cmd - 1][1])

        def _mouse_hook(self, code, wp, lp):
            # Keep this fast: it runs for every mouse event on the system.
            if code == 0 and (wp == WM_MBUTTONDOWN or wp == WM_MBUTTONUP) \
                    and self.mclick_mode != "off":
                if self._events_logged < 6:
                    self._events_logged += 1
                    log(f"middle button {'down' if wp == WM_MBUTTONDOWN else 'up'} (mode={self.mclick_mode})")
                if True:
                    if wp == WM_MBUTTONDOWN:
                        if self.mclick_mode == "single":
                            self._swallow_up = True
                            self.post("toggle")
                            return 1                  # eat the click
                        now = time.time()             # "double" mode
                        if now - self._last_mdown < DOUBLE_CLICK_S:
                            self._last_mdown = 0.0
                            self._swallow_up = True
                            self.post("toggle")
                            return 1
                        self._last_mdown = now        # first click passes through
                    elif self._swallow_up:
                        self._swallow_up = False
                        return 1
            return user32.CallNextHookEx(None, code, wp, lp)

        def _wndproc(self, hwnd, msg, wp, lp):
            if msg == WM_APP_TRAY:
                ev = lp & 0xFFFF
                if ev == WM_LBUTTONUP:
                    self.post("toggle")
                elif ev == WM_RBUTTONUP:
                    self._menu()
                return 0
            if msg == WM_HOTKEY:
                self.post("toggle")
                return 0
            if msg == getattr(self, "msg_created", -1):    # Explorer restarted
                self._add()
                return 0
            if msg == WM_APP_QUIT:
                if getattr(self, "mhook", None):
                    user32.UnhookWindowsHookEx(self.mhook)
                nid = self._nid()
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                user32.DestroyWindow(hwnd)
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

    # ---------------------------------------------------------- start with Windows
    import winreg
    RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def launch_command():
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}" --tray'
        exe = sys.executable
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(w):
            exe = w
        return f'"{exe}" "{os.path.abspath(__file__)}" --tray'

    def autostart_enabled():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, APP)
                return True
        except OSError:
            return False

    def set_autostart(on):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if on:
                    winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, launch_command())
                else:
                    try:
                        winreg.DeleteValue(k, APP)
                    except OSError:
                        pass
        except OSError:
            pass

else:  # Non-Windows: print instead of typing (for testing the UI)
    Tray = None

    def autostart_enabled():
        return False

    def set_autostart(on):
        print("autostart", on)

    class Sender:
        own_hwnd = None

        def track(self):
            pass

        def text(self, s):
            print(f"type {s!r}")

        def backspace(self, n=1):
            print(f"backspace x{n}")

        def enter(self):
            print("enter")

        def tab(self):
            print("tab")

    def make_noactivate(root):
        return None


# --------------------------------------------------------------------------
# Colours
# --------------------------------------------------------------------------
def hex2rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def rgb2hex(r, g, b):
    return "#%02x%02x%02x" % (max(0, min(255, int(r))), max(0, min(255, int(g))),
                              max(0, min(255, int(b))))


def blend(a, b, t):
    """Mix colour a towards colour b by t (0..1)."""
    ra, ga, ba = hex2rgb(a) if isinstance(a, str) else a
    rb, gb, bb = hex2rgb(b) if isinstance(b, str) else b
    return rgb2hex(ra + (rb - ra) * t, ga + (gb - ga) * t, ba + (bb - ba) * t)


def hsv(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return (r * 255, g * 255, b * 255)


THEME = {
    "bg_top": "#161630", "bg_bot": "#0b0b18",
    "key": "#262846", "key_hi": "#33365c", "key_dark": "#1b1c33", "key_dark_hi": "#25274a",
    "key_down": "#3d4178",
    "text": "#f4f5ff", "sub": "#8f93c4",
    "accent1": "#ff4fa3", "accent2": "#8b5cff", "accent3": "#22d3ee",
    "pill": "#2a2c52",
}
TRANSP = "#010203"   # colour made fully transparent on Windows (rounded corners)


# Swipe-trail styles: f(pos 0..1 along trail, time) -> rgb
def _aurora(p, t):
    return hsv(t * 0.35 + p * 0.9, 0.85, 1.0)


def _neon(p, t):
    return hsv(0.83 + 0.12 * math.sin(t * 3 + p * 6), 0.8, 1.0)


def _fire(p, t):
    return hsv(0.0 + 0.13 * p + 0.02 * math.sin(t * 8 + p * 20), 0.95, 1.0)


def _ice(p, t):
    return hsv(0.5 + 0.13 * p + 0.03 * math.sin(t * 4), 0.75, 1.0)


def _gold(p, t):
    return hsv(0.11 + 0.03 * math.sin(t * 5 + p * 10), 0.65 + 0.3 * p, 1.0)


TRAILS = [("Rainbow", _aurora), ("Neon", _neon), ("Fire", _fire), ("Ice", _ice), ("Gold", _gold)]


# --------------------------------------------------------------------------
# Layouts
# --------------------------------------------------------------------------
LAYOUTS = {
    "abc": [
        [(c, 1) for c in "qwertyuiop"],
        [("pad", .5)] + [(c, 1) for c in "asdfghjkl"] + [("pad", .5)],
        [("shift", 1.5)] + [(c, 1) for c in "zxcvbnm"] + [("back", 1.5)],
        [("?123", 1.5), (",", 1), ("lang", 1), ("space", 4), (".", 1), ("enter", 1.5)],
    ],
    "sym": [
        [(c, 1) for c in "1234567890"],
        [(c, 1) for c in "@#₹_&-+()/"],
        [("=\\<", 1.5)] + [(c, 1) for c in "*\"':;!?"] + [("back", 1.5)],
        [("ABC", 1.5), (",", 1), ("lang", 1), ("space", 4), (".", 1), ("enter", 1.5)],
    ],
    "sym2": [
        [(c, 1) for c in "~`|•√π÷×¶∆"],
        [(c, 1) for c in "$€£¥^°={}%"],
        [("?123", 1.5)] + [(c, 1) for c in "\\©®™[]<"] + [("back", 1.5)],
        [("ABC", 1.5), (">", 1), ("tab", 1), ("space", 4), ("…", 1), ("enter", 1.5)],
    ],
}
LABELS = {"shift": "⇧", "back": "⌫", "enter": "↵", "tab": "⇥", "lang": "🌐"}
SPECIAL = {"shift", "back", "enter", "?123", "ABC", "=\\<", "tab", "lang"}
SYMBOL_FONT = "Segoe UI Symbol"
CONTRACT_FIX = {"i": "I", "i'm": "I'm", "i've": "I've", "i'll": "I'll", "i'd": "I'd"}
SENTENCE_END = ".!?"


# --------------------------------------------------------------------------
# Single instance: a second launch (e.g. the pinned taskbar button) just
# tells the running keyboard to show/hide.
# --------------------------------------------------------------------------
INSTANCE_PORT = 53719


def become_primary():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if IS_WIN and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", INSTANCE_PORT))
        s.listen(4)
        return s
    except OSError:
        s.close()
        return None


def send_to_primary(cmd):
    try:
        with socket.create_connection(("127.0.0.1", INSTANCE_PORT), timeout=1.5) as c:
            c.sendall(cmd.encode())
        return True
    except OSError:
        return False


class SwipeKeyboard:
    def __init__(self, server=None, start_hidden=False):
        if IS_WIN:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                try:
                    ctypes.windll.user32.SetProcessDPIAware()
                except Exception:
                    pass

        self.settings = load_settings()
        self.root = tk.Tk()
        self.root.report_callback_exception = lambda *e: _excepthook(*e)
        self.root.title(APP)
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.panel_bg = TRANSP if IS_WIN else THEME["bg_bot"]
        if IS_WIN:
            try:
                self.root.attributes("-transparentcolor", TRANSP)
            except tk.TclError:
                self.panel_bg = THEME["bg_bot"]
        self.root.configure(bg=self.panel_bg)
        self.dpi = self.root.winfo_fpixels("1i") / 96.0
        self.size = float(self.settings.get("size", 1.0))
        self.trail_style = int(self.settings.get("trail", 0)) % len(TRAILS)

        self.canvas = tk.Canvas(self.root, bg=self.panel_bg, highlightthickness=0, bd=0,
                                cursor="arrow", takefocus=0)
        self.canvas.pack(fill="both", expand=True)

        # Dictionaries
        self.dec = SwipeDecoder(letter_centers())
        load_words(self.dec, resource("words.txt"), src="en")
        load_words(self.dec, resource("hinglish.txt"), src="hi")
        self.user_file = os.path.join(data_dir(), "user_words.txt")
        load_words(self.dec, self.user_file, default_z=5.3, src="user")
        self.dec.set_mode(self.settings.get("lang", "both"))

        self.send = Sender()

        # Typing state
        self.layer = "abc"
        self.shift = 1            # 0 off, 1 once, 2 caps lock
        self.last_shift_tap = 0
        self.buffer = ""
        self.last_commit = None
        self.commit_prefix = ""
        self.pending_space = False
        self.swipe_shift = 0
        self.suggestions = []
        self.sugg_kind = None
        self.minimized = False
        self.toast_job = None

        # Pointer state
        self.press_item = None
        self.swiping = False
        self.points = []
        self.drag_from = None
        self.repeat_job = None

        # Effects state
        self.fx_pts = []          # (x, y, t)
        self.particles = []
        self.key_glow = {}        # item index -> intensity
        self.anim_job = None
        self.head_key = None

        self.items = []
        self.build()

        c = self.canvas
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_motion)
        c.bind("<ButtonRelease-1>", self.on_release)

        self.root.update_idletasks()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        pos = self.settings.get("pos")
        if pos and 0 <= pos[0] < sw - 40 and 0 <= pos[1] < sh - 40:
            self.root.geometry(f"+{pos[0]}+{pos[1]}")
        else:
            self.root.geometry(f"+{(sw - self.W) // 2}+{sh - self.H - int(70 * self.dpi)}")
        self.send.own_hwnd = make_noactivate(self.root)
        self.poll_focus()

        # commands from the tray icon / hotkey / second launches
        self.cmdq = queue.Queue()
        self.hidden = False
        self.tray = None
        if server is not None:
            threading.Thread(target=self._serve, args=(server,), daemon=True).start()
        if Tray is not None:
            ico = resource("swipekey.ico")
            self.tray = Tray(ico, self.cmdq.put, self.menu_items)
            self.tray.mclick_mode = self.settings.get("mclick", "single")
            self.tray.start()
            self.tray.ready.wait(3)
            if IS_WIN and self.tray.hwnd:
                self.send.ignore = self.tray.hwnd
            if not self.settings.get("welcomed"):
                self.settings["welcomed"] = True
                save_settings(self.settings)
                self.root.after(1200, lambda: self.tray.balloon(
                    "SwipeKey is in your taskbar",
                    "Click your mouse's scroll wheel (or press Ctrl+Alt+K, or click the "
                    "tray icon) to show or hide it. Right-click the tray icon for options."))
            elif not self.settings.get("mclick_tip"):
                self.settings["mclick_tip"] = True
                save_settings(self.settings)
                self.root.after(1200, lambda: self.tray.balloon(
                    "New: scroll-wheel click",
                    "Click your mouse's scroll wheel anywhere to show or hide SwipeKey. "
                    "Change it from the tray icon's menu."))
        if start_hidden:
            self.hide()
        self.root.after(100, self.poll_cmds)

    # ------------------------------------------------------------- drawing
    @property
    def U(self):
        return int(round(46 * self.dpi * self.size))

    def round_rect(self, x0, y0, x1, y1, r, fill, **kw):
        r = min(r, (x1 - x0) / 2, (y1 - y0) / 2)
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
               x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.canvas.create_polygon(pts, smooth=True, fill=fill, outline="", **kw)

    def gradient_panel(self, W, H, r):
        """Rounded panel with a vertical gradient, drawn as horizontal lines."""
        c = self.canvas
        top, bot = THEME["bg_top"], THEME["bg_bot"]
        for y in range(H):
            if y < r:
                dy = r - y - 0.5
                inset = r - math.sqrt(max(0, r * r - dy * dy))
            elif y > H - r:
                dy = y - (H - r) + 0.5
                inset = r - math.sqrt(max(0, r * r - dy * dy))
            else:
                inset = 0
            c.create_line(inset, y, W - inset, y, fill=blend(top, bot, y / H))
        # thin glowing accent line at the top edge
        for x in range(int(r), int(W - r), 2):
            col = blend(THEME["accent1"], THEME["accent3"], x / W)
            c.create_line(x, 1, x + 2, 1, fill=blend(col, top, 0.35))

    def build(self):
        c = self.canvas
        c.delete("all")
        self.items = []
        self.key_glow = {}
        U = self.U
        if self.minimized:
            s = int(U * 1.3)
            self.W = self.H = s
            self.root.geometry(f"{s}x{s}")
            c.config(width=s, height=s)
            steps = 18
            for i in range(steps):   # gradient bubble
                t = i / steps
                inset = i * (s * 0.5 / steps) * 0.9
                c.create_oval(inset + 2, inset + 2, s - inset - 2, s - inset - 2,
                              fill=blend(THEME["accent2"], THEME["accent1"], t), outline="")
            c.create_text(s / 2, s / 2, text="⌨", fill="white", font=(SYMBOL_FONT, int(U * 0.45)))
            self.items.append({"kind": "bubble", "box": (0, 0, s, s)})
            return

        self.pad = pad = int(U * 0.18)
        bar_h = int(U * 1.0)
        self.kb_top = pad + bar_h
        self.W = int(10 * U + 2 * pad)
        self.H = int(self.kb_top + 4 * ROW_H * U + pad)
        self.root.geometry(f"{self.W}x{self.H}")
        c.config(width=self.W, height=self.H)
        self.gradient_panel(self.W, self.H, int(U * 0.45))

        # ---- top bar
        fs = int(U * 0.30)
        hb = (pad, pad, pad + U * 0.7, pad + bar_h - pad)
        c.create_text((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2, text="⋮⋮",
                      fill=THEME["sub"], font=(SYMBOL_FONT, int(U * 0.30)))
        self.items.append({"kind": "drag", "box": hb})

        btns = [("✦", "trail"), ("A-", "smaller"), ("A+", "bigger"), ("—", "minimize"), ("✕", "close")]
        bw = U * 0.62
        x = self.W - pad - bw * len(btns)
        right_start = x
        for label, act in btns:
            box = (x, pad, x + bw, pad + bar_h - pad)
            col = THEME["accent1"] if act == "trail" else THEME["sub"]
            tid = c.create_text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, text=label,
                                fill=col, font=(SYMBOL_FONT, int(fs * 0.85), "bold"))
            self.items.append({"kind": "btn", "act": act, "box": box, "tid": tid})
            x += bw

        sx0, sx1 = hb[2] + pad * 0.5, right_start - pad * 0.5
        slot = (sx1 - sx0) / 3
        self.sugg_slots = []
        for i in range(3):
            box = (sx0 + i * slot, pad * 0.9, sx0 + (i + 1) * slot, pad + bar_h - pad * 1.1)
            pill = self.round_rect(box[0] + 3, box[1], box[2] - 3, box[3], U * 0.3,
                                   THEME["bg_top"])
            tid = c.create_text((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, text="",
                                fill=THEME["text"], font=("Segoe UI", fs))
            self.items.append({"kind": "sugg", "idx": i, "box": box, "tid": tid})
            self.sugg_slots.append((pill, tid))

        # ---- keys
        gap = max(3, int(U * 0.09))
        kf = ("Segoe UI Semibold", int(U * 0.36))
        kf_small = ("Segoe UI", int(U * 0.25), "bold")
        for r, row in enumerate(LAYOUTS[self.layer]):
            x = 0.0
            for name, w in row:
                if name == "pad":
                    x += w
                    continue
                x0 = pad + x * U + gap / 2
                y0 = self.kb_top + r * ROW_H * U + gap / 2
                x1 = pad + (x + w) * U - gap / 2
                y1 = self.kb_top + (r + 1) * ROW_H * U - gap / 2
                it = {"kind": "key", "name": name, "box": (x0, y0, x1, y1)}
                self.items.append(it)
                self.draw_key(it)
                x += w
        self.show_suggestions()

    def key_colors(self, name):
        if name == "enter":
            return THEME["accent2"], blend(THEME["accent2"], "#ffffff", 0.25)
        if name == "shift" and self.shift == 2:
            return THEME["accent1"], blend(THEME["accent1"], "#ffffff", 0.25)
        if name == "shift" and self.shift == 1:
            return THEME["key_down"], blend(THEME["key_down"], "#ffffff", 0.15)
        if name in SPECIAL:
            return THEME["key_dark"], THEME["key_dark_hi"]
        return THEME["key"], THEME["key_hi"]

    def draw_key(self, it):
        c = self.canvas
        U = self.U
        x0, y0, x1, y1 = it["box"]
        name = it["name"]
        base, hi = self.key_colors(name)
        it["col"] = base
        rad = U * 0.2
        it["shadow"] = self.round_rect(x0, y0 + 2, x1, y1 + 2, rad, "#07070f")
        it["hl"] = self.round_rect(x0, y0, x1, y1, rad, hi)          # top highlight rim
        it["rid"] = self.round_rect(x0, y0 + 1.5, x1, y1, rad, base)
        label = LABELS.get(name, name)
        font = ("Segoe UI Semibold", int(U * 0.36))
        col = THEME["text"]
        if len(name) == 1 and name.isalpha() and self.layer == "abc":
            label = name.upper() if self.shift else name
        if name in ("?123", "ABC", "=\\<"):
            font = ("Segoe UI", int(U * 0.25), "bold")
        if name in LABELS:
            font = (SYMBOL_FONT, int(U * 0.34))
        if name == "lang":
            label = LANG_SHORT[self.dec.mode]
            font = ("Segoe UI", int(U * 0.21), "bold")
            col = THEME["accent3"]
        if name == "space":
            label = LANG_NAMES[self.dec.mode]
            font = ("Segoe UI", int(U * 0.22))
            col = THEME["sub"]
        it["tid"] = c.create_text((x0 + x1) / 2, (y0 + y1) / 2 + 1, text=label, fill=col, font=font)

    def set_key_fill(self, it, fill):
        self.canvas.itemconfig(it["rid"], fill=fill)

    def hit(self, x, y):
        for it in self.items:
            x0, y0, x1, y1 = it["box"]
            if x0 <= x <= x1 and y0 <= y <= y1:
                return it
        if not self.minimized and y >= self.kb_top:
            best, bd = None, 1e9
            for it in self.items:
                if it["kind"] != "key":
                    continue
                x0, y0, x1, y1 = it["box"]
                d = math.hypot(max(x0 - x, 0, x - x1), max(y0 - y, 0, y - y1))
                if d < bd:
                    best, bd = it, d
            return best
        return None

    def to_units(self, x, y):
        return ((x - self.pad) / self.U, (y - self.kb_top) / self.U)

    # ------------------------------------------------------------- key pop-up
    def show_popup(self, it):
        self.canvas.delete("popup")
        name = it["name"]
        if name in SPECIAL or name == "space":
            return
        U = self.U
        x0, y0, x1, y1 = it["box"]
        cx = (x0 + x1) / 2
        w, h = U * 1.05, U * 1.2
        by1 = y0 - U * 0.08
        by0 = max(2, by1 - h)
        bx0 = min(max(2, cx - w / 2), self.W - w - 2)
        self.round_rect(bx0, by0 + 3, bx0 + w, by1 + 3, U * 0.25, "#05050c", tags="popup")
        self.round_rect(bx0, by0, bx0 + w, by1, U * 0.25, THEME["key_down"], tags="popup")
        label = name.upper() if (self.shift and len(name) == 1 and name.isalpha()) else name
        self.canvas.create_text(bx0 + w / 2, (by0 + by1) / 2, text=label, fill="white",
                                font=("Segoe UI Semibold", int(U * 0.55)), tags="popup")

    def hide_popup(self):
        self.canvas.delete("popup")

    # ------------------------------------------------------------- swipe effects
    def fx_add(self, x, y):
        now = time.time()
        self.fx_pts.append((x, y, now))
        # sparks from the head
        _, fn = TRAILS[self.trail_style]
        for _ in range(2):
            ang = random.uniform(0, 2 * math.pi)
            sp = random.uniform(0.3, 1.6) * self.U * 0.04
            self.particles.append({
                "x": x, "y": y, "vx": math.cos(ang) * sp, "vy": math.sin(ang) * sp - 0.3,
                "life": 0.0, "max": random.uniform(0.35, 0.7),
                "col": fn(random.random(), now), "r": random.uniform(1.5, 3.2) * self.dpi})
        # light up the key under the head
        it = self.hit(x, y)
        if it and it["kind"] == "key" and len(it["name"]) == 1:
            self.key_glow[id(it)] = (it, 1.0)
        self.start_anim()

    def start_anim(self):
        if not self.anim_job:
            self.last_tick = time.time()
            self.anim_job = self.root.after(16, self.tick)

    def tick(self):
        self.anim_job = None
        now = time.time()
        dt = now - self.last_tick
        self.last_tick = now
        c = self.canvas
        c.delete("fx")
        U = self.U
        _, fn = TRAILS[self.trail_style]
        bg = THEME["bg_bot"]

        # fade old trail points
        life = 0.55 if self.swiping else 0.25
        self.fx_pts = [p for p in self.fx_pts if now - p[2] < life]
        pts = self.fx_pts
        n = len(pts)
        if n >= 2:
            maxw = U * 0.14
            # glow pass then core pass
            for glow in (True, False):
                for i in range(1, n):
                    (xa, ya, ta), (xb, yb, tb) = pts[i - 1], pts[i]
                    age = (now - tb) / life
                    pos = i / (n - 1)
                    w = maxw * (0.25 + 0.75 * pos) * (1 - age * 0.8)
                    col = fn(pos, now)
                    if glow:
                        c.create_line(xa, ya, xb, yb, width=w * 2.6, capstyle="round",
                                      fill=blend(col, bg, 0.72 + 0.25 * age), tags="fx")
                    else:
                        c.create_line(xa, ya, xb, yb, width=max(1, w), capstyle="round",
                                      fill=blend(col, bg, 0.6 * age), tags="fx")
            # bright white core near the head
            k = max(1, n - 6)
            for i in range(k, n):
                (xa, ya, _), (xb, yb, _) = pts[i - 1], pts[i]
                c.create_line(xa, ya, xb, yb, width=max(1, maxw * 0.3), capstyle="round",
                              fill="#ffffff", tags="fx")
        if self.swiping and pts:
            hx, hy, _ = pts[-1]
            col = fn(1.0, now)
            pulse = 1 + 0.15 * math.sin(now * 14)
            for rr, t in ((0.36, 0.62), (0.26, 0.3), (0.13, 0.0)):
                r = U * rr * pulse
                c.create_oval(hx - r, hy - r, hx + r, hy + r, outline="",
                              fill=blend(col, bg, t) if t else "#ffffff", tags="fx")

        # particles
        alive = []
        for p in self.particles:
            p["life"] += dt
            if p["life"] >= p["max"]:
                continue
            p["x"] += p["vx"] * 60 * dt
            p["y"] += p["vy"] * 60 * dt
            p["vy"] += 0.05
            f = p["life"] / p["max"]
            r = p["r"] * (1 - f)
            c.create_oval(p["x"] - r, p["y"] - r, p["x"] + r, p["y"] + r, outline="",
                          fill=blend(p["col"], bg, f), tags="fx")
            alive.append(p)
        self.particles = alive[-160:]

        # key glow decay
        accent = blend(rgb2hex(*fn(0.5, now)), "#ffffff", 0.35)
        for k, (it, g) in list(self.key_glow.items()):
            g -= dt * 3.2
            if g <= 0:
                self.set_key_fill(it, it["col"])
                del self.key_glow[k]
            else:
                self.key_glow[k] = (it, g)
                self.set_key_fill(it, blend(it["col"], accent, 0.38 * g))

        c.tag_raise("fx")
        if self.fx_pts or self.particles or self.key_glow:
            self.anim_job = self.root.after(16, self.tick)

    # ------------------------------------------------------------- toast
    def toast(self, msg):
        if self.minimized or not hasattr(self, "sugg_slots"):
            return
        pill, tid = self.sugg_slots[1]
        self.canvas.itemconfig(pill, fill=THEME["pill"])
        self.canvas.itemconfig(tid, text=msg, fill=THEME["accent3"],
                               font=("Segoe UI", int(self.U * 0.26), "bold"))
        for i in (0, 2):
            p, t = self.sugg_slots[i]
            self.canvas.itemconfig(t, text="")
            self.canvas.itemconfig(p, fill=THEME["bg_top"])
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(1300, self._end_toast)

    def _end_toast(self):
        self.toast_job = None
        self.show_suggestions()

    # ------------------------------------------------------------- focus
    def _serve(self, server):
        while True:
            try:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(1)
                    data = conn.recv(64).decode(errors="ignore").strip()
                if data:
                    self.cmdq.put(data)
            except OSError:
                return

    def poll_cmds(self):
        try:
            while True:
                cmd = self.cmdq.get_nowait()
                self.handle_cmd(cmd)
        except queue.Empty:
            pass
        except tk.TclError:
            return
        self.root.after(100, self.poll_cmds)

    def handle_cmd(self, cmd):
        log(f"command: {cmd}")
        if cmd == "toggle":
            if self.hidden or self.minimized:
                self.show()
            else:
                self.hide()
        elif cmd == "show":
            self.show()
        elif cmd == "hide":
            self.hide()
        elif cmd == "lang":
            self.show()
            self.tap("lang")
        elif cmd == "trail":
            self.show()
            self.button("trail")
        elif cmd.startswith("mclick_"):
            mode = cmd.split("_", 1)[1]
            self.settings["mclick"] = mode
            save_settings(self.settings)
            if self.tray:
                self.tray.mclick_mode = mode
        elif cmd == "autostart":
            set_autostart(not autostart_enabled())
        elif cmd == "quit":
            self.quit()

    def menu_items(self):
        # called from the tray thread: only read simple state here
        shown = not self.hidden and not self.minimized
        mode = self.settings.get("mclick", "single")
        return [
            (("Hide keyboard" if shown else "Show keyboard") + "\tCtrl+Alt+K", "toggle", False),
            None,
            ("Language: " + LANG_NAMES[self.dec.mode], "lang", False),
            ("Trail style: " + TRAILS[self.trail_style][0], "trail", False),
            None,
            ("Scroll-wheel click: Single click", "mclick_single", mode == "single"),
            ("Scroll-wheel click: Double click (keeps browser middle-click)", "mclick_double", mode == "double"),
            ("Scroll-wheel click: Off", "mclick_off", mode == "off"),
            None,
            ("Start with Windows", "autostart", autostart_enabled()),
            None,
            ("Quit SwipeKey", "quit", False),
        ]

    def hide(self):
        self.hidden = True
        self.root.withdraw()

    def show(self):
        if self.minimized:
            self.set_minimized(False)
        if self.hidden:
            self.hidden = False
            self.root.deiconify()
            make_noactivate(self.root)
        self.root.attributes("-topmost", True)
        self.root.lift()

    def quit(self):
        if self.tray:
            self.tray.stop()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def poll_focus(self):
        try:
            self.send.track()
        finally:
            self.root.after(250, self.poll_focus)

    # ------------------------------------------------------------- events
    def on_press(self, e):
        it = self.hit(e.x, e.y)
        self.press_item = it
        self.swiping = False
        self.points = []
        if not it:
            return
        k = it["kind"]
        if k in ("drag", "bubble"):
            self.drag_from = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y())
            self.drag_moved = False
            return
        if k == "key":
            self.set_key_fill(it, THEME["key_down"])
            self.show_popup(it)
            if it["name"] == "back":
                self.do_backspace()
                self.repeat_job = self.root.after(450, self.repeat_back)
            elif self.layer == "abc" and len(it["name"]) == 1 and it["name"].isalpha():
                self.points = [self.to_units(e.x, e.y)]
                self.raw_start = (e.x, e.y)

    def on_motion(self, e):
        if self.drag_from:
            x0r, y0r, wx, wy = self.drag_from
            dx, dy = e.x_root - x0r, e.y_root - y0r
            if abs(dx) + abs(dy) > 4:
                self.drag_moved = True
            self.root.geometry(f"+{wx + dx}+{wy + dy}")
            return
        if not self.points:
            return
        p = self.to_units(e.x, e.y)
        self.points.append(p)
        if not self.swiping and math.dist(p, self.points[0]) > 0.5:
            self.swiping = True
            self.hide_popup()
            it = self.press_item
            if it and it["kind"] == "key":
                self.set_key_fill(it, it["col"])
            self.fx_pts = []
            self.fx_add(*self.raw_start)
        if self.swiping:
            self.fx_add(e.x, e.y)

    def on_release(self, e):
        if self.repeat_job:
            self.root.after_cancel(self.repeat_job)
            self.repeat_job = None
        self.hide_popup()
        if self.drag_from:
            moved = self.drag_moved
            self.drag_from = None
            if moved:
                self.settings["pos"] = [self.root.winfo_x(), self.root.winfo_y()]
                save_settings(self.settings)
            elif self.press_item and self.press_item["kind"] == "bubble":
                self.set_minimized(False)
            return
        it = self.press_item
        self.press_item = None
        if self.swiping:
            self.swiping = False
            self.start_anim()           # let the trail fade out
            pts, self.points = self.points, []
            words = self.dec.decode(pts, k=4)
            if words:
                self.commit_swipe(words)
            return
        self.points = []
        if not it:
            return
        if it["kind"] == "key":
            self.set_key_fill(it, it["col"])
            if it["name"] != "back":
                self.tap(it["name"])
        elif it["kind"] == "btn":
            self.button(it["act"])
        elif it["kind"] == "sugg":
            self.pick_suggestion(it["idx"])

    def repeat_back(self):
        self.do_backspace()
        self.repeat_job = self.root.after(60, self.repeat_back)

    # ------------------------------------------------------------- actions
    def cased(self, word, shift=None):
        shift = self.shift if shift is None else shift
        if shift == 2:
            return word.upper()
        if word in CONTRACT_FIX:
            return CONTRACT_FIX[word]
        if shift == 1:
            return word[:1].upper() + word[1:]
        return word

    def after_char(self, ch):
        if self.shift == 2:
            return
        if ch in SENTENCE_END:
            self.set_shift(1)
        elif self.shift == 1:
            self.set_shift(0)

    def set_shift(self, v):
        if v != self.shift:
            self.shift = v
            self.build()

    def tap(self, name):
        if name == "shift":
            now = time.time()
            if self.shift == 1 and now - self.last_shift_tap < 0.4:
                self.set_shift(2)
            else:
                self.set_shift(0 if self.shift else 1)
            self.last_shift_tap = now
            return
        if name == "lang":
            i = LANG_MODES.index(self.dec.mode)
            mode = LANG_MODES[(i + 1) % len(LANG_MODES)]
            self.dec.set_mode(mode)
            self.settings["lang"] = mode
            save_settings(self.settings)
            self.build()
            self.toast(LANG_NAMES[mode])
            return
        if name in ("?123", "ABC", "=\\<"):
            self.layer = {"?123": "sym", "ABC": "abc", "=\\<": "sym2"}[name]
            self.build()
            return
        if name == "enter":
            self.end_word()
            self.send.enter()
            self.clear_commit()
            if self.shift != 2:
                self.set_shift(1)
            return
        if name == "tab":
            self.end_word()
            self.send.tab()
            self.clear_commit()
            return
        if name == "space":
            self.end_word()
            if self.pending_space:
                self.pending_space = False
            else:
                self.send.text(" ")
            self.clear_commit()
            return

        ch = name
        if len(ch) == 1 and ch.isalpha() and self.layer == "abc":
            ch = ch.upper() if self.shift else ch
            self.clear_commit(keep_space=True)
            self.pending_space = False
            self.buffer += ch
            self.send.text(ch)
            self.after_char(ch)
            self.update_completions()
            return

        if ch in ",.!?;:" and self.pending_space:
            self.send.backspace(1)
            self.send.text(ch + " ")
            self.end_word()
            self.clear_commit(keep_space=True)
            self.pending_space = True
        else:
            self.end_word()
            self.send.text(ch)
            self.clear_commit()
        self.after_char(ch)

    def do_backspace(self):
        if self.last_commit:
            self.send.backspace(len(self.last_commit))
            self.clear_commit()
            self.set_suggestions([], None)
            return
        self.pending_space = False
        self.send.backspace(1)
        if self.buffer:
            self.buffer = self.buffer[:-1]
            self.update_completions()

    def end_word(self):
        if self.buffer:
            self.learn(self.buffer)
        self.buffer = ""
        self.set_suggestions([], None)

    def clear_commit(self, keep_space=False):
        self.last_commit = None
        self.commit_prefix = ""
        if not keep_space:
            self.pending_space = False

    def commit_swipe(self, words):
        prefix = ""
        if self.buffer:
            self.learn(self.buffer)
            prefix = " "
        self.buffer = ""
        self.swipe_shift = self.shift
        word = self.cased(words[0])
        text = prefix + word + " "
        self.send.text(text)
        self.last_commit = text
        self.commit_prefix = prefix
        self.pending_space = True
        self.set_suggestions(words, "swipe")
        self.after_char(word[-1])

    def pick_suggestion(self, idx):
        slots = getattr(self, "slot_words", [None, None, None])
        w = slots[idx] if idx < len(slots) else None
        if not w:
            return
        if self.sugg_kind == "swipe" and self.last_commit:
            self.send.backspace(len(self.last_commit))
            word = self.cased(w, self.swipe_shift)
            text = self.commit_prefix + word + " "
            self.send.text(text)
            self.last_commit = text
            self.pending_space = True
            self.dec.freq[w] = self.dec.freq.get(w, 4) + 0.05   # small preference bump
            self.dec.eff[w] = self.dec._eff(w)
            self.show_suggestions(active=w)
        elif self.sugg_kind == "complete" and self.buffer:
            self.send.backspace(len(self.buffer))
            typed = self.buffer
            word = w
            if typed[:1].isupper():
                word = word[:1].upper() + word[1:]
            if typed.isupper() and len(typed) > 1:
                word = word.upper()
            self.send.text(word + " ")
            self.learn(w)
            self.buffer = ""
            self.last_commit = word + " "
            self.commit_prefix = ""
            self.pending_space = True
            self.set_suggestions([], None)
            if self.shift == 1:
                self.set_shift(0)

    def update_completions(self):
        if not self.buffer:
            self.set_suggestions([], None)
            return
        typed = self.buffer.lower()
        comps = [w for w in self.dec.complete(typed, k=3) if w != typed]
        self.set_suggestions([typed] + comps[:2], "complete")

    def set_suggestions(self, words, kind):
        self.suggestions = list(words[:3])
        self.sugg_kind = kind
        if not self.toast_job:
            self.show_suggestions()

    def show_suggestions(self, active=None):
        if self.minimized or not hasattr(self, "sugg_slots"):
            return
        words = self.suggestions
        if active is None and words:
            active = words[0] if self.sugg_kind == "swipe" else None
        # put the main suggestion in the middle slot, like Android
        order = [None, None, None]
        if words:
            if self.sugg_kind == "swipe":
                main = active
                rest = [w for w in words if w != main]
                order = [rest[0] if len(rest) > 0 else None, main, rest[1] if len(rest) > 1 else None]
            else:
                order = [words[1] if len(words) > 1 else None, words[0],
                         words[2] if len(words) > 2 else None]
        self.slot_words = order
        for i, (pill, tid) in enumerate(self.sugg_slots):
            w = order[i]
            is_main = (i == 1 and w)
            disp = ""
            if w:
                disp = self.cased(w, self.swipe_shift) if self.sugg_kind == "swipe" else w
                if self.sugg_kind == "complete" and i == 1:
                    disp = f"“{self.buffer}”"
            self.canvas.itemconfig(pill, fill=THEME["pill"] if is_main else THEME["bg_top"])
            self.canvas.itemconfig(
                tid, text=disp, fill="#ffffff" if is_main else THEME["text"],
                font=("Segoe UI", int(self.U * 0.29), "bold" if is_main else "normal"))

    def learn(self, word):
        w = word.lower()
        if len(w) < 2 or not w.isalpha():
            return
        if w in self.dec.freq and self.dec.eff.get(w) is not None:
            return
        self.dec.add(w, 5.3, "user")
        try:
            with open(self.user_file, "a", encoding="utf-8") as f:
                f.write(w + "\n")
        except OSError:
            pass
        self.toast(f"+ {w} learned")

    def button(self, act):
        if act == "close":
            if self.tray:
                self.hide()          # stays in the taskbar tray; Quit from its menu
                if not self.settings.get("close_tip"):
                    self.settings["close_tip"] = True
                    save_settings(self.settings)
                    self.tray.balloon("Still here!", "SwipeKey is hidden in the tray. "
                                      "Click its icon or press Ctrl+Alt+K to bring it back.")
            else:
                self.quit()
        elif act == "minimize":
            self.set_minimized(True)
        elif act in ("smaller", "bigger"):
            self.size = max(0.6, min(1.8, self.size + (0.1 if act == "bigger" else -0.1)))
            self.settings["size"] = self.size
            save_settings(self.settings)
            self.build()
        elif act == "trail":
            self.trail_style = (self.trail_style + 1) % len(TRAILS)
            self.settings["trail"] = self.trail_style
            save_settings(self.settings)
            self.demo_trail()
            self.toast(f"Trail: {TRAILS[self.trail_style][0]}")

    def demo_trail(self):
        """Quick animated preview swipe of the new trail style."""
        c = letter_centers()
        word = "swipe"
        pts = [(self.pad + c[ch][0] * self.U, self.kb_top + c[ch][1] * self.U) for ch in word]
        seq = []
        for a, b in zip(pts, pts[1:]):
            for i in range(6):
                t = i / 6
                seq.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        seq.append(pts[-1])
        self.fx_pts = []

        def step(i=0):
            if i < len(seq):
                self.swiping = True
                self.fx_add(*seq[i])
                self.root.after(14, step, i + 1)
            else:
                self.swiping = False
                self.start_anim()
        step()

    def set_minimized(self, v):
        x, y = self.root.winfo_x(), self.root.winfo_y()
        oldW, oldH = self.W, self.H
        self.minimized = v
        self.build()
        if v:
            self.root.geometry(f"+{x + oldW - self.W}+{y + oldH - self.H}")
        else:
            self.root.geometry(f"+{max(0, x - self.W + oldW)}+{max(0, y - self.H + oldH)}")

    def run(self):
        self.root.mainloop()


def main():
    args = sys.argv[1:]
    tray_start = "--tray" in args
    server = become_primary()
    log(f"start v{VERSION} args={args} primary={server is not None} python={sys.executable}")
    if server is None:
        # already running: launched from the taskbar/Start menu -> toggle it
        if not tray_start:
            send_to_primary("toggle")
        return
    SwipeKeyboard(server=server, start_hidden=tray_start).run()


if __name__ == "__main__":
    main()
