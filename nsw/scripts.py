# -*- coding: utf-8 -*-
"""سكربتات PowerShell. كل سكربت يطبع سطر JSON واحداً في النهاية.

- SNAPSHOT_PS: حالة محلية فقط (سريعة): المحوّلات، العناوين IPv4/IPv6، المسارات الافتراضية،
  الأولويات، DNS، قواعد العزل الموجودة، حالة جدار الحماية. فحوص الاتصال انتقلت إلى Python (probe.py).
- APPLY_PS: التبديل «المعاملاتي» بترتيب آمن: تفعيل الفائز ← العزل أولاً (fail-closed) ← رفع العزل
  عن الفائز ← أولوية الخاسرين 500 ← الفائز 5 ← تثبيت المسار (IPv4 و IPv6) ← التحقق.
- RESET_PS: حذف كل قواعد العزل، إعادة المحوّلات التي عطّلها البرنامج، استعادة الأولويات والمسارات
  الأصلية من السجل.
"""

FW_GROUP = "NetworkSwitcher"
RULE_PREFIX = "NetSwitch-"

# الفلتر يستبعد المحوّلات غير الحقيقية من القراءة. Hyper-V غير مستبعد: External Switch يحمل الشبكة الفعلية
# (التمييز يتم في classify.is_virtual).
ADAPTER_FILTER = ("Loopback|Tunnel|Teredo|Bluetooth|ISATAP|6to4|WAN Miniport|VirtualBox|VMware|TAP-|Npcap|"
                  "Wi-Fi Direct|Kernel Debug|Kaspersky|VPN|WireGuard|Wintun|OpenVPN|Fortinet|AnyConnect|"
                  "ZeroTier|Tailscale|NordLynx")

SNAPSHOT_PS = r"""
$ErrorActionPreference='SilentlyContinue'
$fw=@{}
foreach($r in @(Get-NetFirewallRule -Group '__GROUP__' -ErrorAction SilentlyContinue)){
  $m=[regex]::Match("$($r.Name)",'^__PREFIX__(\{[0-9A-Fa-f-]+\})-')
  if($m.Success){ $fw[$m.Groups[1].Value.ToUpper()]=$true } }
$out=@()
$ads = Get-NetAdapter | Where-Object { $_.Status -ne 'Not Present' -and $_.InterfaceDescription -notmatch '__FILTER__' }
foreach($a in $ads){
  $i=[int]$a.ifIndex
  $ip = Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '169.254.*' } | Select-Object -First 1
  $v6 = @(Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv6 | Where-Object { $_.IPAddress -notlike 'fe80*' -and "$($_.AddressState)" -eq 'Preferred' } | ForEach-Object { "$($_.IPAddress)" })
  $rts = @(Get-NetRoute -InterfaceIndex $i -DestinationPrefix '0.0.0.0/0','::/0' -PolicyStore ActiveStore | ForEach-Object {
    [pscustomobject]@{ prefix="$($_.DestinationPrefix)"; nexthop="$($_.NextHop)"; metric=[int]$_.RouteMetric } })
  $gw  = ($rts | Where-Object { $_.prefix -eq '0.0.0.0/0' } | Sort-Object metric | Select-Object -First 1).nexthop
  $gw6 = ($rts | Where-Object { $_.prefix -eq '::/0' } | Sort-Object metric | Select-Object -First 1).nexthop
  $i4 = Get-NetIPInterface -InterfaceIndex $i -AddressFamily IPv4
  $i6 = Get-NetIPInterface -InterfaceIndex $i -AddressFamily IPv6
  $dns = @((Get-DnsClientServerAddress -InterfaceIndex $i).ServerAddresses | Where-Object { $_ } | ForEach-Object { "$_" })
  $g = "$($a.InterfaceGuid)".ToUpper()
  $out += [pscustomobject]@{ name="$($a.Name)"; index=$i; desc="$($a.InterfaceDescription)"; status="$($a.Status)";
    media="$($a.PhysicalMediaType)"; iftype=[int]$a.InterfaceType; mac="$($a.MacAddress)"; guid=$g;
    ip="$($ip.IPAddress)"; prefix=[int]$ip.PrefixLength; gw="$gw"; gw6="$gw6"; ip6=@($v6);
    metric=$(if($i4){[int]$i4.InterfaceMetric}else{-1}); auto="$($i4.AutomaticMetric)";
    metric6=$(if($i6){[int]$i6.InterfaceMetric}else{-1}); auto6="$($i6.AutomaticMetric)";
    routes=@($rts); dns=@($dns); fw=[bool]$fw.ContainsKey($g) }
}
$best  = (Find-NetRoute -RemoteIPAddress 8.8.8.8 | Where-Object { $_.InterfaceIndex } | Select-Object -First 1).InterfaceIndex
$best6 = (Find-NetRoute -RemoteIPAddress 2001:4860:4860::8888 | Where-Object { $_.InterfaceIndex } | Select-Object -First 1).InterfaceIndex
$prof = @(Get-NetFirewallProfile | ForEach-Object { [pscustomobject]@{ name="$($_.Name)"; enabled=("$($_.Enabled)" -eq 'True') } })
$svc = "$((Get-Service -Name MpsSvc).Status)"
[pscustomobject]@{ adapters=@($out); best=[int]$best; best6=[int]$best6; fw_profiles=@($prof); fw_service=$svc;
  fw_rules=@($fw.Keys) } | ConvertTo-Json -Compress -Depth 6
""".replace("__GROUP__", FW_GROUP).replace("__PREFIX__", RULE_PREFIX).replace("__FILTER__", ADAPTER_FILTER)


