import json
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
            self.assertIsNone(bridge.notification(line))
        self.assertEqual(bridge.notification(event("bell"), True), ("Rex", "Terminal bell"))

    def test_duplicate(self):
        send = Mock()
        line = event(body="완료")
        bridge.forward([line, line, event(block="b", body="완료")], send, False)
        self.assertEqual(send.call_count, 2)
        send.assert_called_with("Rex", "완료")

    def test_failure(self):
        send = Mock(side_effect=[TimeoutError(), None])
        bridge.forward([event(title="a")]*2, send, False)
        self.assertEqual(send.call_count, 2)

    @patch("urllib.request.build_opener")
    def test_post(self, opener):
        response = opener.return_value.open.return_value.__enter__.return_value
        response.read.return_value = b'{"code":200}'
        bridge.push("https://example.org", "dummy", "a", "b")
        req = opener.return_value.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://example.org/push")
        self.assertEqual(json.loads(req.data)["device_key"], "dummy")
        response.read.return_value = b'{"code":400}'
        with self.assertRaises(ValueError):
            bridge.push("https://example.org", "dummy", "a", "b")

    def test_disconnected(self):
        send = Mock(side_effect=[bridge.http.client.IncompleteRead(b""), None])
        bridge.forward([event(title="first"), event(title="next")], send, False)
        send.assert_called_with("next", "Rex")

    @patch("rex_bark.read_key")
    def test_invalid_origin(self, read):
        for server in ["http://host", "https://h?", "https://h#", "https://user@host"]:
            with patch("sys.argv", ["bridge", "test", server]), patch("sys.stderr"):
                with self.assertRaises(SystemExit):
                    bridge.main()
        read.assert_not_called()

    def test_redirect(self):
        self.assertIsNone(bridge.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other"))
