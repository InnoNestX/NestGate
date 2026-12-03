// Workspace UI served on the chat host after sign-in. All visible text is English.
import { BASE_CSS, shell, escapeHtml } from "./pages.ts";

const CSS = BASE_CSS + String.raw`
[hidden]{display:none!important}
html,body{height:100%}body{overflow:hidden}
.app{display:grid;grid-template-columns:272px 1fr;height:100vh;height:100dvh}
aside.side{display:flex;flex-direction:column;background:var(--bg2);border-right:1px solid var(--line);padding:16px;gap:14px;min-width:0}
.side .brand{padding:4px 6px}
.side h4{margin:10px 6px 0;font-size:11px;text-transform:uppercase;letter-spacing:.09em;color:var(--muted)}
.navi{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:10px;font-size:14px;font-weight:600;color:var(--muted)}
.navi.on{background:color-mix(in srgb,var(--accent) 14%,transparent);color:var(--fg)}
.navi .dot{width:8px;height:8px;border-radius:50%;background:var(--accent)}
select.f{width:100%;padding:9px 10px;border-radius:10px;border:1px solid var(--line);background:var(--bg);color:var(--fg);font:inherit;font-size:14px}
.side .grow{flex:1}
.me{display:flex;align-items:center;gap:10px;padding:10px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
.av{width:32px;height:32px;border-radius:50%;display:grid;place-items:center;background:linear-gradient(135deg,var(--accent),var(--accent2));color:#fff;font-weight:700;font-size:13px}
.me .nm{flex:1;min-width:0;font-size:13.5px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.me a{font-size:12.5px;color:var(--muted)}.me a:hover{color:var(--fg)}
.sbtn{padding:9px 12px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--fg);font:inherit;font-size:14px;font-weight:600;cursor:pointer}
.sbtn:hover{box-shadow:var(--shadow)}
main.pane{display:flex;flex-direction:column;min-width:0;min-height:0}
.topbar{display:flex;align-items:center;gap:12px;height:60px;padding:0 20px;border-bottom:1px solid var(--line);background:var(--bg)}
.topbar h2{margin:0;font-size:16px}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;color:var(--muted);border:1px solid var(--line);border-radius:999px;padding:3px 10px;background:var(--card)}
.pill i{width:7px;height:7px;border-radius:50%;background:var(--muted);display:block}.pill.ok i{background:var(--ok)}.pill.bad i{background:var(--bad)}
#menu{display:none}
#msgs{flex:1;overflow:auto;padding:24px 20px}
.row{max-width:820px;margin:0 auto 18px;display:flex;gap:12px}
.row .who{flex:none;width:30px;height:30px;border-radius:50%;display:grid;place-items:center;font-size:12px;font-weight:700;background:var(--card);border:1px solid var(--line);color:var(--muted)}
.row.user .who{background:linear-gradient(135deg,var(--accent),var(--accent2));color:#fff;border:0}
.row .bub{min-width:0;flex:1;padding-top:4px;word-break:break-word;font-size:15px}
.row .bub .txt{white-space:pre-wrap}
.row .bub pre{background:var(--bg2);border:1px solid var(--line);border-radius:10px;padding:12px;overflow:auto;font-size:13px;margin:10px 0}
.row .bub code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.92em;background:color-mix(in srgb,var(--accent) 10%,transparent);padding:1px 5px;border-radius:5px}
.row .bub pre code{background:none;padding:0}
.row.error .bub{color:var(--bad);background:var(--badbg);border:1px solid var(--badline);border-radius:10px;padding:10px 12px}
.empty{max-width:640px;margin:9vh auto 0;text-align:center}
.empty h1{font-size:28px;letter-spacing:-.02em;margin:0 0 8px}.empty p{color:var(--muted);margin:0 0 24px}
.sugg{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.sugg button{text-align:left;padding:14px;border-radius:12px;border:1px solid var(--line);background:var(--card);color:var(--fg);font:inherit;font-size:13.5px;cursor:pointer}
.sugg button:hover{border-color:var(--accent)}
.sugg b{display:block;margin-bottom:4px;font-size:14px}
.composer{padding:14px 20px 18px;border-top:1px solid var(--line);background:var(--bg)}
.box{max-width:820px;margin:0 auto;display:flex;gap:10px;align-items:flex-end;border:1px solid var(--line);border-radius:14px;background:var(--card);padding:8px 8px 8px 14px}
.box:focus-within{border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 22%,transparent)}
textarea{flex:1;border:0;outline:0;resize:none;background:transparent;color:var(--fg);font:inherit;font-size:15px;max-height:200px;min-height:26px;padding:6px 0}
.box .btn{margin:0;width:auto;padding:9px 16px}
.hint{max-width:820px;margin:8px auto 0;text-align:center;color:var(--muted);font-size:12px}
.side .navi{cursor:pointer;border:0;background:none;width:100%;text-align:left;font:inherit;font-size:14px;font-weight:600}
.tb{margin-left:auto;display:flex;gap:8px}
.ibtn{display:inline-flex;align-items:center;justify-content:center;width:38px;height:38px;border-radius:10px;border:1px solid var(--line);background:var(--card);color:var(--muted);cursor:pointer;font-size:17px}
.ibtn:hover{color:var(--fg);box-shadow:var(--shadow)}
.chips{max-width:820px;margin:0 auto 8px;display:flex;flex-wrap:wrap;gap:8px}
.chip{display:flex;align-items:center;gap:8px;max-width:260px;padding:6px 8px;border:1px solid var(--line);border-radius:10px;background:var(--card);font-size:12.5px}
.chip .th{width:34px;height:34px;border-radius:7px;flex:none;background:var(--bg2);display:grid;place-items:center;font-size:10px;font-weight:700;color:var(--muted);overflow:hidden}
.chip .th img{width:100%;height:100%;object-fit:cover}
.chip .meta{min-width:0;flex:1}.chip .nm{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.chip .sz{color:var(--muted)}
.chip .sz.err{color:var(--bad)}
.chip button{border:0;background:none;color:var(--muted);cursor:pointer;font-size:16px;padding:2px 4px}.chip button:hover{color:var(--bad)}
.notice{max-width:820px;margin:0 auto 8px;padding:8px 12px;border-radius:10px;font-size:13px;background:var(--badbg);border:1px solid var(--badline);color:var(--bad)}
.atts{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}
.att{display:flex;align-items:center;gap:10px;width:300px;max-width:100%;padding:8px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
.att .th{width:48px;height:48px;border-radius:8px;flex:none;background:var(--bg2);display:grid;place-items:center;font-size:11px;font-weight:700;color:var(--muted);overflow:hidden;cursor:pointer}
.att .th img{width:100%;height:100%;object-fit:cover}
.att .meta{min-width:0;flex:1;font-size:12.5px}.att .nm{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--fg)}.att .sz{color:var(--muted)}
.att .acts{display:flex;gap:4px}
.mini{border:1px solid var(--line);background:var(--bg);color:var(--fg);border-radius:8px;padding:4px 8px;font:inherit;font-size:12px;cursor:pointer}
.mini:hover{border-color:var(--accent)}
.codewrap{border:1px solid var(--line);border-radius:10px;margin:10px 0;overflow:hidden;background:var(--bg2)}
.codebar{display:flex;align-items:center;gap:6px;padding:6px 8px 6px 12px;border-bottom:1px solid var(--line);font-size:12px;color:var(--muted)}
.codebar .lang{margin-right:auto;font-family:ui-monospace,Menlo,monospace}
.row .bub .codewrap pre{margin:0;border:0;border-radius:0}
.tblwrap{margin:10px 0;overflow:auto}
.tblwrap table{border-collapse:collapse;font-size:13.5px;min-width:50%}
.tblwrap th,.tblwrap td{border:1px solid var(--line);padding:6px 10px;text-align:left}
.tblwrap th{background:var(--bg2)}
.tblbar{margin-top:6px}
.drop{position:fixed;inset:0;z-index:50;display:none;place-items:center;background:color-mix(in srgb,var(--accent) 18%,transparent);backdrop-filter:blur(2px)}
.drop.on{display:grid}.drop div{padding:28px 40px;border:2px dashed var(--accent);border-radius:18px;background:var(--card);font-weight:700}
.modal{position:fixed;inset:0;z-index:60;display:none;place-items:center;background:rgba(2,6,23,.6);padding:24px}
.modal.on{display:grid}
.mbox{width:min(920px,100%);max-height:88vh;display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:hidden;box-shadow:var(--shadow)}
.mhead{display:flex;align-items:center;gap:8px;padding:12px 14px;border-bottom:1px solid var(--line)}
.mhead b{margin-right:auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mbody{overflow:auto;padding:14px}
.mbody img{max-width:100%;max-height:72vh;display:block;margin:0 auto;border-radius:8px}
.mbody pre{white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,Menlo,monospace;font-size:13px;margin:0}
.panel-files{position:fixed;top:0;right:0;bottom:0;width:min(440px,100%);z-index:40;background:var(--bg2);border-left:1px solid var(--line);box-shadow:var(--shadow);transform:translateX(100%);transition:transform .2s;display:flex;flex-direction:column}
.panel-files.on{transform:none}
.pf-head{display:flex;align-items:center;gap:8px;padding:14px 16px;border-bottom:1px solid var(--line)}
.pf-head b{margin-right:auto;font-size:16px}
.pf-usage{padding:10px 16px;font-size:12.5px;color:var(--muted);border-bottom:1px solid var(--line)}
.pf-bar{height:6px;border-radius:6px;background:var(--line);margin-top:6px;overflow:hidden}.pf-bar i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),var(--accent2))}
.pf-list{flex:1;overflow:auto;padding:10px 12px}
.pf-item{display:flex;align-items:center;gap:6px;padding:10px;border:1px solid var(--line);border-radius:12px;background:var(--card);margin-bottom:8px}
.pf-item .meta{min-width:0;flex:1;font-size:12.5px}.pf-item .nm{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.pf-item .sz{color:var(--muted)}
.pf-empty{color:var(--muted);text-align:center;padding:30px 10px;font-size:14px}
@media (max-width:820px){.app{grid-template-columns:1fr}aside.side{position:fixed;inset:0 auto 0 0;width:272px;z-index:30;transform:translateX(-100%);transition:transform .2s}aside.side.open{transform:none;box-shadow:var(--shadow)}#menu{display:inline-flex}.sugg{grid-template-columns:1fr}}
`;

