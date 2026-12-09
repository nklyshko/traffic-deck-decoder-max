"""Installation dispatch is tested without modifying a real TrafficDeck environment."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]


def fixture(tmp_path):
    repo = tmp_path / "decoder with space # ü"
    (repo / "scripts").mkdir(parents=True)
    shutil.copyfile(ROOT / "scripts/install.sh", repo / "scripts/install.sh")
    shutil.copyfile(ROOT / "Makefile", repo / "Makefile")
    executable = tmp_path / "installed trafficdeck"
    executable.write_text("#!" + sys.executable + "\n" + '''import json,os,sys
with open(os.environ["CALL_LOG"],"a") as f:
    f.write(json.dumps({"args":sys.argv[1:],"addr":os.getenv("GATEWAY_ADDR"),"home":os.getenv("TRAFFIC_DECK_HOME"),"no_cache":os.getenv("UV_NO_CACHE")})+"\\n")
if os.getenv("FAIL_COMMAND") and sys.argv[1:3] == ["decoders",os.environ["FAIL_COMMAND"]]:
    sys.exit(7)
''')
    executable.chmod(0o755)
    log = tmp_path / "calls.jsonl"
    env = dict(os.environ, TRAFFICDECK_BIN=str(executable), PYTHON=sys.executable,
               CALL_LOG=str(log), GATEWAY_ADDR="127.0.0.1:12345", TRAFFIC_DECK_HOME=str(tmp_path / "user home"))
    env.pop("FAIL_COMMAND", None)
    env.pop("UV_NO_CACHE", None)
    return repo, env, log


def calls(log):
    return [json.loads(line) for line in log.read_text().splitlines()]


@pytest.mark.parametrize("activate", [False, True])
def test_install_dispatch_and_quoted_paths(tmp_path, activate):
    repo, env, log = fixture(tmp_path)
    result = subprocess.run(["bash", str(repo / "scripts/install.sh"), "--activate" if activate else "--no-activate"], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    add, update = calls(log)
    assert add["args"] == ["decoders", "add", "--no-activate", "trafficdeck-max-decoder @ " + repo.as_uri()]
    assert add["addr"] == update["addr"] == env["GATEWAY_ADDR"]
    assert update["args"] == ["decoders", "update"] + ([] if activate else ["--no-activate"])
    assert add["no_cache"] is None and update["no_cache"] is None
    assert add["home"] == update["home"] == env["TRAFFIC_DECK_HOME"]


def test_add_failure_stops_before_update(tmp_path):
    repo, env, log = fixture(tmp_path)
    env["FAIL_COMMAND"] = "add"
    result = subprocess.run(["bash", str(repo / "scripts/install.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 7
    assert len(calls(log)) == 1
    assert "MAX installed" not in result.stdout


def test_missing_executable_and_unknown_argument(tmp_path):
    repo, env, log = fixture(tmp_path)
    env["TRAFFICDECK_BIN"] = str(tmp_path / "not installed")
    result = subprocess.run(["bash", str(repo / "scripts/install.sh")], env=env, capture_output=True, text=True)
    assert result.returncode != 0 and "TrafficDeck is not installed" in result.stderr
    assert not log.exists()
    result = subprocess.run(["bash", str(repo / "scripts/install.sh"), "--unknown"], env=env, capture_output=True, text=True)
    assert result.returncode == 2 and not log.exists()


def test_make_install_uses_selected_executable(tmp_path):
    if not shutil.which("make"):
        pytest.skip("make unavailable")
    repo, env, log = fixture(tmp_path)
    result = subprocess.run(["make", "-C", str(repo), "install", "TRAFFICDECK_BIN=" + env["TRAFFICDECK_BIN"], "PYTHON=" + sys.executable], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert calls(log)[1]["args"] == ["decoders", "update", "--no-activate"]
