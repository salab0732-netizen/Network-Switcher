# -*- coding: utf-8 -*-
"""الواجهة الرسومية (customtkinter). كل المنطق في Controller؛ هنا العرض والتفاعل فقط."""
import datetime
import json
import os
import queue
import sys
import threading
import time

import customtkinter as ctk

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except ImportError:   # Pillow غير مثبّتة: الواجهة تعمل بدون أيقونات مرسومة
    Image = ImageDraw = None
    HAS_PIL = False

try:
    import pystray
    HAS_TRAY = True
except Exception:     # pystray غير متوفّرة: البرنامج يعمل بلا أيقونة شريط النظام
    pystray = None
    HAS_TRAY = False

from . import APP_NAME, VERSION
from .common import IS_WIN, DATA_DIR, LOG_FILE, resource_path, log, is_host_ip, set_debug
from .classify import find_adapter, status_of
from .config import CFG_LOCK
from .backend import exe_in_protected_dir
from .winevents import NetChangeWatcher

# ══════════════════════════════════════════════════════════════════════════════
#  الألوان والخطوط
# ══════════════════════════════════════════════════════════════════════════════
C = {
    "bg": "#0B1120", "side": "#0E1628", "card": "#131C2E", "card2": "#18233A",
    "border": "#22304A", "hover": "#1C2942",
    "text": "#E6EBF5", "muted": "#8A97B1", "faint": "#55627C",
    "inet": "#38BDF8", "intra": "#22C55E",
    "ok": "#22C55E", "warn": "#F59E0B", "err": "#EF4444", "gold": "#F5B83D",
}
MODE_META = {
    "internet": {"icon": "🌍", "title": "الإنترنت", "sub": "Internet / WAN",
                 "desc": "الشبكة الداخلية معزولة", "color": C["inet"]},
    "intranet": {"icon": "🏢", "title": "الشبكة الداخلية", "sub": "Intranet / LAN",
                 "desc": "الإنترنت معزول", "color": C["intra"]},
}
METHOD_LABELS = {"firewall": "جدار الحماية (موصى به)", "disable": "تعطيل المحوّل (صارم)",
                 "none": "الأولوية فقط (بلا عزل)"}
FONT_FAMILY = "Segoe UI" if IS_WIN else "DejaVu Sans"
WINDOW_TITLE = f"{APP_NAME} — DTW ELBAYADH"


def F(size=12, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def draw_icon(kind, color, size=44):
    """أيقونات مرسومة (لا تعتمد على خطوط الإيموجي). تُرجع None إن لم تتوفر Pillow."""
    if not HAS_PIL:
        return None
    S = 256
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w = 14
    if kind == "internet":
        d.ellipse((24, 24, 232, 232), outline=color, width=w)
        d.ellipse((84, 24, 172, 232), outline=color, width=w)
        d.line((24, 128, 232, 128), fill=color, width=w)
        d.line((128, 24, 128, 232), fill=color, width=w)
        d.arc((40, -40, 216, 110), 30, 150, fill=color, width=w)
        d.arc((40, 146, 216, 296), 210, 330, fill=color, width=w)
    else:
        d.rounded_rectangle((52, 28, 204, 232), radius=14, outline=color, width=w)
        for r in range(3):
            for c in range(3):
                x, y = 78 + c * 38, 56 + r * 40
                d.rectangle((x, y, x + 22, y + 22), fill=color)
        d.rectangle((108, 182, 148, 232), fill=color)
        d.line((20, 232, 236, 232), fill=color, width=w)
    im = im.resize((size * 2, size * 2), Image.LANCZOS)
    return ctk.CTkImage(light_image=im, dark_image=im, size=(size, size))


def tray_image(base, color, badge=None):
    """أيقونة الشريط: الأيقونة الأساسية + دائرة بلون الوضع (+ علامة تحذير)."""
    if not HAS_PIL:
        return None
    im = (base.copy() if base is not None else Image.new("RGBA", (64, 64), (0, 0, 0, 0))).convert("RGBA")
    im = im.resize((64, 64))
    d = ImageDraw.Draw(im)
    d.ellipse((34, 34, 63, 63), fill=color, outline="#0B1120", width=3)
    if badge:
        d.rectangle((46, 40, 51, 52), fill="#0B1120")
        d.rectangle((46, 55, 51, 59), fill="#0B1120")
    return im


# ══════════════════════════════════════════════════════════════════════════════
#  عناصر الواجهة
# ══════════════════════════════════════════════════════════════════════════════
class Card(ctk.CTkFrame):
    def __init__(self, master, **kw):
        kw.setdefault("fg_color", C["card"])
        kw.setdefault("corner_radius", 14)
        kw.setdefault("border_width", 1)
        kw.setdefault("border_color", C["border"])
        super().__init__(master, **kw)


class Pill(ctk.CTkLabel):
    def __init__(self, master, text="", color=C["muted"], **kw):
        super().__init__(master, text=text, font=F(11, "bold"), text_color=color,
                         fg_color=C["card2"], corner_radius=10, height=24, padx=10, **kw)

    def set(self, text, color):
        self.configure(text=text, text_color=color)


class ModeCard(Card):
    def __init__(self, master, mode, on_click):
        super().__init__(master, fg_color=C["card"])
        self.mode = mode
        self.meta = MODE_META[mode]
        self.on_click = on_click
        self.active = False
        self.enabled = True
        col = self.meta["color"]
        self.grid_columnconfigure(0, weight=1)
        self.badge = ctk.CTkLabel(self, text="", font=F(11, "bold"), text_color=col)
        self.badge.grid(row=0, column=0, sticky="e", padx=14, pady=(8, 0))
        _img = draw_icon(mode, col, 40)
        self.icon = ctk.CTkLabel(self, text="" if _img else self.meta["icon"], image=_img,
                                 font=F(30), text_color=col)
        self.icon.grid(row=1, column=0, pady=(0, 6))
        self.title = ctk.CTkLabel(self, text=self.meta["title"], font=F(16, "bold"), text_color=C["text"])
        self.title.grid(row=2, column=0)
        self.sub = ctk.CTkLabel(self, text=self.meta["sub"], font=F(11), text_color=C["faint"])
        self.sub.grid(row=3, column=0)
        self.desc = ctk.CTkLabel(self, text=self.meta["desc"], font=F(11), text_color=C["muted"])
        self.desc.grid(row=4, column=0, padx=12, pady=(4, 8))
        self.bar = ctk.CTkProgressBar(self, mode="indeterminate", height=3, corner_radius=2,
                                      progress_color=col, fg_color=C["card"])
        self.bar.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 10))
        self.bar.grid_remove()
        for w in (self, self.badge, self.icon, self.title, self.sub, self.desc):
            w.bind("<Button-1>", lambda e: self._click())
            w.bind("<Enter>", lambda e: self._hover(True))
            w.bind("<Leave>", lambda e: self._hover(False))
            w.configure(cursor="hand2")

    def _click(self):
        if self.enabled:
            self.on_click(self.mode)

    def _hover(self, on):
        if self.active:
            return
        self.configure(fg_color=C["hover"] if (on and self.enabled) else C["card"],
                       border_color=self.meta["color"] if (on and self.enabled) else C["border"])

    def set_active(self, on, desc=None):
        self.active = on
        col = self.meta["color"]
        self.configure(border_width=2 if on else 1, border_color=col if on else C["border"],
                       fg_color=C["card2"] if on else C["card"])
        self.badge.configure(text="● نشط" if on else "")
        self.desc.configure(text=desc or self.meta["desc"])

    def set_busy(self, on):
        if on:
            self.bar.grid()
            self.bar.start()
        else:
            self.bar.stop()
            self.bar.grid_remove()

    def set_enabled(self, on):
        self.enabled = on
        self.title.configure(text_color=C["text"] if on else C["faint"])


