# -*- coding: utf-8 -*-
"""اختبار دخان على ويندوز حقيقي (CI على windows-latest).

آمن لجهاز CI (محوّل شبكة واحد يتصل عبره بـ GitHub):
- القراءة الكاملة عبر الجلسة الدائمة وقياس زمنها.
- قواعد العزل تُنشأ لمحوّل الجهاز **معطّلة** (fw_test_disabled) ثم تُحذف بالاستعادة — تتحقق من
  صحة أوامر New-NetFirewallRule وأسماء القواعد وقراءتها في الحالة.
- تغيير الأولوية والاستعادة من السجل على المحوّل نفسه (لا يقطع الاتصال: محوّل وحيد).
- تصنيف «blocked» الحقيقي: قاعدة حجب مفعّلة لعنوان واحد فقط (1.0.0.1:443) ثم حذفها.
- ICMP أصلي، وأحداث تغيّر الشبكة، و drift/plan على الحالة الحقيقية.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("NETSWITCH_DATA_DIR", os.path.join(os.environ.get("RUNNER_TEMP", os.getcwd()), "nsdata"))

from nsw.common import setup_logging  # noqa: E402
from nsw.backend import WinBackend  # noqa: E402
from nsw.config import original_from_adapter  # noqa: E402
from nsw.classify import managed  # noqa: E402
from nsw import probe  # noqa: E402
from nsw.ps import ps_json  # noqa: E402
from nsw.winevents import NetChangeWatcher  # noqa: E402

setup_logging(debug=True)
results = []


def check(name, ok, info=None):
    results.append({"check": name, "ok": bool(ok), "info": info})
    print(("PASS " if ok else "FAIL ") + name + (f"  {info}" if info is not None else ""), flush=True)


be = WinBackend()
t = time.time()
snap = be.snapshot()
t1 = time.time() - t
t = time.time()
snap2 = be.snapshot()
t2 = time.time() - t
check("snapshot", snap and snap["adapters"], {"first_s": round(t1, 2), "second_s": round(t2, 2)})
check("persistent session faster than first call", t2 < max(t1, 1.0) * 1.5, round(t2, 2))
ads = managed(snap["adapters"])
a = next((x for x in ads if x.get("index") == snap.get("best")), ads[0] if ads else None)
check("default-route adapter found", a is not None, a and {k: a.get(k) for k in ("name", "index", "guid", "ip", "gw", "metric", "auto", "iftype")})
check("guid normalised", a and a.get("guid", "").startswith("{"))
check("firewall profiles read", len(snap.get("fw_profiles", [])) == 3, snap.get("fw_profiles"))

# 1) قواعد العزل (معطّلة) ⇒ حالة ⇒ استعادة
r = be.apply({"mode": "internet", "method": "firewall", "win": 0, "win_guid": "",
              "lose": [{"index": a["index"], "guid": a["guid"], "alias": a["name"]}],
              "demote": [], "enable": [], "reenable": [], "gw_route": "", "remove": [],
              "fw_test_disabled": True})
check("apply firewall (disabled rules)", r.get("ok_ps") and r.get("rules") == 12, {"rules": r.get("rules"), "errors": r.get("errors")})
s = be.snapshot()
aa = next(x for x in s["adapters"] if x["guid"] == a["guid"])
check("snapshot sees isolation rules", aa.get("fw") is True)
d, _ = ps_json("$r=Get-NetFirewallRule -Group NetworkSwitcher | Select-Object -First 1; $f=$r | Get-NetFirewallInterfaceFilter; "
               "[pscustomobject]@{ enabled=\"$($r.Enabled)\"; alias=@($f.InterfaceAlias) } | ConvertTo-Json -Compress")
check("rule bound to the adapter and disabled", d and d.get("enabled") == "False" and a["name"] in (d.get("alias") or [d.get("alias")]), d)
r = be.reset({"restore": [], "legacy": [], "reenable": [], "remove": []})
check("reset removes all rules", r.get("ok_ps") and r.get("rules") == 0, r)

# 2) الأولوية + السجل + الاستعادة الدقيقة
orig = original_from_adapter(a)
r = be.apply({"mode": "internet", "method": "none", "win": a["index"], "win_guid": a["guid"], "lose": [],
              "demote": [], "enable": [], "reenable": [], "gw_route": "", "remove": [], "fw_test_disabled": True})
s = be.snapshot()
aa = next(x for x in s["adapters"] if x["guid"] == a["guid"])
check("apply sets winner metric 5 and route stays best", r.get("ok_ps") and aa["metric"] == 5 and r.get("best") == a["index"],
      {"metric": aa["metric"], "best": r.get("best"), "errors": r.get("errors")})
r = be.reset({"restore": [dict(orig, guid=a["guid"], index=a["index"])], "legacy": [], "reenable": [], "remove": []})
s = be.snapshot()
aa = next(x for x in s["adapters"] if x["guid"] == a["guid"])
check("reset restores original metric", r.get("ok_ps") and a["guid"] in r.get("restored", []) and
      (aa["auto"] == "Enabled" if orig["auto4"] == "Enabled" else aa["metric"] == orig["metric4"]),
      {"orig": orig, "now": {"metric": aa["metric"], "auto": aa["auto"]}})

# 3) الفحوص
st, ms = probe.tcp_probe("140.82.112.3", 443)     # github.com
check("tcp probe open", st == "open", (st, ms))
if a.get("ip"):
    st, ms = probe.tcp_probe("140.82.112.3", 443, src=a["ip"])
    check("tcp probe with source bind", st == "open", (st, ms))
st, ms = probe.icmp_probe("127.0.0.1")
check("native ICMP", st == "open", (st, ms))
ps_json("New-NetFirewallRule -Name NetSwitchSmokeBlock -DisplayName NetSwitchSmokeBlock -Direction Outbound -Action Block "
        "-Protocol TCP -RemoteAddress 1.0.0.1 -RemotePort 443 | Out-Null; '{}'")
time.sleep(1)
st, ms = probe.tcp_probe("1.0.0.1", 443, timeout=3)
ps_json("Remove-NetFirewallRule -Name NetSwitchSmokeBlock; '{}'")
check("firewall block classified as 'blocked'", st == "blocked", st)

# 4) أحداث الشبكة
w = NetChangeWatcher(lambda: None)
check("network change notifications register", w.active)
w.close()

diag = be.diagnostics()
check("diagnostics", "Isolation rules" in diag and len(diag) > 200, len(diag))
be.close()

out = os.path.join(os.environ.get("RUNNER_TEMP", "."), "win_smoke.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(results, f, ensure_ascii=False, indent=1, default=str)
bad = [r for r in results if not r["ok"]]
print(f"\n{len(results) - len(bad)}/{len(results)} passed")
sys.exit(1 if bad else 0)
