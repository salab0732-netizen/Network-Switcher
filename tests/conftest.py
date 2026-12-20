# -*- coding: utf-8 -*-
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# قبل استيراد nsw: مجلد بيانات مؤقت (لا يلمس إعدادات المستخدم)
os.environ["NETSWITCH_DATA_DIR"] = tempfile.mkdtemp(prefix="nsw-test-")

import pytest  # noqa: E402


def ad(name, index, desc="", status="Up", media="802.3", ip="", gw="", prefix=24, metric=25, auto="Enabled",
       guid=None, iftype=0, ip6=None, fw=False, metric6=25, auto6="Enabled"):
    return {"name": name, "index": index, "desc": desc, "status": status, "media": media, "iftype": iftype,
            "guid": guid or "{%08d-0000-0000-0000-000000000000}" % index, "ip": ip, "prefix": prefix,
            "gw": gw, "gw6": "", "ip6": ip6 or [], "metric": metric, "auto": auto, "metric6": metric6,
            "auto6": auto6, "routes": ([{"prefix": "0.0.0.0/0", "nexthop": gw, "metric": 0}] if gw else []),
            "dns": [], "fw": fw}


@pytest.fixture
def mk():
    from nsw.classify import annotate

    def make(*ads):
        return annotate(list(ads))
    return make


@pytest.fixture
def ctl_factory(tmp_path):
    from nsw.backend import DemoBackend
    from nsw.controller import Controller

    def make(backend=None, admin=True, cfg=None):
        import json
        cp, jp = str(tmp_path / "config.json"), str(tmp_path / "journal.json")
        if cfg is not None:
            with open(cp, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
        logs = []
        c = Controller(backend or DemoBackend(delay=0), admin=admin, cfg_path=cp, journal_path=jp,
                       on_log=lambda m, l="info": logs.append((l, m)),
                       on_notify=lambda m, l="info": logs.append((l, m)))
        c.logs = logs
        return c
    return make