# دوال مشتركة بين APPLY و RESET
_COMMON_PS = r"""
$G='__GROUP__'; $P='__PREFIX__'
$errs=New-Object System.Collections.ArrayList
function E($m){ [void]$errs.Add([string]$m) }
function SetM($i,$m){ if($i -gt 0){ foreach($af in 'IPv4','IPv6'){
  if(Get-NetIPInterface -InterfaceIndex $i -AddressFamily $af -ErrorAction SilentlyContinue){
    try { Set-NetIPInterface -InterfaceIndex $i -AddressFamily $af -InterfaceMetric $m -ErrorAction Stop } catch { E "metric $i/$af : $($_.Exception.Message)" } } } } }
# أولوية المسارات الافتراضية للفائز = 0 (ActiveStore فقط: لا تعديل دائم على البوابات الثابتة)
function PinRoute($i){ if($i -gt 0){
  foreach($r in @(Get-NetRoute -InterfaceIndex $i -DestinationPrefix '0.0.0.0/0','::/0' -PolicyStore ActiveStore -ErrorAction SilentlyContinue)){
    if($r.RouteMetric -ne 0){ try { Set-NetRoute -InputObject $r -RouteMetric 0 -Confirm:$false -ErrorAction Stop } catch { E "route $i : $($_.Exception.Message)" } } } } }
function RuleGuid($name){ $m=[regex]::Match("$name",'^'+[regex]::Escape($P)+'(\{[0-9A-Fa-f-]+\})-'); if($m.Success){ $m.Groups[1].Value.ToUpper() } else { '' } }
# حذف قواعد العزل لكل محوّل ليس في القائمة $keep (قائمة فارغة = حذف الكل)
function FwSync($keep){
  $k=@($keep | ForEach-Object { "$_".ToUpper() })
  foreach($r in @(Get-NetFirewallRule -Group $G -ErrorAction SilentlyContinue)){
    $g=RuleGuid $r.Name
    if(-not $g -or ($k -notcontains $g)){ try { Remove-NetFirewallRule -Name $r.Name -ErrorAction Stop } catch { E "fw remove $($r.Name): $($_.Exception.Message)" } } } }
function NrptCleanup(){ Get-DnsClientNrptRule -ErrorAction SilentlyContinue | Where-Object { $_.Comment -eq 'NetSwitch' } | ForEach-Object { Remove-DnsClientNrptRule -Name $_.Name -Force -ErrorAction SilentlyContinue } }
function RemoveAdded($list){ foreach($r in @($list)){ if($r){
  Remove-NetRoute -DestinationPrefix $r.prefix -InterfaceIndex $r.ifIndex -NextHop $r.nexthop -PolicyStore ActiveStore -Confirm:$false -ErrorAction SilentlyContinue } } }
function WaitIP($i){ for($t=0; $t -lt 24; $t++){
  if(Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '169.254.*' }){ break }
  Start-Sleep -Milliseconds 500 } }
""".replace("__GROUP__", FW_GROUP).replace("__PREFIX__", RULE_PREFIX)


