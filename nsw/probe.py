# -*- coding: utf-8 -*-
"""فحوص الاتصال من Python بالتوازي، مع ربط عنوان المصدر لفحص كل محوّل على حدة.

نتيجة كل فحص (state, ms):
  open     — وصلت الحزمة للهدف (اتصال ناجح أو رفض RST: الطريق مفتوح)
  blocked  — رفضه جدار الحماية محلياً (WSAEACCES) ⇒ العزل يعمل
  timeout  — لا ردّ (لا طريق أو الهدف يُسقط الحزم)
  unreach  — لا مسار/المضيف غير قابل للوصول
  noaddr   — عنوان المصدر لم يعد على الجهاز
بدل ping.exe الذي يُرجع 0 حتى مع «Destination host unreachable» (B7).
"""
import errno
import socket
import struct
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .common import IS_WIN, log

INET_TARGETS = (("1.1.1.1", 443), ("8.8.8.8", 53), ("8.8.8.8", 443), ("1.1.1.1", 53))
INET6_TARGETS = (("2606:4700:4700::1111", 443), ("2001:4860:4860::8888", 53))
HTTP_URL = "http://www.msftconnecttest.com/connecttest.txt"

_BLOCKED = {errno.EACCES, errno.EPERM, 10013}
_NOADDR = {errno.EADDRNOTAVAIL, 10049}
_UNREACH = {errno.ENETUNREACH, errno.EHOSTUNREACH, 10051, 10065}


def classify_oserror(e):
    codes = {getattr(e, "errno", None), getattr(e, "winerror", None)}
    if isinstance(e, ConnectionRefusedError) or codes & {errno.ECONNREFUSED, 10061}:
        return "open"
    if isinstance(e, PermissionError) or codes & _BLOCKED:
        return "blocked"
    if codes & _NOADDR:
        return "noaddr"
    if isinstance(e, (socket.timeout, TimeoutError)) or codes & {errno.ETIMEDOUT, 10060}:
        return "timeout"
    if codes & _UNREACH:
        return "unreach"
    return "unreach"


def tcp_probe(host, port, src=None, timeout=1.5):
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    t0 = time.monotonic()
    try:
        with socket.socket(fam, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            if src:
                s.bind((src, 0))
            s.connect((host, port))
        return "open", max(1, int((time.monotonic() - t0) * 1000))
    except socket.timeout:
        return "timeout", None
    except OSError as e:
        st = classify_oserror(e)
        return st, (max(1, int((time.monotonic() - t0) * 1000)) if st == "open" else None)


# ── ICMP أصلي عبر iphlpapi (يحترم عنوان المصدر ويُرجع الحالة الحقيقية) ──
_icmp_lock = threading.Lock()
_icmp_api = None


def _icmp():
    global _icmp_api
    if _icmp_api is None and IS_WIN:
        import ctypes
        from ctypes import wintypes
        lib = ctypes.WinDLL("iphlpapi.dll", use_last_error=True)
        lib.IcmpCreateFile.restype = wintypes.HANDLE
        lib.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
        lib.IcmpSendEcho2Ex.restype = wintypes.DWORD
        lib.IcmpSendEcho2Ex.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, wintypes.WORD,
                                        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
        _icmp_api = lib
    return _icmp_api


def _ipaddr(ip):
    return struct.unpack("<I", socket.inet_aton(ip))[0]


def icmp_probe(host, src=None, timeout=1.0):
    """ping IPv4 حقيقي. لا يعمل خارج ويندوز (يُرجع unreach)."""
    if not IS_WIN or ":" in host:
        return "unreach", None
    try:
        import ctypes
        lib = _icmp()
        h = lib.IcmpCreateFile()
        if not h or h == ctypes.c_void_p(-1).value:
            return "unreach", None
        try:
            data = b"NetworkSwitcher!"
            buf = ctypes.create_string_buffer(256)
            n = lib.IcmpSendEcho2Ex(h, None, None, None, _ipaddr(src) if src else 0, _ipaddr(host),
                                    data, len(data), None, buf, len(buf), int(timeout * 1000))
            if n == 0:
                err = ctypes.get_last_error()
                if err == 5:            # ERROR_ACCESS_DENIED
                    return "blocked", None
                return ("timeout" if err in (0, 11010) else "unreach"), None   # IP_REQ_TIMED_OUT
            # ICMP_ECHO_REPLY: Address(4) Status(4) RoundTripTime(4) ...
            _addr, status, rtt = struct.unpack_from("<III", buf.raw, 0)
            if status == 0:
                return "open", max(1, int(rtt))
            return "unreach", None
        finally:
            lib.IcmpCloseHandle(h)
    except Exception as e:
        log.debug(f"icmp: {e}")
        return "unreach", None


def http_probe(url=HTTP_URL, timeout=2.5):
    """عبر وكيل النظام (شبكات تحجب TCP المباشر وتسمح بالوكيل)."""
    t0 = time.monotonic()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler(urllib.request.getproxies()))
        with opener.open(url, timeout=timeout) as r:
            r.read(64)
        return "open", max(1, int((time.monotonic() - t0) * 1000))
    except Exception:
        return "timeout", None


def run_one(spec):
    kind = spec.get("kind", "tcp")
    if kind == "tcp":
        return tcp_probe(spec["host"], int(spec["port"]), spec.get("src"), spec.get("timeout", 1.5))
    if kind == "icmp":
        return icmp_probe(spec["host"], spec.get("src"), spec.get("timeout", 1.0))
    if kind == "http":
        return http_probe(spec.get("url", HTTP_URL), spec.get("timeout", 2.5))
    return "unreach", None


_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="probe")


def run_probes(specs):
    """specs: [{key, kind, host, port, src}] ⇒ {key: (state, ms)} — كلها بالتوازي."""
    futs = {s["key"]: _pool.submit(run_one, s) for s in specs}
    out = {}
    for k, f in futs.items():
        try:
            out[k] = f.result(timeout=10)
        except Exception:
            out[k] = ("timeout", None)
    return out
