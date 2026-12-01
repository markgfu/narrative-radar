from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.product.sector_news_channels import SectorNewsChannels
from backend.product.sector_news_settings import SectorNewsSettings, validate_frozen_settings
from tests.test_sector_news_settings import Profiles
from backend.product.etf_news_profiles import frozen_news_profile


class ChannelSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.root=Path(self.tmp.name);self.profiles=Profiles()
        self.registry={'revision':1,'sources':[]}
        self.channels=SectorNewsChannels(self.root,registry=self.registry,subscriptions=[],enabled=False)
        self.settings=SectorNewsSettings(self.root,self.profiles,channels=self.channels)
    def tearDown(self):self.tmp.cleanup()
    def save(self,view=None,method_ids=None):
        view=view or self.settings.view('semiconductor')
        return self.settings.save({'sector_id':view['sector_id'],'profile_hash':view['profile_hash'],
            'expected_revision':view['revision'],'source_list_id':view['source_list_id'],
            'source_list_revision':view['source_list_revision'],'queries':view['queries'],
            'method_ids':method_ids or ['weibo','xiaohongshu']})
    def scope(self):
        return {'sector_id':'semiconductor','day':'2026-10-19','scope_as_of':'2026-10-19T16:00:00+08:00',
            'etf_tickers':['159995.SZ'],'theme_terms':['半导体','芯片'],
            'news_profile':frozen_news_profile(self.profiles.get('semiconductor')),'query_seeds':[]}
    def test_full_query_rows_and_disabled_custom_query_survive_actual_frozen_apply(self):
        view=self.settings.view('semiconductor')
        view['queries'].append({'id':'custom-disabled','text':"AI's semiconductor demand",'language':'en',
            'category':'industry','enabled':False,'origin':'user'})
        saved=self.save(view);self.assertTrue(saved['configured'])
        scope=self.settings.apply(self.scope(),saved['settings_hash']);validate_frozen_settings(scope)
        self.assertEqual(scope['collection_settings']['channels']['queries'],scope['collection_settings']['queries'])
        self.assertEqual(scope['collection_settings']['channels']['method_ids'],['weibo','xiaohongshu'])
        self.assertFalse(scope['collection_settings']['channels']['queries'][-1]['enabled'])
    def test_changed_registry_requires_reconfirmation_without_overwriting_saved_choices(self):
        saved=self.save();old=deepcopy(saved['frozen_channels']);self.registry['revision']=2
        changed=self.settings.view('semiconductor')
        self.assertFalse(changed['configured']);self.assertTrue(changed['needs_confirmation'])
        self.assertEqual(changed['method_ids'],['weibo','xiaohongshu'])
        with self.assertRaises(ValueError):self.settings.apply(self.scope(),saved['settings_hash'])
        self.assertEqual(saved['frozen_channels'],old)
        self.assertTrue(self.save(changed)['configured'])
    def test_opencli_choices_persist_without_executing_collection(self):
        saved=self.save(method_ids=['zhihu_opencli','weixin_opencli','weibo'])
        self.assertTrue(saved['configured'])
        scope=self.settings.apply(self.scope(),saved['settings_hash'])
        validate_frozen_settings(scope)
        self.assertEqual(scope['collection_settings']['channels']['method_ids'],['weibo','weixin_opencli','zhihu_opencli'])
        self.assertEqual(self.settings.view('semiconductor')['source_requests'],0)

    def test_pre_channel_settings_need_confirmation_and_no_source_or_model_run(self):
        legacy=SectorNewsSettings(self.root,self.profiles)
        view=legacy.view('semiconductor');legacy.save({'sector_id':view['sector_id'],'profile_hash':view['profile_hash'],
            'expected_revision':view['revision'],'source_list_id':view['source_list_id'],
            'source_list_revision':view['source_list_revision'],'queries':view['queries']})
        new=self.settings.view('semiconductor')
        self.assertTrue(new['needs_confirmation']);self.assertEqual(new['source_requests'],0);self.assertEqual(new['model_calls'],0)


if __name__=='__main__':unittest.main()
