#!/usr/bin/env python3
"""Tests for the eginstall CLI (stdlib unittest, fake adb, no real device)."""

from __future__ import annotations

import hashlib
import http.server
import importlib.util
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_PATH = REPO_ROOT / "cli" / "eginstall"

_loader = SourceFileLoader("eginstall_cli", str(CLI_PATH))
_spec = importlib.util.spec_from_loader("eginstall_cli", _loader)
eginstall_mod = importlib.util.module_from_spec(_spec)
_loader.exec_module(eginstall_mod)


FAKE_ADB_BODY = r'''
import hashlib, json, os, sys
from pathlib import Path

state_dir = Path(os.environ["FAKE_ADB_STATE"])
state_dir.mkdir(parents=True, exist_ok=True)
state_file = state_dir / "state.json"
try:
    state = json.loads(state_file.read_text(encoding="utf-8"))
except Exception:
    state = {}
state.setdefault("devices", [])
state.setdefault("push_fail_times", 0)
state.setdefault("md5_mismatch", False)
state.setdefault("md5_mismatch_times", 0)
state.setdefault("install_rc", 0)
state.setdefault("install_output", "Success")
state.setdefault("dumpsys_version", "1.0.0")
state.setdefault("launch_fail", False)
state.setdefault("forward_fail", False)
state.setdefault("forwards", [])

device_root = state_dir / "device"
device_root.mkdir(parents=True, exist_ok=True)

args = sys.argv[1:]

# `adb -s <serial> ...` prefix: drop it so branches see the real command.
if args and args[0] == "-s":
    args = args[2:]

with open(state_dir / "calls.log", "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args, ensure_ascii=False) + "\n")

def save():
    state_file.write_text(json.dumps(state), encoding="utf-8")

def dev_path(remote):
    return device_root / remote.lstrip("/")

def md5_bytes(data):
    return hashlib.md5(data).hexdigest()

if not args:
    sys.exit(1)

command = args[0]

if command == "devices":
    print("List of devices attached")
    for entry in state["devices"]:
        if isinstance(entry, list):
            print(entry[0] + "\t" + entry[1])
        else:
            print(entry + "\tdevice")
    print()
    sys.exit(0)

if command == "push":
    local, remote = args[1], args[2]
    if state["push_fail_times"] > 0:
        state["push_fail_times"] -= 1
        save()
        print("adb: push failed", file=sys.stderr)
        sys.exit(1)
    src = Path(local)
    dst = dev_path(remote)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    save()
    sys.exit(0)

if command == "forward":
    sub = args[1]
    if sub == "--list":
        for entry in state["forwards"]:
            print(entry[0] + "\ttcp:" + entry[1] + "\ttcp:" + entry[2])
        sys.exit(0)
    if sub == "--remove":
        spec = args[2]  # tcp:<local>
        local_port = spec.split(":", 1)[1]
        state["forwards"] = [f for f in state["forwards"] if f[1] != local_port]
        save()
        sys.exit(0)
    # --add: tcp:L tcp:R
    if state.get("forward_fail"):
        print("adb: error: cannot bind listener", file=sys.stderr)
        sys.exit(1)
    local = args[1].split(":", 1)[1]
    remote = args[2].split(":", 1)[1]
    state["forwards"].append(["<serial>", local, remote])
    save()
    sys.exit(0)

if command == "shell":
    cmd = args[1] if len(args) > 1 else ""

    if cmd.startswith("mkdir -p "):
        dev_path(cmd[len("mkdir -p "):]).mkdir(parents=True, exist_ok=True)
        sys.exit(0)

    if " > " in cmd and cmd.startswith("cat "):
        left, right = cmd.split(" > ", 1)
        remote_dir = Path(left[len("cat "):].rsplit("/", 1)[0])
        merged = dev_path(right.strip())
        parts = sorted(dev_path(str(remote_dir)).glob("part-*"))
        data = b"".join(p.read_bytes() for p in parts)
        merged.parent.mkdir(parents=True, exist_ok=True)
        merged.write_bytes(data)
        sys.exit(0)

    if cmd.startswith("md5sum "):
        if state.get("md5_unreadable"):
            print("error: closed", file=sys.stderr)
            sys.exit(1)
        target = dev_path(cmd[len("md5sum "):].strip())
        digest = md5_bytes(target.read_bytes())
        if state["md5_mismatch"] or state.get("md5_mismatch_times", 0) > 0:
            if state.get("md5_mismatch_times", 0) > 0:
                state["md5_mismatch_times"] -= 1
                save()
            digest = "0" * 32
        print(digest + "  " + str(target))
        sys.exit(0)

    if cmd.startswith("pm install -r "):
        print(state["install_output"])
        save()
        sys.exit(state["install_rc"])

    if cmd.startswith("dumpsys package "):
        pkg = cmd[len("dumpsys package "):].strip()
        if state["dumpsys_version"] is not None:
            print("Package [" + pkg + "]")
            print("    versionName=" + state["dumpsys_version"])
        sys.exit(0)

    if cmd.startswith("am start -n "):
        if state["launch_fail"]:
            print("Error: Activity not started", file=sys.stderr)
            sys.exit(1)
        print("Starting: Intent { cmp=" + cmd[len("am start -n "):] + " }")
        sys.exit(0)

    if cmd.startswith("rm -rf "):
        target = cmd[len("rm -rf "):].strip()
        if "*" in target:
            prefix = target.rsplit("/", 1)[0]
            pattern = target.rsplit("/", 1)[1]
            for hit in dev_path(prefix).glob(pattern):
                if hit.is_dir():
                    for child in sorted(hit.rglob("*"), reverse=True):
                        child.unlink() if child.is_file() else child.rmdir()
                    hit.rmdir()
        else:
            hit = dev_path(target)
            if hit.is_dir():
                for child in sorted(hit.rglob("*"), reverse=True):
                    child.unlink() if child.is_file() else child.rmdir()
                hit.rmdir()
            elif hit.exists():
                hit.unlink()
        save()
        sys.exit(0)

    print("unsupported shell: " + cmd, file=sys.stderr)
    sys.exit(1)

print("unsupported command: " + command, file=sys.stderr)
sys.exit(1)
'''


