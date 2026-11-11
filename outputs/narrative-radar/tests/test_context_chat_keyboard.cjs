const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const attention=require('../frontend/attention.js');
const source=fs.readFileSync(path.join(__dirname,'../frontend/context-chat.js'),'utf8');
const notesSource=fs.readFileSync(path.join(__dirname,'../frontend/narrative-notes.js'),'utf8');
const clone=value=>JSON.parse(JSON.stringify(value));

// Run the actual frontend with a small DOM stand-in. The request boundary stays
// pending: these checks prove keyboard dispatch and request scope, not a model answer.
function fixture(){
  const nodes=new Map(),listeners=new Map(),requests=[],submissions=[],timers=[];
  let context;
  const document={
    activeElement:null,
    body:{classList:{toggle(){},contains:()=>false}},
    addEventListener(type,listener){
      if(!listeners.has(type))listeners.set(type,[]);
      listeners.get(type).push(listener);
    },
    querySelectorAll:()=>[]
  };
  function node(id){
    if(!nodes.has(id))nodes.set(id,{
      id,dataset:{},value:'',checked:false,disabled:false,hidden:false,open:false,
      innerHTML:'',textContent:'',scrollTop:0,scrollHeight:0,
      contains:()=>false,setAttribute(){},querySelectorAll:()=>[],
      classList:{toggle(){},contains:()=>false},
      focus(){document.activeElement=this},
      requestSubmit(){
        assert.equal(id,'context-chat-form');
        submissions.push(Promise.resolve(this.onsubmit({preventDefault(){}})));
      }
    });
    return nodes.get(id);
  }
  context=vm.createContext({
    console,Map,JSON,Date,document,$:node,NarrativeAttention:attention,
    esc:value=>String(value??''),fmt:String,link:()=>'',
    window:{matchMedia:()=>({matches:false})},
    localStorage:{getItem:()=>null,setItem(){}},location:{hash:''},
    catalogue:{revision:14,scope:{dataset_id:'keyboard-fixture'},records:[],candidates:[]},
    desk:{id:null},selectedRecord:null,page:'overview',guarded:handler=>handler,
    setTimeout:callback=>{timers.push(callback);return timers.length},clearTimeout(){},
    api(url,args){
      requests.push({url,args:clone(args)});
      assert.equal(url,'/api/chat/run','no polling or successful response is simulated');
      return new Promise(()=>{});
    }
  });
  vm.runInContext(source,context,{filename:'context-chat.js'});
  function press(options={}){
    const event={key:'Enter',shiftKey:false,isComposing:false,keyCode:13,repeat:false,
      prevented:false,preventDefault(){this.prevented=true},...options};
    node('context-chat-input').onkeydown(event);
    return event;
  }
  async function recommend(index){
    const target={closest:selector=>selector==='[data-chat-recommend]'?{dataset:{chatRecommend:String(index)}}:null};
    for(const listener of listeners.get('click')||[])await listener({target});
  }
  function pressRecommendation(index,options={}){
    const target={closest:selector=>selector==='[data-chat-recommend]'?{dataset:{chatRecommend:String(index)}}:null};
    const event={key:'Enter',shiftKey:false,isComposing:false,keyCode:13,repeat:false,
      target,prevented:false,preventDefault(){this.prevented=true},...options};
    for(const listener of listeners.get('keydown')||[])listener(event);
    return event;
  }
  function touchAttention(kind,id,label){
    const target={closest:selector=>selector==='[data-chat-kind]'?{dataset:{chatKind:kind,chatId:id,chatLabel:label}}:null};
    for(const listener of listeners.get('pointerdown')||[])listener({target,pointerType:'touch'});
  }
  return {node,press,recommend,pressRecommendation,touchAttention,requests,submissions,run:code=>vm.runInContext(code,context)};
}

test('Enter sends one question with its staged context and action',()=>{
  const f=fixture();
  f.run("stageChat({kind:'narrative',id:'story-a',label:'叙事甲'},'narrative_summary',' 请核对这条叙事 ')");
  const event=f.press();
  assert.equal(event.prevented,true);
  assert.equal(f.submissions.length,1);
  assert.deepEqual(f.requests,[{url:'/api/chat/run',args:{
    selection:{kind:'narrative',id:'story-a'},action:'narrative_summary',question:'请核对这条叙事',
    use_knowledge:false,parent_job_id:null,expected_revision:14,expected_dataset_id:'keyboard-fixture'
  }}]);
  assert.equal(f.run('chatDesk.messages.length'),1);
  assert.equal(f.run('chatDesk.running'),true);
});

test('Shift+Enter leaves newline handling to the textarea without sending',()=>{
  const f=fixture();
  f.run("stageChat({kind:'workspace',id:'workspace'},'research','第一行')");
  const event=f.press({shiftKey:true});
  assert.equal(event.prevented,false);
  assert.equal(f.submissions.length,0);
  assert.equal(f.requests.length,0);
});

