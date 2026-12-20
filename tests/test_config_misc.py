# -*- coding: utf-8 -*-
import json
import xml.dom.minidom

import pytest

from nsw import common, config, messages
from nsw.backend import task_xml


@pytest.mark.parametrize("gw,ok", [("10.32.0.1", True), ("192.168.1.1", True), ("0.0.0.0", False),
                                   ("127.0.0.1", False), ("224.0.0.1", False), ("255.255.255.255", False),
                                   ("240.0.0.1", False), ("1.2.3.4; Remove-Item C:\\x", False), ("", False)])
def test_gateway_validation(gw, ok):
    assert common.is_host_ip(gw) is ok


def test_sanitize_cfg_types():
    c = config.sanitize_cfg({"added_routes": "x", "intranet_gw": "1.2.3.4; rm", "mode": 7,
                             "isolation": "evil", "internet_guid": "not-a-guid", "debug_log": "yes",
                             "intranet_guid": "77777777-7777-7777-7777-777777777777"})
    assert c["added_routes"] == [] and c["intranet_gw"] == "" and c["mode"] == ""
    assert c["isolation"] == "firewall" and c["internet_guid"] == "" and c["debug_log"] is False
    assert c["intranet_guid"] == "{77777777-7777-7777-7777-777777777777}"


def test_sanitize_keeps_valid_routes_and_mode():
    c = config.sanitize_cfg({"isolation": "disable", "mode": "intranet",
                             "added_routes": [{"prefix": "0.0.0.0/0", "ifIndex": 7, "nexthop": "10.32.0.1"},
                                              {"prefix": "x", "ifIndex": 7, "nexthop": "y"}]})
    assert c["mode"] == "intranet" and c["isolation"] == "disable" and len(c["added_routes"]) == 1


def test_journal_sanitize_and_legacy_originals():
    j = config.sanitize_journal({"originals": {"bad": {}, "{11111111-1111-1111-1111-111111111111}": {
        "auto4": "Disabled", "metric4": 30, "metric6": "x", "routes": [{"prefix": "0.0.0.0/0", "nexthop": "1.1.1.1", "metric": 3}]}},
        "disabled_by_us": ["zz", "{21212121-2121-2121-2121-212121212121}"], "pending": {"mode": "hybrid"}})
    assert list(j["originals"]) == ["{11111111-1111-1111-1111-111111111111}"]
    o = j["originals"]["{11111111-1111-1111-1111-111111111111}"]
    assert o["auto4"] == "Disabled" and o["metric4"] == 30 and o["metric6"] == -1 and len(o["routes"]) == 1
    assert j["disabled_by_us"] == ["{21212121-2121-2121-2121-212121212121}"] and j["pending"] is None
    # أولوية 5 يدوية تركها 9.x تُسجَّل «تلقائية»
    leg = config.original_from_adapter({"name": "Wi-Fi", "auto": "Disabled", "metric": 5, "auto6": "Disabled", "metric6": 5})
    assert leg["auto4"] == "Enabled" and leg["auto6"] == "Enabled"
    real = config.original_from_adapter({"name": "x", "auto": "Disabled", "metric": 40, "metric6": -1})
    assert real["auto4"] == "Disabled" and real["metric4"] == 40 and real["metric6"] == -1


def test_record_originals_never_overwrites():
    j = config.empty_journal()
    a = {"guid": "{11111111-1111-1111-1111-111111111111}", "name": "Wi-Fi", "auto": "Enabled", "metric": 25}
    assert config.record_originals(j, [a])
    a["metric"], a["auto"] = 5, "Disabled"
    assert not config.record_originals(j, [a])
    assert j["originals"][a["guid"]]["auto4"] == "Enabled"


def test_task_xml_battery_and_escaping():
    x = task_xml(r'C:\Program Files\A&B\NetworkSwitcher.exe', "--minimized", "PC", "user")
    doc = xml.dom.minidom.parseString(x.replace('encoding="UTF-16"', 'encoding="UTF-8"').encode())
    get = lambda t: doc.getElementsByTagName(t)[0].firstChild.data
    assert get("DisallowStartIfOnBatteries") == "false" and get("StopIfGoingOnBatteries") == "false"
    assert get("ExecutionTimeLimit") == "PT0S" and get("Command").endswith("A&B\\NetworkSwitcher.exe")


def test_friendly_messages():
    assert "كمسؤول" in messages.friendly("Set-NetIPInterface : Access is denied.")
    assert messages.friendly("The object already exists.") is None
    assert "جدار حماية" in messages.friendly("The service MpsSvc is not running")
    assert messages.friendly_list(["Access is denied", "Accès refusé", "x"]) == [messages.friendly("Access is denied"), "x"]
