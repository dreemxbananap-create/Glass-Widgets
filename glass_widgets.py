# -*- coding: utf-8 -*-
"""
Glass Widgets — стеклянные виджеты для рабочего стола Windows 11.
https://github.com/YOUR_NAME/GlassWidgets   (лицензия MIT)
"""
from functools import lru_cache
import re, sys, os, json, time, hashlib, bisect, urllib.request, urllib.parse, urllib.error, math, uuid, calendar, platform, ctypes, datetime, tempfile, threading, asyncio
from collections import deque

import psutil
from PySide6.QtCore import (QEvent, Qt, QTimer, QRectF, QRect, QPointF, QLockFile, QUrl,
                            QPropertyAnimation, QEasingCurve, QSize, QProcess, QPoint)
from PySide6.QtGui import (QPainter, QColor, QFont, QFontMetrics, QPen, QBrush, QLinearGradient,
                           QPainterPath, QIcon, QPixmap, QImage, QTransform, QDesktopServices,
                           QShortcut, QKeySequence, QImageReader, QPolygonF)
from PySide6.QtWidgets import (QApplication, QWidget, QMenu, QVBoxLayout, QHBoxLayout, QGridLayout,
                               QLabel, QPushButton, QListWidget, QListWidgetItem, QSpinBox, QComboBox,
                               QCheckBox, QSystemTrayIcon, QTabWidget, QSlider, QInputDialog,
                               QMessageBox, QSizeGrip)

APP_NAME = "GlassWidgets"
VERSION = "1.5.0"
GITHUB = "https://github.com/YOUR_NAME/GlassWidgets"
MIN_W, MIN_H = 100, 100
MAX_W, MAX_H = 500, 1000          # лимит размера виджета
IS_WIN = os.name == "nt"

# ───────────────────────── Windows API ─────────────────────────
if IS_WIN:
    from ctypes import wintypes
    import winreg
    user32 = ctypes.windll.user32
    dwmapi = ctypes.windll.dwmapi

    class ACCENT(ctypes.Structure):
        _fields_ = [("State", ctypes.c_int), ("Flags", ctypes.c_int),
                    ("Color", ctypes.c_uint), ("Anim", ctypes.c_int)]

    class WCA(ctypes.Structure):
        _fields_ = [("Attr", ctypes.c_int), ("Data", ctypes.c_void_p), ("Size", ctypes.c_size_t)]

    def set_accent(hwnd, state, color=0):
        """state: 0 — выкл, 3 — Blur, 4 — Acrylic. color = AABBGGRR"""
        try:
            a = ACCENT(state, 0, color, 0)
            d = WCA(19, ctypes.cast(ctypes.pointer(a), ctypes.c_void_p), ctypes.sizeof(a))
            user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(d))
        except Exception:
            pass

    def dwm_corners(hwnd, round_on):
        try:
            for attr, val in ((33, 2 if round_on else 1), (34, 0xFFFFFFFE)):
                v = ctypes.c_uint(val)
                dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr, ctypes.byref(v), 4)
        except Exception:
            pass

    def set_noactivate(hwnd):
        try:
            ex = user32.GetWindowLongW(wintypes.HWND(hwnd), -20)
            user32.SetWindowLongW(wintypes.HWND(hwnd), -20, ex | 0x08000000 | 0x00000080)
        except Exception:
            pass

    # --- Win+D («Показать рабочий стол») сворачивает все видимые окна верхнего уровня.
    # Чтобы виджеты не прятались, делаем их «принадлежащими» (owned) скрытому окну-владельцу:
    # оно никогда не показывается, поэтому Win+D его не сворачивает, а вместе с ним остаются на месте и виджеты.
    _u32 = ctypes.WinDLL("user32")
    _set_long_ptr = getattr(_u32, "SetWindowLongPtrW", None) or _u32.SetWindowLongW
    _set_long_ptr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
    _set_long_ptr.restype = ctypes.c_void_p
    _u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    _u32.CreateWindowExW.restype = wintypes.HWND
    _u32.IsWindow.argtypes = [wintypes.HWND]
    _u32.IsWindow.restype = wintypes.BOOL
    _u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _u32.SetWindowPos.restype = wintypes.BOOL
    _owner = {"h": None}

    def hidden_owner():
        h = _owner["h"]
        if h and _u32.IsWindow(h):
            return h
        try:   # WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, стиль WS_POPUP, не показываем никогда
            h = _u32.CreateWindowExW(0x00000080 | 0x08000000, "STATIC", "GlassWidgetsOwner",
                                     0x80000000, 0, 0, 0, 0, None, None, None, None)
        except Exception:
            h = None
        _owner["h"] = h
        return h

    def survive_show_desktop(hwnd):
        if int(hwnd) in _pinned:      # дочернему окну рабочего стола владелец не нужен (и вреден)
            return
        try:
            # без кнопок свернуть/развернуть и системного меню — такие окна Win+D не трогает
            st = user32.GetWindowLongW(wintypes.HWND(hwnd), -16)
            user32.SetWindowLongW(wintypes.HWND(hwnd), -16, st & ~(0x00020000 | 0x00010000 | 0x00080000))
            host = desktop_host()       # владелец — само окно рабочего стола: оболочка не считает такие окна обычными
            ok = False
            if host:
                _set_long_ptr(hwnd, -8, host)    # GWLP_HWNDPARENT
                ok = (_u32.GetWindow(hwnd, 4) or 0) == host      # GW_OWNER: убедиться, что Windows приняла владельца
            if not ok:
                owner = hidden_owner()           # запасной вариант: свой скрытый владелец
                if owner:
                    _set_long_ptr(hwnd, -8, owner)
            guard_add(hwnd)
        except Exception:
            pass

    # --- Усиленная защита от Win+D: помимо «owned»-окна следим за виджетами на уровне Win32.
    # 1) WinEvent-хук ловит сворачивание мгновенно; 2) сторож каждые ~100 мс возвращает скрытое/свёрнутое окно.
    _u32.IsIconic.argtypes = [wintypes.HWND]
    _u32.IsIconic.restype = wintypes.BOOL
    _u32.IsWindowVisible.argtypes = [wintypes.HWND]
    _u32.IsWindowVisible.restype = wintypes.BOOL
    _u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _u32.ShowWindow.restype = wintypes.BOOL
    _WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                       wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
    _u32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE, _WINEVENTPROC,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
    _u32.SetWinEventHook.restype = wintypes.HANDLE
    _u32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    _u32.GetWindow.restype = wintypes.HWND
    _u32.GetForegroundWindow.restype = wintypes.HWND
    _u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _guard = {"hwnds": set(), "on": True, "hook": None, "proc": None, "last": {}, "cloak": {}, "recreated": {},
              "handler": None, "log_n": 0, "fg_h": None, "fg_cls": "", "snap_n": 0, "snap_at": [], "lift_n": 0}

    def guard_add(hwnd):
        _guard["hwnds"].add(int(hwnd))

    def guard_remove(hwnd):
        _guard["hwnds"].discard(int(hwnd))

    def guard_enable(on):
        _guard["on"] = bool(on)

    def guard_set_handler(fn):
        _guard["handler"] = fn

    def is_cloaked(hwnd):
        """Оболочка может не сворачивать, а «прятать» окно (DWM cloak) — тогда IsWindowVisible всё равно True."""
        try:
            v = ctypes.c_uint(0)
            dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(v), 4)   # DWMWA_CLOAKED
            return v.value != 0
        except Exception:
            return False

    def _fg_class():
        try:
            buf = ctypes.create_unicode_buffer(64)
            _u32.GetClassNameW(_u32.GetForegroundWindow(), buf, 64)
            return buf.value
        except Exception:
            return "?"

    _u32.GetTopWindow.argtypes = [wintypes.HWND]
    _u32.GetTopWindow.restype = wintypes.HWND

    def _cloak_raw(hwnd):
        try:
            v = ctypes.c_uint(0)
            dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(v), 4)
            return v.value
        except Exception:
            return -1

    def _zorder():
        """HWND окон верхнего уровня сверху вниз (для диагностики)."""
        res, h, n = [], _u32.GetTopWindow(None), 0
        while h and n < 600:
            res.append(int(h))
            h = _u32.GetWindow(h, 2)        # GW_HWNDNEXT
            n += 1
        return res

    def _snap(reason):
        """Снимок состояния всех виджетов + окна рабочего стола в showdesktop.log (не больше 25 за запуск)."""
        if _guard["snap_n"] >= 25:
            return
        _guard["snap_n"] += 1
        try:
            host = int(desktop_host() or 0)
            z = _zorder()
            zi = {h: i for i, h in enumerate(z)}
            lines = [f"снимок [{reason}] активно={_fg_class()} хост={host:x} z_хоста={zi.get(host, '-')} из {len(z)}"]
            for h in sorted(_guard["hwnds"]):
                r = wintypes.RECT()
                _u32.GetWindowRect(h, ctypes.byref(r))
                own = int(_u32.GetWindow(h, 4) or 0)
                lines.append("    %x: z=%s vis=%d ico=%d cloak=%d owner=%s rect=(%d,%d,%d,%d)" % (
                    h, zi.get(h, "-"), bool(_u32.IsWindowVisible(h)), bool(_u32.IsIconic(h)), _cloak_raw(h),
                    "хост" if own == host else format(own, "x"), r.left, r.top, r.right, r.bottom))
            _dlog("\n".join(lines))
        except Exception as e:
            _dlog(f"снимок [{reason}] ошибка: {e!r}")

    def _watch_focus(now):
        """Смена окна в фокусе: при Win+D это обычно Progman / WorkerW / Shell_TrayWnd."""
        cur = _u32.GetForegroundWindow()
        if cur != _guard["fg_h"]:
            _guard["fg_h"] = cur
            cls = _fg_class()
            if cls != _guard["fg_cls"]:
                _guard["fg_cls"] = cls
                _dlog(f"фокус → {cls}")
                if not cls.startswith("Qt"):
                    _snap("фокус " + cls)
                    _guard["snap_at"] = [now + 0.5, now + 1.5]
        if _guard["snap_at"] and now >= _guard["snap_at"][0]:
            _guard["snap_at"].pop(0)
            _snap("+пауза")

    def _cover_fix(targets):
        """Win+D поднимает окно рабочего стола (Progman/WorkerW) над всеми окнами. Виджеты на HWND_BOTTOM
        оказываются под ним и пропадают, хотя visible/iconic/cloaked не меняются (так видно по showdesktop.log).
        Находим виджеты НИЖЕ окна рабочего стола и возвращаем их прямо над ним."""
        host = desktop_host()
        if not host or not targets:
            return
        host = int(host)
        below, h, n = [], _u32.GetWindow(host, 2), 0          # GW_HWNDNEXT: всё, что лежит ниже рабочего стола
        while h and n < 800:
            if int(h) in targets:
                below.append(int(h))
            h = _u32.GetWindow(h, 2)
            n += 1
        for w in below:
            prev = _u32.GetWindow(host, 3)                    # GW_HWNDPREV: окно непосредственно над рабочим столом
            if prev:
                if user32.GetWindowLongW(wintypes.HWND(int(prev)), -20) & 0x00000008:    # WS_EX_TOPMOST: за ним нельзя —
                    after = ctypes.c_void_p(-2).value                                    # станем topmost; HWND_NOTOPMOST
                else:
                    after = int(prev)
            else:
                after = 0                                                                # HWND_TOP
            _u32.SetWindowPos(w, after, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)           # NOSIZE | NOMOVE | NOACTIVATE
            if _guard["lift_n"] < 10:
                _guard["lift_n"] += 1
                _dlog(f"окно {w:x}: лежало под рабочим столом ({host:x}) — поднято над ним")

    def _dlog(text):
        """Журнал для диагностики Win+D: showdesktop.log лежит рядом с программой (не больше 300 записей за запуск).
        Рядом с программой, а не в AppData: у Python из Microsoft Store записи в AppData уходят в скрытую папку."""
        if _guard["log_n"] >= 300:
            return
        _guard["log_n"] += 1
        base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
        for d in (base, CFG_DIR):
            try:
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "showdesktop.log"), "a", encoding="utf-8") as f:
                    f.write(time.strftime("%H:%M:%S ") + text + "\n")
                return
            except OSError:
                continue

    def _restore(hwnd):
        try:
            if not _u32.IsWindow(hwnd):
                _guard["hwnds"].discard(hwnd)
                return
            if _u32.IsIconic(hwnd) or not _u32.IsWindowVisible(hwnd):
                _u32.ShowWindow(hwnd, 4)          # SW_SHOWNOACTIVATE: вернуть, не забирая фокус
                send_bottom(hwnd)
        except Exception:
            pass

    def guard_check():
        if not _guard["on"]:
            return
        now = time.monotonic()
        _watch_focus(now)
        try:
            _cover_fix(_guard["hwnds"])
        except Exception:
            pass
        fg = None
        for h in list(_guard["hwnds"]):
            if not _u32.IsWindow(h):
                _guard["hwnds"].discard(h)
                continue
            st = (bool(_u32.IsWindowVisible(h)), bool(_u32.IsIconic(h)), is_cloaked(h))
            if st != _guard["last"].get(h):
                if fg is None:
                    fg = _fg_class()
                _dlog(f"окно {h:x}: visible={st[0]} iconic={st[1]} cloaked={st[2]} активно={fg}")
                _guard["last"][h] = st
            _restore(h)
            if st[2]:      # спрятано оболочкой — вернуть можно только пересозданием окна
                t0 = _guard["cloak"].setdefault(h, now)
                if now - t0 > 0.3 and now - _guard["recreated"].get(h, 0) > 3 and _guard["handler"]:
                    _guard["recreated"][h] = now
                    _dlog(f"окно {h:x}: спрятано оболочкой, пересоздаю")
                    try:
                        _guard["handler"](h)
                    except Exception:
                        pass
            else:
                _guard["cloak"].pop(h, None)

    def guard_install_hook():
        if _guard["hook"] is not None:
            return

        def cb(hook, event, hwnd, idobj, idchild, thread, ms):
            try:
                if _guard["on"] and hwnd and int(hwnd) in _guard["hwnds"]:
                    _restore(int(hwnd))
            except Exception:
                pass
        try:
            _guard["proc"] = _WINEVENTPROC(cb)       # держим ссылку, иначе сборщик мусора уронит программу
            # 0x0016 — EVENT_SYSTEM_MINIMIZESTART; флаги 0 — WINEVENT_OUTOFCONTEXT
            _guard["hook"] = _u32.SetWinEventHook(0x0016, 0x0016, None, _guard["proc"], 0, 0, 0)
        except Exception:
            _guard["hook"] = None

    # --- Закрепление на рабочем столе. Окно становится дочерним окном самого рабочего стола (как у Rainmeter),
    # поэтому Win+D / «Свернуть все окна» его не затрагивает: это уже не окно верхнего уровня.
    _u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _u32.FindWindowW.restype = wintypes.HWND
    _u32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    _u32.FindWindowExW.restype = wintypes.HWND
    _u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _u32.GetWindowRect.restype = wintypes.BOOL
    _u32.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
    _u32.SetParent.restype = wintypes.HWND
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _u32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    _u32.EnumWindows.restype = wintypes.BOOL
    _pinned = set()

    def desktop_host():
        """Окно, внутри которого лежат значки рабочего стола (Progman, а при слайд-шоу обоев — один из WorkerW)."""
        prog = _u32.FindWindowW("Progman", None)
        if prog and _u32.FindWindowExW(prog, None, "SHELLDLL_DefView", None):
            return prog
        found = [None]

        def cb(h, _l):
            if _u32.FindWindowExW(h, None, "SHELLDLL_DefView", None):
                found[0] = h
                return False
            return True
        try:
            _u32.EnumWindows(_WNDENUMPROC(cb), 0)
        except Exception:
            pass
        return found[0] or prog

    def is_pinned(hwnd):
        return int(hwnd) in _pinned

    def pin_to_desktop(hwnd):
        """True, если окно теперь живёт на рабочем столе. При любой неудаче всё остаётся как было."""
        hwnd = int(hwnd)
        if hwnd in _pinned:
            return True
        try:
            host = desktop_host()
            if not host:
                return False
            rc = wintypes.RECT()
            _u32.GetWindowRect(host, ctypes.byref(rc))
            if rc.left != 0 or rc.top != 0:     # мониторы левее/выше основного: координаты не совпадут — не рискуем
                return False
            try:
                ctypes.windll.user32.SetThreadDpiHostingBehavior(1)   # разрешить родителя с другим DPI-режимом
            except Exception:
                pass
            old = ctypes.windll.user32.GetWindowLongW(wintypes.HWND(hwnd), -16) & 0xFFFFFFFF
            new = (old & ~0x80000000) | 0x40000000 | 0x04000000       # убрать WS_POPUP, добавить WS_CHILD | WS_CLIPSIBLINGS
            user32.SetWindowLongW(wintypes.HWND(hwnd), -16, new)
            if not _u32.SetParent(hwnd, host):
                user32.SetWindowLongW(wintypes.HWND(hwnd), -16, old - (1 << 32) if old & 0x80000000 else old)
                return False
            _pinned.add(hwnd)
            _u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0020 | 0x0040)   # наверх среди детей рабочего стола
            _u32.ShowWindow(hwnd, 8)
            return True
        except Exception:
            return False

    def unpin_from_desktop(hwnd):
        hwnd = int(hwnd)
        if hwnd not in _pinned:
            return
        _pinned.discard(hwnd)
        try:
            _u32.SetParent(hwnd, None)
            old = ctypes.windll.user32.GetWindowLongW(wintypes.HWND(hwnd), -16) & 0xFFFFFFFF
            new = (old & ~0x40000000) | 0x80000000
            user32.SetWindowLongW(wintypes.HWND(hwnd), -16, new - (1 << 32))
            _u32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0020 | 0x0040)
        except Exception:
            pass

    # --- Значок в панели задач. Если закрепить запущенное окно, Windows берёт значок процесса (pythonw.exe — «змейка»).
    # Чтобы закреплялся наш значок, окну задаются свойства AppUserModel.Relaunch* (команда запуска, иконка, имя).
    class _PROPVARIANT(ctypes.Structure):
        _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                    ("r3", ctypes.c_ushort), ("ptr", ctypes.c_void_p), ("pad", ctypes.c_void_p)]

    class _GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    class _PKEY(ctypes.Structure):
        _fields_ = [("fmt", _GUID), ("pid", ctypes.c_uint32)]

    def _guid(txt):
        import uuid as _uuid
        u = _uuid.UUID(txt)
        g = _GUID()
        g.a, g.b, g.c = u.time_low, u.time_mid, u.time_hi_version
        for i, b in enumerate(bytes([u.clock_seq_hi_variant, u.clock_seq_low]) + u.node.to_bytes(6, "big")):
            g.d[i] = b
        return g

    def set_taskbar_identity(hwnd, app_id, command, icon, name):
        """Возвращает True, если свойства окна записаны."""
        try:
            sh = ctypes.windll.shell32
            sh.SHGetPropertyStoreForWindow.argtypes = [wintypes.HWND, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
            sh.SHGetPropertyStoreForWindow.restype = ctypes.c_long
            store = ctypes.c_void_p()
            iid = _guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")           # IID_IPropertyStore
            if sh.SHGetPropertyStoreForWindow(hwnd, ctypes.byref(iid), ctypes.byref(store)) != 0 or not store.value:
                return False

            def vcall(idx, *args):
                vt = ctypes.cast(store, ctypes.POINTER(ctypes.c_void_p))[0]
                fn = ctypes.cast(vt, ctypes.POINTER(ctypes.c_void_p))[idx]
                proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *[a[0] for a in args])
                return proto(fn)(store, *[a[1] for a in args])

            fmt = _guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3")           # System.AppUserModel.*
            keep = []
            for pid, text in ((5, app_id), (2, command), (3, icon), (4, name)):
                buf = ctypes.create_unicode_buffer(text)
                keep.append(buf)
                pv = _PROPVARIANT()
                pv.vt = 31                                                  # VT_LPWSTR
                pv.ptr = ctypes.cast(buf, ctypes.c_void_p).value
                key = _PKEY()
                key.fmt, key.pid = fmt, pid
                vcall(6, (ctypes.c_void_p, ctypes.byref(key)), (ctypes.c_void_p, ctypes.byref(pv)))   # SetValue
            vcall(7)                                                        # Commit
            vcall(2)                                                        # Release
            return True
        except Exception:
            return False

    def send_bottom(hwnd):
        if int(hwnd) in _pinned:      # у закреплённых окон порядок задаёт рабочий стол
            return
        try:
            owner = _owner["h"]
            if owner and _u32.IsWindow(owner):   # владелец и его виджеты всегда внизу, под обычными окнами
                _u32.SetWindowPos(owner, 1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            user32.SetWindowPos(wintypes.HWND(hwnd), wintypes.HWND(1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
            _cover_fix({int(hwnd)})       # HWND_BOTTOM мог загнать окно под рабочий стол (пока тот поднят Win+D)
        except Exception:
            pass

    RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def autostart_enabled():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, APP_NAME)
                return True
        except OSError:
            return False

    def set_autostart(on):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                if on:
                    if getattr(sys, "frozen", False):
                        cmd = f'"{sys.executable}" --minimized'
                    else:
                        exe = sys.executable
                        pyw = exe.replace("python.exe", "pythonw.exe")
                        if os.path.exists(pyw):
                            exe = pyw
                        cmd = f'"{exe}" "{os.path.abspath(__file__)}" --minimized'
                    winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
                else:
                    try:
                        winreg.DeleteValue(k, APP_NAME)
                    except OSError:
                        pass
        except OSError:
            pass

    def fullscreen_busy():
        """True, если открыта игра / полноэкранное приложение / презентация."""
        try:
            st = ctypes.c_int(0)
            ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st))
            return st.value in (2, 3, 4)
        except Exception:
            return False

    def system_dark():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        except OSError:
            return True

    def wallpaper_path():
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
                p = winreg.QueryValueEx(k, "WallPaper")[0]
            if p and os.path.exists(p):
                return p
        except OSError:
            pass
        tw = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Themes", "TranscodedWallpaper")
        return tw if os.path.exists(tw) else None
