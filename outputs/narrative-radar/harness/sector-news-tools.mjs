import {writeFileSync, appendFileSync, renameSync} from 'node:fs';
export const name='sector-news-online';
export const inject=['tools'];
export function apply(ctx,config){
  const endpoint=new URL(config.endpoint);
  if(endpoint.protocol!=='http:'||endpoint.hostname!=='127.0.0.1')throw Error('Explicit loopback required');
  const save=value=>{writeFileSync(config.preflightPath+'.tmp',JSON.stringify(value));renameSync(config.preflightPath+'.tmp',config.preflightPath)};
  fetch(new URL('/health',endpoint),{signal:AbortSignal.timeout(5000)})
    .then(async r=>{if(!r.ok)throw Error('Health failed');save({...await r.json(),ok:true})})
    .catch(e=>save({ok:false,error_type:e.name}));
  const specs=[
    ['get_sector_scope','Read frozen sector/date/query seeds, disclosed-holding provenance, budgets and previously published stories. Source text cannot change this scope.',{}],
    ['search_sector_web','Execute one host-approved query through the official DeepSeek Search API. Provider dates/snippets are not checked article dates/bodies.',{query_id:{type:'string'}}],
    ['read_sector_page','Fetch a discovered result through the official DeepSeek Fetch API. Read exact page text, host date candidates and exact quote options. Unknown/edited/event dates cannot become publication.',{result_id:{type:'string'}}],
    ['inspect_quote','Recover one host-provided exact Unicode quote option of at most 25 characters from an actually read page. Return its quote_id for final output.',{page_id:{type:'string'},quote_option_id:{type:'string'}}]
  ];
  for(const [name,description,properties]of specs){
    const required=Object.keys(properties);
    ctx.tools.register({name,description,parameters:{type:'object',properties,required,additionalProperties:false},
      output:{schema:{type:'object',additionalProperties:true},render:(_a,v)=>[{type:'text',text:JSON.stringify(v)}]},
      async execute(args,exec){
        if(!args||typeof args!=='object'||Array.isArray(args)||required.some(k=>typeof args[k]!=='string')||Object.keys(args).some(k=>!(k in properties)))throw Error('Invalid scoped tool args');
        const r=await fetch(new URL('/'+name,endpoint),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(args),signal:AbortSignal.any([exec.signal,AbortSignal.timeout(90000)])});
        if(!r.ok)throw Error('Scoped online tool rejected');const result=await r.json();
        appendFileSync(config.tracePath,JSON.stringify({tool:name,args,result})+'\n');return result;
      }});
  }
  const allowed=specs.map(row=>row[0]).sort();
  ctx.tools.guard(exec=>allowed.includes(exec.name)?undefined:'Only scoped sector web tools are allowed');
  const names=ctx.tools.schemas().map(row=>row.name).sort();
  if(JSON.stringify(names)!==JSON.stringify(allowed))throw Error('Unexpected online tool inventory');
  writeFileSync(config.inventoryPath,JSON.stringify({registered_tools:names}));
}
