'use strict';
const podcastDesk={item:null,loading:false,error:null,serial:0,collapsed:false};
const podcastAudio=$('podcast-audio');
function podcastTime(value){const n=Number(value);if(!Number.isFinite(n)||n<0)return '--:--';const s=Math.floor(n);return (s>=3600?Math.floor(s/3600)+':':'')+String(Math.floor(s/60)%60).padStart(2,'0')+':'+String(s%60).padStart(2,'0')}
function updatePodcastPlayer(){
 const p=podcastDesk,a=podcastAudio,s=p.item;$('podcast-player').hidden=!s&&!p.loading&&!p.error;$('podcast-player').classList.toggle('is-collapsed',p.collapsed);
 document.body.classList.toggle('podcast-player-visible',Boolean(s||p.loading||p.error));
 document.body.classList.toggle('podcast-player-collapsed',p.collapsed&&Boolean(s||p.loading||p.error));
 $('podcast-title').textContent=s?.title||'播客播放器';$('podcast-source').textContent=s?.source_name||'我的订阅';
 const original=$('podcast-original');original.hidden=!s?.original_url;if(s?.original_url)original.href=s.original_url;else original.removeAttribute('href');
 $('podcast-message').textContent=p.error|| (p.loading?'正在读取已保存的节目音频地址…':a.ended?'本集播放结束':a.paused?'已暂停 · 点击播放收听':'正在播放');
 const playLabel=a.paused?'播放播客':'暂停播客';for(const id of ['podcast-toggle','podcast-mini-toggle']){const b=$(id);b.textContent=a.paused?'▶':'Ⅱ';b.disabled=!s||p.loading;b.setAttribute('aria-label',playLabel)}
 $('podcast-collapse').textContent=p.collapsed?'展开':'收纳';$('podcast-collapse').setAttribute('aria-label',p.collapsed?'展开播客播放器':'收纳播客播放器');$('podcast-collapse').setAttribute('aria-expanded',String(!p.collapsed));
 $('podcast-mini-title').textContent=s?.title||'播客播放器';$('podcast-clock').textContent=podcastTime(a.currentTime)+' / '+podcastTime(a.duration);
 const duration=Number.isFinite(a.duration)?a.duration:0;const seek=$('podcast-seek');seek.max=duration||1;seek.value=a.currentTime||0;seek.disabled=!duration;seek.setAttribute('aria-valuetext',podcastTime(a.currentTime)+'，共'+podcastTime(duration));
 for(const id of ['podcast-note','podcast-mini-note'])if($(id))$(id).disabled=!s||p.loading;
 $('podcast-speed').disabled=!s;$('podcast-back').disabled=!s||!duration;$('podcast-forward').disabled=!s||!duration;
}
function closePodcastPlayer(){podcastDesk.serial++;podcastAudio.pause();podcastAudio.removeAttribute('src');podcastAudio.load();podcastDesk.item=null;podcastDesk.error=null;podcastDesk.loading=false;podcastDesk.collapsed=false;updatePodcastPlayer()}
async function togglePodcast(){if(!podcastDesk.item)return;if(!podcastAudio.paused){podcastAudio.pause();return}const serial=podcastDesk.serial,item=podcastDesk.item;try{podcastDesk.error=null;await podcastAudio.play()}catch(e){if(serial!==podcastDesk.serial||item!==podcastDesk.item)return;podcastDesk.error=e.name==='NotAllowedError'?'音频已就绪，请再点一次播放。':'当前音频未能播放。可重试，或从节目原文页面收听。'}if(serial===podcastDesk.serial&&item===podcastDesk.item)updatePodcastPlayer()}
async function playPodcast(item_id,version_id){
 if(podcastDesk.item?.item_id===item_id&&podcastDesk.item?.version_id===version_id){podcastDesk.collapsed=false;updatePodcastPlayer();if(podcastAudio.paused)await togglePodcast();return}
 const serial=++podcastDesk.serial;podcastAudio.pause();podcastAudio.removeAttribute('src');podcastAudio.load();podcastDesk.item=null;podcastDesk.loading=true;podcastDesk.error=null;podcastDesk.collapsed=false;updatePodcastPlayer();
 try{const s=await api('/api/subscriptions/playback',{item_id,version_id});if(serial!==podcastDesk.serial)return;if(!s.can_play){podcastDesk.error=playbackReason(s.reason);return}podcastDesk.item=s;podcastAudio.src=s.media_url;podcastAudio.playbackRate=Number($('podcast-speed').value);podcastDesk.loading=false;await togglePodcast()}
 catch{if(serial===podcastDesk.serial)podcastDesk.error='无法读取此节目的音频地址，请保留RSS原文件后重试。'}
 finally{if(serial===podcastDesk.serial){podcastDesk.loading=false;updatePodcastPlayer()}}
}
document.addEventListener('click',guarded(async e=>{const p=e.target.closest('[data-podcast-play]');if(p){p.disabled=true;try{await playPodcast(p.dataset.podcastPlay,p.dataset.version);if($('dialog').open)$('dialog').close()}finally{if(p.isConnected)p.disabled=false}}}));
$('podcast-toggle').onclick=togglePodcast;$('podcast-mini-toggle').onclick=togglePodcast;
$('podcast-collapse').onclick=()=>{podcastDesk.collapsed=!podcastDesk.collapsed;updatePodcastPlayer()};
$('podcast-mini-title').onclick=()=>{podcastDesk.collapsed=false;updatePodcastPlayer()};
$('podcast-close').onclick=closePodcastPlayer;
function noteCurrentPodcast(){const item=podcastDesk.item;if(!item||podcastDesk.loading||typeof window.openNarrativeNote!=='function')return;window.openNarrativeNote({kind:'podcast_note',selection:{kind:'subscription',id:item.item_id,version_id:item.version_id},playback_seconds:Number.isFinite(podcastAudio.currentTime)?podcastAudio.currentTime:null,title:item.title})}
for(const id of ['podcast-note','podcast-mini-note'])if($(id))$(id).onclick=noteCurrentPodcast;
$('podcast-seek').oninput=e=>{if(Number.isFinite(podcastAudio.duration))podcastAudio.currentTime=Number(e.target.value);updatePodcastPlayer()};
$('podcast-speed').onchange=e=>{podcastAudio.playbackRate=Number(e.target.value)};
$('podcast-back').onclick=()=>{podcastAudio.currentTime=Math.max(0,podcastAudio.currentTime-15);updatePodcastPlayer()};
$('podcast-forward').onclick=()=>{podcastAudio.currentTime=Math.min(podcastAudio.duration,podcastAudio.currentTime+30);updatePodcastPlayer()};
for(const event of ['loadedmetadata','timeupdate','play','pause','ended','durationchange'])podcastAudio.addEventListener(event,updatePodcastPlayer);
podcastAudio.addEventListener('error',()=>{if(podcastDesk.item){podcastDesk.error='音频暂时不可用，可能是链接失效或格式不支持。可从节目原文页面收听。';updatePodcastPlayer()}});
updatePodcastPlayer();