test('Chinese candidate confirmation Enter does not dispatch a request',()=>{
  const f=fixture();
  f.run("stageChat({kind:'workspace',id:'workspace'},'research','中文候选')");
  for(const options of [{isComposing:true},{isComposing:false,keyCode:229}]){
    const event=f.press(options);
    assert.equal(event.prevented,false,'candidate confirmation remains available to the input method');
  }
  assert.equal(f.submissions.length,0);
  assert.equal(f.requests.length,0);
  assert.equal(f.node('context-chat-input').value,'中文候选');
});

test('repeated Enter while a request is running cannot add a second question or request',()=>{
  const f=fixture();
  f.run("stageChat({kind:'etf',id:'510300.SH'},'etf_technical','请核对日K资料')");
  f.press();
  f.press({repeat:true});
  f.press();
  f.node('context-chat-form').requestSubmit();
  assert.equal(f.requests.length,1);
  assert.equal(f.run('chatDesk.messages.length'),1);
  assert.equal(f.node('context-chat-send').disabled,true);
});

test('blank Enter cannot produce a model request or an empty question bubble',()=>{
  const f=fixture();
  f.node('context-chat-input').value=' \n\t ';
  f.press();
  assert.equal(f.requests.length,0);
  assert.equal(f.run('chatDesk.messages.length'),0);
  assert.equal(f.run('chatDesk.running'),false);
});

test('a selected recommendation retains its question and context when touch attention moves before Enter',async()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'etf',id:'510300.SH',label:'沪深300ETF · 510300'};renderChatSuggestions()");
  await f.recommend(1);
  const question=f.node('context-chat-input').value;
  assert.match(question,/这只ETF/);
  assert.equal(f.requests.length,0,'choosing a recommendation only stages the draft');
  f.touchAttention('narrative','story-b','叙事乙');
  assert.equal(f.node('chat-draft-label').textContent,'本条使用：沪深300ETF · 510300');
  f.press();
  assert.deepEqual(f.requests[0].args.selection,{kind:'etf',id:'510300.SH'});
  assert.equal(f.requests[0].args.action,'etf_technical');
  assert.equal(f.requests[0].args.question,question);
});

test('Enter sends an edited recommendation as written without switching to the latest attention object',async()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'narrative',id:'story-a',label:'叙事甲'};renderChatSuggestions()");
  await f.recommend(1);
  f.node('context-chat-input').value='请核对这条叙事的条件\n保留反向证据';
  f.node('context-chat-input').oninput({target:f.node('context-chat-input')});
  f.touchAttention('etf','159995.SZ','半导体ETF');
  f.press();
  assert.deepEqual(f.requests[0].args.selection,{kind:'narrative',id:'story-a'});
  assert.equal(f.requests[0].args.action,'narrative_summary');
  assert.equal(f.requests[0].args.question,'请核对这条叙事的条件\n保留反向证据');
});

test('Enter on a recommendation only fills that question and focuses the input',()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'etf',id:'510300.SH',label:'沪深300ETF · 510300'};renderChatSuggestions()");
  const question=attention.recommendations({kind:'etf'})[1].question;
  const event=f.pressRecommendation(1);
  assert.equal(event.prevented,true,'native button activation is cancelled after handling Enter');
  assert.equal(f.submissions.length,0,'moving focus does not redispatch this Enter to the input');
  assert.equal(f.requests.length,0);
  assert.equal(f.run('chatDesk.messages.length'),0);
  assert.equal(f.run('document.activeElement.id'),'context-chat-input');
  assert.equal(f.node('context-chat-input').value,question);
  assert.deepEqual(clone(f.run('chatDesk.draftContext')),{kind:'etf',id:'510300.SH',label:'沪深300ETF · 510300'});
  assert.equal(f.run('chatDesk.draftAction'),'etf_technical');
});

test('mouse activation of a recommendation still fills the draft without sending',async()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'narrative',id:'story-a',label:'叙事甲'};renderChatSuggestions()");
  await f.recommend(1);
  assert.equal(f.node('context-chat-input').value,attention.recommendations({kind:'narrative'})[1].question);
  assert.equal(f.requests.length,0);
  assert.equal(f.submissions.length,0);
  assert.equal(f.run('chatDesk.messages.length'),0);
});

test('a repeated recommendation key and a later native click only stage, never submit',async()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'narrative',id:'story-a',label:'叙事甲'};renderChatSuggestions()");
  f.pressRecommendation(1);
  const repeated=f.pressRecommendation(1,{repeat:true});
  assert.equal(repeated.prevented,true);
  // A browser should suppress this click after preventDefault; even if it is
  // delivered, the click route is only a draft action and cannot submit.
  await f.recommend(1);
  assert.equal(f.submissions.length,0);
  assert.equal(f.requests.length,0);
  assert.equal(f.run('chatDesk.messages.length'),0);
});

