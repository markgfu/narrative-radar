from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from backend.product.narrative_tracking import NarrativeTracking, match_passages, pack

WHEN = "2026-10-14T17:00:00+08:00"


def doc(body="AI会替代一些工作，但就业净影响仍不确定。", identity="x:123", published="2026-10-01T10:00:00+08:00", available="2026-10-13T12:00:00+08:00", platform="x"):
    return {"doc_id": identity, "document_id": "corpus:" + identity, "title": "就业讨论",
            "body": body, "body_hash": sha256(body.encode()).hexdigest(), "platform": platform,
            "source_name": "X", "url": "https://x.com/example/status/" + identity.split(":")[-1],
            "published_at": published, "captured_at": available, "available_at": available,
            "body_complete": True, "scope": "review_corpus"}


class Catalog:
    def __init__(self, docs):
        self.documents = {d["doc_id"]: d for d in docs}
        self.records = []
        self.revision = 13
    def summary(self, *, include_history=True):
        return {"records": self.records, "revision": self.revision}
    def tracking_record(self, identifier, expected_revision):
        if expected_revision != self.revision:
            raise ValueError("已建档叙事读取期间发生变化，请重开")
        record = next(r for r in self.records if r["narrative_id"] == identifier)
        current = {k: v for k, v in record.items() if k not in {"source_observations", "checks"}}
        return {"record": current, "catalog_as_of": WHEN, "evidence_as_of": WHEN,
                "timeline": [{"seq": 1, "recorded_at": WHEN, "kind": "register", "version": 1}]}
    def frozen(self, identifier):
        record = next(r for r in self.records if r["narrative_id"] == identifier)
        return {"record": record, "snapshot_id": "frozen-original", "catalog_as_of": WHEN,
                "evidence_as_of": WHEN, "timeline": [{"seq": 1, "recorded_at": WHEN, "kind": "register", "version": 1}]}


class Product:
    def __init__(self, docs):
        self.rows = {"corpus:" + d["doc_id"]: d for d in docs}
        self.catalog = Catalog(docs)
    def documents(self):
        return self.rows


class Monitor:
    def state(self):
        return {"watchlist": [{"symbol": "159995.SZ", "name": "芯片ETF"}, {"symbol": "510300.SH", "name": "沪深300ETF"}, {"symbol": "512480.SH", "name": "半导体ETF"}]}


class Onboarding:
    def __init__(self):
        self.job = None
        self.rows = []
    @contextmanager
    def db(self):
        yield None
    def _latest(self, symbol, db):
        return self.job if symbol == "159995.SZ" else None
    def _contents(self, job):
        return None, [], self.rows, {}, []


class Registry:
    def __init__(self):
        self.revision = 1
    def snapshot(self):
        return {"revision": self.revision, "sources": [{"id": "social-x", "tags": {"topics": ["半导体"]}}]}


class Research:
    def __init__(self):
        self.saved_links = []
    def links(self, symbol, summary):
        return [link for link in self.saved_links if link.get("symbol") == symbol]
    def view(self, symbol):
        points = [{"date": "2026-10-12", "split_normalized": {"159995.SZ": 100, "510300.SH": 100}, "prices": {"159995.SZ": 2, "510300.SH": 4}},
                  {"date": "2026-10-13", "split_normalized": {"159995.SZ": 102, "510300.SH": 101}, "prices": {"159995.SZ": 2.04, "510300.SH": 4.04}}]
        return {"market_context": {"points": points, "snapshot_id": "real-saved-fixture", "as_of": WHEN} if symbol != "512480.SH" else None,
                "intraday": {"symbol": symbol, "rows": [{"symbol": symbol, "quote_at": "2026-10-14T14:01:02+08:00", "last": 2.1, "previous_close": 2, "acquired_at": "2026-10-14T14:01:05+08:00"}]}}


class NarrativeTrackingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.product = Product([doc()])
        self.onboarding, self.registry = Onboarding(), Registry()
        self.service = NarrativeTracking(self.tmp.name, self.product, self.onboarding, Monitor(), Research(), self.registry,
                                         clock=lambda: WHEN)
    def tearDown(self):
        self.tmp.cleanup()
    def create(self, **changes):
        values = {"title": "AI与就业", "proposition": "AI可能替代部分人类工作", "term_groups": [["AI", "人工智能"], ["就业", "工作", "jobs"]],
                  "cause": "AI自动化", "effect": "工作变化", "symbols": ["159995.SZ"], "reason": "观察AI需求与芯片板块关系，暴露待核"}
        return self.service.create(**{**values, **changes})["watch"]
    def scanned(self, **changes):
        watch = self.create(**changes)
        self.service.scan(watch["id"], watch["revision"])
        return self.service.view(watch["id"])

    def test_empty_initial_state_does_not_create_example_or_call_sources(self):
        with patch("subprocess.Popen") as spawned, patch("urllib.request.urlopen") as network:
            listing = self.service.listing()
            self.assertEqual(listing["items"], [])
            self.assertEqual(len(listing["watchlist"]), 3)
            watch = self.create()
            empty = self.service.view(watch["id"])
            self.assertIsNone(empty["scan"])
            self.assertEqual(empty["evidence"], [])
            self.assertIsNone(empty["historical_origin"])
            self.assertIsNone(empty["formal_metrics"]["A"])
            spawned.assert_not_called(); network.assert_not_called()

    def test_AND_groups_and_ascii_token_boundary_and_exact_unicode_spans(self):
        self.assertEqual(match_passages("said的替代工作", [["AI"], ["工作"]]), [])
        self.assertEqual(match_passages("AI芯片需求增长", [["AI"], ["就业", "工作"]]), [])
        body = "中文上下文。AI可能影响就业，但主张需要复核。"
        passages = match_passages(body, [["AI", "人工智能"], ["就业"]])
        self.assertEqual(len(passages), 2)
        for p in passages:
            self.assertEqual(body[p["start"]:p["end"]], p["quote"])

    def test_followups_distinguish_input_additions_edits_and_absence_from_lifecycle(self):
        first = self.scanned()
        watch = first["watch"]
        self.product.rows["corpus:x:456"] = doc(identity="x:456")
        self.product.rows["corpus:x:123"] = doc(body="AI与就业关系仍需要验证，岗位可能重组。")
        self.service.scan(watch["id"], 1)
        latest = self.service.view(watch["id"])
        changes = latest["followups"]["items"][-1]["changes"]
        self.assertEqual(changes["new_observed_documents"], 1)
        self.assertEqual(changes["changed_saved_text_documents"], 1)
        self.assertTrue(changes["scope_unchanged"])
        self.product.rows = {}
        self.service.scan(watch["id"], 1)
        latest = self.service.view(watch["id"])
        self.assertEqual(latest["followups"]["items"][-1]["changes"]["absent_from_current_input"], 2)
        self.assertIsNone(latest["lifecycle"]["extinct_at"])
        self.assertIsNone(latest["association"]["correlation"])

    def test_followups_mark_source_scope_and_definition_changes_separately(self):
        first = self.scanned()
        watch = first["watch"]
        self.registry.revision = 2
        self.service.scan(watch["id"], 1)
        changed_scope = self.service.view(watch["id"])["followups"]["items"][-1]
        self.assertEqual(changed_scope["comparison_status"], "input_scope_changed")
        self.assertFalse(changed_scope["changes"]["scope_unchanged"])
        self.service.update(watch["id"], {"proposition": "AI可能重组人类工作"}, 1)
        self.service.scan(watch["id"], 2)
        changed_definition = self.service.view(watch["id"])["followups"]["items"][-1]
        self.assertEqual(changed_definition["comparison_status"], "definition_changed")
        self.assertIsNone(changed_definition["changes"])

    def test_date_only_original_is_in_day_distribution_but_not_exact_time_events(self):
        original = doc(identity='x:456', published=None)
        original.update(published_date='2026-10-01', time_precision='day')
        self.product.rows['corpus:x:456'] = original
        v = self.scanned()
        self.assertEqual(v['spread']['publication_days'][0]['source_documents'], 2)
        self.assertEqual(len(v['timeline']['publication_events']), 1)
        self.assertEqual(v['evidence'][1]['published_date'], '2026-10-01')
        original['published_date'] = '2026-10-15'
        v = self.scanned()
        self.assertEqual(v['spread']['unknown_publication_documents'], 1)

    def test_verified_reference_context_is_one_hop_and_not_a_shared_claim(self):
        parent = doc(body='软件行业招聘困难，但没有给出原因。', identity='x:456')
        grandparent = doc(body='更早的讨论正文。', identity='x:789')
        self.product.rows.update({'corpus:x:456': parent, 'corpus:x:789': grandparent})
        def recovered(row):
            target = '456' if row['source_document_key'] == 'x:123' else '789'
            return {'status': 'raw_provider_fields_recovered', 'account_key': 'known', 'references': [{'platform': 'x', 'post_id': target, 'kind': 'reply_to'}]}
        with patch.object(self.service, '_identity', side_effect=recovered):
            v = self.scanned()
        self.assertEqual(len(v['evidence']), 2)
        context = next(e for e in v['evidence'] if e['doc_id'] == 'x:456')
        self.assertEqual(context['recall_basis'], 'one_hop_provider_reference_context_not_shared_claim')
        self.assertEqual(context['relation'], 'literal_match_pending_review')
        self.assertIsNone(v['association']['correlation'])

    def test_create_bounds_untrusted_symbols_and_update_revision_guard(self):
        for changes in ({"symbols": ["600000.SH"]}, {"term_groups": []}, {"term_groups": [["AI", "ai"]]}, {"term_groups": [["https://x.com"]]}, {"title": "x" * 121}):
            with self.assertRaises(ValueError): self.create(**changes)
        watch = self.create()
        updated = self.service.update(watch["id"], {"title": "AI与就业的条件命题"}, 1)["watch"]
        self.assertEqual(updated["revision"], 2)
        with self.assertRaises(ValueError): self.service.update(watch["id"], {"title": "过期改写"}, 1)
        with self.assertRaises(ValueError): self.service.update(watch["id"], {"human_gold": True}, 2)

    def test_future_availability_is_not_backdated_and_unknown_publication_remains_unknown(self):
        self.product.rows["corpus:x:456"] = doc(identity="x:456", available="2026-10-15T00:00:00+08:00")
        self.product.rows["corpus:x:789"] = doc(identity="x:789", published=None)
        v = self.scanned()
        self.assertEqual(v["scan"]["future_availability_excluded"], 1)
        self.assertEqual(len(v["evidence"]), 2)
        self.assertEqual(v["spread"]["unknown_publication_documents"], 1)
        self.assertEqual(len(v["timeline"]["unknown_dates"]), 1)
        self.assertEqual(v["earliest_observed"]["publication"]["at"], "2026-10-01T10:00:00+08:00")
        self.assertIsNone(v["historical_origin"])

    def test_frozen_body_and_quote_reader_survive_later_source_changes(self):
        v = self.scanned()
        evidence = v["evidence"][0]
        self.product.rows = {}
        reader = self.service.document(v["watch"]["id"], evidence["id"], v["scan"]["id"])
        self.assertEqual(reader["document"]["body"], doc()["body"])
        p = reader["document"]["match_passages"][0]
        self.assertEqual(reader["document"]["body"][p["start"]:p["end"]], p["quote"])
        self.assertNotIn("body", evidence)

    def test_fabricated_body_hash_rejected_before_snapshot(self):
        self.product.rows["corpus:x:123"]["body_hash"] = "0" * 64
        watch = self.create()
        with self.assertRaises(ValueError): self.service.scan(watch["id"], 1)
        self.assertIsNone(self.service.view(watch["id"])["scan"])

    def test_scans_and_definitions_are_immutable_and_current_definition_requires_rescan(self):
        v = self.scanned()
        with closing(sqlite3.connect(self.service.path)) as db:
            with self.assertRaises(sqlite3.DatabaseError): db.execute("UPDATE scans SET payload='{}'")
            with self.assertRaises(sqlite3.DatabaseError): db.execute("DELETE FROM definitions")
        self.service.update(v["watch"]["id"], {"effect": "更多工作被重组"}, 1)
        latest = self.service.view(v["watch"]["id"])
        self.assertEqual(latest["watch"]["revision"], 2)
        self.assertEqual(latest["scan"]["definition_revision"], 1)
        with self.assertRaises(ValueError): self.service.review(v["watch"]["id"], v["scan"]["id"], v["evidence"][0]["id"], "same_claim", "旧版本不能新复核")
        self.assertIsNotNone(self.service.document(v["watch"]["id"], v["evidence"][0]["id"], v["scan"]["id"]))

    def test_review_is_append_only_personal_relationship_not_gold_adoption_or_exposure(self):
        v = self.scanned()
        args = (v["watch"]["id"], v["scan"]["id"], v["evidence"][0]["id"])
        first = self.service.review(*args, "same_claim", "仅复核对这个命题的关系")
        second = self.service.review(*args, "counterargument", "原文强调就业净影响未知")
        self.assertFalse(second["review"]["human_gold"])
        self.assertFalse(second["review"]["adoption_verified"])
        latest = self.service.view(v["watch"]["id"])
        self.assertEqual(latest["evidence"][0]["relation"], "counterargument")
        self.assertIsNone(latest["spread"]["adoption_stance_counts"])
        with closing(sqlite3.connect(self.service.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM reviews").fetchone()[0], 2)
            with self.assertRaises(sqlite3.DatabaseError): db.execute("DELETE FROM reviews")

    def test_reader_and_review_reject_other_watch_and_arbitrary_path(self):
        v = self.scanned()
        other = self.create(title="另一观察")
        with self.assertRaises(ValueError): self.service.document(other["id"], v["evidence"][0]["id"], v["scan"]["id"])
        with self.assertRaises(ValueError): self.service.document(v["watch"]["id"], "../../config/social.local.json")
        with self.assertRaises(ValueError): self.service.review(v["watch"]["id"], v["scan"]["id"], "evidence-" + "0" * 24, "same_claim", "无对应证据")
        with self.assertRaises(ValueError): self.service.review(v["watch"]["id"], v["scan"]["id"], v["evidence"][0]["id"], "adopted", "不能推断采用")

    def test_source_documents_and_same_body_are_distinct_from_republication_and_accounts(self):
        self.product.rows["corpus:x:456"] = doc(identity="x:456")
        v = self.scanned()
        self.assertEqual(v["spread"]["source_documents"], 2)
        self.assertEqual(v["spread"]["exact_body_groups"], 1)
        self.assertEqual(v["spread"]["identical_body_cross_document_groups"], 1)
        self.assertIsNone(v["spread"]["independent_origin_groups"])
        edges = v["graph"]["edges"]
        self.assertTrue(any(e["kind"] == "exact_body_identity" for e in edges))
        self.assertFalse(any(e["kind"] in {"reposted_post", "quoted_post"} for e in edges))
        self.assertTrue(all(e["endorsement_inferred"] is False for e in edges))

    def test_real_reference_and_account_fields_only_from_successful_raw_recovery(self):
        recovered = {"status": "raw_provider_fields_recovered", "account_key": "a" * 64,
                     "references": [{"kind": "quoted_post", "platform": "x", "post_id": "987"}]}
        with patch("backend.product.narrative_tracking.recover", return_value=recovered):
            v = self.scanned()
        reference = next(e for e in v["graph"]["edges"] if e["kind"] == "quoted_post")
        self.assertFalse(reference["endorsement_inferred"])
        self.assertEqual(v["spread"]["recovered_provider_accounts"], 1)
        self.assertFalse(next(n for n in v["graph"]["nodes"] if n["kind"] == "referenced_post")["body_captured"])

    def test_current_collection_list_and_job_source_tags_frozen_not_executed(self):
        collection = {"revision": 7, "sources": [{"id": "social-x", "label": "X", "tags": {"topics": ["就业"]}}]}
        self.onboarding.job = {"id": "job-old", "state": "completed", "spec": pack({"collection_list": collection})}
        seeded = {**doc(identity="onboard-doc-" + "0" * 24), "source_identity": "123", "collection_revision": 7, "collection_source_tags": {"topics": ["就业"]}}
        self.onboarding.rows = [seeded]
        v = self.scanned()
        self.registry.revision = 2
        self.onboarding.rows = []
        stable = self.service.view(v["watch"]["id"])
        self.assertEqual(stable["scan"]["current_collection_list"]["revision"], 1)
        self.assertEqual(stable["scan"]["input_scope"][1]["collection_list"]["revision"], 7)
        self.assertTrue(stable["scan"]["current_list_was_not_executed"])
        self.assertEqual(stable["spread"]["source_documents"], 1)
        self.assertEqual(len(stable["evidence"]), 2)

    def test_real_prices_and_precise_source_times_do_not_create_correlations_or_metrics(self):
        v = self.scanned()
        chart = v["etf_alignment"]
        self.assertEqual([p["value"] for p in chart["modes"]["daily"]["points"]], [100, 102])
        self.assertEqual(chart["modes"]["intraday"]["points"][0]["at"], "2026-10-14T14:01:02+08:00")
        self.assertEqual(chart["events"][0]["at"], "2026-10-01T10:00:00+08:00")
        self.assertIsNone(v["association"]["correlation"])
        self.assertEqual(v["formal_metrics"], {"A": None, "S": None, "G": None})
        self.assertIsNone(v["lifecycle"]["extinct_at"])
        other = self.service.view(v["watch"]["id"], "512480.SH")
        self.assertEqual(other["etf_alignment"]["price_points"], [])
        self.assertIsNone(other["etf_alignment"]["benchmark_symbol"])

    def test_registered_dossier_uses_original_links_and_cannot_accept_personal_review(self):
        d = doc()
        self.product.catalog.records = [{"narrative_id": "narrative-existing", "version": 1,
            "first_registered_at": WHEN, "definition": {"title": "AI就业解释", "cause": "AI", "effect": "就业"},
            "evidence": [{"version": 1, "relation": "same_claim", "candidate": {"doc_id": d["doc_id"],
                "edge": {"evidence": [{"quote": d["body"], "start": 0, "end": len(d["body"])}]}}}]}]
        v = self.service.view("narrative-existing", "159995.SZ")
        self.assertEqual(v["watch"]["kind"], "registered")
        self.assertEqual(v["evidence"][0]["relation"], "same_claim")
        evidence_id = v["evidence"][0]["id"]
        _, legacy_scan, _ = self.service._registered_entries(v["watch"], legacy_archive=True)
        self.assertNotEqual(v["scan"]["id"],legacy_scan["id"])
        with patch.object(self.product.catalog, "frozen", wraps=self.product.catalog.frozen) as archive:
            reader = self.service.document("narrative-existing", evidence_id, v["scan"]["id"])
            archive.assert_not_called()
            legacy_reader = self.service.document("narrative-existing", evidence_id, legacy_scan["id"])
            archive.assert_called_once_with("narrative-existing")
        self.assertEqual(legacy_reader["document"],reader["document"])
        self.assertEqual(reader["document"]["body"], d["body"])
        with self.assertRaises(ValueError): self.service.scan("narrative-existing", 1)
        self.assertEqual(self.product.catalog.revision, 13)

    def test_registered_reader_rejects_changed_catalogue_definition_source_quotes_or_cutoff(self):
        d = doc()
        record = {"narrative_id": "narrative-existing", "version": 1, "first_registered_at": WHEN,
                  "definition": {"title": "AI就业解释", "cause": "AI", "effect": "就业"},
                  "evidence": [{"version": 1, "relation": "same_claim", "candidate": {
                      "doc_id": d["doc_id"], "body_hash": d["body_hash"], "edge": {"evidence": [{
                          "quote": d["body"], "start": 0, "end": len(d["body"])}]}}}]}
        cutoff = {"value": WHEN}
        tracking_record = self.product.catalog.tracking_record
        def read_dossier(identifier, revision):
            return {**tracking_record(identifier, revision), "evidence_as_of": cutoff["value"]}
        with patch.object(self.product.catalog, "tracking_record", side_effect=read_dossier):
            for change in ("catalogue", "definition_version", "definition_hash", "source_body", "source_url", "quote", "cutoff"):
                with self.subTest(change=change):
                    self.product.catalog.records = [deepcopy(record)]
                    self.product.catalog.revision = 13
                    self.product.catalog.documents[d["doc_id"]] = deepcopy(d)
                    cutoff["value"] = WHEN
                    view = self.service.view("narrative-existing")
                    evidence_id, reader_id = view["evidence"][0]["id"], view["scan"]["id"]
                    current = self.product.catalog.records[0]
                    if change == "catalogue":
                        self.product.catalog.revision += 1
                    elif change == "definition_version":
                        current["version"] += 1
                        current["evidence"][0]["version"] += 1
                    elif change == "definition_hash":
                        current["definition"]["condition"] = "部分任务"
                    elif change == "source_body":
                        source = self.product.catalog.documents[d["doc_id"]]
                        source["body"] += " 仍需后续核对。"
                        source["body_hash"] = sha256(source["body"].encode()).hexdigest()
                    elif change == "source_url":
                        self.product.catalog.documents[d["doc_id"]]["url"] = "https://example.org/revised-source"
                    elif change == "quote":
                        passage = current["evidence"][0]["candidate"]["edge"]["evidence"][0]
                        passage.update(start=2, quote=d["body"][2:])
                    else:
                        cutoff["value"] = "2026-10-14T18:00:00+08:00"
                    with self.assertRaisesRegex(ValueError, "档案快照已变化"):
                        self.service.document("narrative-existing", evidence_id, reader_id)
                    self.assertNotEqual(self.service.view("narrative-existing")["scan"]["id"], reader_id)

    def test_stale_definition_never_attaches_old_review_to_new_graph_proposition(self):
        v = self.scanned()
        self.service.review(v["watch"]["id"], v["scan"]["id"], v["evidence"][0]["id"], "same_claim", "隔离测试注释并非金标准")
        self.service.update(v["watch"]["id"], {"title": "完全不同的新定义", "cause": "另一原因", "effect": "另一结果"}, 1)
        stale = self.service.view(v["watch"]["id"])
        self.assertTrue(stale["definition_stale"])
        self.assertIsNone(stale["current_definition_earliest_reviewed"])
        self.assertEqual(stale["evidence_watch"]["title"], "AI与就业")
        self.assertEqual(next(n for n in stale["graph"]["nodes"] if n["kind"] == "topic")["label"], "AI与就业")
        self.assertEqual(stale["explanation_graph"]["nodes"][0]["label"], "AI自动化")

    def test_candidate_earliest_is_separate_from_claim_review_and_mechanism_not_inferred(self):
        v = self.scanned()
        self.assertIsNotNone(v["earliest_candidate"])
        self.assertIsNone(v["earliest_reviewed"])
        self.service.review(v["watch"]["id"], v["scan"]["id"], v["evidence"][0]["id"], "same_claim", "隔离测试片段命题注释")
        reviewed = self.service.view(v["watch"]["id"])
        self.assertIsNotNone(reviewed["earliest_reviewed"])
        self.assertEqual(reviewed["evidence"][0]["review"]["actor"], "local_interface_annotation")
        self.assertTrue(all(edge["hypothesis"] for edge in reviewed["explanation_graph"]["edges"]))
        self.assertTrue(all(not edge["original_explanation_verified"] for edge in reviewed["explanation_graph"]["edges"]))

    def test_conflicting_same_document_dates_and_post_capture_publication_excluded_from_origin(self):
        conflicting = doc(identity="x:123@version-abc", published="2026-10-02T10:00:00+08:00")
        self.product.rows["corpus:x:123@version-abc"] = conflicting
        v = self.scanned()
        self.assertEqual(v["timeline"]["publication_events"], [])
        self.assertIsNone(v["earliest_candidate"]["publication"])
        self.assertEqual(v["spread"]["conflicting_publication_documents"], 1)
        self.assertTrue(all(e["time_status"] == "conflicting_reported_publication_versions" for e in v["timeline"]["unknown_dates"]))
        self.product.rows = {"corpus:x:567": doc(identity="x:567", published="2026-10-14T12:00:00+08:00", available="2026-10-13T12:00:00+08:00")}
        at = self.service.scan(v["watch"]["id"], 1)
        invalid = self.service.view(v["watch"]["id"])
        self.assertEqual(invalid["timeline"]["publication_events"], [])
        self.assertEqual(invalid["timeline"]["unknown_dates"][0]["time_status"], "publication_after_capture")

    def test_registered_explanation_edges_keep_quotes_qualifiers_and_speaker_not_market_cause(self):
        d = doc()
        edge = {"cause": "AI工具被采用", "effect": "部分工作被替代", "condition_text": "一些工作", "mode": "conditional",
                "epistemic_commitment": "possible", "author_stance": "reports", "source_chain": ["文章作者", "被引用公司"],
                "fact_verification": "not_checked", "evidence": [{"quote": d["body"], "start": 0, "end": len(d["body"])}]}
        self.product.catalog.records = [{"narrative_id": "narrative-existing", "version": 1, "first_registered_at": WHEN,
                "definition": {"title": "AI就业条件解释", "cause": edge["cause"], "effect": edge["effect"], "condition": "部分任务", "horizon": "未来几年"},
                "evidence": [{"version": 1, "relation": "same_claim", "candidate_id": "candidate-existing", "candidate": {"doc_id": d["doc_id"], "edge": edge}}]}]
        v = self.service.view("narrative-existing")
        mechanism = v["explanation_graph"]["edges"][0]
        self.assertEqual(mechanism["quote"], d["body"])
        self.assertEqual(mechanism["details"]["source_chain"], ["文章作者", "被引用公司"])
        self.assertEqual(mechanism["details"]["definition_horizon"], "未来几年")
        self.assertEqual(mechanism["details"]["epistemic_commitment"], "possible")
        self.assertFalse(mechanism["causal_effect_estimated"])

    def test_registered_current_ETF_observation_link_is_reused_with_reason_and_original_time(self):
        definition = {"title": "AI就业条件解释", "cause": "AI", "effect": "就业", "condition": "部分任务", "horizon": "未来几年"}
        self.product.catalog.records = [{"narrative_id": "narrative-existing", "version": 1, "first_registered_at": WHEN,
                                        "definition": definition, "evidence": []}]
        link = {"id": "saved-observation-link", "symbol": "159995.SZ", "narrative_id": "narrative-existing", "definition_version": 1,
                "definition_hash": sha256(pack(definition).encode()).hexdigest(), "catalogue_revision": 12,
                "reason": "原来保存的AI岗位与芯片需求观察理由", "recorded_at": "2026-10-13T16:00:00+08:00",
                "relationship": "user_observation_hypothesis", "status": "hypothesis_pending_exposure_review"}
        self.service.research.saved_links = [link]
        v = self.service.view("narrative-existing")
        self.assertEqual(v["watch"]["symbols"], ["159995.SZ"])
        self.assertEqual(v["etf_links"][0]["id"], link["id"])
        self.assertEqual(v["etf_links"][0]["reason"], link["reason"])
        self.assertEqual(v["etf_links"][0]["recorded_at"], link["recorded_at"])
        self.assertFalse(v["etf_links"][0]["exposure_verified"])
        graph_link = next(e for e in v["graph"]["edges"] if e["kind"] == "user_ETF_observation_hypothesis")
        self.assertEqual(graph_link["reason"], link["reason"])
        self.assertTrue(graph_link["hypothesis"])

    def test_registered_unrelated_stale_or_removed_ETF_links_are_not_promoted_to_current(self):
        definition = {"title": "AI就业条件解释", "cause": "AI", "effect": "就业"}
        self.product.catalog.records = [{"narrative_id": "narrative-existing", "version": 1, "first_registered_at": WHEN,
                                        "definition": definition, "evidence": []}]
        base = {"id": "old", "symbol": "159995.SZ", "narrative_id": "narrative-existing", "definition_version": 1,
                "definition_hash": sha256(pack(definition).encode()).hexdigest(), "catalogue_revision": 12,
                "reason": "旧关系必须保留但不能提升", "recorded_at": "2026-10-13T16:00:00+08:00",
                "relationship": "user_observation_hypothesis", "status": "hypothesis_pending_exposure_review"}
        self.service.research.saved_links = [
            {**base, "id": "other-narrative", "narrative_id": "another-narrative"},
            {**base, "id": "old-version", "definition_version": 0},
            {**base, "id": "changed-hash", "definition_hash": "0" * 64},
            {**base, "id": "stale-status", "status": "definition_changed_requires_review"},
            {**base, "id": "removed-symbol", "symbol": "588000.SH"}]
        v = self.service.view("narrative-existing")
        self.assertEqual(v["watch"]["symbols"], [])
        self.assertEqual(v["etf_links"], [])
        self.assertFalse(any(n["kind"] == "ETF" for n in v["graph"]["nodes"]))
        self.assertEqual(len(self.service.research.saved_links), 5)


if __name__ == "__main__":
    unittest.main()
