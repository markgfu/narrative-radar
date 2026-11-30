import json
import importlib.util
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from backend.adapters.etf_authoritative import (
    ARTICLE_REDIRECT_POLICY, ETFAuthoritative, normalize_keywords, observed_article_url,
    observed_article_redirect, parse_news_body,
    publisher_identity, report_time, safe_public_url,
)


def news_bytes(rows):
    return ("narrativeCallback(" + json.dumps({"result": {"cmsArticleWebOld": rows}}, ensure_ascii=False) + ");").encode()


def news_row(number=1, label="中国证券报", host="finance.eastmoney.com"):
    code = "20261014" + str(number).zfill(10)
    return {"code": code, "mediaName": label, "title": "半导体产业观察", "date": "2026-10-14 14:30:15",
            "content": "正文摘要", "url": "http://" + host + "/a/" + code + ".html"}


def article_bytes(time="2026年10月14日 14:30", label="中国证券报"):
    return ('<div class="item">' + time + '</div><div class="item">来源： ' + label + '</div>'
            '<div id="ContentBody"><p>需求改善可能带动半导体投资。</p></div>').encode()


def report_bytes(rows=None):
    if rows is None:
        rows = [{"infoCode": "AP202610141234567890", "title": "半导体产业周报", "industryName": "半导体", "industryCode": "1036",
                 "orgSName": "某证券", "publishDate": "2026-10-14 00:00:00"}]
    return json.dumps({"data": rows, "TotalPage": 1}, ensure_ascii=False).encode()


