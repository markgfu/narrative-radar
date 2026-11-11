"""Browse already saved personal subscriptions and prove direct audio links.

This module performs no network requests, media downloads, collection or model
calls. Media URLs are recovered from the exact saved RSS/Atom capture, so older
content-version hashes and parser contracts never need to be rewritten.
"""
from contextlib import closing
from collections import OrderedDict
from datetime import datetime
from hashlib import sha256
import ipaddress
import json
import re
import sqlite3
from threading import RLock
from urllib.parse import parse_qsl, urljoin, urlsplit
import xml.etree.ElementTree as ET

from .feeds import ATOM, parse_feed_originals, public_link
from .research import fingerprint
from .updates import SubscriptionUpdates

MAX_VISIBLE_ITEMS = 100
AUDIO_TYPES = {
    'audio/mpeg', 'audio/mp3', 'audio/mp4', 'audio/x-m4a', 'audio/aac',
    'audio/aacp', 'audio/ogg', 'audio/wav', 'audio/x-wav', 'audio/webm',
    'audio/flac', 'audio/x-flac',
}


def audio_link(value, base=''):
    """No query, credentials, private literal address or non-HTTPS media URL."""
    if not isinstance(value, str) or not value or len(value) > 4000:
        return None
    if any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value:
        return None
    try:
        p = urlsplit(urljoin(base, value))
        if (p.scheme != 'https' or not p.hostname or p.username or p.password
                or p.port not in (None, 443) or p.query or p.fragment):
            return None
        host = p.hostname.encode('idna').decode('ascii').lower()
        if host == 'localhost' or host.endswith(('.localhost', '.local', '.internal')):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            # Reject non-canonical IPv4 forms browsers can reinterpret locally.
            if re.fullmatch(r'(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*', host):
                return None
            if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}', host):
                return None
        netloc = '[' + host + ']' if ':' in host else host
        if p.port == 443:
            netloc += ':443'
        return p._replace(netloc=netloc).geturl()
    except (ValueError, TypeError, UnicodeError):
        return None


def _ximalaya_embedded_audio(value, base=''):
    """Read one observed public RSS wrapper shape without requesting it.

    The wrapper's uid and other parameter values never enter the response.
    Only the embedded query-free HTTPS xmcdn audio reference is returned.
    """
    if (not isinstance(value, str) or not value or len(value) > 4000
            or any(c.isspace() or ord(c) < 32 for c in value) or '\\' in value):
        return None
    try:
        outer = urlsplit(urljoin(base, value))
        if (outer.scheme != 'https' or outer.hostname != 'jt.ximalaya.com'
                or outer.username or outer.password or outer.port not in (None, 443) or outer.fragment):
            return None
        pairs = parse_qsl(outer.query, keep_blank_values=True, strict_parsing=True, max_num_fields=5)
        keys = [key for key, _ in pairs]
        if len(keys) != 5 or set(keys) != {'channel', 'album_id', 'track_id', 'uid', 'jt'}:
            return None
        fields = dict(pairs)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', fields['channel']):
            return None
        if any(not re.fullmatch(r'[0-9]{1,20}', fields[key]) for key in ['album_id', 'track_id', 'uid']):
            return None
        # The embedded reference must itself be absolute; do not resolve a
        # path against either the RSS host or the tracking-wrapper host.
        child = audio_link(fields['jt'])
        if not child:
            return None
        host = urlsplit(child).hostname
        if host != 'xmcdn.com' and not host.endswith('.xmcdn.com'):
            return None
        return child
    except (ValueError, TypeError, UnicodeError):
        return None


def _homepage(value, base=''):
    if not isinstance(value, str) or not value.strip():
        return None
    link = public_link(value.strip() if isinstance(value, str) else value, base)
    if not link:
        return None
    p = urlsplit(link)
    if not audio_link(p._replace(scheme='https', query='').geturl()):
        return None
    return link


