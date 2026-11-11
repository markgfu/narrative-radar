"""No network, model or formal-store writes: source-plan contract tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4
from xml.sax.saxutils import escape
from zipfile import ZipFile

from backend.product.sector_news_plan import (SectorNewsPlan, _pack, _digest, _parse, DEFAULT_SOURCE,
    PROFILES_V1, PROFILES_V2, LEGACY_VERSION, V2_VERSION, VERSION, LIMITS_V1_V2,
    PUBLISHER_LABELS_V2)


def workbook(rows=None, *, version="1.11", extra="stale instruction remains metadata", formula=False):
    rows = rows or [["M04", "上海证券报·中国证券网", "https://www.cnstock.com/", "原始限制，不证明采集接通"],
                    ["M05", "证券时报网", "https://www.stcn.com/", "保留原始访问状态"]]
    records = [["低空经济新闻信源清单 v" + version], ["共" + str(len(rows)) + "个信源"],
               ["ID", "信源名称", "入口URL", "来源说明与限制"], *rows]
    def sheet(records, with_filter=False):
        pieces = []
        for number, values in enumerate(records, 1):
            cells = []
            for index, value in enumerate(values):
                col = chr(65 + index)
                cells.append('<c r="' + col + str(number) + '" t="inlineStr"><is><t>' + escape(value) + '</t></is>' + ('<f>1+1</f>' if formula and number == 4 and index == 0 else '') + '</c>')
            pieces.append('<row r="' + str(number) + '">' + ''.join(cells) + '</row>')
        return ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + ''.join(pieces) + '</sheetData>' + ('<autoFilter ref="A3:D4"/>' if with_filter else '') + '</worksheet>')
    output = BytesIO()
    with ZipFile(output, 'w') as archive:
        archive.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="信源清单" sheetId="1" r:id="rId1"/><sheet name="接入说明" sheetId="2" r:id="rId2"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
        archive.writestr('xl/worksheets/sheet1.xml', sheet(records, True))
        archive.writestr('xl/worksheets/sheet2.xml', sheet([["规则", extra]]))
    return output.getvalue()


class SectorNewsPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='sector-plan-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.xlsx'
        self.source.write_bytes(workbook())
        self.service = SectorNewsPlan(self.root, source_workbook=self.source)

    def test_missing_source_does_not_break_initialization_or_read(self):
        other = SectorNewsPlan(self.root, path=self.root / 'missing.sqlite', source_workbook=self.root / 'absent.xlsx')
        result = other.catalogue()
        self.assertFalse(result['import_available']['available'])
        self.assertEqual(result['sources'], [])
        self.assertEqual(len(result['profiles']), 2)
        with self.assertRaisesRegex(ValueError, '不可用'):
            other.import_sources()

    def test_catalogue_is_read_only_and_does_not_implicitly_import(self):
        first = self.service.catalogue()
        self.assertEqual(first['counts']['imported_sources'], 0)
        self.assertTrue(first['import_available']['available'])
        self.assertEqual(self.service.catalogue(), first)
        with closing(sqlite3.connect(self.service.path)) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sector_source_imports').fetchone()[0], 0)

    def test_import_preserves_all_fields_original_rows_and_source_bytes(self):
        original = self.source.read_bytes()
        result = self.service.import_sources()
        self.assertTrue(result['imported'])
        self.assertFalse(result['reused'])
        self.assertEqual(result['import']['workbook_sha256'], sha256(original).hexdigest())
        sources = result['catalogue']['sources']
        self.assertEqual([s['id'] for s in sources], ['M04', 'M05'])
        self.assertEqual(sources[0]['original_fields']['来源说明与限制'], '原始限制，不证明采集接通')
        self.assertEqual(sources[0]['original_row'], 4)
        self.assertTrue(all(s['state'] == 'candidate' and s['enabled'] is False for s in sources))
        self.assertEqual(self.source.read_bytes(), original)
        with closing(sqlite3.connect(self.service.path)) as db, db:
            self.assertEqual(db.execute('SELECT workbook_blob FROM sector_source_imports').fetchone()[0], original)

    def test_all_117_actual_rows_are_read_beyond_filter_range(self):
        rows = [[f'O{i:03}', f'原始来源{i}', f'https://example.org/{i}', '候选'] for i in range(117)]
        self.source.write_bytes(workbook(rows))
        receipt = self.service.import_sources()
        self.assertEqual(receipt['import']['source_count'], 117)
        self.assertEqual(receipt['catalogue']['sources'][-1]['id'], 'O116')
        self.assertEqual(receipt['catalogue']['counts']['candidate_disabled_sources'], 117)

    def test_import_same_sha_is_idempotent_even_concurrently(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.service.import_sources(), range(2)))
        self.assertEqual(results[0]['import'], results[1]['import'])
        self.assertEqual(sorted(r['reused'] for r in results), [False, True])
        with closing(sqlite3.connect(self.service.path)) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sector_source_imports').fetchone()[0], 1)

    def test_cross_sheet_changes_produce_new_import_and_content_hash(self):
        first = self.service.import_sources()['import']
        self.source.write_bytes(workbook(extra='new instructions do not authorize code'))
        second = self.service.import_sources()['import']
        self.assertNotEqual(first['import_id'], second['import_id'])
        self.assertNotEqual(first['content_sha256'], second['content_sha256'])
        self.assertEqual(len(self.service.catalogue()['imports']), 2)

    def test_exact_id_label_and_url_are_required_for_mapping(self):
        self.source.write_bytes(workbook([['M04', '上海证券报·中国证券网', 'https://evil.example/', '候选'],
                                         ['Z99', '证券时报网', 'https://www.stcn.com/', '候选']]))
        self.assertTrue(all(s['route_mapping'] is None for s in self.service.import_sources()['catalogue']['sources']))

    def test_plan_requires_explicit_import(self):
        with self.assertRaisesRegex(ValueError, '先迁入'):
            self.service.preview('semiconductor')

    def test_two_profiles_low_altitude_has_no_invented_etf(self):
        self.service.import_sources()
        semiconductor = self.service.preview('semiconductor')
        low = self.service.preview('low_altitude')
        self.assertEqual(semiconductor['profile']['etf_tickers'], ['159995.SZ'])
        self.assertEqual(low['profile']['etf_tickers'], [])
        self.assertEqual([t['query'] for t in semiconductor['tasks']], ['半导体', '芯片', '半导体', '集成电路'])
        self.assertTrue(all(t['query'] == '低空经济' for t in low['tasks']))

    def test_plan_freezes_four_existing_routes_and_disabled_imports(self):
        imported = self.service.import_sources()['import']
        plan = self.service.preview('semiconductor')
        self.assertEqual(plan['import_id'], imported['import_id'])
        self.assertEqual([t['source_id'] for t in plan['tasks']], ['media-csb', 'media-ssb', 'media-stcn', 'media-zqrb'])
        self.assertEqual([t['imported_source_ids'] for t in plan['tasks']], [[], ['M04'], ['M05'], []])
        self.assertTrue(all(t['state'] == 'pending' and t['adapter'] == 'authority_news' for t in plan['tasks']))
        self.assertFalse(plan['research_denominator_eligible'])
        self.assertEqual(plan['limits']['max_body_requests'], 16)
        self.assertEqual(plan['limits']['max_body_requests_per_task'], 4)
        self.assertEqual(plan['limits']['max_article_candidates_per_task'], 2)
        self.assertEqual(plan['limits']['article_redirect_policy'], 'same_article_host_once_https_v1')
        self.assertEqual(self.service.get_plan(plan['plan_id']), plan)
        self.assertEqual(plan['hash'], _digest({k: v for k, v in plan.items() if k != 'hash'}))

    def test_window_is_exactly_7_days_in_shanghai_time(self):
        self.service.import_sources()
        plan = self.service.preview('low_altitude')
        window = plan['window']
        self.assertEqual(window['timezone'], 'Asia/Shanghai')
        a, b = datetime.fromisoformat(window['start']), datetime.fromisoformat(window['cutoff'])
        self.assertEqual(b - a, timedelta(days=7))
        self.assertEqual(a.utcoffset(), timedelta(hours=8))

    def _insert_legacy_plan(self, version=LEGACY_VERSION):
        """An existing frozen v1 fixture; never re-save it through v2 preview."""
        self.service.import_sources()
        current = self.service.preview('semiconductor')
        legacy = {k: v for k, v in current.items() if k != 'hash'}
        legacy['plan_id'] = 'sector-plan-' + uuid4().hex
        legacy['schema_version'] = version
        legacy['profile'] = json.loads(_pack((PROFILES_V1 if version == LEGACY_VERSION else PROFILES_V2)[0]))
        legacy['profile_version'] = 1 if version == LEGACY_VERSION else 2
        legacy['limits'] = json.loads(_pack(LIMITS_V1_V2))
        for task in legacy['tasks']:
            task['query'] = '半导体'
            if version == LEGACY_VERSION:
                task.pop('accepted_publisher_labels')
            else:
                task['accepted_publisher_labels'] = list(PUBLISHER_LABELS_V2[task['source_id']])
        digest = _digest(legacy)
        with closing(sqlite3.connect(self.service.path)) as db, db:
            db.execute('INSERT INTO sector_news_plans VALUES(?,?,?,?,?)',
                       (legacy['plan_id'], legacy['import_id'], legacy['created_at'], _pack(legacy), digest))
        return {**legacy, 'hash': digest}

    def test_v3_freezes_only_reviewed_exact_publisher_aliases_and_queries(self):
        self.service.import_sources()
        plan = self.service.preview('semiconductor')
        self.assertEqual(plan['schema_version'], 'sector-news-plan-v3')
        self.assertEqual(plan['profile_version'], 3)
        self.assertEqual(plan['profile']['profile_version'], 3)
        self.assertEqual([t['accepted_publisher_labels'] for t in plan['tasks']],
                         [['中国证券报', '中国证券报·中证金牛座'], ['上海证券报', '上海证券报·中国证券网'], ['证券时报', '证券时报网'], ['证券日报']])
        self.assertEqual(self.service.get_plan(plan['plan_id']), plan)

    def test_old_v2_plan_retains_original_aliases_queries_limits_and_hash(self):
        frozen = self._insert_legacy_plan(V2_VERSION)
        self.assertEqual(self.service.get_plan(frozen['plan_id']), frozen)
        self.assertEqual(frozen['limits']['max_body_requests'], 8)
        self.assertNotIn('article_redirect_policy', frozen['limits'])
        self.assertTrue(all(t['query'] == '半导体' for t in frozen['tasks']))
        self.assertEqual(frozen['tasks'][0]['accepted_publisher_labels'], ['中国证券报'])
        self.service.preview('semiconductor')
        self.assertEqual(self.service.get_plan(frozen['plan_id']), frozen)

    def test_recomputed_hash_cannot_expand_limits_or_change_v3_query(self):
        for mutate in (lambda p: p['limits'].update(max_body_requests=20),
                       lambda p: p['limits'].update(max_article_candidates_per_task=3),
                       lambda p: p['tasks'][1].update(query='半导体')):
            self.service.import_sources()
            plan = self.service.preview('semiconductor')
            payload = {k: v for k, v in plan.items() if k != 'hash'}
            mutate(payload)
            with closing(sqlite3.connect(self.service.path)) as db, db:
                db.execute('DROP TRIGGER IF EXISTS sector_plan_no_update')
                db.execute('UPDATE sector_news_plans SET payload=?,sha256=? WHERE plan_id=?',
                    (_pack(payload), _digest(payload), plan['plan_id']))
            with self.assertRaises(ValueError):
                self.service.get_plan(plan['plan_id'])

    def test_old_v1_plan_still_readable_without_mutating_payload_or_hash(self):
        legacy = self._insert_legacy_plan()
        with closing(sqlite3.connect(self.service.path)) as db:
            before = db.execute('SELECT payload,sha256 FROM sector_news_plans WHERE plan_id=?', (legacy['plan_id'],)).fetchone()
        self.assertEqual(self.service.get_plan(legacy['plan_id']), legacy)
        self.service.preview('low_altitude')
        self.assertEqual(self.service.get_plan(legacy['plan_id']), legacy)
        self.assertTrue(all('accepted_publisher_labels' not in task for task in legacy['tasks']))
        with closing(sqlite3.connect(self.service.path)) as db:
            after = db.execute('SELECT payload,sha256 FROM sector_news_plans WHERE plan_id=?', (legacy['plan_id'],)).fetchone()
        self.assertEqual(before, after)

    def test_recomputed_hash_does_not_expand_v2_alias_allowlist(self):
        self.service.import_sources()
        plan = self.service.preview('semiconductor')
        payload = {k: v for k, v in plan.items() if k != 'hash'}
        payload['tasks'][1]['accepted_publisher_labels'].append('证券时报')
        with closing(sqlite3.connect(self.service.path)) as db, db:
            db.execute('DROP TRIGGER sector_plan_no_update')
            db.execute('UPDATE sector_news_plans SET payload=?,sha256=?', (_pack(payload), _digest(payload)))
        with self.assertRaisesRegex(ValueError, '未批准'):
            self.service.get_plan(plan['plan_id'])

    def test_v1_plan_cannot_silently_take_v2_alias_field(self):
        legacy = self._insert_legacy_plan()
        payload = {k: v for k, v in legacy.items() if k != 'hash'}
        payload['tasks'][1]['accepted_publisher_labels'] = ['上海证券报', '上海证券报·中国证券网']
        with closing(sqlite3.connect(self.service.path)) as db, db:
            db.execute('DROP TRIGGER sector_plan_no_update')
            db.execute('UPDATE sector_news_plans SET payload=?,sha256=? WHERE plan_id=?',
                       (_pack(payload), _digest(payload), legacy['plan_id']))
        with self.assertRaisesRegex(ValueError, '未批准'):
            self.service.get_plan(legacy['plan_id'])

    def test_new_import_does_not_rebind_old_plan(self):
        self.service.import_sources()
        old = self.service.preview('low_altitude')
        self.source.write_bytes(workbook(version='1.12'))
        self.service.import_sources()
        new = self.service.preview('low_altitude')
        self.assertNotEqual(old['import_id'], new['import_id'])
        self.assertEqual(self.service.get_plan(old['plan_id']), old)
        self.assertEqual(self.service.get_plan(new['plan_id']), new)

    def test_saved_plan_survives_original_source_disappearing(self):
        self.service.import_sources()
        plan = self.service.preview('semiconductor')
        self.source.unlink()
        self.assertFalse(self.service.catalogue()['import_available']['available'])
        self.assertEqual(self.service.get_plan(plan['plan_id']), plan)

    def test_caller_mutations_do_not_edit_saved_or_next_plan(self):
        self.service.import_sources()
        first = self.service.preview('semiconductor')
        saved_id = first['plan_id']
        first['tasks'][0]['query'] = 'evil'
        first['profile']['etf_tickers'].append('fake')
        self.assertEqual(self.service.get_plan(saved_id)['tasks'][0]['query'], '半导体')
        self.assertEqual(self.service.preview('semiconductor')['profile']['etf_tickers'], ['159995.SZ'])

    def test_plan_and_import_sql_rows_are_append_only(self):
        self.service.import_sources()
        self.service.preview('semiconductor')
        for table in ('sector_source_imports', 'sector_news_plans'):
            for sql in (f'DELETE FROM {table}', f"UPDATE {table} SET payload='{{}}'"):
                with closing(sqlite3.connect(self.service.path)) as db, db, self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)

    def test_saved_hash_is_verified(self):
        self.service.import_sources()
        plan = self.service.preview('semiconductor')
        with closing(sqlite3.connect(self.service.path)) as db, db:
            db.execute('DROP TRIGGER sector_plan_no_update')
            db.execute("UPDATE sector_news_plans SET payload='{}'")
        with self.assertRaisesRegex(ValueError, '完整性'):
            self.service.get_plan(plan['plan_id'])

    def test_recomputed_hash_cannot_add_network_routes_or_fabricated_etf(self):
        self.service.import_sources()
        plan = self.service.preview('low_altitude')
        payload = {k: v for k, v in plan.items() if k != 'hash'}
        payload['profile']['etf_tickers'] = ['FAKE.ETF']
        with closing(sqlite3.connect(self.service.path)) as db, db:
            db.execute('DROP TRIGGER sector_plan_no_update')
            db.execute('UPDATE sector_news_plans SET payload=?,sha256=?', (_pack(payload), _digest(payload)))
        with self.assertRaisesRegex(ValueError, '配置校验'):
            self.service.get_plan(plan['plan_id'])

    def test_saved_original_blob_hash_is_verified(self):
        self.service.import_sources()
        with closing(sqlite3.connect(self.service.path)) as db, db:
            db.execute('DROP TRIGGER sector_import_no_update')
            db.execute('UPDATE sector_source_imports SET workbook_blob=?', (workbook(extra='changed'),))
        with self.assertRaisesRegex(ValueError, '工作簿校验'):
            self.service.catalogue()

    def test_invalid_sector_and_plan_inputs_are_rejected(self):
        for value in (None, {}, True, ['semiconductor'], '', 'ALL', '../source', 'semiconductor '):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.service.preview(value)
        for value in (None, {}, True, '', '../source', 'sector-plan-' + 'x' * 32):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.service.get_plan(value)

    def test_bad_source_fields_are_rejected_atomically(self):
        bad = (
            workbook([['M04', 'A', 'https://example.org', ''], ['M04', 'B', 'https://example.org', '']]),
            workbook([['', 'A', 'https://example.org', '']]),
            workbook([['M04', '', 'https://example.org', '']]),
            workbook(formula=True), b'not zip',
        )
        for blob in bad:
            self.source.write_bytes(blob)
            with self.subTest(blob_sha=sha256(blob).hexdigest()), self.assertRaises(ValueError):
                self.service.import_sources()
        self.assertEqual(self.service.catalogue()['imports'], [])

    def test_public_responses_do_not_leak_workbook_absolute_path_or_blob(self):
        receipt = self.service.import_sources()
        plan = self.service.preview('low_altitude')
        serialized = json.dumps([receipt, plan, self.service.get_plan(plan['plan_id'])], ensure_ascii=False)
        self.assertNotIn(str(self.source), serialized)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn('workbook_blob', serialized)

    @unittest.skipUnless(DEFAULT_SOURCE.is_file(), 'optional real read-only source snapshot unavailable')
    def test_actual_local_source_snapshot_all_rows_and_cross_sheet_integrity(self):
        original = DEFAULT_SOURCE.read_bytes()
        parsed = _parse(original)
        self.assertEqual(parsed['source_count'], 117)
        self.assertEqual(parsed['source_registry_version'], '1.11')
        self.assertEqual(sha256(original).hexdigest(), 'fc75587a08cbf476aeda5ca7921dbf8202a8c7dd0e1802cadd88d885bda87ce7')
        self.assertEqual(len(parsed['sheets']), 2)
        self.assertEqual(sum(bool(s['route_mapping']) for s in parsed['sources']), 2)
        self.assertEqual(parsed['sources'][-1]['id'], 'O14')
        self.assertEqual(DEFAULT_SOURCE.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
