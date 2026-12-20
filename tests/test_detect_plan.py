# -*- coding: utf-8 -*-
from conftest import ad
from nsw import classify as K


def test_unplugged_cable_still_intranet_not_phone(mk):
    ads = mk(ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1"),
             ad("Ethernet 3", 21, "Remote NDIS based Internet Sharing Device", ip="192.168.42.10", gw="192.168.42.129"),
             ad("Ethernet", 7, "Realtek PCIe GbE Family Controller", status="Disconnected"))
    inet, intra = K.detect_roles(ads)
    assert inet["name"] == "Wi-Fi" and intra["name"] == "Ethernet"


def test_iphone_tether_not_intranet(mk):
    ads = mk(ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", status="Disconnected"),
             ad("Ethernet 4", 25, "Apple Mobile Device Ethernet", ip="172.20.10.2", gw="172.20.10.1"),
             ad("Ethernet", 7, "Realtek PCIe GbE Family Controller", status="Disconnected"))
    inet, intra = K.detect_roles(ads)
    assert intra["name"] == "Ethernet"


def test_builtin_arabic_named_nic_beats_usb_dock(mk):
    ads = mk(ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1"),
             ad("Ethernet 2", 30, "Realtek USB GbE Family Controller", ip="172.20.0.5", gw="172.20.0.1"),
             ad("إيثرنت", 7, "Realtek PCIe GbE Family Controller", ip="10.32.4.17", gw="10.32.0.1", prefix=16))
    assert K.detect_roles(ads)[1]["name"] == "إيثرنت"


def test_no_cable_means_no_intranet_suggestion(mk):
    ads = mk(ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1"),
             ad("Ethernet 3", 21, "Remote NDIS based Internet Sharing Device", ip="192.168.42.10", gw="192.168.42.129"))
    inet, intra = K.detect_roles(ads)
    assert inet["name"] == "Wi-Fi" and intra is None


def test_pick_internet_falls_back_to_phone_never_second_lan(mk):
    ads = mk(ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", status="Disconnected"),
             ad("Ethernet", 7, "Realtek PCIe GbE", ip="10.32.4.17", gw="10.32.0.1"),
             ad("Ethernet 2", 30, "Realtek USB GbE", ip="172.20.0.5", gw="172.20.0.1"),
             ad("Ethernet 3", 21, "Remote NDIS based Internet Sharing Device", ip="192.168.42.10", gw="192.168.42.129"))
    assert K.pick_internet(ads, ads[0], ads[1])["name"] == "Ethernet 3"
    ads2 = [a for a in ads if a["index"] != 21]
    assert K.pick_internet(ads2, ads2[0], ads2[1])["name"] == "Wi-Fi"   # لا LAN ثانية


def _setup(mk):
    return mk(ad("Wi-Fi", 12, "Intel Wi-Fi 6", media="Native 802.11", ip="192.168.1.34", gw="192.168.1.1"),
              ad("Ethernet 3", 21, "Remote NDIS based Internet Sharing Device", ip="192.168.42.10", gw="192.168.42.129"),
              ad("Ethernet", 7, "Realtek PCIe GbE", ip="10.32.4.17", gw="10.32.0.1"),
              ad("Ethernet 2", 30, "Realtek USB GbE", ip="172.20.0.5", gw="172.20.0.1"),
              ad("vEthernet (WSL)", 40, "Hyper-V Virtual Ethernet Adapter #3", ip="172.30.0.1"))


def test_intranet_mode_isolates_every_other_real_adapter(mk):
    ads = _setup(mk)
    wifi, phone, eth, eth2, wsl = ads
    lose = K.isolation_targets("intranet", ads, eth, eth)
    assert {a["index"] for a in lose} == {12, 21, 30}           # الافتراضي (WSL) لا يُلمس


def test_internet_mode_isolates_intranet_and_other_wired_keeps_other_internet(mk):
    ads = _setup(mk)
    wifi, phone, eth, eth2, wsl = ads
    lose = K.isolation_targets("internet", ads, wifi, eth)
    assert {a["index"] for a in lose} == {7, 30}                # الهاتف يبقى احتياطياً للإنترنت
    assert {a["index"] for a in K.demote_targets(ads, wifi)} == {21, 7, 30}
