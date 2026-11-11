import json
import os
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.adapters.social_session_health import xueqiu_session_health


class SocialSessionHealthTests(unittest.TestCase):
    def test_same_session_stops_preserved_and_new_credential_unverified(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            root = Path(tmp)
            config = root / "config/social.local.json"
            config.parent.mkdir()
            config.write_text(json.dumps({"xueqiu": {"cookie": "private-session-a"}}))
            path = root / ".private-social/daily-collection/source-stops.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"xueqiu": {"fingerprint": sha256(b"private-session-a").hexdigest(),
                                                   "requires_user_refresh": True,
                                                   "status": "redirect_not_followed", "recorded_at": "old"}}))
            original = path.read_bytes()
            result = xueqiu_session_health(root)
            self.assertEqual(result["state"], "requires_normal_login_refresh")
            self.assertNotIn("private-session-a", json.dumps(result))
            self.assertNotIn(sha256(b"private-session-a").hexdigest(), json.dumps(result))
            with patch.dict(os.environ, {"XUEQIU_COOKIE": "private-session-b"}):
                result = xueqiu_session_health(root)
                self.assertEqual(result["state"], "configured_not_live_verified")
                self.assertTrue(result["credential_environment_override"])
                self.assertFalse(result["login_verified"])
            self.assertEqual(path.read_bytes(), original)

    def test_unreadable_stop_is_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XUEQIU_COOKIE": "private"}, clear=True):
            root = Path(tmp)
            path = root / ".private-social/daily-collection/source-stops.json"
            path.parent.mkdir(parents=True)
            path.write_text("[")
            self.assertEqual(xueqiu_session_health(root)["state"], "stop_state_unreadable")

    def test_missing_is_not_live_login(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {}, clear=True):
            result = xueqiu_session_health(tmp)
            self.assertEqual(result["state"], "missing_login_config")
            self.assertFalse(result["network_checked"])


if __name__ == "__main__":
    unittest.main()
