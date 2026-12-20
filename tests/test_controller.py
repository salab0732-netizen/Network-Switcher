# -*- coding: utf-8 -*-
"""سيناريوهات كاملة على DemoBackend (يحاكي ويندوز: الأولوية وحدها لا تمنع الشبكة المحلية/IPv6،
وقواعد العزل تحجب فعلاً)."""
import json

from nsw.backend import DemoBackend
from nsw.config import load_journal

WIFI, ETH, PHONE = 12, 7, 21


def ready(ctl_factory, **kw):
    c = ctl_factory(**kw)
    assert c.refresh(wait=True)
    return c


def test_first_run_suggests_roles_bound_by_guid(ctl_factory):
    c = ready(ctl_factory)
    assert c.cfg["internet_if"] == "Wi-Fi" and c.cfg["intranet_if"] == "Ethernet"
    assert c.cfg["internet_guid"].startswith("{1111") and c.cfg["intranet_guid"].startswith("{7777")
    assert c.cfg["mode"] == ""          # لا وضع مفروض قبل اختيار المستخدم


def test_priority_only_leaves_intranet_reachable(ctl_factory):
    """توصيف v9: «الأولوية فقط» لا تعزل — الشبكة الداخلية تبقى قابلة للوصول (S1)."""
    c = ready(ctl_factory)
    c.cfg["isolation"] = "none"
    r = c.switch("internet")
    assert r["ok"] and c.health["isolation"] == "none"
    assert c.health["intra_ms"] >= 0      # البوابة الداخلية تجيب رغم «وضع الإنترنت»


def test_switch_intranet_isolates_wifi_and_phone(ctl_factory):
    c = ready(ctl_factory)
    r = c.switch("intranet")
    be = c.backend
    assert r["ok"], r
    assert be.fw == {be.ads[WIFI]["guid"], be.ads[PHONE]["guid"]}
    assert c.health["isolation"] == "verified" and not c.health["leaks"]
    assert c.health["inet_ms"] == -1 and c.health["intra_ms"] >= 0
    assert be.ads[ETH]["metric"] == 5 and be.ads[WIFI]["metric"] == 500
    j = load_journal(c.journal_path)
    assert set(j["originals"]) >= {be.ads[ETH]["guid"], be.ads[WIFI]["guid"]}
    assert j["originals"][be.ads[WIFI]["guid"]]["auto4"] == "Enabled"
    assert j["pending"] is None
    assert c.cfg["mode"] == "intranet" and c.current_mode() == "intranet"
    assert not c.drift()


def test_switch_internet_isolates_intranet(ctl_factory):
    c = ready(ctl_factory)
    c.switch("intranet")
    r = c.switch("internet")
    be = c.backend
    assert r["ok"]
    assert be.fw == {be.ads[ETH]["guid"]}           # الهاتف (مصدر إنترنت) غير محجوب
    assert c.health["isolation"] == "verified"
    assert c.health["inet_ms"] > 0 and c.health["intra_ms"] == -1
    assert c.health["inet6"] is True


def test_firewall_off_is_reported(ctl_factory):
    be = DemoBackend(delay=0)
    be.fw_enabled = False
    c = ready(ctl_factory, backend=be)
    c.switch("internet")
    assert c.health["isolation"] == "fw_off"
    assert any("جدار حماية" in m for _, m in c.logs)


def test_missing_rule_detected_and_reconciled(ctl_factory):
    c = ready(ctl_factory)
    c.switch("intranet")
    be = c.backend
    be.fw.discard(be.ads[WIFI]["guid"])            # قاعدة حُذفت من الخارج
    c.refresh(wait=True)
    assert any("Wi-Fi" in d for d in c.drift())
    c.check_health(force=True)
    assert c.health["isolation"] == "leak"         # الواي فاي يصل للإنترنت ⇒ تسرّب حقيقي
    assert any("Wi-Fi" in l for l in c.health["leaks"])
    c._last_reconcile = 0
    r = c.reconcile()
    assert r and r["ok"] and be.ads[WIFI]["guid"] in be.fw and not c.drift()


def test_reconcile_noop_when_consistent_and_rate_limited(ctl_factory):
    c = ready(ctl_factory)
    assert c.reconcile() is None                   # لا وضع مفروض
    c.switch("internet")
    assert c.reconcile() is None


def test_reset_restores_everything(ctl_factory):
    c = ready(ctl_factory)
    c.switch("intranet")
    c.switch("internet")
    r = c.reset()
    be = c.backend
    assert r["ok"] and not be.fw
    assert all(a["auto"] == "Enabled" and a["metric"] == 25 for a in be.ads.values())
    j = load_journal(c.journal_path)
    assert not j["originals"] and c.cfg["mode"] == "" and c.health["isolation"] == "off"


def test_reset_cleans_legacy_v9_metrics(ctl_factory):
    be = DemoBackend(delay=0)
    be.ads[WIFI].update(metric=5, auto="Disabled")
    be.ads[PHONE].update(metric=5, auto="Disabled")     # أولوية يتيمة من 9.x
    be.ads[ETH].update(metric=500, auto="Disabled")
    c = ready(ctl_factory, backend=be)
    c.reset()
    _, p = be.calls[-1]
    assert set(p["legacy"]) == {WIFI, PHONE, ETH}
    assert all(a["auto"] == "Enabled" for a in be.ads.values())


