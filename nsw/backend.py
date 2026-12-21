# -*- coding: utf-8 -*-
"""طبقة النظام: WinBackend (ويندوز الحقيقي) و DemoBackend (محاكاة واقعية للمعاينة والاختبار)."""
import base64
import ipaddress
import json
import os
import random
import sys
import time

from . import APP_NAME
from .common import IS_WIN, DATA_DIR, log, as_list
from .classify import annotate
from . import probe as probe_mod
from .ps import PSRunner, run_hidden
from .scripts import SNAPSHOT_PS, APPLY_PS, RESET_PS, DIAG_PS

TASK_NAME = "DTW Network Switcher"


def _b64(cfg):
    return base64.b64encode(json.dumps(cfg, ensure_ascii=True).encode("utf-8")).decode("ascii")


def _norm_snapshot(d):
    if not isinstance(d, dict):
        return None
    d["adapters"] = as_list(d.get("adapters"))
    for a in d["adapters"]:
        a["dns"] = [x for x in as_list(a.get("dns")) if x]
        a["ip6"] = [x for x in as_list(a.get("ip6")) if x]
        a["routes"] = [r for r in as_list(a.get("routes")) if isinstance(r, dict)]
        for k in ("index", "metric", "metric6", "prefix", "iftype"):
            try:
                a[k] = int(a.get(k) if a.get(k) is not None else -1)
            except (TypeError, ValueError):
                a[k] = -1
    annotate(d["adapters"])
    d["fw_profiles"] = [p for p in as_list(d.get("fw_profiles")) if isinstance(p, dict)]
    d["best"] = int(d.get("best") or 0)
    d["best6"] = int(d.get("best6") or 0)
    return d


def pythonw_path():
    """مسار pythonw.exe المقابل لمفسّر Python الحالي"""
    import pathlib
    p = pathlib.Path(sys.executable)
    stem = p.stem.lower()
    if stem.startswith("python") and not stem.startswith("pythonw"):
        for cand in (p.with_name("pythonw" + p.stem[6:] + p.suffix), p.with_name("pythonw" + p.suffix)):
            if cand.exists():
                return str(cand)
    return str(p)


def _xml_esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def task_xml(command, arguments, domain="", user=""):
    """مهمة عند تسجيل الدخول للمستخدم الحالي بصلاحيات عليا، تعمل على البطارية وبلا حدّ زمني (B12)."""
    uid = f"{domain}\\{user}" if domain and user else user
    uid_xml = f"<UserId>{_xml_esc(uid)}</UserId>" if uid else ""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{_xml_esc(APP_NAME)}</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled>{uid_xml}</LogonTrigger></Triggers>
  <Principals><Principal id="Author">{uid_xml}<LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author"><Exec><Command>{_xml_esc(command)}</Command><Arguments>{_xml_esc(arguments)}</Arguments></Exec></Actions>
