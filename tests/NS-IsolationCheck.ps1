<#
  Network Switcher - isolation check (READ-ONLY)
  ------------------------------------------------
  This script changes NOTHING on the computer. It only reads adapters, routes,
  metrics, DNS, firewall and the scheduled task, and opens a few short TCP
  test connections to see which network can actually be reached.

  Usage (Windows PowerShell 5.1, normal or admin window):
    powershell -ExecutionPolicy Bypass -File .\NS-IsolationCheck.ps1
    powershell -ExecutionPolicy Bypass -File .\NS-IsolationCheck.ps1 -Guided
    powershell -ExecutionPolicy Bypass -File .\NS-IsolationCheck.ps1 -InternalHost 10.32.0.20

  -Guided        walks through: Internet mode, Internal mode, Internal mode with cable unplugged.
  -InternalHost  an internal server IP to test (optional; the internal gateway is always tested).
  The report is saved on the Desktop as NS-check-<date>.txt
#>
param(
  [switch]$Guided,
  [string]$InternalHost = '',
  [int]$TimeoutMs = 1500
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$script:Rows = New-Object System.Collections.ArrayList

function Add-Row([string]$Section, [string]$Check, [string]$Result, [string]$Detail) {
  [void]$script:Rows.Add([pscustomobject]@{ Section = $Section; Check = $Check; Result = $Result; Detail = $Detail })
  $color = 'Gray'
  switch ($Result) { 'PASS' { $color = 'Green' } 'LEAK' { $color = 'Red' } 'FAIL' { $color = 'Red' } 'WARN' { $color = 'Yellow' } 'INFO' { $color = 'Cyan' } }
  Write-Host ("[{0,-4}] {1,-14} {2}" -f $Result, $Section, $Check) -ForegroundColor $color
  if ($Detail) { Write-Host ("        {0}" -f $Detail) -ForegroundColor DarkGray }
}

# TCP test. Returns: open | refused | fail | timeout. open/refused = the host was reached.
function Test-Tcp([string]$Target, [int]$Port, [string]$Source = '') {
  $s = $null
  try {
    $addr = [System.Net.IPAddress]::Parse($Target)
    $s = New-Object System.Net.Sockets.Socket($addr.AddressFamily, [System.Net.Sockets.SocketType]::Stream, [System.Net.Sockets.ProtocolType]::Tcp)
    if ($Source) { $s.Bind((New-Object System.Net.IPEndPoint([System.Net.IPAddress]::Parse($Source), 0))) }
    $iar = $s.BeginConnect($addr, $Port, $null, $null)
    if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs)) { return 'timeout' }
    try { $s.EndConnect($iar); return 'open' }
    catch {
      $inner = $_.Exception.InnerException
      if ($inner -and ("$($inner.SocketErrorCode)" -eq 'ConnectionRefused')) { return 'refused' }
      return 'fail'
    }
  } catch { return 'fail' }
  finally { if ($s) { try { $s.Close() } catch {} } }
}
function Reached([string]$r) { return ($r -eq 'open' -or $r -eq 'refused') }

# Is a host reachable on any common port (gateways often answer on one of them or refuse = reachable)
function Test-HostAny([string]$Target, [string]$Source = '') {
  foreach ($p in 53, 80, 443, 445, 22, 8080) {
    $r = Test-Tcp $Target $p $Source
    if (Reached $r) { return "port $p $r" }
  }
  return ''
}

