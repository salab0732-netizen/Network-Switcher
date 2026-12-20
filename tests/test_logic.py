"""اختبارات توصيفية لـ netswitch.py v9.0.
كل اختبار يؤكد السلوك *الصحيح* المطلوب في مقترح Issue #3؛ فشل الاختبار = تأكيد الخلل.
"""
import json, threading, time, types
import pytest


def ad(name, index, desc="", status="Up", media="802.3", ip="", gw="", prefix=24, metric=25, dns=None):
    a = {"name": name, "index": index, "desc": desc, "status": status, "media": media,
         "ip": ip, "prefix": prefix, "gw": gw, "metric": metric, "auto": "True", "dns": dns or []}
    return a


def finish(ns, ads):
    for a in ads:
        a["is_wifi"] = ns.is_wifi(a)
        a["up"] = a["status"].lower() == "up"
    return ads


class FakeBackend:
    def __init__(self, inet_by_ip=None):
        self.inet_by_ip = inet_by_ip or {}
        self.applied = []
    def internet_by_source(self, ips):
        return {i: self.inet_by_ip.get(i, False) for i in ips}
    def apply(self, cfg):
        self.applied.append(cfg)
        return {"best": cfg["intra"] if cfg["mode"] == "intranet" else cfg["inet"], "added": [], "errors": []}


def fake_app(ns, ads, cfg=None, best=0, backend=None, **snap):
    logs = []
    s = types.SimpleNamespace()
    s.snap = {"adapters": ads, "best": best, "inet_ms": snap.get("inet_ms", 20), "intra_ms": snap.get("intra_ms", 2)}
    s.cfg = dict(ns.DEFAULT_CFG, **(cfg or {}))
    s.backend = backend or FakeBackend()
    s.admin = True
    s.busy = False
    s.logs = logs
    s.log_ui = lambda m, l="info": logs.append((l, m))
    s.notify = lambda m, l="info": logs.append((l, m))
    s.ui = lambda fn: None
    s._fill_settings = lambda: None
    s._render = lambda: None
    s.show_page = lambda k: None
    # ربط دوال App الحقيقية بالكائن المزيف
    for n in ("_adapter", "intra_gw", "current_mode", "_pick_internet", "_detect_worker", "request_mode"):
        setattr(s, n, types.MethodType(getattr(ns.App, n), s))
    return s


# ─────────────────────── تصنيف المحوّلات (S12) ───────────────────────
@pytest.mark.parametrize("name,desc,media,expected", [
    ("Wi-Fi", "Intel(R) Wi-Fi 6 AX201 160MHz", "Native 802.11", True),
    ("Connexion réseau sans fil", "Qualcomm Atheros", "Native 802.11", True),
    ("WLAN", "Realtek RTL8821CE", "", True),
    ("لاسلكي", "Realtek RTL8821CE 802.11ac PCIe Adapter", "", True),   # الوصف يحمل 802.11
    ("شبكة لاسلكية", "MediaTek MT7921 Adapter", "", True),            # بلا أي كلمة إنجليزية
    ("Ethernet", "Realtek PCIe GbE Family Controller", "802.3", False),
])
def test_S12_is_wifi_localized(ns, name, desc, media, expected):
    assert ns.is_wifi({"name": name, "desc": desc, "media": media}) is expected


@pytest.mark.parametrize("desc,expected", [
    ("Remote NDIS based Internet Sharing Device", True),
    ("Remote NDIS Compatible Device", True),
    ("Apple Mobile Device Ethernet", True),          # مشاركة iPhone عبر USB
    ("Samsung Mobile USB Remote NDIS Network Device", True),
    ("Realtek USB GbE Family Controller", False),
])
def test_is_sharing_tethers(ns, desc, expected):
    assert ns.is_sharing({"name": "Ethernet 3", "desc": desc, "media": "802.3"}) is expected


# ─────────────────────── الاكتشاف التلقائي (B6) ───────────────────────
def test_B6_unplugged_cable_must_not_make_phone_the_intranet(ns):
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1"),
        ad("Ethernet 3", 21, "Remote NDIS based Internet Sharing Device", ip="192.168.42.10", gw="192.168.42.129"),
        ad("Ethernet", 7, "Realtek PCIe GbE Family Controller", status="Disconnected"),
    ])
    app = fake_app(ns, ads, backend=FakeBackend({"192.168.1.34": True, "192.168.42.10": True}))
    app._detect_worker(silent=True)
    assert app.cfg["internet_if"] == "Wi-Fi"
    # المطلوب: الداخلية = الكابل (حتى لو مفصول) وليس هاتف المشاركة
    assert app.cfg["intranet_if"] == "Ethernet", f"اختير {app.cfg['intranet_if']!r} شبكةً داخلية"


