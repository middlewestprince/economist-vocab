const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

function addon(){
  const context={Zotero:{Utilities:{generateObjectKey:()=> 'ABCDEFGH'},Annotations:{saveFromJSON:async()=>{}}},Services:{},IOUtils:{},PathUtils:{},Ci:{}};
  vm.createContext(context);vm.runInContext(fs.readFileSync('addon/vocab.js','utf8'),context);
  return {plugin:context.EconomistVocab,context};
}

test('an old lookup cannot replace a new selection',async()=>{
  const {plugin,context}=addon();let release;
  context.Zotero.Items={get:()=>({getFilePathAsync:async()=>'/synthetic.pdf'})};
  plugin.request=()=>new Promise(resolve=>{release=resolve;});
  const reader={itemID:1},box={isConnected:true};
  const old={reader,box,annotation:{text:'old'}};plugin.states.set(reader,old);
  const work=plugin.lookup(old);await new Promise(resolve=>setImmediate(resolve));
  const fresh={reader,box};plugin.states.set(reader,fresh);
  release({source_id:'test-source'});await work;
  assert.equal(old.selection,undefined);assert.equal(plugin.states.get(reader),fresh);
});

test('failed annotation retries the prepared operation and key',async()=>{
  const {plugin,context}=addon();let attempts=0,completed=0;
  const used=[];
  context.Zotero.Annotations.saveFromJSON=async(attachment,annotation)=>{used.push(annotation.key);if(++attempts===1)throw Error('synthetic failure');};
  plugin.request=async(path)=>path==='collect/prepare'?{operation_id:'stable-op',status:'pending',data:{annotation_key:'STABLE23'}}:(completed++,{});
  plugin.node=()=>({style:{}});plugin.render=()=>{};
  const state={operationID:'original-op',annotation:{pageLabel:'4',sortIndex:'00003|00001|00000'},
    result:{analysis_id:'analysis',page_index:3,card:{definition_zh:'测试',mini_note:'测试'}},
    attachment:{key:'ATTACH23'},doc:{},box:{isConnected:true,append(){}},reader:{}};
  plugin.states.set(state.reader,state);const button={};
  await plugin.collect(state,button,null);
  assert.equal(button.textContent,'重试收藏');assert.equal(button.disabled,false);assert.equal(completed,0);
  await plugin.collect(state,button,null);
  assert.equal(state.saved,true);assert.equal(completed,1);assert.deepEqual(used,['STABLE23','STABLE23']);
});

test('prepared saved selections do not create another annotation',async()=>{
  const {plugin,context}=addon();context.Zotero.Annotations.saveFromJSON=()=>assert.fail('duplicate annotation');
  plugin.request=async()=>({status:'saved'});plugin.render=()=>{};
  const state={result:{analysis_id:'a'},attachment:{key:'ATTACH23'},annotation:{},reader:{},box:{isConnected:true}};
  plugin.states.set(state.reader,state);await plugin.collect(state,{},null);assert.equal(state.saved,true);
});

test('the popup identifies reused local explanations',()=>{
  const {plugin}=addon();
  plugin.node=(doc,tag,text)=>({tag,text,style:{},children:[],append(...nodes){this.children.push(...nodes);}});
  plugin.button=()=>({});
  const box={children:[],replaceChildren(){this.children=[];},append(...nodes){this.children.push(...nodes);}};
  const state={doc:{},box,result:{text:'word',card:{definition_zh:'释义'},cache_hit:true,duplicates:[]}};
  plugin.render(state);
  assert.equal(box.children.filter(n=>n.text==='已复用本机讲解').length,1);
  state.result.cache_hit=false;plugin.render(state);
  assert.equal(box.children.filter(n=>n.text==='已复用本机讲解').length,0);
});