else:
    def set_accent(*a): pass
    def dwm_corners(*a): pass
    def set_noactivate(*a): pass
    def send_bottom(*a): pass
    def survive_show_desktop(*a): pass
    def guard_add(*a): pass
    def set_taskbar_identity(*a): return False
    def is_pinned(*a): return False
    def pin_to_desktop(*a): return False
    def unpin_from_desktop(*a): pass
    def guard_remove(*a): pass
    def guard_enable(*a): pass
    def guard_check(*a): pass
    def guard_set_handler(*a): pass
    def guard_install_hook(*a): pass
    def autostart_enabled(): return False
    def set_autostart(on): pass
    def system_dark(): return True
    def fullscreen_busy(): return False
    def wallpaper_path(): return None


# ───────────────────────── Язык интерфейса / UI language ─────────────────────────
# Русские строки в коде — это «ключи»; tr() подменяет их английскими, если выбран English.
# Нет перевода в словаре EN — покажется исходная строка. Динамические части подставляются через .format().
LANG = "ru"
LANG_CHOICES = [("auto", "Auto / Авто"), ("ru", "Русский"), ("en", "English")]


def system_lang():
    """Код языка системы: ru / uk / be / kk / en / …"""
    try:
        if IS_WIN:
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF     # основной идентификатор языка
            code = {0x19: "ru", 0x22: "uk", 0x23: "be", 0x3F: "kk", 0x09: "en"}.get(lid)
            if code:
                return code
    except Exception:
        pass
    try:
        import locale
        return (locale.getlocale()[0] or os.environ.get("LANG", "") or "en")[:2].lower()
    except Exception:
        return "en"


def resolve_lang(setting):
    """'auto' → русский для русскоязычных систем (ru/uk/be/kk), иначе английский."""
    if setting in ("ru", "en"):
        return setting
    return "ru" if system_lang() in ("ru", "uk", "be", "kk") else "en"


def apply_lang(setting):
    global LANG
    LANG = resolve_lang(setting)


def tr(text):
    return EN.get(text, text) if LANG == "en" else text


EN = {
    # --- виджеты (названия)
    "Цифровые часы": "Digital clock", "Аналоговые часы": "Analog clock", "Батарея": "Battery",
    "Процессор": "Processor", "Память (RAM)": "Memory (RAM)", "Диск": "Disk", "Сеть": "Network",
    "Система": "System", "Календарь": "Calendar", "Pomodoro-таймер": "Pomodoro timer",
    "Заметка": "Note", "Прогресс дня и года": "Day and year progress", "Spotify — плеер": "Spotify — player",
    # --- акценты и стили
    "Авто (разные цвета)": "Auto (different colors)", "Синий": "Blue", "Фиолетовый": "Purple",
    "Розовый": "Pink", "Оранжевый": "Orange", "Зелёный": "Green", "Бирюзовый": "Teal",
    "Frosted — матовое стекло с размытием обоев": "Frosted — matte glass with blurred wallpaper",
    "Blur — системное размытие Windows": "Blur — Windows system blur",
    "Acrylic — системный акрил": "Acrylic — Windows system acrylic",
    "Clear — прозрачное стекло": "Clear — transparent glass",
    "Solid — без прозрачности": "Solid — no transparency",
    # --- единицы
    "д": "d", "ч": "h", "м": "m", "ГБ": "GB", "ГГц": "GHz", "/с": "/s", "потоков": "threads",
    "свободно": "free",
    # --- карточки виджетов
    "Питание от сети": "Plugged in", "Статус": "Status", "Нет батареи": "No battery",
    "Заряжается ⚡": "Charging ⚡", "Заряжена": "Fully charged", "От батареи": "On battery",
    "От сети": "Plugged in", "Осталось": "Time left",
    "Частота": "Frequency", "Процессы": "Processes", "Память": "Memory",
    "Занято": "Used", "Свободно": "Free", "Всего": "Total",
    "ПК": "PC", "ОС": "OS", "Работает": "Uptime", "Ядер": "Cores",
    "идёт…": "running…", "клик — старт": "click to start", "пауза": "paused",
    "Фокус 🍅": "Focus 🍅", "Перерыв 🌿": "Break 🌿",
    "Двойной клик — изменить заметку": "Double-click to edit the note",
    "День": "Day", "Неделя": "Week", "Месяц": "Month", "Прогресс": "Progress",
    # --- меню виджета
    "Старт / пауза": "Start / pause", "Сбросить таймер": "Reset timer",
    "Сменить: фокус ⇄ перерыв": "Switch: focus ⇄ break", "Длительность…": "Durations…",
    "Изменить текст…": "Edit text…", "⏯  Играть / пауза": "⏯  Play / pause",
    "⏭  Следующий трек": "⏭  Next track", "⏮  Предыдущий трек": "⏮  Previous track",
    "🎤  Слова песни": "🎤  Lyrics", "Размер": "Size",
    "Маленький 160×160": "Small 160×160", "Широкий 340×160": "Wide 340×160",
    "Средний 340×340": "Medium 340×340", "Высокий 200×400": "Tall 200×400",
    "Максимум 500×1000": "Maximum 500×1000", "Удалить виджет": "Remove widget",
    # --- Pomodoro / заметка
    "Фокус, минут:": "Focus, minutes:", "Перерыв, минут:": "Break, minutes:", "Текст заметки:": "Note text:",
    "Время отдохнуть! 🌿": "Time for a break! 🌿", "Пора работать! 🍅": "Time to focus! 🍅",
    # --- Spotify
    "Кнопка «Слова» или клик по обложке — слова песни": "“Lyrics” button or a click on the cover — song lyrics",
    "Слова": "Lyrics",
    "Spotify-виджет": "Spotify widget",
    "В этой сборке exe нет компонентов для Spotify-виджета.\nПересобери exe (build_exe.bat) или запусти приложение из исходников.":
        "This exe build doesn't include the components for the Spotify widget.\nRebuild the exe (build_exe.bat) or run the app from source.",
    "Нужно один раз установить компоненты (winrt, pycaw — несколько МБ).\n\nУстановить сейчас?":
        "The components (winrt, pycaw — a few MB) need to be installed once.\n\nInstall now?",
    "Готово! Закрой Glass Widgets (трей → Выход) и запусти снова.":
        "Done! Close Glass Widgets (tray → Exit) and start it again.",
    "Не удалось установить:\n": "Installation failed:\n",
    "Нужны компоненты": "Components required", "Нажми, чтобы установить": "Click to install",
    "Только для Windows": "Windows only", "Ошибка": "Error",
    "Spotify не запущен": "Spotify is not running",
    "Включи музыку — виджет подхватит": "Start playing music and the widget will pick it up",
    "Слова песни": "Lyrics",
    "Чтобы найти слова, название трека и исполнитель отправляются на открытый сервис lrclib.net (без логина, больше ничего не передаётся).\n\nВключить?":
        "To find the lyrics, the track title and artist are sent to the open service lrclib.net (no login, nothing else is sent).\n\nTurn on?",
    "Ищу слова…": "Searching for lyrics…", "♪  Инструментал": "♪  Instrumental",
    "Слов для этой песни не нашлось": "No lyrics found for this song",
    "Нет связи с lrclib.net": "Can't reach lrclib.net",
    # --- звонки (статус в настройках)
    "Работает только в Windows": "Works on Windows only",
    "Нужны компоненты pycaw (поставь их через Spotify-виджет или pip install pycaw)":
        "The pycaw component is required (install it via the Spotify widget or pip install pycaw)",
    "Ошибка: ": "Error: ", "Выключено": "Off",
    "Идёт звонок ({app}) — музыка приглушена": "Call in progress ({app}) — music is turned down",
    "Звонок ({app})…": "Call ({app})…", "Звонка нет": "No call",
    "Сейчас: ": "Now: ",
    # --- окно настроек
    "Тяни за шапку, чтобы переместить окно": "Drag the header to move the window",
    "Стеклянные виджеты для рабочего стола": "Glass widgets for your desktop",
    "Меньше (Ctrl + −)": "Smaller (Ctrl + −)", "Больше (Ctrl + +)": "Larger (Ctrl + +)",
    "\nМасштаб интерфейса. Размер окна — тяни за край или правый нижний угол.":
        "\nInterface scale. To resize the window, drag its edge or the bottom-right corner.",
    "Скрыть ▾": "Hide ▾",
    "Спрятать это окно в трей (Esc). Вернуть — клик по значку в трее.":
        "Hide this window to the tray (Esc). Bring it back by clicking the tray icon.",
    "Виджеты": "Widgets", "Оформление": "Appearance",
    "Добавить на рабочий стол": "Add to desktop", "Сейчас на рабочем столе": "On the desktop now",
    "Удалить выбранный": "Remove selected", "Скрыть / показать все": "Hide / show all",
    "Тяни виджет мышью — он прилипает к сетке. Правый нижний угол — изменить размер (до {w}×{h}). Правая кнопка — меню. Pomodoro: клик — старт/пауза, заметка: двойной клик — редактировать. Окно скрывается кнопкой «Скрыть» или Esc.":
        "Drag a widget with the mouse — it snaps to the grid. Bottom-right corner — resize (up to {w}×{h}). Right click — menu. Pomodoro: click — start/pause, note: double-click — edit. The window hides with the “Hide” button or Esc.",
    "Стиль стекла": "Glass style",
    "Закругление, размытие и прозрачность настраиваются для Frosted, Clear и Solid. В Blur и Acrylic скругление задаёт сама Windows (небольшое).":
        "Corner radius, blur and transparency apply to Frosted, Clear and Solid. In Blur and Acrylic the corner radius is set by Windows itself (small).",
    "Форма и стекло": "Shape and glass", "Скругление углов": "Corner radius",
    "Затемнение / тон": "Darkening / tint", "Сила размытия": "Blur strength",
    "Цвета": "Colors", "Тёмная": "Dark", "Светлая": "Light", "Как в Windows": "Same as Windows",
    "Тема": "Theme", "Цвет акцента": "Accent color", "Сетка": "Grid", "Размер ячейки": "Cell size",
    "Закрепить виджеты (запретить двигать и менять размер)": "Lock widgets (prevent moving and resizing)",
    "Запуск": "Startup", "Запускать вместе с Windows": "Start with Windows",
    "Не открывать это окно при запуске (только значок в трее)": "Don't open this window on startup (tray icon only)",
    "Звонки (Telegram, Discord)": "Calls (Telegram, Discord)",
    "Приглушать музыку Spotify, пока идёт звонок": "Turn Spotify down during a call",
    "Громкость в звонке": "Volume during a call",
    "Рабочий стол": "Desktop",
    "Экспериментально: закрепить виджеты на рабочем столе (против Win+D)":
        "Experimental: pin widgets to the desktop (survive Win+D)",
    "Производительность": "Performance",
    "Не тратить ресурсы, пока открыта игра или полноэкранное приложение":
        "Save resources while a game or a full-screen app is open",
    "Каждую секунду (плавнее)": "Every second (smoother)", "Раз в 2 секунды": "Every 2 seconds",
    "Раз в 5 секунд (экономно)": "Every 5 seconds (saves power)", "Обновление": "Refresh rate",
    "Данные": "Data", "Открыть папку с настройками": "Open settings folder",
    "Удалить все виджеты": "Remove all widgets", "Выход (закрыть все виджеты)": "Exit (close all widgets)",
    "Удалить все виджеты?": "Remove all widgets?",
    # --- трей
    "Открыть / скрыть окно": "Open / hide window", "Скрыть / показать виджеты": "Hide / show widgets",
    "Выход": "Exit",
}


# ───────────────────────── Конфиг и справочники ─────────────────────────
CFG_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
CFG_FILE = os.path.join(CFG_DIR, "config.json")

DEFAULT_CFG = {"grid": 20, "style": "frosted", "theme": "dark", "accent": "auto", "radius": 26,
               "tint": 45, "blur": 4, "locked": False, "start_hidden": False,
               "pause_fullscreen": True, "interval": 1000, "pin_desktop_exp": False, "duck_enabled": True, "duck_level": 20, "lang": "auto", "widgets": []}


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    cfg["widgets"] = []
    try:
        with open(CFG_FILE, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


KINDS = {
    "clock": "Цифровые часы", "analog": "Аналоговые часы", "battery": "Батарея",
    "cpu": "Процессор", "ram": "Память (RAM)", "disk": "Диск", "net": "Сеть",
    "system": "Система", "calendar": "Календарь", "pomodoro": "Pomodoro-таймер",
    "note": "Заметка", "progress": "Прогресс дня и года", "spotify": "Spotify — плеер",
}      # названия — русские «ключи»: на экран выводятся через tr()
ICONS = {"clock": "🕒", "analog": "⏱", "battery": "🔋", "cpu": "⚙", "ram": "🧠", "disk": "💽",
         "net": "📡", "system": "🖥", "calendar": "📅", "pomodoro": "🍅", "note": "📝", "progress": "📈", "spotify": "🎵"}
DEFAULT_SIZE = {
    "clock": (320, 140), "analog": (200, 240), "battery": (200, 220), "cpu": (200, 220),
    "ram": (200, 220), "disk": (200, 220), "net": (320, 160), "system": (320, 200),
    "calendar": (300, 280), "pomodoro": (200, 240), "note": (240, 200), "progress": (320, 220),
    "spotify": (380, 200),
}
ACCENTS = {"battery": "#34c759", "cpu": "#0a84ff", "ram": "#bf5af2", "disk": "#ff9f0a",
           "spotify": "#1db954", "net_d": "#30d158", "net_u": "#64d2ff", "red": "#ff453a", "orange": "#ff9f0a"}
ACCENT_CHOICES = [("auto", "Авто (разные цвета)", None), ("blue", "Синий", "#0a84ff"),
                  ("purple", "Фиолетовый", "#bf5af2"), ("pink", "Розовый", "#ff375f"),
                  ("orange", "Оранжевый", "#ff9f0a"), ("green", "Зелёный", "#30d158"),
                  ("cyan", "Бирюзовый", "#64d2ff")]
STYLES = [("frosted", "Frosted — матовое стекло с размытием обоев"),
          ("blur", "Blur — системное размытие Windows"),
          ("acrylic", "Acrylic — системный акрил"),
          ("clear", "Clear — прозрачное стекло"),
          ("solid", "Solid — без прозрачности")]

_CAL = {
    "ru": {"days": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
           "days_short": ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"],
           "months_gen": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
                          "сентября", "октября", "ноября", "декабря"],
           "months": ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август",
                      "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]},
    "en": {"days": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
           "days_short": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
           "months": ["January", "February", "March", "April", "May", "June", "July", "August",
                      "September", "October", "November", "December"],
           "months_abbr": ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]},
}


def cal(key):
    return _CAL[LANG][key]


def fmt_date(now, short=False):
    """«29 ноября» / «November 29» (short: «Nov 29»)."""
    if LANG == "en":
        return f"{cal('months_abbr' if short else 'months')[now.month - 1]} {now.day}"
    return f"{now.day} {cal('months_gen')[now.month - 1]}"


def kind_name(k):
    return tr(KINDS[k])



# ───────────────────────── Данные системы ─────────────────────────
def fmt_bytes(b):
    units = ("B", "KB", "MB", "GB", "TB") if LANG == "en" else ("Б", "КБ", "МБ", "ГБ", "ТБ")
    for u in units:
        if b < 1024 or u == units[-1]:
            return f"{b:.0f} {u}" if u == units[0] else f"{b:.1f} {u}"
        b /= 1024


def fmt_dur(sec):
    sec = int(sec)
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m = sec // 60
    return (f"{d}{tr('д')} " if d else "") + f"{h}{tr('ч')} {m}{tr('м')}"


def win_name():
    try:
        build = int(platform.version().split(".")[2])
        return "Windows 11" if build >= 22000 else "Windows " + platform.release()
    except Exception:
        return platform.system()


def cpu_name():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except Exception:
        return platform.processor() or "CPU"


