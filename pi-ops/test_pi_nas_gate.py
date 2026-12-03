#!/usr/bin/env python3
"""Offline tests for pi-nas-gate.py: a fake Telegram, and nothing is really executed."""
import contextlib, importlib.util, io, json, os, tempfile, time, unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    "gate", os.path.join(os.path.dirname(os.path.abspath(__file__)), "pi-nas-gate.py"))
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

OWNER = 111


class FakeTelegram:
    def __init__(self, tap=None, who=OWNER, nonce=None, message_id=5, fail=None):
        self.tap, self.who, self.nonce, self.message_id, self.fail = tap, who, nonce, message_id, fail
        self.calls, self.buttons, self.sent = [], [], False

    def __call__(self, token, method, http_timeout=30, **params):
        self.calls.append((method, params))
        if method == self.fail:
            raise gate.Refused(f"Telegram {method} failed")
        if method == "sendMessage":
            if "reply_markup" in params:
                self.buttons = [b["callback_data"] for r in params["reply_markup"]["inline_keyboard"] for b in r]
            return {"message_id": 5}
        if method == "getUpdates":
            if not self.tap or self.sent or params.get("timeout") == 0:
                return []
            self.sent = True
            nonce = self.nonce or self.buttons[0].split(":")[1]
            return [{"update_id": 9, "callback_query": {
                "id": "q", "data": f"{self.tap}:{nonce}", "from": {"id": self.who},
                "message": {"message_id": self.message_id}}}]
        return True


class Gate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        gate.DIR = tmp.name
        gate.WAIT_S = 0.3
        with open(gate.path("config.json"), "w") as f:
            json.dump({"token": "1:x", "owner": OWNER}, f)

    def run_cmd(self, command, tg):
        err = io.StringIO()
        with mock.patch.object(gate, "telegram", tg), \
             mock.patch.object(gate, "execute", return_value=0) as ex, \
             contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = gate.run(command)
        return code, ex.call_count, err.getvalue()

    def refused(self, command, tg):
        code, ran, err = self.run_cmd(command, tg)
        self.assertEqual((code, ran), (gate.REFUSED, 0), err)
        self.assertFalse(gate.window_open())
        return err

    def test_approve_once_runs_and_leaves_no_window(self):
        self.assertEqual(self.run_cmd("uptime", FakeTelegram("once"))[:2], (0, 1))
        self.assertFalse(gate.window_open())
        self.refused("uptime", FakeTelegram())

    def test_window_runs_later_commands_with_a_quiet_note(self):
        self.run_cmd("uptime", FakeTelegram("window"))
        tg = FakeTelegram()
        self.assertEqual(self.run_cmd("df", tg)[:2], (0, 1))
        self.assertEqual([m for m, _ in tg.calls], ["sendMessage"])
        self.assertTrue(tg.calls[0][1]["disable_notification"])

    def test_window_expires_and_can_be_closed(self):
        gate.set_until("window", time.time() - 1)
        self.refused("df", FakeTelegram())
        gate.set_until("window", time.time() + 10 * gate.WINDOW_S)   # nonsense value: not trusted
        self.assertFalse(gate.window_open())
        gate.set_until("window", time.time() + 60)
        self.run_cmd("gate-close", FakeTelegram())
        self.assertFalse(gate.window_open())

    def test_no_answer(self):
        self.assertIn("no answer", self.refused("df", FakeTelegram()))

    def test_deny_then_cooldown_sends_nothing(self):
        self.assertIn("denied", self.refused("df", FakeTelegram("deny")))
        tg = FakeTelegram("once")
        self.refused("df", tg)
        self.assertEqual(tg.calls, [])

    def test_someone_else_cannot_approve(self):
        self.refused("df", FakeTelegram("window", who=222))

    def test_old_button_cannot_approve(self):
        self.refused("df", FakeTelegram("window", nonce="0" * 16))
        self.refused("df", FakeTelegram("window", message_id=4))

    def test_telegram_failure_refuses(self):
        for method in ("sendMessage", "getUpdates", "answerCallbackQuery"):
            self.refused("df", FakeTelegram("window", fail=method))

    def test_not_set_up(self):
        os.remove(gate.path("config.json"))
        self.assertIn("not set up", self.refused("df", FakeTelegram("window")))

    def test_too_long_or_empty_is_never_asked(self):
        for command in ("x" * (gate.MAX_CHARS + 1), "   "):
            tg = FakeTelegram("window")
            self.refused(command, tg)
            self.assertEqual(tg.calls, [])

    def test_hidden_characters_are_shown(self):
        self.assertEqual(gate.visible("a‮b\rc\n"), "a\\u202eb\\u000dc\n")

    def test_pi_cannot_reach_setup(self):
        with mock.patch.object(gate.os, "geteuid", return_value=0), \
             mock.patch.object(gate, "setup") as setup, \
             mock.patch.object(gate, "run", return_value=0) as run:
            gate.main(["run", "setup"])
        setup.assert_not_called()
        run.assert_called_once_with("setup")


if __name__ == "__main__":
    unittest.main()