def test_B6_cable_carrying_internet_keeps_roles(ns):
    """الكابل يحمل الإنترنت بعد تبديل الكابلات والواي فاي مطفأ: يجب ألا تنقلب الأدوار بصمت."""
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", status="Disconnected"),
        ad("Ethernet", 7, "Realtek PCIe GbE Family Controller", ip="10.32.4.17", gw="10.32.0.1", prefix=16),
    ])
    app = fake_app(ns, ads, cfg={"internet_if": "Wi-Fi", "intranet_if": "Ethernet"},
                   backend=FakeBackend({"10.32.4.17": True}))
    app._detect_worker(silent=True)
    assert app.cfg["intranet_if"] == "Ethernet", f"الكابل نُقل إلى دور: internet_if={app.cfg['internet_if']!r}, intranet_if={app.cfg['intranet_if']!r}"


def test_B6_arabic_named_ethernet_ranked_as_intranet(ns):
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1"),
        ad("Ethernet 2", 30, "Realtek USB GbE Family Controller", ip="172.20.0.5", gw="172.20.0.1"),  # محوّل USB إضافي
        ad("إيثرنت", 7, "Realtek PCIe GbE Family Controller", ip="10.32.4.17", gw="10.32.0.1", prefix=16),
    ])
    app = fake_app(ns, ads, backend=FakeBackend({"192.168.1.34": True}))
    app._detect_worker(silent=True)
    # المحوّل المدمج (اسمه بالعربية) يجب ألا يخسر أمام محوّل USB لمجرد أن اسمه يحتوي "Ethernet"
    assert app.cfg["intranet_if"] == "إيثرنت", f"اختير {app.cfg['intranet_if']!r}"


# ─────────────────────── اختيار مصدر الإنترنت (B4/S15) ───────────────────────
def test_B4_pick_internet_must_not_silently_take_another_lan(ns):
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", status="Disconnected"),
        ad("Ethernet", 7, "Realtek PCIe GbE", ip="10.32.4.17", gw="10.32.0.1", prefix=16),
        ad("Ethernet 2", 30, "Realtek USB GbE", ip="172.20.0.5", gw="172.20.0.1"),  # شبكة داخلية ثانية
    ])
    app = fake_app(ns, ads, cfg={"internet_if": "Wi-Fi", "intranet_if": "Ethernet"})
    picked = app._pick_internet()
    assert picked is None or picked["name"] == "Wi-Fi", f"اعتُبر {picked['name']!r} مصدر إنترنت دون أي فحص"


def test_B4_switch_manages_all_other_adapters(ns, monkeypatch):
    """وضع الداخلية مع واي فاي + هاتف متصلين: يجب أن تشمل العملية كل المحوّلات غير الداخلية."""
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1", metric=5),
        ad("Ethernet 3", 21, "Remote NDIS based Internet Sharing Device", ip="192.168.42.10", gw="192.168.42.129"),
        ad("Ethernet", 7, "Realtek PCIe GbE", ip="10.32.4.17", gw="10.32.0.1", prefix=16),
    ])
    be = FakeBackend()
    app = fake_app(ns, ads, cfg={"internet_if": "Ethernet 3", "intranet_if": "Ethernet"}, backend=be, best=21)
    captured = {}
    class T:
        def __init__(self, target, args=(), daemon=None, **k): captured["args"] = args
        def start(self): pass
    monkeypatch.setattr(ns.threading, "Thread", T)
    app.mode_cards = {m: types.SimpleNamespace(set_busy=lambda *a: None, set_enabled=lambda *a: None) for m in ("internet", "intranet")}
    app._apply_worker = lambda *a: None
    app.request_mode("intranet")
    payload = captured["args"][1]
    touched = {payload["inet"], payload["intra"]}
    assert 12 in touched, f"الواي فاي (أولويته اليدوية 5 من قبل) خارج العملية؛ المحوّلات المعالجة فقط {sorted(touched)}"


