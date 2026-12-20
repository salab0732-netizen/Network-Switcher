# -*- coding: utf-8 -*-
import errno
import socket
import threading

from nsw import probe


def _server():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(5)
    port = s.getsockname()[1]

    def acc():
        try:
            while True:
                c, _ = s.accept()
                c.close()
        except OSError:
            pass
    threading.Thread(target=acc, daemon=True).start()
    return s, port


def test_open_and_refused_both_mean_reachable():
    s, port = _server()
    try:
        assert probe.tcp_probe("127.0.0.1", port)[0] == "open"
        assert probe.tcp_probe("127.0.0.1", port, src="127.0.0.1")[0] == "open"
    finally:
        s.close()
    # RST = الطريق مفتوح. ويندوز يعيد محاولة SYN على loopback المغلق (~2 ث) قبل الرفض
    assert probe.tcp_probe("127.0.0.1", port, timeout=6)[0] == "open"


def test_bad_source_is_noaddr():
    assert probe.tcp_probe("127.0.0.1", 9, src="203.0.113.77")[0] == "noaddr"


def test_classify_oserror():
    assert probe.classify_oserror(PermissionError(errno.EACCES, "x")) == "blocked"
    e = OSError("x")
    e.winerror = 10013
    assert probe.classify_oserror(e) == "blocked"                 # WSAEACCES من جدار الحماية
    assert probe.classify_oserror(ConnectionRefusedError()) == "open"
    assert probe.classify_oserror(OSError(errno.ENETUNREACH, "x")) == "unreach"
    assert probe.classify_oserror(socket.timeout()) == "timeout"


def test_run_probes_parallel():
    s, port = _server()
    try:
        r = probe.run_probes([{"key": f"k{i}", "kind": "tcp", "host": "127.0.0.1", "port": port} for i in range(10)]
                             + [{"key": "icmp", "kind": "icmp", "host": "127.0.0.1"}])
        assert all(r[f"k{i}"][0] == "open" for i in range(10)) and "icmp" in r
    finally:
        s.close()
