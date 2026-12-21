# -*- coding: utf-8 -*-
"""تكامل ويندوز عبر ctypes: أحداث تغيّر الشبكة، نسخة واحدة، وكونسول لسطر الأوامر.

كل شيء هنا اختياري: عند أي فشل يرجع البرنامج إلى الاستطلاع الدوري.
"""
import sys
import threading

from .common import IS_WIN, log

AF_UNSPEC = 0


class NetChangeWatcher:
    """يستدعي on_change() عند تغيّر محوّل/عنوان/مسار (NotifyIpInterfaceChange،
    NotifyUnicastIpAddressChange، NotifyRouteChange2) بدل انتظار الاستطلاع."""

    def __init__(self, on_change):
        self.on_change = on_change
        self._handles = []
        self._cbs = []
        self.active = False
        if not IS_WIN:
            return
        try:
            import ctypes
            from ctypes import wintypes
            self._ct = ctypes
            lib = ctypes.WinDLL("iphlpapi.dll")
            CB = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)

            def fire(ctx, row, kind):
                try:
                    self.on_change()
                except Exception:
                    pass
            for fn in ("NotifyIpInterfaceChange", "NotifyUnicastIpAddressChange", "NotifyRouteChange2"):
                f = getattr(lib, fn)
                f.restype = wintypes.DWORD
                f.argtypes = [ctypes.c_ushort, CB, ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(wintypes.HANDLE)]
                cb = CB(fire)
                h = wintypes.HANDLE()
                rc = f(AF_UNSPEC, cb, None, 0, ctypes.byref(h))
                if rc == 0:
                    self._cbs.append(cb)          # يجب إبقاء المرجع حياً
                    self._handles.append(h)
                else:
                    log.warning(f"{fn} rc={rc}")
            lib.CancelMibChangeNotify2.argtypes = [wintypes.HANDLE]
            self._cancel = lib.CancelMibChangeNotify2
            self.active = bool(self._handles)
        except Exception as e:
            log.warning(f"net change notifications unavailable: {e}")

    def close(self):
        for h in self._handles:
            try:
                self._cancel(h)
            except Exception:
                pass
        self._handles = []
        self.active = False


class SingleInstance:
    """نسخة واحدة. النسخة الثانية تُشير بحدث مسمّى فتُظهر الأولى نافذتها عبر Tk نفسه
    (بدل ShowWindow على نافذة Tk مخفية: حالة غير متسقة — S27)."""
    MUTEX = "Global\\DTW_NetworkSwitcher_v8"   # الاسم القديم: لا تعمل نسخة 9.x و10 معاً
    EVENT = "Local\\DTW_NetworkSwitcher_Show"

    def __init__(self):
        self.primary = True
        self._event = None
        if not IS_WIN:
            return
        try:
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            self._k = k
            k.CreateMutexW.restype = ctypes.c_void_p
            k.CreateEventW.restype = ctypes.c_void_p
            k.OpenEventW.restype = ctypes.c_void_p
            k.SetEvent.argtypes = [ctypes.c_void_p]
            k.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            self._mutex = k.CreateMutexW(None, False, self.MUTEX)
            if ctypes.get_last_error() == 183:      # ERROR_ALREADY_EXISTS
                self.primary = False
                return
            self._event = k.CreateEventW(None, False, False, self.EVENT)
        except Exception as e:
            log.warning(f"single instance: {e}")

    def signal_primary(self):
        """من النسخة الثانية: اطلب من الأولى إظهار نافذتها."""
        try:
            ev = self._k.OpenEventW(0x0002, False, self.EVENT)   # EVENT_MODIFY_STATE
            if ev:
                self._k.SetEvent(ev)
                return True
        except Exception:
            pass
        return False

    def listen(self, on_show):
        if not self._event:
            return

        def loop():
            while True:
                if self._k.WaitForSingleObject(self._event, 0xFFFFFFFF) == 0:
                    try:
                        on_show()
                    except Exception:
                        pass
        threading.Thread(target=loop, daemon=True, name="instance").start()


def attach_parent_console():
    """ملف exe بواجهة رسومية لا يملك كونسول: نربط stdout بكونسول الأب (cmd/PowerShell) إن وُجد."""
    if not IS_WIN:
        return False
    try:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):     # ATTACH_PARENT_PROCESS
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = sys.stdout
            return True
    except Exception:
        pass
    return False
