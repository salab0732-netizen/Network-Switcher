# -*- coding: utf-8 -*-
"""تشغيل PowerShell مخفياً.

- PSSession: عملية PowerShell واحدة دائمة تستقبل السكربتات عبر stdin وتُرجع JSON
  (توفير 0.5–1.5 ث من إقلاع powershell.exe في كل نداء؛ القراءة كل بضع ثوانٍ لم تعد تُطلق عملية).
- ps_json: تشغيل لمرة واحدة (احتياطي إن تعذّرت الجلسة الدائمة، مثلاً في Constrained Language Mode).
"""
import base64
import json
import queue
import subprocess
import threading
import time

from .common import IS_WIN, log

_NO_WINDOW = 0x08000000 if IS_WIN else 0
PS_EXE = "powershell.exe" if IS_WIN else "pwsh"

_PS_PREFIX = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
              "$ProgressPreference='SilentlyContinue';")


def _startupinfo():
    if not IS_WIN:
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return si


def run_hidden(args, timeout=20):
    return subprocess.run(
        args, capture_output=True, timeout=timeout, encoding="utf-8", errors="replace",
        creationflags=_NO_WINDOW, startupinfo=_startupinfo(), stdin=subprocess.DEVNULL)


def ps_str(s):
    """نص آمن داخل '...' في PowerShell"""
    return "'" + str(s).replace("'", "''") + "'"


def _encode(script):
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _last_json(text):
    for line in reversed((text or "").strip().splitlines()):
        line = line.strip().lstrip("\ufeff")
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                return None
    return None


def ps_json(script, timeout=25, exe=None):
    """تشغيل سكربت لمرة واحدة؛ يُرجع (json أو None، قائمة أخطاء)."""
    try:
        r = run_hidden([exe or PS_EXE, "-NoProfile", "-NonInteractive", "-NoLogo",
                        "-ExecutionPolicy", "Bypass", "-EncodedCommand", _encode(_PS_PREFIX + script)],
                       timeout=timeout)
    except subprocess.TimeoutExpired:
        log.warning("PowerShell timeout")
        return None, ["timeout"]
    except Exception as e:
        log.error(f"PowerShell error: {e}")
        return None, [str(e)]
    errs = [l for l in r.stderr.strip().splitlines() if l.strip()] if r.stderr.strip() else []
    d = _last_json(r.stdout)
    if d is None:
        log.warning(f"ps no json: {r.stdout[-300:]!r} {r.stderr[-300:]!r}")
    return d, errs


# حلقة الجلسة الدائمة: سطر الإدخال = "<id> <base64 UTF-8 script>"، والإخراج سطر
# "@@NS <id> <base64 JSON {out, err}>". كل سكربت يعمل في نطاق فرعي (& $sb) فلا تتسرّب متغيراته.
_LOOP = r"""
[Console]::OutputEncoding=[System.Text.Encoding]::UTF8
$ProgressPreference='SilentlyContinue'
$in=[Console]::In
while($true){
  $line=$in.ReadLine()
  if($null -eq $line){ break }
  $sp=$line.IndexOf(' ')
  if($sp -lt 1){ continue }
  $id=$line.Substring(0,$sp)
  $errs=New-Object System.Collections.ArrayList
  $last=''
  try {
    $code=[System.Text.Encoding]::UTF8.GetString([System.Convert]::FromBase64String($line.Substring($sp+1)))
    $sb=[scriptblock]::Create($code)
    foreach($o in @(& $sb 2>&1)){
      if($o -is [System.Management.Automation.ErrorRecord]){ if($errs.Count -lt 30){ [void]$errs.Add([string]$o) } }
      elseif($o -is [string]){ $t=$o.Trim(); if($t.StartsWith('{') -or $t.StartsWith('[')){ $last=$t } }
    }
  } catch { [void]$errs.Add([string]$_) }
  $res=[pscustomobject]@{ out=$last; err=@($errs) } | ConvertTo-Json -Compress -Depth 3
  $b=[System.Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($res))
  [Console]::Out.WriteLine("@@NS $id $b")
  [Console]::Out.Flush()
}
"""


