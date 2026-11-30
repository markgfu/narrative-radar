"""Search original newsroom editions and assemble dated extracts from saved evidence."""
from contextlib import closing
from datetime import date, datetime
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

from backend.product.etf_onboarding import safe_url
from backend.product.news_materials import CN, digest, instant, material_version, pack, publication_day
from backend.product.sector_news_brief import GROUPS
from backend.product.sector_news_plan import PROFILES
from backend.product.sector_news_settings import allowed_url


METHOD = 'https://github.com/markgfu/low-altitude-newsroom/blob/8d687d11cd4b9fecac807e137b01d01b922db415/docs/multi_topic.md'
MAX_ITEMS = 24
MAX_REPORTS = 30
REPORT_ID = r'(?:sector-column|sector-brief)-[a-f0-9]{32}'
ARTICLE_ID = r'(column|brief)-item-([a-f0-9]{32})-([1-9][0-9]?)'


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError('请选择完整的日报日期')
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError('请选择有效的日报日期') from None


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _pattern(term):
    code = re.fullmatch(r'(\d{6})(?:[.\-]?(SH|SZ))?', term, re.I)
    if code:
        symbol = code[1] + (r'[.\-]?' + code[2] if code[2] else '')
        return re.compile(r'(?<![0-9])' + symbol + r'(?![0-9])', re.I)
    literal = r'\s+'.join(re.escape(word) for word in term.split())
    if re.fullmatch(r'[a-z0-9 -]+', term, re.I):
        literal = r'(?<![a-z0-9])' + literal + r'(?![a-z0-9])'
    return re.compile(literal, re.I)


def _relevance(title, body, patterns):
    if any(pattern.search(title) for pattern in patterns):
        return 3, body.lstrip()[:160].rstrip()
    offsets = sorted({match.start() for pattern in patterns for match in pattern.finditer(body)})
    if not offsets:
        return 0, ''
    first = offsets[0]
    if first > 280 and not any(offset >= first + 40 for offset in offsets):
        return 1, ''
    start = max(0, first - 45)
    return 2, body[start:start + 160].strip()


def _article(doc, day, identity):
    url = safe_url(doc.get('url'))
    source = next((_text(doc.get(key), 200) for key in ('original_publisher', 'publisher_reported', 'source_name')
                   if _text(doc.get(key), 200)), None)
    return {
        'id': identity, 'title': _text(doc.get('title'), 500) or '已保存文章',
        'source_name': source or (urlsplit(url).hostname if url else '已保存来源'),
        'url': url, 'published_at': doc.get('published_at'), 'published_date': day,
        'publication_basis': doc.get('publication_basis') or (
            'subscription_reported_timestamp' if doc.get('origin', {}).get('kind') == 'subscription' else None),
        'body_complete': doc.get('body_complete') is True,
    }


def _reference(value):
    return {key: value[key] for key in ('id', 'sector_id', 'day', 'title', 'generated_at')}


