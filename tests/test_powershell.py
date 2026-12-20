# -*- coding: utf-8 -*-
"""سكربتات PowerShell: صياغة (Parser)، الجلسة الدائمة، وتنفيذ APPLY/RESET فعلياً مع cmdlets بديلة
تسجّل كل نداء — للتحقق من الترتيب الآمن وتفاصيل قواعد جدار الحماية دون ويندوز."""
import base64
import json
import shutil
import time

import pytest

from nsw import scripts as S
from nsw.ps import PSRunner, ps_json

EXE = shutil.which("pwsh") or shutil.which("powershell")
pytestmark = pytest.mark.skipif(not EXE, reason="PowerShell غير مثبّت")


def _b64(d):
    return base64.b64encode(json.dumps(d).encode()).decode()


@pytest.mark.parametrize("name", ["SNAPSHOT_PS", "APPLY_PS", "RESET_PS", "DIAG_PS"])
def test_scripts_parse(name, tmp_path):
    f = tmp_path / f"{name}.ps1"
    f.write_text(getattr(S, name).replace("__CFG__", "e30="), encoding="utf-8-sig")
    d, _ = ps_json("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                   f"'{f}',[ref]$null,[ref]$e); [pscustomobject]@{{ n=@($e).Count; m=@($e | ForEach-Object {{ $_.Message }}) }}"
                   " | ConvertTo-Json -Compress", exe=EXE)
    assert d and d["n"] == 0, d


def test_persistent_session():
    r = PSRunner(exe=EXE)
    try:
        t = time.time()
        d, errs = r.run("$x=5; Write-Error 'boom'; [pscustomobject]@{a=$x; s='عربي'} | ConvertTo-Json -Compress")
        assert d == {"a": 5, "s": "عربي"} and errs == ["boom"]
        t1 = time.time()
        d, _ = r.run("[pscustomobject]@{x=$x} | ConvertTo-Json -Compress")
        assert d == {"x": None}                               # لا تسرّب للمتغيرات بين السكربتات
        assert time.time() - t1 < max(1.0, t1 - t)            # لا إقلاع جديد
        d, errs = r.run("Start-Sleep 5; '{}'", timeout=1)
        assert d is None and errs == ["timeout"]
        d, _ = r.run("[pscustomobject]@{after=1} | ConvertTo-Json -Compress")
        assert d == {"after": 1}                              # أعيد تشغيلها
    finally:
        r.close()