class Stats:
    def __init__(self):
        self.cpu_hist = deque([0] * 60, maxlen=60)
        self.ram_hist = deque([0] * 60, maxlen=60)
        self.down_hist = deque([0] * 60, maxlen=60)
        self.up_hist = deque([0] * 60, maxlen=60)
        self.cpu, self.down, self.up = 0.0, 0.0, 0.0
        self._net = psutil.net_io_counters()
        self._t = time.time()
        psutil.cpu_percent(percpu=True)
        self.update(full=True)

    def update(self, full=True):
        cores = psutil.cpu_percent(percpu=True)
        self.cpu = sum(cores) / max(len(cores), 1)
        self.cpu_hist.append(self.cpu)
        self.ram = psutil.virtual_memory()
        self.ram_hist.append(self.ram.percent)
        if full:   # дорогие вызовы — не каждую секунду
            try:
                self.disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
            except Exception:
                self.disk = None
            try:
                self.battery = psutil.sensors_battery()
            except Exception:
                self.battery = None
            try:
                self.freq = f"{psutil.cpu_freq().current / 1000:.2f} {tr('ГГц')}"
            except Exception:
                self.freq = "—"
            self.procs = len(psutil.pids())
            self.uptime = time.time() - psutil.boot_time()
        now, n = time.time(), psutil.net_io_counters()
        dt = max(now - self._t, 0.001)
        self.down = (n.bytes_recv - self._net.bytes_recv) / dt
        self.up = (n.bytes_sent - self._net.bytes_sent) / dt
        self._net, self._t = n, now
        self.down_hist.append(self.down)
        self.up_hist.append(self.up)


