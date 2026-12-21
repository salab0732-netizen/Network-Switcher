# -*- coding: utf-8 -*-
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(tmp_path, *args):
    env = dict(os.environ, NETSWITCH_DATA_DIR=str(tmp_path))
    out = tmp_path / "out.json"
    p = subprocess.run([sys.executable, os.path.join(ROOT, "netswitch.py"), "--demo", *args, "--json-file", str(out)],
                       capture_output=True, text=True, timeout=120, env=env, encoding="utf-8")
    return p.returncode, json.loads(out.read_text(encoding="utf-8"))


def test_status(tmp_path):
    rc, d = run(tmp_path, "--status")
    assert rc == 0 and d["ok"] and d["status"]["internet"]["name"] == "Wi-Fi"
    assert d["status"]["health"]["isolation"] in ("off", "none")
    assert (tmp_path / "cli_result.json").exists()


def test_mode_and_bad_mode(tmp_path):
    rc, d = run(tmp_path, "--mode", "intranet")
    assert rc == 0 and d["ok"] and d["status"]["health"]["isolation"] == "verified"
    rc, d = run(tmp_path, "--mode", "hybrid")
    assert rc == 2 and not d["ok"]


def test_reset(tmp_path):
    rc, d = run(tmp_path, "--reset")
    assert rc == 0 and d["ok"] and d["status"]["enforced_mode"] is None
