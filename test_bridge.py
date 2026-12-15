import json
import tempfile
from pathlib import Path
import subprocess
import unittest
from unittest.mock import Mock, patch
import rex_bark as bridge


def event(name="desktop_notification", block="a", **data):
    return json.dumps(dict(type="session_event", payload=dict(event=dict(
        type="block_event", payload=dict(name=name, block_id=block,
        creator_name="com.superlogical.terminal", payload=data)))))


class Bridge(unittest.TestCase):
    def test_filter(self):
        for line in ["{", "null", event("child_exited"), event("bell"), event(title=[]),
                     event(title="a").replace("terminal", "other")]:
            self.assertIsNone(bridge.parse(line))
        self.assertEqual(bridge.parse(event("bell"), True)[3:5], ("Rex", "Terminal bell"))

    def test_duplicate(self):
        send = Mock()
        line = event(body="완료")
        bridge.forward([line, line, event(block="b", body="완료")], send, False)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(send.call_args.args[0][2], "done")

    @patch("urllib.request.build_opener")
    def test_post(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.read.return_value = b'{"code":200}'
        bridge.push("https://example.org", "dummy", title="a", body="b")
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://example.org/push")
        self.assertEqual(json.loads(req.data)["device_key"], "dummy")
        response.read.return_value = b'{"code":400}'
        with self.assertRaises(ValueError):
            bridge.push("https://example.org", "dummy", title="a", body="b")

    @patch("rex_bark.read_key")
    def test_invalid_origin(self, read):
        for server in ["http://host", "https://h?", "https://h#", "https://user@host"]:
            with patch("sys.argv", ["bridge", "test", server]), patch("sys.stderr"):
                with self.assertRaises(SystemExit):
                    bridge.main()
        read.assert_not_called()

    def test_redirect(self):
        self.assertIsNone(bridge.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other"))

    def test_agent_status(self):
        for state, expected in (("blocked", "question"), ("error", "stop"), ("done", "done")):
            item = bridge.parse(event("program_status_changed", record=dict(
                state=state, effective_app="claude", msg="테스트")))
            result = bridge.render(item, None, bridge.DEFAULTS)
            self.assertIn("Claude Code", result["title"])
            self.assertIn("테스트", result["body"])
            self.assertEqual(result["sound"], bridge.SOUNDS[expected])
        for state in ("working", "idle", "unknown"):
            self.assertIsNone(bridge.parse(event("program_status_changed", record=dict(state=state))))

    def test_desktop(self):
        for text, expected in (("Questions", "question"), ("입력 필요", "question"),
                               ("Stop", "stop"), ("Completed", "done"), ("Info", "notification")):
            self.assertEqual(bridge.parse(event(title=text))[2], expected)

    @patch("rex_bark.lookup")
    def test_context(self, lookup):
        block = dict(block_id="block:one", label="API")
        lookup.side_effect = [dict(label="Work", windows=[dict(layers=[dict(blocks=[block])])]),
                              dict(foreground=dict(name="codex"))]
        settings = dict(bridge.DEFAULTS, url="demo://go/{session}?b={pane}")
        item = ("session:abc", "block:one", "done", "OK", "42", "")
        payload = bridge.render(item, "rex", settings)
        self.assertEqual(payload["url"], "demo://go/session%3Aabc?b=block%3Aone")
        self.assertEqual(payload["title"], "Codex · 완료 · OK")
        self.assertIn("Work · API", payload["subtitle"])
        self.assertEqual(payload["body"], "42")
        self.assertNotIn("Work", payload["icon"])
        self.assertEqual(payload["group"], "Rex · Work")

    def test_backpressure(self):
        send = Mock(side_effect=[bridge.queue.Full(), None])
        with self.assertLogs():
            bridge.forward([event(body="abc")]*2, send, False)
        self.assertEqual(send.call_count, 2)

    @patch("rex_bark.time.sleep")
    @patch("rex_bark.push")
    def test_retry(self, push, sleep):
        push.side_effect = [ConnectionRefusedError(), None]
        bridge.deliver("https://example.org", "dummy", {})
        self.assertEqual(push.call_count, 2)
        sleep.assert_called_once_with(1)

    @patch("rex_bark.threading.Thread")
    @patch("rex_bark.subprocess.Popen", side_effect=FileNotFoundError)
    @patch("rex_bark.time.sleep", side_effect=[None]*7+[KeyboardInterrupt])
    def test_backoff(self, sleep, popen, thread):
        with self.assertLogs(), self.assertRaises(KeyboardInterrupt):
            bridge.run("rex", "unused", "dummy", bridge.DEFAULTS)
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [1, 2, 4, 8, 16, 32, 60, 60])

    def test_limit(self):
        recent = {}
        bridge.forward((event(body=str(i)) for i in range(500)), lambda x: None, False, recent)
        self.assertLessEqual(len(recent), 256)

    @patch("rex_bark.read_key", return_value="private-test-value")
    @patch("rex_bark.subprocess.run")
    def test_lifecycle(self, run, key):
        run.side_effect = lambda cmd, **kw: subprocess.CompletedProcess(cmd, int(cmd[1]=="print"))
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / "app"
            agent = Path(d) / "agent.plist"
            with patch.multiple(bridge, HOME=home, CONFIG=home/"settings.json", AGENT=agent):
                args = ["bridge", "install", "https://example.org", "--reuse-key", "--rex",
                        "/bin/echo", "--sound", "done=glass", "--url", "rex://"]
                with patch("sys.argv", args):
                    bridge.main()
                    bridge.main()
                data = bridge.plistlib.loads(agent.read_bytes())
                self.assertTrue(data["KeepAlive"])
                self.assertNotIn(b"private-test-value", agent.read_bytes())
                self.assertEqual(json.loads(bridge.CONFIG.read_text())["sounds"]["done"], "glass")
                with patch("sys.argv", ["bridge", "uninstall"]):
                    bridge.main()
                self.assertFalse(home.exists())
                self.assertFalse(agent.exists())
                self.assertIn("delete-generic-password", run.call_args.args[0])

    @patch("rex_bark.read_key", return_value="dummy")
    @patch("rex_bark.push")
    @patch.dict("os.environ", {"REX_BLOCK": ""})
    @patch("builtins.print")
    def test_tap_preview(self, output, push, key):
        with tempfile.TemporaryDirectory() as d:
            config = Path(d) / "settings.json"
            old = '{"url":"shortcuts://run-shortcut?name=Open%20Rex"}'
            config.write_text(old)
            with patch.multiple(bridge, CONFIG=config, AGENT=Path(d)/"agent"):
                for flags, expected in [
                    (["--tap", "store"], "https://apps.apple.com/app/id6813649254"),
                    (["--tap", "none"], None),
                    (["--url", "demo://custom"], "demo://custom"),
                ]:
                    with patch("sys.argv", ["bridge", "test", "https://example.org"] + flags):
                        bridge.main()
                    self.assertEqual(push.call_args.kwargs.get("url"), expected)
                    if expected is None:
                        self.assertNotIn("url", push.call_args.kwargs)
                self.assertEqual(config.read_text(), old)

    def test_conflicting_tap(self):
        with patch("sys.argv", ["bridge", "test", "https://example.org", "--tap",
                                "store", "--url", "demo://open"]), patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                bridge.main()

    @patch("rex_bark.read_key", return_value="dummy")
    @patch("rex_bark.subprocess.run")
    def test_tap_upgrade(self, run, key):
        run.side_effect = lambda cmd, **kw: subprocess.CompletedProcess(cmd, int(cmd[1]=="print"))
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            config = home / "settings.json"
            config.write_text('{"url":"shortcuts://run-shortcut?name=Open%20Rex","sounds":{"done":"glass"}}')
            with patch.multiple(bridge, HOME=home, CONFIG=config, AGENT=home/"agent.plist"):
                args = ["bridge", "install", "https://example.org", "--reuse-key", "--rex", "/bin/echo"]
                for flags in (["--tap", "store"], []):
                    with patch("sys.argv", args + flags):
                        bridge.main()
                    saved = json.loads(config.read_text())
                    self.assertEqual(saved["url"], bridge.STORE_URL)
                    self.assertEqual(saved["sounds"]["done"], "glass")

    def test_service_completion(self):
        for app, name in (("claude", "Claude Code"), ("codex", "Codex"),
                          ("agy", "agy"), ("oh-my-pi", "OMP")):
            for msg in ("", "테스트 16개 통과"):
                item = bridge.parse(event("program_status_changed", record=dict(
                    app=app, title="로그인 수정", state="done", msg=msg)))
                push = bridge.render(item, None, bridge.DEFAULTS)
                self.assertEqual(push["title"], name + " · 완료 · 로그인 수정")
                self.assertEqual(push["body"], msg or bridge.COMPLETIONS[name])
                self.assertEqual(push["sound"], "chime")

    @patch("rex_bark.lookup")
    def test_terminal_title(self, lookup):
        lookup.side_effect = [dict(label="Work", windows=[]), dict(title="알림 개선")]
        item = ("session:abc", "block:def", "done", "done", "", "codex")
        payload = bridge.render(item, "rex", bridge.DEFAULTS)
        self.assertEqual(payload["title"], "Codex · 완료 · 알림 개선")
        self.assertIn("Work", payload["subtitle"])
        self.assertIn("Codex", payload["body"])

    @patch("rex_bark.lookup", side_effect=TimeoutError)
    def test_closed_pane(self, lookup):
        item = ("session:abc123", "block:def456", "done", "", "배포 성공", "agy")
        payload = bridge.render(item, "rex", bridge.DEFAULTS)
        self.assertEqual(payload["title"], "agy · 완료 · abc123")
        self.assertEqual(payload["body"], "배포 성공")

    def test_desktop_result(self):
        item = bridge.parse(event(title="Claude Code: 테스트 완료", body="20 passed, 0 failed"))
        result = bridge.render(item, None, bridge.DEFAULTS)
        self.assertEqual(result["title"], "Claude Code · 완료 · 테스트 완료")
        self.assertEqual(result["body"], "20 passed, 0 failed")
        self.assertEqual(bridge.classify("Completed with no errors"), "done")

    def test_clean(self):
        self.assertEqual(bridge.clean("\033[31mHello\033[0m\nworld", 20), "Hello world")
        self.assertEqual(bridge.clean("테스트 완료", 4), "테스트…")
