"""Dedicated-process bounded transport around pinned twscrape; no SDK retries/rotation."""
import asyncio
from contextlib import aclosing
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
import uuid

from backend.adapters.x_twscrape import settings, now, extract, objects, VERSION

# Set before importing the SDK. This module is used only by its isolated CLI.
os.environ['TWS_TELEMETRY'] = '0'
os.environ['DO_NOT_TRACK'] = '1'


class StopAcquisition(BaseException):
    """Do not let the upstream broad Exception handler retry or rotate accounts."""
    def __init__(self, reason):
        self.reason = reason


class Guard:
    def __init__(self, private, budget, local_http_proxy=None):
        self.private = Path(private); self.private.mkdir(parents=True, exist_ok=True)
        self.budget = budget; self.requests = []; self.payloads = []
        self.lock = asyncio.Lock(); self.stopped = None; self.operation = None
        self.clients = []; self.data_calls = 0; self.bootstrap_calls = 0
        self.local_http_proxy = local_http_proxy

    def stop(self, reason):
        self.stopped = self.stopped or reason
        raise StopAcquisition(self.stopped)

    def classify(self, method, url):
        if self.stopped:
            self.stop(self.stopped)
        u = urlsplit(str(url))
        if method != 'GET':
            self.stop('non_GET_requires_normal_browser_session_refresh')
        if u.scheme != 'https' or u.port not in (None, 443) or u.username or u.password or u.fragment:
            self.stop('unapproved_destination')
        if u.hostname == 'x.com' and re.fullmatch(r'/i/api/graphql/[A-Za-z0-9_-]+/(SearchTimeline|TweetDetail|UserByScreenName|UserTweets)', u.path):
            if self.data_calls >= self.budget:
                self.stop('data_request_budget_exhausted')
            return 'data', u.path.rsplit('/', 1)[-1]
        if (u.hostname == 'x.com' and u.path == '/tesla') or (u.hostname == 'abs.twimg.com' and re.fullmatch(r'/(x-web|responsive-web/client-web)/[A-Za-z0-9_.~/-]+\.js', u.path)):
            if self.bootstrap_calls >= 24:
                self.stop('bootstrap_request_budget_exhausted')
            return 'bootstrap', 'public_web_bootstrap'
        self.stop('unapproved_destination')

    def check_response(self, status, headers, payload, kind):
        if status != 200:
            self.stop({401:'auth_required',403:'access_denied',429:'rate_limited'}.get(status, 'redirect_requires_browser_refresh' if 300 <= status < 400 else 'http_error_no_retry'))
        if kind == 'data':
            if not isinstance(payload, dict):
                self.stop('unexpected_response_schema')
            if payload.get('errors'):
                self.stop('provider_errors_no_retry')
            if headers.get('x-rate-limit-remaining') == '0':
                self.stop('rate_limit_remaining_zero')

    def factory(self, **kw):
        if kw.get('proxy'):
            self.stop('implicit_proxy_disabled')
        client = GuardedClient(self, kw.get('headers') or {}, kw.get('cookies') or {})
        self.clients.append(client)
        return client


