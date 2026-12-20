# -*- coding: utf-8 -*-
"""الإعدادات وسجلّ الاستعادة (journal).

الملفان في %APPDATA% (قابلان للكتابة من أي عملية غير مرتفعة) ويقرؤهما برنامج بصلاحيات المدير،
لذا كل قيمة تُفحص نوعاً وصيغةً عند القراءة، وما لا يصح يُستبدل بالقيمة الافتراضية.
"""
import os
import json
import time
import threading

from .common import (CONFIG_FILE, JOURNAL_FILE, log, is_host_ip, is_prefix, is_any_ip, norm_guid)
from .classify import METHODS

CFG_LOCK = threading.RLock()

DEFAULT_CFG = {
    "internet_if": "",        # الاسم للعرض فقط
    "intranet_if": "",
    "internet_guid": "",      # الربط الفعلي بالـ GUID (ثابت عند إعادة التسمية أو تغيّر الفهرس)
    "intranet_guid": "",
    "intranet_gw": "",
    "mode": "",               # الوضع الذي اختاره المستخدم ويُفرض (internet / intranet / "")
    "isolation": "firewall",  # firewall | disable | none
    "added_routes": [],
    "debug_log": False,
}


def _valid_route(r):
    return (isinstance(r, dict) and is_prefix(r.get("prefix")) and isinstance(r.get("ifIndex"), int)
            and isinstance(r.get("nexthop"), str) and is_any_ip(r["nexthop"]))


def sanitize_cfg(raw):
    cfg = dict(DEFAULT_CFG)
    cfg["added_routes"] = []
    if not isinstance(raw, dict):
        return cfg
    for k in ("internet_if", "intranet_if"):
        v = raw.get(k)
        if isinstance(v, str) and len(v) <= 256:
            cfg[k] = v
    for k in ("internet_guid", "intranet_guid"):
        cfg[k] = norm_guid(raw.get(k))
    gw = raw.get("intranet_gw")
    cfg["intranet_gw"] = gw if is_host_ip(gw) else ""
    mode = raw.get("mode")
    cfg["mode"] = mode if mode in ("internet", "intranet") else ""   # «hybrid» أُزيل
    if "isolation" not in raw:
        # إعدادات من إصدار ≤ 9.x: لا نفرض العزل فجأة عند الترقية؛ يبدأ عند أول اختيار للوضع
        cfg["mode"] = ""
    iso = raw.get("isolation")
    cfg["isolation"] = iso if iso in METHODS else "firewall"
    routes = raw.get("added_routes")
    cfg["added_routes"] = [r for r in routes if _valid_route(r)] if isinstance(routes, list) else []
    cfg["debug_log"] = raw.get("debug_log") is True
    return cfg


def _read_json(path):
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        log.error(f"read {os.path.basename(path)}: {e}")
    return {}


def _write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load_cfg(path=None):
    raw = _read_json(path or CONFIG_FILE)
    if isinstance(raw, dict) and raw.get("mode") == "hybrid":
        log.info("config: الوضع المزدوج أُزيل — أُعيد ضبط الوضع")
    return sanitize_cfg(raw)


def save_cfg(cfg, path=None):
    try:
        with CFG_LOCK:
            _write_json(path or CONFIG_FILE, json.loads(json.dumps(cfg)))
        return True
    except Exception as e:
        log.error(f"config save: {e}")
        return False


def cfg_mtime(path=None):
    try:
        return os.path.getmtime(path or CONFIG_FILE)
    except OSError:
        return 0.0


# ══════════════════════════════════════════════════════════════════════════════
#  سجلّ الاستعادة
# ══════════════════════════════════════════════════════════════════════════════
#  originals: الحالة الأصلية لكل محوّل لمسه البرنامج (بالـ GUID) قبل أول تعديل.
#  disabled_by_us: محوّلات عطّلها وضع «العزل الصارم» (تُعاد عند الاستعادة).
#  pending: تبديل بدأ ولم يكتمل (انهيار/إنهاء قسري) ⇒ يُكمَل عند الإقلاع التالي.
# ══════════════════════════════════════════════════════════════════════════════
def empty_journal():
    return {"version": 1, "originals": {}, "disabled_by_us": [], "pending": None}