FAKE_AAPT_BODY = r'''
import sys
print("package: name='com.fake' versionCode='1' versionName='1.0.0'")
sys.exit(0)
'''


class EginstallTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.state_dir = self.tmp / "state"
        self.state_dir.mkdir()
        self.fakebin = self.tmp / "bin"
        self.fakebin.mkdir()
        self.emptybin = self.tmp / "emptybin"
        self.emptybin.mkdir()
        self.fake_adb = self.fakebin / "adb"
        self.fake_aapt = self.fakebin / "aapt"
        self._write_fake_adb(self.fake_adb)
        self._write_fake_aapt(self.fake_aapt)
        self.write_state()
        self.base_env = {
            "HOME": str(self.home),
            "PATH": ":".join(
                [str(self.fakebin), str(Path(sys.executable).parent), "/usr/bin", "/bin"]
            ),
            "FAKE_ADB_STATE": str(self.state_dir),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }

    def _write_fake_adb(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!" + sys.executable + "\n" + FAKE_ADB_BODY, encoding="utf-8")
        os.chmod(path, 0o755)

    def _write_fake_aapt(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        body = FAKE_AAPT_BODY.format(python=sys.executable)
        path.write_text("#!" + sys.executable + "\n" + body, encoding="utf-8")
        os.chmod(path, 0o755)

    def write_state(self, **kwargs):
        state = {
            "devices": ["127.0.0.1:5555"],
            "push_fail_times": 0,
            "md5_mismatch": False,
            "md5_mismatch_times": 0,
            "md5_unreadable": False,
            "install_rc": 0,
            "install_output": "Success",
            "dumpsys_version": "1.0.0",
            "launch_fail": False,
            "forward_fail": False,
            "forwards": [],
        }
        state.update(kwargs)
        (self.state_dir / "state.json").write_text(
            json.dumps(state), encoding="utf-8"
        )

    def read_state(self):
        return json.loads((self.state_dir / "state.json").read_text(encoding="utf-8"))

    def read_calls(self):
        log = self.state_dir / "calls.log"
        if not log.exists():
            return []
        return [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def run_cli(self, *args, env=None):
        run_env = (self.base_env if env is None else env).copy()
        return subprocess.run(
            [sys.executable, str(CLI_PATH), *args],
            env=run_env,
            cwd=str(self.tmp),
            capture_output=True,
            text=True,
            timeout=30,
        )

    @staticmethod
    def parse_kv(stdout):
        line = stdout.strip().splitlines()[-1]
        result = {}
        for part in line.split():
            key, _, value = part.partition("=")
            result[key] = value
        return result

    def make_apk(self, size=200, name="app.apk"):
        apk = self.tmp / name
        apk.write_bytes(b"A" * size)
        return apk

    def shell_calls(self, calls):
        return [c[1] for c in calls if c and c[0] == "shell"]


class StatusTests(EginstallTestCase):
    def test_no_adb_exit6(self):
        env = self.base_env.copy()
        env["PATH"] = str(self.emptybin)
        proc = self.run_cli("status", env=env)
        self.assertEqual(proc.returncode, 6, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "no_adb")

    def test_no_devices_exit1(self):
        self.write_state(devices=[])
        proc = self.run_cli("status")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(self.parse_kv(proc.stdout)["status"], "disconnected")

    def test_single_device_exit0(self):
        proc = self.run_cli("status")
        self.assertEqual(proc.returncode, 0)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(data["status"], "connected")
        self.assertEqual(data["serial"], "127.0.0.1:5555")

    def test_multiple_devices_serial_selection(self):
        self.write_state(devices=["127.0.0.1:5555", "127.0.0.1:5556"])
        proc = self.run_cli("status")
        self.assertEqual(proc.returncode, 1)

        proc = self.run_cli("status", "--serial", "127.0.0.1:5556")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.parse_kv(proc.stdout)["serial"], "127.0.0.1:5556")

        proc = self.run_cli("status", "--serial", "127.0.0.1:9999")
        self.assertEqual(proc.returncode, 1)

    def test_json_output(self):
        proc = self.run_cli("status", "--json")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(proc.stdout)["serial"], "127.0.0.1:5555")


class InstallTests(EginstallTestCase):
    def test_apk_missing_exit2(self):
        proc = self.run_cli("install", str(self.tmp / "nope.apk"))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "apk_read")
        self.assertEqual(self.read_calls(), [["devices"]])

    def test_single_piece_success_cleans_up(self):
        apk = self.make_apk(size=200)
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(data["status"], "installed")
        self.assertEqual(data["package"], "com.fake")
        self.assertEqual(data["version_name"], "1.0.0")
        self.assertEqual(data["chunks"], "1")
        self.assertEqual(data["cleaned"], "1")
        self.assertEqual(data["md5"], hashlib.md5(b"A" * 200).hexdigest())

        calls = self.read_calls()
        self.assertTrue(any(c[0] == "push" for c in calls))
        self.assertTrue(any("pm install -r" in s for s in self.shell_calls(calls)))
        self.assertTrue(any("dumpsys package" in s for s in self.shell_calls(calls)))
        self.assertTrue(any("rm -rf" in s for s in self.shell_calls(calls)))

    def test_chunked_merge_md5_match_installs(self):
        apk = self.make_apk(size=500)
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake", "--chunk-bytes", "100"
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(int(data["chunks"]), 5)
        calls = self.read_calls()
        pushes = [c for c in calls if c and c[0] == "push"]
        self.assertEqual(len(pushes), 5)
        self.assertTrue(any("cat " in s for s in self.shell_calls(calls)))

    def test_md5_mismatch_exit3_no_install(self):
        apk = self.make_apk(size=200)
        self.write_state(md5_mismatch=True)
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "md5_mismatch")
        calls = self.read_calls()
        self.assertFalse(any("pm install" in s for s in self.shell_calls(calls)))

    def test_md5_mismatch_repush_once_recovers(self):
        apk = self.make_apk(size=200)
        self.write_state(md5_mismatch_times=1)
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        calls = self.read_calls()
        pushes = [c for c in calls if c and c[0] == "push"]
        self.assertEqual(len(pushes), 2)  # initial push + one re-push
        self.assertEqual(
            sum(1 for s in self.shell_calls(calls) if s.startswith("pm install -r ")),
            1,
        )

    def test_push_retry_once_then_success(self):
        self.write_state(push_fail_times=1)
        apk = self.make_apk(size=200)
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        pushes = [c for c in self.read_calls() if c and c[0] == "push"]
        self.assertEqual(len(pushes), 2)  # initial + one retry

    def test_push_persistent_fail_exit3(self):
        self.write_state(push_fail_times=10)
        apk = self.make_apk(size=200)
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "push_failed")
        calls = self.read_calls()
        self.assertFalse(any("pm install" in s for s in self.shell_calls(calls)))

    def test_shrink_chunk_retry_then_success(self):
        # First whole attempt fails; half-size second whole attempt succeeds.
        self.write_state(push_fail_times=2)
        apk = self.make_apk(size=500)
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake", "--chunk-bytes", "100"
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["status"], "installed")

    def test_install_failure_signature_mismatch_exit4(self):
        self.write_state(
            install_output="Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]",
            install_rc=1,
        )
        apk = self.make_apk()
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 4, proc.stdout + proc.stderr)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(data["error"], "signature_mismatch")
        self.assertIn("卸载", data["hint"])

    def test_install_failure_downgrade_exit4(self):
        self.write_state(
            install_output="Failure [INSTALL_FAILED_VERSION_DOWNGRADE]",
            install_rc=1,
        )
        apk = self.make_apk()
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 4)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "version_downgrade")

    def test_version_name_missing_exit5(self):
        self.write_state(dumpsys_version=None)
        apk = self.make_apk()
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "version_name_missing")

    def test_aapt_fallback_package(self):
        apk = self.make_apk()
        proc = self.run_cli("install", str(apk))
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["package"], "com.fake")

    def test_launch_success(self):
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--launch", "com.fake/.MainActivity",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(
            any("am start -n" in s for s in self.shell_calls(self.read_calls()))
        )

    def test_launch_failure_warns_but_still_installed(self):
        self.write_state(launch_fail=True)
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--launch", "com.fake/.MainActivity",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(data["status"], "installed")
        self.assertEqual(data["launch"], "failed")

    def test_launch_success_reports_started(self):
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--launch", "com.fake/.MainActivity",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["launch"], "started")

    def test_md5_unreadable_exit3(self):
        self.write_state(md5_unreadable=True)
        apk = self.make_apk()
        proc = self.run_cli("install", str(apk), "--package", "com.fake")
        self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(data["error"], "md5_unreadable")
        self.assertEqual(data["stage"], "checksum")
        self.assertIn("elapsed_s", data)

    def test_chunk_progress_on_stderr(self):
        apk = self.make_apk(size=600)
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--chunk-bytes", "200",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("[eginstall] push chunk 1/3", proc.stderr)
        self.assertIn("[eginstall] chunk 3/3 ok", proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["status"], "installed")

    def test_keep_keeps_remote_dir(self):
        apk = self.make_apk()
        proc = self.run_cli("install", str(apk), "--package", "com.fake", "--keep")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = self.parse_kv(proc.stdout)
        self.assertEqual(data["cleaned"], "0")
        self.assertTrue(data["remote_dir"].startswith("/data/local/tmp/eginstall-"))
        calls = self.read_calls()
        self.assertFalse(any("rm -rf" in s for s in self.shell_calls(calls)))