class GuardedClient:
    backend = 'httpx'
    def __init__(self, guard, headers, cookies, transport=None):
        import httpx
        self.guard = guard
        self.client = httpx.AsyncClient(verify=True, follow_redirects=False, trust_env=False, timeout=15,
            transport=transport or httpx.AsyncHTTPTransport(retries=0, proxy=guard.local_http_proxy), headers={k:v for k,v in headers.items() if k.lower() != 'user-agent'})
        self.client.headers['user-agent'] = 'Mozilla/5.0'
        for k,v in cookies.items():
            self.client.cookies.set(k,v,domain='.x.com')
        self.cookies = self.client.cookies; self.headers = self.client.headers

    async def request(self, method, url, **kw):
        from twscrape.http import Response
        async with self.guard.lock:
            kind, endpoint = self.guard.classify(method, url)
            if kind == 'data': self.guard.data_calls += 1
            else: self.guard.bootstrap_calls += 1
            row = {'sequence':len(self.guard.requests)+1, 'kind':kind, 'endpoint':endpoint,
                   'operation':self.guard.operation, 'requested_at':now(), 'http_status':None}
            self.guard.requests.append(row)
            # Build, then strip all account credentials from static-CDN requests.
            req = self.client.build_request(method, url, **kw)
            if urlsplit(str(url)).hostname == 'abs.twimg.com':
                for k in list(req.headers):
                    if k.lower() in {'cookie','authorization','x-csrf-token','x-client-transaction-id'}:
                        del req.headers[k]
            try:
                rep = await self.client.send(req, stream=True)
                content = bytearray()
                try:
                    async for chunk in rep.aiter_bytes():
                        if len(content) + len(chunk) > 4_000_000:
                            self.guard.stop('response_size_exceeded')
                        content.extend(chunk)
                finally:
                    await rep.aclose()
            except StopAcquisition:
                raise
            except Exception as e:
                row['error_type'] = type(e).__name__
                self.guard.stop('transport_error_no_retry')
            import httpx
            row.update(http_status=rep.status_code, captured_at=now(), bytes=len(content), response_sha256=sha256(content).hexdigest())
            rawfile = f'{row["sequence"]:03d}.raw'
            (self.guard.private / rawfile).write_bytes(content)
            row['private_response_file'] = rawfile
            payload = None
            if kind == 'data':
                try: payload = json.loads(content)
                except (ValueError, UnicodeDecodeError): pass
                self.guard.payloads.append((row, payload))
            self.guard.check_response(rep.status_code, rep.headers, payload, kind)
            # aiter_bytes already decoded compression. Avoid decompressing it twice.
            clean_headers = {k:v for k,v in rep.headers.items() if k.lower() not in {'content-encoding','content-length','transfer-encoding'}}
            wrapped = httpx.Response(rep.status_code, headers=clean_headers, content=bytes(content), request=req)
            return Response(wrapped)

    async def get(self, url, **kw): return await self.request('GET', url, **kw)
    async def post(self, url, **kw): return await self.request('POST', url, **kw)
    async def aclose(self): await self.client.aclose()


def status(config):
    s = settings(config)
    return {'configuration_valid': True, 'required_session_fields_present':set(s['cookies']) == {'auth_token','ct0'},
            'SDK_version':version('twscrape'), 'network_requests':0, 'live_session_verified':False,
            'data_request_budget':s['budget'], 'bootstrap_request_budget':24,
            'network_route':'explicit_local_proxy' if s['local_http_proxy'] else 'direct'}


async def first_page(gen):
    async with aclosing(gen):
        async for response in gen:
            return response
    return None


async def one_timeline_response(api,operation,variables):
    """SDK paginator can fetch3 empty pages before yielding. Use its guarded queue once."""
    import twscrape.api as sdk
    from twscrape.queue_client import QueueClient
    from twscrape.utils import encode_params
    operations={'SearchTimeline':sdk.OP_SearchTimeline,'UserTweets':sdk.OP_UserTweets}
    if operation not in operations:raise ValueError('Only frozen timeline reads allowed')
    params={'variables':variables,'features':sdk.GQL_FEATURES}
    if operation=='SearchTimeline':params['fieldToggles']={'withArticleRichContentState':False}
    async with QueueClient(api.pool,operation,False,proxy=None) as client:
        return await client.get(sdk.GQL_URL+'/'+operations[operation],params=encode_params(params))


def empty_timeline_payload(payload):
    """Recognize a structural empty/cursor-only timeline, not an arbitrary HTTP200."""
    lists=[]
    def walk(x):
        if isinstance(x,dict):
            if isinstance(x.get('instructions'),list):lists.append(x['instructions'])
            for v in x.values():walk(v)
        elif isinstance(x,list):
            for v in x:walk(v)
    if isinstance(payload,dict) and isinstance(payload.get('data'),dict):walk(payload['data'])
    if not lists:return False
    entries=[entry for instructions in lists for instruction in instructions if isinstance(instruction,dict) for entry in instruction.get('entries',[])]
    return not entries or all(isinstance(e,dict) and (e.get('content') or {}).get('entryType')=='TimelineTimelineCursor' for e in entries)


