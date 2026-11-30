"""Offline unit tests for Plan A public deployment modules.

Never touches live network, owner secrets, or real model endpoints.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

from deploy.public_model_relay import DailyBudget, sanitize_model_payload, shanghai_day
from deploy.public_web_gateway import (
    GET_API,
    POST_API,
    STATIC,
    PublicGateway,
    is_model_start,
    validate_public_origin,
    validate_request_path,
)
from deploy.prepare_public_bundle import CROSS_PLATFORM_GUEST_PATHS, copy_plan, prepare_bundle

SHANGHAI = timezone(timedelta(hours=8))


class PublicModelRelayTests(unittest.TestCase):
    def test_daily_budget_rolls_over_at_shanghai_midnight(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 2026-11-24 23:59:50+08:00
            now = [datetime(2026, 11, 24, 23, 59, 50, tzinfo=SHANGHAI).timestamp()]
            budget = DailyBudget(Path(tmp) / 'budget.json', model_limit=2, tool_limit=3, clock=lambda: now[0])
            self.assertEqual(budget.view()['day'], '2026-11-24')
            r1 = budget.reserve('model', b'{"a":1}')
            r2 = budget.reserve('model', b'{"a":2}')
            budget.finish(r1, '200')
            budget.finish(r2, '200')
            self.assertEqual(budget.view()['model_requests_remaining'], 0)
            with self.assertRaises(OverflowError):
                budget.reserve('model', b'{"a":3}')
            # Advance 20 seconds into 2026-11-25 00:00:10+08:00 -> automatic daily reset
            now[0] += 20
            view = budget.view()
            self.assertEqual(view['day'], '2026-11-25')
            self.assertEqual(view['model_requests_remaining'], 2)
            self.assertEqual(view['tool_requests_remaining'], 3)
            self.assertEqual(shanghai_day(now[0]), '2026-11-25')

    def test_sanitize_model_payload_bounds_tokens_and_models(self):
        kind, body = sanitize_model_payload(
            '/v1/chat/completions',
            json.dumps({'model': 'deepseek-flash', 'max_tokens': 99999}).encode(),
            allowed_models={'deepseek-flash'},
            max_output_tokens=4500,
        )
        self.assertEqual(kind, 'model')
        self.assertEqual(json.loads(body)['max_tokens'], 4500)
        with self.assertRaises(ValueError):
            sanitize_model_payload(
                '/v1/chat/completions',
                json.dumps({'model': 'deepseek-reasoner', 'max_tokens': 100}).encode(),
                allowed_models={'deepseek-flash'},
                max_output_tokens=4500,
            )
        with self.assertRaises(PermissionError):
            sanitize_model_payload(
                '/v1/files',
                b'{}',
                allowed_models={'deepseek-flash'},
                max_output_tokens=4500,
            )


class PublicGatewayLogicTests(unittest.TestCase):
    def test_validate_public_origin_rules(self):
        self.assertEqual(validate_public_origin('http://47.100.253.118:8080/'), 'http://47.100.253.118:8080')
        self.assertEqual(validate_public_origin('https://Radar.Example.com'), 'https://radar.example.com')
        for bad in ('https://*.example.com', 'http://47.100.253.118:8080/api', 'ftp://47.100.253.118', 'javascript:alert(1)'):
            with self.assertRaises(ValueError, msg=bad):
                validate_public_origin(bad)

    def test_route_allowlist_and_secret_blocking(self):
        self.assertTrue(validate_request_path('GET', '/'))
        self.assertTrue(validate_request_path('GET', '/radar.js'))
        self.assertTrue(validate_request_path('GET', '/api/etf/state'))
        self.assertTrue(validate_request_path('GET', '/api/narrative-radar/_host/status'))
        self.assertTrue(validate_request_path('GET', '/api/narrative-radar/api/etf/state'))
        self.assertTrue(validate_request_path('GET', '/api/narrative-radar/api/sector-news/settings?sector_id=semiconductor'))
        self.assertTrue(validate_request_path('GET', '/api/sector-news/online/status?sector_id=semiconductor'))
        self.assertTrue(validate_request_path('POST', '/api/chat/run'))
        self.assertTrue(validate_request_path('POST', '/api/narrative-radar/api/chat/run'))
        self.assertTrue(validate_request_path('POST', '/api/narrative-radar/api/headlines/list'))
        self.assertTrue(validate_request_path('POST', '/api/etf/forecast-replay/list'))
        self.assertTrue(validate_request_path('POST', '/api/etf/forecast-operations/inspect'))
        self.assertTrue(validate_request_path('POST', '/api/news-materials/status'))
        # Blocked local-only, secret, and traversal paths
        for bad_get in (
            '/../.env', '/%2e%2e/.env', '/radar.js?x=1', '/.private-knowledge/library.sqlite',
            '/api/subscriptions/werss/qr/image', '/api/narrative-radar/api/subscriptions/werss/qr/image',
            '/api/unknown', '/radar.html',
        ):
            self.assertFalse(validate_request_path('GET', bad_get), bad_get)
        for bad_post in (
            '/api/social/collection/job', '/api/social/collection/document',
            '/api/subscriptions/werss/qr/start', '/api/tracking/public-sources/collect',
            '/api/narrative-radar/_host/restart', '/api/narrative-radar/api/social/collection/job',
            '/api/unknown', '/api/chat/run?x=1',
        ):
            self.assertFalse(validate_request_path('POST', bad_post), bad_post)
        self.assertTrue(is_model_start('/api/chat/run', {}))
        self.assertTrue(is_model_start('/api/agent/act', {'message': '生成510300今日日报'}))
        self.assertFalse(is_model_start('/api/agent/act', {'message': '记录线索：AI提升研发效率'}))
        self.assertIn('radar.js', STATIC)
        self.assertIn('/api/etf/state', GET_API)
        self.assertIn('/api/etf/forecast-replay/run', POST_API)

    def test_gateway_session_and_ip_dual_daily_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = [datetime(2026, 11, 24, 10, 0, 0, tzinfo=SHANGHAI).timestamp()]
            # Test quota state logic directly without requiring loopback TCP connect
            gw = object.__new__(PublicGateway)
            gw.state_dir = Path(tmp)
            gw.state_path = Path(tmp) / 'public-gateway-state.json'
            gw.clock = lambda: now[0]
            gw.daily_global_limit = 30
            gw.daily_visitor_limit = 5
            gw.state = {
                'schema_version': 'public-web-gateway-v1',
                'created_at': now[0],
                'day': '2026-11-24',
                'daily_task_count': 0,
                'ip_counts': {},
                'sessions': {},
                'tasks': {},
            }
            _, _, s1 = gw.create_session_locked()
            ip_hash = 'visitor-ip-hash-1'
            # Simulate visitor spending 5 tasks
            s1['task_count'] = 5
            gw.state['ip_counts'][ip_hash] = 5
            gw.state['daily_task_count'] = 5
            self.assertEqual(gw.quota_for(s1, ip_hash)['session_remaining'], 0)
            # Visitor clears cookies and gets a brand-new session s2 -> IP quota STILL blocks!
            _, _, s2 = gw.create_session_locked()
            self.assertEqual(gw.quota_for(s2, ip_hash)['session_remaining'], 0)
            self.assertEqual(gw.quota_for(s2, ip_hash)['global_remaining'], 25)
            # Next day Beijing time -> automatic reset!
            now[0] = datetime(2026, 11, 25, 0, 1, 0, tzinfo=SHANGHAI).timestamp()
            q_next = gw.quota_for(s2, ip_hash)
            self.assertEqual(q_next['day'], '2026-11-25')
            self.assertEqual(q_next['session_remaining'], 5)
            self.assertEqual(q_next['global_remaining'], 30)


class PublicBundleTests(unittest.TestCase):
    def test_copy_plan_excludes_all_local_secrets_and_private_stores(self):
        files = copy_plan(ROOT)
        self.assertIn('deploy/public_web_gateway.py', files)
        self.assertIn('deploy/public_model_relay.py', files)
        self.assertIn('deploy/setup_ubuntu.sh', files)
        self.assertIn('deploy/web/index.html', files)
        self.assertIn('deploy/web/web-theme.css', files)
        self.assertIn('deploy/web/theme-boot.js', files)
        self.assertIn('deploy/web/dsh-web-bundle.js', files)
        self.assertIn('requirements-workbench.txt', files)
        index_html = (ROOT / 'deploy/web/index.html').read_text(encoding='utf8')
        self.assertIn('color-scheme', index_html)
        self.assertIn('/theme-boot.js', index_html)
        self.assertIn('__CSRF__', index_html)
        self.assertIn('config/forecast_replay_csi300.json', files)
        for forbidden in (
            'harness/.env.local', 'config/social.local.json', 'config/weibo.local.json',
            'config/werss.local.json', 'config/x.session.local.json',
        ):
            self.assertNotIn(forbidden, files)
        self.assertFalse(any(f.startswith('.private-knowledge/') for f in files))
        self.assertFalse(any(f.startswith('.private-werss/') for f in files))
        self.assertFalse(any(f.endswith('.local.json') for f in files))

    def test_cross_platform_captured_path_handles_windows_metadata_on_posix_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'config').mkdir()
            (root / 'backend').mkdir()
            (root / '.private-social/ai-labor-daily/run-1').mkdir(parents=True)
            (root / 'config/guest-source-layout.json').write_text(
                json.dumps({'source_root': r'C:\Users\duoran\Documents\ChatGPT\叙事金融\outputs\narrative-radar'}),
                encoding='utf8',
            )
            mod_path = root / 'backend/guest_paths.py'
            mod_path.write_text(CROSS_PLATFORM_GUEST_PATHS, encoding='utf8')
            spec = importlib.util.spec_from_file_location('test_guest_paths_mod', mod_path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            resolved = module.captured_path(
                r'C:\Users\duoran\Documents\ChatGPT\叙事金融\outputs\narrative-radar\.private-social\ai-labor-daily\run-1',
                root,
            )
            self.assertEqual(resolved, (root / '.private-social/ai-labor-daily/run-1').resolve())
            with self.assertRaises(ValueError):
                module.captured_path(
                    r'C:\Users\duoran\Documents\ChatGPT\叙事金融\outputs\narrative-radar\.private-knowledge\library.sqlite',
                    root,
                )

    def test_dry_run_bundle_plan(self):
        out = ROOT / '.private-share/public-deploy-dryrun-test'
        try:
            plan = prepare_bundle(ROOT, out, execute=False)
            self.assertEqual(plan['schema_version'], 'public-linux-bundle-v1')
            self.assertFalse(plan['production_secrets_copied'])
            self.assertGreater(plan['planned_file_count'], 50)
        finally:
            if out.exists():
                import shutil
                shutil.rmtree(out)


if __name__ == '__main__':
    unittest.main()