def _time(value):
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError()
        return stamp
    except (ValueError, TypeError):
        raise ValueError('保存的订阅时间缺少明确时区') from None


class SubscriptionBrowser:
    def __init__(self, store):
        self.store = store
        self._raw_cache = OrderedDict()
        self._cache_lock = RLock()

    def _db(self):
        db = sqlite3.connect(self.store.path.resolve().as_uri() + '?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _source(db, source_id):
        if not isinstance(source_id, str) or not re.fullmatch(r'subscription-[a-f0-9]{16}', source_id):
            raise ValueError('请使用已添加的订阅信源')
        row = db.execute('SELECT payload FROM sources WHERE id=?', (source_id,)).fetchone()
        if not row:
            raise ValueError('找不到该订阅信源')
        return json.loads(row['payload'])

    @staticmethod
    def _version(row):
        payload = json.loads(row['payload'])
        if (fingerprint(payload) != row['version_id']
                or sha256(payload['body'].encode('utf8')).hexdigest() != payload['body_hash']):
            raise ValueError('保存的订阅正文或版本已变更')
        return payload

    def _raw(self, read, source, cache):
        report = json.loads(read['payload'])
        capture = report.get('capture_id', '')
        if report.get('status') != 'ok' or not re.fullmatch(r'[a-f0-9]{32}', capture):
            return None
        if capture in cache:
            return cache[capture]
        try:
            raw = (self.store.path.parent / 'raw' / (capture + '.xml')).read_bytes()
        except OSError:
            return None
        if sha256(raw).hexdigest() != report.get('feed_sha256'):
            raise ValueError('保存的 RSS 原始文件已变更')
        # Across requests, reuse only parsing work. Re-read and verify the
        # original bytes above each time; a cached parse is never proof that
        # the saved file still exists or has retained its content.
        cache_key = (source['feed_url'] or '', capture, report['feed_sha256'], read['captured_at'])
        with self._cache_lock:
            remembered = self._raw_cache.get(cache_key)
            if remembered is not None:
                self._raw_cache.move_to_end(cache_key)
                cache[capture] = remembered
                return remembered
        # Existing parser applies size/DTD/entity checks before XML inspection.
        rows, parsed, originals = parse_feed_originals(
            raw, source['feed_url'] or '', text_cache=cache.setdefault('_normalized_text', {}))
        root = ET.fromstring(raw)
        atom = parsed['format'] == 'atom'
        # The shared parser returns exact row/element pairs from one pass.
        # Preserve omission, ID fallback and old payload-subset verification
        # without reserializing and reparsing every one of up to 1000 entries.
        if len(originals) != len(rows):
            raise ValueError('订阅原始条目结构不能一致回读')
        by_item = {}
        for original, element in originals:
            identity = 'subscription-item-' + sha256(
                (source['source_id'] + '\0' + original['provider_id']).encode()).hexdigest()[:24]
            by_item.setdefault(identity, []).append((original, element))
        if atom:
            homepage = next((e.get('href', '') for e in root.findall(ATOM + 'link')
                             if e.get('rel', 'alternate') == 'alternate'), '')
        else:
            homepage = root.findtext('channel/link', '')
        result = {'originals': originals, 'originals_by_item': by_item,
                  'homepage_url': _homepage(homepage, source['feed_url'] or ''),
                  'proof': {'feed_sha256': report['feed_sha256'], 'capture_id': capture,
                            'captured_at': read['captured_at'], 'raw_feed_verified': True}}
        cache[capture] = result
        with self._cache_lock:
            self._raw_cache[cache_key] = result
            self._raw_cache.move_to_end(cache_key)
            while len(self._raw_cache) > 2:
                self._raw_cache.popitem(last=False)
        return result

    def _original(self, db, source, item, version, payload, cache):
        for read in db.execute('SELECT captured_at,payload FROM reads WHERE source_id=? ORDER BY seq',
                               (source['source_id'],)):
            if read['captured_at'] != version['captured_at']:
                continue
            captured = self._raw(read, source, cache)
            if not captured:
                continue
            for original, element in captured['originals_by_item'].get(item['id'], []):
                if any(k not in original for k in payload):
                    continue
                recovered = {k: original[k] for k in payload}
                if fingerprint(recovered) != version['version_id']:
                    continue
                proof = {**captured['proof'], 'item_id': item['id'], 'version_id': version['version_id'],
                         'recorded_fields_verified': sorted(payload),
                         'body_sha256': payload['body_hash'], 'exact_saved_version_verified': True,
                         'media_url_recovered_from_saved_xml': True}
                return element, proof
        return None, None

    def _media(self, element, source):
        if element is None:
            return {'can_play': False, 'reason': 'saved_feed_original_unavailable', 'media_url': None, 'mime_type': None}
        enclosures = list(element.findall('enclosure')) + [
            e for e in element.findall(ATOM + 'link') if e.get('rel') == 'enclosure']
        audio = [e for e in enclosures if e.get('type', '').lower().split(';', 1)[0].strip() in AUDIO_TYPES]
        if not audio:
            return {'can_play': False, 'reason': 'recognized_audio_enclosure_missing', 'media_url': None, 'mime_type': None}
        for e in audio:
            value = e.get('url') if e.tag == 'enclosure' else e.get('href')
            url = audio_link(value, source['feed_url'] or '')
            derivation = 'saved_rss_audio_enclosure'
            if not url:
                url = _ximalaya_embedded_audio(value, source['feed_url'] or '')
                derivation = 'saved_ximalaya_jt_embedded_xmcdn_url'
            if url:
                return {'can_play': True, 'reason': None, 'media_url': url,
                        'media_url_derivation': derivation,
                        'mime_type': e.get('type', '').lower().split(';', 1)[0].strip()}
        return {'can_play': False, 'reason': 'audio_url_not_public_https_without_parameters',
                'media_url': None, 'mime_type': None}

    def source(self, source_id):
        """Current saved source, at most 100 latest versions; no collection."""
        cutoff = _time(self.store.clock())
        with closing(self._db()) as db:
            db.execute('BEGIN')
            source = self._source(db, source_id)
            if _time(source['registered_at']) > cutoff:
                raise ValueError('该订阅在当前时间尚未添加')
            cache = {'_normalized_text': {}}
            update_state = SubscriptionUpdates(self.store).snapshot(
                as_of=cutoff.isoformat(), db=db, text_cache=cache['_normalized_text'])
            saved = []
            for item in db.execute('SELECT * FROM items WHERE source_id=?', (source_id,)):
                versions = [v for v in db.execute('SELECT rowid,* FROM versions WHERE item_id=?', (item['id'],))
                            if _time(v['captured_at']) <= cutoff]
                if not versions:
                    continue
                latest = max(versions, key=lambda v: (_time(v['captured_at']), v['rowid']))
                payload = self._version(latest)
                saved.append((item, latest, payload))
            saved.sort(key=lambda pair: (_time(pair[1]['captured_at']),
                _time(pair[2]['published_at']).timestamp() if pair[2].get('published_at') else float('-inf'),
                pair[0]['id']), reverse=True)
            items = []
            for item, version, payload in saved[:MAX_VISIBLE_ITEMS]:
                original, proof = self._original(db, source, item, version, payload, cache)
                media = self._media(original, source)
                items.append({**update_state['items'].get(item['id'], {}),
                    'item_id': item['id'], 'version_id': version['version_id'],
                    'title': payload['title'], 'published_at': payload.get('published_at'),
                    'updated_at': payload.get('updated_at'), 'first_seen': item['first_seen'],
                    'captured_at': version['captured_at'], 'body_kind': payload.get('body_kind'),
                    'body_characters': len(payload['body']), 'url': public_link(payload.get('url')),
                    'excerpt': payload['body'][:400], 'excerpt_truncated': len(payload['body']) > 400,
                    'podcast_media_present': payload.get('podcast_media_present'),
                    'can_play': media['can_play'], 'playback_reason': media['reason'],
                    'saved_feed_original_verified': bool(proof)})
            reads = [r for r in db.execute('SELECT captured_at,payload FROM reads WHERE source_id=? ORDER BY seq', (source_id,))
                     if _time(r['captured_at']) <= cutoff]
            homepage = None; homepage_proof = None
            for read in reversed(reads):
                captured = self._raw(read, source, cache)
                if captured and captured['homepage_url']:
                    homepage = captured['homepage_url']; homepage_proof = captured['proof']; break
            basis = 'observed_feed_channel_link' if homepage else 'unavailable'
            if not homepage and source.get('feed_url'):
                p = urlsplit(source['feed_url'])
                homepage = _homepage(p._replace(path='/', query='', fragment='').geturl())
                if homepage:
                    basis = 'feed_host_home_fallback_not_verified_source_homepage'
            view = self.store.view_source(source)
            view.update(homepage_url=homepage, homepage_basis=basis, homepage_provenance=homepage_proof)
            view['update_baseline'] = update_state['sources'].get(source_id)
            return {'source': view, 'items': items, 'total_items': len(saved),
                'items_truncated': len(saved) > MAX_VISIBLE_ITEMS, 'max_items': MAX_VISIBLE_ITEMS,
                'as_of': cutoff.isoformat(), 'source_pool': 'personal_subscriptions', 'read_only': True,
                'model_calls': 0, 'new_collection_requests': 0, 'audio_fetched': False,
                'narrative_candidates_created': 0,
                'ordering': 'latest_saved_capture_then_known_publication_not_popularity'}

    def playback(self, item_id, version_id):
        """Exact selected-version public audio reference; browser owns playback."""
        if (not isinstance(item_id, str) or not re.fullmatch(r'subscription-item-[a-f0-9]{24}', item_id)
                or not isinstance(version_id, str) or not re.fullmatch(r'[a-f0-9]{64}', version_id)):
            raise ValueError('播放需要明确的已保存订阅条目版本')
        cutoff = _time(self.store.clock())
        with closing(self._db()) as db:
            db.execute('BEGIN')
            item = db.execute('SELECT * FROM items WHERE id=?', (item_id,)).fetchone()
            if item is None:
                raise ValueError('找不到该订阅条目')
            source = self._source(db, item['source_id'])
            version = db.execute('SELECT * FROM versions WHERE item_id=? AND version_id=?', (item_id, version_id)).fetchone()
            if version is None or _time(version['captured_at']) > cutoff:
                raise ValueError('该订阅条目版本不可用')
            payload = self._version(version)
            original, proof = self._original(db, source, item, version, payload, {})
            media = self._media(original, source)
            if proof and media['can_play']:
                proof['media_url_derivation'] = media['media_url_derivation']
                if media['media_url_derivation'] == 'saved_ximalaya_jt_embedded_xmcdn_url':
                    proof['wrapper_host'] = 'jt.ximalaya.com'
                    proof['embedded_media_host'] = urlsplit(media['media_url']).hostname
                    proof['wrapper_parameter_values_exposed'] = False
            return {**media, 'title': payload['title'], 'source_name': source['name'], 'source_id': source['source_id'],
                'item_id': item_id, 'version_id': version_id, 'published_at': payload.get('published_at'),
                'original_url': public_link(payload.get('url')),
                'captured_at': version['captured_at'], 'body_kind': payload.get('body_kind'),
                'provenance': proof, 'source_pool': 'personal_subscriptions', 'read_only': True,
                'model_calls': 0, 'new_collection_requests': 0, 'audio_fetched': False,
                'transcript_captured': False, 'playback_mode': 'browser_direct_only_no_server_proxy',
                'redirect_target_verified': False}