def test_v9_config_migrates_without_enforcing(ctl_factory):
    c = ready(ctl_factory, cfg={"mode": "internet", "internet_if": "Wi-Fi", "intranet_if": "Ethernet",
                                "intranet_subnets": "10.0.0.0/8"})
    assert c.cfg["mode"] == ""                     # لا عزل مفاجئ عند الترقية
    assert c.cfg["intranet_guid"].startswith("{7777")
    assert "intranet_subnets" not in c.cfg


def test_renamed_adapter_keeps_role(ctl_factory):
    c = ready(ctl_factory)
    c.backend.ads[ETH]["name"] = "LAN-DTW"
    c.refresh(wait=True)
    assert c.intra()["index"] == ETH and c.cfg["intranet_if"] == "LAN-DTW"


class FailingIntranet(DemoBackend):
    def apply(self, p):
        if p["mode"] == "intranet":
            self.calls.append(("apply", p))
            return {"ok_ps": True, "best": WIFI, "added": [], "errors": ["Access is denied."],
                    "win_status": "Up", "disabled": [], "rules": 0}
        return super().apply(p)


def test_failure_rolls_back_to_previous_mode(ctl_factory):
    c = ready(ctl_factory, backend=FailingIntranet(delay=0))
    assert c.switch("internet")["ok"]
    r = c.switch("intranet")
    assert not r["ok"]
    assert c.cfg["mode"] == "internet"
    assert [p["mode"] for k, p in c.backend.calls if k == "apply"][-1] == "internet"   # تراجع
    assert any("تم رفض الوصول" in m for _, m in c.logs)                                # رسالة عربية


def test_pending_switch_is_completed_on_startup(ctl_factory, tmp_path):
    c = ready(ctl_factory)
    with open(c.journal_path, "w", encoding="utf-8") as f:
        json.dump({"pending": {"mode": "intranet", "ts": 1.0}}, f)
    r = c.recover_pending()
    assert r and r["ok"] and c.cfg["mode"] == "intranet"
    assert load_journal(c.journal_path)["pending"] is None


def test_plan_errors(ctl_factory):
    c = ready(ctl_factory)
    c.backend.ads[ETH]["status"] = "Disconnected"
    c.refresh(wait=True)
    r = c.switch("intranet")
    assert not r["ok"] and "غير موصول" in r["msg"]
    c2 = ready(ctl_factory, admin=False)
    assert "صلاحيات" in c2.switch("internet")["msg"]


def test_intranet_without_gateway_uses_manual_gateway(ctl_factory):
    be = DemoBackend(delay=0)
    be.ads[ETH]["gw"] = ""
    c = ready(ctl_factory, backend=be)
    assert "بلا بوابة" in c.switch("intranet")["msg"]
    c.cfg["intranet_gw"] = "10.32.0.1"
    c.switch("intranet")
    _, p = be.calls[-1]
    assert p["gw_route"] == "10.32.0.1"


def test_strict_disable_method(ctl_factory):
    c = ready(ctl_factory)
    c.cfg["isolation"] = "disable"
    be = c.backend
    assert c.switch("intranet")["ok"]
    assert be.ads[WIFI]["status"] == "Disabled" and not be.fw
    j = load_journal(c.journal_path)
    assert be.ads[WIFI]["guid"] in j["disabled_by_us"]
    assert c.health["isolation"] == "verified"
    assert c.switch("internet")["ok"]
    assert be.ads[WIFI]["status"] == "Up" and be.ads[ETH]["status"] == "Disabled"
    j = load_journal(c.journal_path)
    assert be.ads[WIFI]["guid"] not in j["disabled_by_us"] and be.ads[ETH]["guid"] in j["disabled_by_us"]
    c.reset()
    assert all(a["status"] != "Disabled" for a in be.ads.values())
    assert not load_journal(c.journal_path)["disabled_by_us"]


def test_internet_source_failover_to_phone(ctl_factory):
    c = ready(ctl_factory)
    be = c.backend
    be.ads[WIFI]["status"] = "Disconnected"
    be.ads[PHONE].update(status="Up", ip="192.168.42.10", gw="192.168.42.129")
    c.refresh(wait=True)
    r = c.switch("internet")
    assert r["ok"] and c.cfg["internet_if"] == "Ethernet 3"
    assert be.fw == {be.ads[ETH]["guid"]}


def test_cli_changes_are_picked_up(ctl_factory):
    c = ready(ctl_factory)
    import time
    time.sleep(0.02)
    cfg = dict(c.cfg, mode="intranet")
    with open(c.cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    import os
    os.utime(c.cfg_path, (time.time() + 5, time.time() + 5))
    c.refresh(wait=True)
    assert c.cfg["mode"] == "intranet"


def test_status_shape(ctl_factory):
    c = ready(ctl_factory)
    c.switch("internet")
    s = c.status()
    assert s["mode"] == "internet" and s["enforced_mode"] == "internet"
    assert s["internet"]["name"] == "Wi-Fi" and s["health"]["isolation"] == "verified"
    json.dumps(s)