def test_B4_reset_restores_every_touched_adapter(ns):
    """زر الاستعادة يبني حمولة لمحوّلين فقط؛ المحوّلات التي لُمست سابقاً لا تُستعاد."""
    import inspect
    src = inspect.getsource(ns.App.reset_windows)
    assert "touched" in src or "journal" in src, "لا يوجد سجل للمحوّلات التي عُدّلت سابقاً"


# ─────────────────────── اكتشاف الوضع والواجهة (S14/B2) ───────────────────────
def test_S14_vpn_best_route_hides_real_mode(ns):
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1", metric=5),
        ad("Ethernet", 7, "Realtek PCIe GbE", ip="10.32.4.17", gw="10.32.0.1", metric=500),
    ])
    # WireGuard/Xray مستبعد من القائمة لكنه يملك أفضل مسار (فهرس 55)
    app = fake_app(ns, ads, cfg={"internet_if": "Wi-Fi", "intranet_if": "Ethernet"}, best=55)
    assert app.current_mode() == "internet", "مع VPN فعّال لا يتعرّف البرنامج على وضع الإنترنت"


def test_B2_ui_claims_intranet_stopped_without_measuring(ns):
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1", metric=5),
        ad("Ethernet", 7, "Realtek PCIe GbE", ip="10.32.4.17", gw="10.32.0.1", metric=500),
    ])
    app = fake_app(ns, ads, cfg={"internet_if": "Wi-Fi", "intranet_if": "Ethernet"}, best=12, intra_ms=2)
    calls = {}
    class Pill:
        def __init__(self, k): self.k = k
        def set(self, text, color): calls[self.k] = text
    class Any:
        def __getattr__(self, n): return lambda *a, **k: None
    app.lat_inet, app.lat_intra = Pill("inet"), Pill("intra")
    app.mode_cards = {m: Any() for m in ("internet", "intranet")}
    app.hero_title = app.hero_sub = app.card_inet = app.card_intra = Any()
    app._hero_icons = {}
    ns.App._render(app)
    # البوابة الداخلية تجيب خلال 2 ms، أي أن الداخلية غير معزولة
    assert "متوقفة" not in calls["intra"], f"الواجهة تعرض {calls['intra']!r} والبوابة الداخلية تجيب فعلياً"


# ─────────────────────── الإعدادات ───────────────────────
def test_cfg_migration_overwrites_user_subnet(ns):
    with open(ns.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"intranet_subnets": "10.32.0.0/16"}, f)
    cfg = ns.load_cfg()
    assert cfg["intranet_subnets"] == "10.32.0.0/16", "نطاق المستخدم يُستبدل بالقيم الافتراضية عند كل تحميل"