class ForwardProbeTests(EginstallTestCase):
    def setUp(self):
        super().setUp()
        self.server = None
        self.port = None

    def start_server(self, status_code):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status_code)
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                pass

        self.server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_probe_401_counts_online_and_forward_removed(self):
        self.start_server(401)
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--forward", "28765:18765",
            "--probe-url", f"http://127.0.0.1:{self.port}/",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        calls = self.read_calls()
        self.assertTrue(any(c[:2] == ["forward", "tcp:28765"] for c in calls))
        self.assertTrue(
            any(c[:2] == ["forward", "--remove"] and c[2] == "tcp:28765" for c in calls)
        )

    def test_probe_failure_exit5_forward_removed(self):
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--forward", "28765:18765",
            "--probe-url", "http://127.0.0.1:1/unreachable",
        )
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "probe_failed")
        calls = self.read_calls()
        self.assertTrue(
            any(c[:2] == ["forward", "--remove"] and c[2] == "tcp:28765" for c in calls)
        )

    def test_probe_url_without_forward_directly(self):
        self.start_server(401)
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--probe-url", f"http://127.0.0.1:{self.port}/",
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        calls = self.read_calls()
        self.assertFalse(any(c[0] == "forward" for c in calls))

    def test_forward_only_created_then_removed(self):
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake", "--forward", "28765:18765"
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        calls = self.read_calls()
        self.assertTrue(
            any(c[:2] == ["forward", "--remove"] and c[2] == "tcp:28765" for c in calls)
        )

    def test_bad_forward_exit6(self):
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake", "--forward", "notaport"
        )
        self.assertEqual(proc.returncode, 6)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "bad_args")
        # validated before any device work
        self.assertFalse(any(c and c[0] == "push" for c in self.read_calls()))

    def test_forward_failure_exit5_cleans_up(self):
        self.write_state(forward_fail=True)
        apk = self.make_apk()
        proc = self.run_cli(
            "install", str(apk), "--package", "com.fake",
            "--forward", "28765:18765",
        )
        self.assertEqual(proc.returncode, 5, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["error"], "forward_failed")
        calls = self.read_calls()
        self.assertTrue(any("rm -rf" in s for s in self.shell_calls(calls)))
        self.assertFalse(
            any(c[:2] == ["forward", "--remove"] for c in calls)
        )


class CleanTests(EginstallTestCase):
    def test_clean_removes_temp_dir_and_residual_forwards(self):
        self.write_state(
            forwards=[["127.0.0.1:5555", "28765", "18765"]]
        )
        proc = self.run_cli("clean")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(self.parse_kv(proc.stdout)["status"], "cleaned")
        calls = self.read_calls()
        self.assertTrue(
            any("rm -rf /data/local/tmp/eginstall-*" in s for s in self.shell_calls(calls))
        )
        self.assertTrue(
            any(c[:2] == ["forward", "--remove"] and c[2] == "tcp:28765" for c in calls)
        )
        self.assertEqual(self.read_state()["forwards"], [])

    def test_clean_no_device_exit1(self):
        self.write_state(devices=[])
        proc = self.run_cli("clean")
        self.assertEqual(proc.returncode, 1)

    def test_clean_no_adb_exit6(self):
        env = self.base_env.copy()
        env["PATH"] = str(self.emptybin)
        proc = self.run_cli("clean", env=env)
        self.assertEqual(proc.returncode, 6)


if __name__ == "__main__":
    unittest.main()
