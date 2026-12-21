# -*- coding: utf-8 -*-
"""سطر الأوامر (بلا واجهة):

  NetworkSwitcher.exe --status              حالة JSON (الوضع، المحوّلات، فحص العزل)
  NetworkSwitcher.exe --mode internet       تبديل إلى الإنترنت (أو intranet)
  NetworkSwitcher.exe --reset               استعادة إعدادات ويندوز وحذف قواعد العزل
  خيارات: --json-file PATH  (يكتب النتيجة في ملف أيضاً)   --no-probe  (بلا فحوص اتصال)

النتيجة تُطبع وتُكتب في %APPDATA%\\NetworkSwitcher\\cli_result.json دائماً (ملف exe بواجهة رسومية
قد لا يملك كونسولاً). رمز الخروج: 0 نجاح، 1 فشل، 2 خطأ استعمال/صلاحيات.
"""
import json
import sys

from .common import CLI_RESULT_FILE, log

CLI_FLAGS = ("--status", "--mode", "--reset")


def wants_cli(argv):
    return any(a in CLI_FLAGS or a.startswith("--mode=") for a in argv)


def _arg(argv, name):
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def _emit(result, argv):
    text = json.dumps(result, ensure_ascii=False, indent=2)
    paths = [CLI_RESULT_FILE]
    jf = _arg(argv, "--json-file")
    if jf:
        paths.append(jf)
    for p in paths:
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            log.error(f"cli write {p}: {e}")
    try:
        print(text)
        sys.stdout.flush()
    except Exception:
        pass


def run_cli(argv, controller):
    c = controller
    if not c.refresh(wait=True):
        _emit({"ok": False, "error": "تعذّر قراءة حالة الشبكة"}, argv)
        return 1
    try:
        mode = _arg(argv, "--mode")
        if mode is not None:
            if mode not in ("internet", "intranet"):
                _emit({"ok": False, "error": "استعمل --mode internet أو --mode intranet"}, argv)
                return 2
            if not c.admin:
                _emit({"ok": False, "error": "يحتاج صلاحيات المدير — شغّل من طرفية كمسؤول"}, argv)
                return 2
            r = c.switch(mode, quiet=True, reason="cli")
            out = {"ok": bool(r.get("ok")), "message": r.get("msg"), "status": c.status()}
            _emit(out, argv)
            return 0 if r.get("ok") else 1
        if "--reset" in argv:
            if not c.admin:
                _emit({"ok": False, "error": "يحتاج صلاحيات المدير — شغّل من طرفية كمسؤول"}, argv)
                return 2
            r = c.reset()
            _emit({"ok": bool(r.get("ok")), "message": r.get("msg"), "status": c.status()}, argv)
            return 0 if r.get("ok") else 1
        if "--no-probe" not in argv:
            c.check_health(force=True)
        _emit({"ok": True, "status": c.status()}, argv)
        return 0
    finally:
        try:
            c.backend.close()
        except Exception:
            pass