APPLY_PS = r"""
# الأخطاء تُجمع وتُرجع (أوامر الاستعلام فقط تُسكَت صراحةً)
$ErrorActionPreference='Continue'
$c = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('__CFG__')) | ConvertFrom-Json
""" + _COMMON_PS + r"""
# قواعد حجب لمحوّل: كل TCP، وUDP عدا DHCP (67/68 و 546/547)، وICMPv4، وICMPv6 echo فقط
# (Neighbor Discovery 133–136 يبقى ليستمر IPv6 بعد رفع العزل)، وبروتوكولات الأنفاق (GRE/ESP/AH/6in4)،
# وكل الوارد. قواعد Block تتقدّم على Allow في جدار حماية ويندوز.
$defs=@(
  @{n='out-tcp';  d='Outbound'; p='TCP'},
  @{n='out-udp';  d='Outbound'; p='UDP'; rp=@('1-66','68-546','548-65535')},
  @{n='out-icmp4';d='Outbound'; p='ICMPv4'},
  @{n='out-icmp6';d='Outbound'; p='ICMPv6'; it=@('128')},
  @{n='out-gre';  d='Outbound'; p='47'}, @{n='out-esp'; d='Outbound'; p='50'},
  @{n='out-ah';   d='Outbound'; p='51'}, @{n='out-6in4'; d='Outbound'; p='41'},
  @{n='in-tcp';   d='Inbound';  p='TCP'},
  @{n='in-udp';   d='Inbound';  p='UDP'; lp=@('1-67','69-545','547-65535')},
  @{n='in-icmp4'; d='Inbound';  p='ICMPv4'},
  @{n='in-icmp6'; d='Inbound';  p='ICMPv6'; it=@('128')}
)
$en = if($c.fw_test_disabled){ 'False' } else { 'True' }
function FwBlock($guid,$idx){
  $ad = Get-NetAdapter -InterfaceIndex $idx -ErrorAction SilentlyContinue
  if(-not $ad){ E "fw: adapter $idx not found"; return }
  if("$($ad.Status)" -eq 'Disabled'){ return }   # يُعزل عند تفعيله (حلقة المطابقة)
  $have=@{}; foreach($r in @(Get-NetFirewallRule -Group $G -ErrorAction SilentlyContinue)){ $have["$($r.Name)"]=1 }
  $alias=[System.Management.Automation.WildcardPattern]::Escape("$($ad.Name)")
  foreach($d in $defs){
    $name="$P$guid-$($d.n)"
    if($have.ContainsKey($name)){ continue }
    $a=@{ Name=$name; DisplayName="Network Switcher: block $($d.n) on $($ad.Name)"; Group=$G; Direction=$d.d;
          Action='Block'; Protocol=$d.p; InterfaceAlias=$alias; Enabled=$en; Profile='Any'; ErrorAction='Stop' }
    if($d.rp){ $a.RemotePort=$d.rp }; if($d.lp){ $a.LocalPort=$d.lp }; if($d.it){ $a.IcmpType=$d.it }
    try { New-NetFirewallRule @a | Out-Null } catch { E "fw $name : $($_.Exception.Message)" }
  } }

$disabled=New-Object System.Collections.ArrayList
$win=[int]$c.win
# 0) تفعيل محوّل الوضع المختار إن كان معطّلاً (بطلب صريح من المستخدم أو أعاده العزل الصارم)
foreach($i in @($c.enable)){ if([int]$i -gt 0){
  try { Get-NetAdapter -InterfaceIndex $i -ErrorAction Stop | Enable-NetAdapter -Confirm:$false -ErrorAction Stop; WaitIP $i } catch { E "enable $i : $($_.Exception.Message)" } } }
# 1) العزل أولاً (fail-closed): حجب الخاسرين قبل فتح أي شيء
if($c.method -eq 'firewall'){
  foreach($l in @($c.lose)){ if($l){ FwBlock "$($l.guid)".ToUpper() ([int]$l.index) } }
} elseif($c.method -eq 'disable'){
  foreach($l in @($c.lose)){ if($l){
    $ad = Get-NetAdapter -InterfaceIndex ([int]$l.index) -ErrorAction SilentlyContinue
    if($ad -and "$($ad.Status)" -ne 'Disabled'){
      try { $ad | Disable-NetAdapter -Confirm:$false -ErrorAction Stop; [void]$disabled.Add("$($l.guid)".ToUpper()) } catch { E "disable $($l.index): $($_.Exception.Message)" } } } }
}
# 2) رفع العزل عمّا لم يعد خاسراً (ومنه الفائز)
if($c.method -eq 'firewall'){ FwSync @($c.lose | ForEach-Object { $_.guid }) } else { FwSync @() }
foreach($i in @($c.reenable)){ if([int]$i -gt 0){
  try { Get-NetAdapter -InterfaceIndex $i -ErrorAction Stop | Enable-NetAdapter -Confirm:$false -ErrorAction Stop } catch { E "re-enable $i : $($_.Exception.Message)" } } }
# 3) الأولويات: الخاسرون أولاً ثم الفائز (لا لحظة تعادل)
function Prio(){ foreach($i in @($c.demote)){ SetM ([int]$i) 500 }; SetM $win 5; PinRoute $win }
Prio
# 4) تنظيف ما أضافه البرنامج سابقاً + بقايا الوضع المزدوج (NRPT)
RemoveAdded $c.remove
NrptCleanup
$added=@()
# 5) شبكة داخلية بلا بوابة افتراضية: مسار افتراضي مؤقت عبر البوابة المُدخلة يدوياً
if($c.gw_route){
  if(-not (Get-NetRoute -InterfaceIndex $win -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)){
    try { New-NetRoute -DestinationPrefix '0.0.0.0/0' -InterfaceIndex $win -NextHop $c.gw_route -RouteMetric 0 -PolicyStore ActiveStore -ErrorAction Stop | Out-Null
          $added += [pscustomobject]@{ prefix='0.0.0.0/0'; ifIndex=$win; nexthop="$($c.gw_route)" } }
    catch { E "GW: $($_.Exception.Message)" } } }
Clear-DnsClientCache -ErrorAction SilentlyContinue
# 6) انتظار استقرار المسار (حتى ~5 ث) مع إعادة تطبيق مرة واحدة
$best=0
for($t=0; $t -lt 17; $t++){
  Start-Sleep -Milliseconds 300
  $best = [int](Find-NetRoute -RemoteIPAddress 8.8.8.8 -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceIndex } | Select-Object -First 1).InterfaceIndex
  if($win -le 0 -or $best -eq $win){ break }
  if($t -eq 6){ Prio }
}
$best6 = [int](Find-NetRoute -RemoteIPAddress 2001:4860:4860::8888 -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceIndex } | Select-Object -First 1).InterfaceIndex
$wst = "$((Get-NetAdapter -InterfaceIndex $win -ErrorAction SilentlyContinue).Status)"
$nrules = @(Get-NetFirewallRule -Group $G -ErrorAction SilentlyContinue).Count
[pscustomobject]@{ best=$best; best6=$best6; added=@($added); errors=@($errs); win_status=$wst;
  disabled=@($disabled); rules=$nrules } | ConvertTo-Json -Compress -Depth 5
"""

