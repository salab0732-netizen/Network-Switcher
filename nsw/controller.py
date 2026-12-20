# -*- coding: utf-8 -*-
"""المتحكّم: كل منطق البرنامج بلا واجهة (تستعمله الواجهة وسطر الأوامر والاختبارات).

المسؤوليات: قراءة الحالة، الاكتشاف، خطة التبديل، التبديل المعاملاتي مع السجل والتراجع،
الاستعادة الدقيقة، فحص العزل الفعلي، وحلقة المطابقة (reconcile) التي تعيد فرض الوضع.
"""
import threading
import time

from . import VERSION
from .common import log, is_host_ip, set_debug
from .classify import (find_adapter, pick_internet, detect_roles, isolation_targets, demote_targets,
                       infer_mode, via_tunnel, managed, status_of)
from .config import (CFG_LOCK, load_cfg, save_cfg, cfg_mtime, load_journal, save_journal,
                     record_originals, mark_pending, LEGACY_METRICS)
from .messages import friendly_list
from . import probe as P

MODE_TITLE = {"internet": "الإنترنت", "intranet": "الشبكة الداخلية"}
WIN_METRIC = 5


class PlanError(Exception):
    pass


def _noop(*a, **k):
    pass


class Controller:
    RECONCILE_GAP_S = 20
    RECONCILE_MAX_FAILS = 3

    def __init__(self, backend, admin=True, on_log=None, on_notify=None, on_state=None,
                 cfg_path=None, journal_path=None):
        self.backend = backend
        self.admin = admin
        self.on_log = on_log or _noop
        self.on_notify = on_notify or _noop
        self.on_state = on_state or _noop
        self.cfg_path = cfg_path
        self.journal_path = journal_path
        self.cfg = load_cfg(cfg_path)
        set_debug(self.cfg.get("debug_log"))
        self._cfg_mt = cfg_mtime(cfg_path)
        self.snap = None
        self.snap_error = False
        self.health = {}
        self.busy = False
        self.stage = ""
        self._snap_lock = threading.Lock()
        self._op_lock = threading.Lock()
        self._health_lock = threading.Lock()
        self._first = True
        self._last_reconcile = 0.0
        self._reconcile_fails = 0

    # ── أدوات ────────────────────────────────────────────────────────────────
    def log(self, msg, level="info"):
        if self.on_log is _noop:   # الواجهة تكتب السجل بنفسها؛ لا نكرّر السطر
            getattr(log, "warning" if level in ("warning", "error") else "info")(f"[{level}] {msg}")
        self.on_log(msg, level)

    def notify(self, msg, level="info"):
        self.on_notify(msg, level)

    def save(self):
        with CFG_LOCK:
            ok = save_cfg(self.cfg, self.cfg_path)
            self._cfg_mt = cfg_mtime(self.cfg_path)
        return ok

    def journal(self):
        return load_journal(self.journal_path)

    def save_journal(self, j):
        save_journal(j, self.journal_path)

    @property
    def adapters(self):
        return (self.snap or {}).get("adapters", [])

    def inet_cfg(self):
        return find_adapter(self.adapters, self.cfg.get("internet_guid"), self.cfg.get("internet_if"))

    def intra(self):
        return find_adapter(self.adapters, self.cfg.get("intranet_guid"), self.cfg.get("intranet_if"))

    def pick_internet(self):
        return pick_internet(self.adapters, self.inet_cfg(), self.intra())

    def intra_gw(self, na=None):
        na = na or self.intra()
        return (na or {}).get("gw") or self.cfg.get("intranet_gw", "")

    def current_mode(self):
        if not self.snap:
            return None
        return infer_mode(self.snap.get("best"), self.inet_cfg(), self.intra(), self.adapters)

    def fw_ok(self):
        s = self.snap or {}
        prof = s.get("fw_profiles") or []
        svc = str(s.get("fw_service", "Running"))
        return bool(prof) and all(p.get("enabled") for p in prof) and svc.lower() == "running"

    def set_roles(self, inet, intra):
        with CFG_LOCK:
            self.cfg["internet_if"] = (inet or {}).get("name", "")
            self.cfg["internet_guid"] = (inet or {}).get("guid", "")
            self.cfg["intranet_if"] = (intra or {}).get("name", "")
            self.cfg["intranet_guid"] = (intra or {}).get("guid", "")
        self.save()

    # ── قراءة الحالة ─────────────────────────────────────────────────────────
    def refresh(self, wait=False, timeout=30):
        got = self._snap_lock.acquire(timeout=timeout) if wait else self._snap_lock.acquire(blocking=False)
        if not got:
            if wait:
                log.warning("refresh skipped: snapshot lock busy")
            return False
        need_detect = False
        try:
            # إعدادات غيّرها سطر الأوامر أو نسخة أخرى
            mt = cfg_mtime(self.cfg_path)
            if mt != self._cfg_mt and not self.busy:
                self.cfg = load_cfg(self.cfg_path)
                self._cfg_mt = mt
            snap = self.backend.snapshot()
            if not snap:
                self.snap_error = True
                return False
            self.snap_error = False
            self.snap = snap
            first, self._first = self._first, False
            # ترحيل: أدوار محفوظة بالاسم فقط (≤ 9.x) ⇒ ربطها بالـ GUID
            changed = False
            for role in ("internet", "intranet"):
                a = find_adapter(snap["adapters"], self.cfg.get(f"{role}_guid"), self.cfg.get(f"{role}_if"))
                if a and a.get("guid") and self.cfg.get(f"{role}_guid") != a["guid"]:
                    self.cfg[f"{role}_guid"] = a["guid"]
                    changed = True
                if a and a.get("name") and self.cfg.get(f"{role}_if") != a["name"]:
                    self.cfg[f"{role}_if"] = a["name"]       # أُعيدت التسمية: الاسم للعرض فقط
                    changed = True
            if changed:
                self.save()
            if first:
                if not (self.cfg.get("internet_guid") or self.cfg.get("internet_if")) or \
                        not (self.cfg.get("intranet_guid") or self.cfg.get("intranet_if")):
                    need_detect = True
                elif not self.intra():
                    self.log(f"محوّل الشبكة الداخلية «{self.cfg.get('intranet_if')}» غير موجود — "
                             "اختره من الإعدادات أو اضغط «اكتشاف تلقائي»", "warning")
        finally:
            self._snap_lock.release()
        if need_detect:
            inet, intra = self.detect()
            self.set_roles(inet, intra)
            self.log("اقتراح تلقائي للمحوّلات — راجعه في الإعدادات: "
                     f"الإنترنت: {(inet or {}).get('name', '—')} • الداخلية: {(intra or {}).get('name', '—')}",
                     "success")
        self.on_state()
        return True

    # ── الاكتشاف (اقتراح فقط) ────────────────────────────────────────────────
    def detect(self):
        ads = self.adapters
        cands = [a for a in managed(ads) if a.get("up") and a.get("ip") and a.get("gw")]
        specs = []
        for a in cands:
            for h, p in P.INET_TARGETS[:2]:
                specs.append({"key": f"{a['ip']}|{h}:{p}", "kind": "tcp", "host": h, "port": p, "src": a["ip"]})
        res = self.backend.probes(specs) if specs else {}
        net = {a["ip"]: any(res.get(f"{a['ip']}|{h}:{p}", ("",))[0] == "open" for h, p in P.INET_TARGETS[:2])
               for a in cands}
        return detect_roles(ads, net)

    # ── خطة التبديل ──────────────────────────────────────────────────────────
    def plan(self, mode):
        if mode not in MODE_TITLE:
            raise PlanError(f"وضع غير معروف: {mode}")
        if not self.admin:
            raise PlanError("التبديل يحتاج صلاحيات المدير — أعد تشغيل البرنامج كمسؤول")
        if not self.snap:
            raise PlanError("حالة الشبكة غير مقروءة بعد — انتظر لحظة أو حدّث")
        ads = self.adapters
        na = self.intra()
        ia = self.pick_internet()
        gw_route = ""
        if mode == "internet":
            win = ia
            if win is None:
                raise PlanError("لا يوجد محوّل إنترنت — حدّده من الإعدادات")
        else:
            win = na
            if win is None:
                raise PlanError("حدّد محوّل الشبكة الداخلية من الإعدادات")
            if status_of(win) == "disconnected":
                raise PlanError(f"كابل الشبكة الداخلية غير موصول ({win['name']})")
            gw = self.intra_gw(win)
            if not is_host_ip(gw):
                raise PlanError("الشبكة الداخلية بلا بوابة — أدخل «بوابة الشبكة الداخلية» في الإعدادات")
            if not win.get("gw"):
                gw_route = gw
        method = self.cfg.get("isolation", "firewall")
        lose = isolation_targets(mode, ads, win, na) if method != "none" else []
        demote = demote_targets(ads, win)
        j = self.journal()
        lose_guids = {a.get("guid") for a in lose}
        reenable = [a["index"] for a in ads
                    if a.get("guid") in j["disabled_by_us"] and status_of(a) == "disabled"
                    and a.get("guid") not in lose_guids and a is not win]
        payload = {
            "mode": mode, "method": method,
            "win": win["index"], "win_guid": win.get("guid", ""),
            "lose": [{"index": a["index"], "guid": a.get("guid", ""), "alias": a.get("name", "")}
                     for a in lose if a.get("guid")],
            "demote": [a["index"] for a in demote],
            "enable": [win["index"]] if status_of(win) == "disabled" else [],
            "reenable": reenable,
            "gw_route": gw_route,
            "remove": self.cfg.get("added_routes", []),
            "fw_test_disabled": False,
        }
        return {"payload": payload, "winner": win, "lose": lose, "demote": demote, "internet": ia, "intranet": na}

    # ── التبديل ─────────────────────────────────────────────────────────────
    def switch(self, mode, quiet=False, reason="user"):
        if not self._op_lock.acquire(blocking=False):
            return {"ok": False, "msg": "عملية أخرى قيد التنفيذ"}
        self.busy = True
        try:
            return self._switch_locked(mode, quiet, reason, allow_rollback=True)
        finally:
            self.busy = False
            self.stage = ""
            self.on_state()
            self._op_lock.release()

    def _stage(self, s):
        self.stage = s
        self.on_state()

    def _switch_locked(self, mode, quiet, reason, allow_rollback):
        t0 = time.time()
        try:
            pl = self.plan(mode)
        except PlanError as e:
            if not quiet:
                self.notify(str(e), "warning")
            self.log(str(e), "warning")
            return {"ok": False, "msg": str(e)}
        win = pl["winner"]
        payload = pl["payload"]
        prev_mode = self.cfg.get("mode", "")
        # دور الإنترنت تغيّر تلقائياً (الواي فاي انقطع والهاتف متصل…)
        ia = pl["internet"]
        if mode == "internet" and ia and ia.get("guid") and ia["guid"] != self.cfg.get("internet_guid"):
            with CFG_LOCK:
                self.cfg["internet_if"], self.cfg["internet_guid"] = ia["name"], ia["guid"]
            self.log(f"مصدر الإنترنت النشط: {ia['name']}", "info")
        if not quiet:
            self.log(f"التبديل إلى: {MODE_TITLE[mode]}…", "info")
        if self.cfg.get("isolation") == "firewall" and not self.fw_ok():
            self.log("جدار حماية ويندوز معطّل أو متوقف — قواعد العزل لن تُطبَّق فعلياً. "
                     "فعّله أو اختر «تعطيل المحوّل» من الإعدادات", "error")
        # 1) السجل: الحالة الأصلية قبل أول تعديل + علامة «تبديل غير مكتمل»
        j = self.journal()
        record_originals(j, [win] + pl["demote"])
        mark_pending(j, mode)
        self.save_journal(j)
        # 2) التطبيق
        self._stage("عزل ← أولوية ← تحقق: تطبيق العزل والأولوية…")
        res = self.backend.apply(payload)
        for m in friendly_list(res.get("errors")):
            self.log(f"تنبيه: {m}", "warning")
        best = int(res.get("best") or 0)
        mg = {a["index"] for a in managed(self.adapters)}
        ok = bool(res.get("ok_ps")) and (best == win["index"] or (best and best not in mg))
        # 3) السجل بعد التطبيق
        j = self.journal()
        touched_on = {a.get("guid") for a in self.adapters
                      if a["index"] in payload["reenable"] or a["index"] in payload["enable"]}
        j["disabled_by_us"] = sorted((set(j["disabled_by_us"]) | set(res.get("disabled", []))) - touched_on)
        with CFG_LOCK:
            self.cfg["added_routes"] = res.get("added", []) if res.get("ok_ps") else self.cfg.get("added_routes", [])
            if ok:
                self.cfg["mode"] = mode
        j["pending"] = None
        self.save_journal(j)
        self.save()
        if ok and self.snap:
            self.snap["best"] = best     # تحديث فوري للواجهة
            self.on_state()
        # 4) التحقق
        self._stage("عزل ← أولوية ← تحقق: التحقق من العزل…")
        self.refresh(wait=True)
        h = self.check_health(force=True)
        dt = time.time() - t0
        if ok:
            self._reconcile_fails = 0 if reason != "reconcile" else self._reconcile_fails
            msg, level = self._result_message(mode, dt, h)
            if not quiet or level != "success":
                self.notify(msg, level)
            self.log(msg, level)
            return {"ok": True, "msg": msg, "health": h, "best": best, "seconds": round(dt, 2)}
        # فشل: رسالة + تراجع إلى الوضع السابق
        wst = str(res.get("win_status") or "").lower()
        if not res.get("ok_ps"):
            msg = (res.get("errors") or ["تعذّر تشغيل PowerShell"])[0]
        elif wst and wst != "up":
            msg = f"محوّل {MODE_TITLE[mode]} غير متصل (الحالة: {res.get('win_status')})"
        else:
            msg = "لم يتغيّر المسار — انسخ تقرير التشخيص من صفحة السجل"
        self.notify(msg, "error")
        self.log(msg, "error")
        if allow_rollback and prev_mode and prev_mode != mode:
            self.log(f"تراجع إلى الوضع السابق: {MODE_TITLE[prev_mode]}", "warning")
            self._switch_locked(prev_mode, True, "rollback", allow_rollback=False)
        return {"ok": False, "msg": msg, "best": best}

    def _result_message(self, mode, dt, h):
        base = f"تم التبديل إلى {MODE_TITLE[mode]}  ({dt:.1f} ث)"
        iso = h.get("isolation")
        if iso == "verified":
            return base + " — العزل مُتحقَّق ✔", "success"
        if iso == "leak":
            return base + " — ⚠ تسرّب: " + "، ".join(h.get("leaks", [])[:2]), "error"
        if iso == "fw_off":
            return base + " — ⚠ جدار الحماية معطّل: الشبكة الأخرى غير معزولة", "error"
        if iso == "none":
            return base + " — بلا عزل (الأولوية فقط)", "warning"
        return base + " — تعذّر التحقق من العزل", "warning"

    # ── الاستعادة ───────────────────────────────────────────────────────────
    def reset(self):
        if not self.admin:
            self.notify("هذه العملية تحتاج صلاحيات المدير", "error")
            return {"ok": False, "msg": "admin"}
        if not self._op_lock.acquire(blocking=False):
            return {"ok": False, "msg": "عملية أخرى قيد التنفيذ"}
        self.busy = True
        try:
            self._stage("استعادة إعدادات ويندوز…")
            if not self.snap:
                self.refresh(wait=True)
            ads = self.adapters
            j = self.journal()
            by_guid = {a.get("guid"): a for a in ads if a.get("guid")}
            restore = [dict(o, guid=g, index=by_guid[g]["index"]) for g, o in j["originals"].items() if g in by_guid]
            legacy = [a["index"] for a in managed(ads) if a.get("guid") not in j["originals"]
                      and (str(a.get("auto")) == "Disabled" and a.get("metric") in LEGACY_METRICS)]
            reenable = [by_guid[g]["index"] for g in j["disabled_by_us"]
                        if g in by_guid and status_of(by_guid[g]) == "disabled"]
            res = self.backend.reset({"restore": restore, "legacy": legacy, "reenable": reenable,
                                      "remove": self.cfg.get("added_routes", [])})
            for m in friendly_list(res.get("errors")):
                self.log(f"تنبيه: {m}", "warning")
            if res.get("ok_ps"):
                done = set(res.get("restored", []))
                for g in done:
                    j["originals"].pop(g, None)
                present = set(by_guid)
                j["disabled_by_us"] = [g for g in j["disabled_by_us"] if g not in present]
                j["pending"] = None
                self.save_journal(j)
                with CFG_LOCK:
                    self.cfg["mode"] = ""
                    self.cfg["added_routes"] = []
                self.save()
                msg = "تمت استعادة إعدادات ويندوز وحذف كل قواعد العزل"
                left = len(j["originals"])
                if left:
                    msg += f" (بقي {left} محوّل غير موصول سيُستعاد لاحقاً)"
                self.notify(msg, "success")
                self.log(msg, "success")
                ok = True
            else:
                msg = (res.get("errors") or ["تعذّرت الاستعادة"])[0]
                self.notify(msg, "error")
                ok = False
            self.refresh(wait=True)
            self.check_health(force=True)
            return {"ok": ok, "msg": msg}
        finally:
            self.busy = False
            self.stage = ""
            self.on_state()
            self._op_lock.release()

    # ── فحص الاتصال والعزل ─────────────────────────────────────────────────
    def isolation_expectation(self):
        """(الوضع المفروض، الفائز، المحوّلات التي يجب أن تكون معزولة) أو None."""
        mode = self.cfg.get("mode")
        if mode not in MODE_TITLE or not self.snap:
            return None
        try:
            pl = self.plan(mode) if self.admin else None
        except PlanError:
            pl = None
        if pl is None:
            na, ia = self.intra(), self.pick_internet()
            win = ia if mode == "internet" else na
            if win is None:
                return None
            lose = isolation_targets(mode, self.adapters, win, na) if self.cfg.get("isolation") != "none" else []
            return mode, win, lose
        return mode, pl["winner"], pl["lose"]

    def check_health(self, force=False):
        if not self._health_lock.acquire(blocking=force):
            return self.health
        try:
            return self._check_health()
        except Exception as e:
            log.exception("health")
            return self.health
        finally:
            self._health_lock.release()

    def _check_health(self):
        if not self.snap:
            return self.health
        specs = []
        for h, p in P.INET_TARGETS:
            specs.append({"key": f"inet|{h}:{p}", "kind": "tcp", "host": h, "port": p})
        if any(a.get("ip6") for a in self.adapters):
            h6, p6 = P.INET6_TARGETS[0]
            specs.append({"key": "inet6", "kind": "tcp", "host": h6, "port": p6})
        na = self.intra()
        gw = self.intra_gw(na) if na else ""
        if na and na.get("ip") and is_host_ip(gw) and na.get("up"):
            for port in (80, 443, 53):
                specs.append({"key": f"intra|{port}", "kind": "tcp", "host": gw, "port": port, "src": na["ip"]})
            specs.append({"key": "intra|icmp", "kind": "icmp", "host": gw, "src": na["ip"]})
        exp = self.isolation_expectation()
        method = self.cfg.get("isolation", "firewall")
        targets = exp[2] if exp else []
        for a in targets:
            if not a.get("up") or a.get("guid") is None:
                continue
            g = a["guid"]
            if a.get("ip"):
                specs.append({"key": f"leak|{g}|v4", "kind": "tcp", "host": "1.1.1.1", "port": 443, "src": a["ip"]})
                if is_host_ip(a.get("gw")):
                    specs.append({"key": f"leak|{g}|gw", "kind": "tcp", "host": a["gw"], "port": 80, "src": a["ip"]})
                    specs.append({"key": f"leak|{g}|gwicmp", "kind": "icmp", "host": a["gw"], "src": a["ip"]})
            if a.get("ip6"):
                h6, p6 = P.INET6_TARGETS[0]
                specs.append({"key": f"leak|{g}|v6", "kind": "tcp", "host": h6, "port": p6, "src": a["ip6"][0]})
        res = self.backend.probes(specs)

        def best_ms(prefix):
            ms = [v[1] for k, v in res.items() if k.startswith(prefix) and v[0] == "open" and v[1]]
            return min(ms) if ms else -1
        inet_ms = best_ms("inet|")
        if inet_ms < 0:
            r = self.backend.probes([{"key": "http", "kind": "http"}]).get("http", ("timeout", None))
            inet_ms = r[1] if r[0] == "open" and r[1] else -1
        inet6 = None
        if "inet6" in res:
            inet6 = res["inet6"][0] == "open"
        intra_ms = best_ms("intra|") if any(k.startswith("intra|") for k in res) else None

        # تقييم العزل
        leaks, missing = [], []
        if not exp or method == "none":
            iso = "none" if exp else "off"
        elif method == "firewall" and not self.fw_ok():
            iso = "fw_off"
        else:
            fam_name = {"v4": "IPv4", "gw": "الشبكة المحلية", "gwicmp": "الشبكة المحلية (ICMP)", "v6": "IPv6"}
            for a in targets:
                st = status_of(a)
                if st == "disabled":
                    continue
                if method == "disable":
                    missing.append(a.get("name", "?"))
                    continue
                if method == "firewall" and not a.get("fw"):
                    missing.append(a.get("name", "?"))
                for k, v in res.items():
                    if k.startswith(f"leak|{a.get('guid')}|") and v[0] == "open":
                        what = fam_name.get(k.rsplit("|", 1)[1], "?")
                        txt = f"{what} عبر {a.get('name', '?')}"
                        if txt not in leaks:
                            leaks.append(txt)
            iso = "leak" if leaks else ("missing" if missing else "verified")
        mode = exp[0] if exp else self.current_mode()
        self.health = {
            "inet_ms": inet_ms, "inet6": inet6, "intra_ms": intra_ms,
            "inet_via_intranet": mode == "intranet" and inet_ms >= 0,
            "isolation": iso, "leaks": leaks, "missing": missing,
            "checked_at": time.time(),
        }
        self.on_state()
        return self.health

    # ── المطابقة: إعادة فرض الوضع بعد تغيّر الشبكة ─────────────────────────
    def drift(self):
        """أسباب انحراف الحالة الفعلية عن الوضع المفروض (قائمة فارغة = متطابق)."""
        mode = self.cfg.get("mode")
        if mode not in MODE_TITLE or not self.snap or not self.admin:
            return []
        try:
            pl = self.plan(mode)
        except PlanError:
            return []
        out = []
        win = pl["winner"]
        if status_of(win) == "disabled" or (win.get("up") and win.get("metric") != WIN_METRIC):
            out.append(f"أولوية {win.get('name')}")
        method = self.cfg.get("isolation")
        if method == "firewall":
            if win.get("fw"):
                out.append(f"{win.get('name')} محجوب")
            for a in pl["lose"]:
                if status_of(a) != "disabled" and not a.get("fw"):
                    out.append(f"{a.get('name')} غير معزول")
        elif method == "disable":
            for a in pl["lose"]:
                if status_of(a) != "disabled":
                    out.append(f"{a.get('name')} غير معطّل")
        return out

    def reconcile(self):
        if self.busy or self._reconcile_fails >= self.RECONCILE_MAX_FAILS:
            return None
        if time.time() - self._last_reconcile < self.RECONCILE_GAP_S:
            return None
        d = self.drift()
        if not d:
            return None
        self._last_reconcile = time.time()
        self.log("مطابقة: إعادة فرض الوضع (" + "، ".join(d[:3]) + ")", "warning")
        r = self.switch(self.cfg["mode"], quiet=True, reason="reconcile")
        if r.get("ok") and not self.drift():
            self._reconcile_fails = 0
        else:
            self._reconcile_fails += 1
            if self._reconcile_fails >= self.RECONCILE_MAX_FAILS:
                self.notify("تعذّر إعادة فرض الوضع تلقائياً — اختر الوضع يدوياً أو انسخ تقرير التشخيص", "error")
        return r

    def recover_pending(self):
        """تبديل انقطع (انهيار/إنهاء قسري) ⇒ إكماله عند الإقلاع."""
        j = self.journal()
        p = j.get("pending")
        if not p or not self.admin:
            return None
        self.log(f"إكمال تبديل لم يكتمل: {MODE_TITLE[p['mode']]}", "warning")
        return self.switch(p["mode"], quiet=True, reason="recover")

    # ── الحالة الكاملة (للواجهة وسطر الأوامر) ──────────────────────────────
    def status(self):
        def brief(a):
            if not a:
                return None
            return {k: a.get(k) for k in ("name", "index", "guid", "desc", "status", "ip", "gw", "ip6",
                                          "metric", "fw", "dns")}
        s = self.snap or {}
        best = s.get("best")
        primary = next((a for a in self.adapters if a.get("index") == best), None)
        return {
            "version": VERSION,
            "admin": self.admin,
            "mode": self.current_mode(),
            "enforced_mode": self.cfg.get("mode") or None,
            "isolation_method": self.cfg.get("isolation"),
            "internet": brief(self.inet_cfg()),
            "intranet": brief(self.intra()),
            "primary": brief(primary),
            "via_tunnel": via_tunnel(best, self.adapters),
            "firewall_ok": self.fw_ok(),
            "health": dict(self.health),
            "drift": self.drift(),
            "snapshot_ok": self.snap is not None and not self.snap_error,
        }