</Task>
"""


def exe_in_protected_dir(path=None):
    """هل الملف التنفيذي في مجلد لا يكتب فيه إلا المدير (Program Files/Windows)؟
    مهمة بصلاحيات عليا لملف في مجلد قابل للكتابة = تجاوز UAC محتمل (B12)."""
    path = os.path.normcase(os.path.abspath(path or sys.executable))
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "SystemRoot")]
    return any(r and path.startswith(os.path.normcase(os.path.abspath(r)) + os.sep) for r in roots)


class WinBackend:
    name = "windows"

    def __init__(self):
        self.ps = PSRunner()

    def close(self):
        self.ps.close()

    def snapshot(self):
        d, errs = self.ps.run(SNAPSHOT_PS, timeout=25)
        if errs:
            log.debug(f"snapshot ps errors: {errs[:3]}")
        return _norm_snapshot(d)

    def _mutate(self, script, payload, timeout):
        d, errs = self.ps.run(script.replace("__CFG__", _b64(payload)), timeout=timeout)
        for e in errs:
            log.warning(f"ps: {e[:400]}")
        if not d:
            return {"ok_ps": False, "errors": ["تعذّر تشغيل PowerShell أو انتهت المهلة — قد تكون التغييرات مطبّقة جزئياً"]
                    + errs[:3]}
        d["ok_ps"] = True
        d["errors"] = [e for e in as_list(d.get("errors")) if e]
        for k in ("added", "disabled", "restored"):
            d[k] = [x for x in as_list(d.get(k)) if x]
        return d

    def apply(self, payload):
        return self._mutate(APPLY_PS, payload, timeout=75)

    def reset(self, payload):
        return self._mutate(RESET_PS, payload, timeout=60)

    def probes(self, specs):
        return probe_mod.run_probes(specs)

    def diagnostics(self):
        d, _ = self.ps.run(DIAG_PS, timeout=40)
        return (d or {}).get("t", "تعذّر جمع التقرير")

    # ── التشغيل مع ويندوز (مهمة مجدولة بصلاحيات عالية = بدون نافذة UAC) ──
    def autostart_enabled(self):
        try:
            return run_hidden(["schtasks", "/Query", "/TN", TASK_NAME], 10).returncode == 0
        except Exception:
            return False

    def set_autostart(self, on):
        try:
            if on:
                if getattr(sys, "frozen", False):
                    cmd, args = sys.executable, "--minimized"
                else:
                    main = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "netswitch.py")
                    cmd, args = pythonw_path(), f'"{main}" --minimized'
                xml_path = os.path.join(DATA_DIR, "autostart_task.xml")
                with open(xml_path, "w", encoding="utf-16") as f:
                    f.write(task_xml(cmd, args, os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")))
                try:
                    r = run_hidden(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", xml_path, "/F"], 15)
                finally:
                    try:
                        os.remove(xml_path)
                    except OSError:
                        pass
            else:
                r = run_hidden(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], 15)
            if r.returncode != 0:
                log.error(f"autostart rc={r.returncode}: {(r.stderr or r.stdout).strip()[:300]}")
            return r.returncode == 0
        except Exception as e:
            log.error(f"autostart: {e}")
            return False


# ══════════════════════════════════════════════════════════════════════════════
#  محاكاة واقعية: واي فاي (إنترنت) + كابل (شبكة داخلية 10.32/16) + هاتف USB.
#  تحاكي ويندوز بأمانة: تغيير الأولوية وحده لا يمنع الوصول للشبكة المحلية (S1) ولا IPv6،
#  أما قواعد العزل فتحجب فعلاً — فتظهر الفروق في شارة التحقق.
# ══════════════════════════════════════════════════════════════════════════════
class DemoBackend:
    name = "demo"
    INTRA_NET = ipaddress.ip_network("10.32.0.0/16")

    def __init__(self, delay=0.25):
        self.delay = delay
        self.ads = {
            12: {"name": "Wi-Fi", "index": 12, "desc": "Intel(R) Wi-Fi 6 AX201 160MHz", "status": "Up",
                 "media": "Native 802.11", "iftype": 71, "guid": "{11111111-1111-1111-1111-111111111111}",
                 "ip": "192.168.1.34", "prefix": 24, "gw": "192.168.1.1", "gw6": "fe80::1",
                 "ip6": ["2a01:e0a:1:2::34"], "metric": 25, "auto": "Enabled", "metric6": 25, "auto6": "Enabled",
                 "dns": ["192.168.1.1"], "inet": True},
            7: {"name": "Ethernet", "index": 7, "desc": "Realtek PCIe GbE Family Controller", "status": "Up",
                "media": "802.3", "iftype": 6, "guid": "{77777777-7777-7777-7777-777777777777}",
                "ip": "10.32.4.17", "prefix": 16, "gw": "10.32.0.1", "gw6": "", "ip6": [],
                "metric": 25, "auto": "Enabled", "metric6": 25, "auto6": "Enabled",
                "dns": ["10.32.0.10"], "inet": False},
            21: {"name": "Ethernet 3", "index": 21, "desc": "Remote NDIS based Internet Sharing Device",
                 "status": "Disconnected", "media": "802.3", "iftype": 6,
                 "guid": "{21212121-2121-2121-2121-212121212121}", "ip": "", "prefix": 0, "gw": "", "gw6": "",
                 "ip6": [], "metric": 25, "auto": "Enabled", "metric6": 25, "auto6": "Enabled", "dns": [],
                 "inet": True},
        }
        self.fw = set()
        self.fw_enabled = True
        self.calls = []

    def close(self):
        pass

    def _routes(self, a):
        r = []
        if a["status"] == "Up" and a["gw"]:
            r.append({"prefix": "0.0.0.0/0", "nexthop": a["gw"], "metric": a.get("rmetric", 0)})
        if a["status"] == "Up" and a["gw6"]:
            r.append({"prefix": "::/0", "nexthop": a["gw6"], "metric": a.get("rmetric", 0)})
        return r

    def _best(self, v6=False):
        c = [a for a in self.ads.values() if a["status"] == "Up" and (a["gw6"] if v6 else a["gw"])]
        if not c:
            return 0
        return min(c, key=lambda a: (a["metric6"] if v6 else a["metric"]) + a.get("rmetric", 0))["index"]

    def snapshot(self):
        time.sleep(self.delay)
        ads = []
        for a in self.ads.values():
            x = {k: v for k, v in a.items() if k not in ("inet", "rmetric")}
            if a["status"] != "Up":
                x.update(ip="", gw="", gw6="", ip6=[])
            x["routes"] = self._routes(a)
            x["fw"] = a["guid"] in self.fw
            ads.append(x)
        return _norm_snapshot({"adapters": ads, "best": self._best(), "best6": self._best(True),
                               "fw_profiles": [{"name": n, "enabled": self.fw_enabled} for n in ("Domain", "Private", "Public")],
                               "fw_service": "Running", "fw_rules": sorted(self.fw)})

    def apply(self, p):
        self.calls.append(("apply", p))
        time.sleep(self.delay * 3)
        for i in p.get("enable", []):
            if i in self.ads and self.ads[i]["status"] == "Disabled":
                self.ads[i]["status"] = "Up"
        disabled = []
        if p.get("method") == "firewall":
            for l in p.get("lose", []):
                if self.ads.get(l["index"], {}).get("status") != "Disabled":
                    self.fw.add(l["guid"])
            self.fw &= {l["guid"] for l in p.get("lose", [])}
        else:
            self.fw.clear()
            if p.get("method") == "disable":
                for l in p.get("lose", []):
                    a = self.ads.get(l["index"])
                    if a and a["status"] != "Disabled":
                        a["status"] = "Disabled"
                        disabled.append(l["guid"])
        for i in p.get("reenable", []):
            if i in self.ads:
                self.ads[i]["status"] = "Up"
        for i in p.get("demote", []):
            if i in self.ads:
                self.ads[i].update(metric=500, metric6=500, auto="Disabled", auto6="Disabled")
        w = self.ads.get(p.get("win"))
        if w:
            w.update(metric=5, metric6=5, auto="Disabled", auto6="Disabled", rmetric=0)
        return {"ok_ps": True, "best": self._best(), "best6": self._best(True), "added": [], "errors": [],
                "win_status": (w or {}).get("status", ""), "disabled": disabled, "rules": len(self.fw) * 12}

    def reset(self, p):
        self.calls.append(("reset", p))
        time.sleep(self.delay * 2)
        self.fw.clear()
        for i in p.get("reenable", []):
            if i in self.ads:
                self.ads[i]["status"] = "Up"
        done = []
        for r in p.get("restore", []):
            a = self.ads.get(r["index"])
            if a:
                a.update(auto=r["auto4"], auto6=r["auto6"],
                         metric=25 if r["auto4"] == "Enabled" else r["metric4"],
                         metric6=25 if r["auto6"] == "Enabled" else r["metric6"])
                done.append(r["guid"])
        for i in p.get("legacy", []):
            if i in self.ads:
                self.ads[i].update(auto="Enabled", auto6="Enabled", metric=25, metric6=25)
        return {"ok_ps": True, "restored": done, "errors": [], "rules": 0}

    # ── فحوص محاكاة ──
    def _adapter_for(self, host, src):
        if src:
            return next((a for a in self.ads.values() if a["status"] == "Up" and (a["ip"] == src or src in a["ip6"])), None)
        v6 = ":" in host
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        # مسار الشبكة المحلية (on-link) يتقدّم على المسار الافتراضي مهما كانت الأولوية (S1)
        if ip is not None and not v6:
            for a in self.ads.values():
                if a["status"] == "Up" and a["ip"] and ip in ipaddress.ip_network(f"{a['ip']}/{a['prefix']}", strict=False):
                    return a
        return self.ads.get(self._best(v6))

    def _probe(self, s):
        if s.get("kind") == "http":
            a = self.ads.get(self._best())
            ok = a and a["inet"] and a["guid"] not in self.fw
            return ("open", random.randint(60, 120)) if ok else ("timeout", None)
        host = s.get("host", "")
        a = self._adapter_for(host, s.get("src"))
        if a is None:
            return ("noaddr", None) if s.get("src") else ("unreach", None)
        if a["guid"] in self.fw:
            return "blocked", None
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return "unreach", None
        local = (not ip.is_global) or (a["ip"] and ip.version == 4 and
                                      ip in ipaddress.ip_network(f"{a['ip']}/{a['prefix']}", strict=False))
        if ip.version == 6 and not a["ip6"]:
            return "unreach", None
        if local:
            return ("open", random.randint(1, 4)) if (a["ip"] and ip.version == 4 and ip in ipaddress.ip_network(
                f"{a['ip']}/{a['prefix']}", strict=False)) else ("timeout", None)
        return ("open", random.randint(18, 45)) if a["inet"] else ("timeout", None)

    def probes(self, specs):
        time.sleep(self.delay)
        return {s["key"]: self._probe(s) for s in specs}

    def diagnostics(self):
        return "demo diagnostics\n" + json.dumps(self.snapshot(), ensure_ascii=False, indent=1)

    def autostart_enabled(self):
        return False

    def set_autostart(self, on):
        return True
