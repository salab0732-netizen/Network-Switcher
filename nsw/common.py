# -*- coding: utf-8 -*-
"""ثوابت وأدوات مشتركة: المنصة، المسارات، السجل، والتحقق من صيغ العناوين."""
import os
import re
import sys
import logging
import logging.handlers
import platform
import ipaddress

IS_WIN = platform.system() == "Windows"

# ── مسارات (AppData بدل مجلد البرنامج — Program Files للقراءة فقط) ──
# NETSWITCH_DATA_DIR: للاختبارات وCI
if os.environ.get("NETSWITCH_DATA_DIR"):
    DATA_DIR = os.environ["NETSWITCH_DATA_DIR"]
elif IS_WIN:
    DATA_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "NetworkSwitcher")
else:
    DATA_DIR = os.path.join(os.path.expanduser("~"), ".network_switcher")
os.makedirs(DATA_DIR, exist_ok=True)
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
JOURNAL_FILE = os.path.join(DATA_DIR, "journal.json")
LOG_FILE = os.path.join(DATA_DIR, "network_switcher.log")
CLI_RESULT_FILE = os.path.join(DATA_DIR, "cli_result.json")

log = logging.getLogger("NetSwitch")


def setup_logging(debug=False):
    """سجل يدور (1MB × 3). يُستدعى مرة واحدة من نقطة الدخول."""
    root = logging.getLogger()
    if not any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        h = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3,
                                                 encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        root.addHandler(h)
    root.setLevel(logging.DEBUG if debug else logging.INFO)


def set_debug(on):
    logging.getLogger().setLevel(logging.DEBUG if on else logging.INFO)


def resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(base, name)


def as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


# ── التحقق من الصيغ ──
_OCT = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
# عنوان مضيف/بوابة IPv4 صالح: يرفض 0.x و127.x و224–255.x (بث متعدد/محجوز/255.255.255.255)
_IP_RE = re.compile(rf"^(?!(?:0|127|22[4-9]|2[3-5]\d)\.){_OCT}(?:\.{_OCT}){{3}}$")
_CIDR_RE = re.compile(rf"^{_OCT}(?:\.{_OCT}){{3}}/(?:3[0-2]|[12]?\d)$")


def is_host_ip(s):
    """عنوان IPv4 لمضيف يصلح بوابةً أو هدف فحص."""
    return isinstance(s, str) and bool(_IP_RE.match(s))


def is_ip6(s):
    try:
        return isinstance(ipaddress.ip_address(str(s)), ipaddress.IPv6Address)
    except ValueError:
        return False


def is_cidr(s):
    return isinstance(s, str) and bool(_CIDR_RE.match(s))


def is_prefix(s):
    """بادئة مسار IPv4 أو IPv6 (للمسارات المسجّلة في السجل)."""
    try:
        ipaddress.ip_network(str(s), strict=False)
        return "/" in str(s)
    except ValueError:
        return False


def is_any_ip(s):
    try:
        ipaddress.ip_address(str(s))
        return True
    except ValueError:
        return False


GUID_RE = re.compile(r"^\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")


def norm_guid(g):
    g = str(g or "").strip().upper()
    if g and not g.startswith("{"):
        g = "{" + g + "}"
    return g if GUID_RE.match(g) else ""


def is_admin():
    if not IS_WIN:
        return True
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def arg_value(argv, name, default=None):
    for i, a in enumerate(argv):
        if a == name and i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return default
