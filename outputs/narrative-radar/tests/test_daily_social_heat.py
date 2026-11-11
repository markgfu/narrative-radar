from copy import deepcopy
import unittest

from backend.product.social_heat import social_heat_policy, validate_social_heat_policy, assess_social_heat
from backend.product.sector_news_channels import SectorNewsChannels, LEGACY_DESCRIPTIONS, digest, pack
from tests import test_sector_news_channels as channel_tests
from tests.test_sector_news_channels import SCOPE, record, social


class HeatPolicyTests(unittest.TestCase):
    def test_native_platform_thresholds_or_boundary_and_no_combining(self):
        policy = social_heat_policy()
        for platform, thresholds in policy["platforms"].items():
            for key, threshold in thresholds.items():
                counts = {name: 0 for name in thresholds}
                counts[key] = threshold
                self.assertEqual(assess_social_heat(platform, counts, policy)["heat_status"], "passed")
                counts[key] -= 1
                self.assertEqual(assess_social_heat(platform, counts, policy)["heat_status"], "below_threshold")
        self.assertEqual(assess_social_heat("x", {"comments": 9, "likes": 99, "reposts": 19}, policy)["heat_status"], "below_threshold")
        self.assertEqual(assess_social_heat("x", {"comments": 0, "likes": 20, "reposts": 0}, policy)["heat_status"], "below_threshold")

    def test_missing_negative_boolean_and_zero_preserve_unknown(self):
        policy = social_heat_policy()
        for counters in (None, {}, {"comments": None}, {"comments": True, "likes": -3, "reposts": "10"}, {"comments": 9, "likes": 0}):
            self.assertEqual(assess_social_heat("xueqiu", counters, policy)["heat_status"], "counts_missing")
        self.assertEqual(assess_social_heat("xueqiu", {"comments": 0, "likes": 0, "reposts": 0}, policy)["heat_status"], "below_threshold")
        self.assertEqual(assess_social_heat("xueqiu", {"likes": 20}, policy)["heat_status"], "passed")

    def test_product_filter_not_paper_index_or_platform_hot_list(self):
        policy = social_heat_policy()
        self.assertFalse(policy["research_indicator"])
        self.assertFalse(policy["platform_hot_list"])
        self.assertFalse(policy["cross_platform_combined"])
        for field in ("research_indicator", "platform_hot_list"):
            altered = deepcopy(policy)
            altered[field] = 0
            with self.assertRaises(ValueError):
                validate_social_heat_policy(altered)
        with self.assertRaises(ValueError):
            assess_social_heat("xiaohongshu", {}, policy)


class DailyHeatIntegrationTests(unittest.TestCase):
    setUp = channel_tests.ChannelTests.setUp
    tearDown = channel_tests.ChannelTests.tearDown
    freeze = channel_tests.ChannelTests.freeze
    def test_new_hash_policy_and_legacy_frozen_compatibility(self):
        frozen = self.freeze(["xueqiu"])
        self.assertEqual(frozen["social_heat_policy"], self.service.plan()["social_heat_policy"])
        legacy = deepcopy(frozen)
        del legacy["social_heat_policy"]
        for row in legacy["methods"]:
            row["description"] = LEGACY_DESCRIPTIONS[row["id"]]
        legacy["sha256"] = digest({k: v for k, v in legacy.items() if k != "sha256"})
        self.assertNotEqual(legacy["sha256"], frozen["sha256"])
        self.assertEqual(SectorNewsChannels.validate(legacy), legacy)
        low = record()
        low["engagement"] = {"likes": 0, "comments": 0, "reposts": 0, "views": None}
        self.service.executor, self.service._custom_executor = lambda *args: social([low]), True
        result = self.service.collect(SCOPE, legacy, self.root / ".private-social/old")
        self.assertIsNone(result["heat_policy"])
        self.assertEqual(len(result["materials"]), 1)
        self.assertNotIn("heat_status", result["materials"][0])
        altered = deepcopy(frozen)
        altered["social_heat_policy"]["platforms"]["xueqiu"]["likes"] = 1
        altered["sha256"] = digest({k: v for k, v in altered.items() if k != "sha256"})
        with self.assertRaises(ValueError):
            SectorNewsChannels.validate(altered)

    def test_exclusions_preserve_counts_date_and_metadata_without_body(self):
        rows = []
        for identity, counters in (("pass", {"likes": 20}), ("low", {"comments": 0, "likes": 0, "reposts": 0}), ("unknown", {})):
            item = record(identity=identity)
            item["engagement"] = counters
            rows.append(item)
        rows.append(record(identity="date-unknown", published=None))
        self.service.executor, self.service._custom_executor = lambda *args: social(rows), True
        result = self.service.collect(SCOPE, self.freeze(["xueqiu"]), self.root / ".private-social/heat")
        self.assertEqual(len(result["materials"]), 1)
        self.assertEqual(result["materials"][0]["heat_status"], "passed")
        self.assertEqual(result["materials"][0]["heat_captured_at"], SCOPE["scope_as_of"])
        self.assertEqual(result["methods"][0]["heat_counts"], {"candidate_count": 4, "selected": 1, "below_threshold": 1, "counts_missing": 1, "publication_not_in_day": 1})
        self.assertEqual([row["reason"] for row in result["heat_exclusions"]], ["below_heat_threshold", "heat_counts_missing", "publication_not_in_day"])
        self.assertEqual(result["heat_exclusions"][0]["engagement"]["likes"], 0)
        self.assertIsNone(result["heat_exclusions"][1]["engagement"]["likes"])
        self.assertTrue(all("body" not in row for row in result["heat_exclusions"]))
        self.assertNotIn("do-not-expose", pack(result))
        self.assertFalse(result["research_denominator_eligible"])

    def test_public_result_rechecks_heat_and_date_instead_of_trusting_labels(self):
        self.service.executor, self.service._custom_executor = lambda *args: social([record()]), True
        result = self.service.collect(SCOPE, self.freeze(["xueqiu"]), self.root / ".private-social/check")
        for key, value in (("engagement", {"comments": 0, "likes": 0, "reposts": 0, "views": 999999}), ("publication_status", "publication_pending"), ("heat_status", "counts_missing")):
            changed = deepcopy(result)
            changed["materials"][0][key] = value
            with self.assertRaises(ValueError):
                SectorNewsChannels.public_result(changed)
        changed = deepcopy(result)
        changed["heat_policy"]["platforms"]["xueqiu"]["likes"] = 0
        with self.assertRaises(ValueError):
            SectorNewsChannels.public_result(changed)

