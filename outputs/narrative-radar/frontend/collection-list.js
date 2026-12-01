'use strict';
const collectionDesk={snapshot:null,taxonomy:null,history:null,viewRevision:null,loading:false,serial:0};
const sectorNewsDesk={opened:false,surface:'collection',catalogue:null,catalogueLoading:false,catalogueError:'',importing:false,importReceipt:null,sectorId:'semiconductor',plan:null,previewing:false,previewSerial:0,starting:false,startedPlans:new Map(),latestReadAttempts:new Set(),savedViews:new Map(),savedViewSerials:new Map(),run:null,view:null,viewLoading:false,error:'',serial:0,documentSerial:0,pollTimer:null,folds:new Set()};
const sectorNewsOnlineDesk={configuration:null,configurationLoading:false,configurationAttempted:false,configurationError:'',configurations:new Map(),profilePreparing:new Set(),profileErrors:new Map(),profilePolls:new Map(),attempts:new Map(),jobs:new Map(),activeBySector:new Map(),displayEpoch:0};
// Reading state is local to each immutable edition. Status polling only changes
// the toolbar/list; it must not replace a selected passage or a playing reader.
const sectorNewsReading={selected:new Map(),sectorRuns:new Map(),positions:new Map(),documents:new Map(),pending:new Map(),errors:new Map(),modes:new Map(),scrollBound:null};
const sectorNewsChannels={collections:new Map(),pending:new Map(),active:null,serial:0,filters:new Map(),topicChecks:new Map()};
const sectorNewsChannelLabels={authority:'证券报、公告与研报目录',xueqiu:'雪球讨论',x:'X讨论',weibo:'微博讨论',xiaohongshu:'小红书笔记与评论',subscriptions:'订阅材料',weixin_opencli:'微信公众号（OpenCLI）',weibo_opencli:'微博（OpenCLI）',xiaohongshu_opencli:'小红书（OpenCLI）',xueqiu_opencli:'雪球（OpenCLI）',twitter_opencli:'X / Twitter（OpenCLI）',zhihu_opencli:'知乎（OpenCLI）',zsxq_opencli:'知识星球（OpenCLI）'};
const sourceTypeLabels={official:'官方机构',fund_profile:'基金资料',securities_research:'证券研究',authority_media:'权威媒体',social:'社交平台',community:'投资社区',podcast:'播客',blog:'博客',newsletter:'Newsletter',other:'其他'};
const sourceContentLabels={announcement:'公告',report:'研报正文',news:'新闻',discussion:'讨论',research_metadata:'研报目录',RSS:'RSS订阅',rss:'RSS订阅',official_document:'官方文件',fund_profile:'基金背景'};
const sourceVerifyLabels={verified_original:'原始出处已核',provider_label_only:'聚合来源标签待核',metadata_only:'当前限于基础字段 / 目录',browser_required:'需浏览器或日期核验',unverified:'待核'};
const sourceAdapterLabels={profile:'基金与指数背景',official_documents:'官方文件入口',authority_news:'证券报新闻',research_report:'机构研报目录',social:'社交讨论',subscription_rss:'已订阅RSS快照'};
function acquisitionGuide(source){
  const a=source?.adapter||'authority_news',p=source?.settings?.platform;
  if(a==='profile')return {location:'东方财富基金资料页（fundf10.eastmoney.com）',method:'按ETF代码读取基金概况、跟踪指数和披露持仓；优先使用已保存快照。披露持仓保留报告期。'};
  if(a==='official_documents')return {location:'该ETF已有的基金公司公告和官方文件链接',method:'从已知官方链接和已保存文件提取入口与证据；未取得正文的文件只记目录，不自动搜索所有官方站点。'};
  if(a==='authority_news')return {location:'东方财富新闻检索（search-api-web.eastmoney.com）',method:'按ETF及行业关键词检索，再按指定证券报来源标签筛选。尝试读取正文，失败保留摘要和原因；原站归属另行核验。'};
  if(a==='research_report')return {location:'东方财富研报目录（reportapi.eastmoney.com）',method:'按行业关键词查询标题、机构、日期和报告入口；目录不等于已取得完整PDF。'};
  if(a==='subscription_rss')return {location:'我的订阅中选定的RSS已保存快照',method:'按ETF和行业关键词筛选已保存的订阅文字及日期，不在此自动刷新RSS、下载音频或转录播客。'};
  const names={xueqiu:'雪球（xueqiu.com）',x:'X（x.com）',weibo:'微博（m.weibo.cn）',xiaohongshu:'小红书（xiaohongshu.com）'};
  return {location:names[p]||'所选社交平台',method:p==='x'?'使用twscrape和本机已配置的X登录会话、已有代理，按ETF及行业关键词取帖子正文、时间及互动快照；排序不是全平台热榜。':p==='xueqiu'?'使用本机雪球登录配置，按ETF及行业关键词取讨论正文、时间及互动快照；登录跳转或受限时停止。':['weibo','xiaohongshu'].includes(p)?'当前停用后台采集；需浏览器读取文字并核验发布时间与编辑时间。小红书图片暂不处理。':'采集方式待核验。'};
}
function acquisitionFields(source){const g=acquisitionGuide(source);return `<div class="collection-acquisition"><p><b>采集来源 / 入口</b><span>${esc(source.source_location||g.location)}</span>${source.source_location?'':'<small class="muted">按当前接入方式说明；尚未自行填写</small>'}</p>${source.collection_note?`<p><b>采集方式说明（自填）</b><span class="collection-note-text">${esc(source.collection_note)}</span></p>`:''}<p><b>当前实际采集方式</b><span>${esc(g.location)}</span><span>${esc(g.method)}</span></p></div>`}
function sourceTags(source){const t=source.tags||{};return `<div class="collection-tags"><span>${esc(sourceTypeLabels[t.type]||t.type||'未分类')}</span><span>${esc(sourceContentLabels[t.content]||t.content||'内容待标')}</span>${(t.topics||[]).map(x=>`<span class="topic-tag">${esc(x)}</span>`).join('')}<span class="verification-tag">${esc(sourceVerifyLabels[t.verification]||t.verification||'待核')}</span></div>`}
function collectionVersionLabel(){const s=collectionDesk.snapshot;return s?`采集清单 v${s.revision} · ${(s.sources||[]).filter(x=>x.enabled).length}/${s.sources?.length||0} 已启用`:'读取采集清单…'}
async function loadCollectionList(revision=null){const serial=++collectionDesk.serial;collectionDesk.loading=true;try{const s=await api('/api/collection/list',revision===null?undefined:{revision});if(serial!==collectionDesk.serial)return;collectionDesk.snapshot=s.snapshot||s;collectionDesk.taxonomy=s.taxonomy||collectionDesk.taxonomy;collectionDesk.viewRevision=revision;if(page==='collection-list')render()}finally{if(serial===collectionDesk.serial)collectionDesk.loading=false}}
function renderCollectionList(){const s=collectionDesk.snapshot,sources=s?.sources||[],historical=collectionDesk.viewRevision!==null;return `<div class="page-head"><div><div class="eyebrow">FIXED COLLECTION LIST</div><h1>采集清单</h1><p>每批按清单的固定版本采集；调整下一批的入口，历史批次仍保留原清单、标签和检索范围。</p></div><div class="actions"><button data-collection-refresh>当前清单 ↻</button><button data-collection-history>历史版本</button><button data-source-gaps>未纳入信源</button><button data-collection-add class="primary" ${historical?'disabled':''}>＋ 添加信源</button></div></div><div class="collection-list-banner"><div><b>${esc(collectionVersionLabel())}</b><small>${historical?'历史清单只读；切回当前清单后编辑。':'来源入口、采集说明、启停和标签修改会生成新版本，正在运行的批次继续使用启动时的清单。'}</small></div><button data-page="etf-library">按清单初始化ETF →</button></div>${sectorNewsPanel()}<section class="surface collection-taxonomy"><div class="section-title"><h2>标签怎样使用</h2><span class="chip grey">来源标签与取样数据分开</span></div><div class="collection-taxonomy-grid"><article><b>来源类型</b><p>官方机构、权威媒体、证券研究、投资社区、播客、博客等，说明来自哪里。</p></article><article><b>主题范围</b><p>半导体、宏观、AI、政策等，可自定义多个主题，便于筛选与组织。</p></article><article><b>内容形式</b><p>基金背景、公告、新闻、研报正文或目录、讨论、RSS，说明取得什么。</p></article><article><b>核验状态</b><p>系统根据接入证据标记：原站已核、聚合标签待核、仅目录、需浏览器核验等。</p></article></div><p class="small muted">评论、赞、转发、展示数及观察时间另行保存；“请求Top / 评论排序”与“平台热榜已验证”也分别记录。用户标签不会把材料升级为已核原文或已成立叙事。</p></section><div class="collection-source-cards">${sources.map(source=>`<article class="surface collection-source-card"><div class="section-title"><div><small>${esc(sourceAdapterLabels[source.adapter]||source.adapter)}</small><h2>${esc(source.label)}</h2></div><label class="collection-switch"><input type="checkbox" data-collection-enable="${esc(source.id)}" ${source.enabled?'checked':''} ${historical||source.tags?.verification==='browser_required'?'disabled':''}>${source.enabled?'启用':'停用'}</label></div>${sourceTags(source)}${acquisitionFields(source)}<div class="actions"><button data-collection-edit="${esc(source.id)}" ${historical?'disabled':''}>编辑信源 / 采集方式</button><button data-collection-remove="${esc(source.id)}" ${historical?'disabled':''}>移出清单</button></div></article>`).join('')||'<div class="empty">清单为空；可添加已支持的信源入口。</div>'}</div>`}
function sourceForm(source,adding=false){const t=source?.tags||{},types=Object.entries(sourceTypeLabels),contents=Object.entries(sourceContentLabels).filter(([k])=>k!=='rss');return `<form id="collection-source-form">${adding?`<label>接入方式<select id="collection-adapter"><option value="authority_news">证券报新闻</option><option value="social">社交讨论</option><option value="profile">基金与指数背景</option><option value="official_documents">官方文件入口</option><option value="research_report">机构研报目录</option><option value="subscription_rss">已有RSS订阅快照</option></select></label><label id="collection-setting-label">指定来源<select id="collection-setting"><option value="中国证券报">中国证券报</option><option value="上海证券报">上海证券报</option><option value="证券时报">证券时报</option><option value="证券日报">证券日报</option></select></label>`:''}<label>信源名称<input id="collection-label" maxlength="80" required value="${esc(source?.label||'')}"></label><label>采集来源 / 入口<input id="collection-location" maxlength="500" placeholder="网址、RSS链接、栏目或作者入口（可选）" value="${esc(source?.source_location||'')}"></label><label>采集方式说明<textarea id="collection-note" maxlength="600" rows="3" placeholder="简要说明取哪些内容、检索关键词、是否需登录、日期处理等（可选）">${esc(source?.collection_note||'')}</textarea></label><div id="collection-acquisition-guide" class="collection-guide"><b>当前实际采集方式</b><p>${esc(acquisitionGuide(source).location)}</p><p>${esc(acquisitionGuide(source).method)}</p></div><p class="small muted">上面两项随清单版本保存；填写新网址不会自动接通采集。新增RSS请先在“我的订阅”添加。不要填写登录Cookie、密码或请求头。</p><div class="field-grid"><label>来源类型<select id="collection-type">${types.map(([k,label])=>`<option value="${k}" ${t.type===k?'selected':''}>${label}</option>`).join('')}</select></label><label>内容形式<select id="collection-content">${contents.map(([k,label])=>`<option value="${k}" ${t.content===k?'selected':''}>${label}</option>`).join('')}</select></label></div><label>主题标签<input id="collection-topics" maxlength="250" placeholder="用逗号分隔，如：半导体，AI，政策" value="${esc((t.topics||[]).join('，'))}"></label><label class="collection-switch"><input type="checkbox" id="collection-source-enabled" ${source?.enabled!==false?'checked':''} ${source?.tags?.verification==='browser_required'?'disabled':''}>加入后启用</label><p class="small muted">核验状态由系统维护，不能用标签手动升级。未验证的微博、小红书入口保留停用。</p><button class="primary">${adding?'加入固定清单':'保存并生成新版本'}</button></form>`}
async function editCollectionSource(source,adding=false){if(collectionDesk.viewRevision!==null)return;const formRevision=collectionDesk.snapshot.revision;let subs=[];if(adding)subs=(await api('/api/subscriptions')).sources||[];modal(adding?'添加采集信源':'编辑信源与采集方式',sourceForm(source,adding));let autoLabel='';const enableSetting=()=>{const blocked=$('collection-adapter')?.value==='social'&&['weibo','xiaohongshu'].includes($('collection-setting').value);$('collection-source-enabled').disabled=blocked;if(blocked)$('collection-source-enabled').checked=false;const adapter=$('collection-adapter')?.value;if(adapter){const label=['profile','official_documents','research_report'].includes(adapter)?sourceAdapterLabels[adapter]:$('collection-setting').selectedOptions[0]?.textContent||sourceAdapterLabels[adapter];if(!$('collection-label').value||$('collection-label').value===autoLabel)$('collection-label').value=label;autoLabel=label;const guide=acquisitionGuide({adapter,settings:{platform:$('collection-setting').value}});$('collection-acquisition-guide').innerHTML=`<b>当前实际采集方式</b><p>${esc(guide.location)}</p><p>${esc(guide.method)}</p>`}};const choices=()=>{const adapter=$('collection-adapter').value,select=$('collection-setting'),label=$('collection-setting-label');label.hidden=['profile','official_documents','research_report'].includes(adapter);select.innerHTML=adapter==='authority_news'?['中国证券报','上海证券报','证券时报','证券日报'].map(s=>`<option>${s}</option>`).join(''):adapter==='social'?[['xueqiu','雪球'],['x','X'],['weibo','微博 · 未验证'],['xiaohongshu','小红书 · 未验证']].map(([id,label])=>`<option value="${id}">${label}</option>`).join(''):subs.map(s=>`<option value="${esc(s.source_id)}">${esc(s.name||s.title||s.source_id)}</option>`).join('');enableSetting();select.onchange=enableSetting;$('collection-type').value=adapter==='social'?'community':adapter==='authority_news'?'authority_media':adapter==='research_report'?'securities_research':adapter==='profile'?'fund_profile':adapter==='subscription_rss'?'podcast':'official';$('collection-content').value=adapter==='social'?'discussion':adapter==='authority_news'?'news':adapter==='research_report'?'research_metadata':adapter==='profile'?'fund_profile':adapter==='subscription_rss'?'RSS':'official_document'};if(adding){$('collection-adapter').onchange=choices;choices()}
  $('collection-source-form').onsubmit=guarded(async e=>{e.preventDefault();if(collectionDesk.viewRevision!==null||collectionDesk.snapshot.revision!==formRevision)throw Error('清单已改变，请关闭后重新打开表单。');const tags={type:$('collection-type').value,content:$('collection-content').value,topics:$('collection-topics').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean)},changes={label:$('collection-label').value.trim(),source_location:$('collection-location').value.trim(),collection_note:$('collection-note').value.trim(),enabled:$('collection-source-enabled').checked,tags};const expected_revision=formRevision;if(adding){const adapter=$('collection-adapter').value,setting=$('collection-setting').value,settings=adapter==='authority_news'?{media_name:setting}:adapter==='social'?{platform:setting}:adapter==='subscription_rss'?{source_id:setting}:{};await api('/api/collection/add',{source:{...changes,adapter,settings},expected_revision})}else await api('/api/collection/update',{id:source.id,changes,expected_revision});$('dialog').close();await loadCollectionList();notice('清单新版本已保存；正在运行的批次继续使用原版本。')})}
document.addEventListener('click',guarded(async e=>{if(e.target.closest('[data-collection-refresh]')){await loadCollectionList();return}if(e.target.closest('[data-collection-add]')){if(collectionDesk.viewRevision!==null)return;await editCollectionSource(null,true);return}const edit=e.target.closest('[data-collection-edit]');if(edit){if(collectionDesk.viewRevision!==null)return;const s=collectionDesk.snapshot.sources.find(s=>s.id===edit.dataset.collectionEdit);if(s)await editCollectionSource(s);return}const remove=e.target.closest('[data-collection-remove]');if(remove){if(collectionDesk.viewRevision!==null)return;await api('/api/collection/remove',{id:remove.dataset.collectionRemove,expected_revision:collectionDesk.snapshot.revision});await loadCollectionList();notice('已移出下一批采集清单；历史批次保留原版本。');return}const history=e.target.closest('[data-collection-history]');if(history){const r=await api('/api/collection/history');collectionDesk.history=r.items||r.history||[];modal('采集清单历史版本',collectionDesk.history.map(h=>`<p class="collection-history"><span>v${h.revision} · ${fmt(h.created_at||h.recorded_at)}</span><button data-collection-version="${h.revision}">只读查看</button></p>`).join('')||'<p>暂无历史记录。</p>');return}const version=e.target.closest('[data-collection-version]');if(version){$('dialog').close();await loadCollectionList(Number(version.dataset.collectionVersion))}}));
document.addEventListener('DOMContentLoaded',guarded(()=>loadCollectionList()),{once:true});

document.addEventListener('change',guarded(async e=>{const id=e.target.dataset?.collectionEnable;if(!id||collectionDesk.viewRevision!==null)return;const value=e.target.checked;try{await api('/api/collection/update',{id,changes:{enabled:value},expected_revision:collectionDesk.snapshot.revision});await loadCollectionList();notice('启用状态已保存为新清单版本。')}catch(err){e.target.checked=!value;throw err}}));

// Read-only comparison with prior actual material and the pinned toolkit.
document.addEventListener('click',guarded(async e=>{if(!e.target.closest('[data-source-gaps]'))return;const a=await api('/api/collection/gaps');modal('还有哪些信源未纳入清单',`<p class="notice">截至 ${esc(a.audited_at)} 的材料核对；当前清单 v${a.current_collection_revision}。这里只比较覆盖，没有自动新增或采集。</p><h3>前期已有材料</h3><div class="source-gap-table">${a.existing_material_sources.map(s=>`<p><b>${esc(s.name)}</b> · ${s.sample_count} 篇来源标签 / 已采文字 · ${s.currently_selected_exact_label?'当前已选':'当前未选'}${s.alias_candidate_of?' · '+esc(s.alias_candidate_of)+'的别名候选，归属待核':''}</p>`).join('')}</div><p class="small muted">以上主要是东方财富转载的来源标签，未表示各原站接入已通过。四报不同别名也会影响精确筛选覆盖。</p><h3>个人订阅</h3>${a.personal_sources.map(s=>`<p><b>${esc(s.name)}</b> · ${s.saved_items} 条已存 · ${s.currently_selected?'当前已选':s.state==='formal_subscription_saved_but_not_selected'?'正式订阅，尚未选入':s.state==='isolated_RSS_probe_success_not_formal_subscription'?'隔离试采成功，未成为正式订阅':'此前试采失败，未再验证'}</p>`).join('')}<h3>工具包提及、尚待接入</h3>${a.toolkit_groups.map(g=>`<p><b>${esc(g.category)}</b>：${esc(g.names.join('、'))}</p>`).join('')}<p class="small muted">能力说明不是本项目端点实测结果。${link(a.toolkit_reference,'查看固定版本说明')}</p><h3>此前单独提过</h3><p>旧雪球与X固定作者尚未作为独立清单项；公众号/WeRSS还没有真实文章入库；Tushare新闻当时凭证或权限未验证。微博、小红书已在清单但停用。</p><p class="small muted">建议先选择已有订阅、核媒体别名，再逐个验证新媒体、公司公告、互动问答和官方宏观来源。新增来源不自动成为可比叙事指标分母。</p>`)}));