async def probe(config, root, collection_plan=None):
    root = Path(root); s = settings(config)
    if collection_plan is not None:
        queries=collection_plan['queries'];authors=collection_plan['authors']
        if not 1<=len(queries)<=2 or len(authors)>1 or not all(isinstance(q,str) and 1<=len(q)<=256 and '\n' not in q and '\r' not in q for q in queries) or not all(re.fullmatch(r'[A-Za-z0-9_]{1,15}',a) for a in authors):
            raise ValueError('Bounded frozen collection plan required')
        s.update(queries=queries,authors=authors)
    rid = 'x-twscrape-' + uuid.uuid4().hex[:12]
    private = root / '.private-social' / rid; private.mkdir(parents=True)
    out = root / 'data/acquisition' / rid; out.mkdir(parents=True)
    guard = Guard(private / 'responses', s['budget'],s['local_http_proxy'])
    fp = sha256(json.dumps(s['cookies'], sort_keys=True).encode()).hexdigest()
    state_dir = root / '.private-social/twscrape-session'; state_dir.mkdir(parents=True, exist_ok=True)
    statefile = state_dir / 'last_stop.json'
    previous = json.loads(statefile.read_text(encoding='utf8')) if statefile.exists() else {}
    result_status = 'missing_session'; operations = []; author_id = None
    if set(s['cookies']) == {'auth_token','ct0'}:
        same_session_stop = previous.get('session_fingerprint') == fp and previous.get('requires_refresh')
        approved_route_change = previous.get('stop') == 'transport_error_no_retry' and previous.get('network_route') != s['local_http_proxy']
        if same_session_stop and not approved_route_change:
            result_status = 'same_session_previous_stop_requires_browser_refresh'
        elif version('twscrape') != '0.20.1':
            result_status = 'SDK_version_mismatch'
        elif os.environ.get('TWS_PROXY'):
            result_status = 'implicit_proxy_disabled'
        else:
            import twscrape.account as account
            import twscrape.xclid as xclid
            import twscrape.queue_client as queue
            from twscrape import API
            from twscrape.logger import logger
            logger.remove()
            originals = account._make_http_client, xclid._make_http_client, queue.XClIdGenStore.get
            async def safe_signer(*args, **kwargs):
                try: return await originals[2](*args, **kwargs)
                except Exception as e:
                    operations.append({'operation':'web_bootstrap','error_type':type(e).__name__})
                    guard.stop('web_bootstrap_parse_or_session_failure_no_retry')
            account._make_http_client = xclid._make_http_client = guard.factory
            queue.XClIdGenStore.get = safe_signer
            queue.XClIdGenStore.items.clear()
            api = API(str(private / 'single_account.sqlite'), raise_when_no_account=True, wait_timeout=0)
            async def run_operation(name, callback):
                guard.operation = name
                before = len(guard.requests)
                try:
                    response = await callback()
                    verified_empty=collection_plan is not None and any(row['operation']==name and empty_timeline_payload(payload) for row,payload in guard.payloads)
                    operations.append({'operation':name,'status':'verified_empty_timeline' if verified_empty else 'response_returned' if response else 'no_response', 'requests':len(guard.requests)-before})
                    if response is None and not verified_empty: guard.stop('SDK_no_response_no_retry')
                    return response
                except StopAcquisition:
                    operations.append({'operation':name,'status':guard.stopped,'requests':len(guard.requests)-before})
                    raise
            async def work():
                nonlocal author_id
                await api.pool.add_account_cookies('owner', '; '.join(k+'='+v for k,v in s['cookies'].items()))
                if collection_plan is None:
                    await run_operation('known_detail', lambda:api.tweet_details_raw(int(s['post_id'])))
                for i,q in enumerate(s['queries']):
                    if collection_plan is None:
                        await run_operation(f'search_{i}', lambda q=q:first_page(api.search_raw(q,limit=s['limit'],kv={'count':s['limit']})))
                    else:
                        await run_operation(f'search_{i}',lambda q=q:one_timeline_response(api,'SearchTimeline',
                            {'rawQuery':q,'count':s['limit'],'product':'Latest','querySource':'typed_query'}))
                for handle in s['authors']:
                    r = await run_operation('author_lookup', lambda:api.user_by_login_raw(handle))
                    candidates = [u for u,_,_ in objects(r.json(),'User') if ((u.get('legacy') or {}).get('screen_name') or (u.get('core') or {}).get('screen_name') or '').lower() == handle.lower()]
                    if len(candidates) != 1 or not re.fullmatch(r'[1-9]\d{0,19}', candidates[0].get('rest_id','')):
                        guard.stop('author_identity_schema_unverified')
                    author_id = candidates[0]['rest_id']
                    if collection_plan is None:
                        await run_operation('author_timeline', lambda:first_page(api.user_tweets_raw(int(author_id),limit=s['limit'],kv={'count':s['limit']})))
                    else:
                        await run_operation('author_timeline',lambda:one_timeline_response(api,'UserTweets',
                            {'userId':author_id,'count':s['limit'],'includePromotedContent':False,
                             'withQuickPromoteEligibilityTweetFields':True,'withVoice':True,'withV2Timeline':True}))
                # The detail response already includes thread entries; one explicit replies-page check.
                if collection_plan is None:
                    await run_operation('replies', lambda:first_page(api.tweet_replies_raw(int(s['post_id']),limit=s['limit'])))
            try:
                await asyncio.wait_for(work(), timeout=150 if collection_plan is not None else 180)
                result_status = 'bounded_probe_completed'
            except StopAcquisition as e:
                result_status = e.reason
            except asyncio.TimeoutError:
                result_status = 'whole_probe_timeout_no_retry'
            except Exception as e:
                result_status = 'SDK_error_no_retry'; operations.append({'error_type':type(e).__name__})
            finally:
                account._make_http_client, xclid._make_http_client = originals[:2]
                queue.XClIdGenStore.get = originals[2]
                queue.XClIdGenStore.items.clear()
                await asyncio.gather(*(c.aclose() for c in guard.clients), return_exceptions=True)
            if result_status != 'bounded_probe_completed':
                statefile.write_text(json.dumps({'session_fingerprint':fp,'stop':result_status,'network_route':s['local_http_proxy'],'requires_refresh':True,'recorded_at':now()}),encoding='utf8')
    records, rejected, selected = {}, 0, {}
    for row,payload in guard.payloads:
        if row['http_status'] != 200 or not isinstance(payload,dict): continue
        extracted, bad = extract(payload,row['captured_at']); rejected += bad
        op = row['operation']; selected[op] = 0
        for rec in extracted:
            primary = not rec['embedded_reference']
            if op == 'known_detail': primary = primary and rec['post_id'] == s['post_id']
            elif op == 'replies': primary = primary and rec['in_reply_to_status_id'] == s['post_id']
            elif op == 'author_timeline': primary = primary and rec['author_id'] == author_id
            elif op == 'author_lookup': primary = False
            if primary and selected[op] >= s['limit']: primary = False
            if primary: selected[op] += 1
            rec.update(acquisition_operation=op, primary_operation_sample=primary, response_sha256=row['response_sha256'])
            key = (rec['post_id'], rec['body_hash'])
            if key not in records:
                rec['observations'] = []; records[key] = rec
            records[key]['observations'].append({k:rec[k] for k in ('acquisition_operation','primary_operation_sample','raw_json_pointer','response_sha256','captured_at')})
    rows = list(records.values())
    (private / 'normalized_records.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf8')
    (out / 'records_metadata.jsonl').write_text(''.join(json.dumps({k:v for k,v in r.items() if k != 'body'},ensure_ascii=False)+'\n' for r in rows),encoding='utf8')
    manifest = {'run_id':rid,'recorded_at':now(),'status':result_status,'adapter_version':VERSION,'SDK_version':version('twscrape'),
        'requests':guard.requests,'operations':operations,'data_requests':guard.data_calls,'bootstrap_requests':guard.bootstrap_calls,
        'network_route':'explicit_local_proxy' if s['local_http_proxy'] else 'direct',
        'mode':'fixed_collection_queries_and_author_only' if collection_plan is not None else 'exploratory_known_detail_search_author_replies',
        'unique_post_identities':len({r['post_id'] for r in rows}),'text_versions':len(rows),'rejected_records':rejected,
        'primary_samples_per_operation':selected,'provider_timestamp_records':sum(bool(r['published_at']) for r in rows),
        'direct_parent_records':sum(bool(r['in_reply_to_status_id']) for r in rows),
        'explicit_159995_records':sum(r['explicit_159995_mention'] for r in rows),'quote_eligible_records':0,
        'metric_eligible_records':0,'model_calls':0,'corpus_advanced':False,'official_paid_API_calls':0,
        'pagination':'at_most_one_response_per_operation_not_complete_history', 'missing_counts':'null_not_zero',
        'credentials_exported':False,'raw_response_storage':'private_only','author_identity_status':'provider_handle_not_real_world_verification'}
    (out / 'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    return manifest
