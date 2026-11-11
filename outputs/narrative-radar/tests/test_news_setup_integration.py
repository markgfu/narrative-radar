"""Real settings/Agent/gateway contracts with local fixtures, no paid calls."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from backend.product.agent_actions import AgentActions
from backend.product.sector_news_settings import SectorNewsSettings
from backend.product.etf_news_profiles import frozen_news_profile
from tests import test_guest_share
from tests.test_sector_news_settings import Profiles


class WatchedProfiles(Profiles):
    def listing(self):
        return {"items": [self.get("semiconductor")]}

    def start(self, *_):
        raise AssertionError("No metadata source request in a local preflight")


class LocalNews:
    def __init__(self, settings, profiles):
        self.settings, self.profiles, self.starts = settings, profiles, []

    def configuration(self):
        return {"configured": True, "missing": []}

    def start(self, sector_id, request_id, settings_hash=None):
        profile = self.profiles.get(sector_id)
        frozen = frozen_news_profile(profile)
        scope = {"sector_id": sector_id, "day": "2026-10-19", "etf_tickers": frozen["etf_tickers"],
            "theme_terms": frozen["theme_terms"], "news_profile": frozen, "query_seeds": []}
        applied = self.settings.apply(scope, expected_hash=settings_hash)
        self.starts.append({"sector_id": sector_id, "request_id": request_id, "settings_hash": settings_hash, "scope": applied})
        return {"job_id": "news-job-" + "a" * 32, "status": "queued", "message": "Local fixture queued"}


class SetupFixture:
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.profiles = WatchedProfiles()
        self.settings = SectorNewsSettings(self.root, self.profiles)
        self.news = LocalNews(self.settings, self.profiles)
        self.agent = AgentActions(self.root / "agent.sqlite", None, None, news=self.news, news_profiles=self.profiles)
        self.args = {"request_id": "integration-news-request-001", "message": "生成159995今日日报", "context": {}}

    def tearDown(self):
        self.tmp.cleanup()

    def configure(self):
        view = self.settings.view("semiconductor")
        return self.settings.save({"sector_id": "semiconductor", "expected_revision": view["revision"],
            "profile_hash": view["profile_hash"], "source_list_id": view["source_list_id"],
            "source_list_revision": view["source_list_revision"], "queries": view["queries"]})


class AgentSetupIntegrationTests(SetupFixture, unittest.TestCase):
    def test_unconfigured_agent_records_open_setup_and_never_starts(self):
        first = self.agent.act(**self.args)
        self.assertTrue(first["handled"])
        self.assertEqual(first["status"], "needs_input")
        self.assertEqual(first["open_news_setup"]["sector_id"], "semiconductor")
        self.assertFalse(first["model_started"])
        self.assertEqual(first, self.agent.act(**self.args))
        self.assertEqual(self.news.starts, [])

    def test_configured_agent_passes_current_hash_and_replays_one_submission(self):
        view = self.configure()
        self.assertTrue(self.agent.news_preflight(**self.args)["will_start_model"])
        first = self.agent.act(**self.args)
        self.assertEqual(first["status"], "queued")
        self.assertEqual(first, self.agent.act(**self.args))
        self.assertEqual(len(self.news.starts), 1)
        self.assertEqual(self.news.starts[0]["settings_hash"], view["settings_hash"])
        self.assertIn("collection_settings", self.news.starts[0]["scope"])

    def test_preflight_readiness_race_is_closed_by_no_model_action(self):
        missing = self.settings.view("semiconductor")
        ready = self.configure()
        with patch.object(self.settings, "view", side_effect=[missing, ready]):
            answer = self.agent.news_preflight(**self.args)
        self.assertFalse(answer["will_start_model"])
        self.assertFalse(answer["result"]["model_started"])
        self.assertIn("open_news_setup", answer["result"])
        self.assertEqual(self.news.starts, [])

    def test_unpaid_receipt_replays_without_becoming_chargeable_after_setup(self):
        first = self.agent.news_preflight(**self.args)
        self.assertFalse(first["will_start_model"])
        self.configure()
        replay = self.agent.news_preflight(**self.args)
        self.assertFalse(replay["will_start_model"])
        self.assertEqual(replay["result"], first["result"])
        self.assertEqual(self.news.starts, [])
        changed = {**self.args, "message": "生成510300今日日报"}
        with self.assertRaises(ValueError):
            self.agent.news_preflight(**changed)

    def test_invalid_request_identity_cannot_receive_paid_preflight(self):
        self.configure()
        for request_id in ("short", "invalid\nrequest-identity", None):
            with self.subTest(request_id=request_id), self.assertRaises(ValueError):
                self.agent.news_preflight(**{**self.args, "request_id": request_id})
        self.assertEqual(self.news.starts, [])


class GuestNewsSetupIntegrationTests(SetupFixture, unittest.TestCase):
    # Compose the existing HTTP harness rather than inheriting all gateway tests.
    def setUp(self):
        super().setUp()
        self.guest = test_guest_share.GuestTests()
        self.guest.setUp()
        self.forwarded = []

        def upstream(path, body=None, **_):
            self.forwarded.append((path, body))
            values = json.loads(body) if body else None
            try:
                if path == "/api/agent/news-preflight":
                    value = self.agent.news_preflight(**values)
                elif path == "/api/agent/act":
                    value = self.agent.act(**values)
                elif path.startswith("/api/sector-news/settings?"):
                    sector = parse_qs(urlsplit(path).query)["sector_id"][0]
                    value = {"settings": self.settings.view(sector)}
                elif path == "/api/sector-news/online/start":
                    value = {"job": self.news.start(**values)}
                else:
                    raise AssertionError("Unexpected upstream route: " + path)
                return 200, "application/json; charset=utf-8", json.dumps(value).encode()
            except ValueError as exc:
                return 400, "application/json; charset=utf-8", json.dumps({"error": str(exc)}).encode()

        self.guest.server.fetch_upstream = upstream
        self.assertEqual(self.guest.login()[0], 303)

    def tearDown(self):
        self.guest.tearDown()
        super().tearDown()

    def test_guest_setup_and_replay_after_confirmation_never_spend_quota(self):
        first = self.guest.post("/api/agent/act", self.args)
        self.assertEqual(first[0], 200)
        self.assertEqual(json.loads(first[2])["open_news_setup"]["sector_id"], "semiconductor")
        self.assertEqual(self.guest.server.state["task_count"], 0)
        self.configure()
        replay = self.guest.post("/api/agent/act", self.args)
        self.assertEqual(json.loads(replay[2]), json.loads(first[2]))
        self.assertEqual(self.guest.server.state["task_count"], 0)
        self.assertEqual(self.guest.server.state["tasks"], {})
        self.assertEqual(self.news.starts, [])

    def test_guest_configured_agent_is_charged_once_and_uses_frozen_hash(self):
        view = self.configure()
        first = self.guest.post("/api/agent/act", self.args)
        replay = self.guest.post("/api/agent/act", self.args)
        self.assertEqual(first[0], 200)
        self.assertEqual(json.loads(replay[2]), json.loads(first[2]))
        self.assertEqual(self.guest.server.state["task_count"], 1)
        self.assertEqual(len(self.news.starts), 1)
        self.assertEqual(self.news.starts[0]["settings_hash"], view["settings_hash"])
        self.assertEqual([path for path, _ in self.forwarded], ["/api/agent/news-preflight", "/api/agent/act"])

    def test_direct_news_missing_or_stale_setup_is_free_valid_start_charged_once(self):
        value = {"sector_id": "semiconductor", "request_id": "direct-news-request-001", "settings_hash": "stale"}
        missing = self.guest.post("/api/sector-news/online/start", value)
        self.assertEqual(missing[0], 409)
        self.assertEqual(json.loads(missing[2])["code"], "news_setup_required")
        view = self.configure()
        stale = self.guest.post("/api/sector-news/online/start", value)
        self.assertEqual(stale[0], 409)
        self.assertEqual(json.loads(stale[2])["code"], "news_setup_changed")
        self.assertEqual(self.guest.server.state["task_count"], 0)
        self.assertEqual(self.news.starts, [])
        value["settings_hash"] = view["settings_hash"]
        first = self.guest.post("/api/sector-news/online/start", value)
        self.assertEqual(first[0], 200)
        saved = self.settings.view("semiconductor")["source_lists"][0]
        sources = deepcopy(saved["sources"])
        sources[0]["enabled"] = False
        self.settings.save_source_list({**saved, "sources": sources, "expected_revision": saved["revision"]})
        replay = self.guest.post("/api/sector-news/online/start", value)
        self.assertEqual(json.loads(replay[2]), json.loads(first[2]))
        self.assertEqual(self.guest.server.state["task_count"], 1)
        self.assertEqual(len(self.news.starts), 1)


if __name__ == "__main__":
    unittest.main()