class SectorNewsColumns:
    def __init__(self, path, materials, profiles, briefs, *, settings=None, clock=None):
        self.path = Path(path)
        self.materials, self.profiles, self.briefs = materials, profiles, briefs
        self.settings = settings
        self.clock = clock or (lambda: datetime.now(CN))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.db()) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS column_editions(
                    id TEXT PRIMARY KEY, sector_id TEXT NOT NULL, day TEXT NOT NULL,
                    payload TEXT NOT NULL, hash TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS column_editions_by_date ON column_editions(day,sector_id);
                CREATE TABLE IF NOT EXISTS column_materials(
                    material_id TEXT NOT NULL, report_id TEXT NOT NULL, PRIMARY KEY(material_id,report_id));
                CREATE TRIGGER IF NOT EXISTS column_editions_no_update BEFORE UPDATE ON column_editions
                    BEGIN SELECT RAISE(ABORT,'Immutable column edition'); END;
                CREATE TRIGGER IF NOT EXISTS column_editions_no_delete BEFORE DELETE ON column_editions
                    BEGIN SELECT RAISE(ABORT,'Immutable column edition'); END;
            ''')

    def db(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def now(self):
        value = self.clock()
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError('日报生成时间需要明确时区')
        return value.astimezone(CN)

    def _profiles(self):
        result = {p['sector_id']: p for p in PROFILES}
        for profile in self.profiles.listing()['items']:
            sector_id = profile['sector_id']
            prior = result.get(sector_id, {})
            terms = list(dict.fromkeys([*prior.get('theme_terms', []), *profile['theme_terms']]))
            result[sector_id] = {**profile, 'theme_terms': terms}
        return result

    @staticmethod
    def _projection(profile):
        return {key: profile[key] for key in ('sector_id', 'label', 'etf_tickers')}

    def build(self, sector_id, day):
        profiles = self._profiles()
        if not isinstance(sector_id, str) or sector_id not in profiles:
            raise ValueError('请选择已有的ETF或主题')
        day = _day(day)
        now = self.now()
        if day > now.date().isoformat():
            raise ValueError('日报日期不能晚于今天')
        profile = profiles[sector_id]
        scope = self._projection(profile)
        selected_settings = self._selection_settings(profile)
        terms = list(dict.fromkeys([*profile['theme_terms'], *(ticker[:6] for ticker in profile['etf_tickers']),
                                    *selected_settings.get('terms', [])]))
        patterns = [_pattern(term) for term in terms]
        material_result = self.materials.documents(purpose='brief', day=day, cutoff=now.isoformat())
        matched, incomplete, incidental, outside_sources = [], 0, 0, 0
        for doc in material_result['documents']:
            title = doc.get('title') or ''
            published = instant(doc.get('published_at'))
            if doc.get('platform') not in {'news', 'wechat'} or published and published > now:
                continue
            score, excerpt = _relevance(title, doc['body'], patterns)
            if not score:
                continue
            if score == 1:
                incidental += 1
                continue
            origin = doc['origin']
            if (not safe_url(doc.get('url')) or not title.strip() or not doc['body'].strip()
                    or origin['kind'] == 'public'
                    or origin['kind'] == 'subscription' and (
                        doc.get('podcast_media_present') or doc.get('body_kind') != 'feed_content_completeness_unverified')
                    or origin['kind'] == 'channels' and doc.get('exact_original_text_verified') is not True):
                incomplete += 1
                continue
            if not allowed_url({'collection_settings': selected_settings or None}, doc['url']):
                outside_sources += 1
                continue
            matched.append((score, doc, excerpt))
        # Keep one version per URL and one copy of exact repeated text.
        matched.sort(key=lambda row: (row[0], self._date_order(row[1], day)), reverse=True)
        sections = {key: {'id': key, 'title': label, 'items': []} for key, label, _ in GROUPS}
        seen_urls, seen_bodies = set(), set()
        selections, items = [], []
        duplicates = 0
        for score, doc, excerpt in matched:
            if doc['url'] in seen_urls or doc['body_hash'] in seen_bodies:
                duplicates += 1
                continue
            seen_urls.add(doc['url'])
            seen_bodies.add(doc['body_hash'])
            if len(items) == MAX_ITEMS:
                continue
            selection = {'material_id': doc['material_id'], 'origin': doc['origin'], 'body_hash': doc['body_hash']}
            item = {**_article(doc, day, None), 'excerpt': excerpt, 'material_id': doc['material_id'],
                    'match_basis': 'title' if score == 3 else 'body'}
            group = next(key for key, _, words in GROUPS
                         if not words or any(word in item['title'] + '\n' + item['excerpt'] for word in words))
            item['section'] = group
            selections.append(selection)
            items.append(item)
        found = len(matched) + incomplete + incidental + outside_sources
        coverage = {'matched': found, 'selected': len(items), 'omitted': found - len(items), 'duplicate': duplicates,
                    'incomplete': incomplete, 'incidental': incidental, 'outside_sources': outside_sources,
                    'errors': len(material_result['errors']),
                    'index_omissions': material_result['omitted_observations'],
                    'index_pending': (material_result['sync'].get('remaining_batches', 0)
                                      + material_result['sync'].get('pending_batches', 0)),
                    'coverage_complete': False}
        if not items:
            return {'report': None, 'coverage': coverage}
        receipt = {'scope': scope, 'day': day, 'terms': terms, 'selections': selections, 'coverage': coverage,
                   'profile_hash': profile.get('profile_hash'), 'collection_settings': selected_settings,
                   'method': METHOD}
        report_id = 'sector-column-' + digest(pack(receipt))[:32]
        for position, item in enumerate(items, 1):
            item['id'] = f"column-item-{report_id.removeprefix('sector-column-')}-{position}"
            sections[item['section']]['items'].append(item)
        report = {**scope, 'id': report_id, 'day': day, 'title': f"{scope['label']}栏目日报",
                  'overview': f'收录{len(items)}篇当日已存文字，按栏目提供原文摘读。',
                  'basis': 'saved_material_extract', 'generated_at': now.isoformat(),
                  'confirmed_source_scope': bool(selected_settings),
                  'items': items, 'sections': [section for section in sections.values() if section['items']],
                  'coverage': coverage, 'method': METHOD}
        value = {'report': report, 'receipt': receipt}
        raw = pack(value)
        with closing(self.db()) as db, db:
            db.execute('INSERT OR IGNORE INTO column_editions VALUES(?,?,?,?,?)',
                       (report_id, sector_id, day, raw, digest(raw)))
            db.executemany('INSERT OR IGNORE INTO column_materials VALUES(?,?)',
                           [(item['material_id'], report_id) for item in items])
        return {'report': self._edition(report_id)['report'], 'coverage': coverage}

    def _selection_settings(self, profile):
        if self.settings is None or not profile.get('profile_hash'):
            return {}
        return self.settings.saved_source_scope(profile['sector_id'], profile['profile_hash'])

    @staticmethod
    def _date_order(doc, day):
        return (instant(doc.get('published_at')) or datetime.fromisoformat(day).replace(tzinfo=CN),
                instant(doc['available_at']), doc['material_id'])

    @staticmethod
    def _decode(row):
        if row is None or digest(row['payload']) != row['hash']:
            raise ValueError('栏目日报不存在或保存校验失败')
        value = json.loads(row['payload'])
        report = value['report']
        if (report['id'] != row['id'] or report['sector_id'] != row['sector_id'] or report['day'] != row['day']
                or 'sector-column-' + digest(pack(value['receipt']))[:32] != row['id']):
            raise ValueError('栏目日报来源范围不一致')
        return value

    def _edition(self, report_id):
        with closing(self.db()) as db:
            row = db.execute('SELECT * FROM column_editions WHERE id=?', (report_id,)).fetchone()
        return self._decode(row)

    def _archive(self, brief):
        scope = {'sector_id': brief['sector_id'], 'etf_tickers': brief['etf_tickers'],
                 'label': (brief.get('news_profile') or {}).get('label') or '半导体'}
        sections, items, selections = [], [], []
        for section in brief['sections']:
            projected = []
            for article in section['items']:
                quote = article['quotes'][0]
                identity = f"brief-item-{brief['brief_id'].removeprefix('sector-brief-')}-{len(items) + 1}"
                source = {**article, 'url': article['source_url'], 'source_name': article['source']}
                material_id = material_version('news', source['url'], quote['body_hash'])
                item = {**_article(source, brief['day'], identity), 'excerpt': quote['quote'][:160],
                        'summary': article['summary'], 'summary_kind': article['summary_kind'],
                        'section': section['id'], 'material_id': material_id}
                items.append(item)
                projected.append(item)
                selections.append({'material_id': material_id, 'body_hash': quote['body_hash'],
                                   'origin': {'kind': 'daily', 'run_id': quote['run_id'], 'document_id': quote['document_id']}})
            sections.append({'id': section['id'], 'title': section['title'], 'items': projected})
        coverage = brief['coverage']
        return {'report': {**scope, 'id': brief['brief_id'], 'day': brief['day'], 'title': brief['title'],
                           'headline': brief['headline'],
                           'overview': brief['overview'], 'generated_at': brief['generated_at'],
                           'basis': 'archived_brief', 'items': items, 'sections': sections,
                           'coverage': {'matched': coverage['candidate_count'], 'selected': len(items),
                                        'omitted': coverage['excluded_count'], 'errors': 0,
                                        'source_run_status': coverage['source_run_status'],
                                        'coverage_complete': False}},
                'receipt': {'selections': selections}}

    def _report(self, identity):
        if not isinstance(identity, str) or not re.fullmatch(REPORT_ID, identity):
            raise ValueError('栏目日报身份不合法')
        if identity.startswith('sector-brief-'):
            brief = self.briefs.get(identity)
            if brief['status'] != 'ready':
                raise ValueError('这期日报没有已保存的文章')
            return self._archive(brief)
        return self._edition(identity)

    def search(self, sector_id='', day='', query='', id=''):
        if (not isinstance(sector_id, str) or sector_id and not re.fullmatch(r'[a-z0-9_-]{1,64}', sector_id)
                or not isinstance(query, str) or len(query) > 120):
            raise ValueError('ETF主题或关键词不合法')
        if day != '':
            day = _day(day)
        profiles = {key: self._projection(p) for key, p in self._profiles().items()}
        reports, errors = [], 0
        if id != '':
            exact = self._report(id)['report']
            if (not sector_id or exact['sector_id'] == sector_id) and (not day or exact['day'] == day):
                reports.append(exact)
        else:
            clauses, params = [], []
            for key, value in (('sector_id', sector_id), ('day', day)):
                if value:
                    clauses.append(key + '=?')
                    params.append(value)
            where = ' WHERE ' + ' AND '.join(clauses) if clauses else ''
            with closing(self.db()) as db:
                local = db.execute('SELECT * FROM column_editions' + where + ' ORDER BY day DESC,rowid DESC', params).fetchall()
            with closing(sqlite3.connect(self.briefs.path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                archive = db.execute('SELECT brief_id FROM sector_news_briefs' + where + ' ORDER BY day DESC,rowid DESC', params).fetchall()
            for row in local:
                try:
                    reports.append(self._decode(row)['report'])
                except (ValueError, KeyError):
                    errors += 1
            for identity, in archive:
                try:
                    brief = self.briefs.get(identity)
                    if brief['status'] == 'ready':
                        reports.append(self._archive(brief)['report'])
                except (ValueError, KeyError, OSError, sqlite3.Error):
                    errors += 1
        for report in reports:
            profiles.setdefault(report['sector_id'], self._projection(report))
        patterns = [_pattern(word) for word in query.split()]
        if patterns:
            reports = [report for report in reports if self._search_matches(report, patterns)]
        reports.sort(key=lambda row: (row['day'], instant(row['generated_at'])), reverse=True)
        return {'profiles': list(profiles.values()), 'reports': reports[:MAX_REPORTS],
                'omitted_reports': max(0, len(reports) - MAX_REPORTS), 'errors': errors,
                'day_default': self.now().date().isoformat()}

    @staticmethod
    def _search_matches(report, patterns):
        fields = [report['title'], report['label'], report.get('headline', ''), report['overview'], *report['etf_tickers']]
        for item in report['items']:
            fields.extend([item['title'], item['source_name'], item.get('summary', ''), item['excerpt']])
        text = '\n'.join(fields)
        return all(pattern.search(text) for pattern in patterns)

    def document(self, id):
        match = re.fullmatch(ARTICLE_ID, id) if isinstance(id, str) else None
        if not match:
            raise ValueError('栏目文章身份不合法')
        kind, suffix, ordinal = match.groups()
        value = self._report(('sector-brief-' if kind == 'brief' else 'sector-column-') + suffix)
        index = int(ordinal) - 1
        report = value['report']
        if index >= len(report['items']) or report['items'][index]['id'] != id:
            raise ValueError('栏目文章不存在')
        item = report['items'][index]
        ref = value['receipt']['selections'][index]
        origin = ref['origin']
        if kind == 'brief':
            doc = self.briefs.collector.document(origin['run_id'], origin['document_id'])
            available_at = self.briefs.collector.run_reference(origin['run_id']).get('finished_at') or doc.get('available_at')
        else:
            rows = self.materials.documents(purpose='brief', limit=1, material_id=ref['material_id'],
                                            origin=origin, refresh=False)['documents']
            if not rows:
                raise ValueError('原文未通过回读或当前来源已停用')
            doc = rows[0]
            available_at = doc.get('available_at')
        if doc['body_hash'] != ref['body_hash'] or digest(doc['body']) != ref['body_hash']:
            raise ValueError('栏目文章与保存的原文版本不一致')
        return {**item, 'body': doc['body'], 'body_hash': doc['body_hash'], 'available_at': available_at,
                'captured_at': doc.get('captured_at'), 'edited_at': doc.get('edited_at'),
                'time_precision': 'day' if not item.get('published_at') else doc.get('publication_precision'),
                'body_kind': 'saved_source_text' if item['body_complete'] else 'saved_text_completeness_unverified',
                'origin': origin}

    def resolve(self, selection):
        if not isinstance(selection, dict) or set(selection) != {'kind', 'id'}:
            raise ValueError('请选择保存的栏目日报或文章版本')
        if selection['kind'] == 'sector_column_article':
            return {**self.document(selection['id']), 'selection': selection}
        if selection['kind'] != 'sector_column':
            raise ValueError('栏目日报来源类型不合法')
        report = self._report(selection['id'])['report']
        lines = [report['title'], f"日报日期 {report['day']}",
                 '在线日报存档' if report['basis'] == 'archived_brief' else '已存材料摘读']
        if report.get('headline') and report['headline'] != report['title']:
            lines.append(report['headline'])
        lines.append(report['overview'])
        for section in report['sections']:
            lines.extend(['', section['title']])
            for item in section['items']:
                lines.extend([item['title'], item.get('summary') or item['excerpt'],
                              f"{item['source_name']}｜{item['published_at'] or item['published_date']}｜{item['url'] or ''}"])
        body = '\n'.join(lines)
        return {'selection': selection, 'body': body, 'body_hash': digest(body), 'title': report['title'],
                'source_name': 'ETF栏目日报', 'body_kind': 'saved_sector_column_report',
                'quote_kind': 'saved_report_text', 'published_date': report['day'], 'time_precision': 'day',
                'captured_at': report['generated_at'], 'available_at': report['generated_at']}

    def _archive_provenance(self, ids, at, result):
        if not ids:
            return
        # Inspect saved receipt metadata first. Revalidate only editions that
        # could contribute a reference to these already verified originals.
        with closing(sqlite3.connect(self.briefs.path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            rows = db.execute('SELECT brief_id,payload,payload_hash FROM sector_news_briefs ORDER BY day DESC,rowid DESC').fetchall()
        for identity, raw, checksum in rows:
            try:
                if digest(raw) != checksum:
                    continue
                brief = json.loads(raw)
                generated = instant(brief['generated_at'])
                if brief['status'] != 'ready' or generated is None or generated > at:
                    continue
                relevant = {material_version('news', item['source_url'], item['quotes'][0]['body_hash'])
                            for section in brief['sections'] for item in section['items']} & ids
                if relevant:
                    report = self._report(identity)['report']
                    for material_id in relevant:
                        result.setdefault(material_id, []).append(_reference(report))
            except (ValueError, TypeError, KeyError, IndexError, OSError, sqlite3.Error):
                continue

    def provenance(self, material_ids, *, cutoff=None):
        """Reference saved editions that already existed at the consumer's cutoff."""
        at = instant(cutoff) if cutoff is not None else self.now()
        if at is None:
            raise ValueError('栏目日报引用需要带时区的截止时间')
        ids = list(dict.fromkeys(material_ids))
        result = {}
        with closing(self.db()) as db:
            for index in range(0, len(ids), 500):
                batch = ids[index:index + 500]
                placeholders = ','.join('?' for _ in batch)
                rows = db.execute('SELECT m.material_id,e.* FROM column_materials m JOIN column_editions e '
                                  'ON m.report_id=e.id WHERE m.material_id IN (' + placeholders + ')', batch)
                for row in rows:
                    report = self._decode(row)['report']
                    if instant(report['generated_at']) <= at and any(
                            item['material_id'] == row['material_id'] for item in report['items']):
                        result.setdefault(row['material_id'], []).append(_reference(report))
        self._archive_provenance(set(ids), at, result)
        for refs in result.values():
            refs.sort(key=lambda ref: instant(ref['generated_at']), reverse=True)
        return result
