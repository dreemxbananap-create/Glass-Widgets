# -*- coding: utf-8 -*-
"""Запуск без консоли: двойной клик по файлу.
Если PySide6/psutil ещё не установлены — покажет окно и поставит их сам."""
import sys, os, subprocess, threading, json, ctypes

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
PACKAGES = ["PySide6-Essentials", "psutil", "winrt-runtime", "winrt-Windows.Foundation",
            "winrt-Windows.Foundation.Collections", "winrt-Windows.Media.Control",
            "winrt-Windows.Storage.Streams", "pycaw"]


def _lang():
    """ru / en: из настроек приложения (если язык выбран), иначе по языку Windows."""
    try:
        cfg = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "GlassWidgets", "config.json")
        with open(cfg, encoding="utf-8") as f:
            v = json.load(f).get("lang", "auto")
        if v in ("ru", "en"):
            return v
    except Exception:
        pass
    try:
        lid = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF     # ru / uk / be / kk → русский
        return "ru" if lid in (0x19, 0x22, 0x23, 0x3F) else "en"
    except Exception:
        return "ru"


TEXT = {
    "ru": {"ask": "Для работы нужно один раз скачать компоненты\n(PySide6, psutil, winrt, pycaw — около 90 МБ).\n\nУстановить сейчас?",
           "wait": "Устанавливаю компоненты…\nЭто займёт 1–3 минуты.",
           "fail": "Не удалось установить компоненты:\n\n"},
    "en": {"ask": "A one-time download of components is required\n(PySide6, psutil, winrt, pycaw — about 90 MB).\n\nInstall now?",
           "wait": "Installing components…\nThis takes 1–3 minutes.",
           "fail": "Could not install the components:\n\n"},
}


def have_deps():
    try:
        import PySide6, psutil  # noqa
        return True
    except ImportError:
        return False


def install_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root = tk.Tk()
    root.title("Glass Widgets")
    root.resizable(False, False)
    T = TEXT[_lang()]
    if not messagebox.askyesno("Glass Widgets", T["ask"]):
        return False
    tk.Label(root, text=T["wait"], padx=30, pady=14).pack()
    bar = ttk.Progressbar(root, mode="indeterminate", length=280)
    bar.pack(padx=30, pady=(0, 20))
    bar.start(12)
    result = {}

    def work():
        cmd = [sys.executable, "-m", "pip", "install", "--user", "--disable-pip-version-check"] + PACKAGES
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, creationflags=0x08000000)
            result["ok"], result["log"] = r.returncode == 0, (r.stdout + r.stderr)[-800:]
        except Exception as e:
            result["ok"], result["log"] = False, str(e)

    threading.Thread(target=work, daemon=True).start()

    def poll():
        if "ok" in result:
            root.destroy()
        else:
            root.after(300, poll)
    root.after(300, poll)
    root.mainloop()
    if not result.get("ok"):
        r2 = tk.Tk()
        r2.withdraw()
        messagebox.showerror("Glass Widgets", T["fail"] + result.get("log", ""))
        return False
    return True


if __name__ == "__main__":
    if not have_deps() and not install_gui():
        sys.exit(1)
    import glass_widgets
    sys.exit(glass_widgets.main())