# ───────────────────────── Размытые обои (Frosted) ─────────────────────────
class Wallpaper:
    """Готовит размытую копию обоев — из неё рисуется «стекло» любой формы и радиуса."""
    F = 4

    def __init__(self):
        self.cache, self.sig = {}, None
        self.refresh()

    def refresh(self):
        p = wallpaper_path()
        try:
            sig = (p, os.path.getmtime(p) if p else 0)
        except OSError:
            sig = (None, 0)
        if sig != self.sig:
            self.sig = sig
            self.cache.clear()
            return True
        return False

    def invalidate(self):
        self.cache.clear()

    def get(self, screen, strength):
        if not self.sig or not self.sig[0]:
            return None
        geo = screen.geometry()
        key = (geo.width(), geo.height(), strength)
        if key not in self.cache:
            self.cache[key] = self._build(geo.width(), geo.height(), strength)
        return self.cache[key]

    def _build(self, sw, sh, strength):
        w0, h0 = max(sw // self.F, 16), max(sh // self.F, 16)
        rd = QImageReader(self.sig[0])
        rd.setAutoTransform(True)
        sz = rd.size()
        if sz.isValid() and sz.width() > 0 and sz.height() > 0:
            f = max(w0 / sz.width(), h0 / sz.height())
            if f < 1:   # декодируем сразу в малом размере — быстрее и меньше памяти
                rd.setScaledSize(QSize(max(int(sz.width() * f), 1), max(int(sz.height() * f), 1)))
        img = rd.read()
        if img.isNull():
            img = QImage(self.sig[0])
        if img.isNull() or sw < 1 or sh < 1:
            return None
        ia, sa = img.width() / img.height(), sw / sh
        if ia > sa:
            cw = int(img.height() * sa)
            crop = QRect((img.width() - cw) // 2, 0, cw, img.height())
        else:
            ch = int(img.width() / sa)
            crop = QRect(0, (img.height() - ch) // 2, img.width(), ch)
        img = img.copy(crop).convertToFormat(QImage.Format_RGB32)
        small = img.scaled(w0, h0, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        n = 1 + strength // 2
        for _ in range(n):
            small = small.scaled(max(small.width() // 2, 4), max(small.height() // 2, 4),
                                 Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        for _ in range(n):
            small = small.scaled(small.width() * 2, small.height() * 2,
                                 Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        small = small.scaled(w0, h0, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return QPixmap.fromImage(small)


# ───────────────────────── Рисование ─────────────────────────
@lru_cache(maxsize=512)
def _mkfont(px, weight):
    f = QFont("Segoe UI")
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


def mkfont(px, weight=QFont.DemiBold):
    return _mkfont(max(int(px), 6), weight)


_FIT = {}


def fit_text(p, text, rect, color, maxpx, weight=QFont.DemiBold, align=Qt.AlignCenter, minpx=8):
    key = (text, int(rect.width()), int(rect.height()), int(maxpx), weight, minpx)
    px = _FIT.get(key)
    if px is None:   # размер шрифта считаем один раз и запоминаем
        px0 = int(max(min(maxpx, rect.height()), minpx))
        fm = QFontMetrics(mkfont(px0, weight))
        k = min(1.0, rect.width() / max(fm.horizontalAdvance(text), 1), (rect.height() + 2) / max(fm.height(), 1))
        px = max(int(px0 * k), minpx)
        while px > minpx:
            fm = QFontMetrics(mkfont(px, weight))
            if fm.horizontalAdvance(text) <= rect.width() and fm.height() <= rect.height() + 2:
                break
            px -= 1
        if len(_FIT) > 4000:
            _FIT.clear()
        _FIT[key] = px
    p.setFont(mkfont(px, weight))
    p.setPen(color)
    p.drawText(rect, int(align), text)


def ring(p, rect, frac, color, track, width):
    rc = rect.adjusted(width / 2, width / 2, -width / 2, -width / 2)
    pen = QPen(track, width, Qt.SolidLine, Qt.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(rc)
    if frac > 0.002:
        pen.setColor(color)
        p.setPen(pen)
        p.drawArc(rc, 90 * 16, -int(360 * 16 * min(frac, 1.0)))


def spark(p, rect, vals, color, maxv):
    n = len(vals)
    if n < 2 or rect.height() < 8:
        return
    color = QColor(color)
    pts = [QPointF(rect.x() + rect.width() * i / (n - 1),
                   rect.bottom() - rect.height() * min(v / maxv, 1.0)) for i, v in enumerate(vals)]
    path = QPainterPath(pts[0])
    for q in pts[1:]:
        path.lineTo(q)
    fill = QPainterPath(path)
    fill.lineTo(rect.bottomRight())
    fill.lineTo(rect.bottomLeft())
    fill.closeSubpath()
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    c1, c2 = QColor(color), QColor(color)
    c1.setAlpha(110)
    c2.setAlpha(0)
    g.setColorAt(0, c1)
    g.setColorAt(1, c2)
    p.fillPath(fill, g)
    p.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)


# ───────────────────────── Spotify: управление плеером и громкость ─────────────────────────
MEDIA_PACKAGES = ["winrt-runtime", "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections",
                  "winrt-Windows.Media.Control", "winrt-Windows.Storage.Streams", "pycaw"]


class MediaBridge:
    """Читает «Сейчас играет» из Windows (GSMTC: обложка, название, позиция) и управляет плеером.
    Без ключей API и логинов: работает со Spotify, а если его нет — с любым плеером, который показывает
    медиа-панель Windows. Все импорты winrt — в своём потоке, чтобы не мешать Qt."""

    def __init__(self):
        self.state = {"has": False}
        self.err = None            # "deps" — нет пакетов, "nowin" — не Windows, иначе — текст ошибки
        self.loop, self._session, self._override = None, None, None
        self._key, self._art, self._art_id, self._tries = None, None, 0, 0
        if IS_WIN:
            threading.Thread(target=self._thread, daemon=True).start()
        else:
            self.err = "nowin"

    # --- поток с asyncio
    def _thread(self):
        try:
            try:
                import winrt.runtime as rt
                rt.init_apartment(rt.ApartmentType.MULTI_THREADED)
            except Exception:
                pass
            try:
                from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as mgr
                from winrt.windows.storage.streams import Buffer, InputStreamOptions, DataReader
            except ImportError:
                from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as mgr
                from winsdk.windows.storage.streams import Buffer, InputStreamOptions, DataReader
        except ImportError:
            self.err = "deps"
            return
        self._M, self._Buffer, self._ISO, self._DR = mgr, Buffer, InputStreamOptions, DataReader
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        except Exception as ex:
            self.err = repr(ex)

    async def _main(self):
        self._mgr = await self._M.request_async()
        while True:
            try:
                await self._poll()
            except Exception as ex:
                self.state = {"has": False, "error": repr(ex)[:120]}
            await asyncio.sleep(0.6)

    def _pick(self):
        for s in self._mgr.get_sessions():
            if "spotify" in (s.source_app_user_model_id or "").lower():
                return s
        return self._mgr.get_current_session()

    async def _poll(self):
        s = self._pick()
        self._session = s
        if s is None:
            self.state = {"has": False}
            return
        props = await s.try_get_media_properties_async()
        info, tl = s.get_playback_info(), s.get_timeline_properties()
        playing = int(info.playback_status) == 4
        app = s.source_app_user_model_id or ""
        key = (app, props.title, props.artist, props.album_title)
        if key != self._key:
            self._key, self._art, self._tries = key, None, 0
            self._art_id += 1
            self._override = None
        if self._art is None and self._tries < 8 and props.thumbnail is not None:
            self._tries += 1       # обложка у Spotify появляется чуть позже названия
            try:
                data = await self._read(props.thumbnail)
            except Exception:
                data = None
            if data:
                self._art = data
                self._art_id += 1
        start = tl.start_time.total_seconds()
        dur = max(tl.end_time.total_seconds() - start, 0.0)
        pos = tl.position.total_seconds() - start
        if playing:
            try:    # позиция в Windows обновляется редко — добавляем время, прошедшее с обновления
                lu = tl.last_updated_time
                if lu.tzinfo is not None:
                    el = (datetime.datetime.now(lu.tzinfo) - lu).total_seconds()
                    if 0 <= el < 36000:
                        pos += el
            except Exception:
                pass
        if self._override:
            sec, t = self._override
            age = time.monotonic() - t
            if age < 1.6:
                pos = sec + (age if playing else 0)
            else:
                self._override = None
        try:
            can_seek = bool(info.controls.is_playback_position_enabled)
        except Exception:
            can_seek = True
        self.state = {"has": True, "app": app, "title": props.title or "", "artist": props.artist or "",
                      "album": props.album_title or "", "playing": playing, "pos": max(pos, 0.0), "dur": dur,
                      "t0": time.monotonic(), "art": self._art, "art_id": self._art_id,
                      "spotify": "spotify" in app.lower(), "can_seek": can_seek}

    async def _read(self, ref):
        stream = await ref.open_read_async()
        size = int(stream.size)
        if not size or size > 8_000_000:
            return None
        buf = self._Buffer(size)
        await stream.read_async(buf, size, self._ISO.READ_AHEAD)
        try:
            data = bytes(memoryview(buf))[:int(buf.length)]
        except TypeError:
            arr = bytearray(int(buf.length))
            self._DR.from_buffer(buf).read_bytes(arr)
            data = bytes(arr)
        try:
            stream.close()
        except Exception:
            pass
        return data

    # --- API для виджета
    @staticmethod
    def pos_now(st):
        pos = st.get("pos", 0.0) + ((time.monotonic() - st.get("t0", 0)) if st.get("playing") else 0.0)
        return min(pos, st["dur"]) if st.get("dur") else pos

    def _cmd(self, name, arg=None):
        if self.loop:
            asyncio.run_coroutine_threadsafe(self._do(name, arg), self.loop)

    async def _do(self, name, arg):
        s = self._session
        if s is None:
            return
        if name == "toggle":
            await s.try_toggle_play_pause_async()
        elif name == "next":
            await s.try_skip_next_async()
        elif name == "prev":
            await s.try_skip_previous_async()
        elif name == "seek":
            await s.try_change_playback_position_async(int(arg * 10_000_000))

    def toggle(self):
        st = dict(self.state)
        if st.get("has"):       # сразу меняем кнопку, не дожидаясь ответа Windows
            st.update(pos=self.pos_now(st), t0=time.monotonic(), playing=not st["playing"])
            self.state = st
        self._cmd("toggle")

    def next(self):
        self._cmd("next")

    def prev(self):
        self._cmd("prev")

    def seek(self, sec):
        sec = max(0.0, float(sec))
        self._override = (sec, time.monotonic())
        st = dict(self.state)
        if st.get("has"):
            st.update(pos=sec, t0=time.monotonic())
            self.state = st
        self._cmd("seek", sec)


class VolumeBridge:
    """Громкость Spotify (его ползунок в микшере Windows); если Spotify нет — общая громкость системы.
    Работает в отдельном потоке: у COM своя «квартира», с Qt и winrt не пересекается."""

    def __init__(self):
        self.vol, self.target, self.src, self.err = None, None, None, None
        if IS_WIN:
            threading.Thread(target=self._run, daemon=True).start()
        else:
            self.err = "nowin"

    def set(self, v):
        v = min(1.0, max(0.0, float(v)))
        self.vol = self.target = v

    def _master(self):
        dev = None
        try:
            dev = self._AU.GetSpeakers()
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import IAudioEndpointVolume
            raw = getattr(dev, "_dev", None) or dev          # у новых pycaw GetSpeakers() — обёртка вокруг IMMDevice
            iface = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            return iface.QueryInterface(IAudioEndpointVolume)    # с AddRef; cast (как в самом pycaw) освобождает объект дважды
        except Exception:
            try:
                return getattr(dev, "EndpointVolume", None)      # запасной путь — как раньше
            except Exception:
                return None

    def _targets(self):
        vols = []
        for ses in self._AU.GetAllSessions():
            try:
                pr = ses.Process
                if pr is not None and pr.name().lower() == "spotify.exe":
                    vols.append(ses.SimpleAudioVolume)
            except Exception:
                pass
        if vols:
            return [(v.GetMasterVolume, v.SetMasterVolume) for v in vols], "spotify"
        ep = self._master()
        if ep is not None:
            return [(ep.GetMasterVolumeLevelScalar, ep.SetMasterVolumeLevelScalar)], "system"
        return [], None

    def _run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
            from pycaw.pycaw import AudioUtilities
        except Exception:
            self.err = "deps"
            return
        self._AU = AudioUtilities
        tg, t_ref = [], 0.0
        while True:
            try:
                if not tg or time.monotonic() - t_ref > 3:
                    tg, self.src = self._targets()
                    t_ref = time.monotonic()
                if tg:
                    if self.target is not None:
                        t, self.target = self.target, None
                        for _, setter in tg:
                            setter(float(t), None)
                        self.vol = t
                    else:
                        self.vol = float(tg[0][0]())
                else:
                    self.vol = None
            except Exception:
                tg = []
            time.sleep(0.15 if self.target is not None else 1.0)


class CallDucker:
    """Во время звонка в Telegram / Discord приглушает Spotify, после звонка возвращает прежнюю громкость.
    Звонок = у программы открыт и активен микрофон (так Windows сама показывает «микрофон используется»).
    Громкость меняется только у Spotify в микшере Windows, как и ползунок в виджете. Свой поток и своя COM-«квартира»."""
    APPS = (("discord", "Discord"), ("telegram", "Telegram"), ("ayugram", "Telegram"),
            ("64gram", "Telegram"), ("kotatogram", "Telegram"))
    START_AFTER, STOP_AFTER = 1.0, 2.5      # секунд: защита от коротких «звуков» и обрывов связи

    def __init__(self, ctx):
        self.ctx = ctx
        self.err, self.app, self.ducked = None, "", False
        self._stop, self._ev = False, threading.Event()
        self._saved, self._level, self._mgrs, self._mgrs_t, self._names = {}, None, [], 0.0, {}
        self._file = os.path.join(CFG_DIR, "duck.json")
        self._pending = None            # громкость, которую надо вернуть, если программу закрыли посреди звонка
        self._th = None
        if IS_WIN:
            self._th = threading.Thread(target=self._run, daemon=True)
            self._th.start()
        else:
            self.err = "nowin"

    # --- для окна настроек
    def status_text(self):
        if self.err == "nowin":
            return tr("Работает только в Windows")
        if self.err == "deps":
            return tr("Нужны компоненты pycaw (поставь их через Spotify-виджет или pip install pycaw)")
        if self.err:
            return tr("Ошибка: ") + self.err
        if not self.ctx.cfg.get("duck_enabled", True):
            return tr("Выключено")
        if self.ducked:
            return tr("Идёт звонок ({app}) — музыка приглушена").format(app=self.app)
        return tr("Звонок ({app})…").format(app=self.app) if self.app else tr("Звонка нет")

    def shutdown(self):
        self._stop = True
        self._ev.set()
        if self._th is not None:
            self._th.join(2.5)

    # --- поиск звонка
    def _prep(self):
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import IAudioSessionManager2, IAudioSessionControl2
        try:
            from pycaw.pycaw import IMMDeviceEnumerator
        except ImportError:
            from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
        try:
            from pycaw.constants import CLSID_MMDeviceEnumerator
        except ImportError:
            from pycaw.pycaw import CLSID_MMDeviceEnumerator
        self._c = (comtypes, CLSCTX_ALL, IAudioSessionManager2, IAudioSessionControl2, IMMDeviceEnumerator,
                   CLSID_MMDeviceEnumerator)

    def _capture_managers(self):
        """Менеджеры аудиосессий всех включённых микрофонов (список обновляем раз в 5 секунд)."""
        if self._mgrs and time.monotonic() - self._mgrs_t < 5:
            return self._mgrs
        comtypes, ALL, MGR, _, ENUM, CLSID = self._c
        en = comtypes.CoCreateInstance(CLSID, ENUM, comtypes.CLSCTX_INPROC_SERVER)
        col = en.EnumAudioEndpoints(1, 1)          # eCapture, только активные устройства
        mgrs = []
        for i in range(col.GetCount()):
            iface = col.Item(i).Activate(MGR._iid_, ALL, None)
            # QueryInterface делает AddRef. ctypes.cast его не делает: тогда исходный указатель и «приведённый» оба
            # вызывают Release, счётчик уходит в минус, объект освобождается раньше времени — и позже
            # access violation (так падал exe: в GetSessionEnumerator и при сборке мусора в comtypes.Release).
            mgrs.append(iface.QueryInterface(MGR))
        self._mgrs, self._mgrs_t = mgrs, time.monotonic()
        return mgrs

    def _call_app(self):
        ctl2 = self._c[3]
        for mgr in self._capture_managers():
            en = mgr.GetSessionEnumerator()
            for j in range(en.GetCount()):
                c = en.GetSession(j).QueryInterface(ctl2)
                if c.GetState() != 1:              # 1 — сессия активна: микрофон реально используется
                    continue
                pid = c.GetProcessId()
                name = self._names.get(pid)
                if name is None:
                    try:
                        name = psutil.Process(pid).name().lower()
                    except Exception:
                        name = ""
                    self._names[pid] = name
                for key, title in self.APPS:
                    if key in name:
                        return title
        return ""

    # --- громкость Spotify
    @staticmethod
    def _fade(vol, a, b, quick=False):
        if quick or abs(a - b) < 0.02:
            vol.SetMasterVolume(float(b), None)
            return
        for i in range(1, 11):
            vol.SetMasterVolume(float(a + (b - a) * i / 10), None)
            time.sleep(0.04)

    def _spotify(self):
        for ses in self._AU.GetAllSessions():
            try:
                pr = ses.Process
                if pr is not None and pr.name().lower() == "spotify.exe":
                    yield ses.ProcessId, ses.SimpleAudioVolume
            except Exception:
                pass

    def _persist(self, clear=False):
        try:
            if clear:
                os.remove(self._file)
            else:
                os.makedirs(CFG_DIR, exist_ok=True)
                with open(self._file, "w", encoding="utf-8") as f:
                    json.dump({"vol": max(v[1] for v in self._saved.values())}, f)
        except OSError:
            pass

    def _duck(self):
        level = max(0, min(100, int(self.ctx.cfg.get("duck_level", 20)))) / 100
        for pid, vol in self._spotify():
            try:
                cur = float(vol.GetMasterVolume())
                if pid not in self._saved:
                    self._saved[pid] = [vol, cur]
                    self._persist()
                    self._fade(vol, cur, min(cur, level))
                elif level != self._level:         # ползунок в настройках подвинули прямо во время звонка
                    self._fade(vol, cur, min(self._saved[pid][1], level))
            except Exception:
                pass
        self._level = level

    def _restore(self, quick=False):
        for pid, (vol, old) in list(self._saved.items()):
            try:
                self._fade(vol, float(vol.GetMasterVolume()), old, quick)
            except Exception:
                pass
        self._saved.clear()
        self._level = None
        self._persist(clear=True)

    def _recover(self):
        """Если программу закрыли посреди звонка, Spotify остался тихим — возвращаем громкость при следующем запуске."""
        try:
            with open(self._file, "r", encoding="utf-8") as f:
                self._pending = float(json.load(f).get("vol"))
        except (OSError, ValueError, TypeError):
            self._pending = None

    def _run(self):
        try:
            import comtypes
            comtypes.CoInitialize()
            from pycaw.pycaw import AudioUtilities
            self._AU = AudioUtilities
            self._prep()
        except Exception:
            self.err = "deps"
            return
        self._recover()
        t_on = t_off = None
        while not self._stop:
            try:
                on = self.ctx.cfg.get("duck_enabled", True)
                app = self._call_app() if on else ""
                now = time.monotonic()
                if app:
                    self.app = app
                    t_off = None
                    t_on = t_on or now
                else:
                    t_on = None
                    t_off = t_off or now
                if on and app and now - t_on >= self.START_AFTER:
                    self.ducked = True
                    self._duck()
                elif self.ducked and (not on or (t_off is not None and now - t_off >= self.STOP_AFTER)):
                    self._restore()
                    self.ducked = False
                if not app:
                    self.app = ""
                if self._pending is not None and not self.ducked and not app:
                    got = False
                    for _, vol in self._spotify():
                        vol.SetMasterVolume(float(self._pending), None)
                        got = True
                    if got:
                        self._pending = None
                        self._persist(clear=True)
                self.err = None
            except Exception as ex:
                self.err = repr(ex)[:90]
                self._mgrs = []
            self._ev.wait(0.5)
        if self._saved:                            # выход из программы посреди звонка — вернуть громкость
            try:
                self._restore(quick=True)
            except Exception:
                pass


class LyricsBridge:
    """Слова песни с открытого сервиса LRCLIB (lrclib.net): без ключей и логина, тексты с таймкодами.
    Ищет по названию, исполнителю и длительности трека; найденное кэшируется на диске."""
    API = "https://lrclib.net/api/"

    def __init__(self):
        self.key = None
        self.state = {"status": "idle", "lines": [], "times": [], "synced": False}
        self._dir = os.path.join(CFG_DIR, "lyrics")

    def request(self, title, artist, album, dur):
        key = (title or "", artist or "", album or "", int(round(dur or 0)))
        if not key[0] or key == self.key:
            return
        self.key = key
        self.state = {"status": "loading", "lines": [], "times": [], "synced": False}
        threading.Thread(target=self._work, args=(key,), daemon=True).start()

    def _work(self, key):
        try:
            res = self._load(key)
        except Exception:
            res = {"status": "error", "lines": [], "times": [], "synced": False}
        if self.key == key:          # пока искали, трек мог смениться
            self.state = res

    def _path(self, key):
        return os.path.join(self._dir, hashlib.sha1("|".join(map(str, key)).encode("utf-8")).hexdigest() + ".json")

    def _load(self, key):
        path = self._path(key)
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
        res = self.parse(self._fetch(*key))
        if res["status"] in ("ok", "instr"):
            try:
                os.makedirs(self._dir, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(res, f, ensure_ascii=False)
            except OSError:
                pass
        return res

    def _http(self, endpoint, **params):
        url = self.API + endpoint + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"User-Agent": f"GlassWidgets/{VERSION} ({GITHUB})"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode("utf-8"))

    @staticmethod
    def _has(rec):
        return bool(rec and (rec.get("syncedLyrics") or rec.get("plainLyrics") or rec.get("instrumental")))

    def _fetch(self, title, artist, album, dur):
        try:
            rec = self._http("get", track_name=title, artist_name=artist, album_name=album, duration=dur)
            if self._has(rec):
                return rec
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        try:      # у Spotify название альбома часто отличается от базы — пробуем без него
            rec = self._http("get", track_name=title, artist_name=artist, duration=dur)
            if self._has(rec):
                return rec
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        # запасной путь: поиск; название и исполнитель чистим от «- Remastered», «(feat. …)», второго артиста
        t2 = re.split(r"\s+-\s+", re.sub(r"\s*[\(\[].*?[\)\]]", "", title))[0].strip() or title
        a2 = re.split(r"\s*(?:,|;|&|\bfeat\.?|\bft\.?)\s*", artist)[0].strip() or artist
        for tt, aa in ((title, artist), (t2, a2)):
            try:
                found = [x for x in self._http("search", track_name=tt, artist_name=aa) if self._has(x)]
            except urllib.error.HTTPError:
                found = []
            if not found:
                continue
            found.sort(key=lambda x: (not x.get("syncedLyrics"), abs((x.get("duration") or 0) - dur) if dur else 0))
            for x in found:    # синхронный текст — только от версии трека с той же длительностью
                if x.get("syncedLyrics") and (not dur or abs((x.get("duration") or 0) - dur) <= 6):
                    return x
            plain = [x for x in found if x.get("plainLyrics") or x.get("instrumental")]
            if plain:
                return plain[0]
        return None

    @staticmethod
    def parse(rec):
        empty = {"lines": [], "times": [], "synced": False}
        if not rec:
            return dict(empty, status="none")
        synced = rec.get("syncedLyrics")
        if synced:
            out = []
            for ln in synced.splitlines():
                stamps = re.findall(r"\[(\d+):(\d+(?:\.\d+)?)\]", ln)
                if stamps:
                    text = re.sub(r"\[[^\]]*\]", "", ln).strip()
                    out += [(int(mm) * 60 + float(ss), text) for mm, ss in stamps]
            out.sort(key=lambda x: x[0])
            if out:
                return {"status": "ok", "synced": True, "lines": [t for _, t in out], "times": [t for t, _ in out]}
        plain = rec.get("plainLyrics")
        if plain:
            lines = [ln.strip() for ln in plain.splitlines()]
            while lines and not lines[0]:
                lines.pop(0)
            while lines and not lines[-1]:
                lines.pop()
            if lines:
                return {"status": "ok", "synced": False, "lines": lines, "times": []}
        return dict(empty, status="instr" if rec.get("instrumental") else "none")


# ───────────────────────── Виджет ─────────────────────────
class GlassWidget(QWidget):
    def __init__(self, ctx, data):
        super().__init__()
        self.ctx, self.data, self.kind = ctx, data, data["kind"]
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setMinimumSize(MIN_W, MIN_H)
        self.setMaximumSize(MAX_W, MAX_H)
        self.setGeometry(data["x"], data["y"], *self.clamp(data["w"], data["h"]))
        self._mode, self._hover, self._moved = None, False, 0
        self._target, self._anim = QRect(self.geometry()), None
        self._ck, self._cache, self._cache_key = 0, None, None
        self._closing = False
        self.pomo = {"mode": "work", "run": False, "end": 0, "left": self.pomo_total("work")}
        self._hits, self._tracks, self._seek_preview, self._cover_tap = {}, {}, None, False
        self._art_loaded, self._art_pm, self._art_col, self._sig = None, None, None, None
        self._ly_f, self._ly_t, self._ly_ls, self._ly_anim = 0.0, 0.0, None, False   # анимация прокрутки слов
        if self.kind == "spotify":
            ctx.get_media()
            ctx.get_vol()
            self.setToolTip(tr("Кнопка «Слова» или клик по обложке — слова песни"))
            self._mt = QTimer(self)
            self._mt.timeout.connect(self.media_refresh)
            self._mt.start(250)

    def retranslate(self):
        """Язык сменили: обновляем подсказку и перерисовываем содержимое."""
        if self.kind == "spotify":
            self.setToolTip(tr("Кнопка «Слова» или клик по обложке — слова песни"))
        self._ck += 1
        self._sig = None
        self.update()

    def glide(self, rect, ms=170, curve=QEasingCurve.OutCubic):
        """Плавно переносит/растягивает виджет к rect (вместо мгновенного скачка)."""
        rect = QRect(rect)
        if rect == self._target:
            return
        self._target = rect
        if self._anim is not None:
            self._anim.stop()
        a = QPropertyAnimation(self, b"geometry", self)
        a.setDuration(ms)
        a.setEasingCurve(curve)
        a.setStartValue(self.geometry())
        a.setEndValue(rect)
        a.start()
        self._anim = a

    # --- helpers
    @staticmethod
    def clamp(w, h):
        return max(MIN_W, min(MAX_W, int(w))), max(MIN_H, min(MAX_H, int(h)))

    def snap(self, v):
        g = max(self.ctx.cfg["grid"], 1)
        return int(round(v / g) * g)

    def snap_pos(self, x, y):
        g = max(self.ctx.cfg["grid"], 1)
        o = self.screen().geometry().topLeft()
        return o.x() + round((x - o.x()) / g) * g, o.y() + round((y - o.y()) / g) * g

    def dark(self): return self.ctx.dark
    def fg(self): return QColor(255, 255, 255) if self.dark() else QColor(25, 25, 32)
    def dim(self):
        c = self.fg()
        c.setAlpha(150)
        return c
    def track(self):
        c = self.fg()
        c.setAlpha(45)
        return c

    def col(self, key):
        """Цвет виджета: либо свой, либо общий акцент из настроек."""
        for k, _, hx in ACCENT_CHOICES:
            if k == self.ctx.cfg["accent"] and hx:
                return QColor(hx)
        return QColor(ACCENTS[key])

    # --- нативное стекло
    def apply_native(self):
        hwnd = int(self.winId())
        style = self.ctx.cfg["style"]
        set_noactivate(hwnd)
        survive_show_desktop(hwnd)
        if style == "blur":
            set_accent(hwnd, 3)
            dwm_corners(hwnd, True)
        elif style == "acrylic":
            set_accent(hwnd, 4, 0x50202028 if self.dark() else 0x50F5F0F0)
            dwm_corners(hwnd, True)
        else:
            set_accent(hwnd, 0)
            dwm_corners(hwnd, False)
        send_bottom(hwnd)
        self.update()

    def keep_bottom(self):
        if self._mode is None:
            send_bottom(int(self.winId()))

    def showEvent(self, e):
        super().showEvent(e)
        self.apply_native()
        if IS_WIN and self.ctx.cfg.get("pin_desktop_exp", False) and not is_pinned(int(self.winId())):
            QTimer.singleShot(80, self.pin_now)      # после показа — тогда окно уже полностью создано

    def recreate_native(self):
        """Новое системное окно (HWND): снимает «плащ», наложенный оболочкой при Win+D."""
        if self._closing or self.ctx.hidden or self.ctx.quitting:
            return
        guard_remove(int(self.winId()))
        geo = QRect(self._target)
        self.setWindowFlags(self.windowFlags())
        self.setGeometry(geo)
        self._cache_key = None
        self.show()

    def pin_now(self):
        if self._closing or not self.isVisible() or not self.ctx.cfg.get("pin_desktop_exp", False):
            return
        if pin_to_desktop(int(self.winId())):
            self.apply_native()

    def set_pinned(self, on):
        hwnd = int(self.winId())
        if on:
            pin_to_desktop(hwnd)
        else:
            unpin_from_desktop(hwnd)
        self.apply_native()

    # --- запасной вариант: если окно всё же свернули / скрыли (Win+D и т.п.) — сразу вернуть
    def ensure_visible(self):
        if self._closing:
            return
        if not self.isVisible() or self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
            self.show()
            self.apply_native()

    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self.ensure_visible)
        super().changeEvent(e)

    def hideEvent(self, e):
        super().hideEvent(e)
        if not (self._closing or self.ctx.hidden or self.ctx.quitting):
            QTimer.singleShot(150, self.ensure_visible)

    # --- мышь
    def _in_grip(self, pos):
        return pos.x() > self.width() - 28 and pos.y() > self.height() - 28

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._cover_tap = False
            if self.kind == "spotify" and self.media_press(e):
                return
            if self.ctx.cfg["locked"]:
                self._mode = "click"
            else:
                self._mode = "resize" if self._in_grip(e.position()) else "move"
            self._g0 = e.globalPosition().toPoint()
            self._geo0 = QRect(self._target)
            self._moved = 0

    def mouseMoveEvent(self, e):
        if self._mode is None:
            locked = self.ctx.cfg["locked"]
            grip = not locked and self._in_grip(e.position())
            hand = self.kind == "spotify" and not grip and any(rc.contains(e.position()) for rc in self._hits.values())
            self.setCursor(Qt.SizeFDiagCursor if grip else (Qt.PointingHandCursor if hand else Qt.ArrowCursor))
            return
        if self._mode.startswith("m:"):
            if self._mode[2:] in ("seek", "vol"):
                self.media_slide(self._mode[2:], e.position().x())
            return
        d = e.globalPosition().toPoint() - self._g0
        self._moved = max(self._moved, abs(d.x()) + abs(d.y()))
        if self._mode == "move":
            # при перетаскивании виджет плавно идёт за курсором, к сетке «примагничивается» после отпускания
            if self._anim is not None:
                self._anim.stop()
            nx, ny = self._geo0.x() + d.x(), self._geo0.y() + d.y()
            self.move(nx, ny)
            self._target = QRect(nx, ny, self._geo0.width(), self._geo0.height())
        elif self._mode == "resize":
            w, h = self.clamp(self.snap(self._geo0.width() + d.x()), self.snap(self._geo0.height() + d.y()))
            self.glide(QRect(self._geo0.x(), self._geo0.y(), w, h))

    def mouseReleaseEvent(self, e):
        if self._mode and self._mode.startswith("m:"):
            name, self._mode = self._mode[2:], None
            if name == "seek":
                self.media_seek_commit()
            elif name != "vol" and self._hits.get(name) and self._hits[name].contains(e.position()):
                self.media_action(name)
            return
        if self._mode:
            mode, self._mode = self._mode, None
            if self._moved < 4 and mode != "resize":
                self.on_click()
            elif mode == "move":
                x, y = self.snap_pos(self.x(), self.y())
                self.glide(QRect(x, y, self._target.width(), self._target.height()), 320, QEasingCurve.OutBack)
                self.commit()
            elif mode == "resize":
                self.commit()

    def mouseDoubleClickEvent(self, e):
        if self.kind == "note":
            self.edit_note()

    def commit(self):
        g = self._target
        self.data.update(x=g.x(), y=g.y(), w=g.width(), h=g.height())
        self.ctx.save()
        self.ctx.notify()

    def set_size(self, w, h):
        w, h = self.clamp(w, h)
        self.glide(QRect(self._target.x(), self._target.y(), w, h), 260)
        self.commit()

    def contextMenuEvent(self, e):
        m = QMenu(self)
        if self.kind == "pomodoro":
            m.addAction(tr("Старт / пауза"), self.on_click)
            m.addAction(tr("Сбросить таймер"), self.pomo_reset)
            m.addAction(tr("Сменить: фокус ⇄ перерыв"), self.pomo_switch)
            m.addAction(tr("Длительность…"), self.pomo_settings)
            m.addSeparator()
        elif self.kind == "note":
            m.addAction(tr("Изменить текст…"), self.edit_note)
            m.addSeparator()
        elif self.kind == "spotify" and self.ctx.media and not self.ctx.media.err:
            m.addAction(tr("⏯  Играть / пауза"), self.ctx.media.toggle)
            m.addAction(tr("⏭  Следующий трек"), self.ctx.media.next)
            m.addAction(tr("⏮  Предыдущий трек"), self.ctx.media.prev)
            m.addSeparator()
        if self.kind == "spotify":
            a = m.addAction(tr("🎤  Слова песни"))
            a.setCheckable(True)
            a.setChecked(bool(self.data.get("lyrics")))
            a.triggered.connect(lambda _=False: self.toggle_lyrics())
        sm = m.addMenu(tr("Размер"))
        for name, (w, h) in (("Маленький 160×160", (160, 160)), ("Широкий 340×160", (340, 160)),
                             ("Средний 340×340", (340, 340)), ("Высокий 200×400", (200, 400)),
                             ("Максимум 500×1000", (500, 1000))):
            sm.addAction(tr(name), lambda w=w, h=h: self.set_size(w, h))
        m.addSeparator()
        m.addAction(tr("Удалить виджет"), lambda: self.ctx.remove(self.data["id"]))
        m.exec(e.globalPos())

    # --- Pomodoro / заметка
    def pomo_total(self, mode=None):
        mode = mode or self.pomo["mode"]
        return (self.data.get("work", 25) if mode == "work" else self.data.get("brk", 5)) * 60

    def pomo_left(self):
        return max(0, self.pomo["end"] - time.time()) if self.pomo["run"] else self.pomo["left"]

    def on_click(self):
        if self.kind == "spotify" and self._cover_tap:
            self.toggle_lyrics()
            return
        if self.kind != "pomodoro":
            return
        s = self.pomo
        if s["run"]:
            s["left"], s["run"] = self.pomo_left(), False
        else:
            s["run"], s["end"] = True, time.time() + s["left"]
        self._ck += 1
        self.update()

    def pomo_reset(self):
        self.pomo.update(run=False, left=self.pomo_total())
        self._ck += 1
        self.update()

    def pomo_switch(self):
        self.pomo["mode"] = "break" if self.pomo["mode"] == "work" else "work"
        self.pomo_reset()

    def pomo_settings(self):
        w, ok = QInputDialog.getInt(None, "Pomodoro", tr("Фокус, минут:"), self.data.get("work", 25), 1, 180)
        if ok:
            self.data["work"] = w
        b, ok = QInputDialog.getInt(None, "Pomodoro", tr("Перерыв, минут:"), self.data.get("brk", 5), 1, 60)
        if ok:
            self.data["brk"] = b
        self.ctx.save()
        self.pomo_reset()

    def edit_note(self):
        t, ok = QInputDialog.getMultiLineText(None, tr("Заметка"), tr("Текст заметки:"), self.data.get("text", ""))
        if ok:
            self.data["text"] = t
            self.ctx.save()
            self._ck += 1
            self.update()

    def tick(self):
        self._ck += 1
        s = self.pomo
        if self.kind == "pomodoro" and s["run"] and self.pomo_left() <= 0:
            was_work = s["mode"] == "work"
            s["mode"] = "break" if was_work else "work"
            s.update(run=False, left=self.pomo_total())
            QApplication.beep()
            if self.ctx.tray:
                self.ctx.tray.showMessage("Pomodoro", tr("Время отдохнуть! 🌿") if was_work else tr("Пора работать! 🍅"))

    # --- отрисовка
    def draw_cached(self, p, w, h, pad):
        """Содержимое рисуется в картинку один раз в секунду; при перетаскивании берётся готовая."""
        dpr = self.devicePixelRatioF()
        key = (w, h, round(pad, 1), self._ck, self.ctx.dark, self.ctx.cfg["accent"], dpr)
        if self._cache_key != key:
            pm = QPixmap(max(int(w * dpr), 1), max(int(h * dpr), 1))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            q = QPainter(pm)
            q.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
            getattr(self, "draw_" + self.kind)(q, QRectF(pad, pad, w - 2 * pad, h - 2 * pad))
            q.end()
            self._cache, self._cache_key = pm, key
            if self._ly_anim:             # слова ещё «едут» — перерисуем в следующем кадре (~30 к/с)
                self._ly_anim = False
                self._ck += 1
                QTimer.singleShot(30, self.update)
        p.drawPixmap(0, 0, self._cache)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        cfg, style, dark = self.ctx.cfg, self.ctx.cfg["style"], self.dark()
        w, h = self.width(), self.height()
        rad = min(cfg["radius"] if style in ("frosted", "clear", "solid") else 8, min(w, h) / 2)
        r = QRectF(0.5, 0.5, w - 1, h - 1)
        path = QPainterPath()
        path.addRoundedRect(r, rad, rad)

        tint = cfg["tint"] / 100
        k_top, k_bot = {"frosted": (0.85, 1.15), "blur": (0.6, 0.9), "acrylic": (0.3, 0.5),
                        "clear": (0.25, 0.45), "solid": (0, 0)}[style]

        if style == "frosted":
            geo = self.screen().geometry()
            pm = self.ctx.wall.get(self.screen(), cfg["blur"])
            if pm:
                t = QTransform()
                t.translate(-(self.x() - geo.x()), -(self.y() - geo.y()))
                t.scale(geo.width() / pm.width(), geo.height() / pm.height())
                br = QBrush(pm)
                br.setTransform(t)
                p.fillPath(path, br)
            else:
                k_top, k_bot = 1.6, 1.9
        if style == "solid":
            p.fillPath(path, QColor(30, 31, 42) if dark else QColor(244, 246, 251))
        else:
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            ca, cb = (QColor(80, 84, 104), QColor(14, 14, 24)) if dark else (QColor(255, 255, 255), QColor(222, 228, 242))
            ca.setAlpha(min(255, int(255 * tint * k_top)))
            cb.setAlpha(min(255, int(255 * tint * k_bot)))
            g.setColorAt(0, ca)
            g.setColorAt(1, cb)
            p.fillPath(path, g)

        # «стеклянная» кромка: светлая сверху, почти невидимая снизу
        bg = QLinearGradient(r.topLeft(), r.bottomRight())
        bg.setColorAt(0, QColor(255, 255, 255, 150 if dark else 230))
        bg.setColorAt(0.5, QColor(255, 255, 255, 30 if dark else 90))
        bg.setColorAt(1, QColor(255, 255, 255, 70 if dark else 150))
        p.setPen(QPen(QBrush(bg), 1.3))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        pad = max(12, min(w, h) * 0.08, rad * 0.55)
        self.draw_cached(p, w, h, pad)

        if self._hover and not cfg["locked"]:
            p.setPen(QPen(self.dim(), 2, Qt.SolidLine, Qt.RoundCap))
            off = min(rad * 0.4, 10)
            for i in (6, 12, 18):
                p.drawLine(QPointF(w - i - 4 - off, h - 6 - off), QPointF(w - 6 - off, h - i - 4 - off))
        p.end()

    def title(self, p, r, text):
        th = max(14, min(22, r.height() * 0.13))
        fit_text(p, text, QRectF(r.x(), r.y(), r.width(), th), self.dim(), th,
                 QFont.DemiBold, Qt.AlignLeft | Qt.AlignVCenter)
        return th + 4

    def rows(self, p, rect, lines):
        rh = 24
        n = int(rect.height() // rh)
        for i, (k, v) in enumerate(lines[:max(n, 0)]):
            y = rect.y() + i * rh
            fit_text(p, k, QRectF(rect.x(), y, rect.width() * 0.45, rh), self.dim(), 14,
                     QFont.Medium, Qt.AlignLeft | Qt.AlignVCenter)
            fit_text(p, v, QRectF(rect.x() + rect.width() * 0.45, y, rect.width() * 0.55, rh), self.fg(),
                     14, QFont.DemiBold, Qt.AlignRight | Qt.AlignVCenter)

    def card(self, p, r, title, frac, big, sub, color, hist=None, hmax=100, lines=()):
        off = self.title(p, r, title)
        body = QRectF(r.x(), r.y() + off, r.width(), r.height() - off)
        subh = 22 if sub else 0
        side = max(min(body.width(), body.height() - subh), 20)
        extra = body.height() - subh - side
        top = body.y() if extra > 60 else body.y() + max(extra, 0) / 2
        rr = QRectF(body.x() + (body.width() - side) / 2, top, side, side)
        ring(p, rr, frac, QColor(color), self.track(), side * 0.11)
        inner = rr.adjusted(side * .2, side * .3, -side * .2, -side * .3)
        fit_text(p, big, inner, self.fg(), side * 0.3, QFont.Bold)
        if sub:
            fit_text(p, sub, QRectF(body.x(), rr.bottom() + 2, body.width(), subh), self.dim(), 15, QFont.Medium)
        if extra > 60:
            rest = QRectF(body.x(), rr.bottom() + subh + 10, body.width(), body.bottom() - rr.bottom() - subh - 10)
            if hist is not None and rest.height() > 40:
                gh = min(rest.height() * (0.55 if lines else 1), 160)
                spark(p, QRectF(rest.x(), rest.y(), rest.width(), gh), hist, color, hmax)
                rest.setTop(rest.top() + gh + 10)
            if lines:
                self.rows(p, rest, list(lines))

    # --- виджеты
    def draw_clock(self, p, r):
        now = datetime.datetime.now()
        t = now.strftime("%H:%M:%S" if r.width() >= 230 else "%H:%M")
        date = fmt_date(now)
        wd = cal("days")[now.weekday()].capitalize()
        if r.height() >= 120:
            fit_text(p, t, QRectF(r.x(), r.y(), r.width(), r.height() * 0.58), self.fg(), 400, QFont.Bold)
            lh = r.height() * 0.2
            fit_text(p, wd, QRectF(r.x(), r.y() + r.height() * 0.6, r.width(), lh), self.fg(), 40, QFont.DemiBold)
            fit_text(p, date, QRectF(r.x(), r.y() + r.height() * 0.6 + lh, r.width(), lh), self.dim(), 36, QFont.Medium)
        else:
            fit_text(p, t, QRectF(r.x(), r.y(), r.width(), r.height() * 0.65), self.fg(), 400, QFont.Bold)
            fit_text(p, f"{wd}, {date}", QRectF(r.x(), r.y() + r.height() * 0.65, r.width(), r.height() * 0.35),
                     self.dim(), 30, QFont.Medium)

    def draw_analog(self, p, r):
        now = datetime.datetime.now()
        date_h = 30 if r.height() > r.width() * 1.15 else 0
        side = min(r.width(), r.height() - date_h)
        c = QPointF(r.center().x(), r.y() + side / 2 if date_h else r.center().y())
        R = side / 2
        accent = self.col("orange")
        p.setPen(QPen(self.track(), max(1.5, R * 0.03)))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c, R, R)
        for i in range(60):
            a = math.radians(i * 6)
            big = i % 5 == 0
            l = R * (0.13 if big else 0.06)
            s, co = math.sin(a), -math.cos(a)
            p.setPen(QPen(self.fg() if big else self.dim(), 2.2 if big else 1, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(c.x() + (R * .9 - l) * s, c.y() + (R * .9 - l) * co),
                       QPointF(c.x() + R * .9 * s, c.y() + R * .9 * co))

        def hand(angle, length, width, color):
            p.save()
            p.translate(c)
            p.rotate(angle)
            p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(0, R * 0.1), QPointF(0, -length))
            p.restore()
        hand((now.hour % 12 + now.minute / 60) * 30, R * 0.5, max(3, R * 0.07), self.fg())
        hand((now.minute + now.second / 60) * 6, R * 0.75, max(2.5, R * 0.05), self.fg())
        hand(now.second * 6, R * 0.82, max(1.5, R * 0.025), accent)
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        p.drawEllipse(c, R * 0.05, R * 0.05)
        if date_h:
            fit_text(p, f"{cal('days_short')[now.weekday()]}, {fmt_date(now, True)}",
                     QRectF(r.x(), r.bottom() - date_h, r.width(), date_h), self.dim(), 18, QFont.Medium)

    def draw_battery(self, p, r):
        b = self.ctx.stats.battery
        if b is None:
            return self.card(p, r, tr("Батарея"), 1.0, "AC", tr("Питание от сети"), self.col("battery"),
                             lines=[(tr("Статус"), tr("Нет батареи"))])
        pct = b.percent
        color = QColor(ACCENTS["red"]) if pct <= 20 and not b.power_plugged else self.col("battery")
        if b.power_plugged:
            sub, left = tr("Заряжается ⚡") if pct < 100 else tr("Заряжена"), "—"
        else:
            sub = tr("От батареи")
            left = fmt_dur(b.secsleft) if b.secsleft and b.secsleft > 0 else "—"
        self.card(p, r, tr("Батарея"), pct / 100, f"{pct:.0f}%", sub, color,
                  lines=[(tr("Статус"), tr("От сети") if b.power_plugged else tr("От батареи")), (tr("Осталось"), left)])

    def draw_cpu(self, p, r):
        s = self.ctx.stats
        freq = s.freq
        self.card(p, r, tr("Процессор"), s.cpu / 100, f"{s.cpu:.0f}%", f"{psutil.cpu_count()} {tr('потоков')}",
                  self.col("cpu"), s.cpu_hist, 100, [(tr("Частота"), freq), (tr("Процессы"), str(s.procs))])

    def draw_ram(self, p, r):
        s, m = self.ctx.stats, self.ctx.stats.ram
        self.card(p, r, tr("Память"), m.percent / 100, f"{m.percent:.0f}%",
                  f"{m.used / 2**30:.1f} / {m.total / 2**30:.1f} {tr('ГБ')}", self.col("ram"), s.ram_hist, 100,
                  [(tr("Занято"), fmt_bytes(m.used)), (tr("Свободно"), fmt_bytes(m.available))])

    def draw_disk(self, p, r):
        d = self.ctx.stats.disk
        if d is None:
            return self.card(p, r, tr("Диск"), 0, "—", "", self.col("disk"))
        name = os.environ.get("SystemDrive", "C:")
        self.card(p, r, f"{tr('Диск')} {name}", d.percent / 100, f"{d.percent:.0f}%",
                  f"{tr('свободно')} {d.free / 2**30:.0f} {tr('ГБ')}", self.col("disk"),
                  lines=[(tr("Занято"), fmt_bytes(d.used)), (tr("Свободно"), fmt_bytes(d.free)),
                         (tr("Всего"), fmt_bytes(d.total))])

    def draw_net(self, p, r):
        s = self.ctx.stats
        y = r.y() + self.title(p, r, tr("Сеть"))
        graph = r.bottom() - y > 120
        rh = 34 if graph else (r.bottom() - y) / 2
        cd, cu = self.col("net_d"), self.col("net_u")
        for i, (arrow, val, col) in enumerate((("↓", s.down, cd), ("↑", s.up, cu))):
            row = QRectF(r.x(), y + i * rh, r.width(), rh)
            fit_text(p, arrow, QRectF(row.x(), row.y(), rh, rh), col, rh * 0.8, QFont.Bold)
            fit_text(p, fmt_bytes(val) + tr("/с"), QRectF(row.x() + rh, row.y(), row.width() - rh, rh),
                     self.fg(), rh * 0.8, QFont.DemiBold, Qt.AlignLeft | Qt.AlignVCenter)
        if graph:
            gy = y + 2 * rh + 8
            g = QRectF(r.x(), gy, r.width(), r.bottom() - gy)
            mx = max(max(s.down_hist), max(s.up_hist), 10240)
            spark(p, g, s.down_hist, cd, mx)
            spark(p, g, s.up_hist, cu, mx)

    def draw_system(self, p, r):
        s = self.ctx.stats
        y = r.y() + self.title(p, r, tr("Система"))
        lines = [(tr("ПК"), platform.node()), (tr("ОС"), win_name()), (tr("Процессор"), self.ctx.cpu_name),
                 (tr("Работает"), fmt_dur(s.uptime)), (tr("Процессы"), str(s.procs)),
                 (tr("Ядер"), f"{psutil.cpu_count(logical=False) or '?'} / {psutil.cpu_count()}")]
        self.rows(p, QRectF(r.x(), y + 4, r.width(), r.bottom() - y - 4), lines)

    def draw_calendar(self, p, r):
        now = datetime.datetime.now()
        th = r.height() * 0.13
        fit_text(p, f"{cal('months')[now.month - 1]} {now.year}", QRectF(r.x(), r.y(), r.width(), th),
                 self.fg(), 40, QFont.Bold, Qt.AlignLeft | Qt.AlignVCenter)
        weeks = calendar.monthcalendar(now.year, now.month)
        cw = r.width() / 7
        top = r.y() + th + 4
        rh = (r.bottom() - top) / 7
        px = int(min(cw, rh) * 0.45)
        for i, d in enumerate(cal("days_short")):
            p.setFont(mkfont(px * 0.85, QFont.Medium))
            p.setPen(self.dim())
            p.drawText(QRectF(r.x() + i * cw, top, cw, rh), int(Qt.AlignCenter), d)
        for wi, week in enumerate(weeks):
            for di, day in enumerate(week):
                if not day:
                    continue
                cell = QRectF(r.x() + di * cw, top + (wi + 1) * rh, cw, rh)
                today = day == now.day
                if today:
                    p.setPen(Qt.NoPen)
                    p.setBrush(self.col("red"))
                    s = min(cw, rh) * 0.9
                    p.drawEllipse(cell.center(), s / 2, s / 2)
                p.setFont(mkfont(px, QFont.Bold if today else QFont.Medium))
                p.setPen(QColor(255, 255, 255) if today else (self.dim() if di >= 5 else self.fg()))
                p.drawText(cell, int(Qt.AlignCenter), str(day))

    def draw_pomodoro(self, p, r):
        s = self.pomo
        left, total = self.pomo_left(), self.pomo_total()
        work = s["mode"] == "work"
        m, sec = divmod(int(math.ceil(left)), 60)
        sub = tr("идёт…") if s["run"] else (tr("клик — старт") if left >= total - 1 else tr("пауза"))
        color = self.col("red") if work else self.col("battery")
        self.card(p, r, tr("Фокус 🍅") if work else tr("Перерыв 🌿"), 1 - left / total if total else 0,
                  f"{m:02d}:{sec:02d}", sub, color)

    def draw_note(self, p, r):
        accent = self.col("orange")
        off = self.title(p, r, tr("Заметка"))
        p.setPen(Qt.NoPen)
        p.setBrush(accent)
        p.drawRoundedRect(QRectF(r.x(), r.y() + off, 4, r.height() - off), 2, 2)
        text = self.data.get("text") or tr("Двойной клик — изменить заметку")
        px = max(13, min(r.width(), r.height()) * 0.1)
        p.setFont(mkfont(px, QFont.Medium))
        p.setPen(self.fg() if self.data.get("text") else self.dim())
        p.drawText(QRectF(r.x() + 14, r.y() + off, r.width() - 14, r.height() - off),
                   int(Qt.TextWordWrap | Qt.AlignTop | Qt.AlignLeft), text)

    def draw_progress(self, p, r):
        now = datetime.datetime.now()
        day = (now.hour * 3600 + now.minute * 60 + now.second) / 86400
        week = (now.weekday() + day) / 7
        month = (now.day - 1 + day) / calendar.monthrange(now.year, now.month)[1]
        year = (now.timetuple().tm_yday - 1 + day) / (366 if calendar.isleap(now.year) else 365)
        items = [(tr("День"), day, "cpu"), (tr("Неделя"), week, "ram"), (tr("Месяц"), month, "disk"), (str(now.year), year, "battery")]
        y = r.y() + self.title(p, r, tr("Прогресс"))
        rh = (r.bottom() - y) / len(items)
        for i, (name, v, key) in enumerate(items):
            top = y + i * rh
            lh = rh * 0.5
            fit_text(p, name, QRectF(r.x(), top, r.width() * 0.6, lh), self.fg(), 20, QFont.DemiBold,
                     Qt.AlignLeft | Qt.AlignVCenter)
            fit_text(p, f"{v * 100:.1f}%", QRectF(r.x() + r.width() * 0.6, top, r.width() * 0.4, lh), self.dim(),
                     18, QFont.Medium, Qt.AlignRight | Qt.AlignVCenter)
            bh = max(6.0, rh * 0.2)
            bar = QRectF(r.x(), top + lh + 2, r.width(), bh)
            p.setPen(Qt.NoPen)
            p.setBrush(self.track())
            p.drawRoundedRect(bar, bh / 2, bh / 2)
            p.setBrush(self.col(key))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(bh, bar.width() * v), bh), bh / 2, bh / 2)


    # --- Spotify
    def wheelEvent(self, e):
        v = self.ctx.vol if self.kind == "spotify" else None
        if v is None or v.err:
            return super().wheelEvent(e)
        cur = v.vol if v.vol is not None else 0.5
        v.set(cur + (0.05 if e.angleDelta().y() > 0 else -0.05))
        self._ck += 1
        self.update()

    def media_press(self, e):
        pos = e.position()
        if not self.ctx.cfg["locked"] and self._in_grip(pos):
            return False
        for name, rect in self._hits.items():
            if rect.contains(pos):
                if name == "cover":       # обложка: перетаскивание как обычно, а короткий клик — слова песни
                    self._cover_tap = True
                    return False
                self._mode, self._moved, self._g0 = "m:" + name, 0, e.globalPosition().toPoint()
                if name in ("seek", "vol"):
                    self.media_slide(name, pos.x())
                return True
        return False

    def media_slide(self, name, x):
        t = self._tracks.get(name)
        if not t:
            return
        f = min(1.0, max(0.0, (x - t.x()) / max(t.width(), 1.0)))
        if name == "seek":
            self._seek_preview = f
        elif self.ctx.vol:
            self.ctx.vol.set(f)
        self._ck += 1
        self.update()

    def media_seek_commit(self):
        f, self._seek_preview = self._seek_preview, None
        m = self.ctx.media
        dur = m.state.get("dur", 0) if m else 0
        if f is not None and dur:
            m.seek(f * dur)
        self._ck += 1
        self.update()

    def media_action(self, name):
        m = self.ctx.media
        if name == "install":
            self.install_media()
        elif name == "lyrics":
            self.toggle_lyrics()
        elif m:
            {"prev": m.prev, "play": m.toggle, "next": m.next}[name]()
            self._ck += 1
            self.update()

    def media_refresh(self):
        c = self.ctx
        if c.paused or c.hidden or not self.isVisible() or self._mode is not None:
            return
        m, v = c.media, c.vol
        st = m.state if m else {}
        has = st.get("has")
        ly = None
        if has and self.data.get("lyrics") and c.lyrics:
            ls = c.lyrics.state
            ly = (ls.get("status"), self.lyric_idx(ls, m.pos_now(st), st.get("dur", 0.0)))
        sig = (ly, st.get("title"), st.get("playing"), st.get("art_id"), has, int(m.pos_now(st)) if has else 0,
               None if v is None or v.vol is None else round(v.vol, 2), m.err if m else None, st.get("error"))
        if sig != self._sig:
            self._sig = sig
            self._ck += 1
            self.update()

    def install_media(self):
        if getattr(sys, "frozen", False):
            QMessageBox.information(None, "Spotify", tr("В этой сборке exe нет компонентов для Spotify-виджета.\n"
                                                        "Пересобери exe (build_exe.bat) или запусти приложение из исходников."))
            return
        if QMessageBox.question(None, tr("Spotify-виджет"),
                                tr("Нужно один раз установить компоненты (winrt, pycaw — несколько МБ).\n\nУстановить сейчас?")
                                ) != QMessageBox.Yes:
            return
        proc = QProcess(self)
        self._pip = proc

        def done(code, _status):
            if code == 0:
                msg = tr("Готово! Закрой Glass Widgets (трей → Выход) и запусти снова.")
            else:
                msg = tr("Не удалось установить:\n") + bytes(proc.readAllStandardError()).decode("utf-8", "ignore")[-600:]
            QMessageBox.information(None, tr("Spotify-виджет"), msg)
        proc.finished.connect(done)
        proc.start(sys.executable, ["-m", "pip", "install", "--user", "--disable-pip-version-check"] + MEDIA_PACKAGES)

    def _cover(self, st):
        aid = st.get("art_id")
        if aid != self._art_loaded:
            self._art_loaded, self._art_pm, self._art_col = aid, None, None
            data = st.get("art")
            if data:
                q = QPixmap()
                if q.loadFromData(data):
                    img = q.toImage().scaled(32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                    img = img.scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                    c = img.pixelColor(0, 0)
                    h, sat, val, _ = c.getHsv()
                    c.setHsv(max(h, 0), max(sat, 90) if sat > 25 else sat, max(val, 190))
                    self._art_pm, self._art_col = q, c
        return self._art_pm

    def _cover_box(self, p, rect, pm, accent):
        rad = rect.width() * 0.12
        path = QPainterPath()
        path.addRoundedRect(rect, rad, rad)
        if pm is None:
            g = QLinearGradient(rect.topLeft(), rect.bottomRight())
            c1, c2 = QColor(accent), QColor(accent)
            c1.setAlpha(210)
            c2.setAlpha(90)
            g.setColorAt(0, c1)
            g.setColorAt(1, c2)
            p.fillPath(path, g)
            fit_text(p, "♪", rect, QColor(255, 255, 255, 235), rect.height() * 0.55, QFont.Bold)
        else:
            sq = min(pm.width(), pm.height())
            src = QRectF((pm.width() - sq) / 2, (pm.height() - sq) / 2, sq, sq)
            p.save()
            p.setClipPath(path)
            p.drawPixmap(rect, pm, src)
            p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 50 if self.dark() else 100), 1))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _lyr_metrics(self, h, with_label):
        """Размеры кнопки «Слова» высотой h: (шрифт, размер значка, ширина, ширина подписи)."""
        f = mkfont(h * 0.44, QFont.DemiBold)
        icon = h * 0.46
        if not with_label:
            return f, icon, h, 0.0
        tw = QFontMetrics(f).horizontalAdvance(tr("Слова")) + 2
        return f, icon, h * 0.64 + icon + h * 0.2 + tw, tw

    def _lyrics_button(self, p, rc, active, with_label):
        """Кнопка «слова песни»: значок из трёх строчек (+ подпись). Зелёная — слова включены."""
        h = rc.height()
        f, icon, _, tw = self._lyr_metrics(h, with_label)
        if active:
            bg, fg = QColor(29, 185, 84, 235), QColor(255, 255, 255, 245)
        else:
            bg = self.fg()
            bg.setAlpha(40 if self.dark() else 32)
            fg = self.fg()
            fg.setAlpha(225)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rc, h / 2, h / 2)
        x0 = rc.x() + (h * 0.32 if with_label else (rc.width() - icon) / 2)
        p.setPen(QPen(fg, max(1.4, h * 0.075), Qt.SolidLine, Qt.RoundCap))
        for i, k in enumerate((1.0, 0.62, 0.86)):        # три строчки текста разной длины
            y = rc.center().y() + (i - 1) * icon * 0.36
            p.drawLine(QPointF(x0, y), QPointF(x0 + icon * k, y))
        if with_label:
            p.setFont(f)
            p.setPen(fg)
            p.drawText(QRectF(x0 + icon + h * 0.2, rc.y(), tw + 4, h), int(Qt.AlignLeft | Qt.AlignVCenter), tr("Слова"))
        self._hits["lyrics"] = rc.adjusted(-3, -2, 3, 2)

    def _volume_row(self, p, vr, vol, right_pad=0.0):
        """Строка громкости: значок динамика и ползунок. Общая для обычного режима и режима слов."""
        self._speaker(p, QRectF(vr.x(), vr.y(), 16, 16), vol)
        trk = QRectF(vr.x() + 24, vr.center().y() - 2, max(10.0, vr.width() - 24 - 18 - right_pad), 4)
        p.setPen(Qt.NoPen)
        p.setBrush(self.track())
        p.drawRoundedRect(trk, 2, 2)
        c = self.fg()
        c.setAlpha(210)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(trk.x(), trk.y(), max(4.0, trk.width() * vol), 4), 2, 2)
        p.drawEllipse(QPointF(trk.x() + trk.width() * vol, trk.center().y()), 5, 5)
        self._tracks["vol"] = trk
        self._hits["vol"] = QRectF(trk.x() - 6, vr.y() - 4, trk.width() + 12, vr.height() + 8)

    def _txt(self, p, text, rect, color, px, weight):
        f = mkfont(px, weight)
        p.setFont(f)
        p.setPen(color)
        p.drawText(rect, int(Qt.AlignLeft | Qt.AlignVCenter), QFontMetrics(f).elidedText(text, Qt.ElideRight, int(rect.width())))

    @staticmethod
    def _mmss(t):
        t = int(max(t, 0))
        return f"{t // 60}:{t % 60:02d}"

    def _spotify_idle(self, p, r, accent, err, detail):
        side = max(min(r.width() * 0.45, r.height() * 0.5, 100), 24)
        art = QRectF(r.x() + (r.width() - side) / 2, r.y() + max(r.height() * 0.06, 0), side, side)
        self._cover_box(p, art, None, accent)
        if err == "deps":
            a, b = tr("Нужны компоненты"), tr("Нажми, чтобы установить")
            self._hits["install"] = QRectF(r)
        elif err == "nowin":
            a, b = tr("Только для Windows"), ""
        elif err or detail:
            a, b = tr("Ошибка"), (err or detail)[:70]
        else:
            a, b = tr("Spotify не запущен"), tr("Включи музыку — виджет подхватит")
        top = art.bottom() + 8
        room = r.bottom() - top
        fit_text(p, a, QRectF(r.x(), top, r.width(), max(room * 0.5, 14)), self.fg(), 20, QFont.DemiBold)
        if b:
            fit_text(p, b, QRectF(r.x(), top + max(room * 0.5, 14), r.width(), max(room * 0.4, 12)), self.dim(), 15, QFont.Medium)

    def _glyph(self, p, kind, c, size, color):
        """Иконки плеера, нарисованные фигурами (не зависят от шрифтов)."""
        s = size / 2
        p.setPen(Qt.NoPen)
        p.setBrush(color)
        if kind == "play":
            p.drawPolygon(QPolygonF([QPointF(c.x() - s * 0.6, c.y() - s), QPointF(c.x() - s * 0.6, c.y() + s),
                                     QPointF(c.x() + s, c.y())]))
        elif kind == "pause":
            w = s * 0.6
            p.drawRoundedRect(QRectF(c.x() - s * 0.85, c.y() - s, w, s * 2), 1.5, 1.5)
            p.drawRoundedRect(QRectF(c.x() + s * 0.85 - w, c.y() - s, w, s * 2), 1.5, 1.5)
        else:       # «следующий» рисуем как есть, «предыдущий» — зеркально
            p.save()
            p.translate(c)
            p.scale(1 if kind == "next" else -1, 1)
            p.drawPolygon(QPolygonF([QPointF(-s * 0.9, -s * 0.85), QPointF(-s * 0.9, s * 0.85), QPointF(s * 0.5, 0)]))
            p.drawRoundedRect(QRectF(s * 0.62, -s * 0.85, s * 0.3, s * 1.7), 1.2, 1.2)
            p.restore()

    def _speaker(self, p, rc, vol):
        x, y, k = rc.x(), rc.y(), rc.height() / 16
        col = self.dim()
        p.setPen(Qt.NoPen)
        p.setBrush(col)
        p.drawPolygon(QPolygonF([QPointF(x + 1 * k, y + 6 * k), QPointF(x + 4.5 * k, y + 6 * k), QPointF(x + 9 * k, y + 2.5 * k),
                                 QPointF(x + 9 * k, y + 13.5 * k), QPointF(x + 4.5 * k, y + 10 * k), QPointF(x + 1 * k, y + 10 * k)]))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(col, 1.4 * k, Qt.SolidLine, Qt.RoundCap))
        if vol <= 0.01:
            p.drawLine(QPointF(x + 11 * k, y + 5.5 * k), QPointF(x + 15 * k, y + 10.5 * k))
            p.drawLine(QPointF(x + 15 * k, y + 5.5 * k), QPointF(x + 11 * k, y + 10.5 * k))
        else:
            p.drawArc(QRectF(x + 8 * k, y + 4.5 * k, 5 * k, 7 * k), -50 * 16, 100 * 16)
            if vol > 0.5:
                p.drawArc(QRectF(x + 6 * k, y + 1.5 * k, 10 * k, 13 * k), -50 * 16, 100 * 16)

    def draw_spotify(self, p, r):
        self._hits, self._tracks = {}, {}
        m, v = self.ctx.media, self.ctx.vol
        st = m.state if m else {}
        accent = self.col("spotify")
        err = (m.err if m else "nowin")
        if not err and v is not None and v.err == "deps":
            err = "deps"
        if err or not st.get("has"):
            return self._spotify_idle(p, r, accent, err, st.get("error"))
        pm = self._cover(st)
        if pm is not None and self.ctx.cfg["accent"] == "auto" and self._art_col is not None:
            accent = self._art_col
        if self.data.get("lyrics"):
            return self._draw_lyrics(p, r, st, pm, accent)

        if r.width() >= r.height() * 1.3:            # широкий: обложка слева, всё остальное справа
            side = min(r.height(), r.width() * 0.42)
            art = QRectF(r.x(), r.y() + (r.height() - side) / 2, side, side)
            info = QRectF(art.right() + 14, r.y(), r.right() - art.right() - 14, r.height())
        else:                                         # высокий: обложка сверху
            side = min(r.width(), r.height() * 0.5)
            art = QRectF(r.x() + (r.width() - side) / 2, r.y(), side, side)
            info = QRectF(r.x(), art.bottom() + 12, r.width(), r.bottom() - art.bottom() - 12)
        self._cover_box(p, art, pm, accent)
        self._hits["cover"] = QRectF(art)

        H = info.height()
        th = max(14.0, min(26.0, H * 0.16))
        ah = th * 0.78
        bh = max(26.0, min(44.0, H * 0.24))
        vol = None if (v is None or v.err) else v.vol
        need = th + ah + 6 + bh + 8
        show_bar = H >= need + 22
        show_time = H >= need + 36
        show_vol = vol is not None and H >= need + (60 if show_time else 46)

        lw = 0.0                                         # кнопка «Слова» — справа в строке названия
        if info.width() >= 110:
            lh = max(22.0, min(28.0, th * 1.05))
            with_label = info.width() >= 190
            lw = self._lyr_metrics(lh, with_label)[2]
            self._lyrics_button(p, QRectF(info.right() - lw, info.y(), lw, lh), False, with_label)
            lw += 8
        tw = info.width() - lw
        self._txt(p, st["title"] or "—", QRectF(info.x(), info.y(), tw, th), self.fg(), th * 0.82, QFont.Bold)
        self._txt(p, st["artist"] or st.get("album", ""), QRectF(info.x(), info.y() + th + 2, tw, ah),
                  self.dim(), ah * 0.8, QFont.Medium)

        y = info.bottom()
        vr = None
        if show_vol:
            vr = QRectF(info.x(), y - 16, info.width(), 16)
            y -= 24
        cr = QRectF(info.x(), y - bh, info.width(), bh)
        y -= bh + 8
        self._progress(p, st, info.x(), info.width(), y, show_bar, show_time, accent)

        cx, cy = cr.center().x(), cr.center().y()
        d = min(info.width() / 3, bh * 1.6)
        hb = QRectF(0, 0, bh, bh)
        for name, off in (("prev", -d), ("next", d)):
            c = QPointF(cx + off, cy)
            self._glyph(p, name, c, bh * 0.42, self.fg())
            hb.moveCenter(c)
            self._hits[name] = QRectF(hb)
        circ = QRectF(0, 0, bh, bh)
        circ.moveCenter(QPointF(cx, cy))
        p.setPen(Qt.NoPen)
        p.setBrush(self.fg())
        p.drawEllipse(circ)
        self._glyph(p, "pause" if st.get("playing") else "play", circ.center(), bh * 0.36,
                    QColor(20, 20, 28) if self.dark() else QColor(255, 255, 255))
        self._hits["play"] = QRectF(circ)

        if vr is not None:
            self._volume_row(p, vr, vol)


    # --- слова песни
    def toggle_lyrics(self):
        if not self.data.get("lyrics") and not self.ctx.cfg.get("lyrics_ok"):
            if QMessageBox.question(None, tr("Слова песни"),
                                    tr("Чтобы найти слова, название трека и исполнитель отправляются на открытый сервис "
                                       "lrclib.net (без логина, больше ничего не передаётся).\n\nВключить?")) != QMessageBox.Yes:
                return
            self.ctx.cfg["lyrics_ok"] = True
        self.data["lyrics"] = not self.data.get("lyrics", False)
        self.ctx.save()
        self._ck += 1
        self.update()

    @staticmethod
    def lyric_idx(ls, pos, dur):
        """Номер текущей строки (-1 — песня ещё не началась / слов нет)."""
        if ls.get("status") != "ok" or not ls["lines"]:
            return -1
        if ls["synced"]:
            return bisect.bisect_right(ls["times"], pos + 0.25) - 1
        n = len(ls["lines"])      # текст без таймкодов: прокручиваем примерно по доле трека
        return min(n - 1, int(pos / dur * n)) if dur else 0

    def _progress(self, p, st, x, w, y, show_bar, show_time, accent):
        """Полоса перемотки с таймингами; y — нижняя граница. Возвращает верхнюю границу блока."""
        dur, pos = st.get("dur", 0.0), MediaBridge.pos_now(st)
        if self._seek_preview is not None and dur:
            pos = self._seek_preview * dur
        if not show_bar:
            return y
        if show_time:
            tr = QRectF(x, y - 14, w, 14)
            y -= 14
            p.setFont(mkfont(12, QFont.Medium))
            p.setPen(self.dim())
            p.drawText(tr, int(Qt.AlignLeft | Qt.AlignVCenter), self._mmss(pos))
            if dur:
                p.drawText(tr, int(Qt.AlignRight | Qt.AlignVCenter), self._mmss(dur))
        br = QRectF(x, y - 16, w, 16)
        bar = QRectF(br.x(), br.center().y() - 3, br.width(), 6)
        p.setPen(Qt.NoPen)
        p.setBrush(self.track())
        p.drawRoundedRect(bar, 3, 3)
        frac = min(1.0, max(0.0, pos / dur)) if dur > 0 else 0.0
        if frac > 0:
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(6.0, bar.width() * frac), 6), 3, 3)
            p.setBrush(self.fg())
            p.drawEllipse(QPointF(bar.x() + bar.width() * frac, bar.center().y()), 5, 5)
        if dur > 0 and st.get("can_seek", True):
            self._tracks["seek"] = bar
            self._hits["seek"] = br.adjusted(-4, -4, 4, 4)
        return y - 20

    def _draw_lyrics(self, p, r, st, pm, accent):
        """Режим «слова»: сверху мини-шапка (обложка, название, кнопки), в середине текст,
        снизу — перемотка и громкость."""
        L = self.ctx.get_lyrics()
        L.request(st["title"], st["artist"], st.get("album", ""), st.get("dur", 0.0))
        ls, H = L.state, r.height()
        th = max(34.0, min(46.0, H * 0.2))
        art = QRectF(r.x(), r.y(), th, th)
        self._cover_box(p, art, pm, accent)
        self._hits["cover"] = QRectF(art)

        d = th * 0.82                                   # компактные кнопки справа
        gap, cy = d * 1.05, r.y() + th / 2
        nx = r.right() - d / 2
        pl, pv = nx - gap, nx - 2 * gap
        hb = QRectF(0, 0, d, d)
        for name, cx in (("prev", pv), ("next", nx)):
            self._glyph(p, name, QPointF(cx, cy), d * 0.4, self.fg())
            hb.moveCenter(QPointF(cx, cy))
            self._hits[name] = QRectF(hb)
        circ = QRectF(0, 0, d, d)
        circ.moveCenter(QPointF(pl, cy))
        p.setPen(Qt.NoPen)
        p.setBrush(self.fg())
        p.drawEllipse(circ)
        self._glyph(p, "pause" if st.get("playing") else "play", circ.center(), d * 0.36,
                    QColor(20, 20, 28) if self.dark() else QColor(255, 255, 255))
        self._hits["play"] = QRectF(circ)

        # громкость внизу: в режиме слов её раньше не было
        v = self.ctx.vol
        vol = None if (v is None or v.err) else v.vol
        bottom, vr = r.bottom(), None
        if vol is not None and H >= 128:
            vr = QRectF(r.x(), bottom - 16, r.width(), 16)
            bottom -= 24

        # кнопка «Слова» (скрыть слова): в шапке слева от кнопок плеера; в узком виджете — внизу, рядом с громкостью
        tx = art.right() + 10
        lh = d * 0.9
        with_label = r.width() >= 400
        bw = self._lyr_metrics(lh, with_label)[2]
        edge = pv - d / 2 - 6
        pad = 0.0
        lrc = None
        if edge - bw - 8 - tx >= 70 or vr is None:
            if edge - bw >= tx + 24:
                lrc, lbl = QRectF(edge - bw, cy - lh / 2, bw, lh), with_label
            text_right = (lrc.left() - 8) if lrc is not None else pv - d / 2 - 8
        else:
            lh2 = 20.0
            bw2 = self._lyr_metrics(lh2, False)[2]
            lrc, lbl = QRectF(vr.right() - bw2, vr.center().y() - lh2 / 2, bw2, lh2), False
            pad = bw2 + 8
            text_right = pv - d / 2 - 8
        if lrc is not None:
            self._lyrics_button(p, lrc, True, lbl)

        tw = max(text_right - tx, 20)
        self._txt(p, st["title"] or "—", QRectF(tx, r.y(), tw, th * 0.56), self.fg(), th * 0.36, QFont.Bold)
        self._txt(p, st["artist"] or st.get("album", ""), QRectF(tx, r.y() + th * 0.56, tw, th * 0.44),
                  self.dim(), th * 0.28, QFont.Medium)

        if vr is not None:
            self._volume_row(p, vr, vol, pad)
        top = self._progress(p, st, r.x(), r.width(), bottom, H >= 100, H >= 150, accent)
        area = QRectF(r.x(), r.y() + th + 8, r.width(), top - (r.y() + th + 8))
        if area.height() >= 24:
            dur, pos = st.get("dur", 0.0), MediaBridge.pos_now(st)
            if self._seek_preview is not None and dur:
                pos = self._seek_preview * dur
            self._lyrics_text(p, area, ls, pos, dur)

    def _lyrics_text(self, p, area, ls, pos, dur):
        status = ls.get("status")
        if status != "ok":
            msg = {"loading": tr("Ищу слова…"), "instr": tr("♪  Инструментал"), "none": tr("Слов для этой песни не нашлось"),
                   "error": tr("Нет связи с lrclib.net")}.get(status, "")
            if msg:
                fit_text(p, msg, area, self.dim(), 18, QFont.Medium)
            return
        lines, n = ls["lines"], len(ls["lines"])
        idx = self.lyric_idx(ls, pos, dur)
        tgt = float(idx) if idx >= 0 else -1.0

        # плавное движение: текущая «позиция» f в номерах строк догоняет цель по экспоненте
        now = time.monotonic()
        if self._ly_ls is not ls or abs(tgt - self._ly_f) > 8:      # новый трек или большая перемотка — без анимации
            self._ly_f, self._ly_ls = tgt, ls
        else:
            dt = now - self._ly_t
            dt = 0.03 if dt > 0.2 else max(dt, 0.0)
            self._ly_f += (tgt - self._ly_f) * (1 - math.exp(-dt * 9))
            if abs(tgt - self._ly_f) < 0.003:
                self._ly_f = tgt
        self._ly_t = now
        if self._ly_f != tgt:
            self._ly_anim = True
        f = self._ly_f

        px = max(13.0, min(30.0, area.height() * 0.2, area.width() * 0.08))
        w = max(int(area.width()) - 4, 10)
        flags = int(Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap)
        gap = px * 0.4

        def make(i):
            d = abs(i - f)
            fnt = mkfont(px * (1 - 0.22 * min(d, 1.0)), QFont.Bold if d < 0.5 else QFont.Medium)
            h = QFontMetrics(fnt).boundingRect(0, 0, w, 10000, flags, lines[i] or "♪").height()
            return h, fnt, d

        # раскладываем строки вокруг ближайшей к f (размер строки зависит от её «активности»)
        g = max(f, 0.0)
        ref = min(int(g), n - 1)
        frac = 0.0 if ref >= n - 1 else g - ref
        h0, f0, d0 = make(ref)
        items = {ref: (0.0, h0, f0, d0)}
        i, top = ref - 1, 0.0
        while i >= 0 and top > -area.height():
            h, fnt, d = make(i)
            top = items[i + 1][0] - gap - h
            items[i] = (top, h, fnt, d)
            i -= 1
        i, bot = ref + 1, h0
        while i < n and bot < area.height():
            h, fnt, d = make(i)
            top = items[i - 1][0] + items[i - 1][1] + gap
            items[i] = (top, h, fnt, d)
            bot = top + h
            i += 1
        c_ref = h0 / 2
        c_next = items[ref + 1][0] + items[ref + 1][1] / 2 if ref + 1 in items else c_ref
        off = area.center().y() - (c_ref + frac * (c_next - c_ref))

        p.save()
        p.setClipRect(area)
        fade = max(area.height() * 0.25, 1.0)
        for i, (top, h, fnt, d) in items.items():
            y = top + off
            if y + h < area.top() or y > area.bottom():
                continue
            a = 255 - 155 * d if d < 1 else max(35.0, 100 - 40 * (d - 1))
            edge = min(y + h / 2 - area.top(), area.bottom() - (y + h / 2))      # у краёв строки гаснут
            a *= max(0.0, min(1.0, (edge + h * 0.3) / fade))
            c = self.fg()
            c.setAlpha(int(a))
            p.setFont(fnt)
            p.setPen(c)
            p.drawText(QRectF(area.x() + 2, y, w, h), flags, lines[i] or "♪")
        p.restore()


