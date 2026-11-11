import { writeFileSync,appendFileSync,renameSync } from 'node:fs';
export const name='personal-subscription-retrieval';
export const inject=['tools'];
export function apply(ctx,config){
  const endpoint=new URL(config.endpoint);
  if(endpoint.protocol!=='http:'||endpoint.hostname!=='127.0.0.1')throw Error('Explicit loopback required');
  if(config.preflightPath){
    const save=value=>{writeFileSync(config.preflightPath+'.tmp',JSON.stringify(value));renameSync(config.preflightPath+'.tmp',config.preflightPath)};
    fetch(new URL('/health',endpoint),{signal:AbortSignal.timeout(5000)})
      .then(async r=>{if(!r.ok)throw Error('Health failed');save({...await r.json(),ok:true})})
      .catch(e=>save({ok:false,error_type:e.name}));
  }
  const specs=[
    ['get_subscription_context','Read the host-selected personal feed window, exact selected versions, completeness flags and read coverage. Not market narrative prevalence.',{}],
    ['get_subscription_document','Read ALL captured feed text as exact ordered passages. These may be summaries; no fetched article or audio transcript is implied.',{item_id:{type:'string'},version_id:{type:'string'}}],
    ['search_subscriptions','Search exact text inside this personal snapshot. Hits are not sentiment, narrative heat or independent sources.',{query:{type:'string'},limit:{type:'integer'}}],
  ];
  for(const [name,description,properties] of specs){
    const required=Object.keys(properties).filter(k=>k!=='limit');
    ctx.tools.register({name,description,parameters:{type:'object',properties,required,additionalProperties:false},
      output:{schema:{type:'object',additionalProperties:true},render:(_a,v)=>[{type:'text',text:JSON.stringify(v)}]},
      async execute(args,exec){
        if(!args||typeof args!=='object'||Array.isArray(args)||required.some(k=>!(k in args))||Object.keys(args).some(k=>!(k in properties)))throw Error('Invalid read-only args');
        for(const [k,v] of Object.entries(args))if(properties[k].type==='integer'?!Number.isInteger(v):typeof v!==properties[k].type)throw Error('Invalid type');
        const r=await fetch(new URL('/'+name,endpoint),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(args),signal:AbortSignal.any([exec.signal,AbortSignal.timeout(15000)])});
        if(!r.ok)throw Error('Personal retrieval rejected');const result=await r.json();
        appendFileSync(config.tracePath,JSON.stringify({tool:name,args,result})+'\n');return result;
      }});
  }
  const allowed=specs.map(x=>x[0]).sort();ctx.tools.guard(exec=>allowed.includes(exec.name)?undefined:'Only personal read-only tools are allowed');
  const names=ctx.tools.schemas().map(s=>s.name).sort();if(JSON.stringify(names)!==JSON.stringify(allowed))throw Error('Unexpected personal tool inventory');
  writeFileSync(config.inventoryPath,JSON.stringify({registered_tools:names}));
}
