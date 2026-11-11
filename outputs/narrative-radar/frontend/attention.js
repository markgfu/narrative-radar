(function(root){
  'use strict';
  const key=c=>c?c.kind+':'+c.id:'';
  class AttentionTracker{
    constructor(onCommit,{delay=1000,schedule=setTimeout,cancel=clearTimeout}={}){this.onCommit=onCommit;this.delay=delay;this.schedule=(callback,ms)=>schedule(callback,ms);this.cancel=id=>cancel(id);this.pending=null;this.timer=null;this.serial=0;this.last=null;this.locked=false}
    enter(context){if(!context||key(context)===key(this.pending)||key(context)===key(this.last)&&!this.pending)return;this.clear();this.pending={...context};const serial=this.serial;
      this.timer=this.schedule(()=>{if(serial!==this.serial||!this.pending)return;const value=this.pending;this.pending=null;this.timer=null;this.last=value;if(!this.locked)this.onCommit({...value})},this.delay)}
    leave(context){if(key(context)===key(this.pending))this.clear()}
    clear(){this.serial++;if(this.timer!==null)this.cancel(this.timer);this.timer=null;this.pending=null}
    setLocked(value){this.locked=Boolean(value);if(!this.locked&&this.last)this.onCommit({...this.last})}
  }
  function recommendations(context){
    const kind=context?.kind;
    if(kind==='narrative'||kind==='candidate')return [
      {label:'叙事金融论文',action:'papers',question:'请介绍已有资料中与叙事金融相关的核心论文，说明论文原始主张、本项目采用方式及尚未验证的部分。'},
      {label:'总结这条叙事',action:'narrative_summary',question:'请总结这条解释的原因、结果、说话人和条件，保留待核状态，并指出尚缺的证据。'},
      {label:'是否需要更新',action:'narrative_update',question:'这条解释是否有必要补充AI总结或更新？请只检查已收录资料，列出支持、反向解释与待核条件；不要自动修改档案或采集。'}];
    if(kind==='etf')return [
      {label:'K线形态分析',action:'etf_technical',question:'请基于这只ETF已保存的日K开高低收，描述最近的走势与形态；区分观察和推测，不给未经验证的交易信号。'},
      {label:'价量资料检查',action:'etf_technical',question:'这只ETF目前有哪些可核日K和成交量资料？能否做量价分析？缺失数据请保持未知，不补成交量。'},
      {label:'与宽基对照',action:'etf_compare',question:'请把这只ETF放在159995与510300的已采价格背景中对照，说明价格口径和局限，不把共同变化认作因果。'}];
    return [
      {label:'叙事金融论文',action:'papers',question:'请介绍本项目已有资料中的叙事金融核心论文，说明论文原始主张与项目改造的区别。'},
      {label:'如何发现叙事',action:'papers',question:'依据已有文献资料，如何区分普通话题、来源因果解释和反复传播的叙事？哪些指标仍待验证？'},
      {label:'资料还缺什么',action:'research',question:'当前工作台有哪些已核资料和未验证能力？请指出接下来需要哪些证据，不把研究原型说成已验证的交易系统。'}];
  }
  root.NarrativeAttention={AttentionTracker,recommendations,key};
  if(typeof module!=='undefined'&&module.exports)module.exports=root.NarrativeAttention;
})(typeof window!=='undefined'?window:globalThis);