# ───────────────────────── Контекст приложения ─────────────────────────
class Ctx:
    def __init__(self):
        self.cfg = load_cfg()
        apply_lang(self.cfg.get("lang", "auto"))      # до создания Stats: там уже есть переводимые строки
        self.lang_listeners = []                      # окно настроек и трей перестраивают себя при смене языка
        self.stats = Stats()
        self.wall = Wallpaper()
        self.cpu_name = cpu_name()
        self.widgets, self.listeners = {}, []
        self.hidden, self.tray, self._n = False, None, 0
        self.paused, self.timer, self.quitting = False, None, False
        self.media, self.vol, self.lyrics = None, None, None
        self.refresh_theme()
        guard_install_hook()
        guard_set_handler(self._on_cloaked)
        self.ducker = CallDucker(self)
        self.guard = QTimer()          # быстрый сторож: Win+D не должен прятать виджеты
        self.guard.timeout.connect(guard_check)
        self.guard.start(100)

    def _on_cloaked(self, hwnd):
        for w in list(self.widgets.values()):
            if int(w.winId()) == hwnd:
                w.recreate_native()

    def get_media(self):
        if self.media is None:
            self.media = MediaBridge()
        return self.media

    def get_lyrics(self):
        if self.lyrics is None:
            self.lyrics = LyricsBridge()
        return self.lyrics

    def get_vol(self):
        if self.vol is None:
            self.vol = VolumeBridge()
        return self.vol

    def set_lang(self, setting):
        """Сменить язык интерфейса на лету: 'auto' | 'ru' | 'en'."""
        self.cfg["lang"] = setting
        apply_lang(setting)
        self.save()
        try:
            self.stats.freq = f"{psutil.cpu_freq().current / 1000:.2f} {tr('ГГц')}"   # единицы (ГГц / GHz)
        except Exception:
            pass
        for w in self.widgets.values():
            w.retranslate()
        for cb in list(self.lang_listeners):
            cb()

    def refresh_theme(self):
        t = self.cfg["theme"]
        self.dark = system_dark() if t == "auto" else t == "dark"

    def save(self):
        try:
            os.makedirs(CFG_DIR, exist_ok=True)
            with open(CFG_FILE, "w", encoding="utf-8") as f:
                json.dump(self.cfg, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def notify(self):
        for cb in self.listeners:
            cb()

    def add(self, kind, data=None):
        new = data is None
        if new:
            w, h = DEFAULT_SIZE[kind]
            geo = QApplication.primaryScreen().availableGeometry()
            off = 40 * (len(self.widgets) % 8)
            data = {"id": uuid.uuid4().hex[:8], "kind": kind, "x": geo.x() + 60 + off,
                    "y": geo.y() + 60 + off, "w": w, "h": h}
            self.cfg["widgets"].append(data)
        wd = GlassWidget(self, data)
        self.widgets[data["id"]] = wd
        wd.show()
        if new:
            self.save()
            self.notify()

    def remove(self, wid):
        wd = self.widgets.pop(wid, None)
        if wd:
            wd._closing = True
            try:
                guard_remove(int(wd.winId()))
                unpin_from_desktop(int(wd.winId()))
            except Exception:
                pass
            wd.close()
        self.cfg["widgets"] = [d for d in self.cfg["widgets"] if d["id"] != wid]
        self.save()
        self.notify()

    def clear(self):
        for wid in list(self.widgets):
            self.remove(wid)

    def restyle(self, wallpaper=False):
        if wallpaper:
            self.wall.invalidate()
        self.refresh_theme()
        for w in self.widgets.values():
            w.apply_native()
        self.save()

    def tick(self):
        self._n += 1
        if not self.hidden:
            for w in self.widgets.values():
                w.ensure_visible()
        if self.cfg["pause_fullscreen"]:
            self.paused = fullscreen_busy()
        if self.paused or self.hidden:   # игра / скрыто: не тратим ресурсы (таймеры Pomodoro продолжают идти)
            for w in self.widgets.values():
                w.tick()
            return
        self.stats.update(full=(self._n % 5 == 0))
        if self._n % 15 == 0:
            if self.wall.refresh():
                for w in self.widgets.values():
                    w.update()
            if self.cfg["theme"] == "auto":
                old = self.dark
                self.refresh_theme()
                if old != self.dark:
                    self.restyle()
        for w in self.widgets.values():
            w.tick()
            w.update()
            if self._n % 3 == 0:
                w.keep_bottom()

    def toggle_visible(self):
        self.hidden = not self.hidden
        guard_enable(not self.hidden)
        for w in self.widgets.values():
            w.setVisible(not self.hidden)
            if not self.hidden:
                w.apply_native()


# ───────────────────────── Окно приложения (GUI) ─────────────────────────
STYLE = """
QWidget{background:#14151d;color:#eceef5;font-family:'Segoe UI';font-size:13px}
QLabel#h{font-size:22px;font-weight:700}
QLabel#sub{color:#8b90a5}
QLabel#s{color:#8b90a5;font-size:11px;font-weight:600;margin-top:10px}
QPushButton{background:#232536;border:1px solid #33364b;border-radius:10px;padding:9px}
QPushButton:hover{background:#2e3147;border-color:#4a4e6b}
QPushButton:pressed{background:#0a84ff}
QPushButton#danger:hover{background:#7a2530}
QListWidget,QSpinBox,QComboBox{background:#1c1e2c;border:1px solid #33364b;border-radius:10px;padding:5px}
QComboBox QAbstractItemView{background:#1c1e2c;selection-background-color:#0a84ff}
QListWidget::item{padding:7px;border-radius:6px}QListWidget::item:selected{background:#0a84ff}
QTabWidget::pane{border:none;margin-top:6px}
QTabBar::tab{background:transparent;color:#8b90a5;padding:9px 16px;font-weight:600;border-bottom:2px solid transparent}
QTabBar::tab:selected{color:#fff;border-bottom:2px solid #0a84ff}
QSlider::groove:horizontal{height:6px;background:#2a2d42;border-radius:3px}
QSlider::sub-page:horizontal{background:#0a84ff;border-radius:3px}
QSlider::handle:horizontal{background:#fff;width:16px;margin:-6px 0;border-radius:8px}
QCheckBox::indicator{width:18px;height:18px;border-radius:5px;border:1px solid #4a4e6b;background:#1c1e2c}
QCheckBox::indicator:checked{background:#0a84ff;border-color:#0a84ff}
"""


def scaled_style(zoom):
    """STYLE с размерами (шрифты, отступы, скругления), умноженными на zoom %."""
    return re.sub(r"(\d+)px", lambda m: f"{max(1, round(int(m.group(1)) * zoom / 100))}px", STYLE)


MGR_MIN = (380, 440)
ZOOM_MIN, ZOOM_MAX, ZOOM_STEP = 70, 200, 10


def make_icon():
    pm = QPixmap(128, 128)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, 128, 128)
    g.setColorAt(0, QColor("#5ac8fa"))
    g.setColorAt(0.5, QColor("#7d6bff"))
    g.setColorAt(1, QColor("#d65bff"))
    p.setBrush(g)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(5, 5, 118, 118, 29, 29)

    def card(x, y, w, h, r):
        cg = QLinearGradient(0, y, 0, y + h)
        cg.setColorAt(0, QColor(255, 255, 255, 130))
        cg.setColorAt(1, QColor(255, 255, 255, 60))
        p.setBrush(cg)
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)
    card(19, 19, 42, 42, 11)
    card(67, 19, 42, 42, 11)
    card(19, 67, 90, 42, 12)
    white = QColor(255, 255, 255, 245)
    # часы
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(white, 3.4, Qt.SolidLine, Qt.RoundCap))
    p.drawEllipse(QPointF(40, 40), 12, 12)
    p.drawLine(QPointF(40, 40), QPointF(40, 32))
    p.drawLine(QPointF(40, 40), QPointF(45, 43))
    # кольцо
    p.setPen(QPen(QColor(255, 255, 255, 100), 3.6, Qt.SolidLine, Qt.RoundCap))
    p.drawEllipse(QPointF(88, 40), 12, 12)
    p.setPen(QPen(white, 3.6, Qt.SolidLine, Qt.RoundCap))
    p.drawArc(QRectF(76, 28, 24, 24), 90 * 16, -260 * 16)
    # мини-плеер
    cg = QLinearGradient(25, 73, 51, 99)
    cg.setColorAt(0, QColor("#ffd678"))
    cg.setColorAt(0.5, QColor("#ff6eaa"))
    cg.setColorAt(1, QColor("#965aff"))
    p.setBrush(cg)
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(25, 73, 26, 26), 6, 6)
    p.setBrush(white)
    p.drawEllipse(QRectF(32, 87, 6, 5))
    p.drawRect(QRectF(37, 79, 1.6, 10))
    p.drawRoundedRect(QRectF(57, 76, 42, 5), 2.5, 2.5)
    p.setBrush(QColor(255, 255, 255, 150))
    p.drawRoundedRect(QRectF(57, 85, 26, 3.5), 1.7, 1.7)
    p.setBrush(QColor(255, 255, 255, 90))
    p.drawRoundedRect(QRectF(57, 93, 50, 3), 1.5, 1.5)
    p.setBrush(white)
    p.drawRoundedRect(QRectF(57, 93, 26, 3), 1.5, 1.5)
    p.end()
    return QIcon(pm)