// Sector discovery has its own candidate registry and immutable execution plans.
// Opening, importing and previewing never run a publisher collection or a model.
function sectorNewsCount(value){return Number.isFinite(value)&&value>=0?String(value):'未核清'}
function sectorNewsList(value){return Array.isArray(value)?value:[]}
function sectorNewsRunId(value){return value?.run_id||''}
function sectorNewsPlanId(value){return value?.plan_id||''}
function sectorNewsStatus(value){return ({queued:'等待执行',running:'采集中',completed:'任务已结束',partial:'部分完成',failed:'采集失败',interrupted:'已中断',pending:'待执行',candidate:'候选未启用',approved:'已批准路由',missing:'未取得',in_window:'在时间窗内',outside_window:'时间窗外，仍保留',unknown:'日期或时间窗待核'})[value]||value||'未知'}
function sectorNewsRunning(value){return ['queued','running'].includes(value?.status)}
function sectorNewsSafeLink(url,label='来源页面 ↗'){
  if(typeof url!=='string'||!url.trim())return '';
  const trimmed=url.trim();
  if(typeof URL==='function'){
    try{const parsed=new URL(trimmed);if(!['https:','http:'].includes(parsed.protocol)||parsed.username||parsed.password)return '';return `<a href="${esc(parsed.href)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`}catch{return ''}
  }
  if(!/^https?:\/\/[^\s/@?#]+(?:[:/?#][^\s]*)?$/i.test(trimmed))return '';
  const authority=trimmed.replace(/^https?:\/\//i,'').split(/[/?#]/)[0];
  if(authority.includes('@'))return '';
  return `<a href="${esc(trimmed)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
}
function sectorNewsChannelJobs(){return [...sectorNewsOnlineDesk.jobs.values()].map(entry=>entry.job).concat([...sectorNewsOnlineDesk.configurations.values()].map(entry=>entry.configuration?.latest_job)).filter(job=>sectorNewsOnlineValidJob(job))}
function sectorNewsChannelAvailable(job){return sectorNewsOnlineValidJob(job)&&!sectorNewsOnlineRunning(job)&&job.channel_collection?.available===true}
function sectorNewsChannelButton(job){return sectorNewsChannelAvailable(job)?`<button data-sector-channel-materials="${esc(job.job_id)}" aria-haspopup="dialog">社交讨论与订阅材料 →</button>`:''}
function sectorNewsChannelOverviewButton(){const job=sectorNewsChannelJobs().find(job=>job.sector_id===sectorNewsDesk.sectorId&&job.run_id===sectorNewsDesk.run?.run_id&&sectorNewsChannelAvailable(job));return sectorNewsChannelButton(job)}
function sectorNewsChannelClock(value){return sectorNewsDay(value)?`${esc(sectorNewsClock(value))}（北京时间）`:typeof value==='string'&&value?`${esc(value)}（日期精度或时区待核）`:'未取得'}
function sectorNewsChannelMethodStatus(method){
  if(['xueqiu','xueqiu_opencli'].includes(method?.id)&&sectorNewsList(method.source_receipts).some(row=>row.status==='blocked_previous_refusal'))return '此前出现登录跳转或访问拒绝，本轮未重试；需检查并刷新本机登录会话';
  if(method?.id==='subscriptions'&&method.returned===0&&method.status==='verified_empty_bounded_sample')return '未找到同时满足本期发布日期与检索词的已存条目；不代表订阅源没有更新';
  return ({completed:'本次已读取',partial:'本次部分读取',failed:'本次未读完',not_selected:'原清单未选择此来源',captured_bounded_supplement:'已保存本轮有界补充样本',verified_empty_bounded_sample:'本次有界检索返回空样本',not_collected_or_unavailable:'本次未采集或来源不可用',no_eligible_subscriptions:'没有允许简报的已存订阅',blocked_profile_unavailable:'ETF基础资料尚缺',no_compatible_literal_queries:'本轮没有适配此方式的原始检索词',manual_required:'等待人工获取',needs_browser_collection:'需已登录浏览器人工获取',browser_required:'需已登录浏览器人工获取',execution_disabled:'本次执行已停用',worker_timeout:'本次读取超时，未自动重试',isolated_runtime_unavailable:'采集环境尚缺',worker_or_provenance_failed:'读取或原文核验未通过',not_configured:'登录配置尚缺',unavailable:'当前不可用',saved_only:'仅已存版本',available_not_tested:'已有方式，本轮尚未核验',not_run:'本次未执行',skipped:'本次跳过',empty:'本次未命中材料',blocked_previous_refusal:'此前出现登录跳转或访问拒绝，本轮未重试；需检查并刷新本机登录会话',ok:'本次入口读取完成，仍受本轮范围限制',metadata_only:'仅取得目录信息，未取得原文正文',no_selected_publishers_in_bounded_results:'本轮有限结果未命中所选媒体，不代表该媒体没有发布相关资讯',saved_subscription_snapshot_not_refreshed:'读取已存订阅版本，本流程未刷新RSS',current_provider_index_postfiltered_not_complete_historical_day:'按本期日期筛选当前索引结果，不代表该日历史全量',verified_empty:'本次检索返回空结果（verified_empty）',opencli_unavailable:'本机未检测到 OpenCLI（opencli_unavailable）',opencli_browser_unavailable:'OpenCLI 守护进程或浏览器扩展未连接（opencli_browser_unavailable）',auth_required:'来源要求登录，本轮已停止（auth_required）',access_denied:'来源拒绝访问或要求验证，本轮已停止（access_denied）',rate_limited:'来源限流，本轮已停止（rate_limited）',timeout:'OpenCLI 调用超时，未自动重试（timeout）',response_too_large:'响应超过 2MB 上限（response_too_large）',schema_error:'OpenCLI 响应结构与预期不符（schema_error）',opencli_error:'OpenCLI 读取失败，未自动重试（opencli_error）',skipped_after_previous_refusal:'同轮前序请求已停止，本项跳过（skipped_after_previous_refusal）',no_daily_discussion_passed_heat_and_date:'今日有界检索未命中同时通过互动门槛与本期日期的讨论（no_daily_discussion_passed_heat_and_date）'})[method?.status]||String(method?.message||method?.status||'状态待核');
}
function sectorNewsChannelSourceReceipts(method){
  const rows=sectorNewsList(method.source_receipts),count=value=>Number.isSafeInteger(value)&&value>=0?String(value):'未取得',status=code=>({bounded_query_selection_not_complete_coverage:'只执行预算内检索词，未完整覆盖',bounded_query_selection_not_platform_hot_list:'只执行预算内检索词，不代表平台热榜',saved_subscription_database_unavailable:'已存订阅数据库暂不可读',saved_subscription_source_unavailable:'已存订阅来源暂不可读',subscription_permission_changed:'订阅用途权限已改变，本轮跳过',sdk_candidates_not_original_bodies:'仅取得工具包候选，未取得原文正文',no_selected_publisher_in_sdk_candidates:'工具包候选未命中所选媒体',akshare_candidate_acquisition_failed_no_retry:'工具包候选采集失败，未重试'})[code]||sectorNewsChannelMethodStatus({status:code});
  return rows.length?`<details class="news-channel-receipts"><summary>来源执行与预算记录 · ${rows.length}</summary>${rows.map(row=>`<div><p><b>${esc(row.source_id||'来源入口')}</b> · ${esc(status(row.status))}</p>${row.query?`<p>检索词：${esc(row.query)}</p>`:''}<p>返回 ${esc(count(row.returned))} · 请求 ${esc(count(row.attempted))}；本条回执不代表完整覆盖。</p>${row.status==='saved_subscription_snapshot_not_refreshed'&&row.returned===0?'<p>未找到同时满足本期发布日期与检索词的已存订阅条目；不代表源站没有更新或平台没有相关讨论。</p>':''}${sectorNewsList(row.query_ids).length?`<p>本轮选用检索词：${row.query_ids.map(id=>esc(id)).join('、')}</p>`:''}${sectorNewsList(row.unqueried_query_ids).length?`<p>预算内未执行：${row.unqueried_query_ids.map(id=>esc(id)).join('、')}</p>`:''}${row.sort_requested?`<p>请求排序：${esc(row.sort_requested)}；${row.provider_sort_verified===true?'接口排序字段已核，仍不等于平台热榜':'实际排序尚未独立核验'}。</p>`:''}</div>`).join('')}</details>`:'';
}
function sectorNewsChannelPublicationStatus(material){return ({published_in_day:'接口报告发布时间在本期范围，来源事实尚待核验',publication_pending:'发布时间尚待核验',outside_day:'发布时间在本期之外，保留历史材料'})[material.publication_status]||String(material.publication_status||'尚待核验')}
function sectorNewsChannelPublicationClock(material){return material.published_at?sectorNewsChannelClock(material.published_at):typeof material.published_date==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(material.published_date)?`${esc(material.published_date)}（仅日精度，具体时间尚待核验）`:'未取得'}
const sectorNewsChannelHeatCountLabels={comments:'评论／回复',likes:'点赞',reposts:'转发'};
function sectorNewsChannelSocial(material){return ['xueqiu','x','weibo','xiaohongshu','weibo_opencli','xiaohongshu_opencli','xueqiu_opencli','twitter_opencli','zhihu_opencli','zsxq_opencli'].includes(material.method_id)}
function sectorNewsChannelHeatCount(value){return Number.isSafeInteger(value)&&value>=0?String(value):'未取得'}
function sectorNewsChannelHeatThresholds(policy,method){const key=({xueqiu:'xueqiu',x:'x',xueqiu_opencli:'xueqiu',twitter_opencli:'x'})[method];const thresholds=key?policy?.platforms?.[key]:null;return thresholds&&Object.keys(sectorNewsChannelHeatCountLabels).every(k=>Number.isSafeInteger(thresholds[k])&&thresholds[k]>0)?thresholds:null}
function sectorNewsChannelHeatMatches(material,thresholds){return Object.entries(sectorNewsChannelHeatCountLabels).filter(([key])=>Number.isSafeInteger(material.engagement?.[key])&&material.engagement[key]>=thresholds[key]).map(([key,label])=>`${label} ${material.engagement[key]} ≥ ${thresholds[key]}`)}
function sectorNewsChannelHeatHTML(material,policy){
  if(!sectorNewsChannelSocial(material))return '';
  const thresholds=sectorNewsChannelHeatThresholds(policy,material.method_id),matches=thresholds?sectorNewsChannelHeatMatches(material,thresholds):[],status=!policy?'旧批次未应用本次热度门槛':!thresholds?'本轮尚未配置该平台的互动门槛':material.heat_status==='passed'&&matches.length?'达到本轮互动门槛':'互动门槛未通过，不能视为入选讨论';
  return `<aside class="news-channel-heat"><b>${esc(status)}</b><dl class="news-channel-times">${Object.entries(sectorNewsChannelHeatCountLabels).map(([key,label])=>`<dt>${label}</dt><dd>${sectorNewsChannelHeatCount(material.engagement?.[key])}</dd>`).join('')}<dt>互动观察</dt><dd>${sectorNewsChannelClock(Object.hasOwn(material,'heat_captured_at')?material.heat_captured_at:material.captured_at)}</dd>${matches.length?`<dt>达标项</dt><dd>${matches.map(item=>esc(item)).join('；')}</dd>`:''}</dl><p class="small muted">平台原始互动数，采集后可能变化；不相加成跨平台热度，不代表平台热榜、情绪或论文指标。</p></aside>`;
}
function sectorNewsChannelHeatPolicyHTML(collection,materials){
  const policy=collection.heat_policy,platforms=['xueqiu','x'].filter(id=>sectorNewsChannelHeatThresholds(policy,id));
  if(!policy)return materials.some(sectorNewsChannelSocial)?'<p class="news-channel-heat-legacy">旧批次未应用本次热度门槛；下方既有社交材料不算本轮达标讨论。</p>':'';
  return `<aside class="news-channel-heat-policy"><b>社交讨论门槛 · 任一项达标且发表于本期</b><ul>${platforms.map(id=>`<li>${id==='x'?'X':'雪球'}：${Object.entries(sectorNewsChannelHeatCountLabels).map(([key,label])=>`${label} ≥ ${policy.platforms[id][key]}`).join('，或')}</li>`).join('')}</ul><p>各平台分别按采集时点筛选；缺失不是0，不合并成热度指数。此为用户确认的产品筛选规则，不是平台热榜、情绪或论文指标；官方新闻与RSS不应用此门槛。</p></aside>`;
}
function sectorNewsChannelHeatExclusionsHTML(collection,filter){
  const rows=sectorNewsList(collection.heat_exclusions).filter(row=>filter==='all'||row.method_id===filter),reason={below_heat_threshold:'互动数未达到任一门槛',heat_counts_missing:'所需互动数缺失，不能确认达标',publication_not_in_day:'发布时间不在本期，或尚未核清'};
  return rows.length?`<details class="news-channel-heat-exclusions"><summary>未入选社交候选 · ${rows.length}</summary><p class="small muted">这里只展示候选元数据及排除原因，原候选保留在本次私有采集记录中；未提供正文阅读入口。</p>${rows.map(row=>`<article><h3>${esc(row.title||'未命名候选')}</h3><p>${esc(sectorNewsChannelLabels[row.method_id]||'社交来源')} · ${esc(row.source_name||'作者未取得')} · ${sectorNewsSafeLink(row.url,'打开来源 ↗')}</p><p><b>${esc(reason[row.reason]||'入选条件尚未通过')}</b></p><dl class="news-channel-times"><dt>来源发布</dt><dd>${sectorNewsChannelPublicationClock(row)}</dd><dt>编辑日期</dt><dd>${sectorNewsChannelClock(row.edited_at)}</dd><dt>日期状态</dt><dd>${esc(sectorNewsChannelPublicationStatus(row))}</dd>${Object.entries(sectorNewsChannelHeatCountLabels).map(([key,label])=>`<dt>${label}</dt><dd>${sectorNewsChannelHeatCount(row.engagement?.[key])}</dd>`).join('')}<dt>互动观察</dt><dd>${sectorNewsChannelClock(row.heat_captured_at)}</dd></dl></article>`).join('')}</details>`:'';
}
function sectorNewsChannelTopicText(value){return String(value||'').normalize('NFKC').toLowerCase().replace(/ß/g,'ss').replace(/ς/g,'σ')}
function sectorNewsChannelTopicMaterial(material,collection){return sectorNewsChannelSocial(material)&&!!sectorNewsChannelHeatThresholds(collection.heat_policy,material.method_id)&&material.heat_status==='passed'}
async function sectorNewsChannelCheckTopics(jobId,collection){
  const social=collection.materials.filter(material=>sectorNewsChannelTopicMaterial(material,collection));if(!social.length)return;
  const unavailable=reason=>sectorNewsChannels.topicChecks.set(jobId,{state:'unavailable',reason,heatQualified:social.length});
  if(!/^[a-f0-9]{64}$/.test(collection.configuration_hash||'')){unavailable('本批没有可对照的冻结检索词身份，正文关联尚未核验；未排除任何材料。');return}
  try{
    const result=await api('/api/sector-news/settings?sector_id='+encodeURIComponent(collection.sector_id)),view=result.settings||result,frozen=view.frozen_channels;
    if(view.sector_id!==collection.sector_id||frozen?.sha256!==collection.configuration_hash){unavailable('当前检索设置与本批冻结版本不同，正文关联尚未核验；未用新检索词排除旧材料。');return}
    const queries=sectorNewsList(frozen.queries).filter(query=>query?.enabled===true&&typeof query.text==='string'&&query.text.trim()).map(query=>({text:query.text,tokens:sectorNewsChannelTopicText(query.text).trim().split(/\s+/u)}));
    if(!queries.length){unavailable('本批冻结设置没有可用检索词，正文关联尚未核验；未排除任何材料。');return}
    const byId=new Map();for(const material of social){const text=sectorNewsChannelTopicText(`${material.title||''}\n${material.body||''}`),matched=queries.filter(query=>query.tokens.every(token=>text.includes(token))).map(query=>query.text);byId.set(material.id,{status:matched.length?'keyword_match':'topic_link_pending',matchedQueries:matched})}
    const subscriptionSources=Array.isArray(frozen.subscription_sources)?frozen.subscription_sources.filter(row=>row&&row.active===true&&row.use_brief===true&&typeof row.name==='string'&&['wechat','podcast','blog','newsletter','other'].includes(row.kind)).map(row=>({name:row.name,kind:row.kind})):null;
    const matchedCount=[...byId.values()].filter(row=>row.status==='keyword_match').length;sectorNewsChannels.topicChecks.set(jobId,{state:'checked_frozen_keywords',configurationHash:collection.configuration_hash,byId,heatQualified:social.length,matchedCount,pendingCount:social.length-matchedCount,subscriptionSources});
  }catch(error){unavailable('本地冻结检索词暂不可读，正文关联尚未核验；未排除任何材料，也未调用模型。')}
}
function sectorNewsChannelTopicSummaryHTML(check){
  if(!check)return '';
  if(check.state!=='checked_frozen_keywords')return `<p class="news-channel-topic-note">${esc(check.reason)}</p>`;
  return `<aside class="news-channel-topic-note"><b>原热度与日窗达标 ${check.heatQualified} 条 · 正文关键词匹配 ${check.matchedCount} 条 · 正文关联待核 ${check.pendingCount} 条</b><p>仅用本批同版本冻结检索词与标题、已存正文作字面匹配：单条检索词按空白分词后全部命中，多条检索词命中任一条即可；统一NFKC字符与大小写。中文短语不拆字，不推断语义。匹配不代表事实已核、AI语义复核或已验证ETF暴露；原始材料、哈希与采集计数保留。</p></aside>`;
}
function sectorNewsChannelTopicPendingHTML(materials,policy,check,filter){
  if(check?.state!=='checked_frozen_keywords')return '';
  const rows=materials.filter(material=>(filter==='all'||material.method_id===filter)&&check.byId.get(material.id)?.status==='topic_link_pending');
  return rows.length?`<details class="news-channel-topic-pending"><summary>热度达标、正文关联待核 · ${rows.length}</summary><p class="small muted">标题及已存正文没有匹配本批冻结检索词，暂不列入默认讨论组。可能是转帖上文或检索上下文命中；这里不推断语义关系。原始全文与互动记录仍可展开阅读。</p>${rows.map(material=>sectorNewsChannelMaterialHTML(material,policy,check.byId.get(material.id))).join('')}</details>`:'';
}
function sectorNewsChannelSubscriptionScopeHTML(check){
  if(check?.state!=='checked_frozen_keywords'||!Array.isArray(check.subscriptionSources))return '';
  const names={wechat:'公众号',podcast:'播客',blog:'博客',newsletter:'Newsletter',other:'其他订阅'},rows=check.subscriptionSources,missing=['wechat','blog','newsletter'].filter(kind=>!rows.some(row=>row.kind===kind));
  return `<div class="news-channel-subscription-scope"><p>${rows.length?`本批冻结订阅范围：${rows.map(row=>`${esc(row.name)}（${names[row.kind]}）`).join('、')}。`:'本批冻结设置没有选入允许简报的订阅。'}读取已存版本，不据此声称刚刚刷新全部RSS。</p>${missing.length?`<p class="small muted">本批范围未包含${missing.map(kind=>names[kind]).join('、')}；不代表用户没有这些订阅。</p>`:''}</div>`;
}
function sectorNewsChannelMaterialHTML(material,policy,topic){
  const label=sectorNewsChannelLabels[material.method_id]||material.method_id,publication=material.published_at||material.published_date?`来源报告的发布日期 · ${sectorNewsChannelPublicationClock(material)}`:'发布日期未取得，不能称为当日新发布',reportedClock=!material.published_at&&typeof material.published_at_reported==='string'&&material.published_at_reported?`<dt>接口原始报时</dt><dd>${esc(material.published_at_reported)}（精度或时区待核）</dd>`:'',excerpt=!material.body&&typeof material.search_excerpt==='string'&&material.search_excerpt.trim()?`<p class="small muted">检索摘要（未取得正文）：${esc(material.search_excerpt)}</p>`:'';
  return `<details class="news-channel-material"${topic?` data-topic-link-status="${topic.status}"`:''}><summary><b>${esc(material.title||'未命名材料')}</b><small>${esc(label)} · ${esc(material.source_name||material.publisher_reported||'来源待核')} · ${publication}</small></summary>${topic?`<p class="news-channel-topic-note">${topic.status==='keyword_match'?`标题／正文关键词匹配：${topic.matchedQueries.map(query=>esc(query)).join('；')}。仅为字面命中，事实与ETF联系仍待核。`:'热度达标、正文关联待核；未匹配同版本冻结检索词。'}</p>`:''}<p>${sectorNewsSafeLink(material.url,'打开来源 ↗')}</p><dl class="news-channel-times"><dt>发布日期</dt><dd>${sectorNewsChannelPublicationClock(material)}</dd>${reportedClock}<dt>编辑日期</dt><dd>${sectorNewsChannelClock(material.edited_at)}</dd><dt>本次采集</dt><dd>${sectorNewsChannelClock(material.captured_at)}</dd><dt>项目可得</dt><dd>${sectorNewsChannelClock(material.available_at)}</dd><dt>日期状态</dt><dd>${esc(sectorNewsChannelPublicationStatus(material))}</dd><dt>文字状态</dt><dd>${material.body_complete===true?'接口报告文字完整，来源事实仍待核':'已存文字，整篇完整性待核'}</dd></dl>${sectorNewsChannelHeatHTML(material,policy)}${material.method_id==='subscriptions'?'<p class="small muted">订阅已存版本；节目简介或RSS文字不等于播客逐字稿，未自动下载或转录音频。</p>':''}${material.duplicate_of?'<p class="small muted">与本批另一条材料文字相同，保留独立来源，勿重复计数。</p>':''}${material.body?`<div class="news-channel-body" aria-label="已保存补充文字">${esc(material.body)}</div>`:`<p class="small muted">正文未取得，保留线索与时间缺口。</p>${excerpt}`}</details>`;
}
function sectorNewsChannelRender(jobId,collection){
  const filter=sectorNewsChannels.filters.get(jobId)||'all',methods=sectorNewsList(collection.methods),materials=sectorNewsList(collection.materials),check=sectorNewsChannels.topicChecks.get(jobId),visible=check?.state==='checked_frozen_keywords'?materials.filter(material=>check.byId.get(material.id)?.status!=='topic_link_pending'):materials,selected=filter==='all'?visible:visible.filter(material=>material.method_id===filter),matching=filter==='all'?methods:methods.filter(method=>method.id===filter||method.method_id===filter),ids=[...new Set([...methods.map(method=>method.id||method.method_id),...materials.map(material=>material.method_id)])].filter(id=>Object.hasOwn(sectorNewsChannelLabels,id));
  return `<div id="sector-news-channel-library" class="news-channel-library" data-channel-job="${esc(jobId)}"><p>${esc(collection.day||'本期')} · 多源补充材料。这里保留社交观点、订阅文字及其他入口材料，与已核日期的主日报分开展示；未自动提取情绪、认证热度或计入叙事指标分母。</p>${sectorNewsChannelHeatPolicyHTML(collection,materials)}${sectorNewsChannelTopicSummaryHTML(check)}${filter==='all'||filter==='subscriptions'?sectorNewsChannelSubscriptionScopeHTML(check):''}${sectorNewsList(collection.omitted_materials).length?`<p class="small muted">另有 ${sectorNewsList(collection.omitted_materials).length} 条材料因查看上限未在此展开，保留缺口记录；此处条数不代表完整覆盖。</p>`:''}<nav aria-label="补充材料分类"><button data-sector-channel-filter="all" aria-pressed="${filter==='all'}" class="${filter==='all'?'is-active':''}">全部 ${visible.length}</button>${ids.map(id=>`<button data-sector-channel-filter="${id}" aria-pressed="${filter===id}" class="${filter===id?'is-active':''}">${esc(sectorNewsChannelLabels[id])} ${visible.filter(material=>material.method_id===id).length}</button>`).join('')}</nav><div class="news-channel-content">${matching.map(method=>`<div class="news-channel-method-receipt"><b>${esc(method.label||sectorNewsChannelLabels[method.id||method.method_id]||'补充方式')}</b><p>${esc(sectorNewsChannelMethodStatus(method))}</p>${method.description?`<p class="small muted">${esc(method.description)}</p>`:''}${method.heat_counts?`<p class="small muted">原始采集回执：社交候选 ${sectorNewsChannelHeatCount(method.heat_counts.candidate_count)}；入选 ${sectorNewsChannelHeatCount(method.heat_counts.selected)}（热度与日窗）；低于门槛 ${sectorNewsChannelHeatCount(method.heat_counts.below_threshold)}；互动数待核 ${sectorNewsChannelHeatCount(method.heat_counts.counts_missing)}；日期不合格 ${sectorNewsChannelHeatCount(method.heat_counts.publication_not_in_day)}。</p>`:''}${sectorNewsList(method.gaps).length?`<p class="small muted">缺口：${method.gaps.map(gap=>esc(typeof gap==='string'?gap:gap.message||gap.code||'待补')).join('；')}</p>`:''}${sectorNewsChannelSourceReceipts(method)}</div>`).join('')}${selected.map(material=>sectorNewsChannelMaterialHTML(material,collection.heat_policy,check?.byId?.get(material.id))).join('')||'<p>本轮没有保存匹配材料。未采到或日期缺失不等于没有讨论；缺口和失败状态仍保留。</p>'}${sectorNewsChannelTopicPendingHTML(materials,collection.heat_policy,check,filter)}${sectorNewsChannelHeatExclusionsHTML(collection,filter)}</div></div>`;
}
async function sectorNewsChannelValidate(collection,job){
  if(!collection||collection.sector_id!==job.sector_id||!/^\d{4}-\d{2}-\d{2}$/.test(collection.day||'')||!Array.isArray(collection.methods)||!Array.isArray(collection.materials)||collection.materials.length>600)throw Error('补充材料的任务范围或结构未通过核对。');
  const policy=collection.heat_policy;
  if(policy!=null&&(policy.schema_version!=='daily-social-heat-v1'||policy.rule!=='any_native_count_at_least'||policy.cross_platform_combined!==false||policy.research_indicator!==false||policy.platform_hot_list!==false||!['xueqiu','x'].every(id=>sectorNewsChannelHeatThresholds(policy,id))))throw Error('社交热度规则未通过核对，未把材料视为达标讨论。');
  if(collection.heat_exclusions!==undefined&&(!Array.isArray(collection.heat_exclusions)||collection.heat_exclusions.length>600))throw Error('社交排除记录结构未通过核对。');
  const receipt=job.channel_collection||{};if(receipt.day!==undefined&&receipt.day!==collection.day||receipt.configuration_hash!==undefined&&receipt.configuration_hash!==collection.configuration_hash||receipt.etf_tickers!==undefined&&JSON.stringify(receipt.etf_tickers)!==JSON.stringify(collection.etf_tickers)||job.etf_symbol!==undefined&&JSON.stringify(collection.etf_tickers)!==JSON.stringify([job.etf_symbol]))throw Error('补充材料的日期、ETF或配置绑定未通过核对。');
  const ids=new Set();for(const material of collection.materials){if(!material||typeof material.id!=='string'||!material.id||ids.has(material.id)||!Object.hasOwn(sectorNewsChannelLabels,material.method_id)||typeof material.body!=='string'||Array.from(material.body).length>300000||!/^[a-f0-9]{64}$/.test(material.body_hash||''))throw Error('补充材料的文字身份未通过核对。');ids.add(material.id);if(!crypto.subtle||typeof TextEncoder==='undefined')throw Error('当前浏览器无法核对已存文字，请使用支持文字校验的浏览器。');const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(material.body)),hash=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');if(hash!==material.body_hash)throw Error('补充材料的文字哈希不一致，未展示正文。');}
  if(policy)for(const material of collection.materials){const thresholds=sectorNewsChannelHeatThresholds(policy,material.method_id);if(thresholds&&(material.heat_status!=='passed'||material.publication_status!=='published_in_day'||sectorNewsDay(material.published_at)!==collection.day||!sectorNewsChannelHeatMatches(material,thresholds).length||!Object.keys(thresholds).every(key=>material.heat_thresholds?.[key]===thresholds[key])||material.heat_captured_at!=null&&!sectorNewsDay(material.heat_captured_at)))throw Error('社交材料的互动门槛、观察时间或本期日期状态未通过核对。');}
  return collection;
}
async function sectorNewsChannelOpen(jobId){
  const job=sectorNewsChannelJobs().find(job=>job.job_id===jobId);if(!sectorNewsChannelAvailable(job))return;
  const serial=++sectorNewsChannels.serial;sectorNewsChannels.active=jobId;modal('社交讨论与订阅材料','<div id="sector-news-channel-library" class="news-channel-library"><p role="status">正在核对本次保存的补充材料…</p></div>');
  const owns=()=>serial===sectorNewsChannels.serial&&sectorNewsChannels.active===jobId&&$('dialog')?.open&&!!$('sector-news-channel-library');
  try{let collection=sectorNewsChannels.collections.get(jobId);if(!collection){let pending=sectorNewsChannels.pending.get(jobId);if(!pending){pending=api('/api/sector-news/channel-materials?job_id='+encodeURIComponent(jobId)).then(result=>sectorNewsChannelValidate(result.collection||result,job)).then(async value=>{await sectorNewsChannelCheckTopics(jobId,value);return value});sectorNewsChannels.pending.set(jobId,pending)}try{collection=await pending;sectorNewsChannels.collections.set(jobId,collection)}finally{sectorNewsChannels.pending.delete(jobId)}}if(owns())$('sector-news-channel-library').outerHTML=sectorNewsChannelRender(jobId,collection);}
  catch(error){if(owns())$('sector-news-channel-library').innerHTML=`<p role="alert">${esc(error.message||'本地补充材料暂不可读。')} 原有阅读内容保留，未重新采集或调用模型。</p><button data-sector-channel-materials="${esc(jobId)}">重新读取已存材料</button>`;}
}
function sectorNewsErrorText(value){
  const code=typeof value==='string'?value:value?.message||value?.code||value?.reason||'待核问题';
  const labels={
    no_selected_publishers_in_bounded_results:'本轮返回结果未命中冻结计划接受的来源标签；不代表这些媒体没有发布相关新闻',
    no_selected_publishers:'本轮结果未命中接受的来源标签；不能据此认定没有相关新闻',
    no_selected_candidates_in_observed_bounded_run:'本批有界结果中没有符合来源条件的候选；原始响应仍保留，不代表没有相关新闻',
    verified_empty:'本次有界检索返回空列表；不代表该来源没有相关新闻或叙事讨论',
    bounded_search_not_research_denominator:'关键词与来源筛选形成定向资讯样本，不是叙事指标的研究分母',
    missing_body:'尚未取得正文，保留候选信息',
    fulltext_completeness_unverified:'已保存取得的文字，整篇完整性尚未认证',
    publication_time_unverified_or_missing:'发布日期未取得或未核实；未使用采集时间代替',
    missing_approved_source_url:'尚无通过检查的来源链接',
    outside_observation_window_retained:'材料日期在本轮时间窗外，仍保留而不计作窗内材料',
    original_publisher_unverified_reprint_label_only:'目前只有转载来源标签，原始发布者归属尚未核实',
    body_budget_exhausted:'达到本轮正文读取上限；未读正文不代表没有正文',
    article_candidate_budget_exhausted:'达到本轮文章数量上限；其他候选仍保留',
    auth_required:'来源要求登录，未自动重试',access_denied:'来源拒绝访问，未自动重试',
    rate_limited:'来源限制访问频率，未自动重试',redirect_not_followed:'来源发生跳转，未继续访问',
    http_error_no_retry:'来源请求失败，未自动重试',transport_error_no_retry:'来源连接失败，未自动重试',
    response_size_exceeded:'来源响应超过读取上限',invalid_search_schema:'检索响应格式未通过检查',
    article_parse_failed_no_retry:'正文解析失败，未自动重试',partial_article_parse_failure:'仅取得部分文字，正文完整性待核',
    skipped_after_same_source_failure:'同一来源失败后停止后续读取',skipped_after_host_failure:'来源站点失败后停止后续读取',
    interrupted_no_automatic_retry:'上次采集已中断，需人工核对，不自动重试',
    process_identity_uncertain:'无法确认原采集进程状态，需人工核对',
    executor_failed:'本批执行失败，保留回执供人工核对',invalid_executor_result:'采集返回结构未通过检查'
  };
  return labels[code]?`${labels[code]}（${code}）`:code;
}
function sectorNewsTaskObservations(task){
  const failures=sectorNewsList(task.failure_codes),observed=sectorNewsList(task.observation_codes).filter(code=>!failures.includes(code)&&code!=='disabled_by_source_selection');
  return `${failures.map(x=>esc(sectorNewsErrorText(x))).join('、')||'无已记失败码；不代表完整覆盖'}${observed.length?`<small>检索观察：${observed.map(x=>esc(sectorNewsErrorText(x))).join('、')}</small>`:''}`;
}
function sectorNewsAcceptedLabels(task){
  const configured=Array.isArray(task.accepted_publisher_labels)&&task.accepted_publisher_labels.length>0;
  const labels=configured?task.accepted_publisher_labels:[task.publisher||task.source_label||task.source_id||'来源待核'];
  return `${configured?'接受来源标签':'旧版仅接受原名'}：${labels.map(label=>esc(label)).join(' / ')}`;
}
function sectorNewsFold(key,label,html){return `<details class="sector-news-fold" data-sector-fold="${esc(key)}" ${sectorNewsDesk.folds.has(key)?'open':''}><summary>${esc(label)}</summary>${html}</details>`}
function sectorNewsPanel({discovery=false}={}){
  sectorNewsDesk.surface=discovery?'discovery':'collection';
  if(discovery)sectorNewsDesk.opened=true;
  return `<section class="surface sector-news${discovery?' sector-news-discovery':''}" id="sector-news-panel" aria-labelledby="sector-news-heading">${sectorNewsContents()}</section>`;
}
function sectorNewsVisible(){return !document.hidden&&(page==='settings'&&location.hash.startsWith('#settings/news')||sectorNewsDesk.opened&&(sectorNewsDesk.surface==='discovery'?page==='subscriptions':page==='collection-list'))}
function sectorNewsDay(value){
  if(typeof value!=='string'||!value.trim())return '';
  // Stored news clocks are offset-aware. Never infer a publication date from a capture clock.
  if(!/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value))return '';
  const date=new Date(value);if(!Number.isFinite(date.getTime()))return '';
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(date);
  return ['year','month','day'].map(type=>parts.find(part=>part.type===type)?.value||'').join('-');
}
function sectorNewsToday(){return sectorNewsDay(new Date().toISOString())}
function sectorNewsClock(value){
  if(!sectorNewsDay(value))return '日期未核';
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(value));
  const part=type=>parts.find(item=>item.type===type)?.value||'';
  return `${part('year')}-${part('month')}-${part('day')} ${part('hour')}:${part('minute')}`;
}
function sectorNewsPublicationInstant(year,month,day,hour,minute,second,offset){
  if(!Number.isInteger(year)||year<1||year>9999||month<1||month>12||day<1||day>31||hour<0||hour>23||minute<0||minute>59||second<0||second>59)return null;
  const local=new Date(0);local.setUTCFullYear(year,month-1,day);local.setUTCHours(hour,minute,second,0);
  if(local.getUTCFullYear()!==year||local.getUTCMonth()!==month-1||local.getUTCDate()!==day)return null;
  const beijing=new Date(local.getTime()+(480-offset)*60000),stamp=beijing.toISOString();
  if(!/^\d{4}-/.test(stamp))return null;
  return {published_at:stamp.slice(0,19)+'+08:00',published_date:stamp.slice(0,10)};
}
function sectorNewsEnglishPublication(display){
  if(typeof display!=='string'||Array.from(display).length<1||Array.from(display).length>80)return null;
  const monthNames={jan:1,january:1,feb:2,february:2,mar:3,march:3,apr:4,april:4,may:5,jun:6,june:6,jul:7,july:7,aug:8,august:8,sep:9,sept:9,september:9,oct:10,october:10,nov:11,november:11,dec:12,december:12},month='(?:'+Object.keys(monthNames).sort((a,b)=>b.length-a.length).join('|')+')\\.?',calendar='(?:\\d{4}-\\d{2}-\\d{2}|'+month+'[ \\t]+\\d{1,2}(?:st|nd|rd|th)?,?[ \\t]+\\d{4}|\\d{1,2}(?:st|nd|rd|th)?[ \\t]+'+month+'[ \\t]+\\d{4})',zone='(?:Z|(?:UTC|GMT)(?:[+-]\\d{2}:?\\d{2})?|[+-]\\d{2}:?\\d{2})';
  const match=new RegExp('^('+calendar+')(?:[T \\t]+|[ \\t]+at[ \\t]+)(\\d{1,2}):(\\d{2})(?::(\\d{2}))?(?:[ \\t]*(AM|PM))?[ \\t]*('+zone+')$','i').exec(display);
  if(!match)return null;
  let year,monthNumber,day,hour=Number(match[2]);
  if(/^\d{4}-\d{2}-\d{2}$/.test(match[1]))[year,monthNumber,day]=match[1].split('-').map(Number);
  else{const parts=match[1].replace(/(\d)(?:st|nd|rd|th)\b/gi,'$1').replace(/[,.]/g,'').split(/[ \t]+/);if(parts.length!==3)return null;if(/^\d+$/.test(parts[0])){day=Number(parts[0]);monthNumber=monthNames[parts[1].toLowerCase()]}else{monthNumber=monthNames[parts[0].toLowerCase()];day=Number(parts[1])}year=Number(parts[2])}
  if(match[5]){if(hour<1||hour>12)return null;hour=hour%12+(match[5].toUpperCase()==='PM'?12:0)}
  let offset=0,timezone='UTC+00:00',offsetText=match[6].toUpperCase();
  if(!['Z','UTC','GMT'].includes(offsetText)){
    offsetText=offsetText.replace(/^(?:UTC|GMT)/,'');const parts=/^([+-])(\d{2}):?(\d{2})$/.exec(offsetText);if(!parts)return null;const hours=Number(parts[2]),minutes=Number(parts[3]);if(hours>14||minutes>59||hours===14&&minutes||parts[1]==='-'&&hours===0&&minutes===0)return null;
    offset=(hours*60+minutes)*(parts[1]==='-'?-1:1);timezone='UTC'+(offset<0?'-':'+')+parts[2]+':'+parts[3];
  }
  const instant=sectorNewsPublicationInstant(year,monthNumber,day,hour,Number(match[3]),Number(match[4]||0),offset);
  return instant?{...instant,precision:match[4]===undefined?'minute':'second',timezone}:null;
}
function sectorNewsChinesePublication(display){
  if(typeof display!=='string'||Array.from(display).length>80)return null;const match=/^(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})(?:日)?(?:[\sT]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(display.replace(/\\([-/:])/g,'$1').trim());if(!match)return null;
  const instant=sectorNewsPublicationInstant(Number(match[1]),Number(match[2]),Number(match[3]),Number(match[4]||0),Number(match[5]||0),Number(match[6]||0),480);if(!instant)return null;
  return {...instant,published_at:match[4]===undefined?null:instant.published_at,precision:match[4]===undefined?'day':match[6]===undefined?'minute':'second',timezone:'Asia/Shanghai'};
}
function sectorNewsWebPublication(doc){
  const evidence=doc?.publication_evidence,day=doc?.published_date,precision=doc?.publication_precision,machine=doc?.source_kind==='machine_web_source_text';
  if(!['reviewed_web_source_text','machine_web_source_text'].includes(doc?.source_kind)||doc.publication_contract!==(machine?'sector-web-publication-machine-v1':'sector-web-publication-review-v1')||doc.publication_verification_status!==(machine?'page_display_parsed_machine':'page_display_parsed_reviewed')||doc.page_search_minute_matches!==null||typeof day!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(day)||sectorNewsDay(day+'T12:00:00+08:00')!==day||!['day','minute','second'].includes(precision)||!evidence||evidence.kind!=='published'||!/^([a-f0-9]{64})$/.test(evidence.raw_page_sha256||'')||typeof evidence.display!=='string'||!evidence.display.trim()||!Number.isSafeInteger(evidence.start)||!Number.isSafeInteger(evidence.end)||evidence.start<0||evidence.end<=evidence.start||Array.from(evidence.display).length!==evidence.end-evidence.start)return false;
  if(doc.document_id!==undefined&&doc.raw_sha256!==evidence.raw_page_sha256||doc.source_identity_status!=='source_page_reported_identity_not_independently_verified')return false;
  const parsed=evidence.timezone==='Asia/Shanghai'?sectorNewsChinesePublication(evidence.display):sectorNewsEnglishPublication(evidence.display);
  return !!parsed&&parsed.timezone===evidence.timezone&&parsed.precision===precision&&parsed.published_date===day&&parsed.published_at===doc.published_at;
}
function sectorNewsHasWebPublication(doc){return ['reviewed_web_source_text','machine_web_source_text'].includes(doc?.source_kind)||['sector-web-publication-review-v1','sector-web-publication-machine-v1'].includes(doc?.publication_contract)}
function sectorNewsPublicationDay(doc){return sectorNewsHasWebPublication(doc)?sectorNewsWebPublication(doc)?doc.published_date:'':sectorNewsDay(doc?.published_at)}
function sectorNewsBriefPublicationMatches(item,doc,day){
  if(sectorNewsHasWebPublication(item)||sectorNewsHasWebPublication(doc)){
    return sectorNewsWebPublication(item)&&sectorNewsWebPublication(doc)&&item.published_date===day&&item.published_date===doc.published_date&&item.published_at===doc.published_at&&item.publication_precision===doc.publication_precision&&item.source_kind===doc.source_kind&&item.publication_contract===doc.publication_contract&&item.publication_verification_status===doc.publication_verification_status&&['raw_page_sha256','display','start','end','kind','timezone'].every(key=>item.publication_evidence[key]===doc.publication_evidence[key]);
  }
  return item.published_at===doc.published_at&&sectorNewsDay(item.published_at)===day&&item.page_search_minute_matches===true&&doc.page_search_minute_matches===true;
}
function sectorNewsReportClock(doc){
  if(sectorNewsHasWebPublication(doc)){const check=doc.publication_precision==='day'?'页面日期已核':'来源页面日期已核';return sectorNewsWebPublication(doc)?doc.publication_precision==='day'?`${esc(doc.published_date)}（北京时间 · ${check}，具体时分未取得）`:`${esc(sectorNewsClock(doc.published_at))}（北京时间 · ${check}）`:'来源页面发布日期待核'}
  return doc.published_at?`${esc(sectorNewsClock(doc.published_at))}（北京时间 · 日期已核）`:doc.published_at_reported?`${esc(sectorNewsClock(doc.published_at_reported))}（北京时间 · 接口报时，未核）`:'发布日期未取得';
}
function sectorNewsBriefPublicationHTML(item){return sectorNewsHasWebPublication(item)?sectorNewsReportClock(item):`${esc(sectorNewsClock(item.published_at))}（北京时间 · 页面与接口日期核对通过）`}
function sectorNewsOnlineRunning(job){return ['queued','running'].includes(job?.status)}
function sectorNewsProfile(sector=sectorNewsDesk.sectorId){return sectorNewsList(sectorNewsDesk.catalogue?.profiles).find(profile=>profile.sector_id===sector)||null}
function sectorNewsAvailableProfiles(catalogue){const profiles=sectorNewsList(catalogue?.profiles),watchlist=typeof etfDesk!=='undefined'?etfDesk.state?.watchlist:null;return sectorNewsDesk.surface==='discovery'&&Array.isArray(watchlist)?profiles.filter(profile=>watchlist.some(watch=>watch.symbol===sectorNewsProfileSymbol(profile))):profiles}
function sectorNewsProfileSymbol(profile){const symbol=profile?.symbol||sectorNewsList(profile?.etf_tickers)[0];return typeof symbol==='string'&&/^\d{6}\.(?:SZ|SH)$/.test(symbol)?symbol:null}
function sectorNewsProfileLabel(profile){const symbol=sectorNewsProfileSymbol(profile);return `${profile?.label||'所选ETF'}${symbol?' · '+symbol:''}`}
function sectorNewsOnlineValidJob(job,expectedId=null,expectedSector=null,expectedSymbol=null){return !!job&&typeof job.job_id==='string'&&/^[a-zA-Z0-9_-]{1,160}$/.test(job.job_id)&&(!expectedId||job.job_id===expectedId)&&typeof job.sector_id==='string'&&/^[a-zA-Z0-9_-]{1,80}$/.test(job.sector_id)&&(!expectedSector||job.sector_id===expectedSector)&&(job.etf_symbol===undefined||/^\d{6}\.(?:SZ|SH)$/.test(job.etf_symbol)&&(!expectedSymbol||job.etf_symbol===expectedSymbol))&&['queued','running','completed','failed','needs_configuration','interrupted'].includes(job.status)}
function sectorNewsOnlineHasBrief(job){return typeof job?.run_id==='string'&&/^sector-run-[a-f0-9]{32}$/.test(job.run_id)&&typeof job?.brief_id==='string'&&/^sector-brief-[a-f0-9]{32}$/.test(job.brief_id)}
function sectorNewsOnlineJobLabel(job){if(job?.status==='completed'&&job.no_new_material===true)return sectorNewsOnlineHasBrief(job)?'检查完成，原日报已保留':'检查完成，暂无可发布资讯';return ({queued:'等待开始',running:'正在生成',completed:'日报已生成',failed:'本次未完成',needs_configuration:'需要配置',interrupted:'任务已中断'})[job?.status]||'状态待核'}
function sectorNewsOnlineConfiguration(sector=sectorNewsDesk.sectorId){return sectorNewsOnlineDesk.configurations.get(sector)?.configuration||(sectorNewsList(sectorNewsOnlineDesk.configuration?.scope?.sector_ids).includes(sector)?sectorNewsOnlineDesk.configuration:null)}
function sectorNewsOnlineScopeSupported(sector=sectorNewsDesk.sectorId){const profile=sectorNewsProfile(sector),config=sectorNewsOnlineConfiguration(sector),scope=config?.scope,symbol=profile?sectorNewsProfileSymbol(profile):config?.etf_symbol;if(profile?.status&&!['ready','partial','needs_confirmation'].includes(profile.status))return false;return !!symbol&&sectorNewsList(scope?.sector_ids).includes(sector)&&sectorNewsList(scope?.etf_tickers).includes(symbol)}
function sectorNewsOnlineJobScope(job,entry=null){const profile=entry?.profile||sectorNewsProfile(job.sector_id),symbol=job.etf_symbol||sectorNewsProfileSymbol(profile),label=job.profile_label||profile?.label||(job.sector_id==='semiconductor'?'半导体ETF':'ETF日报');return `${label}${symbol?' · '+symbol:job.sector_id==='semiconductor'?' 159995':''}`}
function sectorNewsOnlineJobContent(entry){
  const job=entry?.job||entry;if(!sectorNewsOnlineValidJob(job))return '<p class="small muted">生成任务的身份尚未确认，请核对原请求。</p>';
  const completed=job.status==='completed'&&sectorNewsOnlineHasBrief(job),stages={queued:'等待开始',searching:'搜索政策、产业链与持仓公司',fetching:'读取来源原文',summarizing:'整理资讯',generating:'整理资讯',validating:'校验日期和引文',publishing:'保存日报',completed:'已保存'};
  return `<div class="sector-news-online-progress"><b>${esc(sectorNewsOnlineJobLabel(job))} · ${esc(sectorNewsOnlineJobScope(job,entry))}</b><p role="status">${esc(job.message||(job.no_new_material===true?(completed?'本次未发现新增可用材料，原日报已保留':'本次没有可发布的当日材料，尚未生成日报；候选与缺失记录已保存。'):stages[job.stage])||'按已提交任务核对进度')}</p>${entry?.readError?`<p class="small muted">${esc(entry.readError)}</p><button data-sector-online-check="${esc(job.job_id)}">核对本次状态</button>`:''}${entry?.resultError?`<p class="small muted">${esc(entry.resultError)}</p>`:''}${completed?`<button class="primary" data-sector-online-open="${esc(job.job_id)}">${job.no_new_material===true?'查看保留的日报':'查看已生成日报'} →</button>`:''}${sectorNewsChannelButton(job)}${['failed','interrupted','needs_configuration'].includes(job.status)?'<p class="small muted">保留原有日报；没有自动重新发起搜索或模型调用。</p>':''}</div>`;
}
function sectorNewsOnlinePanel(profile={}, {settings=false}={}){
  const online=sectorNewsOnlineDesk,sector=sectorNewsDesk.sectorId,config=sectorNewsOnlineConfiguration(),attempt=online.attempts.get(sector),entry=online.jobs.get(online.activeBySector.get(sector)),supported=sectorNewsOnlineScopeSupported(),busy=attempt?.pending||sectorNewsOnlineRunning(entry?.job),ready=attempt?.uncertain||supported&&config?.configured===true,preparing=online.profilePreparing.has(sector)||profile.status==='preparing';
  const state=online.configurationLoading?'正在检查在线搜索配置…':online.configurationError?'在线搜索配置暂不可读':config?.configured===true?'在线搜索已就绪':config?'在线搜索需要配置':'在线搜索配置尚未检查',symbol=sectorNewsProfileSymbol(profile),classification=profile.classification||{},basis=profile.holdings_basis||{},gaps=sectorNewsList(profile.gaps||config?.missing_basis);
  const profileStatus=({ready:'资料已就绪',partial:'部分资料可用',preparing:'正在识别板块与读取披露持仓',needs_preparation:'基础资料尚未准备',needs_confirmation:'分类待确认，按基金名称与可用持仓检索',failed:'基础资料准备未完成'})[profile.status];
  const description=supported?(basis.non_official===true?'搜索政策、产业链与第三方转述持仓公司，读取原文并生成可查出处的日报。':'搜索政策、产业链与已披露持仓公司，读取原文并生成可查出处的日报。'):preparing?'正在准备这只ETF的新闻范围，完成后可生成日报。':symbol?'请先识别这只ETF的板块与披露持仓，再生成对应日报。':'所选板块尚未绑定ETF；其他板块尚未接通。';
  const basisDetails=symbol?sectorNewsFold('profile-basis','识别板块与持仓依据',`<dl class="sector-news-meta"><dt>观察ETF</dt><dd>${esc(sectorNewsProfileLabel(profile))}</dd><dt>识别板块</dt><dd>${esc(classification.label||'尚未识别')}</dd><dt>资料状态</dt><dd>${esc(profileStatus||'既有板块配置')}</dd><dt>持仓性质</dt><dd>${esc(basis.label||(basis.non_official===true?'第三方转述持仓，非实时':'已保存持仓依据'))}</dd>${Number.isSafeInteger(basis.rows_count)?`<dt>持仓记录数</dt><dd>${esc(basis.rows_count)} 家公司</dd>`:''}<dt>持仓报告期</dt><dd>${esc(basis.report_period_end||'未取得')}</dd><dt>持仓披露日</dt><dd>${esc(basis.published_at||'未取得')}</dd><dt>可得时间</dt><dd>${esc(basis.available_at||'未取得')}</dd>${basis.source_url?`<dt>持仓依据</dt><dd>${sectorNewsSafeLink(basis.source_url,'查看持仓来源 ↗')}</dd>`:''}</dl><p class="small muted">仅将报告期持仓记录用于检索公司新闻，不能代表当前实时持仓。</p>${gaps.length?`<ul class="small muted">${gaps.map(gap=>`<li>${esc(typeof gap==='string'?gap:gap.message||gap.code||'资料待补')}</li>`).join('')}</ul>`:''}<button data-sector-profile-prepare="${esc(symbol)}" ${preparing?'disabled':''}>${preparing?'正在准备资料…':'重新识别基础资料'}</button>`):'';
  return `<section class="sector-news-online" aria-label="在线生成板块日报"><div><b>${esc(sectorNewsProfileLabel(profile))}</b><p class="small muted">${description}</p>${profileStatus?`<p class="small muted" role="status">${esc(profileStatus)}${classification.label?' · '+esc(classification.label):''}</p>`:''}</div><div class="actions">${settings?`<button class="primary" data-settings-news-edit ${!symbol?'disabled':''}>编辑信源和检索词</button>`:`<button class="primary" data-sector-online-start ${!ready||busy||sectorNewsDesk.starting?'disabled':''}>${busy?'正在搜索并生成…':attempt?.uncertain?'核对上次生成请求':'搜索并生成日报'}</button>`}<button data-sector-online-config ${online.configurationLoading?'disabled':''}>${online.configurationLoading?'检查中…':'检查配置'}</button>${symbol&&!supported?`<button data-sector-profile-prepare="${esc(symbol)}" ${preparing?'disabled':''}>${preparing?'正在准备资料…':'识别板块与持仓'}</button>`:''}</div><p class="sector-news-online-configuration">${esc(state)}${config?.configured===true&&config.label?' · '+esc(config.label):''}${config?.model?' · '+esc(config.model):''}</p>${config?.configured===false?`<p class="small muted">${sectorNewsList(config.missing).length?'缺少：'+sectorNewsList(config.missing).map(esc).join('、')+'。':''}${config.env_path?'请在本机配置文件中填写：<code>'+esc(config.env_path)+'</code>。':''}请勿把密钥发到对话或网页。</p>`:''}${online.profileErrors.get(sector)?`<p class="small muted" role="status">${esc(online.profileErrors.get(sector))}</p>`:''}${basisDetails}${attempt?.error?`<p class="sector-news-error" role="status">${esc(attempt.error)}</p>`:''}${entry?sectorNewsOnlineJobContent(entry):''}<p class="small muted">点击后会使用在线搜索和模型服务，可能产生费用；页面打开和刷新已存资讯不会启动生成。</p></section>`;
}
function sectorNewsOnlineStop(entry){if(entry?.timer!==null&&entry?.timer!==undefined){clearTimeout(entry.timer);entry.timer=null}}
function sectorNewsOnlineNotify(entry){sectorNewsPaint();for(const listener of entry.listeners)try{listener(entry)}catch{}}
function sectorNewsOnlineSchedule(entry){
  sectorNewsOnlineStop(entry);if(document.hidden||!sectorNewsOnlineRunning(entry.job)||entry.loading||entry.readError)return;
  if(entry.reads>=300){entry.readError='本页已暂停等待；可手动核对同一任务，不会重复发起生成。';sectorNewsOnlineNotify(entry);return}
  entry.timer=setTimeout(()=>{entry.timer=null;void sectorNewsOnlineReadJob(entry.job.job_id)},2000);
}
function sectorNewsOnlineTrackJob(job,listener=null,{displayEpoch=sectorNewsOnlineDesk.displayEpoch}={}){
  if(!sectorNewsOnlineValidJob(job))throw Error('在线日报任务身份或状态不一致。');
  const online=sectorNewsOnlineDesk;let entry=online.jobs.get(job.job_id);
  if(!entry){entry={job,profile:sectorNewsProfile(job.sector_id),loading:false,timer:null,reads:0,readError:'',resultError:'',resultLoading:false,resultPromise:null,projectionAttempted:false,view:null,displayEpoch,listeners:new Set()};online.jobs.set(job.job_id,entry)}
  else if(sectorNewsOnlineRunning(entry.job)||!sectorNewsOnlineRunning(job))entry.job=job;
  if(typeof listener==='function')entry.listeners.add(listener);
  online.activeBySector.set(job.sector_id,job.job_id);sectorNewsOnlineNotify(entry);
  if(job.status==='completed')void sectorNewsOnlineRefreshSaved(entry);else sectorNewsOnlineSchedule(entry);
  return ()=>entry.listeners.delete(listener);
}
function sectorNewsOnlineProjectConfiguration(){const online=sectorNewsOnlineDesk,entry=online.configurations.get(sectorNewsDesk.sectorId);online.configuration=entry?.configuration||null;online.configurationLoading=entry?.loading||false;online.configurationAttempted=entry?.attempted||false;online.configurationError=entry?.error||''}
async function sectorNewsOnlineReadConfiguration({refresh=false,sector=sectorNewsDesk.sectorId}={}){
  const online=sectorNewsOnlineDesk;if(typeof sector!=='string'||!/^[-a-zA-Z0-9_]{1,80}$/.test(sector))return;let entry=online.configurations.get(sector);if(!entry){entry={configuration:null,attempted:false,loading:false,error:''};online.configurations.set(sector,entry)}if(entry.loading||entry.attempted&&!refresh)return;
  entry.attempted=true;entry.loading=true;entry.error='';sectorNewsOnlineProjectConfiguration();sectorNewsPaint();
  try{const config=await api('/api/sector-news/online/status'+(sector==='semiconductor'?'':'?sector_id='+encodeURIComponent(sector)));if(typeof config?.configured!=='boolean'||!Array.isArray(config.missing)||!config.scope||!Array.isArray(config.scope.sector_ids)||!Array.isArray(config.scope.etf_tickers))throw Error('在线搜索配置返回不完整。');entry.configuration=config;const active=online.jobs.get(online.activeBySector.get(sector));if(sectorNewsOnlineValidJob(config.latest_job,null,sector)&&sectorNewsOnlineRunning(config.latest_job)&&(!active||active.job.job_id===config.latest_job.job_id))sectorNewsOnlineTrackJob(config.latest_job)}
  catch(error){entry.error='配置状态未读出，请手动重新检查；现有日报保留。'}
  finally{entry.loading=false;sectorNewsOnlineProjectConfiguration();sectorNewsPaint()}
}
async function sectorNewsOnlineStart({sector=sectorNewsDesk.sectorId,settings_hash=null}={}){
  const online=sectorNewsOnlineDesk,existing=online.jobs.get(online.activeBySector.get(sector)),uncertain=online.attempts.get(sector)?.uncertain;if(!uncertain&&(!sectorNewsOnlineScopeSupported(sector)||sectorNewsOnlineConfiguration(sector)?.configured!==true)||sectorNewsOnlineRunning(existing?.job)||online.attempts.get(sector)?.pending)return;
  const displayEpoch=online.displayEpoch,prior=online.attempts.get(sector),attempt=prior?.uncertain?prior:{request_id:crypto.randomUUID(),settings_hash,pending:false,uncertain:false,error:''};attempt.pending=true;attempt.error='';online.attempts.set(sector,attempt);sectorNewsPaint();
  try{const result=await api('/api/sector-news/online/start',{sector_id:sector,request_id:attempt.request_id,...(attempt.settings_hash?{settings_hash:attempt.settings_hash}:{})}),job=result.job||result;if(!sectorNewsOnlineValidJob(job,null,sector,sectorNewsProfileSymbol(sectorNewsProfile(sector))))throw Error('未收到匹配的生成回执。');attempt.uncertain=false;attempt.job_id=job.job_id;sectorNewsOnlineTrackJob(job,null,{displayEpoch})}
  catch(error){if(error.task_started===false&&error.status===409&&['news_setup_required','news_setup_changed'].includes(error.code)){attempt.uncertain=false;attempt.definiteError=true;attempt.error=error.code==='news_setup_changed'?'信源或检索词已改变，本次没有启动生成。请重新读取并确认设置。':'请先确认信源清单和中英文检索词，本次没有启动生成。'}else{attempt.uncertain=true;attempt.error='上次生成请求尚未确认。再次点击只会核对同一请求，不会自动提交新一轮；原有日报保留。'}}
  finally{attempt.pending=false;sectorNewsPaint()}
}
async function sectorNewsOnlineReadJob(jobId,{manual=false}={}){
  const entry=sectorNewsOnlineDesk.jobs.get(jobId);if(!entry||entry.loading||!manual&&(document.hidden||entry.readError||!sectorNewsOnlineRunning(entry.job)))return;
  entry.loading=true;sectorNewsOnlineStop(entry);if(manual){entry.readError='';entry.reads=0}entry.reads++;
  try{const result=await api('/api/sector-news/online/job',{job_id:jobId}),job=result.job||result;if(!sectorNewsOnlineValidJob(job,jobId,entry.job.sector_id,entry.job.etf_symbol||sectorNewsProfileSymbol(entry.profile)))throw Error('任务状态身份不一致。');entry.job=job;entry.readError='';if(job.status==='completed')await sectorNewsOnlineRefreshSaved(entry,{manual})}
  catch(error){entry.readError='任务状态暂不可读；已停止自动核对。请手动核对本次状态，不会重新搜索或调用模型。'}
  finally{entry.loading=false;sectorNewsOnlineNotify(entry);sectorNewsOnlineSchedule(entry)}
}
async function sectorNewsOnlineRefreshSaved(entry,{manual=false}={}){
  const job=entry.job,d=sectorNewsDesk;if(job.status!=='completed')return;
  // A first click may arrive while completion is already checking the saved
  // edition. Wait for that same read instead of returning or starting another.
  if(entry.resultPromise)return entry.resultPromise;
  if(entry.resultLoading||entry.projectionAttempted&&!manual)return;
  if(job.no_new_material===true&&!sectorNewsOnlineHasBrief(job)){entry.projectionAttempted=true;entry.resultError='';return}
  entry.projectionAttempted=true;entry.resultLoading=true;const displayEpoch=sectorNewsOnlineDesk.displayEpoch;
  entry.resultPromise=(async()=>{try{if(!/^sector-run-[a-f0-9]{32}$/.test(job.run_id||'')||!/^sector-brief-[a-f0-9]{32}$/.test(job.brief_id||''))throw Error('结果身份未确认。');const result=await api('/api/sector-news/view',{run_id:job.run_id}),view=result.view||result,brief=sectorNewsSavedBrief(view?.run,view);if(view?.run?.run_id!==job.run_id||(view.run.profile?.sector_id||view.run.sector_id)!==job.sector_id||job.etf_symbol&&JSON.stringify(view.run.profile?.etf_tickers)!==JSON.stringify([job.etf_symbol])||!brief||brief.brief_id!==job.brief_id)throw Error('结果的日期或来源绑定不一致。');entry.view=view;entry.resultError='';d.savedViews.set(job.run_id,view);d.savedViewSerials.set(job.run_id,d.serial);if(d.catalogue){d.catalogue.recent_runs=[view.run,...sectorNewsList(d.catalogue.recent_runs).filter(run=>run.run_id!==job.run_id)];d.catalogue.latest_published_runs={...d.catalogue.latest_published_runs,[job.sector_id]:view.run}}if(d.surface!=='discovery'&&displayEpoch===sectorNewsOnlineDesk.displayEpoch&&entry.displayEpoch===displayEpoch&&d.sectorId===job.sector_id&&!d.previewing&&!d.starting&&!sectorNewsRunning(d.run)&&!(d.plan&&!d.startedPlans.has(d.plan.plan_id))){sectorNewsStopPoll();d.run=view.run;d.view=view;d.serial++;d.viewLoading=false;d.startedPlans.set(view.run.plan_id,job.run_id)}}
  catch(error){entry.resultError='本次结果尚未通过展示核对，原有日报保留。可点击查看结果重新读取已存稿件。'}
  finally{entry.resultLoading=false;sectorNewsOnlineNotify(entry)}})();
  try{return await entry.resultPromise}finally{entry.resultPromise=null}
}
async function sectorNewsOnlineOpenResult(jobId){
  const entry=sectorNewsOnlineDesk.jobs.get(jobId);if(!entry||entry.job.status!=='completed')return;if(!entry.view)await sectorNewsOnlineRefreshSaved(entry,{manual:true});if(!entry.view)return;
  if(page!=='subscriptions'){if(typeof navigateWorkspacePage==='function')await navigateWorkspacePage('subscriptions');else{page='subscriptions';location.hash='subscriptions';render()}}
  const d=sectorNewsDesk;sectorNewsDiscoveryCapture();sectorNewsOnlineDesk.displayEpoch++;d.opened=true;d.surface='discovery';d.sectorId=entry.job.sector_id;d.serial++;d.viewLoading=false;d.plan=null;d.run=entry.view.run;d.view=entry.view;d.error='';sectorNewsOnlineProjectConfiguration();sectorNewsPaint();if(typeof discoverySetMode==='function')discoverySetMode('etf');if(typeof discoveryShowList==='function')discoveryShowList('etf');$('sector-news-panel')?.scrollIntoView?.({block:'start',behavior:'auto'});await sectorNewsOnlineReadConfiguration();sectorNewsScheduleProfileRead();
}
function sectorNewsBriefArticle(doc,run,{lead=false}={}){
  const hasBody=Number(doc.body_char_count)>0&&doc.body_status!=='missing',excerpt=typeof doc.search_excerpt==='string'?doc.search_excerpt.trim():'';
  return `<article class="sector-brief-article${lead?' sector-brief-lead':''}"><div class="sector-brief-article-meta"><span>${esc(doc.publisher_reported||doc.original_publisher||'来源归属待核')}</span><span>${hasBody?'已保存文字 · 完整性待核':'待核线索 · 正文未取得'}</span></div><h4>${esc(doc.title||'无标题候选')}</h4>${excerpt?`<p class="sector-brief-excerpt-label">检索摘要 · 尚未核对正文</p><p class="sector-brief-excerpt">${esc(excerpt)}</p>`:''}<p class="sector-brief-date">${sectorNewsReportClock(doc)}</p><div class="sector-brief-article-actions">${sectorNewsSafeLink(doc.url,'查看来源 ↗')}<button data-sector-document="${esc(doc.document_id)}" data-sector-document-run="${esc(run.run_id)}">${hasBody?'阅读已保存文字':'查看线索详情'}</button></div></article>`;
}
function sectorNewsSavedBrief(run,view,profile={},day=sectorNewsToday()){
  const brief=view?.brief,sector=profile.sector_id||run?.profile?.sector_id||run?.sector_id,machine=brief?.generation_mode==='machine_source_summary',reviewed=brief?.generation_mode==='reviewed_source_summary',summarized=reviewed||machine,reviewer=machine?'deepseek_harness':'codex_editor';
  if(!brief||!['sector-news-brief-v1','sector-news-brief-v2'].includes(brief.schema_version)||brief.status!=='ready'||!['deterministic_verbatim_excerpt','reviewed_source_summary','machine_source_summary'].includes(brief.generation_mode)||brief.run_id!==run?.run_id||view?.run?.run_id!==run?.run_id||brief.plan_id!==run?.plan_id||brief.plan_hash!==run?.plan_hash||!/^([a-f0-9]{64})$/.test(brief.plan_hash||'')||typeof brief.hash!=='string'||!/^([a-f0-9]{64})$/.test(brief.hash)||typeof brief.evidence_hash!=='string'||!/^([a-f0-9]{64})$/.test(brief.evidence_hash)||brief.brief_id!=='sector-brief-'+brief.evidence_hash.slice(0,32)||brief.sector_id!==sector||sector!==(run?.profile?.sector_id||run?.sector_id)||brief.timezone!=='Asia/Shanghai'||brief.day!==day||!/^\d{4}-\d{2}-\d{2}$/.test(day)||sectorNewsDay(day+'T12:00:00+08:00')!==day||!Array.isArray(brief.sections)||!brief.sections.length||brief.sections.length>4||typeof brief.title!=='string'||typeof brief.overview!=='string')return null;
  if(summarized&&(brief.reviewer!==reviewer||brief.semantic_support_automatically_certified!==false||Array.from(brief.overview).length>500||typeof brief.review_reason!=='string'||!brief.review_reason.trim()))return null;
  if(machine&&run.collection_kind!=='deepseek_web_search_machine_import')return null;
  const expectedTickers=sectorNewsList(run?.profile?.etf_tickers);
  if(JSON.stringify(brief.etf_tickers)!==JSON.stringify(expectedTickers))return null;
  if(profile.etf_tickers&&JSON.stringify(profile.etf_tickers)!==JSON.stringify(expectedTickers))return null;
  if(brief.schema_version==='sector-news-brief-v2'){const frozen=brief.news_profile;if(!machine||!frozen||frozen.schema_version!=='etf-news-profile-v1'||frozen.sector_id!==sector||!/^([a-f0-9]{64})$/.test(frozen.profile_hash||'')||frozen.profile_hash!==run.profile?.profile_hash||JSON.stringify(frozen.etf_tickers)!==JSON.stringify(expectedTickers)||expectedTickers.length!==1||!/^\d{6}\.(?:SZ|SH)$/.test(expectedTickers[0])||frozen.label!==run.profile?.label||JSON.stringify(frozen.theme_terms)!==JSON.stringify(run.profile?.theme_terms))return null}
  const docs=new Map(sectorNewsList(view.documents).map(doc=>[doc.document_id,doc])),seen=new Set(),seenDocs=new Set();let count=0;
  for(const section of brief.sections){
    if(!section||typeof section.title!=='string'||!Array.isArray(section.items)||!section.items.length)return null;
    for(const item of section.items){
      if(!item||typeof item!=='object')return null;
      const quotes=sectorNewsList(item.quotes),quote=quotes[0],doc=docs.get(quote?.document_id);
      if(++count>24||typeof item.item_id!=='string'||seen.has(item.item_id)||typeof item.title!=='string'||typeof item.source!=='string'||typeof item.summary!=='string'||!item.summary.trim()||quotes.length!==1||!doc||seenDocs.has(doc.document_id)||quote.run_id!==run.run_id||quote.body_hash!==doc.body_hash||!/^([a-f0-9]{64})$/.test(quote.body_hash||'')||typeof quote.quote!=='string'||!Number.isSafeInteger(quote.start)||!Number.isSafeInteger(quote.end)||quote.start<0||quote.end<=quote.start||Array.from(quote.quote).length!==quote.end-quote.start||quote.end>doc.body_char_count||Number(doc.body_char_count)<=0||doc.body_status==='missing'||item.title!==doc.title||item.source_url!==doc.url||!sectorNewsSafeLink(item.source_url)||item.published_day!==day||!sectorNewsBriefPublicationMatches(item,doc,day)||item.fact_independently_verified!==false||item.etf_exposure_verified!==false||item.research_denominator_eligible!==false||item.metric_eligible!==false)return null;
      if(summarized?(item.summary_kind!==brief.generation_mode||item.reviewer!==reviewer||item.semantic_support_automatically_certified!==false||Array.from(item.summary).length>400||Array.from(quote.quote).length>25):(item.summary_kind!=='verbatim_saved_text_excerpt'||quote.quote!==item.summary))return null;
      seen.add(item.item_id);seenDocs.add(doc.document_id);
    }
  }
  if(!count||brief.coverage?.included_article_count!==count)return null;
  return brief;
}
function sectorNewsSavedBriefHTML(brief,{historical=false}={}){
  const headingId=historical?'sector-brief-history-title':'sector-brief-title',machine=brief.generation_mode==='machine_source_summary',reviewed=['reviewed_source_summary','machine_source_summary'].includes(brief.generation_mode);
  return `<section class="sector-brief sector-brief-published" data-sector-brief-id="${esc(brief.brief_id)}" data-sector-summary-kind="${esc(brief.generation_mode)}" aria-labelledby="${headingId}"><header class="sector-brief-header"><div class="sector-brief-dateline"><span>${historical?'历史资讯简报':'资讯简报'}</span><time datetime="${esc(brief.day)}">${esc(brief.day)} · 北京时间</time></div><h3 id="${headingId}">${esc(brief.title)}</h3>${brief.headline?`<p class="sector-brief-headline">${esc(brief.headline)}</p>`:''}<p class="sector-brief-summary"><strong>${historical?'本期概览':'今日概览'}</strong>：${esc(brief.overview)}</p><p class="sector-brief-scope">${esc(brief.news_profile?.label||'观察ETF')} · ${sectorNewsList(brief.etf_tickers).map(esc).join('、')}${historical?'<span>历史稿件，未作为今日更新。</span>':''}</p></header>${brief.sections.map(section=>`<section class="sector-brief-section"><h3>${esc(section.title)} <small>${section.items.length} 条</small></h3>${section.items.map(item=>`<article class="sector-brief-article"><div class="sector-brief-article-meta"><span>${esc(item.source)}</span><span>${machine?'AI综述 · 页面日期已核':reviewed?'来源综述 · 日期已核':'原文摘读 · 日期已核'}</span></div><h4>${esc(item.title)}</h4><p class="sector-brief-excerpt">${esc(item.summary)}</p><p class="sector-brief-date">${sectorNewsBriefPublicationHTML(item)}</p><div class="sector-brief-article-actions">${sectorNewsSafeLink(item.source_url,'查看来源 ↗')}<button data-sector-document="${esc(item.quotes[0].document_id)}" data-sector-document-run="${esc(brief.run_id)}" data-sector-brief-item="${esc(item.item_id)}">${reviewed?'查看引文与来源':'阅读原文 ↗'}</button></div></article>`).join('')}</section>`).join('')}<p class="sector-brief-footnote">${esc(brief.disclosure||'按已保存正文摘录；转载来源归属与整篇完整性仍待核，不表示已独立核实新闻事实或ETF影响。')}</p></section>`;
}
function sectorNewsBrief(run,view,profile={}){
  const saved=sectorNewsSavedBrief(run,view,profile);if(saved)return sectorNewsSavedBriefHTML(saved);
  const today=sectorNewsToday(),docs=sectorNewsList(view?.documents),dated=docs.filter(doc=>sectorNewsPublicationDay(doc)===today),leads=docs.filter(doc=>!sectorNewsHasWebPublication(doc)&&!doc.published_at&&sectorNewsDay(doc.published_at_reported)===today),todayDocs=[...dated,...leads],bodies=todayDocs.filter(doc=>Number(doc.body_char_count)>0&&doc.body_status!=='missing');
  const label=profile.label||run?.profile?.label||'所选板块',tickers=sectorNewsList(profile.etf_tickers||run?.profile?.etf_tickers),title=todayDocs.length?todayDocs.slice(0,2).map(doc=>doc.title||'待核线索').join('；'):`${label} · 今日资讯`;
  const batchDay=sectorNewsDay(run?.started_at||run?.created_at||''),oldBatch=batchDay&&batchDay!==today;
  const summary=!run?'还没有已保存的采集结果。可在采集设置中预览并手动收集。':!view?'正在读取已保存的资讯…':!todayDocs.length?'今日暂无已取得正文的资讯。已保存的历史材料可在采集记录中查看。':!bodies.length?`${todayDocs.length} 条待核线索，正文尚未取得，暂不生成事实摘要。`:`本期保存 ${bodies.length} 篇文字，另有 ${todayDocs.length-bodies.length} 条待核线索。下方保留来源、原始摘要和独立日期；可打开已保存文字继续阅读。`;
  const invalidSaved=view?.brief_error||view?.brief?.day===today&&view.brief.status==='ready';
  return `${invalidSaved?'<p class="sector-news-error" role="status">已保存简报暂不可读，以下保留采集材料；请刷新已存资讯后重试。</p>':''}<section class="sector-brief" aria-labelledby="sector-brief-title"><header class="sector-brief-header"><div class="sector-brief-dateline"><span>资讯简报</span><time datetime="${esc(today)}">${esc(today)} · 北京时间</time></div><h3 id="sector-brief-title">${esc(title)}</h3><p class="sector-brief-summary"><strong>今日概览</strong>：${esc(summary)}</p><p class="sector-brief-scope">${esc(label)}${tickers.length?' · '+esc(tickers.join('、')):' · 尚未绑定ETF'}${oldBatch?`<span>当前读取旧批次（${esc(batchDay)}），未作为今日采集。</span>`:''}</p></header>${view&&todayDocs.length?`${dated.length?`<section class="sector-brief-section"><h3>当日资讯 <small>${dated.length} 条日期已核</small></h3>${dated.map((doc,i)=>sectorNewsBriefArticle(doc,run,{lead:i===0})).join('')}</section>`:''}${leads.length?`<section class="sector-brief-section sector-brief-clues"><h3>当日线索 <small>接口报时，发布日期待核</small></h3>${leads.map((doc,i)=>sectorNewsBriefArticle(doc,run,{lead:i===0&&!dated.length})).join('')}</section>`:''}`:''}</section>`;
}
function sectorNewsDiscoveryModel(){
  const d=sectorNewsDesk,day=d.view?.brief?.day||sectorNewsDay(d.run?.started_at||d.run?.created_at)||sectorNewsToday(),brief=sectorNewsSavedBrief(d.run,d.view,{},day),key=brief?.brief_id||d.run?.run_id||'empty:'+d.sectorId;
  const groups=brief?brief.sections.map(section=>({title:section.title,items:section.items.map(item=>({key:item.item_id,item,document:d.view.documents.find(doc=>doc.document_id===item.quotes[0].document_id)}))})):[{title:'已存材料 · 发布日期仍需分别核对',items:sectorNewsList(d.view?.documents).filter(doc=>sectorNewsPublicationDay(doc)===day||!doc.published_at&&!sectorNewsHasWebPublication(doc)&&sectorNewsDay(doc.published_at_reported)===day).map(document=>({key:'document:'+document.document_id,document}))}];
  const entries=groups.flatMap(group=>group.items);let selected=sectorNewsReading.selected.get(key)||'overview';if(selected!=='overview'&&!entries.some(entry=>entry.key===selected))selected='overview';
  return {key,day,brief,groups,entries,selected,entry:entries.find(entry=>entry.key===selected)||null,historical:day!==sectorNewsToday()};
}
function sectorNewsDiscoveryPositionKey(model,pane){return model.key+':'+(pane==='reader'?model.selected:'list')+':'+pane}
function sectorNewsDiscoveryCapture(){
  if(sectorNewsDesk.run?.run_id)sectorNewsReading.sectorRuns.set(sectorNewsDesk.sectorId,sectorNewsDesk.run.run_id);
  const model=sectorNewsDiscoveryModel(),host=$('sector-news-panel');if(!host?.querySelector||typeof discoveryActiveMode==='function'&&discoveryActiveMode()!=='etf'||host.closest?.('[hidden]'))return;
  for(const [pane,selector] of [['list','.discovery-news-list'],['reader','.discovery-news-reading']]){const node=host.querySelector(selector);if(node&&(!node.getClientRects||node.getClientRects().length))sectorNewsReading.positions.set(node.dataset?.positionKey||sectorNewsDiscoveryPositionKey(model,pane),node.scrollTop||0)}
}
function sectorNewsDiscoveryContext(){
  if(page!=='subscriptions'||sectorNewsDesk.surface!=='discovery'||typeof discoveryActiveMode==='function'&&discoveryActiveMode()!=='etf')return null;
  const model=sectorNewsDiscoveryModel(),profile=sectorNewsProfile(),entry=model.entry;
  // This context is for ETF questions only. It is not a supported /record source.
  return {type:'etf_news',sector_id:sectorNewsDesk.sectorId,etf_symbol:sectorNewsProfileSymbol(profile),label:profile?.label||sectorNewsDesk.run?.profile?.label||'',run_id:sectorNewsDesk.run?.run_id||null,brief_id:model.brief?.brief_id||null,day:model.day,item_id:entry?.item?.item_id||null,title:entry?.item?.title||entry?.document?.title||model.brief?.title||'',summary:entry?.item?.summary||model.brief?.overview||'',source_url:entry?.document?.url||null,record_source_supported:false};
}
function sectorNewsDiscoveryToolbar({profiles,selected,disabled}){
  const d=sectorNewsDesk,online=sectorNewsOnlineDesk,sector=d.sectorId,attempt=online.attempts.get(sector),entry=online.jobs.get(online.activeBySector.get(sector)),config=sectorNewsOnlineConfiguration(),supported=sectorNewsOnlineScopeSupported(),busy=attempt?.pending||sectorNewsOnlineRunning(entry?.job),ready=attempt?.uncertain||supported&&config?.configured===true,model=sectorNewsDiscoveryModel();
  const runs=sectorNewsList(d.catalogue?.recent_runs||d.catalogue?.runs).filter(run=>(run.profile?.sector_id||run.sector_id)===sector&&run.run_id),seen=new Set();if(d.run&&!runs.some(run=>run.run_id===d.run.run_id))runs.unshift(d.run);
  const options=runs.filter(run=>!seen.has(run.run_id)&&seen.add(run.run_id)).map(run=>({id:run.run_id,day:sectorNewsDesk.savedViews.get(run.run_id)?.brief?.day||sectorNewsDay(run.started_at||run.created_at)||'日期待核'}));
  return `<div id="discovery-news-toolbar" class="discovery-news-toolbar"><label class="discovery-news-etf"><span class="sr-only">观察ETF</span><select data-sector-select aria-label="观察ETF" ${disabled?'disabled':''}>${profiles.map(profile=>`<option value="${esc(profile.sector_id)}" ${profile.sector_id===sector?'selected':''}>${esc(sectorNewsProfileLabel(profile))}</option>`).join('')}</select></label><label class="discovery-news-edition"><span class="sr-only">资讯日期与已存版本</span><select data-sector-edition aria-label="资讯日期与已存版本" ${d.viewLoading?'disabled':''}>${options.length?options.map((option,index)=>`<option value="${esc(option.id)}" ${option.id===d.run?.run_id?'selected':''}>${esc(option.day)}${option.day===sectorNewsToday()?' · 今日':' · 历史'}${options.filter(other=>other.day===option.day).length>1?' · 版本 '+(index+1):''}</option>`).join(''):`<option value="">${esc(sectorNewsToday())} · 暂无日报</option>`}</select></label><button class="primary" data-sector-online-start ${!ready||busy||d.starting?'disabled':''}>${busy?'生成中…':attempt?.uncertain?'核对上次请求':'搜索并生成日报'}</button></div>`;
}
function sectorNewsDiscoveryMessages(){
  const d=sectorNewsDesk,online=sectorNewsOnlineDesk,entry=online.jobs.get(online.activeBySector.get(d.sectorId)),config=sectorNewsOnlineConfiguration(),profile=sectorNewsProfile(),attempt=online.attempts.get(d.sectorId),model=sectorNewsDiscoveryModel();
  let html=d.catalogueError?`<p class="sector-news-error" role="alert">${esc(d.catalogueError)}</p>`:'';if(d.error)html+=`<p class="sector-news-error" role="alert">${esc(d.error)}</p>`;
  if(entry){const job=entry.job,completed=job.status==='completed'&&sectorNewsOnlineHasBrief(job),current=job.run_id===d.run?.run_id;html+=`<div class="discovery-news-job" role="status"><span>${esc(sectorNewsOnlineJobLabel(job))}</span>${completed&&!current?`<button data-sector-online-open="${esc(job.job_id)}">${job.no_new_material===true?'查看保留日报':'查看新日报'} →</button>`:''}${sectorNewsChannelButton(job)}${entry.readError?`<button data-sector-online-check="${esc(job.job_id)}">核对任务状态</button>`:''}</div>`;if(entry.resultError)html+=`<p class="small muted">${esc(entry.resultError)}</p>`}
  if(!entry&&sectorNewsChannelAvailable(config?.latest_job))html+=`<div class="discovery-news-job">${sectorNewsChannelButton(config.latest_job)}</div>`;
  if(attempt?.error)html+=`<p class="small muted" role="status">${esc(attempt.error)}</p>`;
  const basis=profile?.holdings_basis||{},classification=profile?.classification?.label||'';html+=`<div class="discovery-news-meta-line"><span>${model.brief?`${esc(model.day)} · ${model.entries.length} 条资讯${model.historical?' · 历史回顾':''}`:d.viewLoading?'正在核对已存资讯…':'暂无可发布日报'}</span><span>${esc(classification)}${basis.report_period_end?' · 持仓报告期 '+esc(basis.report_period_end):''}</span><button data-sector-catalogue ${d.catalogueLoading?'disabled':''}>${d.catalogueLoading?'读取中…':'刷新已存'}</button></div>`;
  if(profile?.status==='preparing'||online.profilePreparing.has(d.sectorId))html+=`<p class="small muted" role="status">正在识别板块与读取已披露持仓，完成后可生成日报。</p>`;
  else if(config?.configured===false)html+=`<p class="small muted">在线搜索需要配置。<a href="#settings/news">查看采集设置 →</a></p>`;
  else if(profile?.status&&!supportedNewsProfile(profile))html+=`<p class="small muted">基础资料尚未准备。<a href="#settings/news">到设置识别板块与持仓 →</a></p>`;
  return html;
}
function supportedNewsProfile(profile){return ['ready','partial','needs_confirmation'].includes(profile?.status)}
function sectorNewsDiscoveryList(model){
  return `<button class="discovery-news-list-item discovery-news-overview${model.selected==='overview'?' is-selected':''}" data-sector-news-item="overview" aria-current="${model.selected==='overview'?'true':'false'}"><span class="discovery-news-list-kicker">${model.historical?'本期概览':'今日概览'}</span><strong>${esc(model.brief?.headline||model.brief?.title||(sectorNewsProfile()?.label||'ETF')+' · 资讯')}</strong><small>${esc(model.day)} · ${model.entries.length} 条${model.brief?'日期已核':'材料'}</small></button>${model.groups.filter(group=>group.items.length).map(group=>`<section class="discovery-news-group"><h3>${esc(group.title)}<span>${group.items.length}</span></h3>${group.items.map(entry=>`<button class="discovery-news-list-item${model.selected===entry.key?' is-selected':''}" data-sector-news-item="${esc(entry.key)}" aria-current="${model.selected===entry.key?'true':'false'}"><strong>${esc(entry.item?.title||entry.document?.title||'无标题材料')}</strong><small>${esc(entry.item?.source||entry.document?.publisher_reported||'来源待核')}</small><time>${entry.item?sectorNewsBriefPublicationHTML(entry.item):sectorNewsReportClock(entry.document)}</time></button>`).join('')}</section>`).join('')}${!model.entries.length?'<p class="discovery-news-list-empty">还没有可展示的资讯。生成日报后在这里逐条阅读。</p>':''}`;
}
function sectorNewsDiscoveryReader(model){
  const back='<button class="discovery-reading-back" data-discovery-show-list>← 返回资讯列表</button>',entry=model.entry,brief=model.brief;
  if(!entry)return `${back}<article class="discovery-news-overview-reader" data-sector-brief-id="${esc(brief?.brief_id||'')}"><p class="discovery-news-reader-kicker">${model.historical?'历史回顾 · 本期概览':'ETF资讯 · 今日概览'}</p><h2 id="sector-news-heading">${esc(brief?.title||sectorNewsProfile()?.label||'ETF资讯')}</h2><p class="discovery-news-reader-date">${esc(model.day)} · 北京时间${model.historical?' · 未作为今日更新':''}</p>${brief?.headline?`<p class="discovery-news-reader-headline">${esc(brief.headline)}</p>`:''}<p class="discovery-news-reader-summary">${esc(brief?.overview||(!sectorNewsDesk.run?'尚无已保存日报。选择ETF后，可通过Agent或上方按钮生成。':sectorNewsDesk.viewLoading?'正在核对保存稿件与来源…':'当前批次没有可发布日报。可切换日期查看其他日报。'))}</p>${model.groups.filter(group=>group.items.length).map(group=>`<section class="discovery-news-overview-group"><h3>${esc(group.title)}</h3>${group.items.map(row=>`<button data-sector-news-item="${esc(row.key)}">${esc(row.item?.title||row.document?.title)}<span>→</span></button>`).join('')}</section>`).join('')}<div class="discovery-news-reader-actions">${sectorNewsChannelOverviewButton()}</div><p class="discovery-news-reader-disclosure">${esc(brief?.disclosure||'材料与失败记录均保留；未核日期不补成当天，采集结果不自动进入叙事研究分母。')}</p></article>`;
  const item=entry.item,doc=entry.document,documentKey=sectorNewsDesk.run.run_id+':'+doc.document_id,cached=sectorNewsReading.documents.get(documentKey),error=sectorNewsReading.errors.get(documentKey),loading=sectorNewsReading.pending.has(documentKey),summary=item?.summary||doc.search_excerpt||'',reviewed=['reviewed_source_summary','machine_source_summary'].includes(brief?.generation_mode),machine=brief?.generation_mode==='machine_source_summary';
  let source='<p class="small muted">点击“查看引文与来源”核对保存文字。</p>';if(loading)source='<p class="small muted" role="status">正在核对保存文字、时间与引用位置…</p>';if(error)source=`<p class="sector-news-error" role="status">${esc(error)}</p>`;
  if(cached){try{if(item&&!sectorNewsBriefPublicationMatches(item,cached,model.day))throw Error('日期绑定不一致');source=sectorNewsDocumentHTML(cached,item?.quotes?.[0]||null,{excerptOnly:!!item&&reviewed,machineSummary:machine})}catch{source='<p class="sector-news-error">引文与保存文字不一致，未展示引用。请查看采集记录。</p>'}}
  return `${back}<article class="discovery-news-article" data-sector-brief-id="${esc(brief?.brief_id||'')}" data-sector-news-reading-item="${esc(entry.key)}"><p class="discovery-news-reader-kicker">${esc(item?.source||doc.publisher_reported||'来源待核')} · ${item?(machine?'AI来源综述':'来源摘读'):'采集材料'}</p><h2 id="sector-news-heading">${esc(item?.title||doc.title)}</h2><p class="discovery-news-reader-date">${item?sectorNewsBriefPublicationHTML(item):sectorNewsReportClock(doc)}</p>${summary?`<p class="discovery-news-reader-summary">${!item?'<small>检索摘要 · 尚未核对正文</small>':''}${esc(summary)}</p>`:''}<div class="discovery-news-reader-actions">${sectorNewsSafeLink(item?.source_url||doc.url,'打开原文 ↗')}<button data-sector-news-source="${esc(entry.key)}" ${loading?'disabled':''}>${cached?'重新核对来源':loading?'核对中…':reviewed?'查看引文与来源':'阅读已保存文字'}</button></div><div class="discovery-news-source" data-sector-source-slot>${source}</div><p class="discovery-news-reader-disclosure">${esc(brief?.disclosure||'保存文字与来源归属需分别核对，不自动证明事实或ETF影响。')}</p></article>`;
}
function sectorNewsDiscoveryContents(parts){
  const model=sectorNewsDiscoveryModel();
  const chat=`data-chat-kind="etf" data-chat-id="${esc(sectorNewsProfileSymbol(parts.selected)||'')}" data-chat-label="${esc(parts.selected?.label||'所选ETF')}"`;
  return `${sectorNewsDiscoveryToolbar(parts)}<div id="discovery-news-messages" aria-live="polite">${sectorNewsDiscoveryMessages()}</div><div class="discovery-news-workspace" ${chat}><nav id="discovery-news-list" class="discovery-news-list discovery-content-list" aria-label="ETF资讯列表">${sectorNewsDiscoveryList(model)}</nav><section id="discovery-news-reading" class="discovery-news-reading discovery-content-reading" aria-label="ETF资讯阅读">${sectorNewsDiscoveryReader(model)}</section></div>`;
}
async function sectorNewsDiscoverySelect(itemKey){
  const model=sectorNewsDiscoveryModel();if(itemKey!=='overview'&&!model.entries.some(entry=>entry.key===itemKey))return;sectorNewsDiscoveryCapture();sectorNewsReading.selected.set(model.key,itemKey);sectorNewsPaint();if(typeof discoverySetMode==='function')discoverySetMode('etf');if(typeof discoveryOpenReading==='function')discoveryOpenReading('etf');if(itemKey!=='overview')await sectorNewsDiscoveryReadSource();
}
async function sectorNewsDiscoveryReadSource({refresh=false}={}){
  const model=sectorNewsDiscoveryModel(),entry=model.entry,runId=sectorNewsDesk.run?.run_id;if(!entry||!runId)return;const documentId=entry.document.document_id,key=runId+':'+documentId;if(sectorNewsReading.pending.has(key)||!refresh&&sectorNewsReading.documents.has(key))return;
  sectorNewsReading.pending.set(key,true);sectorNewsReading.errors.delete(key);sectorNewsPaint();
  try{const response=await api('/api/sector-news/document',{run_id:runId,document_id:documentId}),doc=response.document||response;if(doc.document_id!==documentId||doc.body_hash!==entry.document.body_hash||doc.url!==entry.document.url)throw Error('材料身份或正文哈希不一致。');if(entry.item){if(entry.item.quotes[0].run_id!==runId||!sectorNewsBriefPublicationMatches(entry.item,doc,model.day))throw Error('来源日期与日报绑定不一致。');sectorNewsCheckedQuote(doc,entry.item.quotes[0])}sectorNewsReading.documents.set(key,doc)}
  catch{sectorNewsReading.errors.set(key,'保存文字暂未通过身份或引用核对，未展示原文。可手动重新核对；不会重新采集。')}
  finally{sectorNewsReading.pending.delete(key);sectorNewsPaint()}
}
function sectorNewsContents(){
  const d=sectorNewsDesk,c=d.catalogue;
  const title='<div class="section-title"><div><small>SECTOR BRIEF</small><h2 id="sector-news-heading">ETF板块资讯</h2></div>';
  if(!d.opened)return `${title}<button data-sector-open>查看板块采集</button></div><p class="small muted">迁入候选来源、预览本轮任务，再手动采集。与上方原有固定清单分开保存。</p>`;
  const hide=d.surface==='discovery'?'':'<button data-sector-hide>收起</button>';
  if(!c)return `${title}${hide}</div><p class="small muted">${d.catalogueLoading?'正在读取已保存的板块资讯…':'尚未读取板块资讯。'}</p>${d.catalogueError?`<p role="alert">${esc(d.catalogueError)}</p>`:''}<button data-sector-catalogue ${d.catalogueLoading?'disabled':''}>${d.catalogueLoading?'正在读取目录…':'重新读取已存资讯'}</button>`;
  const profiles=sectorNewsAvailableProfiles(c),imports=sectorNewsList(c.imports),counts=c.counts||{},sources=sectorNewsList(c.sources),recent=sectorNewsList(c.recent_runs||c.runs),hasImport=imports.length>0,selected=profiles.find(p=>p.sector_id===d.sectorId);
  const disabled=d.importing||d.previewing||d.starting||d.catalogueLoading;
  if(d.surface==='discovery')return sectorNewsDiscoveryContents({profiles,selected,disabled});
  const settings=`<div class="sector-news-controls"><div class="actions"><button data-sector-import ${disabled||c.import_available?.available===false?'disabled':''}>${d.importing?'正在迁入…':hasImport?'核对并复用来源快照':'迁入本机来源清单'}</button><button data-sector-preview class="primary" ${disabled||!hasImport||!selected?'disabled':''}>${d.previewing?'正在冻结任务…':'预览本轮任务'}</button></div></div>
    ${!hasImport?'<p class="small muted">先将本机低空资讯来源清单迁入为停用候选；不会改变原采集清单的启用状态。</p>':''}
    ${c.import_available?.available===false?`<p role="status" class="small muted">本机来源清单暂不可迁入：${esc(c.import_available.status||'未找到可核验文件')}</p>`:''}
    ${d.importReceipt?`<p role="status" class="sector-news-receipt">${d.importReceipt.reused?'已复用同一来源快照':'来源快照已迁入'}；未启用原始来源，未执行新闻采集。</p>`:''}
    <div class="sector-news-metrics"><span><b>${esc(sectorNewsCount(counts.imported_sources))}</b> 迁入来源</span><span><b>${esc(sectorNewsCount(counts.candidate_disabled_sources))}</b> 停用候选</span><span><b>${esc(sectorNewsCount(counts.approved_routes))}</b> 批准执行路由</span></div>
    ${selected?`<p class="small muted">${esc(selected.label)} · 配置 v${esc(selected.profile_version??'待核')} · ${sectorNewsList(selected.etf_tickers).length?'观察ETF：'+esc(selected.etf_tickers.join('、')):'尚未绑定ETF；不推定任何基金持仓或业务暴露。'}</p>`:''}
    ${sectorNewsFold('sources',`候选来源目录（${sources.length}项，默认不启用）`,sectorNewsSources(sources,imports))}
    ${d.plan?sectorNewsPlan(d.plan):'<p class="sector-news-next">先预览，核对关键词、来源和时间窗；确认后再手动执行。</p>'}
    <p class="small muted">定向检索用于发现材料；候选来源不等于已接通，材料不自动进入叙事研究分母。</p>`;
  const matchingRecent=recent.filter(r=>(r.profile?.sector_id||r.sector_id)===d.sectorId);
  const archivedBrief=d.view?.brief?.day&&d.view.brief.day!==sectorNewsToday()?sectorNewsSavedBrief(d.run,d.view,selected||{},d.view.brief.day):null;
  const records=`${archivedBrief?sectorNewsFold('history-brief','历史资讯简报',sectorNewsSavedBriefHTML(archivedBrief,{historical:true})):''}${d.run?sectorNewsRun(d.run,d.view):'<p class="small muted">所选板块还没有已保存批次。</p>'}${matchingRecent.length?sectorNewsFold('recent','已保存的运行记录',`<ul class="sector-news-recent">${matchingRecent.map(r=>`<li><span><b>${esc(r.profile?.label||r.sector_label||r.profile?.sector_id||r.sector_id||'已存批次')}</b> · ${esc(sectorNewsStatus(r.status))}<small>${esc(r.started_at||r.created_at||'启动时间待核')}</small></span><button data-sector-run="${esc(r.run_id)}">查看回执</button></li>`).join('')}</ul>`):''}`;
  return `${title}${hide}</div><div class="sector-news-controls sector-brief-controls"><label>观察ETF<select data-sector-select ${disabled?'disabled':''}>${profiles.map(p=>`<option value="${esc(p.sector_id)}" ${p.sector_id===d.sectorId?'selected':''}>${esc(sectorNewsProfileLabel(p))}</option>`).join('')}</select></label><button data-sector-catalogue ${d.catalogueLoading||d.importing?'disabled':''}>${d.catalogueLoading?'正在读取…':'刷新已存资讯'}</button></div>${d.catalogueError?`<p role="alert">${esc(d.catalogueError)}；保留上次已读目录。</p>`:''}${d.error?`<p class="sector-news-error" role="alert">${esc(d.error)}</p>`:''}${sectorNewsOnlinePanel(selected||{})}${sectorNewsBrief(d.run,d.view,selected||{})}${sectorNewsFold('settings','采集设置',settings)}${sectorNewsFold('records','采集记录与缺口',records)}`;
}
function sectorNewsSources(sources,imports){
  return `<p class="small muted">保留本机原始编号、标签、行位置与哈希。路由映射只表示允许通过指定聚合接口检索，不表示原站已独立接通。</p>${imports.map(i=>`<dl class="sector-news-meta"><dt>清单版本 / 迁入时间</dt><dd>${esc(i.source_registry_version||'未核')} / ${esc(i.imported_at||'未核')}</dd><dt>原工作簿 SHA-256</dt><dd><code>${esc(i.workbook_sha256||'未取得')}</code></dd><dt>内容 SHA-256</dt><dd><code>${esc(i.content_sha256||'未取得')}</code></dd></dl>`).join('')}<div class="sector-news-table-scroll"><table><thead><tr><th>原始编号</th><th>信源</th><th>状态 / 路由</th><th>原表定位</th></tr></thead><tbody>${sources.map(s=>`<tr><td>${esc(s.source_id||s.id)}</td><td>${esc(s.label)}</td><td>候选 · 停用${s.route_mapping?`<small>${esc(s.route_mapping.publisher||s.route_mapping.source_id)} · ${esc(sectorNewsStatus(s.route_mapping.status))}</small>`:'<small>尚无批准接入路由</small>'}</td><td>${esc(s.original_sheet||'未核')} · ${esc(s.original_row??'未核')}</td></tr>`).join('')||'<tr><td colspan="4">还没有迁入候选来源。</td></tr>'}</tbody></table></div>`;
}
function sectorNewsPlan(plan){
  const d=sectorNewsDesk,tasks=sectorNewsList(plan.tasks),window=plan.window||{},profile=plan.profile||{},started=d.startedPlans.has(plan.plan_id),busy=d.starting||sectorNewsRunning(d.run),limits=plan.limits||{};
  const bodyLimits=Number.isFinite(limits.max_article_candidates_per_task)?`每报最多尝试 ${sectorNewsCount(limits.max_article_candidates_per_task)} 篇正文，最多 ${sectorNewsCount(limits.max_body_requests_per_task)} 次正文页面请求（含跳转）；总计最多 ${sectorNewsCount(limits.max_body_requests)} 次正文页面请求。`:`每报最多读取 ${sectorNewsCount(limits.max_body_requests_per_task)} 篇正文，总计最多 ${sectorNewsCount(limits.max_body_requests)} 次正文读取。`;
  const limitsText=`本轮回看 ${sectorNewsCount(window.lookback_days)} 天，共 ${tasks.length} 个手动任务。每个检索最多 ${sectorNewsCount(limits.pages_per_query)} 页，每页 ${sectorNewsCount(limits.page_size)} 条；${bodyLimits}`;
  return `<section class="sector-news-plan" aria-labelledby="sector-news-plan-title"><div class="section-title"><h3 id="sector-news-plan-title">本轮任务预览</h3><span class="chip grey">${started?'已有运行记录':'尚未采集'}</span></div><dl class="sector-news-meta"><dt>板块配置</dt><dd>${esc(profile.label||plan.sector_id||d.sectorId)} · v${esc(plan.profile_version??profile.profile_version??'未核')}</dd><dt>冻结时间窗</dt><dd>${esc(window.start||'未取得')} → ${esc(window.cutoff||'未取得')}（${esc(window.timezone||'时区未核')}）</dd></dl>${sectorNewsFold('plan-identity','冻结版本与原始哈希',`<dl class="sector-news-meta"><dt>计划编号</dt><dd><code>${esc(plan.plan_id)}</code></dd><dt>计划 SHA-256</dt><dd><code>${esc(plan.plan_hash||plan.hash||'未取得')}</code></dd><dt>来源快照</dt><dd><code>${esc(plan.import_id||'未取得')}</code></dd></dl>`)}<p><b>${tasks.length}</b> 个实际待执行任务。候选目录中其他来源不在本轮执行范围。</p><ol class="sector-news-tasks">${tasks.map(t=>`<li><b>${esc(t.source_label||t.publisher||t.source_id)}</b><span>${esc(t.query||'关键词未取得')}</span><small>${sectorNewsAcceptedLabels(t)}</small><small>${esc(t.task_id||t.id)} · ${esc(t.adapter||'路由未核')} · ${esc(sectorNewsStatus(t.state||'pending'))}</small></li>`).join('')}</ol>${limitsText?sectorNewsFold('limits','本轮采集上限与覆盖边界',`<p class="small muted">${esc(limitsText)}</p><p class="small muted">保留接口返回候选与失败记录；这是定向资讯，不代表全网覆盖。仅手动执行，不自动追赶历史水位；未知数量不补成零。</p>`):''}<div class="actions"><button class="primary" data-sector-start="${esc(plan.plan_id)}" ${busy||started||!tasks.length?'disabled':''}>${d.starting?'正在提交…':started?'本计划已有运行记录':'按此预览手动采集一轮'}</button><span class="small muted">点击后才访问新闻源；不调用模型。</span></div></section>`;
}
function sectorNewsRun(run,view){
  const tasks=sectorNewsList(view?.tasks),docs=sectorNewsList(view?.documents),coverage=view?.coverage||{},gaps=sectorNewsList(view?.gaps),d=sectorNewsDesk;
  return `<section class="sector-news-run" aria-labelledby="sector-news-run-title"><div class="section-title"><div><h3 id="sector-news-run-title">${esc(run.profile?.label||'本批')} · ${esc(sectorNewsStatus(run.status))}</h3><small>${esc(run.run_id)}</small></div><button data-sector-run="${esc(run.run_id)}" ${d.viewLoading?'disabled':''}>${d.viewLoading?'正在读取…':'刷新本批回执'}</button></div><p class="small muted">启动 ${esc(run.started_at||'未核')} · 结束 ${esc(run.finished_at||'尚未结束')} · 只刷新本批已知任务状态，不重新采集。</p>${run.failure_code?`<p class="sector-news-error">本批失败记录：${esc(sectorNewsErrorText(run.failure_code))}${run.manual_review_required?'；需人工核对，不自动重试。':''}</p>`:''}${view?`<div class="sector-news-metrics"><span><b>${esc(sectorNewsCount(coverage.completed_task_count))} / ${esc(sectorNewsCount(coverage.task_count))}</b> 任务成功完成</span><span><b>${esc(sectorNewsCount(coverage.candidate_count))}</b> 候选</span><span><b>${esc(sectorNewsCount(coverage.captured_text_count))}</b> 取得文字</span><span><b>${esc(sectorNewsCount(coverage.dated_count))}</b> 日期核对通过</span><span><b>${esc(sectorNewsCount(coverage.in_window_count))}</b> 时间窗内</span></div><div class="sector-news-table-scroll"><table><thead><tr><th>任务</th><th>状态</th><th>候选 / 文字 / 日期已核 / 窗内</th><th>失败与缺失</th></tr></thead><tbody>${tasks.map(t=>`<tr><td>${esc(t.source_label||t.publisher||t.source_id)}<small>${esc(t.query)}</small><small>${sectorNewsAcceptedLabels(t)}</small><small>请求 ${esc(sectorNewsCount(t.request_count))} · 接口返回 ${esc(sectorNewsCount(t.provider_rows))} · 来源未命中 ${esc(sectorNewsCount(t.filtered_publisher_count))}</small></td><td>${esc(sectorNewsStatus(t.status))}</td><td>${[t.candidate_count,t.captured_text_count,t.dated_count,t.in_window_count].map(sectorNewsCount).map(esc).join(' / ')}</td><td>${sectorNewsTaskObservations(t)}</td></tr>`).join('')||'<tr><td colspan="4">等待逐任务回执。</td></tr>'}</tbody></table></div><p class="small muted">正文取得不等于整篇完整性已核；保留时间窗外、日期不明及未取得正文的候选。不是叙事指标的分子或分母。</p>${sectorNewsFold('run-gaps','失败、缺失与覆盖说明',`<ul>${gaps.map(g=>`<li>${esc(sectorNewsErrorText(g))}${g.task_id?' · '+esc(g.task_id):''}${g.count!==undefined?' · '+esc(sectorNewsCount(g.count)):''}</li>`).join('')||'<li>没有额外失败码；全量覆盖仍未认证。</li>'}</ul><p class="small muted">接口分页、来源标签、转载归属、正文完整性与日期精度均需分别核对。定向采集不能证明某叙事没有被讨论。</p>`)}<h4>候选材料 · ${docs.length}</h4><ul class="sector-news-documents">${docs.map(doc=>`<li><div><b>${esc(doc.title||'无标题候选')}</b><p>${esc(doc.publisher_reported||doc.original_publisher||'来源归属待核')} · ${sectorNewsHasWebPublication(doc)?sectorNewsReportClock(doc):esc(doc.published_at?doc.published_at+'（日期已核）':doc.published_at_reported?doc.published_at_reported+'（接口报时，未核）':'发布日期未取得')}</p><small>${esc(sectorNewsStatus(doc.window_status))} · ${doc.body_status==='missing'?'正文未取得':'已保存文字，完整性待核'}</small></div><button data-sector-document="${esc(doc.document_id)}" data-sector-document-run="${esc(run.run_id)}">查看保存文字</button></li>`).join('')||'<li>本批尚无已保存候选；请看任务状态及失败记录。</li>'}</ul>`:'<p role="status">正在读取本批任务和材料回执…</p>'}</section>`;
}
function sectorNewsPaint(){
  if(page==='settings'&&typeof updateSettingsNews==='function')updateSettingsNews();
  const host=$('sector-news-panel');if(!host)return;const html=sectorNewsContents();
  if(sectorNewsDesk.surface!=='discovery'||!host.querySelector||!document.createElement){host.innerHTML=html;return}
  sectorNewsDiscoveryCapture();const model=sectorNewsDiscoveryModel(),template=document.createElement('div');template.innerHTML=html;
  const ids=['discovery-news-toolbar','discovery-news-messages','discovery-news-list','discovery-news-reading'];
  if(!host.querySelector('#discovery-news-list'))host.innerHTML=html;
  else for(const id of ids){const current=host.querySelector('#'+id),next=template.querySelector('#'+id);if(current&&next&&current.innerHTML!==next.innerHTML)current.innerHTML=next.innerHTML}
  const workspace=host.querySelector('.discovery-news-workspace'),nextWorkspace=template.querySelector('.discovery-news-workspace');for(const key of ['chatKind','chatId','chatLabel'])if(workspace&&nextWorkspace)workspace.dataset[key]=nextWorkspace.dataset[key];
  for(const [pane,id] of [['list','discovery-news-list'],['reader','discovery-news-reading']]){const node=host.querySelector('#'+id),key=sectorNewsDiscoveryPositionKey(model,pane);if(node&&node.dataset.positionKey!==key){node.dataset.positionKey=key;node.scrollTop=sectorNewsReading.positions.get(key)||0}}
  if(typeof discoverySizeWorkspace==='function')discoverySizeWorkspace();
}
function sectorNewsStopPoll(){if(sectorNewsDesk.pollTimer!==null){clearTimeout(sectorNewsDesk.pollTimer);sectorNewsDesk.pollTimer=null}}
function sectorNewsSchedulePoll(){
  sectorNewsStopPoll();const d=sectorNewsDesk;
  if(!sectorNewsVisible()||!sectorNewsRunning(d.run)||!sectorNewsRunId(d.run))return;
  const id=sectorNewsRunId(d.run),serial=d.serial;
  d.pollTimer=setTimeout(()=>{d.pollTimer=null;if(d.serial===serial&&sectorNewsRunId(d.run)===id&&sectorNewsVisible())guarded(()=>sectorNewsReadRun(id,{poll:true}))()},2000);
}
async function sectorNewsAutoReadLatest({refresh=false}={}){
  const d=sectorNewsDesk;
  const pendingPlan=d.plan&&!d.startedPlans.has(d.plan.plan_id);
  if(!sectorNewsVisible()||!d.catalogue||d.run&&!refresh||pendingPlan||d.previewing||d.starting||d.viewLoading||sectorNewsRunning(d.run))return;
  const recent=sectorNewsList(d.catalogue.recent_runs||d.catalogue.runs).filter(r=>(r.profile?.sector_id||r.sector_id)===d.sectorId&&r.run_id).map((run,index)=>({run,index,time:Date.parse(run.started_at||run.created_at||'')}));
  recent.sort((a,b)=>Number.isFinite(a.time)&&Number.isFinite(b.time)?b.time-a.time||a.index-b.index:a.index-b.index);
  const published=d.catalogue.latest_published_runs?.[d.sectorId],run=published?.run_id&&(published.profile?.sector_id||published.sector_id)===d.sectorId?published:recent[0]?.run;if(!run)return;
  const cached=d.savedViews.get(run.run_id);
  if(cached&&!refresh){d.run=cached.run;d.view=cached;sectorNewsPaint();sectorNewsSchedulePoll();return}
  if(d.latestReadAttempts.has(run.run_id)&&!refresh){if(!d.run){d.error='该批次回执尚未读完整；请在采集记录中手动查看，不会自动重试。';sectorNewsPaint()}return}
  d.latestReadAttempts.add(run.run_id);
  await sectorNewsReadRun(run.run_id);
}
function bindSectorNewsBrief(){
  if(page!=='subscriptions'||sectorNewsDesk.surface!=='discovery'||!$('sector-news-panel'))return;
  sectorNewsDesk.opened=true;
  sectorNewsScheduleProfileRead();
  return Promise.allSettled([sectorNewsOnlineReadConfiguration(),!sectorNewsDesk.catalogue||sectorNewsDesk.catalogueNeedsRefresh?guarded(sectorNewsCatalogue)({refresh:false}):guarded(sectorNewsAutoReadLatest)()]);
}
async function sectorNewsCatalogue({refresh=false}={}){
  const d=sectorNewsDesk;if(d.catalogueLoading)return;d.catalogueLoading=true;d.catalogueError='';sectorNewsPaint();
  try{const result=await api('/api/sector-news/catalogue'),c=result.catalogue||result;if(!Array.isArray(c.profiles)||!Array.isArray(c.sources)||!Array.isArray(c.imports))throw Error('来源目录返回格式不完整，未替换已存页面。');d.catalogue=c;d.catalogueNeedsRefresh=false;const profiles=sectorNewsAvailableProfiles(c);if(!profiles.some(p=>p.sector_id===d.sectorId)){d.sectorId=profiles[0]?.sector_id||'';d.run=null;d.view=null;d.plan=null;d.serial++;sectorNewsOnlineDesk.displayEpoch++;sectorNewsOnlineProjectConfiguration();if(d.surface==='discovery')void sectorNewsOnlineReadConfiguration()}await sectorNewsAutoReadLatest({refresh});sectorNewsScheduleProfileRead()}
  catch(err){d.catalogueError=err.message}
  finally{d.catalogueLoading=false;sectorNewsPaint()}
}
async function sectorNewsImport(){
  const d=sectorNewsDesk;if(d.importing||d.previewing||d.starting||d.catalogueLoading)return;d.importing=true;d.error='';sectorNewsPaint();
  try{const result=await api('/api/sector-news/import',{});d.importReceipt={reused:result.reused===true};await sectorNewsCatalogue()}
  catch(err){d.error=err.message}
  finally{d.importing=false;sectorNewsPaint()}
}
function sectorNewsSelect(sectorId){
  const d=sectorNewsDesk;if(!d.catalogue?.profiles.some(p=>p.sector_id===sectorId))return;
  sectorNewsDiscoveryCapture();
  sectorNewsOnlineDesk.displayEpoch++;
  d.sectorId=sectorId;d.plan=null;d.run=null;d.view=null;d.error='';d.previewing=false;d.viewLoading=false;d.previewSerial++;d.serial++;d.documentSerial++;sectorNewsStopPoll();sectorNewsPaint();
  const savedRun=sectorNewsReading.sectorRuns.get(sectorId),saved=sectorNewsDesk.savedViews.get(savedRun);if(saved&&(saved.run.profile?.sector_id||saved.run.sector_id)===sectorId){d.run=saved.run;d.view=saved;sectorNewsPaint()}
  const hadConfiguration=sectorNewsOnlineDesk.configurationAttempted;sectorNewsOnlineProjectConfiguration();if(d.surface==='discovery'||hadConfiguration)void sectorNewsOnlineReadConfiguration();sectorNewsScheduleProfileRead();
  guarded(sectorNewsAutoReadLatest)();
}
function sectorNewsStopProfileReads(){for(const entry of sectorNewsOnlineDesk.profilePolls.values())if(entry.timer!==null){clearTimeout(entry.timer);entry.timer=null}}
function sectorNewsScheduleProfileRead(){
  const sector=sectorNewsDesk.sectorId,online=sectorNewsOnlineDesk;sectorNewsStopProfileReads();if(!sectorNewsVisible()||sectorNewsProfile(sector)?.status!=='preparing'||online.configurations.get(sector)?.error)return;let entry=online.profilePolls.get(sector);if(!entry){entry={reads:0,timer:null};online.profilePolls.set(sector,entry)}if(entry.reads>=30)return;
  entry.timer=setTimeout(async()=>{entry.timer=null;if(!sectorNewsVisible()||sectorNewsDesk.sectorId!==sector)return;entry.reads++;await sectorNewsOnlineReadConfiguration({refresh:true,sector});if(sectorNewsDesk.sectorId===sector)await sectorNewsCatalogue({refresh:false})},2000);
}
async function sectorNewsPrepareProfile(symbol){
  const sector=sectorNewsDesk.sectorId,online=sectorNewsOnlineDesk;if(symbol!==sectorNewsProfileSymbol(sectorNewsProfile(sector))||online.profilePreparing.has(sector)||sectorNewsProfile(sector)?.status==='preparing')return;
  online.profilePreparing.add(sector);online.profileErrors.delete(sector);online.profilePolls.delete(sector);sectorNewsPaint();
  try{await api('/api/etf/news-profile/prepare',{symbol});await sectorNewsCatalogue();await sectorNewsOnlineReadConfiguration({refresh:true,sector});sectorNewsScheduleProfileRead()}
  catch(error){online.profileErrors.set(sector,'基础资料未读完；保留原有日报，可手动重新核对。没有启动新闻搜索或模型生成。')}
  finally{online.profilePreparing.delete(sector);sectorNewsPaint()}
}
async function sectorNewsPreview(){
  const d=sectorNewsDesk;if(d.previewing||d.starting||d.importing||!d.sectorId)return;
  sectorNewsOnlineDesk.displayEpoch++;
  const sector=d.sectorId,serial=++d.previewSerial;d.previewing=true;d.error='';d.plan=null;d.run=null;d.view=null;d.serial++;sectorNewsStopPoll();sectorNewsPaint();
  try{const result=await api('/api/sector-news/preview',{sector_id:sector}),plan=result.plan||result;if(serial!==d.previewSerial||sector!==d.sectorId)return;if(!plan.plan_id||!Array.isArray(plan.tasks)||(plan.profile?.sector_id||plan.sector_id)!==sector)throw Error('预览身份与当前板块不一致，未启用执行。');d.plan=plan}
  catch(err){if(serial===d.previewSerial&&sector===d.sectorId)d.error=err.message}
  finally{if(serial===d.previewSerial&&sector===d.sectorId){d.previewing=false;sectorNewsPaint()}}
}
async function sectorNewsStart(planId){
  const d=sectorNewsDesk;if(d.starting||d.importing||d.previewing||sectorNewsRunning(d.run)||!d.plan||d.plan.plan_id!==planId||d.startedPlans.has(planId))return;
  const serial=++d.serial,sector=d.sectorId;d.starting=true;d.error='';sectorNewsPaint();
  try{const result=await api('/api/sector-news/start',{plan_id:planId}),run=result.run||result;if(!run.run_id||run.plan_id!==planId)throw Error('启动回执身份不匹配；请刷新已存运行记录核对，勿重复提交。');d.startedPlans.set(planId,run.run_id);if(serial!==d.serial||sector!==d.sectorId||d.plan?.plan_id!==planId)return;d.run=run;d.view=null;await sectorNewsReadRun(run.run_id)}
  catch(err){if(serial===d.serial&&sector===d.sectorId)d.error=err.message+' 请先刷新已存记录核对；系统不会自动再次提交。'}
  finally{d.starting=false;sectorNewsPaint()}
}
async function sectorNewsReadRun(runId,{poll=false,manual=false}={}){
  const d=sectorNewsDesk;if(!runId||d.viewLoading)return;
  if(poll&&(!sectorNewsVisible()||sectorNewsRunId(d.run)!==runId||!sectorNewsRunning(d.run)))return;
  if(manual){sectorNewsDiscoveryCapture();sectorNewsOnlineDesk.displayEpoch++}
  const serial=++d.serial,sector=d.sectorId;d.viewLoading=true;d.error='';sectorNewsStopPoll();sectorNewsPaint();
  try{const result=await api('/api/sector-news/view',{run_id:runId}),view=result.view||result;if(!view.run||view.run.run_id!==runId||!Array.isArray(view.tasks)||!Array.isArray(view.documents)||(view.run.profile?.sector_id||view.run.sector_id)&&(view.run.profile?.sector_id||view.run.sector_id)!==sector)throw Error('批次回执身份或结构不一致，未替换现有记录。');if(serial>=(d.savedViewSerials.get(runId)||0)){d.savedViews.set(runId,view);d.savedViewSerials.set(runId,serial)}if(serial!==d.serial||sector!==d.sectorId)return;d.run=view.run;d.view=view;if(view.run.plan_id)d.startedPlans.set(view.run.plan_id,runId);sectorNewsSchedulePoll()}
  catch(err){if(serial===d.serial&&sector===d.sectorId)d.error=err.message+' 本批不会自动重试采集。'}
  finally{if(serial===d.serial&&sector===d.sectorId){d.viewLoading=false;sectorNewsPaint()}}
}
function sectorNewsCheckedQuote(doc,quote){
  const body=typeof doc.body==='string'?doc.body:'';
  const chars=Array.from(body);
  if(!quote||quote.document_id!==doc.document_id||quote.body_hash!==doc.body_hash||!Number.isSafeInteger(quote.start)||!Number.isSafeInteger(quote.end)||quote.start<0||quote.end<=quote.start||quote.end>chars.length||chars.slice(quote.start,quote.end).join('')!==quote.quote)throw Error('原文摘读定位与保存正文不一致，未展示错配引文。');
  return chars;
}
function sectorNewsDocumentBody(doc,quote=null){
  const body=typeof doc.body==='string'?doc.body:'';
  if(!quote)return esc(body);
  const chars=sectorNewsCheckedQuote(doc,quote);
  return `${esc(chars.slice(0,quote.start).join(''))}<mark class="sector-news-quote" tabindex="-1">${esc(quote.quote)}</mark>${esc(chars.slice(quote.end).join(''))}`;
}
function sectorNewsShortQuoteHTML(doc,quote,{machineSummary=false}={}){
  sectorNewsCheckedQuote(doc,quote);
  if(Array.from(quote.quote).length>25)throw Error('来源短引超过展示上限，未转贴完整文章。');
  return `<p class="sector-news-quote-label">原文短引</p><blockquote class="sector-news-source-quote"><mark class="sector-news-quote" tabindex="-1">${esc(quote.quote)}</mark></blockquote><p class="small muted">资讯卡片为${machineSummary?'AI综述，仍需语义复核':'编辑综述'}，以上仅为原文短引。请打开来源页面阅读全文。</p>`;
}
function sectorNewsDocumentHTML(doc,quote=null,{excerptOnly=false,machineSummary=false}={}){
  const gaps=sectorNewsList(doc.gaps),body=typeof doc.body==='string'?doc.body:'',excerpt=typeof doc.search_excerpt==='string'?doc.search_excerpt:'',web=sectorNewsHasWebPublication(doc),evidence=doc.publication_evidence||{};
  const sourceMetadata=web?`<dt>来源页面标注</dt><dd>${esc(doc.publisher_reported||'未取得')} · 归属待独立核实</dd><dt>取证方式</dt><dd>${doc.source_kind==='machine_web_source_text'?'Agent网页读取与日期位置校验，尚未完成独立语义复核':'网页原文复核归档'}</dd>`:`<dt>接口报告来源</dt><dd>${esc(doc.publisher_reported||'未取得')}${doc.publisher_verified===true?' · 归属已核':' · 归属待核'}</dd><dt>页面来源标注</dt><dd>${esc(doc.page_publisher_reported||'未取得')}</dd><dt>取得渠道</dt><dd>${esc(doc.source_kind||'未核')}</dd>`;
  const publicationMetadata=web?`<dt>发布日期核验</dt><dd>${sectorNewsReportClock(doc)}</dd><dt>页面原始日期</dt><dd>${esc(evidence.display||'未取得')}</dd><dt>原页面时区</dt><dd>${esc(evidence.timezone||'未取得')}</dd><dt>日期精度</dt><dd>${doc.publication_precision==='day'?'仅日期；未取得具体发布时间':doc.publication_precision==='minute'?'分钟':doc.publication_precision==='second'?'秒':'未核'}</dd><dt>日期文字位置</dt><dd>${Number.isSafeInteger(evidence.start)&&Number.isSafeInteger(evidence.end)?`字符 ${evidence.start}—${evidence.end}（Unicode，左闭右开）`:'未取得'}</dd><dt>原页面文字 SHA-256</dt><dd><code>${esc(evidence.raw_page_sha256||'未取得')}</code></dd>`:`<dt>核对通过发布日期</dt><dd>${esc(doc.published_at||'未取得')}${doc.publication_precision?' · '+esc(doc.publication_precision==='second_provider_plus_page_minute_agreement'?'页面与接口核对至分钟；秒值来自接口':doc.publication_precision==='provider_reported_second_unverified'?'仅接口报时，未核实发布日期':doc.publication_precision):''}</dd><dt>页面显示发布日期</dt><dd>${esc(doc.page_publication_display||'未取得')}</dd><dt>接口原始日期</dt><dd>${esc(doc.published_at_reported||'未取得')}</dd><dt>页面与接口分钟核对</dt><dd>${doc.page_search_minute_matches===true?'核对一致':doc.page_search_minute_matches===false?'存在冲突':'未核清'}</dd>`;
  const inherited=doc.inherited_from?`<dt>保留既有材料</dt><dd>沿用已保存原文及其原日期口径；本次归档不视为再次发布。<small>${esc(doc.inherited_from.run_id||'')} · ${esc(doc.inherited_from.document_id||'')}</small></dd>`:'';
  const metadata=`<dl class="sector-news-meta"><dt>原始发布者</dt><dd>${esc(doc.original_publisher||'未核实')}</dd>${sourceMetadata}${publicationMetadata}<dt>日期依据</dt><dd>${esc(doc.publication_basis||'未核')}</dd><dt>编辑日期</dt><dd>${esc(doc.edited_at||'未取得；不以发布日期代替')}</dd><dt>原始链接</dt><dd>${sectorNewsSafeLink(doc.url,'打开原始链接 ↗')||'未取得可用链接'}</dd>${doc.resolved_url?`<dt>正文页面链接</dt><dd>${sectorNewsSafeLink(doc.resolved_url,'打开正文页面 ↗')||'链接未通过检查'}</dd>`:''}<dt>采集时间</dt><dd>${esc(doc.captured_at||'未取得')}</dd><dt>本项目可得时间</dt><dd>${esc(doc.available_at||'未取得')}</dd><dt>正文 SHA-256</dt><dd><code>${esc(doc.body_hash||'未取得')}</code></dd>${quote?`<dt>原文摘读位置</dt><dd>字符 ${quote.start}—${quote.end}（Unicode，左闭右开）</dd>`:''}<dt>保存字符数 / 完整性</dt><dd>${esc(sectorNewsCount(doc.body_char_count))} / ${doc.body_complete===true?'系统标记完整（仍需人工核对来源）':'整篇完整性尚未认证'}</dd>${inherited}</dl><p class="sector-news-boundary">保存文字不代表原站事实已认证；${web?'来源标注尚未独立核实':'转载来源标签不自动升级为原始发布者'}。本文不自动进入研究分母。</p>${gaps.length?`<ul class="small muted">${gaps.map(g=>`<li>${esc(sectorNewsErrorText(g))}</li>`).join('')}</ul>`:''}`;
  return `<article class="sector-news-reader"${excerptOnly?' data-sector-source-kind="'+(machineSummary?'machine_summary_source':'reviewed_summary_source')+'"':''}><p class="small muted">${esc(doc.publisher_reported||doc.original_publisher||'来源归属待核')}</p><h3>${esc(doc.title||'无标题候选')}</h3><p class="small muted">${sectorNewsReportClock(doc)}</p>${sectorNewsSafeLink(doc.url)}${body?excerptOnly?sectorNewsShortQuoteHTML(doc,quote,{machineSummary}):`<div class="sector-news-original" aria-label="完整保存文字">${sectorNewsDocumentBody(doc,quote)}</div>`:`<p class="empty">尚未取得正文；保留候选信息和缺失记录。</p>${!excerptOnly&&excerpt?`<p class="small muted">检索摘要 · 尚未核对正文</p><div class="sector-news-original">${esc(excerpt)}</div>`:''}`}${sectorNewsFold('reader-metadata','核验与采集信息',metadata)}</article>`;
}
async function sectorNewsReadDocument(runId,documentId,quote=null,{excerptOnly=false,machineSummary=false}={}){
  const d=sectorNewsDesk;if(!runId||!documentId||d.run?.run_id!==runId)return;
  const serial=++d.documentSerial,owner=`sector-news-document-${serial}`,sector=d.sectorId;
  modal('读取保存文字',`<div id="${owner}" class="sector-news-reader" role="status">正在核对保存文字与哈希…</div>`);
  try{const result=await api('/api/sector-news/document',{run_id:runId,document_id:documentId}),doc=result.document||result,host=$(owner);if(serial!==d.documentSerial||sector!==d.sectorId||d.run?.run_id!==runId||!host||!$('dialog')?.open)return;if(doc.document_id!==documentId||quote&&quote.run_id!==runId)throw Error('材料身份不一致，未展示正文。');host.innerHTML=sectorNewsDocumentHTML(doc,quote,{excerptOnly,machineSummary});if(quote)host.querySelector?.('.sector-news-quote')?.scrollIntoView?.({block:'center',behavior:'auto'})}
  catch(err){const host=$(owner);if(serial===d.documentSerial&&sector===d.sectorId&&d.run?.run_id===runId&&host&&$('dialog')?.open)host.innerHTML=`<p role="alert">${esc(err.message)}</p><p class="small muted">没有替换保存文字；可关闭后重新查看本批回执。</p>`}
}
document.addEventListener('click',guarded(async e=>{
  const target=e.target;
  const readingItem=target.closest('[data-sector-news-item]');if(readingItem){await sectorNewsDiscoverySelect(readingItem.dataset.sectorNewsItem);return}
  const readingSource=target.closest('[data-sector-news-source]');if(readingSource){await sectorNewsDiscoveryReadSource({refresh:true});return}
  if(target.closest('[data-sector-online-start]')){if(typeof sectorNewsSetupOpen==='function')await sectorNewsSetupOpen(sectorNewsDesk.sectorId,{previewOnly:page==='subscriptions'});else await sectorNewsOnlineStart();return}
  if(target.closest('[data-sector-online-config]')){await sectorNewsOnlineReadConfiguration({refresh:true});return}
  const prepare=target.closest('[data-sector-profile-prepare]');if(prepare){await sectorNewsPrepareProfile(prepare.dataset.sectorProfilePrepare);return}
  const onlineCheck=target.closest('[data-sector-online-check]');if(onlineCheck){await sectorNewsOnlineReadJob(onlineCheck.dataset.sectorOnlineCheck,{manual:true});return}
  const onlineOpen=target.closest('[data-sector-online-open]');if(onlineOpen){await sectorNewsOnlineOpenResult(onlineOpen.dataset.sectorOnlineOpen);return}
  const channelOpen=target.closest('[data-sector-channel-materials]');if(channelOpen){await sectorNewsChannelOpen(channelOpen.dataset.sectorChannelMaterials);return}
  const channelFilter=target.closest('[data-sector-channel-filter]');if(channelFilter){const id=sectorNewsChannels.active,collection=sectorNewsChannels.collections.get(id),filter=channelFilter.dataset.sectorChannelFilter;if(collection&&$('sector-news-channel-library')&&$('dialog')?.open&&(filter==='all'||Object.hasOwn(sectorNewsChannelLabels,filter))){sectorNewsChannels.filters.set(id,filter);$('sector-news-channel-library').outerHTML=sectorNewsChannelRender(id,collection)}return}
  if(target.closest('[data-sector-open]')){sectorNewsDesk.opened=true;sectorNewsPaint();if(!sectorNewsDesk.catalogue)await sectorNewsCatalogue();else{await sectorNewsAutoReadLatest();sectorNewsSchedulePoll()}return}
  if(target.closest('[data-sector-hide]')){sectorNewsDesk.opened=false;sectorNewsStopPoll();sectorNewsPaint();return}
  if(target.closest('[data-sector-catalogue]')){if(!sectorNewsDesk.importing)await sectorNewsCatalogue({refresh:true});return}
  if(target.closest('[data-sector-import]')){await sectorNewsImport();return}
  if(target.closest('[data-sector-preview]')){await sectorNewsPreview();return}
  const start=target.closest('[data-sector-start]');if(start){await sectorNewsStart(start.dataset.sectorStart);return}
  const run=target.closest('[data-sector-run]');if(run){await sectorNewsReadRun(run.dataset.sectorRun,{manual:true});return}
  const doc=target.closest('[data-sector-document]');if(doc){
    let quote=null,excerptOnly=false,machineSummary=false;
    if(doc.dataset.sectorBriefItem){
      const d=sectorNewsDesk,brief=sectorNewsSavedBrief(d.run,d.view,{},d.view?.brief?.day),item=brief?.sections.flatMap(section=>section.items).find(item=>item.item_id===doc.dataset.sectorBriefItem);
      if(!item||brief.run_id!==doc.dataset.sectorDocumentRun||item.quotes[0].document_id!==doc.dataset.sectorDocument)throw Error('简报与原文身份不一致，请刷新已存资讯。');
      quote=item.quotes[0];excerptOnly=['reviewed_source_summary','machine_source_summary'].includes(brief.generation_mode);machineSummary=brief.generation_mode==='machine_source_summary';
    }
    await sectorNewsReadDocument(doc.dataset.sectorDocumentRun,doc.dataset.sectorDocument,quote,{excerptOnly,machineSummary});
  }
}));
document.addEventListener('change',e=>{if(e.target.matches?.('[data-sector-select]'))sectorNewsSelect(e.target.value);else if(e.target.matches?.('[data-sector-edition]')&&e.target.value)guarded(()=>sectorNewsReadRun(e.target.value,{manual:true}))()});
document.addEventListener('scroll',e=>{const node=e.target;if(node?.dataset?.positionKey&&!(typeof discoveryActiveMode==='function'&&discoveryActiveMode()!=='etf')&&!node.closest?.('[hidden]')&&(!node.getClientRects||node.getClientRects().length))sectorNewsReading.positions.set(node.dataset.positionKey,node.scrollTop||0)},true);
document.addEventListener('toggle',e=>{const key=e.target.dataset?.sectorFold;if(key){if(e.target.open)sectorNewsDesk.folds.add(key);else sectorNewsDesk.folds.delete(key)}},true);
document.addEventListener('visibilitychange',()=>{if(document.hidden){sectorNewsStopPoll();sectorNewsStopProfileReads();for(const entry of sectorNewsOnlineDesk.jobs.values())sectorNewsOnlineStop(entry)}else{sectorNewsSchedulePoll();sectorNewsScheduleProfileRead();for(const entry of sectorNewsOnlineDesk.jobs.values())sectorNewsOnlineSchedule(entry)}});
if(typeof window!=='undefined'){
  window.addEventListener?.('pagehide',()=>{sectorNewsStopPoll();sectorNewsStopProfileReads();for(const entry of sectorNewsOnlineDesk.jobs.values())sectorNewsOnlineStop(entry)});
  window.addEventListener?.('etf-news-profiles-changed',()=>{sectorNewsDesk.catalogueNeedsRefresh=true;if(sectorNewsVisible())void sectorNewsCatalogue({refresh:false})});
}






