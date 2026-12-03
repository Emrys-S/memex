#!/usr/bin/env python3
"""Offline tests for nas-watchdog.py: run with `python3 pi-ops/test_nas_watchdog.py`."""
import importlib.util, os, subprocess, tempfile, unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    "wd", os.path.join(os.path.dirname(os.path.abspath(__file__)), "nas-watchdog.py"))
wd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wd)

GOOD = {"docker_root": "/volume1/@docker", "qbt_netns_ok": "1",
        "vol1_pct": "50", "mem_avail_mb": "2000", "load1": "2.0"}


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        wd.DEEP_SEEN = os.path.join(self.tmp.name, "seen")
        wd.MIRROR_DIR = os.path.join(self.tmp.name, "no-drive")
        wd.EXPECTED_FILE = os.path.join(self.tmp.name, "no-list")

    def run_checks(self, report, lan=True):
        fake = subprocess.CompletedProcess([], 0, stdout="throttled=0x0", stderr="")
        with mock.patch.object(wd, "ping", return_value=lan), \
             mock.patch.object(wd, "tcp", return_value=True), \
             mock.patch.object(wd, "ts_ping", return_value=True), \
             mock.patch.object(wd, "http_status", return_value=200), \
             mock.patch.object(wd, "deep_report", return_value=report), \
             mock.patch.object(wd.subprocess, "run", return_value=fake):
            results, _ = wd.run_checks()
        return {k: v for k, v in results.items() if v}

    def test_addresses_come_from_the_settings_file(self):
        path = os.path.join(self.tmp.name, "watchdog.env")
        with open(path, "w") as f:
            f.write("# comment\nNAS_LAN=10.0.0.2\nNAS_TS=100.64.0.2\n")
        self.assertEqual(wd.load_conf(path), {"NAS_LAN": "10.0.0.2", "NAS_TS": "100.64.0.2"})
        self.assertEqual(wd.load_conf(path + ".missing"), {})

    def test_healthy(self):
        self.assertEqual(self.run_checks((GOOD, {})), {})

    def test_nas_down(self):
        self.assertEqual(list(self.run_checks(None, lan=False)), ["nas-lan-ping"])

    def test_report_silent_until_it_has_worked(self):
        self.assertEqual(self.run_checks(None), {})
        self.run_checks((GOOD, {}))
        self.assertEqual(list(self.run_checks(None)), ["deep-report"])

    def test_wrong_docker_root_and_stale_qbittorrent(self):
        bad = dict(GOOD, docker_root="/somewhere", qbt_netns_ok="0")
        self.assertEqual(sorted(self.run_checks((bad, {}))), ["nas-docker-root", "nas-qbt-netns"])

    def test_unknown_qbittorrent_state_is_not_a_fault(self):
        report = {k: v for k, v in GOOD.items() if k != "qbt_netns_ok"}
        self.assertEqual(self.run_checks((report, {})), {})

    def test_hung_ssh_returns_none(self):
        wd.SSH_KEY = __file__
        with mock.patch.object(wd.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("ssh", 90)):
            self.assertIsNone(wd.deep_report())


if __name__ == "__main__":
    unittest.main()