def _san_auto(v):
    return v if v in ("Enabled", "Disabled") else "Enabled"


def _san_int(v, lo, hi, default):
    return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else default


def sanitize_journal(raw):
    j = empty_journal()
    if not isinstance(raw, dict):
        return j
    origs = raw.get("originals")
    if isinstance(origs, dict):
        for g, o in origs.items():
            g = norm_guid(g)
            if not g or not isinstance(o, dict):
                continue
            routes = []
            for r in o.get("routes") or []:
                if (isinstance(r, dict) and is_prefix(r.get("prefix")) and is_any_ip(r.get("nexthop"))
                        and isinstance(r.get("metric"), int)):
                    routes.append({"prefix": r["prefix"], "nexthop": r["nexthop"],
                                   "metric": _san_int(r["metric"], 0, 9999, 0)})
            j["originals"][g] = {
                "name": str(o.get("name", ""))[:256],
                "auto4": _san_auto(o.get("auto4")), "metric4": _san_int(o.get("metric4"), 0, 9999, 25),
                "auto6": _san_auto(o.get("auto6")), "metric6": _san_int(o.get("metric6"), -1, 9999, -1),
                "routes": routes,
            }
    dis = raw.get("disabled_by_us")
    if isinstance(dis, list):
        j["disabled_by_us"] = sorted({norm_guid(g) for g in dis if norm_guid(g)})
    p = raw.get("pending")
    if isinstance(p, dict) and p.get("mode") in ("internet", "intranet"):
        j["pending"] = {"mode": p["mode"], "ts": float(p.get("ts") or 0) if isinstance(p.get("ts"), (int, float)) else 0.0}
    return j


def load_journal(path=None):
    return sanitize_journal(_read_json(path or JOURNAL_FILE))


def save_journal(j, path=None):
    try:
        _write_json(path or JOURNAL_FILE, j)
        return True
    except Exception as e:
        log.error(f"journal save: {e}")
        return False


LEGACY_METRICS = (5, 500)   # قيم الإصدارات ≤ 9.x اليدوية


def original_from_adapter(a):
    """الحالة الأصلية للمحوّل من القراءة. القيم اليدوية 5/500 التي تركها إصدار سابق تُعامل
    كأنها «تلقائية» حتى تعيد الاستعادة أولوية ويندوز الطبيعية."""
    def fam(auto, metric):
        auto = auto if auto in ("Enabled", "Disabled") else ("Enabled" if str(auto).lower() == "true" else "Disabled")
        if auto == "Disabled" and metric in LEGACY_METRICS:
            auto = "Enabled"
        return auto, metric
    a4, m4 = fam(a.get("auto"), int(a.get("metric") or 0))
    m6raw = a.get("metric6")
    m6 = int(m6raw) if isinstance(m6raw, int) else -1
    a6, m6 = fam(a.get("auto6"), m6) if m6 >= 0 else ("Enabled", -1)
    routes = [{"prefix": r["prefix"], "nexthop": r["nexthop"], "metric": int(r.get("metric") or 0)}
              for r in a.get("routes") or []
              if isinstance(r, dict) and is_prefix(r.get("prefix")) and is_any_ip(r.get("nexthop"))]
    return {"name": a.get("name", ""), "auto4": a4, "metric4": m4, "auto6": a6, "metric6": m6,
            "routes": routes}


def record_originals(j, adapters):
    """يسجّل الحالة الأصلية لكل محوّل لم يُسجَّل بعد (لا يُستبدل الأصل أبداً)."""
    changed = False
    for a in adapters:
        g = a.get("guid")
        if g and g not in j["originals"]:
            j["originals"][g] = original_from_adapter(a)
            changed = True
    return changed


def mark_pending(j, mode):
    j["pending"] = {"mode": mode, "ts": time.time()}