STUBS = r"""
$global:calls = New-Object System.Collections.ArrayList
function global:Rec($s){ [void]$global:calls.Add([string]$s) }
$global:ads = @{ 12=@{Name='Wi-Fi';Status='Up'}; 7=@{Name='Ethernet';Status='Up'}; 21=@{Name='Ethernet 3';Status='Disabled'}; 30=@{Name='LAN [2]';Status='Up'} }
$global:rules = New-Object System.Collections.ArrayList
foreach($n in @(__RULES__)){ [void]$global:rules.Add($n) }
$global:best = 12
function Get-NetAdapter { [CmdletBinding()] param([int]$InterfaceIndex) $a=$global:ads[$InterfaceIndex]; if($a){ [pscustomobject]@{ Name=$a.Name; Status=$a.Status; ifIndex=$InterfaceIndex } } }
function Enable-NetAdapter { [CmdletBinding(SupportsShouldProcess)] param([Parameter(ValueFromPipeline)]$InputObject) process { Rec "enable $($InputObject.ifIndex)"; $global:ads[$InputObject.ifIndex].Status='Up' } }
function Disable-NetAdapter { [CmdletBinding(SupportsShouldProcess)] param([Parameter(ValueFromPipeline)]$InputObject) process { Rec "disable $($InputObject.ifIndex)"; $global:ads[$InputObject.ifIndex].Status='Disabled' } }
function Get-NetFirewallRule { [CmdletBinding()] param($Group,$Name) foreach($r in @($global:rules)){ [pscustomobject]@{ Name=$r } } }
function New-NetFirewallRule { [CmdletBinding()] param($Name,$DisplayName,$Group,$Direction,$Action,$Protocol,$InterfaceAlias,$Enabled,$Profile,$RemotePort,$LocalPort,$IcmpType)
  Rec "fwnew $Name|$Group|$Direction|$Action|$Protocol|rp=$($RemotePort -join ',')|lp=$($LocalPort -join ',')|it=$($IcmpType -join ',')|en=$Enabled|alias=$InterfaceAlias"; [void]$global:rules.Add($Name) }
function Remove-NetFirewallRule { [CmdletBinding()] param($Name) Rec "fwdel $Name"; $global:rules.Remove($Name) }
function Get-NetIPInterface { [CmdletBinding()] param([int]$InterfaceIndex,$AddressFamily) if($global:ads[$InterfaceIndex].Status -ne 'Disabled'){ [pscustomobject]@{ InterfaceIndex=$InterfaceIndex } } }
function Set-NetIPInterface { [CmdletBinding()] param([int]$InterfaceIndex,$AddressFamily,$InterfaceMetric,$AutomaticMetric)
  Rec "metric $InterfaceIndex $AddressFamily m=$InterfaceMetric a=$AutomaticMetric"; if("$InterfaceMetric" -eq '5'){ $global:best=$InterfaceIndex } }
function Get-NetRoute { [CmdletBinding()] param([int]$InterfaceIndex,$DestinationPrefix,$NextHop,$PolicyStore,$AddressFamily)
  if($global:ads[$InterfaceIndex].Status -eq 'Up' -and $InterfaceIndex -ne 30){ [pscustomobject]@{ InterfaceIndex=$InterfaceIndex; RouteMetric=25; DestinationPrefix='0.0.0.0/0' } } }
function Set-NetRoute { [CmdletBinding(SupportsShouldProcess)] param($InputObject,$RouteMetric) Rec "route $($InputObject.InterfaceIndex) $RouteMetric" }
function Find-NetRoute { [CmdletBinding()] param($RemoteIPAddress) [pscustomobject]@{ InterfaceIndex=$global:best } }
function Get-NetIPAddress { [CmdletBinding()] param($InterfaceIndex,$AddressFamily) [pscustomobject]@{ IPAddress='10.0.0.2' } }
function Remove-NetRoute { [CmdletBinding(SupportsShouldProcess)] param($DestinationPrefix,$InterfaceIndex,$NextHop,$PolicyStore) Rec "rmroute $DestinationPrefix $InterfaceIndex" }
function New-NetRoute { [CmdletBinding()] param($DestinationPrefix,$InterfaceIndex,$NextHop,$RouteMetric,$PolicyStore) Rec "newroute $DestinationPrefix $InterfaceIndex $NextHop" }
function Get-DnsClientNrptRule { [CmdletBinding()] param() }
function Clear-DnsClientCache { [CmdletBinding()] param() }
function Start-Sleep { param($Milliseconds,$Seconds) }
"""
G = {12: "{11111111-1111-1111-1111-111111111111}", 7: "{77777777-7777-7777-7777-777777777777}",
     21: "{21212121-2121-2121-2121-212121212121}", 30: "{30303030-3030-3030-3030-303030303030}"}


def run_script(script, payload, rules=()):
    pre = STUBS.replace("__RULES__", ",".join(f"'{r}'" for r in rules) or "")
    body = script.replace("__CFG__", _b64(payload))
    code = pre + "\n$res = & {\n" + body + "\n}\n[pscustomobject]@{ res=($res | Select-Object -Last 1 | ConvertFrom-Json); calls=@($global:calls); rules=@($global:rules) } | ConvertTo-Json -Compress -Depth 8"
    d, errs = ps_json(code, timeout=60, exe=EXE)
    assert d, errs
    return d


def base(**kw):
    p = {"mode": "intranet", "method": "firewall", "win": 7, "win_guid": G[7],
         "lose": [{"index": 12, "guid": G[12], "alias": "Wi-Fi"}, {"index": 21, "guid": G[21], "alias": "Ethernet 3"},
                  {"index": 30, "guid": G[30], "alias": "LAN [2]"}],
         "demote": [12, 21, 30], "enable": [], "reenable": [], "gw_route": "", "remove": [], "fw_test_disabled": False}
    p.update(kw)
    return p