class AdapterCard(Card):
    def __init__(self, master, role):
        super().__init__(master)
        self.role = role
        col = C["inet"] if role == "internet" else C["intra"]
        self.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 2))
        head.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text=("محوّل الإنترنت" if role == "internet" else "محوّل الشبكة الداخلية"),
                     font=F(12, "bold"), text_color=col).grid(row=0, column=1, sticky="e")
        self.state_pill = Pill(head, "—")
        self.state_pill.grid(row=0, column=0, sticky="w")
        self.name = ctk.CTkLabel(self, text="غير محدد", font=F(15, "bold"), text_color=C["text"], anchor="e")
        self.name.grid(row=1, column=0, sticky="ew", padx=16)
        self.desc = ctk.CTkLabel(self, text="", font=F(11), text_color=C["faint"], anchor="e")
        self.desc.grid(row=2, column=0, sticky="ew", padx=16)
        grid = ctk.CTkFrame(self, fg_color="transparent")
        grid.grid(row=3, column=0, sticky="ew", padx=16, pady=(8, 12))
        self.vals = {}
        for i, (k, lbl) in enumerate([("ip", "العنوان"), ("gw", "البوابة"), ("metric", "الأولوية"), ("dns", "DNS")]):
            grid.grid_columnconfigure(3 - i, weight=1)
            f = ctk.CTkFrame(grid, fg_color=C["card2"], corner_radius=10)
            f.grid(row=0, column=3 - i, sticky="ew", padx=3)
            ctk.CTkLabel(f, text=lbl, font=F(10), text_color=C["faint"]).pack(pady=(6, 0))
            v = ctk.CTkLabel(f, text="—", font=ctk.CTkFont(family="Consolas", size=11), text_color=C["text"])
            v.pack(pady=(0, 6), padx=4)
            self.vals[k] = v

    def update_from(self, a, is_primary, gw_manual=""):
        if not a:
            self.name.configure(text="غير محدد")
            self.desc.configure(text="اختره من الإعدادات")
            for v in self.vals.values():
                v.configure(text="—")
            self.state_pill.set("—", C["muted"])
            return
        self.name.configure(text=a["name"])
        d = a.get("desc", "")[:44]
        if a.get("ip6"):
            d += "  •  IPv6"
        self.desc.configure(text=d)
        self.vals["ip"].configure(text=a.get("ip") or "—")
        self.vals["gw"].configure(text=a.get("gw") or gw_manual or "بلا بوابة")
        self.vals["metric"].configure(text=str(a.get("metric", "—")))
        self.vals["dns"].configure(text=(a.get("dns") or ["—"])[0])
        st = status_of(a)
        if st == "disabled":
            self.state_pill.set("معطّل • يُفعَّل عند اختياره", C["warn"])
        elif st == "disconnected":
            self.state_pill.set("الكابل غير موصول", C["err"])
        elif not a.get("up"):
            self.state_pill.set(a.get("status") or "غير متصل", C["err"])
        elif a.get("fw"):
            self.state_pill.set("🛡 معزول", C["warn"])
        elif is_primary:
            self.state_pill.set("المسار الرئيسي", C["ok"])
        else:
            self.state_pill.set("متصل • احتياطي", C["muted"])


class Toast(ctk.CTkFrame):
    COLORS = {"success": C["ok"], "error": C["err"], "warning": C["warn"], "info": C["inet"]}

    def __init__(self, master):
        super().__init__(master, fg_color=C["card2"], corner_radius=12, border_width=1, border_color=C["border"])
        self.dot = ctk.CTkLabel(self, text="●", font=F(14), text_color=C["ok"])
        self.lbl = ctk.CTkLabel(self, text="", font=F(12), text_color=C["text"], wraplength=640)
        self.lbl.pack(side="right", padx=(6, 16), pady=10)
        self.dot.pack(side="right", padx=(14, 0))
        self._job = None

    def show(self, text, level="info", ms=3600):
        self.dot.configure(text_color=self.COLORS.get(level, C["inet"]))
        self.configure(border_color=self.COLORS.get(level, C["border"]))
        self.lbl.configure(text=text)
        self.place(relx=0.5, rely=1.0, y=-18, anchor="s")
        self.lift()
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(ms if level != "error" else ms + 2400, self.place_forget)


