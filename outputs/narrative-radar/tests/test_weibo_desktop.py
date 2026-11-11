import importlib.util
import unittest

from backend.adapters.weibo_desktop import parse_search_cards

REC={'captured_at':'2026-10-13T13:00:00+08:00','request_id':'request-001'}


def page(date,full=True,href='//weibo.com/22/ABC123',quoted=False):
    kind='feed_list_content_full' if full else 'feed_list_content'
    other='<div class="card-comment"><p class="txt" node-type="feed_list_content_full">原作者说非常乐观</p></div>' if quoted else ''
    return f'<div class="card-wrap" mid="12345"><a class="name" href="//weibo.com/22">作者</a><p class="txt" node-type="{kind}">芯片观点<a action-type="fl_fold">收起全文</a></p>{other}<div class="from"><a href="{href}">{date}</a></div></div>'


@unittest.skipUnless(importlib.util.find_spec('bs4'),'Desktop HTML tests require the isolated data environment')
class DesktopTests(unittest.TestCase):
    def test_month_day_never_inherits_current_year(self):
        row=parse_search_cards(page('07月09日 19:19'),REC)[0]
        self.assertIsNone(row['published_at'])
        self.assertFalse(row['quote_eligible'])
        self.assertTrue(row['body_complete'])

    def test_observed_full_node_and_full_year_keep_precision(self):
        row=parse_search_cards(page('2025年07月09日 19:19'),REC)[0]
        self.assertEqual(row['body'],'芯片观点')
        self.assertEqual(row['published_at'],'2025-07-09T19:19:00+08:00')
        self.assertEqual(row['time_precision'],'page_full_year_minute')
        self.assertTrue(row['quote_eligible'])

    def test_excerpt_or_unobserved_domain_not_quote_eligible(self):
        self.assertFalse(parse_search_cards(page('2025年07月09日 19:19',False),REC)[0]['quote_eligible'])
        self.assertFalse(parse_search_cards(page('2025年07月09日 19:19',href='https://evil.example/22/ABC123'),REC)[0]['quote_eligible'])

    def test_quoted_author_text_stays_separate(self):
        row=parse_search_cards(page('2025年07月09日 19:19',quoted=True),REC)[0]
        self.assertEqual(row['body'],'芯片观点')
        self.assertEqual(row['quoted_text_candidate'],'原作者说非常乐观')
        self.assertFalse(row['quoted_text_time_and_source_verified'])


if __name__=='__main__':unittest.main()