def test_apply_isolates_first_then_priorities_loser_first():
    old_winner_rule = f"NetSwitch-{G[7]}-out-tcp"
    d = run_script(S.APPLY_PS, base(), rules=[old_winner_rule])
    calls, res = d["calls"], d["res"]
    assert res["best"] == 7 and res["errors"] == []
    fw_new = [i for i, c in enumerate(calls) if c.startswith("fwnew")]
    fw_del = [i for i, c in enumerate(calls) if c.startswith("fwdel")]
    m500 = [i for i, c in enumerate(calls) if c.startswith("metric") and "m=500" in c]
    m5 = [i for i, c in enumerate(calls) if c.startswith("metric 7") and "m=5" in c and "m=50" not in c]
    assert fw_new and fw_del and m500 and m5
    assert max(fw_new) < min(fw_del), "العزل يجب أن يسبق رفع العزل عن الفائز"
    assert max(fw_del) < min(m500), "العزل قبل تغيير الأولويات"
    assert max(m500[:6]) < min(m5), "الخاسرون (500) قبل الفائز (5)"
    assert calls[[i for i, c in enumerate(calls) if c.startswith("fwdel")][0]] == f"fwdel {old_winner_rule}"
    # 12 قاعدة لكل محوّل مفعّل؛ المعطّل (21) يُتخطّى؛ الأسماء الخاصة تُهرَّب
    assert len(fw_new) == 24
    assert not any(G[21] in c for c in calls if c.startswith("fwnew"))
    assert any("alias=LAN `[2`]" in c for c in calls)
    udp = next(c for c in calls if c.startswith(f"fwnew NetSwitch-{G[12]}-out-udp"))
    assert "rp=1-66,68-546,548-65535" in udp and "|Block|" in udp and "|NetworkSwitcher|" in udp and "en=True" in udp
    assert "lp=1-67,69-545,547-65535" in next(c for c in calls if c.startswith(f"fwnew NetSwitch-{G[12]}-in-udp"))
    assert "it=128" in next(c for c in calls if c.startswith(f"fwnew NetSwitch-{G[12]}-out-icmp6"))
    assert any(c == "route 7 0" for c in calls)


def test_apply_is_idempotent_and_disabled_test_flag():
    names = [f"NetSwitch-{G[12]}-{n}" for n in ("out-tcp", "out-udp", "out-icmp4", "out-icmp6", "out-gre", "out-esp",
                                                "out-ah", "out-6in4", "in-tcp", "in-udp", "in-icmp4", "in-icmp6")]
    d = run_script(S.APPLY_PS, base(lose=[{"index": 12, "guid": G[12], "alias": "Wi-Fi"}], fw_test_disabled=True),
                   rules=names)
    assert not any(c.startswith("fwnew") or c.startswith("fwdel") for c in d["calls"])
    d = run_script(S.APPLY_PS, base(lose=[{"index": 30, "guid": G[30], "alias": "LAN [2]"}], fw_test_disabled=True))
    assert all("en=False" in c for c in d["calls"] if c.startswith("fwnew"))


def test_apply_disable_method_and_manual_gateway():
    d = run_script(S.APPLY_PS, base(method="disable", gw_route="10.32.0.1", win=30, win_guid=G[30],
                                    lose=[{"index": 12, "guid": G[12], "alias": "Wi-Fi"}], demote=[12, 7],
                                    remove=[{"prefix": "0.0.0.0/0", "ifIndex": 30, "nexthop": "10.32.0.9"}]),
                   rules=[f"NetSwitch-{G[12]}-out-tcp"])
    calls, res = d["calls"], d["res"]
    assert "disable 12" in calls and res["disabled"] == [G[12]]
    assert "fwdel " + f"NetSwitch-{G[12]}-out-tcp" in calls          # طريقة غير الجدار: حذف كل القواعد
    assert "rmroute 0.0.0.0/0 30" in calls and "newroute 0.0.0.0/0 30 10.32.0.1" in calls
    assert res["added"][0]["nexthop"] == "10.32.0.1"


def test_apply_enables_winner():
    d = run_script(S.APPLY_PS, base(win=21, win_guid=G[21], enable=[21], lose=[], demote=[12, 7]))
    assert d["calls"][0] == "enable 21"


def test_reset_removes_rules_restores_and_reenables():
    d = run_script(S.RESET_PS, {"restore": [{"guid": G[12], "index": 12, "auto4": "Enabled", "metric4": 25,
                                             "auto6": "Disabled", "metric6": 40,
                                             "routes": [{"prefix": "0.0.0.0/0", "nexthop": "192.168.1.1", "metric": 3}]}],
                                "legacy": [7], "reenable": [21], "remove": []},
                   rules=[f"NetSwitch-{G[7]}-out-tcp", f"NetSwitch-{G[12]}-in-udp", "Unrelated"])
    calls, res = d["calls"], d["res"]
    assert d["rules"] == [] and res["restored"] == [G[12]]
    assert "enable 21" in calls
    assert "metric 12 IPv4 m= a=Enabled" in calls and "metric 12 IPv6 m=40 a=" in calls
    assert "route 12 3" in calls
    assert "metric 7 IPv4 m= a=Enabled" in calls and "metric 7 IPv6 m= a=Enabled" in calls