@unittest.skipUnless(importlib.util.find_spec("bs4"), "Optional HTML parser available in .venv-data")
class ETFAuthoritativeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.calls = []
        self.news = [news_row()]
        self.reports = report_bytes()
        self.fail_news = None

        def transport(url, operation):
            self.calls.append((url, operation))
            if operation == "news_search":
                return self.fail_news or news_bytes(self.news)
            if operation == "authority_news_body":
                return article_bytes()
            return self.reports

        self.client = ETFAuthoritative(self.root, clock=lambda: "2026-10-14T15:00:03+08:00", transport=transport)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_construction_fetch_and_exact_same_input_cache_without_fetch(self):
        self.assertEqual(self.calls, [])
        first = self.client.collect(["半导体"])
        count = len(self.calls)
        second = self.client.collect(["半导体"])
        self.assertFalse(first["cache_reused"])
        self.assertTrue(second["cache_reused"])
        self.assertEqual(len(self.calls), count)
        self.assertEqual(second["records"], first["records"])

    def test_body_time_label_and_raw_hash_are_retained_without_fulltext_certification(self):
        result = self.client.collect(["半导体"])
        item = result["records"][0]
        self.assertEqual(item["body"], "需求改善可能带动半导体投资。")
        self.assertEqual(item["published_at"], "2026-10-14T14:30:15+08:00")
        self.assertEqual(item["raw_sha256"], sha256(article_bytes()).hexdigest())
        self.assertEqual(item["body_hash"], sha256(item["body"].encode()).hexdigest())
        self.assertTrue(item["reported_publisher_consistent"])
        self.assertFalse(item["publisher_verified"])
        self.assertIsNone(item["original_publisher"])
        for key in ("body_complete", "quote_eligible", "metric_eligible"):
            self.assertFalse(item[key])
        self.assertIsNone(item["heat"])
        self.assertEqual(result["model_calls"], 0)

    def test_page_time_conflict_or_missing_never_precise_publication(self):
        for raw in (article_bytes("2026年10月14日 14:31"), b'<div id="ContentBody">article</div>'):
            parsed = parse_news_body(raw, "2026-10-14T14:30:15+08:00", "中国证券报")
            self.assertIsNone(parsed["published_at"])
            self.assertEqual(parsed["published_at_reported"], "2026-10-14T14:30:15+08:00")

    def test_forecast_target_day_preserves_body_budget_for_that_beijing_date(self):
        self.news = [{**news_row(1),"date":"2026-10-13 23:59:59"}, news_row(2)]
        result = self.client.collect(["半导体"],target_day="2026-10-14")
        bodies = [url for url,operation in self.calls if operation=="authority_news_body"]
        self.assertEqual(len(bodies),1)
        self.assertIn(news_row(2)["code"],bodies[0])
        self.assertEqual([item["published_at"] for item in result["records"] if item["body"]],["2026-10-14T14:30:15+08:00"])

    def test_mismatch_publisher_label_retained_as_conflict(self):
        parsed = parse_news_body(article_bytes(label="其他来源"), "2026-10-14T14:30:15+08:00", "中国证券报")
        self.assertFalse(parsed["reported_publisher_consistent"])
        self.assertEqual(parsed["page_publisher_reported"], "其他来源")

    def test_stock_host_real_link_supported_without_ID_url_reconstruction(self):
        item = news_row(host="stock.eastmoney.com")
        self.assertEqual(observed_article_url(item["url"], item["code"]), item["url"].replace("http:", "https:"))
        for link in (None, "https://finance.eastmoney.com.evil/a/" + item["code"] + ".html", item["url"] + "?x=1",
                     item["url"].replace(item["code"], "202610141234567891")):
            self.assertIsNone(observed_article_url(link, item["code"]))

    def test_refusal_caches_and_stops_further_news_search_no_retry(self):
        self.fail_news = (403, b"denied")
        first = self.client.collect(["半导体", "芯片"])
        self.assertEqual(sum(op == "news_search" for _, op in self.calls), 1)
        self.assertEqual(first["sources"][0]["status"], "access_denied")
        self.assertEqual(first["sources"][1]["status"], "skipped_after_same_source_failure")
        count = len(self.calls)
        self.client.collect(["半导体", "芯片"])
        self.assertEqual(len(self.calls), count)

    def test_invalid_schema_is_failure_not_platform_empty(self):
        self.fail_news = (200, b'{"result":{}}')
        result = self.client.collect(["半导体"])
        self.assertEqual(result["sources"][0]["status"], "invalid_search_schema")

    def test_corrupt_result_or_raw_stops_without_recollection(self):
        result = self.client.collect(["半导体"])
        directory = Path(result["private_result_path"]).parent
        (directory / "raw" / "001.raw").write_bytes(b"changed")
        count = len(self.calls)
        with self.assertRaisesRegex(ValueError, "provenance"):
            self.client.collect(["半导体"])
        self.assertEqual(len(self.calls), count)

    def test_keyword_and_profile_limits_reject_before_network(self):
        for words in ([], ["a"] * 4, [""], ["x" * 41], "半导体", ["a\nb"]):
            with self.assertRaises(ValueError):
                self.client.collect(words)
        with self.assertRaises(ValueError):
            self.client.collect(["半导体"], {"oversized": "x" * 100_001})
        self.assertEqual(self.calls, [])
        self.assertEqual(normalize_keywords([" 半导体 ", "半导体"]), ["半导体"])

    def test_keyword_search_page_and_body_limits_and_dedup(self):
        self.news = [news_row(number=n) for n in range(1, 11)]
        result = self.client.collect(["半导体", "芯片", "159995"])
        self.assertEqual(sum(op == "news_search" for _, op in self.calls), 6)
        self.assertEqual(sum(op == "authority_news_body" for _, op in self.calls), 8)
        self.assertEqual(len([r for r in result["records"] if r["platform"] == "news"]), 10)
        for url, op in self.calls:
            if op == "news_search":
                params = json.loads(parse_qs(urlsplit(url).query)["param"][0])["param"]["cmsArticleWebOld"]
                self.assertEqual(params["pageSize"], 10)
                self.assertLessEqual(params["pageIndex"], 2)

    def test_non_authority_candidates_do_not_download_bodies(self):
        self.news = [news_row(label="营销转载")]
        result = self.client.collect(["半导体"])
        self.assertFalse(any(op == "authority_news_body" for _, op in self.calls))
        self.assertFalse(any(r["platform"] == "news" for r in result["records"]))
        self.assertEqual(result["sources"][0]["filtered_nonselected_publisher_count"], 1)

    def test_reports_separate_metadata_category_not_official_or_complete_PDF(self):
        result = self.client.collect(["半导体"])
        report = next(r for r in result["records"] if r["platform"] == "research_report")
        self.assertEqual(report["source_kind"], "securities_research_report_index_metadata")
        self.assertIsNone(report["published_at"])
        self.assertEqual(report["published_date"], "2026-10-14")
        self.assertEqual(report["body"], "")
        self.assertFalse(report["pdf_url_verified"])
        self.assertFalse(report["publisher_verified"])
        self.assertFalse(any("pdf.dfcfw.com" in url for url, _ in self.calls))

    def test_report_cap_and_no_match_has_bounded_scope(self):
        items = [dict(infoCode="AP20261014" + str(n).zfill(10), title="半导体周报", orgSName="其他机构", publishDate="2026-10-14") for n in range(8)]
        self.reports = report_bytes(items)
        result = self.client.collect(["半导体"])
        reports = [r for r in result["records"] if r["platform"] == "research_report"]
        self.assertEqual(len(reports), 5)
        self.assertTrue(all(r["source_kind"] == "research_report_index_metadata" for r in reports))
        self.assertEqual(report_time("2026-10-14 15:01:02"), ("2026-10-14T15:01:02+08:00", "2026-10-14"))
        self.assertEqual(report_time("2026-99-14"), (None, None))
        self.assertEqual(report_time("2026-10-14 00:00:00.000"), (None, "2026-10-14"))
        self.assertEqual(report_time("2026-10-14 15:01:02.123"), ("2026-10-14T15:01:02.123000+08:00", "2026-10-14"))

    def test_official_documents_host_strict_and_unread_pdf_explicit(self):
        good = "https://static.cninfo.com.cn/finalpage/2026-10-14/123.PDF"
        profile = {"official_documents": [{"title": "基金公告", "url": good, "source_sha256": "a" * 64},
                                          {"title": "伪造", "url": "https://www.cs.com.cn.evil/1"}]}
        result = self.client.collect(["半导体"], profile)
        docs = [r for r in result["records"] if r["platform"] == "official_document"]
        self.assertEqual(len(docs), 1)
        self.assertTrue(docs[0]["publisher_verified"])
        self.assertFalse(docs[0]["body_complete"])
        self.assertIsNone(docs[0]["raw_sha256"])
        self.assertEqual(docs[0]["profile_source_sha256"], "a" * 64)
        self.assertFalse(any(url == good for url, _ in self.calls))
        self.assertIsNone(safe_public_url("https://user:pass@www.cs.com.cn/a", official=True))
        self.assertIsNone(safe_public_url("https://www.cs.com.cn/a?token=secret", official=True))
        self.assertIsNone(publisher_identity("https://www.cs.com.cn.evil/a")["original_publisher"])

    def test_identical_body_is_marked_not_independent_propagation_evidence(self):
        self.news = [news_row(1), news_row(2)]
        result = self.client.collect(["半导体"])
        bodies = [r for r in result["records"] if r["body"]]
        self.assertEqual(result["unique_captured_body_hashes"], 1)
        self.assertIsNone(bodies[0]["content_duplicate_of"])
        self.assertEqual(bodies[1]["content_duplicate_of"], bodies[0]["id"])

    def test_unapproved_destination_rejected_before_transport(self):
        with self.assertRaises(ValueError):
            self.client._request("https://127.0.0.1/a", "news_search", self.root, [])
        self.assertEqual(self.calls, [])

    def redirect_client(self, destination, second_response=None, policy=ARTICLE_REDIRECT_POLICY, client_type=ETFAuthoritative):
        first_url = news_row(host="stock.eastmoney.com")["url"].replace("http:", "https:")
        calls = []

        def transport(url, operation):
            calls.append((url, operation))
            if operation == "news_search":
                return news_bytes([news_row(host="stock.eastmoney.com")])
            if operation == "authority_news_body":
                if url == first_url:
                    return 302, b"moved", {"Location": destination}
                return second_response if second_response is not None else article_bytes()
            return report_bytes()

        client = client_type(self.root, clock=lambda: "2026-10-14T15:00:03+08:00", transport=transport,
                             article_redirect_policy=policy)
        return client, calls, first_url

    def test_observed_redirect_allows_only_other_approved_channel_same_article_id(self):
        before = "https://stock.eastmoney.com/a/202610141234567891.html"
        after = "http://finance.eastmoney.com/a/202610141234567891.html"
        self.assertEqual(observed_article_redirect(before, after), after.replace("http:", "https:"))
        for destination in (after.replace("202610141234567891", "202610141234567892"),
                            after + "?token=untrusted", after + "#part", before,
                            after.replace("finance.eastmoney.com", "finance.eastmoney.com.evil"),
                            after.replace("finance.eastmoney.com", "user:password@finance.eastmoney.com"),
                            after.replace("finance.eastmoney.com", "finance.eastmoney.com:80"),
                            after.replace("http:", "file:"), "/a/202610141234567891.html",
                            after + "\r\nLocation: https://evil.example"):
            self.assertIsNone(observed_article_redirect(before, destination), destination)

    def test_redirect_default_still_refuses_and_opt_in_changes_cache_identity(self):
        destination = "http://finance.eastmoney.com/a/" + news_row()["code"] + ".html"
        client, calls, first_url = self.redirect_client(destination, policy=None)
        old = client.collect(["半导体"])
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 1)
        self.assertEqual(old["records"][0]["body"], "")
        self.assertNotIn("article_redirect_policy", json.loads((Path(old["private_result_path"]).parent / "spec.json").read_text("utf8")))
        client.article_redirect_policy = ARTICLE_REDIRECT_POLICY
        new = client.collect(["半导体"])
        self.assertNotEqual(new["input_sha256"], old["input_sha256"])
        self.assertEqual(new["records"][0]["url"], first_url)
        self.assertEqual(new["records"][0]["resolved_url"], destination.replace("http:", "https:"))
        self.assertEqual(new["records"][0]["body_request_sequences"], [2, 3])
        self.assertEqual(new["records"][0]["body"], "需求改善可能带动半导体投资。")
        first, second = new["requests"][1:3]
        self.assertEqual(first["redirect_location"], destination)
        self.assertEqual(first["http_status"], 302)
        self.assertEqual(first["status"], "redirect_not_followed")
        self.assertEqual(first["followed_by_sequence"], second["sequence"])
        self.assertEqual(second["redirected_from_sequence"], first["sequence"])
        for receipt in (first, second):
            raw = (Path(new["private_result_path"]).parent / receipt["private_response_file"]).read_bytes()
            self.assertEqual(sha256(raw).hexdigest(), receipt["response_sha256"])
        count = len(calls)
        self.assertTrue(client.collect(["半导体"])["cache_reused"])
        self.assertEqual(len(calls), count)

    def test_second_redirect_and_access_refusal_never_retry_or_change_host(self):
        destination = "http://finance.eastmoney.com/a/" + news_row()["code"] + ".html"
        for status in (302, 403, 429):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as folder:
                self.root = Path(folder)
                response = (status, b"refused", {"Location": destination.replace("finance.", "stock.")})
                client, calls, _ = self.redirect_client(destination, second_response=response)
                result = client.collect(["半导体"])
                self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 2)
                self.assertEqual(result["records"][0]["body"], "")
                self.assertIsNone(result["records"][0]["resolved_url"])

    def test_unapproved_observed_redirect_is_recorded_without_following(self):
        client, calls, _ = self.redirect_client("https://127.0.0.1/private")
        result = client.collect(["半导体"])
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 1)
        receipt = result["requests"][1]
        self.assertEqual(receipt["redirect_location"], "https://127.0.0.1/private")
        self.assertEqual(receipt["redirect_resolution"], "refused_unapproved_or_same_host_destination")

    def test_follow_hop_passes_overridden_request_budget(self):
        class OneBodyOnly(ETFAuthoritative):
            body_attempts = 0
            def _request(self, url, operation, directory, receipts):
                if operation == "authority_news_body":
                    self.body_attempts += 1
                    if self.body_attempts == 2:
                        receipt = {"sequence": len(receipts) + 1, "url": url, "status": "body_budget_exhausted",
                                   "captured_at": self.clock(), "http_status": None}
                        receipts.append(receipt)
                        return None, receipt
                return super()._request(url, operation, directory, receipts)

        destination = "http://finance.eastmoney.com/a/" + news_row()["code"] + ".html"
        client, calls, _ = self.redirect_client(destination, client_type=OneBodyOnly)
        result = client.collect(["半导体"])
        self.assertEqual(client.body_attempts, 2)
        self.assertEqual(sum(op == "authority_news_body" for _, op in calls), 1)
        self.assertEqual(result["records"][0]["body_fetch_status"], "body_budget_exhausted")

    def test_all_source_groups_disabled_produces_zero_requests_and_zero_metadata(self):
        profile = {"_collection_selection": {"media_names": [], "research_reports": False, "official_documents": False},
                   "official_documents": [{"title": "基金公告", "url": "https://static.cninfo.com.cn/a.PDF"}]}
        result = self.client.collect(["半导体"], profile)
        self.assertEqual(self.calls, [])
        self.assertEqual(result["requests"], [])
        self.assertEqual(result["records"], [])
        self.assertTrue(all(s["status"] == "disabled_by_source_selection" for s in result["sources"]))
        self.assertTrue(all(s["returned"] == 0 for s in result["sources"]))

    def test_unselected_publisher_is_not_saved_or_fetched_and_filter_is_disclosed(self):
        self.news = [news_row(1, "中国证券报"), news_row(2, "上海证券报"), news_row(3, "未知自定义媒体")]
        selection = {"media_names": ["中国证券报"], "research_reports": False, "official_documents": False}
        result = self.client.collect(["半导体"], {"_collection_selection": selection})
        self.assertEqual(len(result["records"]), 1)
        self.assertEqual(result["records"][0]["source_name"], "中国证券报")
        self.assertEqual(sum(op == "authority_news_body" for _, op in self.calls), 1)
        self.assertFalse(any(op == "industry_reports_index" for _, op in self.calls))
        summary = result["sources"][0]
        self.assertEqual(summary["filtered_nonselected_publisher_count"], 2)
        self.assertIn("aggregator_cross_publisher", summary["publisher_filter_basis"])
        self.assertFalse(result["records"][0]["publisher_verified"])

    def test_changed_selection_has_separate_cache_and_invalid_selection_no_requests(self):
        self.news = [news_row(1, "中国证券报"), news_row(2, "上海证券报")]
        def profile(names):
            return {"_collection_selection": {"media_names": names, "research_reports": False, "official_documents": False}}
        first = self.client.collect(["半导体"], profile(["中国证券报"]))
        count = len(self.calls)
        reused = self.client.collect(["半导体"], profile(["中国证券报"]))
        self.assertTrue(reused["cache_reused"])
        self.assertEqual(len(self.calls), count)
        second = self.client.collect(["半导体"], profile(["上海证券报"]))
        self.assertNotEqual(first["input_sha256"], second["input_sha256"])
        self.assertEqual(second["records"][0]["source_name"], "上海证券报")
        count = len(self.calls)
        invalid = profile(["未知自定义媒体"])
        with self.assertRaises(ValueError):
            self.client.collect(["半导体"], invalid)
        invalid = profile([])
        invalid["_collection_selection"]["research_reports"] = "false"
        with self.assertRaises(ValueError):
            self.client.collect(["半导体"], invalid)
        self.assertEqual(len(self.calls), count)


if __name__ == "__main__":
    unittest.main()
