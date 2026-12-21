# -*- coding: utf-8 -*-
"""منطق خالص (بلا ويندوز ولا واجهة): تصنيف المحوّلات، الاكتشاف، خطة العزل، استنتاج الوضع.

كل الدوال هنا تعمل على قواميس المحوّلات كما يُرجعها SNAPSHOT_PS، فتُختبر على أي نظام.
"""
from .common import norm_guid

# IANA ifType: 6 = Ethernet، 71 = 802.11، 243/244 = WWAN (خلوي)
IFTYPE_ETHERNET = 6
IFTYPE_WIFI = 71
IFTYPE_WWAN = (243, 244)

WIFI_KEYS = ("wi-fi", "wifi", "wireless", "wlan", "802.11", "sans fil", "لاسلكي", "واي فاي", "وايفاي")
SHARING_KEYS = ("internet sharing", "rndis", "remote ndis", "tether", "cellular", "wwan",
                "mobile broadband", "apple mobile device", "iphone", "ipheth")
VIRTUAL_KEYS = ("kaspersky", "vpn", "wireguard", "wintun", "openvpn", "fortinet", "anyconnect",
                "zerotier", "tailscale", "nordlynx", "tap-", "virtual", "vmware", "loopback",
                "virtualbox", "npcap", "wi-fi direct", "bluetooth", "kernel debug")
# محوّلات Hyper-V الداخلية فقط (Default Switch / WSL) — أما External Switch فيحمل الشبكة الفعلية.
# «Microsoft Hyper-V Network Adapter» داخل جهاز افتراضي هو بطاقة الشبكة الحقيقية للضيف (لا يُستبعد).
HYPERV_INTERNAL_KEYS = ("default switch", "wsl", "internal")
ETHERNET_KEYS = ("ethernet", "إيثرنت", "ايثرنت", "802.3", "gbe", "local area connection",
                 "connexion au réseau local")


def _txt(a, media=True):
    s = f"{a.get('name', '')} {a.get('desc', '')}"
    if media:
        s += f" {a.get('media', '')}"
    return s.lower()


def _iftype(a):
    try:
        return int(a.get("iftype") or 0)
    except (TypeError, ValueError):
        return 0


def is_wifi(a):
    return _iftype(a) == IFTYPE_WIFI or any(k in _txt(a) for k in WIFI_KEYS)


def is_sharing(a):
    """محوّل مشاركة إنترنت/هاتف/خلوي (USB tether, RNDIS, iPhone) = مصدر إنترنت لا شبكة داخلية."""
    return _iftype(a) in IFTYPE_WWAN or any(k in _txt(a) for k in SHARING_KEYS)


def is_virtual(a):
    """محوّل افتراضي/VPN — ليس بطاقة شبكة حقيقية فلا يُدار ولا يُعزل.
    استثناء: «Hyper-V Virtual Ethernet Adapter» لمحوّل External Switch هو الشبكة الحقيقية."""
    name = str(a.get("name", "")).lower()
    desc = str(a.get("desc", "")).lower()
    if "hyper-v virtual ethernet adapter" in desc:
        return any(k in name for k in HYPERV_INTERNAL_KEYS)
    return any(k in f"{name} {desc}" for k in VIRTUAL_KEYS)


def is_usb(a):
    return "usb" in _txt(a, media=False)


def is_ethernet_name(a):
    return _iftype(a) == IFTYPE_ETHERNET or any(k in _txt(a) for k in ETHERNET_KEYS)


def is_internet_candidate(a):
    return is_wifi(a) or is_sharing(a)


def status_of(a):
    return str(a.get("status") or "").lower()


def is_up(a):
    return status_of(a) == "up"


def annotate(adapters):
    """يضيف حقولاً مشتقة لكل محوّل (مرة واحدة بعد كل قراءة)."""
    for a in adapters:
        a["guid"] = norm_guid(a.get("guid"))
        a["is_wifi"] = is_wifi(a)
        a["is_sharing"] = is_sharing(a)
        a["virtual"] = is_virtual(a)
        a["up"] = is_up(a)
    return adapters


def managed(adapters):
    """المحوّلات الحقيقية التي يديرها البرنامج (يغيّر أولويتها ويعزلها)."""
    return [a for a in adapters if not a.get("virtual", is_virtual(a))]


def find_adapter(adapters, guid="", name=""):
    """البحث بالـ GUID أولاً (ثابت عند إعادة التسمية)، ثم بالاسم."""
    g = norm_guid(guid)
    if g:
        for a in adapters:
            if a.get("guid") == g:
                return a
    if name:
        for a in adapters:
            if a.get("name") == name:
                return a
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  الاكتشاف التلقائي (يقترح فقط؛ الواجهة تطلب الحفظ)
# ══════════════════════════════════════════════════════════════════════════════
def intranet_rank(a):
    st = status_of(a)
    return (0 if not is_usb(a) else 1,                 # البطاقة المدمجة قبل محوّلات USB/Dock
            0 if is_ethernet_name(a) else 1,            # يعمل مع أسماء ويندوز العربية/الفرنسية
            0 if (a.get("up") and a.get("ip")) else 1 if st == "disabled" else 2,
            0 if a.get("gw") else 1)