test('holding recommendation Enter cannot send after focus moves; a fresh input Enter sends once',()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'etf',id:'510300.SH',label:'沪深300ETF'};renderChatSuggestions()");
  f.pressRecommendation(1);
  const question=f.node('context-chat-input').value;
  const event=f.press({repeat:true});
  assert.equal(event.prevented,true);
  assert.equal(f.requests.length,0);
  assert.equal(f.submissions.length,0);
  assert.equal(f.node('context-chat-input').value,question);
  f.press();
  assert.equal(f.requests.length,1);
  assert.equal(f.submissions.length,1);
  assert.deepEqual(f.requests[0].args.selection,{kind:'etf',id:'510300.SH'});
  assert.equal(f.requests[0].args.action,'etf_technical');
  assert.equal(f.requests[0].args.question,question);
  f.press({repeat:true});
  f.press();
  assert.equal(f.requests.length,1);
  assert.equal(f.run('chatDesk.messages.length'),1);
});

test('repeated Enter and input-method signals cannot initiate a recommendation request',()=>{
  const f=fixture();
  f.run("chatDesk.focus={kind:'narrative',id:'story-a'};renderChatSuggestions()");
  assert.equal(f.pressRecommendation(1,{repeat:true}).prevented,true);
  for(const options of [{isComposing:true},{keyCode:229}]){
    assert.equal(f.pressRecommendation(1,options).prevented,false);
  }
  f.run("stageChat({kind:'workspace',id:'workspace'},'research','已填入的问题')");
  assert.equal(f.press({repeat:true}).prevented,true);
  assert.equal(f.requests.length,0);
  assert.equal(f.submissions.length,0);
});

test('Enter dispatches /record through the local recording handler before model, catalogue or knowledge setup',async()=>{
  const f=fixture();
  f.run(notesSource);
  f.run("catalogue=null;globalThis.recordDispatch=[];globalThis.recordKnowledgeCalls=0;globalThis.loadKnowledgeState=async()=>{recordKnowledgeCalls++;throw Error('Knowledge search must not run')};runNarrativeRecordChat=async(command,question)=>{recordDispatch.push({command,question});chatDesk.running=true}");
  f.node('chat-use-knowledge').checked=true;
  f.node('context-chat-input').value='/record AI可能替代任务';
  f.press();
  await Promise.all(f.submissions);
  f.press({repeat:true});f.press();f.node('context-chat-form').requestSubmit();
  assert.deepEqual(clone(f.run('recordDispatch')),[{command:{content:'AI可能替代任务',mode:'auto'},question:'/record AI可能替代任务'}]);
  assert.equal(f.run('recordKnowledgeCalls'),0);
  assert.equal(f.requests.length,0);
});

test('the actual form submit routes a polite recording request locally even with knowledge enabled',async()=>{
  const f=fixture();
  f.run(notesSource);
  f.run("globalThis.recordDispatch=[];globalThis.recordKnowledgeCalls=0;globalThis.loadKnowledgeState=async()=>{recordKnowledgeCalls++;throw Error('Knowledge search must not run')};runNarrativeRecordChat=async(command,question)=>{recordDispatch.push({command,question})}");
  f.node('chat-use-knowledge').checked=true;
  f.node('context-chat-input').value='帮我记下一个线索：AI会改变任务分工';
  f.node('context-chat-form').requestSubmit();
  await Promise.all(f.submissions);
  assert.deepEqual(clone(f.run('recordDispatch')),[{command:{content:'AI会改变任务分工',mode:'auto'},question:'帮我记下一个线索：AI会改变任务分工'}]);
  assert.equal(f.run('recordKnowledgeCalls'),0);
  assert.equal(f.requests.length,0);
});

test('an exact reading attachment is sent separately from the written question and keys its own thread',()=>{
  const f=fixture();
  f.run("globalThis.reading={kind:'subscription',id:'article-a',version_id:'body-v1',body_hash:'sha-a',start:5,end:20};stageChat({kind:'workspace',id:'workspace',label:'所选原文',reading_selection:reading},'research','这段有哪些条件？')");
  const key=f.run('chatThreadKey(chatDesk.draftContext,"research",false,null)');
  f.press();assert.equal(f.requests.length,1);
  assert.deepEqual(f.requests[0].args.reading_selection,{kind:'subscription',id:'article-a',version_id:'body-v1',body_hash:'sha-a',start:5,end:20});
  assert.equal(f.requests[0].args.question,'这段有哪些条件？');
  assert.notEqual(key,f.run('chatThreadKey({kind:"workspace",id:"workspace"},"research",false,null)'));
  assert.notEqual(key,f.run('chatThreadKey({kind:"workspace",id:"workspace",reading_selection:{...reading,start:6}},"research",false,null)'));
});

test('an invalid reading attachment retains the written draft and prevents all action/model dispatch',()=>{
  const f=fixture();f.run("globalThis.discoveryReadingContextValid=()=>false;globalThis.actionCalls=0;globalThis.tryWorkspaceAgentAction=async()=>{actionCalls++;return false};stageChat({kind:'workspace',id:'workspace',reading_selection:{}},'research','不要覆盖这个问题')");
  f.press();assert.equal(f.requests.length,0);assert.equal(f.run('actionCalls'),0);
  assert.equal(f.node('context-chat-input').value,'不要覆盖这个问题');
  assert.match(f.run('chatDesk.messages.at(-1).text'),/阅读对象已经改变/);
});