class PSSession:
    """عملية PowerShell دائمة. آمنة مع الخيوط (نداء واحد في كل مرة)."""

    def __init__(self, exe=None):
        self.exe = exe or PS_EXE
        self._p = None
        self._q = None
        self._lock = threading.Lock()
        self._seq = 0
        self.failures = 0
        self.disabled = False   # بعد إخفاقات متتالية: الرجوع إلى التشغيل لمرة واحدة

    def _alive(self):
        return self._p is not None and self._p.poll() is None

    def _start(self):
        self._p = subprocess.Popen(
            [self.exe, "-NoProfile", "-NonInteractive", "-NoLogo", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", _encode(_LOOP)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", bufsize=1,
            creationflags=_NO_WINDOW, startupinfo=_startupinfo())
        q = queue.Queue()
        self._q = q

        def reader(stream, q=q):
            try:
                for line in stream:
                    q.put(line.rstrip("\r\n"))
            except Exception:
                pass
            q.put(None)

        def drain(stream):
            try:
                for line in stream:
                    if line.strip():
                        log.debug(f"ps session stderr: {line.strip()[:300]}")
            except Exception:
                pass

        threading.Thread(target=reader, args=(self._p.stdout,), daemon=True, name="ps-out").start()
        threading.Thread(target=drain, args=(self._p.stderr,), daemon=True, name="ps-err").start()

    def close(self):
        p, self._p = self._p, None
        if p is not None:
            try:
                p.kill()
                p.wait(timeout=3)
            except Exception:
                pass

    def call(self, script, timeout=25):
        """يُرجع (json أو None، قائمة أخطاء PowerShell)."""
        with self._lock:
            for attempt in (1, 2):
                try:
                    if not self._alive():
                        self._start()
                    self._seq += 1
                    sid = str(self._seq)
                    payload = base64.b64encode(script.encode("utf-8")).decode("ascii")
                    self._p.stdin.write(f"{sid} {payload}\n")
                    self._p.stdin.flush()
                except Exception as e:
                    log.warning(f"ps session start/write: {e}")
                    self.close()
                    continue
                deadline = time.monotonic() + timeout
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        log.warning("ps session timeout — restarting")
                        self.close()
                        self.failures += 1
                        return None, ["timeout"]
                    try:
                        line = self._q.get(timeout=left)
                    except queue.Empty:
                        continue
                    if line is None:          # العملية انتهت: إعادة المحاولة مرة
                        self.close()
                        break
                    if not line.startswith("@@NS "):
                        continue
                    parts = line.split(" ", 2)
                    if len(parts) != 3 or parts[1] != sid:
                        continue
                    try:
                        res = json.loads(base64.b64decode(parts[2]).decode("utf-8"))
                    except Exception:
                        res = {}
                    errs = [str(e) for e in (res.get("err") or []) if str(e).strip()]
                    out = res.get("out") or ""
                    d = None
                    if out:
                        try:
                            d = json.loads(out)
                        except json.JSONDecodeError:
                            d = None
                    self.failures = 0 if d is not None else self.failures + 1
                    return d, errs
            self.failures += 1
            return None, ["PowerShell session failed"]


class PSRunner:
    """واجهة موحّدة: الجلسة الدائمة أولاً، والتشغيل لمرة واحدة احتياطاً."""

    def __init__(self, exe=None, persistent=True):
        self.exe = exe or PS_EXE
        self.session = PSSession(self.exe) if persistent else None

    def run(self, script, timeout=25):
        s = self.session
        if s is not None and not s.disabled:
            d, errs = s.call(script, timeout=timeout)
            if d is not None:
                return d, errs
            if s.failures >= 3:
                log.warning("ps session disabled — falling back to one-shot PowerShell")
                s.disabled = True
                s.close()
            if errs != ["PowerShell session failed"]:
                # السكربت نُفّذ (أو انتهت مهلته) دون JSON: لا نعيد تنفيذه حتى لا يتكرر تعديل جزئي
                return None, errs
        return ps_json(script, timeout=timeout, exe=self.exe)

    def close(self):
        if self.session:
            self.session.close()