def internet_rank(a):
    return (0 if (a.get("up") and a.get("ip")) else 1, 0 if a.get("is_wifi") else 1)


def detect_roles(adapters, internet_by_ip=None):
    """يُرجع (محوّل الإنترنت، محوّل الداخلية) المقترحين أو None.
    - الداخلية: الكابل السلكي (ليس واي فاي ولا مشاركة هاتف) حتى لو كان مفصولاً أو يحمل الإنترنت.
    - الإنترنت: واي فاي ← مشاركة هاتف ← وإلا محوّل آخر ثبت أنه يصل للإنترنت.
    - لا يُرشَّح واي فاي أو هاتف للداخلية أبداً."""
    internet_by_ip = internet_by_ip or {}
    ads = managed(adapters)
    wired = sorted([a for a in ads if not a.get("is_wifi") and not a.get("is_sharing")], key=intranet_rank)
    intra = wired[0] if wired else None
    inet_c = sorted([a for a in ads if a.get("is_wifi") or a.get("is_sharing")], key=internet_rank)
    if inet_c:
        inet = inet_c[0]
    else:
        inet = next((a for a in ads if a is not intra and a.get("up") and a.get("ip")
                     and internet_by_ip.get(a["ip"])), None)
    return inet, intra


def pick_internet(adapters, cfg_inet, intra):
    """محوّل الإنترنت الفعّال: المحدَّد إن كان موصولاً، وإلا واي فاي أو مشاركة هاتف موصولة
    لها بوابة (مع تفضيل الواي فاي). لا يُؤخذ كابل سلكي آخر تلقائياً (قد يكون شبكة داخلية ثانية)."""
    if cfg_inet and cfg_inet.get("up") and cfg_inet.get("ip"):
        return cfg_inet
    ups = [a for a in managed(adapters)
           if a.get("up") and a.get("ip") and a.get("gw") and a is not intra
           and (intra is None or a.get("guid") != intra.get("guid") or not a.get("guid"))
           and (a.get("is_wifi") or a.get("is_sharing"))]
    ups.sort(key=lambda a: 0 if a.get("is_wifi") else 1)
    return ups[0] if ups else cfg_inet


# ══════════════════════════════════════════════════════════════════════════════
#  خطة التبديل
# ══════════════════════════════════════════════════════════════════════════════
METHODS = ("firewall", "disable", "none")


def isolation_targets(mode, adapters, winner, intra):
    """المحوّلات التي تُعزل في هذا الوضع.
    - الداخلية: كل محوّل حقيقي غير محوّل الداخلية (واي فاي، هاتف، كابل ثانٍ…).
    - الإنترنت: محوّل الداخلية وكل محوّل سلكي آخر (شبكة داخلية محتملة). مصادر الإنترنت الأخرى
      (واي فاي/هاتف) تبقى مفتوحة احتياطياً للإنترنت فقط، فالتسرّب بين الشبكتين ممنوع في الحالتين."""
    out = []
    for a in managed(adapters):
        if a is winner or (winner and a.get("guid") and a.get("guid") == winner.get("guid")):
            continue
        if mode == "intranet":
            out.append(a)
        else:
            is_intra = intra is not None and (a is intra or (a.get("guid") and a.get("guid") == intra.get("guid")))
            if is_intra or not is_internet_candidate(a):
                out.append(a)
    return out


def demote_targets(adapters, winner):
    """كل محوّل حقيقي غير الفائز يأخذ أولوية 500 (يمنع تعادل أولويات يدوية قديمة)."""
    return [a for a in managed(adapters)
            if not (a is winner or (winner and a.get("guid") and a.get("guid") == winner.get("guid")))]


# ══════════════════════════════════════════════════════════════════════════════
#  استنتاج الوضع الحالي
# ══════════════════════════════════════════════════════════════════════════════
def infer_mode(best, inet, intra, adapters):
    """الوضع الفعلي: من المسار الأفضل إن كان أحد المحوّلين، وإلا (VPN/نفق يملك المسار)
    من الأولويات: المحوّل ذو الأولوية الأقل بوضوح."""
    if inet and best == inet.get("index"):
        return "internet"
    if intra and best == intra.get("index"):
        return "intranet"
    indexes = {a.get("index") for a in adapters}
    tunnel = bool(best) and best not in indexes
    if tunnel and inet and intra:
        mi, mn = inet.get("metric", 0), intra.get("metric", 0)
        if mi < mn and (mn - mi) >= 100:
            return "internet"
        if mn < mi and (mi - mn) >= 100:
            return "intranet"
    return None


def via_tunnel(best, adapters):
    return bool(best) and best not in {a.get("index") for a in adapters}
