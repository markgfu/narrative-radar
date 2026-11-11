const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {pathToFileURL}=require('node:url');

test('sector plugin exposes exactly four scoped tools, refuses shells and invalid args',async()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'sector-plugin-'));
  const prior=global.fetch,received=[];
  global.fetch=async(url,options)=>{received.push({url:String(url),options});return{ok:true,json:async()=>options?.method==='POST'?{status:'ok'}:{session_id:'test',scope_hash:'a'.repeat(64),source_read_only:true,model_has_publish_tool:false}}};
  try{
    const plugin=await import(pathToFileURL(path.resolve(__dirname,'../harness/sector-news-tools.mjs')).href);
    const tools=[],guards=[];
    const ctx={tools:{register:value=>tools.push(value),guard:fn=>guards.push(fn),schemas:()=>tools.map(t=>({name:t.name}))}};
    const config={endpoint:'http://127.0.0.1:45678',tracePath:path.join(dir,'trace.jsonl'),inventoryPath:path.join(dir,'inventory.json'),preflightPath:path.join(dir,'preflight.json')};
    plugin.apply(ctx,config);await new Promise(resolve=>setImmediate(resolve));
    assert.deepEqual(tools.map(t=>t.name).sort(),['get_sector_scope','inspect_quote','read_sector_page','search_sector_web']);
    assert.equal(guards[0]({name:'terminal-pwsh'}),'Only scoped sector web tools are allowed');
    assert.equal(guards[0]({name:'search_sector_web'}),undefined);
    const controller=new AbortController();
    await tools.find(t=>t.name==='get_sector_scope').execute({},{signal:controller.signal});
    const search=tools.find(t=>t.name==='search_sector_web');
    await assert.rejects(()=>search.execute({query_id:123},{signal:controller.signal}));
    await assert.rejects(()=>search.execute({query_id:'query-policy',url:'https://evil.example'},{signal:controller.signal}));
    assert.equal(received.length,2);
    assert.equal(JSON.parse(fs.readFileSync(config.preflightPath,'utf8')).model_has_publish_tool,false);
    assert.throws(()=>plugin.apply(ctx,{...config,endpoint:'https://api.deepseek.com'}),/loopback/);
  }finally{
    global.fetch=prior;
    assert.equal(path.dirname(path.resolve(dir)),path.resolve(os.tmpdir()));
    assert.match(path.basename(dir),/^sector-plugin-/);
    fs.rmSync(dir,{recursive:true,force:true});
  }
});
