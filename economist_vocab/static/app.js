"use strict";
const token=document.querySelector('meta[name="app-token"]').content;
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let entries=[],editing=null,view="library",requestVersion=0;
async function api(path,options={}){
  const response=await fetch('/api/'+path,{...options,headers:{'Authorization':'Bearer '+token,'Content-Type':'application/json',...(options.headers||{})}});
  let data;try{data=await response.json();}catch{throw Error('本地服务返回异常，请重新启动服务。');}
  if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'输入格式有误，请检查后重试。');return data;
}
function notice(text,error=false){const n=$('#notice');n.textContent=text;n.className='notice'+(error?' error':'');n.hidden=!text;}
async function guarded(fn,button){if(button)button.disabled=true;try{await fn();}catch(e){notice(e.message||'操作失败，请重试。',true);}finally{if(button)button.disabled=false;}}
function switchView(next){view=next;for(const s of ['library','sources','settings'])$('#'+s+'-view').hidden=s!==next;document.querySelectorAll('[data-view]').forEach(b=>b.classList.toggle('active',b.dataset.view===next));$('#page-title').textContent={library:'在原文里，记住一个表达。',sources:'下一次相遇，从阅读开始。',settings:'让阅读保持顺手。'}[next];guarded(refresh);}
async function refresh(){
  const status=await api('status');
  if(status.backup_warning)notice(status.backup_warning,true);
  else if(status.key_error)notice(status.key_error,true);
  else if(!status.ai_configured)notice('先到「服务设置」保存 AI API 密钥，再到「阅读期刊」导入期刊。');
  else notice('');
  if(view==='library')await loadEntries();
  if(view==='sources')await loadIssues();
  if(view==='settings'){
    const form=$('#settings-form');form.elements.base_url.value=status.settings.base_url;form.elements.model.value=status.settings.model;
    $('#key-status').textContent=status.ai_configured?'密钥已保存在本机钥匙串，留空即可保留。':'尚未保存密钥。请填写服务商 API 密钥，不是聊天产品的登录密码。';
  }
}
function safeHttp(url){try{const u=new URL(url);return u.protocol==='https:'?u.href:'#';}catch{return '#';}}
function sourceHtml(o){return `<blockquote class="quote">${esc(o.quote)}</blockquote><div class="source-links"><span>${esc(o.issue_date)} · ${esc(o.article_title)}</span><a href="${esc(o.zotero_url)}">阅读版 p.${o.page_index+1} ↗</a><a href="${esc(o.page_url)}">仅跳到该页</a><a href="${esc(safeHttp(o.article_url))}" target="_blank" rel="noopener noreferrer">官网原文 ↗</a></div>`;}
function cardHtml(e){const c=e.card;return `<article class="entry"><div class="entry-head"><h2 class="word">${esc(e.term)}<small>${esc(c.part_of_speech)}</small></h2><div class="entry-tools"><button data-edit="${esc(e.id)}">编辑</button><button data-archive="${esc(e.id)}">${e.archived?'取消归档':'归档'}</button></div></div><span class="badge">${esc(c.category)}</span><p class="definition-en">${esc(c.definition_en)}</p><p class="definition-zh">${esc(c.definition_zh)}</p><p class="section-label">EXAMPLE <span>AI 自编例句</span></p><div class="example">${esc(c.example_en)}<br>${esc(c.example_zh)}</div><p class="section-label">CONTEXT <span>真实原文 · ${e.occurrences.length} 次相遇</span></p>${e.occurrences.map(sourceHtml).join('')}<p class="section-label">MINI NOTE</p><div class="mini-note">${esc(c.mini_note)}</div><div class="card-footer"><span>第 ${e.batch} 批 · #${e.sequence} · 释义、例句与讲解由 AI 生成，可编辑核对</span><a href="${esc(e.dictionary_url)}" target="_blank" rel="noopener noreferrer">查 Cambridge 词典 ↗</a></div></article>`;}
async function loadEntries(){
  const version=++requestVersion;
  const all=await api('entries?archived='+$('#archived').checked);
  if(version!==requestVersion)return;
  const previous=$('#batch').value;const batches=[...new Set(all.map(e=>e.batch))];
  $('#batch').innerHTML='<option value="">全部批次</option>'+batches.map(b=>`<option value="${b}">第 ${b} 批</option>`).join('');$('#batch').value=previous;
  $('#entry-count').textContent=all.length;
  const q=$('#search').value.trim().toLowerCase();
  entries=all.filter(e=>(!$('#batch').value||e.batch===Number($('#batch').value))&&(!$('#category').value||e.card.category===$('#category').value)&&(!q||JSON.stringify(e).toLowerCase().includes(q)));
  $('#entries').innerHTML=entries.length?entries.map(cardHtml).join(''):`<div class="empty"><p class="eyebrow">YOUR READING, YOUR VOCABULARY</p><h2>${all.length?'换一个表达，再找找。':'从一次认真选词开始。'}</h2><p>${all.length?'当前筛选下没有词条。':'在 Zotero 读到值得记下的表达，选中它，理解后再收藏。<br>词库会保留它最初出现的语境。'}</p>${all.length?'':'<div class="steps"><span class="step"><b>1</b>保存 AI 密钥</span><span class="step"><b>2</b>导入阅读期刊</span><span class="step"><b>3</b>Zotero 选词收藏</span></div><button class="primary" data-view="sources">导入第一期期刊</button>'}</div>`;
  const pending=await api('pending');$('#pending').hidden=!pending.length;$('#pending').textContent=pending.length?`${pending.length} 次收藏尚未完成高亮确认。在 Zotero 回到相同选区，再点「重试收藏」即可继续；已完成的词条不受影响。`:'';
}
async function loadIssues(){const issues=await api('issues');$('#issues').innerHTML=issues.length?issues.map(i=>`<article class="issue"><div><h2>The Economist · ${esc(i.date)}</h2><p>${esc(i.reason||(i.attachment_key?'已接入 Zotero · 固定来源版本':i.imported?'来源已登记 · 请保持 Zotero 打开，等待接收':'PDF 与 EPUB 校验通过，可以导入'))}</p></div><div>${i.attachment_key?`<a class="quiet" href="zotero://open-pdf/library/items/${esc(i.attachment_key)}?page=1">打开阅读 ↗</a> `:''}<button class="${i.imported?'quiet':'primary'}" data-import="${esc(i.date)}" ${i.available?'':'disabled'}>${i.attachment_key?'重新关联':i.imported?'重试接收':'导入期刊'}</button></div></article>`).join(''):'<div class="empty"><h2>还没有处理完成的期刊</h2><p>请先完成现有期刊交付，再刷新这里。</p></div>';}
document.addEventListener('click',event=>{
  const b=event.target.closest('button');if(!b)return;
  if(b.dataset.view)switchView(b.dataset.view);
  if(b.dataset.import)guarded(async()=>{const r=await api('import/'+b.dataset.import,{method:'POST'});await loadIssues();notice(r.message);},b);
  if(b.dataset.edit){editing=entries.find(e=>e.id===b.dataset.edit);const labels={part_of_speech:'词性／用法',definition_en:'英文释义',definition_zh:'中文释义',example_en:'AI 自编英文例句',example_zh:'例句中文翻译',mini_note:'迷你讲解',category:'类别'};$('#edit-fields').innerHTML=Object.entries(labels).map(([key,label])=>`<label>${label}${key==='category'?`<select name="${key}">${['常见表达','陌生词','熟词新用'].map(c=>`<option ${editing.card.category===c?'selected':''}>${c}</option>`).join('')}</select>`:`<textarea name="${key}" ${['definition_en','definition_zh','mini_note'].includes(key)?'required':''}>${esc(editing.card[key])}</textarea>`}</label>`).join('');$('#edit-dialog').showModal();}
  if(b.dataset.archive)guarded(async()=>{const e=entries.find(x=>x.id===b.dataset.archive);await api('entries/'+e.id,{method:'PATCH',body:JSON.stringify({card:e.card,archived:!e.archived})});await loadEntries();},b);
});
$('#refresh').addEventListener('click',()=>guarded(refresh,$('#refresh')));
$('#edit-cancel').addEventListener('click',()=>$('#edit-dialog').close());
$('#edit-form').addEventListener('submit',event=>{event.preventDefault();guarded(async()=>{const card=Object.fromEntries(new FormData(event.target));await api('entries/'+editing.id,{method:'PATCH',body:JSON.stringify({card,archived:editing.archived})});$('#edit-dialog').close();await loadEntries();},event.submitter);});
$('#settings-form').addEventListener('submit',event=>{event.preventDefault();guarded(async()=>{const data=Object.fromEntries(new FormData(event.target));await api('settings',{method:'PUT',body:JSON.stringify(data)});event.target.elements.api_key.value='';await refresh();notice('设置已保存。可以回到 Zotero 选词了。');},event.submitter);});
$('#backup').addEventListener('click',()=>guarded(async()=>{const result=await api('backup',{method:'POST'});notice('备份已完成：'+result.path);},$('#backup')));
let searchTimer;$('#search').addEventListener('input',()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>guarded(loadEntries),150);});
for(const selector of ['#batch','#category','#archived'])$(selector).addEventListener('change',()=>guarded(loadEntries));
document.addEventListener('visibilitychange',()=>{if(!document.hidden)guarded(refresh);});
setInterval(()=>{if(view==='sources'&&!document.hidden)guarded(loadIssues);},10000);
guarded(refresh);
