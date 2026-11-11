const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const playerSource = fs.readFileSync(path.join(__dirname, '../frontend/podcast-player.js'), 'utf8');
const settleMicrotasks = () => new Promise(resolve => setImmediate(resolve));
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

function fixture(apiHandler) {
  const nodes = new Map(), apiCalls = [], mediaAssignments = [], plays = [], noteCaptures = [];
  const classes = () => ({ toggle() {} });
  const element = id => {
    if (!nodes.has(id)) nodes.set(id, {
      hidden: true, classList: classes(), textContent: '', value: '1',
      setAttribute() {}, removeAttribute() {},
    });
    return nodes.get(id);
  };
  const audio = element('podcast-audio');
  let audioSrc = '';
  Object.assign(audio, {
    paused: true, ended: false, currentTime: 0, duration: NaN,
    pause() { this.paused = true; },
    removeAttribute(name) { if (name === 'src') audioSrc = ''; },
    load() {}, addEventListener() {},
    play() {
      this.paused = false;
      const request = deferred();
      plays.push(request);
      return request.promise;
    },
  });
  Object.defineProperty(audio, 'src', {
    get: () => audioSrc,
    set: value => { audioSrc = value; mediaAssignments.push(value); },
  });
  const context = vm.createContext({
    window: { openNarrativeNote: value => noteCaptures.push(JSON.parse(JSON.stringify(value))) },
    $: element,
    document: { body: { classList: classes() }, addEventListener() {} },
    guarded: fn => fn,
    playbackReason: reason => reason,
    api: (endpoint, args) => {
      apiCalls.push({ endpoint, args });
      return apiHandler ? apiHandler(endpoint, args) : Promise.resolve({
        item_id: args.item_id, version_id: args.version_id,
        title: args.item_id, source_name: 'Isolated test podcast', can_play: true,
        media_url: 'https://audio.example.test/' + args.item_id + '.mp3',
        original_url: 'https://example.test/episodes/' + args.item_id,
      });
    },
  });
  vm.runInContext(playerSource, context, { filename: 'podcast-player.js' });
  return {
    nodes, audio, plays, apiCalls, mediaAssignments, noteCaptures,
    run: code => vm.runInContext(code, context),
    state: () => JSON.parse(vm.runInContext(`JSON.stringify({
      itemId:podcastDesk.item?.item_id||null, error:podcastDesk.error,
      loading:podcastDesk.loading, hidden:$('podcast-player').hidden
    })`, context)),
  };
}

test('initialization, display updates and folding do not acquire or play audio', () => {
  const f = fixture();
  f.run('updatePodcastPlayer()');
  f.nodes.get('podcast-collapse').onclick();
  f.nodes.get('podcast-mini-title').onclick();
  assert.equal(f.apiCalls.length, 0);
  assert.equal(f.mediaAssignments.length, 0);
  assert.equal(f.plays.length, 0);
  assert.equal(f.audio.src, '');
  assert.equal(f.state().hidden, true);
});

test('explicit play obtains exactly one saved address before starting audio', async () => {
  const f = fixture();
  const playback = f.run("playPodcast('episode-A','version-A')");
  await settleMicrotasks();
  assert.equal(f.apiCalls.length, 1);
  assert.equal(f.apiCalls[0].endpoint, '/api/subscriptions/playback');
  assert.equal(f.mediaAssignments.length, 1);
  assert.equal(f.plays.length, 1);
  assert.equal(f.state().itemId, 'episode-A');
  f.plays[0].resolve();
  await playback;
});

test('a late play rejection cannot reopen the player after close', async () => {
  const f = fixture();
  const playback = f.run("playPodcast('episode-A','version-A')");
  await settleMicrotasks();
  assert.equal(f.plays.length, 1);
  f.run('closePodcastPlayer()');
  f.plays[0].reject(new Error('Playback aborted by close'));
  await playback;
  assert.deepEqual(f.state(), { itemId: null, error: null, loading: false, hidden: true });
  assert.equal(f.audio.src, '');
});

test('an earlier episode play failure cannot corrupt the replacement episode', async () => {
  const f = fixture();
  const first = f.run("playPodcast('episode-A','version-A')");
  await settleMicrotasks();
  const second = f.run("playPodcast('episode-B','version-B')");
  await settleMicrotasks();
  assert.equal(f.plays.length, 2);
  f.plays[0].reject(new Error('Playback aborted by source switch'));
  await first;
  assert.deepEqual(f.state(), { itemId: 'episode-B', error: null, loading: false, hidden: false });
  assert.equal(f.audio.src, 'https://audio.example.test/episode-B.mp3');
  f.plays[1].resolve();
  await second;
});

test('an address response arriving after close cannot assign media or start playback', async () => {
  const address = deferred();
  const f = fixture(() => address.promise);
  const playback = f.run("playPodcast('episode-A','version-A')");
  f.run('closePodcastPlayer()');
  address.resolve({ item_id: 'episode-A', version_id: 'version-A', can_play: true,
    title: 'A', media_url: 'https://audio.example.test/episode-A.mp3' });
  await playback;
  assert.equal(f.mediaAssignments.length, 0);
  assert.equal(f.plays.length, 0);
  assert.deepEqual(f.state(), { itemId: null, error: null, loading: false, hidden: true });
});

test('podcast note buttons capture the actual position without pausing or acquiring media', async () => {
  const f = fixture();
  const playback = f.run("playPodcast('episode-A','version-A')");
  await settleMicrotasks();f.plays[0].resolve();await playback;
  f.audio.currentTime = 74.25;
  const calls = f.apiCalls.length, plays = f.plays.length;
  f.nodes.get('podcast-note').onclick();
  assert.deepEqual(f.noteCaptures[0], {kind:'podcast_note',selection:{kind:'subscription',id:'episode-A',version_id:'version-A'},playback_seconds:74.25,title:'episode-A'});
  assert.equal(f.apiCalls.length,calls);assert.equal(f.plays.length,plays);assert.equal(f.audio.paused,false);
  f.nodes.get('podcast-collapse').onclick();
  f.audio.currentTime = 78.5;f.nodes.get('podcast-mini-note').onclick();
  assert.equal(f.noteCaptures[1].playback_seconds,78.5);
  f.run('closePodcastPlayer()');f.nodes.get('podcast-note').onclick();
  assert.equal(f.noteCaptures.length,2);
});