# ── configuration of Network Switcher ────────────────────────────────────────
function Read-NsConfig {
  $f = Join-Path $env:APPDATA 'NetworkSwitcher\config.json'
  if (Test-Path $f) {
    try { return (Get-Content $f -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { }
  }
  return $null
}

function Get-State {
  $cfg = Read-NsConfig
  $ads = @(Get-NetAdapter -IncludeHidden:$false | Where-Object { $_.Status -ne 'Not Present' })
  $st = [ordered]@{ cfg = $cfg; adapters = @() }
  foreach ($a in $ads) {
    $v4 = @(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '169.254.*' })
    $v6 = @(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv6 -ErrorAction SilentlyContinue |
            Where-Object { $_.IPAddress -notlike 'fe80*' -and $_.IPAddress -notlike 'fd*' -and $_.IPAddress -notlike 'fc*' -and "$($_.AddressState)" -eq 'Preferred' })
    $i4 = Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue
    $i6 = Get-NetIPInterface -InterfaceIndex $a.ifIndex -AddressFamily IPv6 -ErrorAction SilentlyContinue
    $r4 = @(Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)
    $r6 = @(Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '::/0' -ErrorAction SilentlyContinue)
    $dns = @((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -ErrorAction SilentlyContinue).ServerAddresses | Where-Object { $_ })
    $st.adapters += [pscustomobject]@{
      Name = $a.Name; Index = [int]$a.ifIndex; Desc = $a.InterfaceDescription; Status = "$($a.Status)"
      Guid = "$($a.InterfaceGuid)"; Virtual = [bool]$a.Virtual
      IPv4 = @($v4 | ForEach-Object { $_.IPAddress }); IPv6 = @($v6 | ForEach-Object { $_.IPAddress })
      Metric4 = $i4.InterfaceMetric; Auto4 = "$($i4.AutomaticMetric)"; Metric6 = $i6.InterfaceMetric; Auto6 = "$($i6.AutomaticMetric)"
      Gw4 = @($r4 | Where-Object { "$($_.PolicyStore)" -eq 'ActiveStore' } | ForEach-Object { $_.NextHop } | Select-Object -Unique)
      Routes4 = @($r4 | ForEach-Object { "$($_.NextHop) m=$($_.RouteMetric) $($_.PolicyStore)" })
      Routes6 = @($r6 | ForEach-Object { "$($_.NextHop) m=$($_.RouteMetric) $($_.PolicyStore)" })
      Dns = $dns
    }
  }
  return $st
}

function Best-Index([string]$ip) {
  $r = Find-NetRoute -RemoteIPAddress $ip -ErrorAction SilentlyContinue | Where-Object { $_.InterfaceIndex } | Select-Object -First 1
  if ($r) { return [int]$r.InterfaceIndex } else { return 0 }
}

# ── one full check round ─────────────────────────────────────────────────────
function Invoke-Round([string]$Label, [string]$ExpectMode = '') {
  Write-Host ''
  Write-Host ("===== {0} =====" -f $Label) -ForegroundColor White
  $st = Get-State
  $cfg = $st.cfg
  $byName = @{}; foreach ($a in $st.adapters) { $byName[$a.Name] = $a }
  $byIdx = @{};  foreach ($a in $st.adapters) { $byIdx[$a.Index] = $a }

  if (-not $cfg) { Add-Row $Label 'config.json' 'WARN' 'Network Switcher config not found in %APPDATA%\NetworkSwitcher' }
  $inetName = "$($cfg.internet_if)"; $intraName = "$($cfg.intranet_if)"
  $inet = $byName[$inetName]; $intra = $byName[$intraName]
  Add-Row $Label 'roles' 'INFO' ("internet_if='{0}'  intranet_if='{1}'  saved mode='{2}'" -f $inetName, $intraName, "$($cfg.mode)")
  if ($inetName -and -not $inet) { Add-Row $Label 'internet adapter' 'WARN' "'$inetName' no longer exists (renamed / new USB instance?)" }
  if ($intraName -and -not $intra) { Add-Row $Label 'intranet adapter' 'WARN' "'$intraName' no longer exists" }

  # inventory
  foreach ($a in $st.adapters) {
    Add-Row $Label ("adapter " + $a.Name) 'INFO' ("{0} | {1} | v4={2} v6={3} | metric v4={4}({5}) v6={6}({7}) | gw4={8} | r6={9} | dns={10}{11}" -f `
      $a.Status, $a.Desc, ($a.IPv4 -join ','), ($a.IPv6 -join ','), $a.Metric4, $a.Auto4, $a.Metric6, $a.Auto6, ($a.Gw4 -join ','), ($a.Routes6 -join ';'), ($a.Dns -join ','), $(if ($a.Virtual) { ' | VIRTUAL' } else { '' }))
  }

  # orphan manual metrics (B4)
  foreach ($a in $st.adapters) {
    $manual = ($a.Auto4 -eq 'Disabled' -or $a.Auto6 -eq 'Disabled')
    if ($manual -and $a.Name -ne $inetName -and $a.Name -ne $intraName) {
      Add-Row $Label 'orphan metric' 'WARN' ("{0} keeps a manual metric (v4={1}, v6={2}) but is not managed any more" -f $a.Name, $a.Metric4, $a.Metric6)
    }
  }
  # persistent default-route metric changed (B4)
  foreach ($a in $st.adapters) {
    foreach ($r in $a.Routes4) { if ($r -match 'm=0 PersistentStore') { Add-Row $Label 'persistent route' 'WARN' "$($a.Name): $r (permanent change)" } }
  }

  # which adapter is meant to be active
  $b4 = Best-Index '8.8.8.8'; $b6 = Best-Index '2001:4860:4860::8888'
  $n4 = if ($byIdx[$b4]) { $byIdx[$b4].Name } elseif ($b4) { "ifIndex $b4 (hidden/virtual)" } else { 'none' }
  $n6 = if ($byIdx[$b6]) { $byIdx[$b6].Name } elseif ($b6) { "ifIndex $b6 (hidden/virtual)" } else { 'none' }
  Add-Row $Label 'best route IPv4' 'INFO' $n4
  Add-Row $Label 'best route IPv6' 'INFO' $n6

  $mode = $ExpectMode
  if (-not $mode) {
    if ($inet -and $b4 -eq $inet.Index) { $mode = 'internet' } elseif ($intra -and $b4 -eq $intra.Index) { $mode = 'intranet' }
  }
  if ($ExpectMode -and $inet -and $intra) {
    $want = if ($ExpectMode -eq 'internet') { $inet.Index } else { $intra.Index }
    if ($b4 -ne $want) { Add-Row $Label 'mode applied' 'FAIL' "expected $ExpectMode but IPv4 best route is $n4" }
  }
  if (-not $mode) { Add-Row $Label 'mode' 'WARN' 'cannot tell the active mode (VPN/tunnel or unmanaged adapter holds the best route?)' }
  else { Add-Row $Label 'mode' 'INFO' $mode }

  $active = $null; if ($mode -eq 'internet') { $active = $inet } elseif ($mode -eq 'intranet') { $active = $intra }

  # IPv6 leak through another adapter (B3)
  if ($active -and $b6 -and $b6 -ne $active.Index) {
    $v6ok = (Reached (Test-Tcp '2606:4700:4700::1111' 443)) -or (Reached (Test-Tcp '2001:4860:4860::8888' 53))
    if ($v6ok) { Add-Row $Label 'IPv6 leak' 'LEAK' "IPv6 internet goes out through $n6 while mode is $mode" }
    else { Add-Row $Label 'IPv6 route' 'WARN' "IPv6 default route points to $n6 (not reachable right now)" }
  } elseif ($active) { Add-Row $Label 'IPv6 route' 'PASS' "IPv6 follows $($active.Name) or there is none" }

  # system-routed reachability
  $v4inet = @(); foreach ($t in @(@('1.1.1.1', 443), @('8.8.8.8', 53))) { $v4inet += (Test-Tcp $t[0] $t[1]) }
  $inetUp = ($v4inet | Where-Object { Reached $_ }).Count -gt 0
  Add-Row $Label 'internet IPv4 (system route)' 'INFO' ($v4inet -join ',')
  $gw = ''
  if ($intra -and $intra.Gw4.Count -gt 0) { $gw = $intra.Gw4[0] } elseif ($cfg.intranet_gw) { $gw = "$($cfg.intranet_gw)" }
  $intraHit = ''
  if ($gw) { $intraHit = Test-HostAny $gw }
  $hostHit = ''
  if ($InternalHost) { $hostHit = Test-HostAny $InternalHost }
  Add-Row $Label 'internal gateway (system route)' 'INFO' ("{0}: {1}" -f $gw, $(if ($intraHit) { "reached ($intraHit)" } else { 'not reached' }))
  if ($InternalHost) { Add-Row $Label 'internal host' 'INFO' ("{0}: {1}" -f $InternalHost, $(if ($hostHit) { "reached ($hostHit)" } else { 'not reached' })) }

  if ($mode -eq 'internet') {
    if ($intraHit -or $hostHit) { Add-Row $Label 'S1 internal reachable in Internet mode' 'LEAK' 'the internal network is still reachable' }
    else { Add-Row $Label 'S1 internal reachable in Internet mode' 'PASS' '' }
  }
  if ($mode -eq 'intranet' -and $inetUp -and $intra -and $b4 -ne $intra.Index) {
    Add-Row $Label 'internet in Internal mode' 'LEAK' "internet reached through $n4"
  } elseif ($mode -eq 'intranet' -and $inetUp) {
    Add-Row $Label 'internet in Internal mode' 'INFO' 'internet works through the internal adapter itself (the cable carries internet)'
  }

  # source-bound tests: every NON-active adapter must reach nothing (S5)
  if ($active) {
    foreach ($a in $st.adapters) {
      if ($a.Index -eq $active.Index -or $a.Status -ne 'Up') { continue }
      foreach ($ip in $a.IPv4) {
        $r1 = Test-Tcp '1.1.1.1' 443 $ip
        $own = ''; if ($a.Gw4.Count -gt 0) { $own = Test-HostAny $a.Gw4[0] $ip }
        if ((Reached $r1) -or $own) { Add-Row $Label ("S5 bound to " + $a.Name) 'LEAK' ("from $ip -> 1.1.1.1:443 $r1; own gateway: " + $(if ($own) { $own } else { 'no' })) }
        else { Add-Row $Label ("S5 bound to " + $a.Name) 'PASS' "from $ip nothing reachable" }
      }
      foreach ($ip in $a.IPv6) {
        $r6 = Test-Tcp '2606:4700:4700::1111' 443 $ip
        if (Reached $r6) { Add-Row $Label ("S5 IPv6 bound to " + $a.Name) 'LEAK' "from $ip -> [2606:4700:4700::1111]:443 $r6" }
      }
    }
  }

  # DNS (S7)
  $dnsActive = @($st.adapters | Where-Object { $_.Status -eq 'Up' -and $_.Dns.Count -gt 0 })
  if ($dnsActive.Count -gt 1) { Add-Row $Label 'S7 DNS on several adapters' 'WARN' (($dnsActive | ForEach-Object { "$($_.Name)=$($_.Dns -join ',')" }) -join ' | ') }
  return $mode
}

# ── system-wide checks (once) ────────────────────────────────────────────────
function Invoke-System {
  Write-Host ''
  Write-Host '===== system =====' -ForegroundColor White
  Add-Row 'system' 'Windows' 'INFO' ("{0} build {1}, PowerShell {2}, admin={3}" -f (Get-CimInstance Win32_OperatingSystem).Caption, [Environment]::OSVersion.Version.Build, $PSVersionTable.PSVersion, ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator))
  Add-Row 'system' 'language mode' $(if ("$($ExecutionContext.SessionState.LanguageMode)" -eq 'FullLanguage') { 'PASS' } else { 'WARN' }) "$($ExecutionContext.SessionState.LanguageMode)"

  $pol = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\DNSClient'
  $smart = (Get-ItemProperty $pol -Name DisableSmartNameResolution -ErrorAction SilentlyContinue).DisableSmartNameResolution
  $llmnr = (Get-ItemProperty $pol -Name EnableMulticast -ErrorAction SilentlyContinue).EnableMulticast
  Add-Row 'system' 'smart multi-homed DNS' $(if ($smart -eq 1) { 'PASS' } else { 'WARN' }) $(if ($smart -eq 1) { 'disabled by policy' } else { 'enabled: DNS queries go out on all adapters' })
  Add-Row 'system' 'LLMNR' $(if ($llmnr -eq 0) { 'PASS' } else { 'WARN' }) $(if ($llmnr -eq 0) { 'disabled by policy' } else { 'enabled on every adapter' })

  $nrpt = @(Get-DnsClientNrptRule -ErrorAction SilentlyContinue | Where-Object { $_.Comment -eq 'NetSwitch' })
  if ($nrpt.Count) { Add-Row 'system' 'NRPT leftovers' 'WARN' ("{0} NetSwitch rule(s) from the old dual mode" -f $nrpt.Count) }

  foreach ($p in @(Get-NetFirewallProfile -ErrorAction SilentlyContinue)) {
    Add-Row 'system' ("firewall " + $p.Name) $(if ($p.Enabled) { 'PASS' } else { 'WARN' }) $(if ($p.Enabled) { 'enabled' } else { 'disabled: firewall-based isolation would not work' })
  }
  $fw = @(Get-NetFirewallRule -Group 'NetworkSwitcher' -ErrorAction SilentlyContinue)
  Add-Row 'system' 'isolation firewall rules' 'INFO' ("{0} rule(s) in group NetworkSwitcher" -f $fw.Count)

  $t = Get-ScheduledTask -TaskName 'DTW Network Switcher' -ErrorAction SilentlyContinue
  if ($t) {
    $s = $t.Settings
    Add-Row 'system' 'autostart on battery' $(if ($s.DisallowStartIfOnBatteries) { 'FAIL' } else { 'PASS' }) "DisallowStartIfOnBatteries=$($s.DisallowStartIfOnBatteries) StopIfGoingOnBatteries=$($s.StopIfGoingOnBatteries)"
    Add-Row 'system' 'autostart time limit' $(if ("$($s.ExecutionTimeLimit)" -eq 'PT0S') { 'PASS' } else { 'FAIL' }) "ExecutionTimeLimit=$($s.ExecutionTimeLimit)"
    $exe = ("$($t.Actions[0].Execute)").Trim('"')
    if ($exe -like "$env:LOCALAPPDATA*" -or $exe -like "$env:APPDATA*" -or $exe -like "$env:USERPROFILE*") {
      Add-Row 'system' 'elevated task path' 'WARN' "runs with highest rights from a user-writable folder: $exe"
    } else { Add-Row 'system' 'elevated task path' 'PASS' $exe }
  } else { Add-Row 'system' 'autostart task' 'INFO' 'not installed' }

  $ns = @(Get-Process -Name NetworkSwitcher, python, pythonw -ErrorAction SilentlyContinue)
  Add-Row 'system' 'app running' 'INFO' ("{0} process(es)" -f $ns.Count)
}

function Pause-Step([string]$text) {
  Write-Host ''
  Write-Host $text -ForegroundColor Yellow
  $k = Read-Host 'Press Enter when ready (or type s to skip)'
  return ($k -ne 's')
}

# ── main ─────────────────────────────────────────────────────────────────────
Write-Host 'Network Switcher isolation check - read-only, nothing is changed.' -ForegroundColor White
Invoke-System
if ($Guided) {
  if (Pause-Step 'STEP 1: in Network Switcher choose INTERNET mode and wait until it says done.') { [void](Invoke-Round 'internet' 'internet') }
  if (Pause-Step 'STEP 2: choose INTERNAL NETWORK mode and wait until it says done.') { [void](Invoke-Round 'intranet' 'intranet') }
  if (Pause-Step 'STEP 3 (S3 failover): stay in INTERNAL mode, UNPLUG the internal cable, wait 15 seconds.') {
    Start-Sleep -Seconds 2
    $v = @((Test-Tcp '1.1.1.1' 443), (Test-Tcp '8.8.8.8' 53))
    if (($v | Where-Object { Reached $_ }).Count) { Add-Row 'cable-out' 'S3 failover to internet' 'LEAK' "internet reachable with the cable out while in Internal mode ($($v -join ','))" }
    else { Add-Row 'cable-out' 'S3 failover to internet' 'PASS' 'no internet with the cable out' }
    [void](Invoke-Round 'cable-out' '')
    Write-Host 'Plug the internal cable back in.' -ForegroundColor Yellow
  }
} else {
  [void](Invoke-Round 'current' '')
}

$leaks = @($script:Rows | Where-Object { $_.Result -eq 'LEAK' }).Count
$fails = @($script:Rows | Where-Object { $_.Result -eq 'FAIL' }).Count
$warns = @($script:Rows | Where-Object { $_.Result -eq 'WARN' }).Count
Write-Host ''
Write-Host ("SUMMARY: LEAK={0}  FAIL={1}  WARN={2}" -f $leaks, $fails, $warns) -ForegroundColor $(if ($leaks -or $fails) { 'Red' } elseif ($warns) { 'Yellow' } else { 'Green' })

$out = Join-Path ([Environment]::GetFolderPath('Desktop')) ("NS-check-{0}.txt" -f (Get-Date -Format 'yyyyMMdd-HHmm'))
$script:Rows | Format-Table -AutoSize -Wrap Section, Check, Result, Detail | Out-String -Width 400 | Set-Content -Path $out -Encoding UTF8
Add-Content -Path $out -Value ("SUMMARY: LEAK={0}  FAIL={1}  WARN={2}" -f $leaks, $fails, $warns) -Encoding UTF8
Write-Host "Report saved: $out" -ForegroundColor White