RESET_PS = r"""
$ErrorActionPreference='Continue'
$c = [System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String('__CFG__')) | ConvertFrom-Json
""" + _COMMON_PS + r"""
# 1) حذف كل قواعد العزل
FwSync @()
# 2) إعادة تفعيل ما عطّله «العزل الصارم»
foreach($i in @($c.reenable)){ if([int]$i -gt 0){
  try { Get-NetAdapter -InterfaceIndex $i -ErrorAction Stop | Enable-NetAdapter -Confirm:$false -ErrorAction Stop; WaitIP $i } catch { E "re-enable $i : $($_.Exception.Message)" } } }
# 3) استعادة الحالة الأصلية من السجل
function Fam($i,$af,$auto,$metric){
  if(-not (Get-NetIPInterface -InterfaceIndex $i -AddressFamily $af -ErrorAction SilentlyContinue)){ return }
  try {
    if($auto -eq 'Enabled' -or $metric -lt 0){ Set-NetIPInterface -InterfaceIndex $i -AddressFamily $af -AutomaticMetric Enabled -ErrorAction Stop }
    else { Set-NetIPInterface -InterfaceIndex $i -AddressFamily $af -InterfaceMetric ([int]$metric) -ErrorAction Stop }
  } catch { E "restore $i/$af : $($_.Exception.Message)" } }
$done=@()
foreach($r in @($c.restore)){ if($r){
  $i=[int]$r.index
  Fam $i 'IPv4' "$($r.auto4)" ([int]$r.metric4)
  Fam $i 'IPv6' "$($r.auto6)" ([int]$r.metric6)
  foreach($rt in @($r.routes)){ if($rt){
    foreach($x in @(Get-NetRoute -InterfaceIndex $i -DestinationPrefix $rt.prefix -NextHop $rt.nexthop -PolicyStore ActiveStore -ErrorAction SilentlyContinue)){
      if($x.RouteMetric -ne [int]$rt.metric){ try { Set-NetRoute -InputObject $x -RouteMetric ([int]$rt.metric) -Confirm:$false -ErrorAction Stop } catch { E "route restore $i : $($_.Exception.Message)" } } } } }
  $done += "$($r.guid)".ToUpper()
} }
# 4) محوّلات بقيت بأولوية يدوية من إصدار سابق (5/500) دون سجل: أولوية ويندوز التلقائية
foreach($i in @($c.legacy)){ if([int]$i -gt 0){ Fam ([int]$i) 'IPv4' 'Enabled' -1; Fam ([int]$i) 'IPv6' 'Enabled' -1 } }
RemoveAdded $c.remove
NrptCleanup
Clear-DnsClientCache -ErrorAction SilentlyContinue
$nrules = @(Get-NetFirewallRule -Group $G -ErrorAction SilentlyContinue).Count
[pscustomobject]@{ restored=@($done); errors=@($errs); rules=$nrules } | ConvertTo-Json -Compress -Depth 4
"""

