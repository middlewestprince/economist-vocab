/* global Zotero, Services, IOUtils, PathUtils, Ci */
var EconomistVocab = {
  base:"http://127.0.0.1:17863", pluginID:null, timer:null, listeners:[],
  states:new WeakMap(), syncing:false, lastError:null,
  async token(){
    const home=Services.dirsvc.get("Home",Ci.nsIFile).path;
    return (await IOUtils.readUTF8(PathUtils.join(home,"Library","Application Support","EconomistVocab","token"))).trim();
  },
  async request(path,method="GET",data){
    let key;try{key=await this.token();}catch{throw Error("本地词库服务尚未安装，请运行安装工具。");}
    try{
      const response=await Zotero.HTTP.request(method,this.base+"/api/"+path,{
        headers:{Authorization:"Bearer "+key,"Content-Type":"application/json"},
        body:data===undefined?undefined:JSON.stringify(data),responseType:"json",timeout:65000,
      });
      return response.response;
    }catch(error){
      const detail=error.xmlhttp?.response?.detail;
      throw Error(typeof detail==="string"?detail:"本地服务不可用或请求超时。请打开词库网页检查设置后重试。");
    }
  },
  open(){Zotero.launchURL(this.base);},
  node(doc,tag,text){const el=doc.createElementNS("http://www.w3.org/1999/xhtml",tag);if(text!==undefined)el.textContent=text;return el;},
  button(doc,label,action){const b=this.node(doc,"button",label);b.type="button";b.style.cssText="display:inline-block;max-width:100%;white-space:normal;border:1px solid #d8ddcf;background:#eef1e7;color:#304e41;border-radius:5px;padding:7px 10px;cursor:pointer;font-size:12px;margin:5px 6px 0 0";b.addEventListener("mousedown",e=>e.preventDefault());b.addEventListener("click",e=>{e.stopPropagation();action();});return b;},
  link(doc,label,url){const a=this.node(doc,"a",label);a.href=url;a.style.cssText="color:#597159;font-size:11px;margin-right:10px";a.addEventListener("mousedown",e=>e.preventDefault());a.addEventListener("click",e=>{e.preventDefault();e.stopPropagation();Zotero.launchURL(url);});return a;},
  async start(id){
    this.pluginID=id;
    const selection=event=>this.onSelection(event);
    const toolbar=event=>{
      const b=this.button(event.doc,"词库 · 阅读资料",()=>this.open());
      const enable=this.button(event.doc,"加入论文词库",async()=>{try{const a=Zotero.Items.get(event.reader.itemID);await this.request('papers/enable','POST',{pdf_path:await a.getFilePathAsync(),attachment_key:a.key,title:a.getField('title')});enable.textContent='已加入论文词库';}catch(e){enable.textContent=e.message;}});enable.classList.add('economist-vocab-toolbar');event.append(enable);
      b.classList.add("economist-vocab-toolbar");event.append(b);
    };
    for(const [type,handler] of [["renderTextSelectionPopup",selection],["renderToolbar",toolbar]]){
      Zotero.Reader.registerEventListener(type,handler,id);this.listeners.push([type,handler]);
    }
    // A single importer processes jobs from the local webpage. Never touch unrelated items.
    this.timer=Zotero.getMainWindow().setInterval(()=>this.syncSources(),10000);
    this.syncSources();
    Zotero.debug("Economist Vocab started (local service only)");
  },
  stop(){
    for(const [type,handler] of this.listeners)Zotero.Reader.unregisterEventListener(type,handler);
    this.listeners=[];if(this.timer)Zotero.getMainWindow().clearInterval(this.timer);
    this.timer=null;this.states=new WeakMap();
    for(const r of Zotero.Reader._readers||[]){try{r._iframeWindow?.document?.querySelectorAll('.economist-vocab-card,.economist-vocab-toolbar,#economist-vocab-style').forEach(n=>n.remove());}catch{}}
  },
  async syncSources(){
    if(this.syncing)return;this.syncing=true;
    try{
      const jobs=await this.request("plugin/sources");
      const pref="extensions.economist-vocab.imports";
      let known;try{known=JSON.parse(Zotero.Prefs.get(pref,true)||"{}");}catch{known={};}
      for(const source of jobs){
        const saved=known[source.id]||{};
        let attachment=(saved.key||source.attachment_key)?Zotero.Items.getByLibraryAndKey(Zotero.Libraries.userLibraryID,saved.key||source.attachment_key):null;
        if((!attachment||attachment.deleted)&&source.collection==='papers'){
          const items=await Zotero.Items.getAll(Zotero.Libraries.userLibraryID,false,true);
          for(const candidate of items){
            if(candidate.deleted||!candidate.isAttachment()||candidate.attachmentContentType!=='application/pdf')continue;
            const path=await candidate.getFilePathAsync();if(!path)continue;
            try{const match=await this.request('papers/match','POST',{source_id:source.id,pdf_path:path});if(match.matches){attachment=candidate;break;}}catch{}
          }
        }
        if(!attachment||attachment.deleted){
          let parent=saved.parent?Zotero.Items.getByLibraryAndKey(Zotero.Libraries.userLibraryID,saved.parent):null;
          if(!parent||parent.deleted){
            parent=new Zotero.Item(source.collection==='papers'?'journalArticle':'magazineArticle');parent.libraryID=Zotero.Libraries.userLibraryID;
            parent.setField("title",source.title||"The Economist · "+source.date);if(source.collection!=='papers')parent.setField("publicationTitle","The Economist");parent.setField("date",source.date||"");await parent.saveTx();
            known[source.id]={parent:parent.key};Zotero.Prefs.set(pref,JSON.stringify(known),true);
          }
          attachment=await Zotero.Attachments.importFromFile({file:source.pdf,parentItemID:parent.id});
          attachment.setField("title",source.title||"The Economist "+source.date+" · 阅读版");await attachment.saveTx();
          known[source.id]={parent:parent.key,key:attachment.key};Zotero.Prefs.set(pref,JSON.stringify(known),true);
        }
        const path=await attachment.getFilePathAsync();
        await this.request("sources/"+source.id+"/bind","POST",{attachment_key:attachment.key,pdf_path:path});
      }
      this.lastError=null;
    }catch(error){
      // Never log source text, API credentials, or HTTP request objects.
      if(this.lastError!==error.message){Zotero.debug("Economist Vocab: "+error.message);this.lastError=error.message;}
    }finally{this.syncing=false;}
  },
  onSelection(event){
    const {reader,doc,params,append}=event;
    if(reader.type!=="pdf"||!params.annotation?.text?.trim()||params.annotation.text.length>600)return;
    if(!doc.getElementById("economist-vocab-style")){
      const style=this.node(doc,"style");style.id="economist-vocab-style";
      // Zotero's default popup is 198px wide. Scope the wider layout to our own card.
      style.textContent=".selection-popup:has(.economist-vocab-card){width:360px;max-width:min(380px,calc(100vw - 32px))}";
      doc.head.append(style);
    }
    const annotation=JSON.parse(JSON.stringify(params.annotation));
    const box=this.node(doc,"div");box.className="economist-vocab-card";
    box.style.cssText="display:block;box-sizing:border-box;min-width:0;width:100%;max-height:55vh;overflow:auto;padding:14px;background:#fffefa;color:#34473d;border:1px solid #d9dfd0;border-radius:8px;text-align:left;font:13px/1.65 -apple-system,sans-serif;white-space:normal";
    box.addEventListener("pointerdown",e=>e.stopPropagation());
    const state={box,doc,reader,annotation,operationID:Services.uuid.generateUUID().toString().replace(/[{}]/g,""),expanded:false};
    this.states.set(reader,state);
    box.append(this.node(doc,"strong",annotation.text),this.node(doc,"p","正在读取原句…"));append(box);
    Zotero.getMainWindow().setTimeout(()=>{if(this.live(state))this.lookup(state);},450);
  },
  live(state){return this.states.get(state.reader)===state&&state.box.isConnected;},
  async lookup(state,candidateID){
    const {reader,annotation,doc,box}=state;
    try{
      const attachment=Zotero.Items.get(reader.itemID);
      const identity=await this.request("identify","POST",{pdf_path:await attachment.getFilePathAsync(),attachment_key:attachment.key});
      if(!this.live(state))return;
      state.attachment=attachment;
      if(!state.dictionary){try{state.dictionary=await this.request('dictionary/lookup?q='+encodeURIComponent(annotation.text));}catch{} }
      if(!this.live(state))return;
      state.selection={source_id:identity.source_id,text:annotation.text,page_index:annotation.position.pageIndex,
        rects:annotation.position.rects,next_page_rects:annotation.position.nextPageRects||[]};
      if(!state.context){
        const match=await this.request("context","POST",state.selection);
        if(!this.live(state))return;
        if(!candidateID&&match.status!=="matched"){
          box.replaceChildren(this.node(doc,"strong",annotation.text),this.node(doc,"p",match.message));
          for(const c of match.candidates){box.append(this.button(doc,c.quote,()=>{state.context=c;this.lookup(state,c.id);}));}
          box.append(this.button(doc,"打开词库",()=>this.open()));return;
        }
        state.context=match.candidates.find(c=>c.id===(candidateID||match.candidate_id));
      }
      box.replaceChildren(this.node(doc,"strong",annotation.text),this.node(doc,"p",state.context.quote),this.node(doc,"small","正在生成语境讲解…"));
      this.appendDictionary(state);
      const result=await this.request("analyze","POST",{...state.selection,candidate_id:state.context.id});
      if(!this.live(state))return;
      if(result.status!=="ready")throw Error("语境需要重新确认，请重新选择表达。");
      state.result=result;this.render(state);
    }catch(error){
      if(!this.live(state))return;
      box.replaceChildren(this.node(doc,"strong",annotation.text));
      this.appendDictionary(state);
      if(state.context)box.append(this.node(doc,"p",state.context.quote));
      box.append(this.node(doc,"p",error.message),this.button(doc,"重试讲解",()=>this.lookup(state)),this.button(doc,"设置 / 词库",()=>this.open()));
      box.append(this.link(doc,"查词典 ↗","https://dictionary.cambridge.org/search/english-chinese-simplified/direct/?q="+encodeURIComponent(annotation.text)));
    }
  },
  appendDictionary(state){
    const {doc,box}=state;if(!state.dictionary)return;
    const details=this.node(doc,'details');details.append(this.node(doc,'summary','朗文离线释义 · 展开候选'));
    for(const c of state.dictionary.candidates)details.append(this.node(doc,'p',c.headword+' · '+c.definition_en+' '+c.definition_zh));
    box.append(details,this.button(doc,'查看完整朗文词条',()=>Zotero.launchURL(this.base+'/?lookup='+encodeURIComponent(state.annotation.text))));
  },
  render(state){
    const {doc,box,result}=state,c=result.card;
    box.replaceChildren();
    const title=this.node(doc,"strong",result.text);title.style.cssText="font:600 21px Georgia,serif;color:#304e41";box.append(title);
    box.append(this.node(doc,"p",c.definition_zh));
    if(c.source_kind==='longman')for(const e of c.dictionary_evidence)box.append(this.node(doc,'small','朗文 · 当前语境义项'),this.node(doc,'p',e.definition_en+' '+e.definition_zh));
    if(c.source_kind==='ai_supplement')box.append(this.node(doc,'small','AI 补充，朗文未覆盖'));
    this.appendDictionary(state);
    if(result.cache_hit)box.append(this.node(doc,"small","已复用本机讲解"));
    if(state.expanded){
      box.append(this.node(doc,"p",c.part_of_speech+" · "+c.definition_en));
      box.append(this.node(doc,"small","EXAMPLE · AI 自编例句"),this.node(doc,"p",c.example_en+"\n"+c.example_zh));
      box.append(this.node(doc,"small","CONTEXT · 真实原文"),this.node(doc,"p",result.context.quote));
      box.append(this.node(doc,"small",(result.source_title||result.issue_date)+" · PDF p."+(result.page_index+1)));
      box.append(this.node(doc,"p",c.mini_note));
      box.append(this.node(doc,"small","释义、例句与讲解由 AI 生成，可在词库中编辑。"));
      box.append(this.node(doc,"br"),this.link(doc,"查词典 ↗",result.dictionary_url),this.link(doc,"官网原文 ↗",result.context.article_url));
    }
    const controls=this.node(doc,"div");
    controls.style.cssText="display:flex;flex-wrap:wrap;align-items:center";
    let target=null;
    if(result.duplicates.length&&!state.saved){
      const label=this.node(doc,"label","已经收过这个表达：");
      target=this.node(doc,"select");target.style.cssText="max-width:100%;padding:5px;margin:6px 0";
      const fresh=this.node(doc,"option","另建一个新用法");fresh.value="";target.append(fresh);
      for(const e of result.duplicates){const option=this.node(doc,"option","补充到："+e.card.definition_zh.slice(0,45));option.value=e.id;target.append(option);}
      // Default follows the user's choice: supplement a known use; they can choose a new one.
      target.value=result.duplicates[0].id;
      label.append(target);box.append(label);
    }
    const save=this.button(doc,state.saved?"已加入词库 ✓":"加入词库",()=>this.collect(state,save,target?.value||null));save.disabled=!!state.saved;
    controls.append(save,this.button(doc,state.expanded?"收起":"展开",()=>{state.expanded=!state.expanded;this.render(state);}),this.button(doc,"词库",()=>this.open()));
    box.append(controls);
  },
  async collect(state,button,target){
    button.disabled=true;button.textContent="正在收藏…";
    try{
      const key=state.annotationKey||(state.annotationKey=Zotero.Utilities.generateObjectKey());
      const prepared=await this.request("collect/prepare","POST",{operation_id:state.operationID,
        analysis_id:state.result.analysis_id,attachment_key:state.attachment.key,annotation_key:key,target_entry_id:target});
      if(prepared.status!=="saved"){
        const annotation={...state.annotation,key:prepared.data.annotation_key,type:"highlight",color:"#a6c785",
          pageLabel:state.annotation.pageLabel||String(state.result.page_index+1),sortIndex:state.annotation.sortIndex,
          comment:state.result.card.definition_zh+"\n\n"+state.result.card.mini_note+"\n\nAI 生成 · Economist Vocab",tags:[]};
        await Zotero.Annotations.saveFromJSON(state.attachment,annotation);
        await this.request("collect/"+prepared.operation_id+"/complete","POST",{});
      }
      state.saved=true;if(this.live(state))this.render(state);
    }catch(error){
      button.disabled=false;button.textContent="重试收藏";
      const p=this.node(state.doc,"p",error.message);p.style.color="#a9503d";state.box.append(p);
    }
  }
};
