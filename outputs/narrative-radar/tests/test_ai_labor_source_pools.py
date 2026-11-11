"""The workbench exposes the frozen replay without changing formal tracking."""

from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from backend.product.ai_labor_baseline import AILaborBaseline, FROZEN_DEFINITION, WATCH_ID
from backend.product.ai_labor_source_pools import source_pool_view
from tests import test_comparison_dispatch, test_study_gateway


ROUTE = "/api/tracking/ai-labor/history/source-pools"
ROOT = Path(__file__).resolve().parents[1]
WATCH = {**FROZEN_DEFINITION, "id": WATCH_ID, "revision": 2}


class SourcePoolTests(unittest.TestCase):
    def test_real_reviews_recalculate_by_common_publication_window(self):
        baseline = AILaborBaseline(ROOT, Mock(get_watch=Mock(return_value=WATCH)))
        result = source_pool_view(baseline, WATCH_ID)
        self.assertEqual(result["candidate"]["status"], "trial")
        self.assertEqual(len(result["reference"]["sources"]), 2)
        self.assertEqual(len(result["candidate"]["sources"]), 8)
        self.assertEqual(len(result["candidate"]["articles"]), 7)
        days, weeks, months = (result["periods"][key] for key in ("day", "week", "month"))
        self.assertEqual([len(days), len(weeks), len(months)], [7, 2, 1])
        self.assertEqual(result["whole_window"]["reference_total"], {"T": 24, "N": 36, "share": 24 / 36})
        self.assertEqual(result["whole_window"]["expanded_total"], {"T": 29, "N": 43, "share": 29 / 43})
        monday = next(day for day in days if day["start"] == "2026-11-09")
        self.assertEqual(monday["reference_close"], {"T": 4, "N": 6, "share": 4 / 6})
        self.assertEqual(monday["expanded_close"], {"T": 4, "N": 8, "share": 4 / 8})
        self.assertAlmostEqual(monday["delta_pp"], -16.6666666667)
        self.assertEqual(monday["reference_ohlc"], {"open": 1, "high": 1, "low": 4 / 6, "close": 4 / 6})
        self.assertEqual([week["days_covered"] for week in weeks], [5, 2])
        self.assertEqual([week["expanded_total"]["N"] for week in weeks], [27, 16])
        self.assertEqual(months[0]["expanded_close"]["share"], 7 / 8)
        self.assertEqual(months[0]["reference_ohlc"]["low"], 1 / 3)

    @unittest.skipUnless(
        all((test_study_gateway.SAVED / name).is_file() for name in ("documents.jsonl", "scope.json", "knowledge.sqlite")),
        "Requires the existing workbench gateway fixture",
    )
    def test_route_is_scoped_and_assets_load_through_workbench(self):
        gateway = test_comparison_dispatch.ComparisonDispatchTests()
        gateway.setUp()
        self.addCleanup(gateway.tearDown)
        get_watch = patch.object(gateway.server.narrative_tracking, "get_watch", return_value=WATCH)
        get_watch.start()
        self.addCleanup(get_watch.stop)
        self.assertEqual(gateway.post(ROUTE, {"id": WATCH_ID})["watch_id"], WATCH_ID)
        for fields, csrf, status in (
            ({"id": "unrelated"}, True, 400),
            ({"id": WATCH_ID, "promote": True}, True, 400),
            ({"id": WATCH_ID}, False, 403),
        ):
            with self.subTest(fields=fields, csrf=csrf), self.assertRaises(HTTPError) as error:
                gateway.post(ROUTE, fields, csrf)
            self.assertEqual(error.exception.code, status)
        self.assertIn(b'/ai-labor-source-pools.js', gateway.dispatch('/'))
        self.assertIn(b'openAILaborSourcePools', gateway.dispatch('/ai-labor-source-pools.js'))