DIAG_PS = r"""
$ErrorActionPreference='SilentlyContinue'
function S($title,$cmd){ "=== $title ===`n" + ((& $cmd) | Out-String -Width 240) }
$t  = S 'Get-NetAdapter' { Get-NetAdapter | Format-Table Name,InterfaceDescription,Status,ifIndex,InterfaceGuid,MediaConnectionState -AutoSize }
$t += S 'IP configuration' { Get-NetIPConfiguration -All | Format-List InterfaceAlias,InterfaceIndex,IPv4Address,IPv6Address,IPv4DefaultGateway,IPv6DefaultGateway,DNSServer }
$t += S 'Interface metrics' { Get-NetIPInterface | Sort-Object ifIndex | Format-Table ifIndex,InterfaceAlias,AddressFamily,InterfaceMetric,AutomaticMetric,ConnectionState -AutoSize }
$t += S 'Default routes' { Get-NetRoute -DestinationPrefix '0.0.0.0/0','::/0' | Format-Table ifIndex,InterfaceAlias,DestinationPrefix,NextHop,RouteMetric,PolicyStore -AutoSize }
$t += S 'Best route' { Find-NetRoute -RemoteIPAddress 8.8.8.8 | Select-Object -Last 1 | Format-List InterfaceAlias,NextHop; Find-NetRoute -RemoteIPAddress 2001:4860:4860::8888 | Select-Object -Last 1 | Format-List InterfaceAlias,NextHop }
$t += S 'Firewall profiles' { Get-NetFirewallProfile | Format-Table Name,Enabled,DefaultInboundAction,DefaultOutboundAction -AutoSize; Get-Service MpsSvc | Format-Table Name,Status -AutoSize }
$t += S 'Isolation rules (NetworkSwitcher)' { Get-NetFirewallRule -Group '__GROUP__' | ForEach-Object { $f=$_ | Get-NetFirewallInterfaceFilter; [pscustomobject]@{ Name=$_.Name; Enabled=$_.Enabled; Dir=$_.Direction; Interface=($f.InterfaceAlias -join ',') } } | Format-Table -AutoSize }
$t += S 'NRPT (NetSwitch)' { Get-DnsClientNrptRule | Where-Object { $_.Comment -eq 'NetSwitch' } | Format-Table Namespace,NameServers -AutoSize }
$t += S 'DNS servers' { Get-DnsClientServerAddress | Where-Object { $_.ServerAddresses } | Format-Table InterfaceAlias,AddressFamily,ServerAddresses -AutoSize }
[pscustomobject]@{ t=$t } | ConvertTo-Json -Compress
""".replace("__GROUP__", FW_GROUP)
