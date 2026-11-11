from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from backend.market.context import context, align, holdings_context, validate_bar, MarketContext, canonical


def bar(symbol, day, close, stamp='2026-10-11T12:00:00+08:00'):
    return {'symbol':symbol,'date':day,'open':str(close),'close':str(close),'high':str(close),'low':str(close),
            'captured_at':stamp,'available_at':stamp,'adjustment':'none_fqt0'}


class MarketContextTests(unittest.TestCase):
    def setUp(self):
        self.payload={'snapshot_id':'test','bars':[
            bar('159995.SZ','2026-07-06',100),bar('159995.SZ','2026-07-07',50),
            bar('510300.SH','2026-07-06',100),bar('510300.SH','2026-07-07',100)],
            'actions':[{'symbol':'159995.SZ','effective_date':'2026-07-07','units_multiplier':'2',
                        'available_at':'2026-07-08T21:00:00+08:00','captured_at':'2026-10-11T12:00:00+08:00'}],
            'holdings_reports':[]}
        self.cutoff='2026-10-14T00:00:00+08:00'

    def test_split_unit_change_is_not_half_asset_loss_or_total_return(self):
        result=context(self.payload,self.cutoff)
        self.assertEqual(result['points'][1]['raw_normalized']['159995.SZ'],50)
        self.assertEqual(result['points'][1]['split_normalized']['159995.SZ'],100)
        self.assertFalse(result['total_return_ready'])
        self.assertFalse(result['five_trading_day_label_ready'])

    def test_future_capture_not_backfilled_into_historical_prediction(self):
        result=context(self.payload,'2026-07-08T21:00:00+08:00')
        self.assertEqual(result['points'],[])
        self.assertEqual(result['actions'],[])

    def test_future_effect_does_not_adjust_earlier_price(self):
        p=deepcopy(self.payload);p['actions'][0]['effective_date']='2026-07-09'
        result=context(p,self.cutoff)
        self.assertEqual(result['points'][1]['split_normalized']['159995.SZ'],50)

    def test_missing_benchmark_date_not_filled_with_zero_or_previous_price(self):
        p=deepcopy(self.payload);p['bars'].pop()
        result=context(p,self.cutoff)
        self.assertEqual(len(result['points']),1)
        self.assertEqual(result['unmatched_dates']['159995.SZ'],['2026-07-07'])

    def test_same_price_precision_does_not_create_false_revision(self):
        p=deepcopy(self.payload);p['bars'].append(bar('159995.SZ','2026-07-06','100.000'))
        self.assertEqual(context(p,self.cutoff)['price_revision_dates'],0)

    def test_revised_quote_uses_only_then_available_version(self):
        p=deepcopy(self.payload);p['bars'].append(bar('159995.SZ','2026-07-07',51,'2026-10-13T16:00:00+08:00'))
        self.assertEqual(context(p,'2026-10-12T16:00:00+08:00')['points'][1]['prices']['159995.SZ'],50)
        self.assertEqual(context(p,self.cutoff)['points'][1]['prices']['159995.SZ'],51)
        self.assertEqual(context(p,self.cutoff)['price_revision_dates'],1)

    def test_equal_timestamp_disagreement_is_rejected(self):
        p=deepcopy(self.payload);p['bars'].append(bar('159995.SZ','2026-07-07',51))
        with self.assertRaises(ValueError):context(p,self.cutoff)

    def test_before_close_post_close_and_weekend_alignment_are_observational(self):
        points=context(self.payload,self.cutoff)['points']
        before=align(points,'2026-07-07T10:00:00+08:00')
        self.assertEqual(before['baseline_date'],'2026-07-06')
        self.assertEqual(before['following_observed_close_dates'],['2026-07-07'])
        after=align(points,'2026-07-07T23:00:00+08:00')
        self.assertEqual(after['baseline_date'],'2026-07-07')
        self.assertEqual(after['status'],'no_following_bar_yet')
        self.assertEqual(align(points,None)['status'],'timestamp_unknown')

    def test_intraday_daily_bar_and_double_adjustment_rejected(self):
        unfinished=bar('159995.SZ','2026-07-07',50,'2026-07-07T12:00:00+08:00')
        with self.assertRaises(ValueError):validate_bar(unfinished)
        adjusted={**self.payload['bars'][0],'adjustment':'qfq'}
        with self.assertRaises(ValueError):validate_bar(adjusted)

    def test_future_disclosure_not_used_before_publication(self):
        report={'report_period_end':'2026-06-30','available_at':'2026-09-01T21:00:00+08:00',
                'captured_at':'2026-10-11T12:00:00+08:00','rows':[{'stock_name':'公司甲','stock_code':'123456'}]}
        p={'holdings_reports':[report]}
        docs=[{'doc_id':'old','published_at':'2026-07-01T00:00:00+08:00','claim_text':'公司甲订单增长'}]
        result=holdings_context(p,docs,self.cutoff)
        self.assertEqual(result['sources'][0]['matched_entities'],[])
        self.assertIsNone(result['sources'][0]['historical_public_report_period_end'])
        self.assertIsNone(result['benchmark_relative_exposure'])

    def test_public_history_reconstruction_distinct_from_actual_project_capture(self):
        report={'report_period_end':'2026-06-30','available_at':'2026-09-01T21:00:00+08:00',
                'captured_at':'2026-10-11T12:00:00+08:00','rows':[{'stock_name':'公司甲','stock_code':'123456'}]}
        docs=[{'doc_id':'later','published_at':'2026-10-05T00:00:00+08:00','claim_text':'公司甲订单增长'}]
        result=holdings_context({'holdings_reports':[report]},docs,self.cutoff)
        source=result['sources'][0]
        self.assertEqual(len(source['matched_entities']),1)
        self.assertFalse(source['project_already_captured_report'])
        self.assertIsNone(source['direct_exposure_weight'])
        self.assertIsNone(result['weighted_narrative_exposure'])

    def test_cached_market_payload_cannot_change_without_a_new_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);base=root/'data/market_context';payload=deepcopy(self.payload);payload.pop('snapshot_id')
            identity='market-context-'+sha256(canonical(payload).encode()).hexdigest()[:12]
            payload['snapshot_id']=identity;folder=base/identity;folder.mkdir(parents=True)
            raw=canonical(payload).encode();path=folder/'context.json';path.write_bytes(raw)
            (base/'latest.json').write_text(json.dumps({'snapshot_id':identity,'sha256':sha256(raw).hexdigest()}))
            self.assertEqual(MarketContext(root).read()['snapshot_id'],identity)
            path.write_bytes(raw+b' ')
            with self.assertRaises(ValueError):MarketContext(root).read()

    def test_market_identity_cannot_be_an_arbitrary_local_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);base=root/'data/market_context';base.mkdir(parents=True)
            (base/'latest.json').write_text(json.dumps({'snapshot_id':'../../harness/.env.local','sha256':'0'*64}))
            with self.assertRaises(ValueError):MarketContext(root).read()

    def test_missing_market_snapshot_keeps_return_labels_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            result=MarketContext(Path(directory)).view(self.cutoff)
            self.assertEqual(result['points'],[])
            self.assertFalse(result['five_trading_day_label_ready'])


if __name__=='__main__':unittest.main()
