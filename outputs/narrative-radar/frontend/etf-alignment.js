'use strict';
function createAlignmentDesk(window=5){
  return {mode:'daily',window,metric:'observed_documents',selectedEvent:null,selectedTime:null,context:null,eventsOpen:false,preferredApplied:null,manualMetric:false,seriesMode:null,prospectiveWindow:window,prospectiveMode:'daily',revealEvent:false};
}
const alignmentDesk=createAlignmentDesk();
function currentAlignmentDesk(){
  if(typeof page!=='undefined'&&page==='study'&&typeof narrativeStudyDesk!=='undefined'){
    return narrativeStudyDesk.alignment??=createAlignmentDesk(-1);
  }
  return alignmentDesk;
}
const alignedKind=k=>({source_publication:'原文发表',source_availability:'本项目可得',personal_note_created:'个人随记保存',register:'建档',source_observation_review:'来源片段复核',definition:'定义版本更新',revise:'定义版本更新',attach:'关联证据',check:'跟踪检查'})[k]||'档案保存';
const alignedSourceEvent=e=>['source_publication','source_availability','personal_note_created'].includes(e.kind);
const alignedTitle=e=>['source_publication','source_availability'].includes(e.kind)?e.detail||e.label:e.label;
const alignedTimeBasis=e=>({source_original_publication:'原文公开时间，用于回看事件先后。',project_actual_availability:'项目实际取得时间，用于判断本工具何时获知这份文字。',project_archive_recorded_at:'本项目保存记录的时间，属于档案操作。',retrospective_current_text_publication:'本次取回版本记载的发表时间，用于事后回看；不能证明当时正文版本未被编辑。'})[e.time_basis]||'时间依据待核对。';
function alignedChanges(e){const c=e.definition_change;if(!c)return '';const labels={cause:'原因',effect:'结果',condition:'条件',horizon:'时间范围',title:'标题'};return c.status==='saved_definition_fields_changed'?`<div class="alignment-definition-changes"><b>保存的定义字段变化 · v${esc(c.previous_version)} → v${esc(e.version)}</b>${c.fields.map(f=>`<p><small>${labels[f.field]||esc(f.field)}</small><del>${esc(f.before??'未记录')}</del><ins>${esc(f.after??'未记录')}</ins></p>`).join('')}<small>这是档案定义改动，未推断市场叙事增强或减弱。</small></div>`:c.status==='unchanged_saved_definition'?'<p class="small muted">与上次保存相比，定义字段未改动；这条复核记录不代表叙事转向。</p>':''}
function alignedData(research,desk=currentAlignmentDesk()){
  const a=research?.alignment;if(!a)return null;
  const isHistorySeries=a.series_mode==='retrospective',seriesMode=isHistorySeries?'retrospective':'prospective';
  const key=research.symbol+'/'+(research.selected_narrative?.narrative_id||'')+'/'+seriesMode+'/'+(isHistorySeries?a.dataset_id||'pending':'');
  if(desk.context!==key){const first=desk.context===null,wasHistory=desk.seriesMode==='retrospective';if(isHistorySeries){if(!wasHistory){desk.prospectiveWindow=desk.window;desk.prospectiveMode=desk.mode}desk.window=0;desk.mode='daily'}else if(wasHistory){desk.window=desk.prospectiveWindow??5;desk.mode=desk.prospectiveMode||'daily'}desk.seriesMode=seriesMode;desk.context=key;desk.revealEvent=false;desk.selectedEvent=null;desk.selectedTime=null;desk.eventsOpen=false;desk.preferredApplied=null;if(!first)desk.manualMetric=false;desk.metric=first&&(a.metrics||[]).some(m=>m.id===desk.metric)?desk.metric:'observed_documents'}
  if(isHistorySeries)desk.mode='daily';
  // A per-topic metric can arrive after the base view. Apply its preference
  // once when available, while preserving an explicit choice during refresh.
  if(!desk.manualMetric&&a.preferred_metric&&desk.preferredApplied!==a.preferred_metric&&(a.metrics||[]).some(m=>m.id===a.preferred_metric)){desk.metric=a.preferred_metric;desk.preferredApplied=a.preferred_metric}
  const mode=a.modes?.[desk.mode];if(!mode)return null;
  const historyStart=isHistorySeries?Date.parse(a.range?.start+'T00:00:00+08:00'):null,historyEnd=isHistorySeries?Date.parse(a.range?.end+'T23:59:59.999+08:00'):null;
  const historyInRange=p=>!isHistorySeries||Number.isFinite(historyStart)&&Number.isFinite(historyEnd)&&Date.parse(p.at)>=historyStart&&Date.parse(p.at)<=historyEnd;
  const saved=(mode.points||[]).filter(p=>Number.isFinite(p.value)&&Number.isFinite(Date.parse(p.at))&&historyInRange(p)).sort((p,q)=>Date.parse(p.at)-Date.parse(q.at));
  const showEvent=e=>desk.mode==='daily'||alignedSourceEvent(e);
  const knownEvents=(mode.events||[]).filter(e=>showEvent(e)&&Number.isFinite(Date.parse(e.at))&&historyInRange(e)&&(!isHistorySeries||e.kind==='source_publication'&&e.time_basis==='retrospective_current_text_publication'));
  const firstVisible=()=>desk.mode==='daily'&&desk.window>0?Math.max(0,saved.length-desk.window):0;
  const floor=()=>{
    const first=saved[firstVisible()];
    if(isHistorySeries)return first&&desk.window>0?Date.parse(new Date(Date.parse(first.at)+8*3600000).toISOString().slice(0,10)+'T00:00:00+08:00'):historyStart;
    if(desk.mode!=='daily'||!first||desk.window===0)return null;
    return Date.parse(first.at)-(desk.window>0?12*3600000:0);
  };
  let startFloor=floor();
  if(desk.revealEvent){
    const event=knownEvents.find(e=>e.id===desk.selectedEvent);
    if(!isHistorySeries&&event&&startFloor!==null&&Date.parse(event.at)<startFloor){
      desk.window=0;
      startFloor=null;
    }
    desk.revealEvent=false;
  }
  // Keep prices and event neighbors on the same visible base, using saved
  // observations only. The nearest observation may be outside the plot.
  const first=saved[firstVisible()];
  const neighbors=desk.mode==='daily'&&first?saved.map(p=>({...p,value:p.value/first.value*100,
    benchmark_value:Number.isFinite(p.benchmark_value)&&first.benchmark_value>0?p.benchmark_value/first.benchmark_value*100:null})):saved;
  const points=neighbors.slice(firstVisible());
  const events=knownEvents.filter(e=>startFloor===null||Date.parse(e.at)>=startFloor);
  const metric=desk.mode==='daily'?(a.metrics||[]).find(m=>m.id===desk.metric):null;
  const isHistory=alignedHistoryMetric(metric?.id),isDirection=alignedDirectionMetric(metric?.id),isSnapshot=metric?.id==='ai_labor_snapshot_share',isReleasedMetric=isSnapshot||isDirection;
  // The snapshot is available only after the frozen review is released. Never
  // move that value back to its target day or the article's publication clock.
  const validMetricPoints=(metric?.ready===false?[]:metric?.points||[]).filter(p=>isHistorySeries?isHistory&&typeof aiLaborHistoryMetricPointValid==='function'&&aiLaborHistoryMetricPointValid(p,metric,a):!isHistory&&(isDirection?typeof aiLaborDirectionPointValid==='function'&&aiLaborDirectionPointValid(p)&&metric.id==='ai_labor_direction_'+p.metric_key&&Number.isFinite(p.value)&&Math.abs(p.value-100*p.ratios[p.metric_key])<1e-6:!isSnapshot||alignedValidDailyPoint(p))).map(p=>isHistory?({...p,at:p.chart_at}):isReleasedMetric?({...p,at:p.feature_available_at}):p).filter(p=>Number.isFinite(p.value)&&Number.isFinite(Date.parse(p.at))&&historyInRange(p)).sort((p,q)=>Date.parse(p.at)-Date.parse(q.at));
  const metricRejectedPoints=isReleasedMetric||isHistory?(metric?.points||[]).length-validMetricPoints.length:0;
  const metricPoints=desk.mode==='daily'?validMetricPoints.filter(p=>startFloor===null||Date.parse(p.at)>=startFloor):[];
  const stamps=[...points,...events,...metricPoints].map(p=>Date.parse(p.at));
  const start=isHistorySeries&&Number.isFinite(startFloor)?startFloor:stamps.length?Math.min(...stamps):null,end=isHistorySeries&&Number.isFinite(historyEnd)?historyEnd:stamps.length?Math.max(...stamps):null;
  const selected=events.find(e=>e.id===desk.selectedEvent)||events.find(e=>e.kind==='source_publication')||events[0]||null;
  const defaultMetric=metric?.chart_type==='line'&&!desk.selectedEvent?metricPoints.at(-1):null;
  const at=desk.selectedTime||(defaultMetric?.at??selected?.at??points.at(-1)?.at??null);
  return {a,mode,points,neighbors,events,metric,metricPoints,metricRejectedPoints,start,end,selected,at,defaultMetric,isHistorySeries,hiddenEvents:knownEvents.length-events.length,unknownEvents:(mode.unknown_events||[]).filter(showEvent)};
}
function alignedValidDailyPoint(p){
  if(p?.metric_evidence){const states=typeof aiLaborDirectionEvidenceStates==='function'?aiLaborDirectionEvidenceStates(p):false;if(!states||states.discussion_share.enabled!==true||states.discussion_share.M1_pass!==true)return false}
  const published=Date.parse(p.feature_available_at),observed=Date.parse(p.observed_at),target=Date.parse(p.target_date+'T00:00:00Z');
  return p.eligible_daily_point===true&&p.status==='released_valid'&&Number.isInteger(p.N)&&p.N>0&&Number.isInteger(p.T)&&p.T>=0&&p.T<=p.N&&Number.isFinite(p.value)&&Math.abs(p.value-100*p.T/p.N)<1e-6&&Number.isFinite(published)&&Number.isFinite(observed)&&published>=observed&&/^\d{4}-\d{2}-\d{2}$/.test(p.target_date||'')&&Number.isFinite(target)&&new Date(target).toISOString().slice(0,10)===p.target_date;
}
function alignedDirectionMetric(id){return /^ai_labor_direction_(support|reject|mixed|reported|unclear|conditional)_share$/.test(id||'')}
function alignedHistoryMetric(id){return /^ai_labor_history_(discussion|support|reject|mixed|reported|unclear|conditional)_share$/.test(id||'')}
function alignedDirectionName(p){return ({support_share:'支持表达占比',reject_share:'反驳表达占比',mixed_share:'混合立场占比',reported_share:'纯转述占比',unclear_share:'立场不明确占比',conditional_share:'附条件讨论占比'})[p.metric_key]||'方向构成'}
function alignedMetricConnect(previous,p){
  if(previous?.source_series_mode==='retrospective'||p?.source_series_mode==='retrospective')return typeof aiLaborHistoryConnect==='function'&&aiLaborHistoryConnect(previous,p);
  if(!previous||p.break_before||p.gap_before||previous.break_after)return false;
  const keys=['measurement_version','measurement_contract_sha256','contract_sha256'];
  if(previous.metric_key||p.metric_key)keys.push('measurement_definition_sha256','metric_key');
  if(keys.some(k=>!previous[k]||previous[k]!==p[k]))return false;
  if(Date.parse(p.target_date+'T00:00:00Z')-Date.parse(previous.target_date+'T00:00:00Z')!==86400000||Date.parse(p.at)<=Date.parse(previous.at))return false;
  // A same-day batch release is drawn as separate dots, a conservative display
  // convention rather than an extra requirement for a valid daily observation.
  const releaseDay=q=>new Date(Date.parse(q.at)+8*3600000).toISOString().slice(0,10);
  return releaseDay(previous)!==releaseDay(p);
}
function alignedMetricLine(points,x,y){let d='',previous=null;for(const p of points){d+=(alignedMetricConnect(previous,p)?'L':'M')+x(Date.parse(p.at)).toFixed(2)+','+y(p.value).toFixed(2)+' ';previous=p}return d}
function alignedMetricTooltip(p){if(p.source_series_mode==='retrospective')return typeof aiLaborHistoryTooltip==='function'?aiLaborHistoryTooltip(p):'事后重建的历史样本';return p.metric_key?`${alignedDirectionName(p)} ${p.value.toFixed(2)}% · 分母T=${p.T}\n目标采集日 ${p.target_date}\n实际采集 ${fmt(p.observed_at)}\n方向复核释放 ${fmt(p.feature_available_at)}`:`已释放样本讨论占比 ${p.value.toFixed(2)}% · T/N=${p.T}/${p.N}\n目标采集日 ${p.target_date}\n实际采集 ${fmt(p.observed_at)}\n复核释放 ${fmt(p.feature_available_at)}`}
function alignedDailyPointDetail(p){
  if(p.source_series_mode==='retrospective')return typeof aiLaborHistoryPointDetail==='function'?aiLaborHistoryPointDetail(p):'';
  const direction=Boolean(p.metric_key),label=direction?alignedDirectionName(p):'样本讨论占比';
  return `<h3>${esc(label)} · ${p.value.toFixed(2)}%</h3><p>${direction?`相关讨论 ${p.T} 篇`:`相关讨论 ${p.T} / ${p.N} 篇`}<br>采集日期 ${esc(p.target_date)} · 发布 ${esc(fmt(p.feature_available_at))}</p>${p.run_id&&typeof page!=='undefined'&&page==='tracking'?`<button data-tracking-daily-review="${esc(p.run_id)}">查看本日原文 →</button>`:''}`;
}
function alignedMetricSeriesNote(d,desk){
  if(d.isHistorySeries)return '<p class="alignment-metric-note alignment-history-watermark">事后重建 · 不能用于当时预测。</p>';
  return desk.mode!=='intraday'&&!d.metricPoints.length?'<p class="alignment-metric-note">暂无可展示的叙事指标数据。</p>':'';
}
function alignedLine(points,key,x,y,gap){let d='',previous=null;for(const p of points){if(!Number.isFinite(p[key])){previous=null;continue}const t=Date.parse(p.at);d+=(previous===null||gap&&t-previous>gap?'M':'L')+x(t).toFixed(2)+','+y(p[key]).toFixed(2)+' ';previous=t}return d}
function alignedSVG(d,desk){
  const intraday=desk.mode==='intraday',bottom=intraday?320:453,sourceRow=intraday?292:396,axisY=intraday?343:475;
  if(d.start===null)return intraday?'<div class="empty">当前没有已保存的盘中行情或可定位的原文事件。</div>':'<div class="empty">选择已建档叙事后，原文、档案变化和行情会显示在同一时间轴；当前没有可对齐的时点。</div>';
  const span=Math.max(d.end-d.start,60000),pad=span*.025,x=t=>108+(t-d.start+pad)/(span+2*pad)*798;
  const vals=d.points.flatMap(p=>[p.value,p.benchmark_value]).filter(Number.isFinite);
  const low=vals.length?Math.min(...vals):0,high=vals.length?Math.max(...vals):1,delta=Math.max(high-low,desk.mode==='daily'?.2:.1);
  const ymin=low-delta*.16,ymax=high+delta*.16,y=v=>233-(v-ymin)/(ymax-ymin)*155;
  const sourceEvents=d.events.filter(alignedSourceEvent);
  const archiveEvents=d.events.filter(e=>!alignedSourceEvent(e));
  const ticks=Array.from({length:5},(_,i)=>d.start+span*i/4);
  const guide=d.at&&Number.isFinite(Date.parse(d.at))?`<line class="alignment-cursor" x1="${x(Date.parse(d.at))}" x2="${x(Date.parse(d.at))}" y1="58" y2="${bottom}"/>`:'';
  const grids=Array.from({length:3},(_,i)=>{const v=ymin+(ymax-ymin)*i/2;return `<line class="alignment-gridline" x1="108" x2="906" y1="${y(v)}" y2="${y(v)}"/><text class="alignment-axis" x="99" y="${y(v)+4}" text-anchor="end">${v.toFixed(2)}${desk.mode==='intraday'?'%':''}</text>`}).join('');
  const metricMax=Math.max(1,...d.metricPoints.map(p=>p.value));
  const lineMetric=d.metric?.chart_type==='line',metricY=v=>357-v/100*80;
  const ratioPlot=d.metricPoints.length?`${[0,50,100].map(v=>`<line class="alignment-gridline" x1="108" x2="906" y1="${metricY(v)}" y2="${metricY(v)}"/><text class="alignment-axis" x="99" y="${metricY(v)+4}" text-anchor="end">${v}%</text>`).join('')}<path class="alignment-metric-line" d="${alignedMetricLine(d.metricPoints,x,metricY)}"/>${d.metricPoints.map(p=>`<circle class="alignment-metric-dot" data-aligned-at="${esc(p.at)}" cx="${x(Date.parse(p.at))}" cy="${metricY(p.value)}" r="5" role="button" tabindex="0" aria-label="${esc(alignedMetricTooltip(p))}"><title>${esc(alignedMetricTooltip(p))}</title></circle>`).join('')}`:'';
  const metricPlot=intraday?'':d.metricPoints.length?(lineMetric?ratioPlot:d.metricPoints.map(p=>`<rect class="alignment-count" data-aligned-at="${esc(p.at)}" x="${x(Date.parse(p.at))-7}" y="${348-p.value/metricMax*45}" width="14" height="${p.value/metricMax*45}"><title>${esc(p.date||fmt(p.at))} · ${p.value} ${esc(d.metric?.unit||'份')}</title></rect><text class="alignment-count-label" x="${x(Date.parse(p.at))}" y="${340-p.value/metricMax*45}" text-anchor="middle">${p.value}</text>`).join('')):`<rect x="108" y="296" width="798" height="58" fill="url(#alignment-unavailable)"/><text class="alignment-empty-label" x="120" y="329">${lineMetric?(d.isHistorySeries?'尚无完整复核的历史日点 · 保留缺口':'尚无合格并已释放的日级点 · 留空不代表0'):esc(d.metric?.name||'叙事指标')+'暂无可比序列 · 留空不代表0'}</text>`;
  const markers=(events,row)=>events.map((e,i)=>{const yy=row+(i%2?11:-11),xx=x(Date.parse(e.at)),isPub=e.kind==='source_publication',isAvail=e.kind==='source_availability';return `<g class="alignment-event ${isPub?'publication':isAvail?'availability':'archive'} ${e.id===d.selected?.id&&!desk.selectedTime?'selected':''}" data-aligned-event="${esc(e.id)}" role="button" tabindex="0" aria-label="${esc(alignedKind(e.kind)+' · '+fmt(e.at)+' · '+e.label)}"><line x1="${xx}" x2="${xx}" y1="${row}" y2="${yy}"/><circle cx="${xx}" cy="${yy}" r="7"/><title>${esc(alignedKind(e.kind))} · ${esc(fmt(e.at))}\n${esc(e.label)}</title></g>`}).join('');
  return `<div class="alignment-chart-scroll"><svg class="alignment-chart${intraday?' alignment-intraday-chart':''}${d.isHistorySeries?' alignment-history-chart':''}" viewBox="0 0 960 ${intraday?370:505}" role="img" aria-label="${intraday?'ETF盘中行情与原文事件共用时间轴':'ETF走势、叙事指标、来源和档案事件共用时间轴'}">${intraday?'':'<defs><pattern id="alignment-unavailable" width="8" height="8" patternUnits="userSpaceOnUse"><path d="M0 8L8 0" stroke="#e4e9df" stroke-width="1"/></pattern></defs>'}${d.isHistorySeries?'<text class="alignment-history-watermark" x="108" y="38">事后重建 · 不能用于当时预测</text>':''}<text class="alignment-lane-label" x="17" y="103">ETF走势</text>${intraday?'':'<text class="alignment-lane-label" x="17" y="316">叙事指标</text>'}<text class="alignment-lane-label" x="17" y="${sourceRow+6}">原文事件</text>${intraday?'':`<text class="alignment-lane-label" x="17" y="444">${d.isHistorySeries?'补采时钟见明细':'档案操作'}</text>`}${grids}${d.points.length?`<path class="alignment-price" d="${alignedLine(d.points,'value',x,y,intraday?180000:0)}"/>${d.points.some(p=>Number.isFinite(p.benchmark_value))?`<path class="alignment-benchmark" d="${alignedLine(d.points,'benchmark_value',x,y,0)}"/>`:''}${d.points.map(p=>`<circle class="alignment-price-dot" data-aligned-at="${esc(p.at)}" cx="${x(Date.parse(p.at))}" cy="${y(p.value)}" r="3.5"><title>${esc(fmt(p.at))} · ${p.value.toFixed(3)}${intraday?'%（相对昨收）':'（窗口首点100）'}</title></circle>`).join('')}`:'<text class="alignment-empty-label" x="120" y="157">这个范围尚无所选ETF的已保存行情</text>'}${metricPlot}<line class="alignment-gridline" x1="108" x2="906" y1="${sourceRow}" y2="${sourceRow}"/>${intraday?'':'<line class="alignment-gridline" x1="108" x2="906" y1="438" y2="438"/>'}${markers(sourceEvents,sourceRow)}${intraday?'':markers(archiveEvents,438)}${guide}${ticks.map((t,i)=>`<line class="alignment-gridline" x1="${x(t)}" x2="${x(t)}" y1="58" y2="${bottom}"/><text class="alignment-axis" x="${x(t)}" y="${axisY}" text-anchor="${i===0?'start':i===4?'end':'middle'}">${esc(fmt(new Date(t).toISOString()).replace(/:\d{2}$/,''))}</text>`).join('')}</svg></div>`;
}
function alignedDetail(d,desk){
  if(!d.at)return '<p class="small muted">等待可对齐的真实时点。</p>';
  const stamp=Date.parse(d.at),before=d.neighbors.findLast(p=>Date.parse(p.at)<=stamp),after=d.neighbors.find(p=>Date.parse(p.at)>stamp);
  const metricPoint=(desk.selectedTime||d.defaultMetric)?d.metricPoints.find(p=>Date.parse(p.at)===stamp):null;
  const e=desk.selectedTime||metricPoint?null:d.selected;
  const savedId=typeof page!=='undefined'&&['tracking','study'].includes(page)?e?.saved_evidence_id:null;
  const shown=p=>p?`${fmt(p.at)} · ${p.value.toFixed(3)}${desk.mode==='daily'?'（窗口首点100）':'%（相对昨收）'}${d.points.includes(p)?'':' · 图示范围外'}`:'暂无已保存行情';
  return `<div class="alignment-point-detail"><div><span class="eyebrow">共用光标</span><h3>${esc(e?alignedKind(e.kind):desk.mode==='intraday'?'行情观测时点':'行情/指标观测时点')} · ${fmt(d.at)}</h3>${metricPoint&&(d.metric?.id==='ai_labor_snapshot_share'||alignedDirectionMetric(d.metric?.id)||alignedHistoryMetric(d.metric?.id))?alignedDailyPointDetail(metricPoint):''}${e?`<p>${esc(alignedTitle(e))}</p><p class="small muted">${['source_publication','source_availability'].includes(e.kind)?'':esc(e.detail||'')} ${esc(alignedTimeBasis(e))}</p>${e.relation?`<span class="chip grey">归档关系：${({same_claim:'同一解释',counterargument:'反对解释',related_context:'相关背景'})[e.relation]||'待核'} · 不表示作者采用</span>`:''}${alignedChanges(e)}${e.quote?`<blockquote>${esc(e.quote)}</blockquote>`:''}${savedId?'<button type="button" data-tracking-doc="'+esc(savedId)+'">查看原文与日期依据</button>':''}${e.url?link(e.url,savedId?'来源网页':'核对原文'):''}${d.isHistorySeries&&e.evidence_id?`<button data-ai-labor-history-document="${esc(e.evidence_id)}">读本次保存原文 →</button>`:''}`:''}</div><div><h3>这个时点附近的ETF观测</h3><p class="small">前一/当时：${esc(shown(before))}<br>后一：${esc(shown(after))}</p>${metricPoint&&before&&!after&&!d.isHistorySeries?'<p class="small alignment-release-gap">指标在最新已保存ETF行情之后释放，尚无之后行情；不会回填到此前收盘。</p>':''}</div></div>`;
}
function renderAlignedDesk(research,{watchName}={}){
  const desk=currentAlignmentDesk(),d=alignedData(research,desk);if(!d)return '<div class="empty">正在准备叙事与ETF的共同时间轴…</div>';
  const intraday=desk.mode==='intraday';
  const windowControl=intraday?'':`<label>观察窗口 <select id="alignment-window"><option value="0" ${desk.window===0?'selected':''}>${d.isHistorySeries?'全部回顾范围':'全部来源历史'}</option>${d.isHistorySeries?'':`<option value="-1" ${desk.window===-1?'selected':''}>行情窗口（全部已存收盘）</option>`}<option value="5" ${desk.window===5?'selected':''}>最近5个收盘观测</option><option value="20" ${desk.window===20?'selected':''}>最近20个收盘观测</option><option value="30" ${desk.window===30?'selected':''}>最近30个收盘观测</option></select></label>`;
  const metricControl=intraday?'':`<label>叙事指标 <select id="alignment-metric">${(d.a.metrics||[]).map(m=>`<option value="${esc(m.id)}" ${desk.metric===m.id?'selected':''}>${esc(m.name)}${m.metric_evidence?.enabled===false?(m.ready?' · 旧值可读／新值停用':' · 新值停用'):m.ready?'':' · 待计算'}</option>`).join('')}</select></label>`;
  const definition=intraday?(research.selected_narrative?.title?`<p class="small muted">原文范围：${esc(research.selected_narrative.title)}</p>`:''):research.selected_narrative?.definition?`<div class="alignment-definition"><b>当前叙事定义 · v${research.selected_narrative.version}</b><p>${esc(research.selected_narrative.definition.cause)} <span>→</span> ${esc(research.selected_narrative.definition.effect)}</p><small>有原文的因果解释 · 传播与ETF暴露仍待核</small></div>`:'';
  const metricNotes=intraday?'':alignedMetricSeriesNote(d,desk);
  return `<section class="surface aligned-desk"><div class="section-title"><div><div class="eyebrow">SHARED TIMELINE</div><h2>${intraday?'ETF盘中行情与原文事件':'叙事 × ETF · 同轴观察'}</h2></div><span class="chip grey">${intraday?'事件对照 · 影响待检验':(d.isHistorySeries?'回顾研究 · 事后重建':d.a.series_mode==='prospective'?'正式跟踪 · 时间对照':'时间对照')+' · 关联待检验'}</span></div>
  <div class="alignment-controls"><div class="alignment-mode" role="group" aria-label="同轴行情频率"><button data-aligned-mode="daily" class="${intraday?'':'active'}">日频背景</button>${d.isHistorySeries?'':`<button data-aligned-mode="intraday" class="${intraday?'active':''}">盘中观测</button>`}</div>${windowControl}${metricControl}</div>
  <div class="alignment-legend"><span class="legend-price">${esc(watchName||selectedWatch()?.name||research.symbol)}</span>${d.points.some(p=>Number.isFinite(p.benchmark_value))?'<span class="legend-benchmark">沪深300ETF宽基</span>':''}<span class="legend-publication">原文发表</span>${d.isHistorySeries?'':'<span class="legend-availability">本项目可得</span>'}${d.isHistorySeries||intraday?'':'<span class="legend-archive">建档 / 复核 / 保存</span>'}</div>
  <p class="alignment-basis">${intraday?'相对昨收（%）':'窗口首个共同收盘为100，不含分红。'} 点击时间轴查看原文与行情。</p>
  ${definition}${alignedSVG(d,desk)}${metricNotes}${alignedDetail(d,desk)}
  <details id="alignment-events" class="alignment-event-details" ${desk.eventsOpen?'open':''}><summary>查看时间轴事件列表（${d.events.length}条）</summary><div class="alignment-event-list">${d.events.map(e=>`<button data-aligned-event="${esc(e.id)}" class="${e.id===d.selected?.id&&!desk.selectedTime?'active':''}"><small>${esc(fmt(e.at))}</small><b>${esc(alignedKind(e.kind))}</b><span>${esc(alignedTitle(e))}</span></button>`).join('')||`<p class="small muted">${intraday?'尚无可定位的原文事件；行情有保存记录时仍可查看。':'尚无所选叙事的可定位事件；请选择叙事档案。'}</p>`}</div></details>
  ${d.hiddenEvents?`<p class="small muted">还有 ${d.hiddenEvents} 条较早事件。切换更大的观察窗口可查看。</p>`:''}</section>`;
}
function renderAlignedUpdate(){
  if(typeof page!=='undefined'&&page==='study'&&typeof updateStudyETFTimeline==='function'&&updateStudyETFTimeline())return;
  render();
}
function selectAlignedEvent(id,{reveal=false}={}){
  const desk=currentAlignmentDesk();
  desk.selectedEvent=id;
  desk.selectedTime=null;
  desk.revealEvent=reveal;
}
function bindAlignedDesk(){
  const desk=currentAlignmentDesk();
  const events=$('alignment-events'),window=$('alignment-window'),metric=$('alignment-metric');
  if(events)events.ontoggle=e=>{if(e.target.isConnected!==false)desk.eventsOpen=e.target.open};
  if(window)window.onchange=e=>{desk.window=Number(e.target.value);desk.selectedTime=null;renderAlignedUpdate();$('alignment-window')?.focus?.({preventScroll:true})};
  if(metric)metric.onchange=e=>{desk.metric=e.target.value;desk.manualMetric=true;renderAlignedUpdate();$('alignment-metric')?.focus?.({preventScroll:true})};
}
document.addEventListener('click',e=>{
  const mode=e.target.closest('[data-aligned-mode]'),event=e.target.closest('[data-aligned-event]'),point=e.target.closest('[data-aligned-at]');
  const desk=currentAlignmentDesk();
  if(mode){desk.mode=mode.dataset.alignedMode;desk.selectedTime=null}
  else if(event)selectAlignedEvent(event.dataset.alignedEvent);
  else if(point)desk.selectedTime=point.dataset.alignedAt;
  else return;
  renderAlignedUpdate();
});
document.addEventListener('keydown',e=>{
  if(!['Enter',' '].includes(e.key))return;
  const event=e.target.closest?.('[data-aligned-event]'),point=e.target.closest?.('[data-aligned-at]');
  if((!event&&!point)||(event||point).tagName==='BUTTON')return;
  e.preventDefault();
  if(event)selectAlignedEvent(event.dataset.alignedEvent);
  else currentAlignmentDesk().selectedTime=point.dataset.alignedAt;
  renderAlignedUpdate();
});
