// Daily news setup is local configuration. Only the final action starts a task.
const sectorNewsSetupDesk={drafts:new Map(),cache:new Map(),active:null,serial:0};
const sectorNewsSetupCategories={sector:'板块',policy:'政策',industry:'产业链',company:'公司'};
const sectorNewsSetupKinds={official:'官方机构',media:'新闻媒体',industry:'行业媒体',company:'公司',research:'研究',other:'其他'};
const sectorNewsSetupLegacyMethodIds=['authority','xueqiu','x','weibo','xiaohongshu','subscriptions'];
const sectorNewsSetupOpencliMethodIds=['weixin_opencli','weibo_opencli','xiaohongshu_opencli','xueqiu_opencli','twitter_opencli','zhihu_opencli','zsxq_opencli'];
const sectorNewsSetupMethodIds=[...sectorNewsSetupLegacyMethodIds,...sectorNewsSetupOpencliMethodIds];
const sectorNewsSetupCopy=value=>JSON.parse(JSON.stringify(value));
const sectorNewsSetupList=value=>Array.isArray(value)?value:[];
const sectorNewsSetupId=value=>typeof value==='string'&&/^[A-Za-z0-9_-]{1,80}$/.test(value);

function sectorNewsSetupValidate(view,sector){
  if(!view||view.sector_id!==sector||!Number.isSafeInteger(view.revision)||view.revision<0||typeof view.profile_hash!=='string'||!/^[a-f0-9]{64}$/.test(view.profile_hash)||!Array.isArray(view.queries)||!Array.isArray(view.source_lists))throw Error('日报设置的ETF身份或版本未通过核对。');
  if(!view.source_lists.some(list=>list.id===view.source_list_id&&Number.isSafeInteger(list.revision)&&Array.isArray(list.sources)))throw Error('信源清单尚未就绪。');
  return view;
}
function sectorNewsSetupDraft(view){
  return {sectorId:view.sector_id,view:sectorNewsSetupCopy(view),sourceListId:view.source_list_id,sources:sectorNewsSetupCopy(view.source_lists.find(list=>list.id===view.source_list_id)),queries:sectorNewsSetupCopy(view.queries),methodIds:sectorNewsSetupSelectedMethods(view),step:view.configured&&!view.needs_confirmation?3:1,language:'zh',category:'all',sourceFilter:'enabled',sourceSearch:'',dirty:false,sourceDirty:false,saved:!!view.configured&&!view.needs_confirmation,busy:false,error:'',message:''};
}
function sectorNewsSetupMethods(view){return sectorNewsSetupList(view?.collection_channels?.methods).filter(method=>method&&sectorNewsSetupMethodIds.includes(method.id))}
function sectorNewsSetupSelectedMethods(view){const methods=sectorNewsSetupMethods(view),selected=Array.isArray(view.method_ids)?view.method_ids:methods.filter(method=>method.default_selected===true).map(method=>method.id);return [...new Set(selected.filter(id=>methods.some(method=>method.id===id)))];}
function sectorNewsSetupMethodStatus(method){const statuses={ready:'已有接入方式',configured:'已配置，执行时核验',available:'可读取已存材料',saved_only:'读取已存版本',available_not_tested:'已有方式，本轮尚未核验',opencli_unavailable:'本机未检测到 OpenCLI',opencli_browser_unavailable:'OpenCLI 守护进程或浏览器扩展未连接',saved_sources_available:'有允许简报的已存订阅',no_eligible_subscriptions:'尚无允许简报的订阅',disabled_in_collection_list:'原采集清单未启用',needs_browser_collection:'需已登录浏览器人工获取',not_configured:'需要本机登录配置',needs_configuration:'需要本机登录配置',browser_required:'需已登录浏览器人工获取',manual_browser:'需已登录浏览器人工获取',manual:'需人工获取',unavailable:'当前不可用',disabled:'当前停用',unknown:'状态待核'};return statuses[method.status]||String(method.status||'执行时核验');}
function sectorNewsSetupHeatHTML(state){
  const policy=state.view.collection_channels?.social_heat_policy,labels={xueqiu:'雪球',x:'X'},counts={comments:'评论／回复',likes:'点赞',reposts:'转发'},ids=['xueqiu','x'].filter(platform=>state.methodIds.includes(platform)||state.methodIds.includes(platform==='xueqiu'?'xueqiu_opencli':'twitter_opencli'));
  if(!ids.length)return '';
  if(policy?.schema_version!=='daily-social-heat-v1'||policy.rule!=='any_native_count_at_least')return '<p class="news-setup-hint">社交热度规则尚未随本次设置冻结，请重新读取并确认设置；不能把旧批次视为已通过本次门槛。</p>';
  return `<aside class="news-setup-heat" aria-label="社交讨论入选门槛"><b>社交讨论入选门槛 · 满足任一项</b><ul>${ids.map(id=>`<li><strong>${labels[id]}</strong>：${Object.entries(counts).map(([key,label])=>Number.isSafeInteger(policy.platforms?.[id]?.[key])&&policy.platforms[id][key]>=0?`${label} ≥ ${policy.platforms[id][key]}`:'').filter(Boolean).join('，或')}</li>`).join('')}</ul><p>互动数以采集时点为准；缺失保留为未取得，零值保留为0。各平台分别筛选，不相加成热度指数；不是平台热榜、情绪判断或论文指标。官方新闻与RSS不应用此门槛，发布时间还须在本期范围内。</p></aside>`;
}
function sectorNewsSetupChannelsHTML(state,{preview=false}={}){
  const methods=sectorNewsSetupMethods(state.view);if(!methods.length)return '';
  const selected=methods.filter(method=>state.methodIds.includes(method.id)),rows=preview?selected:methods;
  const budgets={authority:'证券报、公告与研报目录最多选用3条中文检索词',xueqiu:'雪球最多选用2条检索词，每词最多10篇',x:'X最多选用2条检索词，每词最多10篇',subscriptions:'RSS只读取本地已存版本，零新增订阅刷新请求',weixin_opencli:'微信公众号（OpenCLI）最多选用2条检索词，最多读取3篇正文',weibo_opencli:'微博（OpenCLI）最多选用2条检索词，最多读取8条及前2篇评论',xiaohongshu_opencli:'小红书（OpenCLI）最多选用2条检索词，最多读取3篇详情，不下载图片视频',xueqiu_opencli:'雪球（OpenCLI）按标的或热帖读取，最多15条',twitter_opencli:'X / Twitter（OpenCLI）最多选用2条检索词，最多读取10条',zhihu_opencli:'知乎（OpenCLI）最多选用2条检索词，最多读取3篇详情',zsxq_opencli:'知识星球（OpenCLI）最多选用2条检索词，最多读取3篇详情'};
  const budgetNotes=preview?selected.map(method=>budgets[method.id]).filter(Boolean):[];
  const renderMethod=method=>`<label class="news-setup-method"><input type="checkbox" data-news-method-id="${esc(method.id)}" ${state.methodIds.includes(method.id)?'checked':''} ${preview?'disabled':''}><span><b>${esc(method.label||method.id)}</b><small>${esc(sectorNewsSetupMethodStatus(method))}${method.automatic===false?' · 手动获取':''}</small><span>${esc(method.description||method.method||'保留来源、时间与失败记录。')}</span></span></label>`;
  const legacyRows=rows.filter(method=>sectorNewsSetupLegacyMethodIds.includes(method.id));
  const opencliRows=rows.filter(method=>sectorNewsSetupOpencliMethodIds.includes(method.id));
  const listHTML=opencliRows.length?`${legacyRows.length?`<div class="news-setup-method-list">${legacyRows.map(renderMethod).join('')}</div>`:''}<div class="news-setup-method-group"><h4 class="news-setup-group-title">OpenCLI 公众号与社交检索</h4><p class="news-setup-hint">需本机 Chrome 扩展在线；仅使用只读命令，遇登录、验证码或限流立即停止本轮且不自动重试。</p><div class="news-setup-method-list">${opencliRows.map(renderMethod).join('')}</div></div>`:`<div class="news-setup-method-list">${legacyRows.map(renderMethod).join('')||'<p class="news-setup-hint">本轮仅使用上方的网页检索清单。</p>'}</div>`;
  return `<details class="news-setup-channels" ${preview?'open':''}><summary>${preview?'所选补充采集方式':'其他采集方式'} · ${selected.length} 项</summary>${listHTML}${sectorNewsSetupHeatHTML(state)}${budgetNotes.length?`<p class="news-setup-hint">补充采集预算：${budgetNotes.map(note=>esc(note)).join('；')}。不保证取得最高热度内容或完成全量采集。</p>`:''}<p class="news-setup-hint">以上是所选方式，尚不代表本轮已采集或成功覆盖。网页检索与各路补充材料分开记录；社交讨论单列展示。公众号、播客、博客及Newsletter复用已保存的RSS版本，节目简介不作为播客逐字稿。微博、小红书需要已登录浏览器人工获取，图片暂不处理；未采、登录失效、日期或正文缺失均保留缺口。</p>${preview&&!state.previewOnly?'<button data-news-setup-step="1">调整采集方式</button>':''}</details>`;
}
function sectorNewsSetupReady(sector){const view=sectorNewsSetupDesk.cache.get(sector);return !!view?.configured&&!view.needs_confirmation}
function sectorNewsSetupCurrent(){return sectorNewsSetupDesk.active&&sectorNewsSetupDesk.drafts.get(sectorNewsSetupDesk.active)}
function sectorNewsSetupOwns(state){return sectorNewsSetupCurrent()===state&&!!$('dialog')?.open&&!!$('sector-news-setup')}
function sectorNewsSetupStepHTML(state){
  return `<ol class="news-setup-steps" aria-label="日报生成步骤">${['信源清单','中英检索词',state.settingsOnly?'完成设置':'预览与生成'].map((label,index)=>`<li class="${state.step===index+1?'is-active':state.step>index+1?'is-done':''}" ${state.step===index+1?'aria-current="step"':''}><span>${index+1}</span>${label}</li>`).join('')}</ol>`;
}
function sectorNewsSetupSourceRows(state){
  const search=(state.sourceSearch||'').trim().toLocaleLowerCase(),rows=state.sources.sources.map((source,index)=>({source,index})).filter(({source})=>(state.sourceFilter==='candidates'?!source.enabled:source.enabled)&&(!search||(source.label+' '+source.domain).toLocaleLowerCase().includes(search)));
  return rows.length?rows.map(({source,index})=>`<div class="news-setup-source-row" data-source-index="${index}"><label class="news-setup-check"><input type="checkbox" data-news-source-field="enabled" data-source-index="${index}" ${source.enabled?'checked':''} aria-label="启用 ${esc(source.label)}"></label><input aria-label="信源名称" maxlength="120" data-news-source-field="label" data-source-index="${index}" value="${esc(source.label)}"><input aria-label="信源域名" maxlength="253" placeholder="example.com" data-news-source-field="domain" data-source-index="${index}" value="${esc(source.domain)}"><select aria-label="信源语言" data-news-source-field="language" data-source-index="${index}">${[['zh','中文'],['en','英文'],['mixed','中英']].map(([id,label])=>`<option value="${id}" ${source.language===id?'selected':''}>${label}</option>`).join('')}</select><select aria-label="信源类型" data-news-source-field="kind" data-source-index="${index}">${Object.entries(sectorNewsSetupKinds).map(([id,label])=>`<option value="${id}" ${source.kind===id?'selected':''}>${label}</option>`).join('')}</select><button class="news-setup-remove" data-news-source-remove="${index}" aria-label="移除 ${esc(source.label)}">×</button></div>`).join(''):'<p class="news-setup-hint">当前筛选下没有信源。</p>';
}
function sectorNewsSetupSourcesHTML(state){
  const sources=sectorNewsSetupList(state.sources?.sources),lists=state.view.source_lists;
  const backup=state.sourceDraftBackup?`<details class="news-setup-gaps"><summary>上次未保存的信源草稿 · v${state.sourceDraftBackup.revision}</summary><p class="news-setup-hint">下方完整保留旧草稿供对照。当前编辑区使用新清单；需要保留的更改请重新填写，不会自动覆盖他人的更新。</p><ul>${state.sourceDraftBackup.sources.map(source=>`<li>${esc(source.label)} · ${esc(source.domain)} · ${source.enabled?'启用':'停用'}</li>`).join('')}</ul></details>`:'';
  return `<section aria-labelledby="news-setup-sources-title"><h3 id="news-setup-sources-title">先选一份可复用的信源清单</h3><p class="news-setup-hint">同一清单可用于多只ETF；这里保存的更改只用于之后的生成，已保存日报保留原版本。</p>${backup}<label class="news-setup-source-picker">信源清单<select data-news-setup-list ${state.busy?'disabled':''}>${lists.map(list=>`<option value="${esc(list.id)}" ${list.id===state.sourceListId?'selected':''}>${esc(list.name)} · v${list.revision}</option>`).join('')}</select></label><div class="news-setup-query-filters"><div class="news-setup-languages" role="group" aria-label="筛选信源"><button data-news-source-filter="enabled" aria-pressed="${state.sourceFilter!=='candidates'}" class="${state.sourceFilter!=='candidates'?'is-active':''}">已选 ${sources.filter(source=>source.enabled).length}</button><button data-news-source-filter="candidates" aria-pressed="${state.sourceFilter==='candidates'}" class="${state.sourceFilter==='candidates'?'is-active':''}">已有候选 ${sources.filter(source=>!source.enabled).length}</button></div><input class="news-setup-source-search" aria-label="查找信源" placeholder="查找信源…" data-news-source-search value="${esc(state.sourceSearch||'')}"></div>${state.sourceFilter==='candidates'?'<p class="news-setup-hint">来自已有清单的未启用候选，域名与采集能力尚未逐站核验；勾选后才用于之后的检索。</p>':''}<div class="news-setup-source-list">${sectorNewsSetupSourceRows(state)}</div><button data-news-source-add ${sources.length>=200?'disabled':''}>＋ 添加信源</button>${sources.length>=200?'<p class="news-setup-hint">清单已满200项，可先移除不需要的候选，再添加新信源。</p>':''}<p class="news-setup-hint">填写公开网站域名，供DeepSeek网页搜索使用。清单用于限定检索范围；列入清单不代表接口接通、整站采全或内容已经核实。</p>${sectorNewsSetupChannelsHTML(state)}</section>`;
}
function sectorNewsSetupQueriesHTML(state){
  const rows=state.queries.map((query,index)=>({query,index})).filter(({query})=>query.language===state.language&&(state.category==='all'||query.category===state.category));
  return `<section aria-labelledby="news-setup-queries-title"><h3 id="news-setup-queries-title">确认这只ETF的中英文检索词</h3><p class="news-setup-hint">先用板块、政策、产业链和已披露公司名称建立检索范围；之后可随时增加、修改或停用。未核实的公司英文名不会自动补译。</p><div class="news-setup-query-filters"><div class="news-setup-languages" role="group" aria-label="检索词语言">${[['zh','中文'],['en','英文']].map(([id,label])=>`<button data-news-query-language="${id}" aria-pressed="${state.language===id}" class="${state.language===id?'is-active':''}">${label} ${state.queries.filter(query=>query.language===id).length}</button>`).join('')}</div><select data-news-query-category aria-label="筛选检索词分类"><option value="all">全部分类</option>${Object.entries(sectorNewsSetupCategories).map(([id,label])=>`<option value="${id}" ${state.category===id?'selected':''}>${label}</option>`).join('')}</select></div><div class="news-setup-query-list">${rows.length?rows.map(({query,index})=>`<div class="news-setup-query-row"><label class="news-setup-check"><input type="checkbox" data-news-query-field="enabled" data-query-index="${index}" ${query.enabled?'checked':''} aria-label="启用检索词 ${esc(query.text)}"></label><select aria-label="检索词分类" data-news-query-field="category" data-query-index="${index}">${Object.entries(sectorNewsSetupCategories).map(([id,label])=>`<option value="${id}" ${query.category===id?'selected':''}>${label}</option>`).join('')}</select><input aria-label="${state.language==='zh'?'中文':'英文'}检索词" maxlength="80" data-news-query-field="text" data-query-index="${index}" value="${esc(query.text)}"><button class="news-setup-remove" data-news-query-remove="${index}" aria-label="移除检索词 ${esc(query.text)}">×</button></div>`).join(''):'<p class="news-setup-hint">当前分类没有检索词，可以添加。</p>'}</div><button data-news-query-add ${state.queries.length>=30?'disabled':''}>＋ 添加${state.language==='zh'?'中文':'英文'}检索词</button><p class="news-setup-hint">共 ${state.queries.length}/30 条；中英文各保留至少一条启用检索词。每条最多80字，填写检索短语即可，日期与站点条件由系统添加。</p></section>`;
}
function sectorNewsSetupPreviewHTML(state){
  const sources=state.sources.sources.filter(source=>source.enabled),queries=state.queries.filter(query=>query.enabled),preview=state.view.preview||{},gaps=sectorNewsSetupList(state.view.gaps),budget=Number.isSafeInteger(preview.search_budget)?preview.search_budget:12;
  return `<section aria-labelledby="news-setup-preview-title"><h3 id="news-setup-preview-title">按这份范围生成今日资讯</h3><div class="news-setup-summary"><div><span>复用信源</span><strong>${sources.length} 个</strong><small>${esc(state.sources.name)} · v${state.sources.revision}</small>${state.previewOnly?'':'<button data-news-setup-step="1">调整信源</button>'}</div><div><span>中英检索词</span><strong>${queries.filter(query=>query.language==='zh').length} 中文 / ${queries.filter(query=>query.language==='en').length} 英文</strong><small>仅用于 ${esc(state.view.profile_label||state.view.label||state.view.etf_symbol||state.sectorId)}</small>${state.previewOnly?'':'<button data-news-setup-step="2">调整检索词</button>'}</div></div>${sectorNewsSetupChannelsHTML(state,{preview:true})}<div class="news-setup-preview-terms">${Object.entries(sectorNewsSetupCategories).map(([category,label])=>{const group=queries.filter(query=>query.category===category);return group.length?`<details><summary>${label} · ${group.length} 条</summary><ul>${group.map(query=>`<li><small>${query.language==='zh'?'中':'EN'}</small> ${esc(query.text)}</li>`).join('')}</ul></details>`:''}).join('')}</div>${gaps.length?`<details class="news-setup-gaps"><summary>资料与覆盖提示 · ${gaps.length}</summary><ul>${gaps.map(gap=>`<li>${esc(typeof gap==='string'?gap:gap.message||gap.code||'资料待补')}</li>`).join('')}</ul></details>`:''}<p class="news-setup-hint">DeepSeek网页搜索最多 ${budget} 次；所选补充方式另按各自预算执行，可能只覆盖部分启用词和站点。实际执行与未检索项会保留在采集记录中。正文和发布时间通过核验后才进入日报，资讯样本不作为叙事指标分母。</p><p class="news-setup-cost">点击下方生成后才会调用DeepSeek搜索与模型，并占用相应额度。</p></section>`;
}
function sectorNewsSetupRender(state){
  const saved='<p role="status">已保存信源与检索词。可以在叙事发现中生成 ETF 日报。</p>';
  const body=state.step===1?sectorNewsSetupSourcesHTML(state):state.step===2?sectorNewsSetupQueriesHTML(state):state.settingsOnly?saved:sectorNewsSetupPreviewHTML(state),busy=state.busy?'disabled':'',uncertain=typeof sectorNewsOnlineDesk!=='undefined'&&sectorNewsOnlineDesk.attempts.get(state.sectorId)?.uncertain;
  return `<div class="news-setup" id="sector-news-setup" data-setup-sector="${esc(state.sectorId)}">${sectorNewsSetupStepHTML(state)}<p class="news-setup-scope">${esc(state.view.profile_label||state.view.label||state.view.etf_symbol||state.sectorId)}${state.dirty?' · 有未保存更改':''}</p><div class="news-setup-content"><fieldset class="news-setup-fields" ${busy}>${body}</fieldset></div><p class="news-setup-error" role="alert" ${state.error?'':'hidden'}>${esc(state.error)}</p>${state.message?`<p role="status" class="news-setup-hint">${esc(state.message)}</p>`:''}<footer class="news-setup-footer">${state.previewOnly?'<a href="#settings/news" data-settings-close-dialog>采集设置 →</a>':state.step>1?`<button data-news-setup-back ${busy}>上一步</button>`:'<span></span>'}<div>${state.error?`<button data-news-setup-reload ${busy}>重新读取设置</button>`:''}<button class="primary" data-news-setup-next ${busy}>${state.busy?'正在处理…':state.step===1?(state.sourceDirty?'保存共享清单，下一步':'确认信源，下一步'):state.step===2?(state.settingsOnly?'保存设置':'保存检索词并预览'):state.settingsOnly?'完成':uncertain?'核对上次生成请求':'生成今日日报'}</button></div></footer></div>`;
}
function sectorNewsSetupPaint(state){if(sectorNewsSetupOwns(state))$('sector-news-setup').outerHTML=sectorNewsSetupRender(state)}
async function sectorNewsSetupOpen(sector=typeof sectorNewsDesk!=='undefined'?sectorNewsDesk.sectorId:null,{refresh=false,step=null,previewOnly=false,settingsOnly=false}={}){
  if(!sectorNewsSetupId(sector))throw Error('请先选择一只有效ETF。');
  const serial=++sectorNewsSetupDesk.serial;sectorNewsSetupDesk.active=sector;
  let state=sectorNewsSetupDesk.drafts.get(sector);
  const present=draft=>{
    const uncertain=typeof sectorNewsOnlineDesk!=='undefined'&&sectorNewsOnlineDesk.attempts.get(sector)?.uncertain;
    if(previewOnly&&!uncertain&&(!draft.saved||draft.dirty||draft.sourceDirty)){
      $('dialog')?.close();location.hash='settings/news';return;
    }
    draft.previewOnly=previewOnly;
    draft.settingsOnly=settingsOnly;
    if(previewOnly)draft.step=3;else if(step)draft.step=step;
    modal(previewOnly?'ETF日报 · 确认生成':'ETF日报 · 生成设置',sectorNewsSetupRender(draft));
    return draft;
  };
  if(state&&!refresh)return present(state);
  modal('ETF日报 · 生成设置','<div class="news-setup" id="sector-news-setup"><p role="status">正在读取这只ETF的信源和中英文检索词…</p></div>');
  try{
    const result=await api('/api/sector-news/settings?sector_id='+encodeURIComponent(sector)),view=sectorNewsSetupValidate(result.settings||result,sector);
    if(serial!==sectorNewsSetupDesk.serial||sectorNewsSetupDesk.active!==sector||!$('dialog')?.open||!$('sector-news-setup'))return;
    sectorNewsSetupDesk.cache.set(sector,sectorNewsSetupCopy(view));state=sectorNewsSetupDraft(view);sectorNewsSetupDesk.drafts.set(sector,state);return present(state);
  }catch(error){
    if(serial===sectorNewsSetupDesk.serial&&sectorNewsSetupDesk.active===sector&&$('dialog')?.open&&$('sector-news-setup'))$('sector-news-setup').innerHTML=`<p class="news-setup-error" role="alert">${esc(error.message||'设置暂不可读；现有日报保留。')}</p><button data-news-setup-retry="${esc(sector)}">重新读取设置</button>`;
  }
}
function sectorNewsSetupValidateSources(state){
  const sources=state.sources?.sources;if(!Array.isArray(sources)||!sources.length||sources.length>200||!sources.some(source=>source.enabled))throw Error('请至少启用一个信源，清单最多200项。');
  const ids=new Set();for(const source of sources){if(!/^[A-Za-z0-9_-]{1,48}$/.test(source.id||'')||ids.has(source.id)||!source.label?.trim()||Array.from(source.label).length>120||!['zh','en','mixed'].includes(source.language)||!Object.hasOwn(sectorNewsSetupKinds,source.kind))throw Error('请检查信源名称、语言与类型。');ids.add(source.id);if(typeof source.domain!=='string'||!source.domain.trim()||/[\s/:?#@]/.test(source.domain)||!source.domain.includes('.'))throw Error('请填写公开网站域名，例如 example.com，不含网址路径。');}
}
function sectorNewsSetupValidateQueries(state){
  if(!state.queries.length||state.queries.length>30)throw Error('请保留1至30条检索词。');const ids=new Set();
  for(const query of state.queries){if(!/^[A-Za-z0-9_-]{1,48}$/.test(query.id||'')||ids.has(query.id)||!['zh','en'].includes(query.language)||!Object.hasOwn(sectorNewsSetupCategories,query.category)||typeof query.text!=='string'||!query.text.trim()||Array.from(query.text).length>80||/[\u0000-\u001f\u007f]/.test(query.text)||/(?:https?:\/\/|\b(?:site|lang|before|after):)/i.test(query.text))throw Error('请检查检索词：每条最多80字，填写检索短语，不附加网址、站点或日期指令。');ids.add(query.id);}
  if(['zh','en'].some(language=>!state.queries.some(query=>query.enabled&&query.language===language)))throw Error('中英文请各保留至少一条启用检索词。');
}
async function sectorNewsSetupNext(){
  const state=sectorNewsSetupCurrent();if(!state||state.busy)return;
  state.busy=true;state.error='';state.message='';sectorNewsSetupPaint(state);
  try{
    if(state.step===1){
      sectorNewsSetupValidateSources(state);
      if(state.sourceDirty){
        const result=await api('/api/sector-news/source-list/save',{id:state.sources.id,name:state.sources.name,sources:sectorNewsSetupCopy(state.sources.sources),expected_revision:state.sources.revision}),saved=result.source_list||result;
        if(saved.id!==state.sources.id||!Number.isSafeInteger(saved.revision)||saved.revision<=state.sources.revision||!Array.isArray(saved.sources))throw Error('未取得匹配的信源清单保存回执，请核对设置。');
        state.sources=sectorNewsSetupCopy(saved);state.view.source_lists=state.view.source_lists.map(list=>list.id===saved.id?sectorNewsSetupCopy(saved):list);state.sourceDirty=false;state.dirty=true;state.saved=false;
        // A shared list update requires every ETF to confirm its latest revision.
        for(const [sector,view] of sectorNewsSetupDesk.cache)if(view.source_list_id===saved.id)sectorNewsSetupDesk.cache.delete(sector);
      }
      state.step=2;
    }else if(state.step===2){
      sectorNewsSetupValidateSources(state);sectorNewsSetupValidateQueries(state);
      const result=await api('/api/sector-news/settings/save',{sector_id:state.sectorId,expected_revision:state.view.revision,source_list_id:state.sourceListId,source_list_revision:state.sources.revision,profile_hash:state.view.profile_hash,queries:sectorNewsSetupCopy(state.queries),...(Array.isArray(state.view.collection_channels?.methods)?{method_ids:[...state.methodIds]}:{})}),view=sectorNewsSetupValidate(result.settings||result,state.sectorId);
      if(!view.configured||view.needs_confirmation)throw Error('设置仍需核对，请保留当前草稿并检查基础资料。');
      state.view=sectorNewsSetupCopy(view);state.sources=sectorNewsSetupCopy(view.source_lists.find(list=>list.id===view.source_list_id));state.sourceListId=view.source_list_id;state.queries=sectorNewsSetupCopy(view.queries);state.methodIds=sectorNewsSetupSelectedMethods(view);state.dirty=false;state.saved=true;state.step=3;sectorNewsSetupDesk.cache.set(state.sectorId,sectorNewsSetupCopy(view));
    }else{
      if(state.settingsOnly){if(sectorNewsSetupOwns(state))$('dialog').close();return}
      const uncertain=typeof sectorNewsOnlineDesk!=='undefined'&&sectorNewsOnlineDesk.attempts.get(state.sectorId)?.uncertain;
      if(!uncertain&&(!state.saved||state.dirty||state.sourceDirty||!state.view.configured||state.view.needs_confirmation||!/^[a-f0-9]{64}$/.test(state.view.settings_hash||'')))throw Error('请先确认信源并保存这只ETF的中英文检索词。');
      if(typeof sectorNewsOnlineStart!=='function')throw Error('生成入口尚未就绪，请刷新页面后重试。');
      if(!uncertain&&typeof sectorNewsOnlineReadConfiguration==='function')await sectorNewsOnlineReadConfiguration({refresh:true,sector:state.sectorId});
      await sectorNewsOnlineStart({sector:state.sectorId,settings_hash:state.view.settings_hash});
      const attempt=typeof sectorNewsOnlineDesk!=='undefined'?sectorNewsOnlineDesk.attempts.get(state.sectorId):null;
      if(attempt?.uncertain)throw Error(attempt.error||'上次生成请求尚未确认；再次点击只核对同一请求。');
      if(attempt?.definiteError)throw Error(attempt.error);
      if(!attempt?.job_id)throw Error('任务尚未启动，请检查模型配置和ETF基础资料。');
      if(sectorNewsSetupOwns(state))$('dialog').close();
      if(typeof notice==='function')notice('日报任务已提交；原有阅读内容保留，生成完成后可打开新日报。');
    }
  }catch(error){state.error=error.message||'未完成，请核对设置；草稿已保留。'}
  finally{state.busy=false;sectorNewsSetupPaint(state)}
}
function sectorNewsSetupMutate(event){
  const state=sectorNewsSetupCurrent(),target=event.target;if(!state||state.busy||!target.closest?.('#sector-news-setup'))return;
  if(target.matches?.('[data-news-source-search]')){state.sourceSearch=target.value;const list=$('sector-news-setup')?.querySelector?.('.news-setup-source-list');if(list)list.innerHTML=sectorNewsSetupSourceRows(state);return}
  if(target.matches?.('[data-news-method-id]')){const id=target.dataset.newsMethodId;if(!sectorNewsSetupMethods(state.view).some(method=>method.id===id))return;state.methodIds=state.methodIds.filter(value=>value!==id);if(target.checked)state.methodIds.push(id);state.dirty=true;state.saved=false;return}
  if(target.matches?.('[data-news-source-field]')){const source=state.sources.sources[Number(target.dataset.sourceIndex)],field=target.dataset.newsSourceField;if(!source||!['label','domain','language','kind','enabled'].includes(field))return;source[field]=field==='enabled'?target.checked:target.value;state.sourceDirty=true;state.dirty=true;state.saved=false;}
  else if(target.matches?.('[data-news-query-field]')){const query=state.queries[Number(target.dataset.queryIndex)],field=target.dataset.newsQueryField;if(!query||!['text','category','enabled'].includes(field))return;query[field]=field==='enabled'?target.checked:target.value;query.origin='user';state.dirty=true;state.saved=false;}
}
async function sectorNewsSetupReload(state){
  if(state.busy)return;state.busy=true;state.error='';sectorNewsSetupPaint(state);
  try{
    const result=await api('/api/sector-news/settings?sector_id='+encodeURIComponent(state.sectorId)),view=sectorNewsSetupValidate(result.settings||result,state.sectorId),selected=view.source_lists.find(list=>list.id===state.sourceListId)||view.source_lists.find(list=>list.id===view.source_list_id);
    state.view=sectorNewsSetupCopy(view);
    if(state.sourceDirty){state.sourceDraftBackup=sectorNewsSetupCopy(state.sources);state.message='当前已显示最新信源；旧信源草稿完整保留在上方对照区，检索词草稿也仍保留。请只重新填入需要的更改。'}
    else state.message='已读取最新信源和版本；你的检索词草稿仍保留，请核对后保存。';
    state.sources=sectorNewsSetupCopy(selected);state.sourceListId=selected.id;state.sourceDirty=false;
    state.saved=false;state.dirty=true;state.step=1;sectorNewsSetupDesk.cache.set(state.sectorId,sectorNewsSetupCopy(view));
  }catch(error){state.error=error.message||'设置暂不可读，草稿已保留。'}
  finally{state.busy=false;sectorNewsSetupPaint(state)}
}
document.addEventListener('input',sectorNewsSetupMutate);
document.addEventListener('change',event=>{
  sectorNewsSetupMutate(event);const state=sectorNewsSetupCurrent(),target=event.target;if(!state||state.busy||!target.closest?.('#sector-news-setup'))return;
  if(target.matches?.('[data-news-setup-list]')){const list=state.view.source_lists.find(list=>list.id===target.value);if(!list)return;state.sourceListId=list.id;state.sources=sectorNewsSetupCopy(list);state.sourceDirty=false;state.dirty=true;state.saved=false;sectorNewsSetupPaint(state)}
  else if(target.matches?.('[data-news-query-category]')){state.category=target.value;sectorNewsSetupPaint(state)}
});
document.addEventListener('click',guarded(async event=>{
  const target=event.target,retry=target.closest?.('[data-news-setup-retry]');if(retry){const route=typeof page==='undefined'?'':page;await sectorNewsSetupOpen(retry.dataset.newsSetupRetry,{refresh:true,previewOnly:route==='subscriptions',settingsOnly:route==='settings',step:route==='settings'?1:null});return}
  const entry=target.closest?.('[data-sector-news-setup]');if(entry){await sectorNewsSetupOpen(entry.dataset.sectorNewsSetup||undefined);return}
  const state=sectorNewsSetupCurrent();if(!state||state.busy||!target.closest?.('#sector-news-setup'))return;
  if(target.closest('[data-news-setup-next]')){await sectorNewsSetupNext();return}
  if(target.closest('[data-news-setup-back]')){state.step=Math.max(1,state.step-1);state.error='';sectorNewsSetupPaint(state);return}
  const step=target.closest('[data-news-setup-step]');if(step){state.step=Number(step.dataset.newsSetupStep);state.error='';sectorNewsSetupPaint(state);return}
  if(target.closest('[data-news-setup-reload]')){if(state.previewOnly)await sectorNewsSetupOpen(state.sectorId,{refresh:true,previewOnly:true});else await sectorNewsSetupReload(state);return}
  const language=target.closest('[data-news-query-language]');if(language){state.language=language.dataset.newsQueryLanguage;sectorNewsSetupPaint(state);return}
  const sourceFilter=target.closest('[data-news-source-filter]');if(sourceFilter){state.sourceFilter=sourceFilter.dataset.newsSourceFilter==='candidates'?'candidates':'enabled';sectorNewsSetupPaint(state);return}
  const sourceRemove=target.closest('[data-news-source-remove]');if(sourceRemove){state.sources.sources.splice(Number(sourceRemove.dataset.newsSourceRemove),1);state.sourceDirty=true;state.dirty=true;state.saved=false;sectorNewsSetupPaint(state);return}
  const queryRemove=target.closest('[data-news-query-remove]');if(queryRemove){state.queries.splice(Number(queryRemove.dataset.newsQueryRemove),1);state.dirty=true;state.saved=false;sectorNewsSetupPaint(state);return}
  if(target.closest('[data-news-source-add]')&&state.sources.sources.length<200){state.sources.sources.push({id:'source-'+crypto.randomUUID().replaceAll('-','').slice(0,32),label:'',domain:'',language:'zh',kind:'media',enabled:true});state.sourceFilter='enabled';state.sourceSearch='';state.sourceDirty=true;state.dirty=true;state.saved=false;sectorNewsSetupPaint(state);$('sector-news-setup')?.querySelector('.news-setup-source-row:last-child input[data-news-source-field="label"]')?.focus();return}
  if(target.closest('[data-news-query-add]')&&state.queries.length<30){state.queries.push({id:'query-'+crypto.randomUUID().replaceAll('-','').slice(0,32),text:'',language:state.language,category:state.category==='all'?'sector':state.category,enabled:true,origin:'user'});state.dirty=true;state.saved=false;sectorNewsSetupPaint(state);$('sector-news-setup')?.querySelector('.news-setup-query-row:last-child input[data-news-query-field="text"]')?.focus();}
}));