const BODY = String.raw`
<div class="app">
<aside class="side" id="side" aria-label="侧边栏">
  <a class="brand" href="/" aria-label="%%BRAND%% 工作区">%%LOGO%%<span>%%BRAND%%</span></a>
  <button class="sbtn" id="clear" type="button">+ 新会话</button>
  <h4>工作区</h4>
  <div class="navi on"><span class="dot"></span>助手</div>
  <button class="navi" id="openFiles" type="button"><span class="dot"></span>文件</button>
  <h4>引擎</h4>
  <select class="f" id="engine" aria-label="选择引擎"><option value="">加载中...</option></select>
  <div class="grow"></div>
  <div class="me"><div class="av">%%INITIAL%%</div><div class="nm" title="%%USER%%">%%USER%%</div><a href="/logout">退出登录</a></div>
</aside>
<main class="pane" id="pane">
  <div class="topbar">
    <button class="sbtn" id="menu" type="button" aria-label="打开菜单">菜单</button>
    <h2>助手</h2><span class="pill" id="status"><i></i><span id="stxt">连接中</span></span>
    <div class="tb">
      <button class="mini" id="exportMd" type="button" title="将本次对话导出为 Markdown 文件">导出</button>
      <button class="mini" id="filesBtn" type="button">文件</button>
    </div>
  </div>
  <div id="msgs" aria-live="polite"></div>
  <div class="composer">
    <div id="notice" class="notice" hidden></div>
    <div class="chips" id="chips"></div>
    <div class="box">
      <button class="ibtn" id="attach" type="button" title="添加附件" aria-label="添加附件">&#128206;</button>
      <input type="file" id="fileIn" multiple hidden>
      <textarea id="in" rows="1" placeholder="输入消息，或将文件拖放到此处。按回车发送，Shift 加回车换行。" aria-label="消息"></textarea>
      <button class="btn primary" id="send" type="button">发送</button>
      <button class="btn" id="stop" type="button" hidden>停止</button>
    </div>
    <div class="hint">每条消息最多 8 个文件，单个文件不超过 20 MB，合计不超过 25 MB。回答可能不准确，请核实重要信息。</div>
  </div>
</main>
</div>
<div class="drop" id="drop"><div>松开鼠标即可添加附件</div></div>
<div class="modal" id="modal" role="dialog" aria-modal="true" aria-label="预览"><div class="mbox"><div class="mhead"><b id="mTitle">预览</b><button class="mini" id="mDl" type="button">下载</button><button class="mini" id="mClose" type="button">关闭</button></div><div class="mbody" id="mBody"></div></div></div>
<section class="panel-files" id="pfiles" aria-label="文件">
  <div class="pf-head"><b>文件</b><button class="mini" id="pfUpload" type="button">上传</button><button class="mini" id="pfClose" type="button">关闭</button></div>
  <div class="pf-usage" id="pfUsage">加载中...</div>
  <div class="pf-list" id="pfList"></div>
</section>
<script nonce="%%NONCE%%">
const $=id=>document.getElementById(id);
const LIM={files:8,file:20*1024*1024,total:25*1024*1024,textChars:150000};
const IMG_EXT=/\.(png|jpe?g|gif|webp)$/i;
const TEXT_EXT=/\.(txt|md|markdown|csv|tsv|json|log|xml|ya?ml|ini|toml|cfg|conf|env|sql|html?|css|js|mjs|cjs|ts|tsx|jsx|py|rb|go|rs|java|kt|c|h|cc|cpp|hpp|cs|php|sh|bash|zsh|ps1|swift|scala|r|lua|pl|dart|vue|svelte|gradle|properties|tex|bat)$/i;
let history=[],transcript=[],ctrl=null,busy=false,pending=[];

function fmtSize(n){if(n<1024)return n+' B';if(n<1048576)return (n/1024).toFixed(1)+' KB';return (n/1048576).toFixed(1)+' MB'}
function extOf(name){const m=/\.([A-Za-z0-9]+)$/.exec(name||'');return m?m[1].toLowerCase():''}
function kindOf(name,type){
  if(IMG_EXT.test(name)||/^image\/(png|jpeg|gif|webp)$/.test(type))return 'image';
  if(/\.pdf$/i.test(name)||type==='application/pdf')return 'pdf';
  if(/\.docx$/i.test(name))return 'docx';
  if(/\.(xlsx|xlsm|xls|ods)$/i.test(name))return 'sheet';
  if(TEXT_EXT.test(name)||/^text\//.test(type)||type==='application/json')return 'text';
  return 'binary';
}
function zh(m,st){return (m&&/[\u4e00-\u9fff]/.test(m))?m:('服务返回了错误'+(st?'（状态码 '+st+'）':'')+'，请稍后再试。')}
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e}
function notice(msg){const n=$('notice');if(!msg){n.hidden=true;return}n.textContent=msg;n.hidden=false;clearTimeout(notice.t);notice.t=setTimeout(()=>{n.hidden=true},7000)}
function saveBlob(blob,name){const u=URL.createObjectURL(blob);const a=el('a');a.href=u;a.download=name||'download';document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(u),4000)}
function fileUrl(id,inline){return '/api/files/'+encodeURIComponent(id)+(inline?'?inline=1':'')}
async function downloadServer(id,name){
  const r=await fetch(fileUrl(id),{credentials:'same-origin'});
  if(r.status===401){await authFail(r);return}
  if(!r.ok){notice('下载失败：文件已不存在。');return}
  saveBlob(await r.blob(),name);
}
async function authFail(r){let c='';try{c=((await r.json()).error||{}).code||''}catch(e){}location.href=c==='signed_out'?'/logout?reason=signed_out':'/logout'}

// ---------- library loading (bundled, same origin) ----------
const libs={};
function loadScript(src){return new Promise((res,rej)=>{const s=el('script');s.src=src;s.onload=res;s.onerror=()=>rej(new Error('加载组件失败：'+src));document.head.appendChild(s)})}
async function pdfLib(){if(!libs.pdf){libs.pdf=import('/_static/pdf.min.mjs').then(m=>{m.GlobalWorkerOptions.workerSrc='/_static/pdf.worker.min.mjs';return m})}return libs.pdf}
async function mammothLib(){if(!libs.mammoth)libs.mammoth=loadScript('/_static/mammoth.browser.min.js').then(()=>window.mammoth);return libs.mammoth}
async function xlsxLib(){if(!libs.xlsx)libs.xlsx=loadScript('/_static/xlsx.full.min.js').then(()=>window.XLSX);return libs.xlsx}

// ---------- extraction (in the browser, for sending to the engine) ----------
function capText(t){return t.length>LIM.textChars?t.slice(0,LIM.textChars)+'\n[……内容过长，已截断……]':t}
function readDataUrl(blob){return new Promise((res,rej)=>{const fr=new FileReader();fr.onload=()=>res(fr.result);fr.onerror=()=>rej(fr.error);fr.readAsDataURL(blob)})}
async function extract(att){
  const b=att.blob;
  try{
    if(att.kind==='image'){att.dataUrl=await readDataUrl(b);return}
    if(att.kind==='text'){att.text=capText(await b.text());return}
    if(att.kind==='pdf'){
      const pdfjs=await pdfLib();
      const doc=await pdfjs.getDocument({data:new Uint8Array(await b.arrayBuffer()),isEvalSupported:false}).promise;
      let out=[];for(let i=1;i<=doc.numPages;i++){const pg=await doc.getPage(i);const tc=await pg.getTextContent();out.push(tc.items.map(x=>x.str+(x.hasEOL?'\n':'')).join(''));if(out.join('').length>LIM.textChars)break}
      const t=out.join('\n\n').trim();if(t){att.text=capText(t);att.pages=doc.numPages}else att.note='无法提取文本';return}
    if(att.kind==='docx'){const m=await mammothLib();const r=await m.extractRawText({arrayBuffer:await b.arrayBuffer()});const t=(r.value||'').trim();if(t)att.text=capText(t);else att.note='无法提取文本';return}
    if(att.kind==='sheet'){const X=await xlsxLib();const wb=X.read(new Uint8Array(await b.arrayBuffer()),{type:'array'});const parts=wb.SheetNames.map(n=>'# Sheet: '+n+'\n'+X.utils.sheet_to_csv(wb.Sheets[n]));const t=parts.join('\n\n').trim();if(t)att.text=capText(t);else att.note='无法提取文本';return}
    att.note='无法提取文本';
  }catch(e){att.note='无法提取文本'}
}

// ---------- pending attachments ----------
function totalPending(){return pending.reduce((a,x)=>a+x.size,0)}
function renderChips(){
  const c=$('chips');c.textContent='';
  pending.forEach(att=>{
    const ch=el('div','chip');const th=el('div','th');
    if(att.kind==='image'&&att.blob){const im=el('img');im.alt='';im.src=att.localUrl||(att.localUrl=URL.createObjectURL(att.blob));th.appendChild(im)}else th.textContent=(extOf(att.name)||'文件').slice(0,4).toUpperCase();
    const meta=el('div','meta');meta.appendChild(el('div','nm',att.name));
    const st=att.status==='uploading'?'上传中...':att.status==='error'?(att.error||'上传失败'):(fmtSize(att.size)+(att.note?' - '+att.note:''));
    const sz=el('div','sz'+(att.status==='error'?' err':''),st);meta.appendChild(sz);
    const rm=el('button',null,'\u00d7');rm.type='button';rm.title='移除附件';rm.setAttribute('aria-label','移除 '+att.name);rm.onclick=()=>{pending=pending.filter(x=>x!==att);renderChips()};
    ch.appendChild(th);ch.appendChild(meta);ch.appendChild(rm);c.appendChild(ch);
  });
  $('send').disabled=pending.some(x=>x.status==='uploading');
}
async function uploadToServer(att){
  const fd=new FormData();fd.append('file',att.blob,att.name);
  const r=await fetch('/api/files',{method:'POST',body:fd,credentials:'same-origin'});
  if(r.status===401){await authFail(r);throw new Error('已退出登录')}
  let j={};try{j=await r.json()}catch(e){}
  if(!r.ok)throw new Error(zh(j.error&&j.error.message,r.status));
  return j;
}
async function addFiles(list,existing){
  const files=Array.from(list||[]);if(!files.length)return;
  for(const f of files){
    if(pending.length>=LIM.files){notice('每条消息最多添加 8 个文件。');break}
    if(f.size>LIM.file){notice('「'+f.name+'」超过 20 MB，未添加。');continue}
    if(totalPending()+f.size>LIM.total){notice('每条消息的附件合计不能超过 25 MB。');continue}
    if(f.size===0){notice('「'+f.name+'」是空文件，未添加。');continue}
    const att={name:f.name||'pasted-image.png',size:f.size,type:f.type||'',blob:f,status:'uploading'};
    att.kind=kindOf(att.name,att.type);pending.push(att);renderChips();
    const work=[extract(att)];
    if(existing&&existing.id){att.id=existing.id}else{work.push(uploadToServer(att).then(j=>{att.id=j.id},e=>{att.status='error';att.error=e.message}))}
    Promise.all(work).then(()=>{if(att.status!=='error')att.status='ready';renderChips();if(!$('pfiles').classList.contains('on'))return;loadFiles()});
  }
}

// ---------- rendering ----------
const SUGG=[["总结要点","请总结以下内容的要点：\n\n"],["撰写周报","请帮我为团队撰写一份简短的每周进展汇报，主题是："],["分析文件","添加 CSV、PDF 或文档，然后针对文件内容提问。"]];
function showEmpty(){
  const m=$('msgs');m.textContent='';
  const e=el('div','empty');e.appendChild(el('h1',null,'今天有什么可以帮你？'));
  e.appendChild(el('p',null,'在下方输入内容、添加文件，或从下面选择一个开头。'));
  const g=el('div','sugg');
  SUGG.forEach(s=>{const b=el('button');b.type='button';b.appendChild(el('b',null,s[0]));b.appendChild(el('span',null,s[1].trim().slice(0,30)+(s[1].length>30?'…':'')));b.onclick=()=>{if(s[0]==='分析文件'){$('fileIn').click();return}$('in').value=s[1];$('in').focus()};g.appendChild(b)});
  e.appendChild(g);m.appendChild(e);
}
function inline(parent,s){
  const re=/(\x60[^\x60\n]+\x60|\*\*[^*\n]+\*\*)/g;let last=0,m;
  while((m=re.exec(s))){
    if(m.index>last)parent.appendChild(document.createTextNode(s.slice(last,m.index)));
    const t=m[0];const e=el(t[0]==='*'?'strong':'code',null,t[0]==='*'?t.slice(2,-2):t.slice(1,-1));parent.appendChild(e);last=re.lastIndex;
  }
  if(last<s.length)parent.appendChild(document.createTextNode(s.slice(last)));
}
const LANG_EXT={python:'py',py:'py',javascript:'js',js:'js',typescript:'ts',ts:'ts',json:'json',csv:'csv',html:'html',css:'css',bash:'sh',sh:'sh',shell:'sh',sql:'sql',yaml:'yaml',yml:'yaml',markdown:'md',md:'md',java:'java',go:'go',rust:'rs',c:'c',cpp:'cpp',xml:'xml',text:'txt',txt:'txt'};
function csvCell(v){v=String(v);return /[",\n]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v}
function splitRow(line){let l=line.trim();if(l.startsWith('|'))l=l.slice(1);if(l.endsWith('|'))l=l.slice(0,-1);return l.split('|').map(c=>c.trim())}
function codeBlock(parent,lang,code){
  const w=el('div','codewrap');const bar=el('div','codebar');bar.appendChild(el('span','lang',lang||'代码'));
  const cp=el('button','mini','复制');cp.type='button';cp.onclick=async()=>{try{await navigator.clipboard.writeText(code);cp.textContent='已复制'}catch(e){cp.textContent='复制失败'}setTimeout(()=>cp.textContent='复制',1500)};
  const ext=LANG_EXT[(lang||'').toLowerCase()]||'txt';
  const dl=el('button','mini',ext==='csv'?'下载为 CSV':'下载');dl.type='button';dl.onclick=()=>saveBlob(new Blob([code],{type:ext==='csv'?'text/csv':'text/plain'}),'snippet.'+ext);
  bar.appendChild(cp);bar.appendChild(dl);
  const pre=el('pre');pre.appendChild(el('code',null,code));w.appendChild(bar);w.appendChild(pre);parent.appendChild(w);
}
function tableBlock(parent,lines){
  const head=splitRow(lines[0]);const rows=lines.slice(2).map(splitRow);
  const w=el('div','tblwrap');const t=el('table');const thead=el('thead');const tr=el('tr');head.forEach(h=>{const th=el('th');inline(th,h);tr.appendChild(th)});thead.appendChild(tr);t.appendChild(thead);
  const tb=el('tbody');rows.forEach(r=>{const tr=el('tr');head.forEach((_,i)=>{const td=el('td');inline(td,r[i]||'');tr.appendChild(td)});tb.appendChild(tr)});t.appendChild(tb);w.appendChild(t);
  const bar=el('div','tblbar');const b=el('button','mini','下载为 CSV');b.type='button';
  b.onclick=()=>{const csv=[head].concat(rows).map(r=>head.map((_,i)=>csvCell((r[i]||'').replace(/\*\*/g,''))).join(',')).join('\n');saveBlob(new Blob([csv],{type:'text/csv'}),'table.csv')};
  bar.appendChild(b);w.appendChild(bar);parent.appendChild(w);
}
function textBlock(parent,text){
  const lines=text.split('\n');let buf=[];
  const flush=()=>{if(buf.length){const t=buf.join('\n').replace(/^\n+|\n+$/g,'');if(t){const d=el('div','txt');inline(d,t);parent.appendChild(d)}buf=[]}};
  for(let i=0;i<lines.length;i++){
    const l=lines[i].trim();
    if(l.startsWith('|')&&i+1<lines.length&&/^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?$/.test(lines[i+1].trim())){
      flush();const tl=[lines[i],lines[i+1]];i+=2;while(i<lines.length&&lines[i].trim().startsWith('|')){tl.push(lines[i]);i++}i--;tableBlock(parent,tl);continue;
    }
    buf.push(lines[i]);
  }
  flush();
}
function render(e,text){
  e.textContent='';const fence=String.fromCharCode(96,96,96);
  text.split(fence).forEach((p,i)=>{
    if(i%2===1){const nl=p.indexOf('\n');const lang=(nl>=0&&nl<24)?p.slice(0,nl).trim():'';const code=(nl>=0&&nl<24)?p.slice(nl+1):p;codeBlock(e,lang,code.replace(/\n$/,''))}
    else if(p)textBlock(e,p);
  });
}
function attCard(a){
  const c=el('div','att');const th=el('div','th');th.title='预览';
  if(a.kind==='image'){const im=el('img');im.alt=a.name;im.src=a.id?fileUrl(a.id,true):(a.localUrl||'');th.appendChild(im)}else th.textContent=(extOf(a.name)||'FILE').slice(0,4).toUpperCase();
  th.onclick=()=>preview(a);
  const meta=el('div','meta');meta.appendChild(el('div','nm',a.name));meta.appendChild(el('div','sz',fmtSize(a.size)+(a.note?' - '+a.note:'')));
  const acts=el('div','acts');const pv=el('button','mini','查看');pv.type='button';pv.onclick=()=>preview(a);
  const dl=el('button','mini','下载');dl.type='button';dl.onclick=()=>a.id?downloadServer(a.id,a.name):saveBlob(a.blob,a.name);
  acts.appendChild(pv);acts.appendChild(dl);c.appendChild(th);c.appendChild(meta);c.appendChild(acts);return c;
}
let modalAtt=null;
async function preview(a){
  modalAtt=a;$('mTitle').textContent=a.name;const b=$('mBody');b.textContent='';$('modal').classList.add('on');
  if(a.kind==='image'){const im=el('img');im.alt=a.name;im.src=a.id?fileUrl(a.id,true):a.localUrl;b.appendChild(im);return}
  let text=a.text;
  if(text==null&&a.kind==='text'&&a.id){try{const r=await fetch(fileUrl(a.id,true),{credentials:'same-origin'});if(r.ok)text=capText(await r.text())}catch(e){}}
  if(text){const label=a.kind==='pdf'?'文字摘要'+(a.pages?'（共 '+a.pages+' 页）':''):a.kind==='text'?'':'提取的文本';
    if(label)b.appendChild(el('p','sz',label));
    b.appendChild(el('pre',null,a.kind==='text'?text:text.slice(0,6000)+(text.length>6000?'\n[...]':'')));return}
  b.appendChild(el('p',null,'此文件暂不支持预览，请下载后查看。'));
}
$('mClose').onclick=()=>$('modal').classList.remove('on');
$('modal').onclick=e=>{if(e.target===$('modal'))$('modal').classList.remove('on')};
$('mDl').onclick=()=>{if(modalAtt)(modalAtt.id?downloadServer(modalAtt.id,modalAtt.name):saveBlob(modalAtt.blob,modalAtt.name))};
document.addEventListener('keydown',e=>{if(e.key==='Escape'){$('modal').classList.remove('on');$('pfiles').classList.remove('on')}});

function add(role,text,atts){
  if($('msgs').querySelector('.empty'))$('msgs').textContent='';
  const r=el('div','row '+role);const w=el('div','who',role==='user'?'你':(role==='error'?'!':'助'));const b=el('div','bub');
  if(role==='assistant')render(b,text);else if(text){b.appendChild(el('div','txt',text))}
  if(atts&&atts.length){const box=el('div','atts');atts.forEach(a=>box.appendChild(attCard(a)));b.appendChild(box)}
  r.appendChild(w);r.appendChild(b);$('msgs').appendChild(r);$('msgs').scrollTop=1e9;return b;
}
function setStatus(kind,text){const s=$('status');s.className='pill '+kind;$('stxt').textContent=text}
async function loadEngines(){
  try{
    const r=await fetch('/v1/models',{credentials:'same-origin'});
    if(r.status===401){await authFail(r);return}
    if(!r.ok){let j={};try{j=await r.json()}catch(e){}throw new Error(zh(j.error&&j.error.message,r.status))}
    const j=await r.json();const s=$('engine');s.textContent='';
    (j.data||[]).filter(x=>!/embed/i.test(x.id)).forEach(x=>{const o=el('option',null,x.id);o.value=x.id;s.appendChild(o)});
    if(!s.options.length){const o=el('option',null,'没有可用的引擎');o.value='';s.appendChild(o);setStatus('bad','无可用引擎')}else setStatus('ok','已连接');
  }catch(e){const s=$('engine');s.textContent='';const o=el('option',null,'不可用');o.value='';s.appendChild(o);setStatus('bad','离线');add('error','无法连接到服务：'+e.message)}
}
function buildContent(text,atts){
  let body=text;
  atts.forEach(a=>{
    if(a.kind==='image')return;
    const fence=String.fromCharCode(96,96,96);
    if(a.text){const lang=a.kind==='text'?(extOf(a.name)||'text'):(a.kind==='sheet'?'csv':'text');body+='\n\n文件：'+a.name+'\n'+fence+lang+'\n'+a.text+'\n'+fence}
    else body+='\n\n[附件：'+a.name+'（'+fmtSize(a.size)+'）——无法提取文本]';
  });
  const imgs=atts.filter(a=>a.kind==='image'&&a.dataUrl);
  if(!imgs.length)return body;
  const parts=[{type:'text',text:body||'请查看附带的图片。'}];
  imgs.forEach(a=>parts.push({type:'image_url',image_url:{url:a.dataUrl}}));
  return parts;
}
async function send(){
  if(busy)return;
  if(pending.some(x=>x.status==='uploading')){notice('请等待所有附件上传完成。');return}
  const text=$('in').value.trim();const atts=pending.filter(x=>x.status==='ready');
  if(!text&&!atts.length)return;
  const engine=$('engine').value;if(!engine){add('error','当前没有可用的引擎，请稍后再试。');return}
  $('in').value='';$('in').style.height='auto';pending=[];renderChips();notice('');
  const content=buildContent(text,atts);const hasImg=Array.isArray(content);
  history.push({role:'user',content});transcript.push({role:'user',text,atts:atts.map(a=>({name:a.name,size:a.size,id:a.id,kind:a.kind,text:a.text}))});
  add('user',text,atts);
  const out=add('assistant','');let acc='';busy=true;$('send').hidden=true;$('stop').hidden=false;ctrl=new AbortController();
  try{
    const r=await fetch('/v1/chat/completions',{method:'POST',credentials:'same-origin',signal:ctrl.signal,headers:{'content-type':'application/json'},body:JSON.stringify({model:engine,messages:history,stream:true})});
    if(r.status===401){await authFail(r);return}
    if(!r.ok){let msg=zh('',r.status);try{const j=await r.json();msg=zh(j.error&&j.error.message,r.status)}catch(e){}
      if(hasImg&&r.status!==413&&r.status!==502)throw new Error('所选引擎无法处理图片。请移除图片，或改用支持图片的引擎。');
      throw new Error(msg)}
    const rd=r.body.getReader(),dec=new TextDecoder();let buf='';
    for(;;){
      const x=await rd.read();if(x.done)break;buf+=dec.decode(x.value,{stream:true});
      let i;while((i=buf.indexOf('\n'))>=0){
        const line=buf.slice(0,i).trim();buf=buf.slice(i+1);
        if(line.indexOf('data:')!==0)continue;const d=line.slice(5).trim();if(d==='[DONE]')continue;
        try{const j=JSON.parse(d);if(j.error)throw new Error(hasImg?'所选引擎无法处理图片。请移除图片，或改用支持图片的引擎。':zh(j.error.message,0));
          const c=j.choices&&j.choices[0]&&j.choices[0].delta&&j.choices[0].delta.content;if(c){acc+=c;render(out,acc);$('msgs').scrollTop=1e9}}catch(e){if(e instanceof SyntaxError)continue;throw e}
      }
    }
    if(acc){history.push({role:'assistant',content:acc});transcript.push({role:'assistant',text:acc})}else out.parentElement.remove();
  }catch(e){
    if(e.name==='AbortError'){if(acc){history.push({role:'assistant',content:acc});transcript.push({role:'assistant',text:acc})}else out.parentElement.remove()}
    else{out.parentElement.remove();history.pop();transcript.pop();add('error','请求失败：'+e.message)}
  }finally{busy=false;ctrl=null;$('send').hidden=false;$('stop').hidden=true}
}
function exportMarkdown(){
  if(!transcript.length){notice('还没有可导出的对话。');return}
  const fence=String.fromCharCode(96,96,96);
  let md='# 对话导出\n\n_导出时间：'+new Date().toLocaleString('zh-CN')+'_\n\n';
  transcript.forEach(m=>{
    md+='## '+(m.role==='user'?'你':'助手')+'\n\n'+(m.text||'')+'\n\n';
    (m.atts||[]).forEach(a=>{md+='**附件：** '+a.name+' ('+fmtSize(a.size)+')\n\n';if(a.text&&a.kind!=='image')md+=fence+'\n'+a.text.slice(0,20000)+'\n'+fence+'\n\n'});
  });
  saveBlob(new Blob([md],{type:'text/markdown'}),'conversation-'+new Date().toISOString().slice(0,10)+'.md');
}

// ---------- Files panel ----------
async function loadFiles(){
  const list=$('pfList');
  try{
    const r=await fetch('/api/files',{credentials:'same-origin'});
    if(r.status===401){await authFail(r);return}
    const j=await r.json();
    const u=j.usage||{bytes:0,count:0},L=j.limits||{};
    const us=$('pfUsage');us.textContent='已用 '+fmtSize(u.bytes)+'，共 '+fmtSize(L.quotaBytes||0)+' · 已存 '+u.count+' 个，上限 '+(L.quotaFiles||0)+' 个 · 文件保留 '+(L.retentionDays||30)+' 天后自动删除';
    const bar=el('div','pf-bar');const fill=el('i');fill.style.width=Math.min(100,100*u.bytes/(L.quotaBytes||1))+'%';bar.appendChild(fill);us.appendChild(bar);
    list.textContent='';
    if(!j.files||!j.files.length){list.appendChild(el('div','pf-empty','还没有文件。你可以在此上传，或在发送消息时添加附件。'));return}
    j.files.forEach(f=>{
      const it=el('div','pf-item');const meta=el('div','meta');meta.appendChild(el('div','nm',f.name));
      meta.appendChild(el('div','sz',fmtSize(f.size)+' - '+new Date(f.uploaded).toLocaleString('zh-CN')));
      const a={id:f.id,name:f.name,size:f.size,type:f.type,kind:kindOf(f.name,f.type)};
      const v=el('button','mini','查看');v.type='button';v.onclick=async()=>{if(a.kind!=='image'&&a.kind!=='text'&&a.text==null){const blob=await fetchBlob(a);if(blob){a.blob=blob;await extract(a)}}preview(a)};
      const d=el('button','mini','下载');d.type='button';d.onclick=()=>downloadServer(f.id,f.name);
      const at=el('button','mini','添加到消息');at.type='button';at.onclick=async()=>{const blob=await fetchBlob(a);if(blob)addFiles([new File([blob],f.name,{type:f.type})],{id:f.id})};
      const x=el('button','mini','删除');x.type='button';x.onclick=async()=>{if(!confirm('确定删除「'+f.name+'」吗？此操作无法撤销。'))return;const r=await fetch(fileUrl(f.id),{method:'DELETE',credentials:'same-origin'});if(r.status===401){await authFail(r);return}if(!r.ok&&r.status!==404)notice('删除失败。');loadFiles()};
      it.appendChild(meta);it.appendChild(v);it.appendChild(d);it.appendChild(at);it.appendChild(x);list.appendChild(it);
    });
  }catch(e){list.textContent='';list.appendChild(el('div','pf-empty','无法加载文件列表。'))}
}
async function fetchBlob(a){const r=await fetch(fileUrl(a.id),{credentials:'same-origin'});if(r.status===401){await authFail(r);return null}if(!r.ok){notice('文件已不存在。');return null}return r.blob()}
function openFiles(){$('pfiles').classList.add('on');$('side').classList.remove('open');loadFiles()}
$('openFiles').onclick=openFiles;$('filesBtn').onclick=openFiles;$('pfClose').onclick=()=>$('pfiles').classList.remove('on');
const pfIn=el('input');pfIn.type='file';pfIn.multiple=true;pfIn.hidden=true;document.body.appendChild(pfIn);
$('pfUpload').onclick=()=>pfIn.click();
pfIn.onchange=async()=>{const fs=Array.from(pfIn.files);pfIn.value='';for(const f of fs){if(f.size>LIM.file){notice('「'+f.name+'」超过 20 MB。');continue}try{await uploadToServer({blob:f,name:f.name})}catch(e){notice(e.message)}}loadFiles()};

// ---------- wiring ----------
$('attach').onclick=()=>$('fileIn').click();
$('fileIn').onchange=()=>{addFiles($('fileIn').files);$('fileIn').value=''};
let dragN=0;
window.addEventListener('dragenter',e=>{if(e.dataTransfer&&Array.from(e.dataTransfer.types||[]).includes('Files')){dragN++;$('drop').classList.add('on')}});
window.addEventListener('dragleave',()=>{dragN=Math.max(0,dragN-1);if(!dragN)$('drop').classList.remove('on')});
window.addEventListener('dragover',e=>{e.preventDefault()});
window.addEventListener('drop',e=>{e.preventDefault();dragN=0;$('drop').classList.remove('on');if(e.dataTransfer&&e.dataTransfer.files.length)addFiles(e.dataTransfer.files)});
$('in').addEventListener('paste',e=>{const fs=Array.from((e.clipboardData&&e.clipboardData.files)||[]);if(fs.length){e.preventDefault();addFiles(fs.map((f,i)=>f.name&&f.name!=='image.png'?f:new File([f],'pasted-image-'+Date.now()+'-'+i+'.'+(f.type.split('/')[1]||'png'),{type:f.type})))}});
$('send').onclick=send;$('stop').onclick=()=>ctrl&&ctrl.abort();
$('in').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();send()}});
$('in').addEventListener('input',()=>{const t=$('in');t.style.height='auto';t.style.height=Math.min(t.scrollHeight,200)+'px'});
$('clear').onclick=()=>{if(ctrl)ctrl.abort();history=[];transcript=[];pending=[];renderChips();showEmpty();$('side').classList.remove('open')};
$('menu').onclick=()=>$('side').classList.toggle('open');
$('exportMd').onclick=exportMarkdown;
showEmpty();loadEngines();
</script>`;

const LOGO = `<svg viewBox="0 0 32 32" role="img" aria-label="标志"><rect width="32" height="32" rx="8" fill="#4f46e5"/><path d="M9 22V10M16 22V10M23 22V10M6.5 14.5h19M6.5 18.5h19" stroke="#fff" stroke-width="2" stroke-linecap="round" fill="none"/></svg>`;

export function chatPage(brand: string, user: string, nonce: string): string {
  const body = BODY
    .replaceAll("%%BRAND%%", escapeHtml(brand))
    .replaceAll("%%LOGO%%", LOGO)
    .replaceAll("%%USER%%", escapeHtml(user))
    .replaceAll("%%INITIAL%%", escapeHtml((user[0] || "U").toUpperCase()))
    .replaceAll("%%NONCE%%", nonce);
  return shell({ title: `工作区 | ${brand}`, body, nonce, css: CSS, lang: "zh-CN" });
}
