# -*- coding: utf-8 -*-
"""
Network Switcher — DTW ELBAYADH / STT / DEV2026

تبديل معزول بين الإنترنت والشبكة الداخلية: الوضع المختار يصبح المسار الرئيسي، والشبكة الأخرى
تُحجب بقواعد جدار حماية ويندوز (IPv4 و IPv6) مع التحقق الفعلي من العزل وإعادة فرضه تلقائياً.

نقطة الدخول فقط؛ الكود في الحزمة nsw/:
  common / config / classify  — ثوابت، إعدادات وسجل استعادة، منطق خالص قابل للاختبار
  ps / scripts / backend      — PowerShell (جلسة دائمة) وطبقة النظام (وواجهة تجريبية)
  probe / winevents           — فحوص اتصال بالتوازي، أحداث الشبكة، نسخة واحدة
  controller                  — التبديل المعاملاتي، الاستعادة، فحص العزل، المطابقة
  ui / cli                    — الواجهة الرسومية وسطر الأوامر

الاستعمال:
  NetworkSwitcher.exe                    الواجهة
  NetworkSwitcher.exe --minimized        في شريط النظام (للتشغيل مع ويندوز)
  NetworkSwitcher.exe --status | --mode internet|intranet | --reset   سطر الأوامر
  NetworkSwitcher.exe --demo             واجهة تجريبية بلا تعديل على النظام
"""
import os
import sys

from nsw.common import IS_WIN, setup_logging, log, is_admin, arg_value


def ensure_admin(argv):
    """عند التشغيل كسكربت: إعادة التشغيل كمسؤول. (ملف exe يطلبها عبر manifest)"""
    if not IS_WIN or is_admin() or getattr(sys, "frozen", False) or "--no-elevate" in argv or "--demo" in argv:
        return
    try:
        import ctypes
        from nsw.backend import pythonw_path
        params = " ".join([f'"{os.path.abspath(__file__)}"'] + [f'"{a}"' for a in argv])
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", pythonw_path(), params, None, 1)
        if rc > 32:
            sys.exit(0)
    except Exception as e:
        log.error(f"elevate: {e}")


def make_controller(demo):
    from nsw.backend import WinBackend, DemoBackend
    from nsw.controller import Controller
    return Controller(DemoBackend() if demo else WinBackend(), admin=is_admin())


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    demo = (not IS_WIN) or "--demo" in argv
    setup_logging()
    from nsw.cli import wants_cli, run_cli
    if wants_cli(argv):
        if IS_WIN and getattr(sys, "frozen", False):
            from nsw.winevents import attach_parent_console
            attach_parent_console()
        return run_cli(argv, make_controller(demo))

    if IS_WIN:
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    ensure_admin(argv)
    from nsw.winevents import SingleInstance
    inst = SingleInstance()
    if not inst.primary and "--selftest" not in argv:
        inst.signal_primary()
        return 0
    from nsw.ui import App
    selftest = arg_value(argv, "--selftest")
    app = App(make_controller(demo), demo=demo, instance=inst if inst.primary else None,
              selftest=selftest, json_file=arg_value(argv, "--json-file"))
    app.mainloop()
    if selftest is not None:
        return 0 if getattr(app, "selftest_ok", False) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