# ══════════════════════════════════════════════════════════════════════════════
#  التطبيق
# ══════════════════════════════════════════════════════════════════════════════
class App(ctk.CTk):
    POLL_S = (15, 60)        # (ظاهر، مخفي) مع أحداث ويندوز
    POLL_NOEV_S = (6, 30)    # بدون أحداث
    HEALTH_S = (30, 120)

    def __init__(self, controller, demo=False, instance=None, selftest=None, json_file=None):
        super().__init__()
        ctk.set_appearance_mode("dark")
        self.ctl = controller
        self.demo = demo
        self.selftest = selftest
        self.json_file = json_file
        self._ui_q = queue.Queue()
        self._ui_errors = 0
        self._hero_icons = {}
        self._visible = True
        self._stop = threading.Event()
        self._net_event = threading.Event()
        self._tray = None
        self._tray_notified = False
        self._tray_state = None
        self._tray_base = None
        self._ui_busy = False
        self._pending_mode = None

        controller.on_log = self.log_ui
        controller.on_notify = self.notify
        controller.on_state = lambda: self.ui(self._render)

        self.title(WINDOW_TITLE)
        self.configure(fg_color=C["bg"])
        w, h = 1060, 740
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 2 - 20)}")
        self.minsize(980, 720)
        try:
            if IS_WIN:
                self.iconbitmap(resource_path("app.ico"))
        except Exception:
            pass

        self._build()
        self.bind_all("<Control-Key-1>", lambda e: self.request_mode("internet"))
        self.bind_all("<Control-Key-2>", lambda e: self.request_mode("intranet"))
        self.bind_all("<F5>", lambda e: self.refresh_now())
        self.after(100, self._pump)

        self.watcher = NetChangeWatcher(self._net_event.set) if not demo else None
        if IS_WIN and HAS_TRAY and not demo:
            self._setup_tray()   # عند النجاح: زر الإغلاق يُخفي للخلفية بدل الإنهاء
        if instance is not None:
            instance.listen(lambda: self.ui(self._show_window))
        if "--minimized" in sys.argv:
            self.after(300, self._hide_to_tray if self._tray else self.iconify)
        self.protocol("WM_DELETE_WINDOW", self._hide_to_tray if self._tray else self._quit_app)

        self.log_ui(f"{APP_NAME} v{VERSION} — {'وضع تجريبي' if demo else 'Windows'}"
                    f"{' • أحداث الشبكة مفعّلة' if self.watcher and self.watcher.active else ''}", "title")
        if not controller.admin:
            self.log_ui("البرنامج يعمل بدون صلاحيات المدير — التبديل غير متاح.", "error")
        threading.Thread(target=self._startup, daemon=True, name="startup").start()
        if selftest:
            self.after(200, self._selftest_start)

    # ── خيوط الخلفية ───────────────────────────────────────────────────────
    def _startup(self):
        self.ctl.refresh(wait=True)
        self.ctl.recover_pending()
        self.ctl.check_health(force=True)
        threading.Thread(target=self._monitor, daemon=True, name="monitor").start()

    def _monitor(self):
        """حلقة واحدة: أحداث ويندوز (أو مهلة الاستطلاع) ⇒ قراءة ← مطابقة ← فحص دوري."""
        last_health = time.time()
        while not self._stop.is_set():
            ev = self.watcher is not None and self.watcher.active
            vis = 0 if self._visible else 1
            fired = self._net_event.wait((self.POLL_S if ev else self.POLL_NOEV_S)[vis])
            if self._stop.is_set():
                break
            if fired:
                time.sleep(1.5)            # تجميع رشقة الأحداث (التبديل نفسه يولّد كثيراً منها)
                self._net_event.clear()
            if self.ctl.busy:
                continue
            try:
                self.ctl.refresh()
                self.ctl.reconcile()
                if fired or time.time() - last_health > self.HEALTH_S[vis]:
                    self.ctl.check_health()
                    last_health = time.time()
            except Exception:
                log.exception("monitor")

    # ── شريط النظام ─────────────────────────────────────────────────────────
    def _setup_tray(self):
        try:
            try:
                self._tray_base = Image.open(resource_path("app.ico"))
            except Exception:
                self._tray_base = None
            img = tray_image(self._tray_base, C["muted"])
            menu = pystray.Menu(
                pystray.MenuItem("إظهار النافذة", lambda i, it: self.ui(self._show_window), default=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("🌍 الإنترنت", lambda i, it: self.ui(lambda: self.request_mode("internet")),
                                 checked=lambda it: self.ctl.current_mode() == "internet", radio=True),
                pystray.MenuItem("🏢 الشبكة الداخلية", lambda i, it: self.ui(lambda: self.request_mode("intranet")),
                                 checked=lambda it: self.ctl.current_mode() == "intranet", radio=True),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("استعادة إعدادات ويندوز", lambda i, it: self.ui(self.reset_windows)),
                pystray.MenuItem("إيقاف البرنامج", lambda i, it: self.ui(self._quit_app)),
            )
            self._tray = pystray.Icon("NetworkSwitcher", img, WINDOW_TITLE, menu)
            threading.Thread(target=self._tray.run, daemon=True, name="tray").start()
        except Exception as e:
            log.error(f"tray setup: {e}")
            self._tray = None   # الفشل: يبقى زر الإغلاق على سلوكه الافتراضي (إنهاء)

    def _update_tray(self, mode, iso_text, alert):
        if not self._tray:
            return
        state = (mode, iso_text, alert)
        if state == self._tray_state:
            return
        self._tray_state = state
        try:
            col = MODE_META[mode]["color"] if mode else C["muted"]
            img = tray_image(self._tray_base, col, badge=alert)
            if img is not None:
                self._tray.icon = img
            self._tray.title = (f"{APP_NAME} — {MODE_META[mode]['title'] if mode else 'تلقائي'}"
                                f" • {iso_text}")[:120]
            self._tray.update_menu()
        except Exception as e:
            log.debug(f"tray update: {e}")

    def _hide_to_tray(self):
        self.withdraw()
        self._visible = False
        if self._tray and not self._tray_notified:
            self._tray_notified = True
            try:
                self._tray.notify("يعمل في الخلفية ويحافظ على الوضع المختار. من أيقونة الشريط: "
                                  "تبديل، إظهار أو إيقاف.", APP_NAME)
            except Exception:
                pass

    def _show_window(self):
        try:
            self.deiconify()
            self.state("normal")
            self.lift()
            self.focus_force()
            self._visible = True
            self._net_event.set()     # تحديث فوري عند الإظهار
        except Exception:
            pass

    def _quit_app(self):
        self._stop.set()
        self._net_event.set()
        try:
            if self._tray:
                self._tray.stop()
        except Exception:
            pass
        self._tray = None
        try:
            if self.watcher:
                self.watcher.close()
        except Exception:
            pass
        try:
            self.ctl.backend.close()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass

    # ── بناء الواجهة ────────────────────────────────────────────────────────
    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=0)
        self.grid_rowconfigure(0, weight=1)
        side = ctk.CTkFrame(self, fg_color=C["side"], corner_radius=0, width=230)
        side.grid(row=0, column=1, sticky="ns")
        side.grid_propagate(False)
        side.grid_columnconfigure(0, weight=1)
        side.grid_rowconfigure(5, weight=1)
        logo = ctk.CTkFrame(side, fg_color="transparent")
        logo.grid(row=0, column=0, sticky="ew", padx=20, pady=(26, 22))
        ctk.CTkLabel(logo, text="⬡", font=F(30), text_color=C["inet"]).pack(side="right")
        lt = ctk.CTkFrame(logo, fg_color="transparent")
        lt.pack(side="right", padx=(0, 10))
        ctk.CTkLabel(lt, text="Network Switcher", font=F(16, "bold"), text_color=C["text"]).pack(anchor="e")
        ctk.CTkLabel(lt, text=f"الإصدار {VERSION}", font=F(11), text_color=C["faint"]).pack(anchor="e")
        self.nav = {}
        for i, (key, label) in enumerate([("home", "الرئيسية"), ("settings", "الإعدادات"), ("log", "سجل العمليات")]):
            b = ctk.CTkButton(side, text=label, anchor="e", font=F(13), height=40, corner_radius=10,
                              fg_color="transparent", hover_color=C["hover"], text_color=C["muted"],
                              command=lambda k=key: self.show_page(k))
            b.grid(row=1 + i, column=0, sticky="ew", padx=14, pady=3)
            self.nav[key] = b
        self.admin_pill = Pill(side, "")
        self.admin_pill.grid(row=6, column=0, sticky="e", padx=20, pady=(0, 10))
        if self.ctl.admin:
            self.admin_pill.set("● صلاحيات المدير", C["ok"])
        else:
            self.admin_pill.set("● صلاحيات محدودة", C["err"])
        ctk.CTkLabel(side, text="DTW ELBAYADH", font=ctk.CTkFont(family="Consolas", size=13, weight="bold"),
                     text_color=C["gold"]).grid(row=7, column=0, sticky="e", padx=20)
        ctk.CTkLabel(side, text="STT  /  DEV2026", font=ctk.CTkFont(family="Consolas", size=11),
                     text_color=C["faint"]).grid(row=8, column=0, sticky="e", padx=20, pady=(0, 20))
        self.content = ctk.CTkFrame(self, fg_color=C["bg"], corner_radius=0)
        self.content.grid(row=0, column=0, sticky="nsew")
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self.pages = {"home": self._build_home(self.content), "settings": self._build_settings(self.content),
                      "log": self._build_log(self.content)}
        self.toast = Toast(self.content)
        self.show_page("home")

    def _page(self, parent, title, subtitle):
        p = ctk.CTkFrame(parent, fg_color=C["bg"], corner_radius=0)
        p.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(p, text=title, font=F(24, "bold"), text_color=C["text"]).grid(
            row=0, column=0, sticky="e", padx=32, pady=(20, 0))
        ctk.CTkLabel(p, text=subtitle, font=F(12), text_color=C["muted"]).grid(
            row=1, column=0, sticky="e", padx=32, pady=(0, 12))
        return p

    def _build_home(self, parent):
        p = self._page(parent, "التحكم في الشبكة", "إمّا الإنترنت وإمّا الشبكة الداخلية — مع عزل حقيقي للأخرى")
        hero = Card(p)
        hero.grid(row=2, column=0, sticky="ew", padx=32)
        hero.grid_columnconfigure(1, weight=1)
        right = ctk.CTkFrame(hero, fg_color="transparent")
        right.grid(row=0, column=1, sticky="e", padx=22, pady=14)
        ctk.CTkLabel(right, text="الاتصال الحالي", font=F(12), text_color=C["muted"]).pack(anchor="e")
        self.hero_title = ctk.CTkLabel(right, text="جاري الفحص…", font=F(22, "bold"), text_color=C["text"])
        self.hero_title.pack(anchor="e")
        self.hero_sub = ctk.CTkLabel(right, text="", font=F(12), text_color=C["muted"])
        self.hero_sub.pack(anchor="e")
        self.iso_pill = Pill(right, "… جاري التحقق من العزل")
        self.iso_pill.pack(anchor="e", pady=(6, 0))
        left = ctk.CTkFrame(hero, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w", padx=22, pady=14)
        self.lat_inet = Pill(left, "الإنترنت  —")
        self.lat_inet.pack(anchor="w", pady=3)
        self.lat_intra = Pill(left, "الداخلية  —")
        self.lat_intra.pack(anchor="w", pady=3)
        rb = ctk.CTkButton(left, text="↻  تحديث وفحص", width=110, height=28, font=F(11), corner_radius=8,
                           fg_color=C["card2"], hover_color=C["hover"], text_color=C["muted"],
                           command=self.refresh_now)
        rb.pack(anchor="w", pady=(6, 0))
        ctk.CTkLabel(p, text="اختر وضع الاتصال", font=F(14, "bold"), text_color=C["text"]).grid(
            row=3, column=0, sticky="e", padx=32, pady=(16, 6))
        row = ctk.CTkFrame(p, fg_color="transparent")
        row.grid(row=4, column=0, sticky="ew", padx=26)
        self.mode_cards = {}
        for i, m in enumerate(["intranet", "internet"]):   # من اليمين: الإنترنت أولاً
            row.grid_columnconfigure(i, weight=1, uniform="m")
            mc = ModeCard(row, m, self.request_mode)
            mc.grid(row=0, column=i, sticky="nsew", padx=6)
            self.mode_cards[m] = mc
        ctk.CTkLabel(p, text="المحوّلات", font=F(14, "bold"), text_color=C["text"]).grid(
            row=5, column=0, sticky="e", padx=32, pady=(16, 6))
        ar = ctk.CTkFrame(p, fg_color="transparent")
        ar.grid(row=6, column=0, sticky="ew", padx=26)
        ar.grid_columnconfigure((0, 1), weight=1, uniform="a")
        self.card_intra = AdapterCard(ar, "intranet")
        self.card_intra.grid(row=0, column=0, sticky="nsew", padx=6)
        self.card_inet = AdapterCard(ar, "internet")
        self.card_inet.grid(row=0, column=1, sticky="nsew", padx=6)
        ctk.CTkLabel(p, text="اختصارات:  Ctrl+1 الإنترنت   •   Ctrl+2 الداخلية   •   F5 تحديث",
                     font=F(10), text_color=C["faint"]).grid(row=7, column=0, sticky="e", padx=32, pady=(14, 0))
        return p

    def _field(self, parent, row, label, widget, hint=""):
        ctk.CTkLabel(parent, text=label, font=F(12, "bold"), text_color=C["text"]).grid(
            row=row, column=1, sticky="ne", padx=(10, 20), pady=(14, 0))
        widget.grid(row=row, column=0, sticky="ew", padx=(20, 0), pady=(12, 0))
        if hint:
            ctk.CTkLabel(parent, text=hint, font=F(10), text_color=C["faint"]).grid(
                row=row + 1, column=0, sticky="e", padx=(20, 0))

    def _build_settings(self, parent):
        p = self._page(parent, "الإعدادات", "المحوّلات وطريقة العزل")
        card = Card(p)
        card.grid(row=2, column=0, sticky="ew", padx=32)
        card.grid_columnconfigure(0, weight=1)
        cb_kw = dict(height=36, font=F(12), dropdown_font=F(12), corner_radius=8, justify="right",
                     fg_color=C["card2"], border_color=C["border"], button_color=C["border"],
                     button_hover_color=C["hover"], state="readonly")
        en_kw = dict(height=36, font=ctk.CTkFont(family="Consolas", size=12), corner_radius=8,
                     fg_color=C["card2"], border_color=C["border"], justify="right")
        self.cb_inet = ctk.CTkComboBox(card, values=[""], **cb_kw)
        self._field(card, 0, "محوّل الإنترنت", self.cb_inet,
                    "إن انقطع يُستعمل تلقائياً واي فاي أو هاتف متصل آخر")
        self.cb_intra = ctk.CTkComboBox(card, values=[""], **cb_kw)
        self._field(card, 2, "محوّل الشبكة الداخلية", self.cb_intra, "الكابل السلكي عادةً")
        self.en_gw = ctk.CTkEntry(card, placeholder_text="تُقرأ تلقائياً — أدخلها فقط إن لم تظهر", **en_kw)
        self._field(card, 4, "بوابة الشبكة الداخلية", self.en_gw,
                    "مثال: 10.32.0.1 — مطلوبة إن كانت الشبكة الداخلية بدون بوابة افتراضية")
        self.seg_method = ctk.CTkSegmentedButton(card, values=list(METHOD_LABELS.values()), font=F(11),
                                                 selected_color=C["inet"], selected_hover_color="#0EA5E9",
                                                 text_color=C["text"])
        self._field(card, 6, "طريقة العزل", self.seg_method,
                    "جدار الحماية: فوري ويبقى حتى لو أُغلق البرنامج • التعطيل: أقوى لكن أبطأ عند العودة")
        sw_row = ctk.CTkFrame(card, fg_color="transparent")
        sw_row.grid(row=8, column=0, columnspan=2, sticky="e", padx=20, pady=(16, 4))
        self.sw_auto = ctk.CTkSwitch(sw_row, text="التشغيل تلقائياً مع ويندوز", font=F(12),
                                     progress_color=C["inet"], command=self._toggle_autostart)
        self.sw_auto.pack(side="right")
        self.sw_debug = ctk.CTkSwitch(sw_row, text="سجل مفصّل (DEBUG)", font=F(12), progress_color=C["inet"])
        self.sw_debug.pack(side="right", padx=18)
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=9, column=0, columnspan=2, sticky="ew", padx=20, pady=(14, 18))
        ctk.CTkButton(btns, text="حفظ", width=110, height=36, font=F(12, "bold"), corner_radius=8,
                      fg_color=C["inet"], hover_color="#0EA5E9", text_color="#04111D",
                      command=self.save_settings).pack(side="right")
        ctk.CTkButton(btns, text="اكتشاف تلقائي (اقتراح)", width=150, height=36, font=F(12), corner_radius=8,
                      fg_color=C["card2"], hover_color=C["hover"], border_width=1,
                      border_color=C["border"], command=self.auto_detect).pack(side="right", padx=8)
        ctk.CTkButton(btns, text="استعادة إعدادات ويندوز الأصلية", height=36, font=F(12),
                      corner_radius=8, fg_color="transparent", hover_color=C["hover"],
                      text_color=C["warn"], command=self.reset_windows).pack(side="left")
        info = Card(p, fg_color=C["side"])
        info.grid(row=3, column=0, sticky="ew", padx=32, pady=(14, 0))
        ctk.CTkLabel(info, text="كيف يعمل العزل؟", font=F(12, "bold"),
                     text_color=C["text"]).pack(padx=18, pady=(12, 2), anchor="e")
        for line in ("الوضع المختار يصبح المسار الرئيسي، والشبكة الأخرى تُحجب بقواعد جدار حماية ويندوز",
                     "الحجب يشمل IPv4 و IPv6 والاتصالات الواردة و DNS، مع إبقاء DHCP حتى لا ينقطع العنوان",
                     "لو انقطع المحوّل المختار لا تنتقل الحركة إلى الشبكة الأخرى (فشل آمن)",
                     "البرنامج يتحقق فعلياً من العزل ويعيد فرض الوضع بعد أي تغيّر في الشبكة",
                     "زر الاستعادة يعيد كل الأولويات الأصلية ويحذف كل قواعد البرنامج"):
            ctk.CTkLabel(info, text=line + "  •", font=F(11), text_color=C["muted"]).pack(padx=18, anchor="e")
        ctk.CTkFrame(info, fg_color="transparent", height=8).pack()
        return p

    def _build_log(self, parent):
        p = self._page(parent, "سجل العمليات", f"يُحفظ أيضاً في: {LOG_FILE}")
        p.grid_rowconfigure(2, weight=1)
        self.log_box = ctk.CTkTextbox(p, font=ctk.CTkFont(family="Consolas", size=12), fg_color=C["card"],
                                      border_width=1, border_color=C["border"], corner_radius=12,
                                      text_color=C["muted"], wrap="word")
        self.log_box.grid(row=2, column=0, sticky="nsew", padx=32)
        for tag, col in [("info", C["muted"]), ("success", C["ok"]), ("error", C["err"]),
                         ("warning", C["warn"]), ("title", C["gold"])]:
            self.log_box.tag_config(tag, foreground=col)
        self.log_box.configure(state="disabled")
        bar = ctk.CTkFrame(p, fg_color="transparent")
        bar.grid(row=3, column=0, sticky="ew", padx=32, pady=14)
        ctk.CTkButton(bar, text="مسح", width=90, height=32, font=F(12), corner_radius=8,
                      fg_color=C["card2"], hover_color=C["hover"], command=self._clear_log).pack(side="right")
        ctk.CTkButton(bar, text="نسخ تقرير التشخيص", width=150, height=32, font=F(12, "bold"),
                      corner_radius=8, fg_color=C["inet"], hover_color="#0EA5E9", text_color="#04111D",
                      command=self.copy_diagnostics).pack(side="left")
        if IS_WIN:
            ctk.CTkButton(bar, text="فتح مجلد السجل", width=130, height=32, font=F(12), corner_radius=8,
                          fg_color=C["card2"], hover_color=C["hover"],
                          command=lambda: os.startfile(DATA_DIR)).pack(side="right", padx=8)
        return p

    def show_page(self, key):
        for k, pg in self.pages.items():
            pg.grid_forget()
            self.nav[k].configure(fg_color="transparent", text_color=C["muted"])
        self.pages[key].grid(row=0, column=0, sticky="nsew")
        self.nav[key].configure(fg_color=C["card2"], text_color=C["text"])
        if key == "settings":
            self._fill_settings()
        self.toast.lift()

    # ── السجل والإشعارات ────────────────────────────────────────────────────
    def log_ui(self, msg, level="info"):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        getattr(log, "warning" if level in ("warning", "error") else "info")(f"[{level}] {msg}")

        def ins():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", f"[{ts}]  {msg}\n", level)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.ui(ins)

    def notify(self, msg, level="info"):
        self.ui(lambda: self.toast.show(msg, level))
        if self._tray and not self._visible and level in ("error", "warning"):
            try:
                self._tray.notify(msg, APP_NAME)
            except Exception:
                pass

    def copy_diagnostics(self):
        def work():
            from .config import load_journal
            rep = (f"{APP_NAME} v{VERSION}\nconfig: {json.dumps(self.ctl.cfg, ensure_ascii=False)}\n"
                   f"journal: {json.dumps(load_journal(self.ctl.journal_path), ensure_ascii=False)}\n"
                   f"status: {json.dumps(self.ctl.status(), ensure_ascii=False, default=str)}\n\n"
                   + self.ctl.backend.diagnostics())

            def put():
                self.clipboard_clear()
                self.clipboard_append(rep)
            self.ui(put)
            self.notify("نُسخ تقرير التشخيص — الصقه في المحادثة", "success")
        self.notify("جاري جمع تقرير التشخيص…", "info")
        threading.Thread(target=work, daemon=True).start()

    def _clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    # تحديثات الواجهة من الخيوط الخلفية تمر عبر طابور (آمن مع Tk)
    def ui(self, fn):
        self._ui_q.put(fn)

    def _pump(self):
        try:
            while True:
                fn = self._ui_q.get_nowait()
                try:
                    fn()
                except Exception as e:
                    self._ui_errors += 1
                    log.exception(f"ui error: {e}")
        except queue.Empty:
            pass
        if not self._stop.is_set():
            self.after(60 if not self._ui_q.empty() else 100, self._pump)

    # ── العرض ───────────────────────────────────────────────────────────────
    def refresh_now(self):
        def work():
            self.ctl.refresh(wait=True)
            self.ctl.check_health(force=True)
        threading.Thread(target=work, daemon=True).start()

    def _iso_view(self, h, enforced):
        iso = h.get("isolation")
        if not h:
            return "… جاري التحقق من العزل", C["muted"], False
        if iso == "verified":
            return "🛡 العزل مُتحقَّق — الشبكة الأخرى محجوبة", C["ok"], False
        if iso == "leak":
            return "⚠ تسرّب: " + "، ".join(h.get("leaks", [])[:2]), C["err"], True
        if iso == "missing":
            return "⚠ العزل غير مكتمل (" + "، ".join(h.get("missing", [])[:2]) + ") — جاري المطابقة", C["warn"], True
        if iso == "fw_off":
            return "⚠ جدار حماية ويندوز معطّل — لا عزل", C["err"], True
        if iso == "none":
            return "بلا عزل — الأولوية فقط (من الإعدادات)", C["warn"], False
        return "لا وضع مفروض — اختر وضعاً", C["muted"], False

    def _render(self):
        ctl = self.ctl
        if ctl.snap is None:
            if ctl.snap_error:
                self.hero_title.configure(text="تعذّر قراءة حالة الشبكة", image=None)
            return
        mode = ctl.current_mode()
        enforced = ctl.cfg.get("mode") or None
        ia, na = ctl.inet_cfg(), ctl.intra()
        best = ctl.snap.get("best")
        primary = next((a for a in ctl.adapters if a.get("index") == best), None)
        h = ctl.health or {}
        busy = ctl.busy or self._ui_busy
        for m, card in self.mode_cards.items():
            card.set_active(m == (self._pending_mode or mode))
            card.set_enabled(ctl.admin and not busy)
        show = self._pending_mode or mode
        if show:
            meta = MODE_META[show]
            if show not in self._hero_icons:
                self._hero_icons[show] = draw_icon(show, meta["color"], 26)
            self.hero_title.configure(text=meta["title"] + "  ", text_color=meta["color"],
                                      image=self._hero_icons[show], compound="right")
        else:
            self.hero_title.configure(text="إعدادات ويندوز التلقائية", text_color=C["text"], image=None)
        if busy and ctl.stage:
            self.hero_sub.configure(text=ctl.stage)
        elif primary:
            self.hero_sub.configure(text=f"المسار الرئيسي عبر  {primary['name']}  •  {primary.get('ip') or '—'}")
        elif best:
            self.hero_sub.configure(text="المسار الرئيسي عبر نفق/VPN")
        else:
            self.hero_sub.configure(text="لا يوجد مسار افتراضي (غير متصل)")
        iso_text, iso_col, alert = self._iso_view(h, enforced)
        self.iso_pill.set(iso_text, iso_col)

        im = h.get("inet_ms", -1) if h else None
        if im is None:
            self.lat_inet.set("● الإنترنت  —", C["muted"])
        elif im >= 0:
            v6 = "  •  IPv6" if h.get("inet6") else ""
            if mode == "intranet" or enforced == "intranet":
                self.lat_inet.set(f"● الإنترنت عبر الشبكة الداخلية  {im} ms{v6}", C["inet"])
            else:
                self.lat_inet.set(f"● الإنترنت  {im} ms{v6}", C["ok"])
        else:
            iso_in = enforced == "intranet" and h.get("isolation") == "verified"
            self.lat_inet.set("● الإنترنت  معزول" if iso_in else "● الإنترنت  غير متاح",
                              C["warn"] if iso_in else C["err"])
        nm = h.get("intra_ms") if h else None
        if not na:
            self.lat_intra.set("● الداخلية  —", C["muted"])
        elif nm is None:
            iso_out = enforced == "internet" and h.get("isolation") == "verified"
            self.lat_intra.set("● الداخلية  معزولة" if iso_out else "● الداخلية  —",
                               C["warn"] if iso_out else C["muted"])
        elif nm >= 0:
            if enforced == "internet":
                self.lat_intra.set(f"● الداخلية  {nm} ms • متصلة (غير معزولة!)", C["err"])
            else:
                self.lat_intra.set(f"● الداخلية  {nm} ms", C["ok"])
        else:
            iso_out = enforced == "internet" and h.get("isolation") == "verified"
            self.lat_intra.set("● الداخلية  معزولة" if iso_out else "● الداخلية  لا تستجيب",
                               C["warn"] if iso_out else C["err"])
        self.card_inet.update_from(ia, ia is not None and best == ia.get("index"))
        self.card_intra.update_from(na, na is not None and best == na.get("index"), ctl.cfg.get("intranet_gw", ""))
        self._update_tray(mode, iso_text, alert)

    # ── التبديل ─────────────────────────────────────────────────────────────
    def _set_busy(self, mode, on):
        self._ui_busy = on
        self._pending_mode = mode if on else None
        if mode in self.mode_cards:
            self.mode_cards[mode].set_busy(on)
        for c in self.mode_cards.values():
            c.set_enabled(self.ctl.admin and not on)
        self._render()

    def request_mode(self, mode):
        if self.ctl.busy or self._ui_busy:
            return
        if not self.ctl.admin:
            self.notify("التبديل يحتاج صلاحيات المدير — أعد تشغيل البرنامج كمسؤول", "error")
            return
        if self.ctl.current_mode() == mode and self.ctl.cfg.get("mode") == mode and not self.ctl.drift():
            self.toast.show(f"{MODE_META[mode]['title']} مفعّل بالفعل", "info", 1800)
            return
        self._set_busy(mode, True)          # تحديث متفائل فوري

        def work():
            r = {}
            try:
                r = self.ctl.switch(mode)
            except Exception as e:
                log.exception("switch")
                self.notify(f"خطأ أثناء التبديل: {e}", "error")
            finally:
                self.ui(lambda: self._set_busy(mode, False))
                if r and not r.get("ok") and "الإعدادات" in str(r.get("msg", "")):
                    self.ui(lambda: self.show_page("settings"))
        threading.Thread(target=work, daemon=True).start()

    def reset_windows(self):
        if self.ctl.busy or self._ui_busy:
            return
        if not self.ctl.admin:
            self.notify("هذه العملية تحتاج صلاحيات المدير", "error")
            return
        self._set_busy(None, True)

        def work():
            try:
                self.ctl.reset()
            except Exception as e:
                log.exception("reset")
                self.notify(f"خطأ أثناء الاستعادة: {e}", "error")
            finally:
                self.ui(lambda: self._set_busy(None, False))
        threading.Thread(target=work, daemon=True).start()

    # ── الإعدادات ───────────────────────────────────────────────────────────
    def _fill_settings(self, inet_name=None, intra_name=None):
        ctl = self.ctl
        names = [a["name"] for a in ctl.adapters if not a.get("virtual")] or [""]
        self.cb_inet.configure(values=names)
        self.cb_intra.configure(values=names)
        self.cb_inet.set(inet_name if inet_name is not None else ((ctl.inet_cfg() or {}).get("name") or ctl.cfg.get("internet_if", "")))
        self.cb_intra.set(intra_name if intra_name is not None else ((ctl.intra() or {}).get("name") or ctl.cfg.get("intranet_if", "")))
        if inet_name is None:
            self.en_gw.delete(0, "end")
            if ctl.cfg.get("intranet_gw"):
                self.en_gw.insert(0, ctl.cfg["intranet_gw"])
            self.seg_method.set(METHOD_LABELS.get(ctl.cfg.get("isolation", "firewall")))
            (self.sw_debug.select if ctl.cfg.get("debug_log") else self.sw_debug.deselect)()
            threading.Thread(target=lambda: (lambda on: self.ui(
                lambda: self.sw_auto.select() if on else self.sw_auto.deselect()))(
                ctl.backend.autostart_enabled()), daemon=True).start()

    def save_settings(self):
        ctl = self.ctl
        inet_n, intra_n = self.cb_inet.get().strip(), self.cb_intra.get().strip()
        if inet_n and inet_n == intra_n:
            self.notify("لا يمكن اختيار نفس المحوّل للشبكتين", "error")
            return
        gw = self.en_gw.get().strip()
        if gw and not is_host_ip(gw):
            self.notify(f"بوابة غير صالحة: {gw} (يجب أن تكون عنوان IPv4 لمضيف)", "error")
            return
        method = next((k for k, v in METHOD_LABELS.items() if v == self.seg_method.get()), "firewall")
        ia = find_adapter(ctl.adapters, name=inet_n) if inet_n else None
        na = find_adapter(ctl.adapters, name=intra_n) if intra_n else None
        old_method = ctl.cfg.get("isolation")
        roles_changed = ((ia or {}).get("guid") != ctl.cfg.get("internet_guid")
                         or (na or {}).get("guid") != ctl.cfg.get("intranet_guid"))
        with CFG_LOCK:
            ctl.cfg["intranet_gw"] = gw
            ctl.cfg["isolation"] = method
            ctl.cfg["debug_log"] = bool(self.sw_debug.get())
        set_debug(ctl.cfg["debug_log"])
        ctl.set_roles(ia or {"name": inet_n}, na or {"name": intra_n})
        self.notify("تم حفظ الإعدادات", "success")
        enforced = ctl.cfg.get("mode")
        if enforced and (method != old_method or roles_changed) and ctl.admin:
            self.log_ui("إعادة تطبيق الوضع الحالي بالإعدادات الجديدة…", "info")
            self.request_mode_force(enforced)
        else:
            self.refresh_now()

    def request_mode_force(self, mode):
        self._set_busy(mode, True)

        def work():
            try:
                self.ctl.switch(mode)
            finally:
                self.ui(lambda: self._set_busy(mode, False))
        threading.Thread(target=work, daemon=True).start()

    def _toggle_autostart(self):
        on = bool(self.sw_auto.get())
        if on and IS_WIN and getattr(sys, "frozen", False) and not exe_in_protected_dir():
            self.log_ui("تنبيه أمني: البرنامج ليس في Program Files؛ مهمة بصلاحيات المدير لملف في مجلد "
                        "قابل للكتابة قد تُستغل. يُفضّل التثبيت عبر المثبّت (Setup).", "warning")

        def work():
            ok = self.ctl.backend.set_autostart(on)
            if ok:
                self.notify("سيعمل البرنامج تلقائياً مع ويندوز ويعيد فرض الوضع" if on else "أُلغي التشغيل التلقائي",
                            "success")
            else:
                self.notify("تعذّر تغيير التشغيل التلقائي (يحتاج صلاحيات المدير)", "error")
                self.ui(lambda: self.sw_auto.deselect() if on else self.sw_auto.select())
        threading.Thread(target=work, daemon=True).start()

    def auto_detect(self):
        def work():
            self.log_ui("اكتشاف: فحص الإنترنت لكل محوّل…", "info")
            if not self.ctl.snap:
                self.ctl.refresh(wait=True)
            inet, intra = self.ctl.detect()
            iname, nname = (inet or {}).get("name", ""), (intra or {}).get("name", "")
            self.ui(lambda: self._fill_settings(iname, nname))
            self.notify(f"اقتراح — الإنترنت: {iname or '—'} • الداخلية: {nname or '—'} — اضغط «حفظ» للتأكيد",
                        "info")
        threading.Thread(target=work, daemon=True).start()

    # ── اختبار ذاتي (CI): يبني الواجهة، يقرأ الحالة، يمر بالصفحات، وفي الوضع التجريبي يبدّل ──
    def _selftest_start(self):
        threading.Thread(target=self._selftest_run, daemon=True, name="selftest").start()

    def _selftest_run(self):
        res = {"ok": False, "steps": []}

        def step(name, ok, extra=None):
            res["steps"].append({"step": name, "ok": bool(ok), **({"info": extra} if extra else {})})
        try:
            t0 = time.time()
            while self.ctl.snap is None and time.time() - t0 < 60:
                time.sleep(0.3)
            step("snapshot", self.ctl.snap is not None,
                 {"adapters": [a.get("name") for a in self.ctl.adapters]})
            for page in ("settings", "log", "home"):
                self.ui(lambda p=page: self.show_page(p))
                time.sleep(0.4)
            h = self.ctl.check_health(force=True)
            step("health", isinstance(h, dict), h)
            if self.demo:
                for m in ("intranet", "internet"):
                    r = self.ctl.switch(m)
                    step(f"switch:{m}", r.get("ok") and self.ctl.health.get("isolation") == "verified",
                         {"msg": r.get("msg")})
                r = self.ctl.reset()
                step("reset", r.get("ok") and not self.ctl.adapters[0].get("fw"), {"msg": r.get("msg")})
            else:
                step("diagnostics", len(self.ctl.backend.diagnostics()) > 50)
            time.sleep(float(self.selftest))
            self.ui(self._render)
            time.sleep(0.5)
            res["ui_errors"] = self._ui_errors
            res["ok"] = all(s["ok"] for s in res["steps"]) and self._ui_errors == 0
        except Exception as e:
            log.exception("selftest")
            res["error"] = str(e)
        res["status"] = self.ctl.status()
        out = json.dumps(res, ensure_ascii=False, indent=2, default=str)
        if self.json_file:
            with open(self.json_file, "w", encoding="utf-8") as f:
                f.write(out)
        try:
            print(out)
        except Exception:
            pass
        self.selftest_ok = res["ok"]
        self.ui(self._quit_app)
