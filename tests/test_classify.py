# -*- coding: utf-8 -*-
import pytest
from nsw import classify as K


@pytest.mark.parametrize("name,desc,media,iftype,expected", [
    ("Wi-Fi", "Intel(R) Wi-Fi 6 AX201", "Native 802.11", 0, True),
    ("Connexion réseau sans fil", "Qualcomm Atheros", "", 0, True),
    ("لاسلكي", "Realtek RTL8821CE", "", 0, True),
    ("شبكة لاسلكية", "MediaTek MT7921 Adapter", "", 0, True),
    ("Réseau 2", "MediaTek MT7921", "", 71, True),          # ifType مستقل عن اللغة
    ("Ethernet", "Realtek PCIe GbE Family Controller", "802.3", 6, False),
])
def test_is_wifi(name, desc, media, iftype, expected):
    assert K.is_wifi({"name": name, "desc": desc, "media": media, "iftype": iftype}) is expected


@pytest.mark.parametrize("desc,iftype,expected", [
    ("Remote NDIS based Internet Sharing Device", 6, True),
    ("Apple Mobile Device Ethernet", 6, True),
    ("Samsung Mobile USB Remote NDIS Network Device", 6, True),
    ("Generic Mobile Broadband Adapter", 243, True),
    ("Realtek USB GbE Family Controller", 6, False),
])
def test_is_sharing(desc, iftype, expected):
    assert K.is_sharing({"name": "Ethernet 3", "desc": desc, "media": "802.3", "iftype": iftype}) is expected


@pytest.mark.parametrize("name,desc,expected", [
    ("vEthernet (External)", "Hyper-V Virtual Ethernet Adapter", False),     # S13: الشبكة الفعلية
    ("vEthernet (Default Switch)", "Hyper-V Virtual Ethernet Adapter #2", True),
    ("vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter #3", True),
    ("Ethernet", "Microsoft Hyper-V Network Adapter", False),               # بطاقة ضيف داخل جهاز افتراضي
    ("Kaspersky VPN", "Kaspersky Security Data Escort Adapter", True),
    ("Ethernet 5", "VirtualBox Host-Only Ethernet Adapter", True),
    ("Ethernet", "Realtek PCIe GbE", False),
])
def test_is_virtual(name, desc, expected):
    assert K.is_virtual({"name": name, "desc": desc}) is expected


def test_find_adapter_prefers_guid(mk):
    from conftest import ad
    ads = mk(ad("Ethernet 2", 30, guid="{AAAAAAAA-0000-0000-0000-000000000000}"),
             ad("Ethernet", 7, guid="{BBBBBBBB-0000-0000-0000-000000000000}"))
    # أُعيدت التسمية: الاسم المحفوظ «Ethernet» صار لمحوّل آخر، والـ GUID يحسم
    assert K.find_adapter(ads, "{aaaaaaaa-0000-0000-0000-000000000000}", "Ethernet")["index"] == 30
    assert K.find_adapter(ads, "", "Ethernet")["index"] == 7


def test_infer_mode_with_vpn(mk):
    from conftest import ad
    ads = mk(ad("Wi-Fi", 12, media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1", metric=5),
             ad("Ethernet", 7, ip="10.32.4.17", gw="10.32.0.1", metric=500))
    assert K.infer_mode(55, ads[0], ads[1], ads) == "internet"     # S14: النفق يملك المسار
    assert K.infer_mode(7, ads[0], ads[1], ads) == "intranet"
    ads[0]["metric"] = ads[1]["metric"] = 25
    assert K.infer_mode(55, ads[0], ads[1], ads) is None