def test_B26_cfg_types_are_validated(ns):
    with open(ns.CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump({"added_routes": "not-a-list", "intranet_gw": "1.2.3.4; Remove-Item C:\\x", "mode": 7}, f)
    cfg = ns.load_cfg()
    assert isinstance(cfg["added_routes"], list), "لا تحقق من أنواع القيم في config.json"


@pytest.mark.parametrize("gw", ["0.0.0.0", "255.255.255.255", "224.0.0.1"])
def test_gateway_validation_rejects_non_unicast(ns, gw):
    assert not ns._IP_RE.match(gw), f"{gw} مقبول كبوابة"


# ─────────────────────── التوقيت (B9) ───────────────────────
def test_B9_post_switch_refresh_is_not_skipped(ns):
    ads = finish(ns, [ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1")])
    app = fake_app(ns, ads)
    app._snap_lock = threading.Lock()
    app._first_snap = False
    calls = []
    class SlowBackend:
        def snapshot(self, intra_ping=""):
            calls.append(time.time()); time.sleep(7.5)   # قراءة بطيئة واقعية (أقل من مهلة 25 ث)
            return {"adapters": ads, "best": 12, "inet_ms": 20, "intra_ms": -1}
    app.backend = SlowBackend()
    app.hero_title = types.SimpleNamespace(configure=lambda **k: None)
    bg = threading.Thread(target=ns.App._refresh_worker, args=(app,)); bg.start()
    time.sleep(0.2)
    ns.App._refresh_worker(app, wait=True)     # ما يُستدعى بعد التبديل
    bg.join()
    assert len(calls) == 2, "التحديث بعد التبديل تُخطّي لأن مهلة القفل 6 ث أقصر من القراءة"


# ─────────────────────── PowerShell والمهام المجدولة (B11/B12) ───────────────────────
def test_B11_powershell_stderr_reaches_log(ns):
    import inspect
    src = inspect.getsource(ns.ps_json)
    mod = inspect.getsource(ns)
    # السجل مضبوط على INFO بينما stderr يُكتب بـ log.debug ⇒ لا يظهر أبداً
    assert not ("log.debug(f\"ps stderr" in src and "level=logging.INFO" in mod), \
        "stderr الخاص بـ PowerShell يُسجَّل بمستوى DEBUG بينما السجل INFO فيضيع"


def test_B12_autostart_task_survives_battery(ns, monkeypatch):
    seen = {}
    def fake_run(args, timeout=20):
        seen["args"] = args
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(ns, "run_hidden", fake_run)
    ns.WinBackend().set_autostart(True)
    joined = " ".join(seen["args"])
    assert "/XML" in joined or "DisallowStartIfOnBatteries" in joined, \
        "schtasks /Create بالقيم الافتراضية: لا يبدأ على البطارية ويتوقف بعد 72 ساعة"


@pytest.mark.parametrize("script", ["APPLY_PS", "SNAPSHOT_PS", "DETECT_PS", "ENABLE_PS"])
def test_B11_scripts_do_not_swallow_errors(ns, script):
    assert "$ErrorActionPreference='SilentlyContinue'" not in getattr(ns, script), "كل الأخطاء تُبتلع"


# ─────────────────────── التحليل الساكن للسكربتات (B3/B10/B1) ───────────────────────
def test_B3_route_pinned_for_ipv6_too(ns):
    assert "::/0" in ns.APPLY_PS, "PinRoute لـ IPv4 فقط؛ لا معالجة لمسار ::/0"


def test_B3_verification_checks_ipv6(ns):
    assert "2001:4860:4860::8888" in ns.APPLY_PS or "AddressFamily IPv6" in ns.APPLY_PS.split("Find-NetRoute")[1], \
        "التحقق عبر 8.8.8.8 فقط"


def test_B1_isolation_uses_firewall(ns):
    assert "NetFirewallRule" in ns.APPLY_PS, "لا عزل حقيقي: تغيير الأولوية فقط"


def test_B10_loser_metric_set_before_winner(ns):
    line = [l for l in ns.APPLY_PS.splitlines() if l.strip().startswith("'intranet'")][0]
    assert line.index("SetM $c.inet 500") < line.index("SetM $c.intra 5"), "لحظة تعادل: الفائز 5 قبل أن يصبح الخاسر 500"


def test_B8_snapshot_worst_case_shorter_than_poll(ns):
    # مجموع مهل الفحوص المضمّنة في SNAPSHOT_PS (بالميلي ثانية) + إقلاع PowerShell المقدّر 800 ms
    worst = 1000 + 1500 + 2500 + 1000 + 800   # ping إنترنت + TCP + HTTP + ping داخلية + الإقلاع
    assert worst < ns.App.POLL_MS, f"أسوأ قراءة ≈ {worst} ms أطول من فترة الاستطلاع {ns.App.POLL_MS} ms"


# ─────────────────────── خاص بـ v9.1 ───────────────────────
def test_v91_iphone_tether_not_taken_as_intranet(ns):
    """مشاركة iPhone عبر USB لا تُعرف كهاتف، فتُعامل ككابل سلكي وتُختار داخليةً إن كان الكابل مفصولاً."""
    ads = finish(ns, [
        ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", status="Disconnected"),
        ad("Ethernet 4", 25, "Apple Mobile Device Ethernet", ip="172.20.10.2", gw="172.20.10.1"),
        ad("Ethernet", 7, "Realtek PCIe GbE Family Controller", status="Disconnected"),
    ])
    app = fake_app(ns, ads, backend=FakeBackend({"172.20.10.2": True}))
    app._detect_worker(silent=True)
    assert app.cfg["intranet_if"] == "Ethernet", f"اختير {app.cfg['intranet_if']!r} شبكةً داخلية"


def test_S13_hyperv_external_switch_still_usable(ns):
    """مع Hyper-V External Switch تصبح الشبكة الحقيقية vEthernet؛ يجب ألا تُستبعد."""
    a = {"name": "vEthernet (External)", "desc": "Hyper-V Virtual Ethernet Adapter", "media": "802.3"}
    assert not ns.is_virtual(a), "المحوّل الذي يحمل الشبكة الفعلية يُستبعد كافتراضي"