def dot_icon(color):
    pm = QPixmap(16, 16)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(color) if color else QColor("#888"))
    if not color:
        g = QLinearGradient(0, 0, 16, 16)
        g.setColorAt(0, QColor("#0a84ff"))
        g.setColorAt(0.5, QColor("#bf5af2"))
        g.setColorAt(1, QColor("#ff9f0a"))
        p.setBrush(g)
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, 14, 14)
    p.end()
    return QIcon(pm)


class Manager(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle("Glass Widgets")
        self.setWindowIcon(make_icon())
        self._zoom = min(ZOOM_MAX, max(ZOOM_MIN, int(ctx.cfg.get("mgr_zoom", 100) or 100)))
        self.setStyleSheet(scaled_style(self._zoom))
        self.resize(480, 700)
        self._drag, self._ready = None, False
        self._save_pos = QTimer(self)
        self._save_pos.setSingleShot(True)
        self._save_pos.setInterval(500)
        self._save_pos.timeout.connect(self.remember_pos)
        self._lay = QVBoxLayout(self)
        self._head, self._tabs, self._duck_timer = None, None, None
        QShortcut(QKeySequence("Esc"), self, activated=self.hide_animated)
        for keys, fn in ((("Ctrl++", "Ctrl+="), lambda: self.set_zoom(self._zoom + ZOOM_STEP)),
                         (("Ctrl+-",), lambda: self.set_zoom(self._zoom - ZOOM_STEP)),
                         (("Ctrl+0",), lambda: self.set_zoom(100))):
            for k in keys:
                QShortcut(QKeySequence(k), self, activated=fn)
        self._grip = QSizeGrip(self)          # уголок для изменения размера окна
        self._grip.setFixedSize(18, 18)
        self.setMinimumSize(*MGR_MIN)
        ctx.listeners.append(self.refresh)
        ctx.lang_listeners.append(self.retranslate)
        self.build_ui()
        self.restore_pos()
        self._ready = True

    def retranslate(self):
        # перестраиваем интерфейс уже после возврата из обработчика (кнопка, на которую нажали, удаляется)
        QTimer.singleShot(0, self.build_ui)

    def build_ui(self):
        """Собирает шапку и вкладки: при запуске и заново после смены языка."""
        lay = self._lay
        cur = self._tabs.currentIndex() if self._tabs is not None else 0
        if self._duck_timer is not None:
            self._duck_timer.stop()
            self._duck_timer.deleteLater()
            self._duck_timer = None
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        head_w = QWidget()
        head = QHBoxLayout(head_w)
        head.setContentsMargins(0, 0, 0, 0)
        self._head = head_w
        ic = QLabel()
        ic.setPixmap(make_icon().pixmap(40, 40))
        ic.setToolTip(tr("Тяни за шапку, чтобы переместить окно"))
        head.addWidget(ic)
        tv = QVBoxLayout()
        t = QLabel("Glass Widgets")
        t.setObjectName("h")
        st = QLabel(tr("Стеклянные виджеты для рабочего стола"))
        st.setObjectName("sub")
        st.setWordWrap(True)
        tv.addWidget(t)
        tv.addWidget(st)
        head.addLayout(tv, 1)
        for txt, tip, d in (("A−", tr("Меньше (Ctrl + −)"), -ZOOM_STEP), ("A+", tr("Больше (Ctrl + +)"), ZOOM_STEP)):
            zb = QPushButton(txt)
            zb.setToolTip(tip + tr("\nМасштаб интерфейса. Размер окна — тяни за край или правый нижний угол."))
            zb.setFixedWidth(round(46 * self._zoom / 100))
            zb.clicked.connect(lambda _=False, d=d: self.set_zoom(self._zoom + d))
            head.addWidget(zb)
        other = "en" if LANG == "ru" else "ru"          # быстрый переключатель языка: показывает язык, НА который переключит
        lb = QPushButton(other.upper())
        lb.setToolTip("Switch to English" if other == "en" else "Переключить на русский")
        lb.setFixedWidth(round(46 * self._zoom / 100))
        lb.clicked.connect(lambda _=False, o=other: self.ctx.set_lang(o))
        head.addWidget(lb)
        hb = QPushButton(tr("Скрыть ▾"))
        hb.setToolTip(tr("Спрятать это окно в трей (Esc). Вернуть — клик по значку в трее."))
        hb.clicked.connect(self.hide_animated)
        head.addWidget(hb)
        lay.addWidget(head_w)

        tabs = QTabWidget()
        tabs.addTab(self.tab_widgets(), tr("Виджеты"))
        tabs.addTab(self.tab_look(), tr("Оформление"))
        tabs.addTab(self.tab_system(), tr("Система"))
        tabs.setCurrentIndex(cur)
        lay.addWidget(tabs, 1)
        self._tabs = tabs
        self.refresh()
        self._grip.raise_()

    # --- перемещение окна за шапку + запоминание места
    def fit_screen(self, w, h):
        geo = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        return max(MGR_MIN[0], min(int(w), geo.width())), max(MGR_MIN[1], min(int(h), geo.height()))

    def set_zoom(self, z):
        z = min(ZOOM_MAX, max(ZOOM_MIN, int(z)))
        if z == self._zoom:
            return
        k, self._zoom = z / self._zoom, z
        self.setStyleSheet(scaled_style(z))
        self.resize(*self.fit_screen(self.width() * k, self.height() * k))   # окно растёт/сжимается вместе с текстом
        self.ctx.cfg["mgr_zoom"] = z
        self.ctx.save()

    def showEvent(self, e):
        super().showEvent(e)
        if IS_WIN and not getattr(self, "_ident", False):
            self._ident = True
            QTimer.singleShot(0, self.set_identity)

    def set_identity(self):
        """Чтобы при закреплении в панели задач был значок программы, а не Python."""
        here = os.path.dirname(os.path.abspath(__file__))
        if getattr(sys, "frozen", False):
            cmd, icon = f'"{sys.executable}"', f"{sys.executable},0"
        else:
            exe = sys.executable
            pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
            exe = pyw if os.path.exists(pyw) else exe
            launcher = os.path.join(here, "GlassWidgets.pyw")
            cmd = f'"{exe}" "{launcher if os.path.exists(launcher) else os.path.abspath(__file__)}"'
            ico = os.path.join(here, "assets", "icon.ico")
            icon = f"{ico},0" if os.path.exists(ico) else f"{exe},0"
        set_taskbar_identity(int(self.winId()), "GlassWidgets.App", cmd, icon, "Glass Widgets")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._grip.move(self.width() - self._grip.width(), self.height() - self._grip.height())
        self._grip.raise_()
        if self._ready:
            self._save_pos.start()

    def restore_pos(self):
        size = self.ctx.cfg.get("mgr_size")
        try:
            self.resize(*self.fit_screen(size[0], size[1]))
        except (TypeError, ValueError, IndexError):
            pass
        pos = self.ctx.cfg.get("mgr_pos")
        try:
            x, y = int(pos[0]), int(pos[1])
        except (TypeError, ValueError, IndexError):
            return
        # только если шапка окна попадает на какой-то из экранов (монитор могли отключить)
        if any(sc.availableGeometry().contains(QPoint(x + 80, y + 20)) for sc in QApplication.screens()):
            self.move(x, y)

    def remember_pos(self):
        self.ctx.cfg["mgr_pos"] = [self.x(), self.y()]
        self.ctx.cfg["mgr_size"] = [self.width(), self.height()]
        self.ctx.save()

    def moveEvent(self, e):
        super().moveEvent(e)
        if self._ready:
            self._save_pos.start()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and e.position().y() <= self._head.geometry().bottom() + 8:
            wh = self.windowHandle()
            if wh is not None and wh.startSystemMove():     # родное перетаскивание Windows (с прилипанием к краям)
                e.accept()
                return
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._drag = None
        super().mouseReleaseEvent(e)

    def _sec(self, text):
        l = QLabel(text.upper())
        l.setObjectName("s")
        return l

    # --- вкладка «Виджеты»
    def tab_widgets(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(self._sec(tr("Добавить на рабочий стол")))
        grid = QGridLayout()
        for i, k in enumerate(KINDS):
            b = QPushButton(f"{ICONS[k]}  {kind_name(k)}")
            b.clicked.connect(lambda _=False, k=k: self.ctx.add(k))
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        lay.addWidget(self._sec(tr("Сейчас на рабочем столе")))
        self.lst = QListWidget()
        lay.addWidget(self.lst, 1)
        row = QHBoxLayout()
        bd = QPushButton(tr("Удалить выбранный"))
        bd.setObjectName("danger")
        bd.clicked.connect(self.delete_sel)
        bv = QPushButton(tr("Скрыть / показать все"))
        bv.clicked.connect(self.ctx.toggle_visible)
        row.addWidget(bd)
        row.addWidget(bv)
        lay.addLayout(row)
        hint = QLabel(tr("Тяни виджет мышью — он прилипает к сетке. Правый нижний угол — изменить размер "
                         "(до {w}×{h}). Правая кнопка — меню. Pomodoro: клик — старт/пауза, "
                         "заметка: двойной клик — редактировать. Окно скрывается кнопкой «Скрыть» или Esc.")
                      .format(w=MAX_W, h=MAX_H))
        hint.setObjectName("sub")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        return w

    # --- вкладка «Оформление»
    def slider(self, lay, label, lo, hi, key, suffix="", heavy=False):
        row = QHBoxLayout()
        row.addWidget(QLabel(label), 2)
        s = QSlider(Qt.Horizontal)
        s.setRange(lo, hi)
        s.setValue(self.ctx.cfg[key])
        val = QLabel(f"{self.ctx.cfg[key]}{suffix}")
        val.setMinimumWidth(44)
        val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        def apply():
            self.ctx.cfg[key] = s.value()
            self.ctx.restyle(wallpaper=heavy)

        def changed(v):
            val.setText(f"{v}{suffix}")
            if not (heavy and s.isSliderDown()):
                apply()
        s.valueChanged.connect(changed)
        if heavy:
            s.sliderReleased.connect(apply)
        row.addWidget(s, 4)
        row.addWidget(val)
        lay.addLayout(row)

    def combo_row(self, lay, label, combo):
        row = QHBoxLayout()
        row.addWidget(QLabel(label), 2)
        row.addWidget(combo, 5)
        lay.addLayout(row)

    def tab_look(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        c = self.ctx.cfg
        lay.addWidget(self._sec(tr("Стиль стекла")))
        self.style = QComboBox()
        for _, n in STYLES:
            self.style.addItem(tr(n))
        self.style.setCurrentIndex([k for k, _ in STYLES].index(c["style"]))
        self.style.currentIndexChanged.connect(self.on_style)
        lay.addWidget(self.style)
        note = QLabel(tr("Закругление, размытие и прозрачность настраиваются для Frosted, Clear и Solid. "
                         "В Blur и Acrylic скругление задаёт сама Windows (небольшое)."))
        note.setObjectName("sub")
        note.setWordWrap(True)
        lay.addWidget(note)

        lay.addWidget(self._sec(tr("Форма и стекло")))
        self.slider(lay, tr("Скругление углов"), 0, 50, "radius", " px")
        self.slider(lay, tr("Затемнение / тон"), 0, 100, "tint", " %")
        self.slider(lay, tr("Сила размытия"), 1, 12, "blur", "", heavy=True)

        lay.addWidget(self._sec(tr("Цвета")))
        self.theme = QComboBox()
        self.theme.addItems([tr("Тёмная"), tr("Светлая"), tr("Как в Windows")])
        self.theme.setCurrentIndex(["dark", "light", "auto"].index(c["theme"]))
        self.theme.currentIndexChanged.connect(self.on_theme)
        self.combo_row(lay, tr("Тема"), self.theme)
        self.accent = QComboBox()
        for k, name, hx in ACCENT_CHOICES:
            self.accent.addItem(dot_icon(hx), tr(name))
        self.accent.setCurrentIndex([k for k, _, _ in ACCENT_CHOICES].index(c["accent"]))
        self.accent.currentIndexChanged.connect(self.on_accent)
        self.combo_row(lay, tr("Цвет акцента"), self.accent)

        lay.addWidget(self._sec(tr("Сетка")))
        r = QHBoxLayout()
        r.addWidget(QLabel(tr("Размер ячейки")), 2)
        self.grid = QSpinBox()
        self.grid.setRange(10, 100)
        self.grid.setSingleStep(10)
        self.grid.setSuffix(" px")
        self.grid.setValue(c["grid"])
        self.grid.valueChanged.connect(self.on_grid)
        r.addWidget(self.grid, 5)
        lay.addLayout(r)
        self.lock = QCheckBox(tr("Закрепить виджеты (запретить двигать и менять размер)"))
        self.lock.setChecked(c["locked"])
        self.lock.toggled.connect(self.on_lock)
        lay.addWidget(self.lock)
        lay.addStretch()
        return w

    # --- вкладка «Система»
    def tab_system(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(self._sec("Язык / Language"))
        self.lang = QComboBox()
        for _, n in LANG_CHOICES:
            self.lang.addItem(n)
        codes = [k for k, _ in LANG_CHOICES]
        cur_lang = self.ctx.cfg.get("lang", "auto")
        self.lang.setCurrentIndex(codes.index(cur_lang) if cur_lang in codes else 0)
        self.lang.currentIndexChanged.connect(self.on_lang)
        lay.addWidget(self.lang)
        lay.addWidget(self._sec(tr("Запуск")))
        self.auto = QCheckBox(tr("Запускать вместе с Windows"))
        self.auto.setChecked(autostart_enabled())
        self.auto.toggled.connect(set_autostart)
        lay.addWidget(self.auto)
        self.start_hidden = QCheckBox(tr("Не открывать это окно при запуске (только значок в трее)"))
        self.start_hidden.setChecked(self.ctx.cfg["start_hidden"])
        self.start_hidden.toggled.connect(self.on_start_hidden)
        lay.addWidget(self.start_hidden)
        lay.addWidget(self._sec(tr("Звонки (Telegram, Discord)")))
        self.duck = QCheckBox(tr("Приглушать музыку Spotify, пока идёт звонок"))
        self.duck.setChecked(self.ctx.cfg.get("duck_enabled", True))
        self.duck.toggled.connect(self.on_duck)
        lay.addWidget(self.duck)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Громкость в звонке")), 2)
        self.duck_s = QSlider(Qt.Horizontal)
        self.duck_s.setRange(0, 100)
        self.duck_s.setValue(int(self.ctx.cfg.get("duck_level", 20)))
        self.duck_v = QLabel(f"{self.duck_s.value()} %")
        self.duck_v.setMinimumWidth(44)
        self.duck_v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.duck_s.valueChanged.connect(self.on_duck_level)
        self.duck_s.sliderReleased.connect(self.ctx.save)
        row.addWidget(self.duck_s, 4)
        row.addWidget(self.duck_v)
        lay.addLayout(row)
        self.duck_st = QLabel("")
        self.duck_st.setObjectName("sub")
        self.duck_st.setWordWrap(True)
        lay.addWidget(self.duck_st)
        self._duck_timer = QTimer(self)
        self._duck_timer.timeout.connect(lambda: self.duck_st.setText(tr("Сейчас: ") + self.ctx.ducker.status_text()))
        self._duck_timer.start(1000)
        self.duck_st.setText(tr("Сейчас: ") + self.ctx.ducker.status_text())
        lay.addWidget(self._sec(tr("Рабочий стол")))
        self.pin = QCheckBox(tr("Экспериментально: закрепить виджеты на рабочем столе (против Win+D)"))
        self.pin.setChecked(self.ctx.cfg.get("pin_desktop_exp", False))
        self.pin.toggled.connect(self.on_pin)
        lay.addWidget(self.pin)
        lay.addWidget(self._sec(tr("Производительность")))
        self.pause_fs = QCheckBox(tr("Не тратить ресурсы, пока открыта игра или полноэкранное приложение"))
        self.pause_fs.setChecked(self.ctx.cfg["pause_fullscreen"])
        self.pause_fs.toggled.connect(self.on_pause_fs)
        lay.addWidget(self.pause_fs)
        self.interval = QComboBox()
        self.intervals = [1000, 2000, 5000]
        self.interval.addItems([tr("Каждую секунду (плавнее)"), tr("Раз в 2 секунды"), tr("Раз в 5 секунд (экономно)")])
        self.interval.setCurrentIndex(self.intervals.index(self.ctx.cfg["interval"])
                                      if self.ctx.cfg["interval"] in self.intervals else 0)
        self.interval.currentIndexChanged.connect(self.on_interval)
        self.combo_row(lay, tr("Обновление"), self.interval)
        lay.addWidget(self._sec(tr("Данные")))
        b1 = QPushButton(tr("Открыть папку с настройками"))
        b1.clicked.connect(lambda: os.path.isdir(CFG_DIR) and os.startfile(CFG_DIR) if IS_WIN else None)
        b2 = QPushButton(tr("Удалить все виджеты"))
        b2.setObjectName("danger")
        b2.clicked.connect(self.clear_all)
        lay.addWidget(b1)
        lay.addWidget(b2)
        lay.addStretch()
        bq = QPushButton(tr("Выход (закрыть все виджеты)"))
        bq.setObjectName("danger")
        bq.clicked.connect(QApplication.quit)
        lay.addWidget(bq)
        return w

    # --- обработчики
    def refresh(self):
        self.lst.clear()
        for d in self.ctx.cfg["widgets"]:
            it = QListWidgetItem(f"{ICONS.get(d['kind'], '')}  {kind_name(d['kind'])}   ·   {d['w']}×{d['h']}")
            it.setData(Qt.UserRole, d["id"])
            self.lst.addItem(it)

    def delete_sel(self):
        it = self.lst.currentItem()
        if it:
            self.ctx.remove(it.data(Qt.UserRole))

    def clear_all(self):
        if QMessageBox.question(self, "Glass Widgets", tr("Удалить все виджеты?")) == QMessageBox.Yes:
            self.ctx.clear()

    def on_lang(self, i):
        self.ctx.set_lang(LANG_CHOICES[i][0])

    def on_grid(self, v):
        self.ctx.cfg["grid"] = v
        self.ctx.save()

    def on_style(self, i):
        self.ctx.cfg["style"] = STYLES[i][0]
        self.ctx.restyle()

    def on_theme(self, i):
        self.ctx.cfg["theme"] = ["dark", "light", "auto"][i]
        self.ctx.restyle()

    def on_accent(self, i):
        self.ctx.cfg["accent"] = ACCENT_CHOICES[i][0]
        self.ctx.restyle()

    def on_duck(self, v):
        self.ctx.cfg["duck_enabled"] = bool(v)
        self.ctx.save()

    def on_duck_level(self, v):
        self.ctx.cfg["duck_level"] = int(v)
        self.duck_v.setText(f"{v} %")
        if not self.duck_s.isSliderDown():      # клик по полосе / стрелки — сохраняем сразу, при перетаскивании — после отпускания
            self.ctx.save()

    def on_pin(self, v):
        self.ctx.cfg["pin_desktop_exp"] = bool(v)
        self.ctx.save()
        for w in self.ctx.widgets.values():
            w.set_pinned(bool(v))

    def on_pause_fs(self, v):
        self.ctx.cfg["pause_fullscreen"] = v
        self.ctx.save()

    def on_interval(self, i):
        self.ctx.cfg["interval"] = self.intervals[i]
        if self.ctx.timer:
            self.ctx.timer.setInterval(self.intervals[i])
        self.ctx.save()

    def on_start_hidden(self, v):
        self.ctx.cfg["start_hidden"] = v
        self.ctx.save()

    def on_lock(self, v):
        self.ctx.cfg["locked"] = v
        self.ctx.restyle()

    def _fade(self, to, then=None):
        a = QPropertyAnimation(self, b"windowOpacity", self)
        a.setDuration(160)
        a.setStartValue(self.windowOpacity())
        a.setEndValue(to)
        if then:
            a.finished.connect(lambda: (then(), self.setWindowOpacity(1.0)))
        a.start()
        self._fa = a

    def show_animated(self):
        if self.isVisible() and self.windowOpacity() > 0.99:
            self.raise_()
            self.activateWindow()
            return
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self._fade(1.0)

    def hide_animated(self):
        if self.isVisible():
            self._fade(0.0, self.hide)

    def toggle(self):
        self.hide_animated() if self.isVisible() else self.show_animated()

    def closeEvent(self, e):
        e.ignore()
        self.hide_animated()


# ───────────────────────── Журнал падений ─────────────────────────
_crash = {"f": None}


def _clog(text):
    f = _crash["f"]
    if f:
        try:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
            f.flush()
        except Exception:
            pass


def _setup_crash_log():
    """crash.log рядом с программой: Python-исключения, аварии на уровне C (faulthandler) и причина выхода.
    В сборке --noconsole ошибок не видно, поэтому без этого файла причину падения не узнать."""
    import faulthandler, traceback
    base = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    f = None
    for d in (base, tempfile.gettempdir()):
        try:
            f = open(os.path.join(d, "crash.log"), "a", encoding="utf-8", buffering=1)
            break
        except OSError:
            continue
    if f is None:
        return
    _crash["f"] = f
    try:
        faulthandler.enable(f, all_threads=True)
    except Exception:
        pass

    def hook(et, ev, tb):
        _clog("ИСКЛЮЧЕНИЕ:\n" + "".join(traceback.format_exception(et, ev, tb)))
    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    _clog(f"запуск v{VERSION} frozen={getattr(sys, 'frozen', False)} python={sys.version.split()[0]} argv={sys.argv[1:]}")


# ───────────────────────── Запуск ─────────────────────────
def main():
    if IS_WIN:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("GlassWidgets.App")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(make_icon())
    lock = QLockFile(os.path.join(tempfile.gettempdir(), "glasswidgets.lock"))
    if not lock.tryLock(100):
        _clog("уже запущена другая копия (glasswidgets.lock занят) — выхожу")
        return 0

    ctx = Ctx()
    app.aboutToQuit.connect(lambda: (setattr(ctx, "quitting", True), guard_enable(False), ctx.ducker.shutdown()))
    if not ctx.cfg["widgets"]:
        geo = QApplication.primaryScreen().availableGeometry()
        start = [("clock", 60, 60), ("battery", 60, 240), ("cpu", 280, 240), ("ram", 500, 240)]
        for k, x, y in start:
            w, h = DEFAULT_SIZE[k]
            d = {"id": uuid.uuid4().hex[:8], "kind": k, "x": geo.x() + x, "y": geo.y() + y, "w": w, "h": h}
            ctx.cfg["widgets"].append(d)
            ctx.add(k, d)
        ctx.save()
    else:
        for d in list(ctx.cfg["widgets"]):
            if d.get("kind") in KINDS:
                ctx.add(d["kind"], d)

    mgr = Manager(ctx)
    tray = QSystemTrayIcon(make_icon(), app)
    ctx.tray = tray

    def build_tray_menu():
        menu = QMenu()
        menu.addAction(tr("Открыть / скрыть окно"), mgr.toggle)
        menu.addAction(tr("Скрыть / показать виджеты"), ctx.toggle_visible)
        menu.addSeparator()
        menu.addAction(tr("Выход"), app.quit)
        tray.setContextMenu(menu)
        ctx.tray_menu = menu          # держим ссылку: Qt не берёт меню во владение
    build_tray_menu()
    ctx.lang_listeners.append(build_tray_menu)
    tray.activated.connect(lambda r: mgr.toggle() if r == QSystemTrayIcon.Trigger else None)
    tray.setToolTip("Glass Widgets")
    tray.show()

    timer = QTimer()
    timer.timeout.connect(ctx.tick)
    ctx.timer = timer
    timer.start(ctx.cfg["interval"])
    try:   # фоновый приоритет: приложение не мешает играм и работе
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass

    if "--minimized" not in sys.argv and not ctx.cfg["start_hidden"]:
        mgr.show()
    return app.exec()


if __name__ == "__main__":
    _setup_crash_log()
    _rc = main()
    _clog(f"нормальный выход, код {_rc}")
    sys.exit(_rc)
