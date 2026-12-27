if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("__APP__/mobile-sw.js",{scope:"__APP__/mobile"})
    .catch(error=>console.warn("PWA",error));
  const install=document.getElementById("install");
  window.addEventListener("beforeinstallprompt",event=>{
    event.preventDefault();
    install.textContent=document.documentElement.lang.startsWith("it")?"Installa Mail Archiver":"Install Mail Archiver";
    install.hidden=false;
    install.onclick=()=>{
      install.hidden=true;
      event.prompt();
    };
  });
  window.addEventListener("appinstalled",()=>{install.hidden=true;});
}
const $=q=>document.querySelector(q), list=$("#items"), reader=$("#read");
let page=1,seq=0,pushed=false;
// Carica il corpo nell'iframe senza aggiungere passi alla cronologia: così il tasto indietro del telefono
// chiude l'email invece di navigare dentro l'iframe.
function frameGo(frame,url){try{frame.contentWindow.location.replace(url)}catch(e){frame.src=url}}
// Torna all'elenco: indietro nella cronologia se l'email è stata aperta da qui, altrimenti toglie #mail-N.
function closeReader(){
  if(pushed){pushed=false;history.back();return}
  history.replaceState(history.state,"",location.pathname+location.search);read();
}
async function api(url,body){
  const r=await fetch("__APP__/api/"+url,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});
  if(r.status===401) location.replace("__APP__/login?view=mobile");
  if(!r.ok){
    const detail=await r.json().catch(()=>({}));
    throw Error(typeof detail.detail==="string"?detail.detail:"Archivio non disponibile. Riprova tra poco.");
  }
  return r.json();
}
function el(tag,text){const node=document.createElement(tag);node.textContent=text;return node}
const fields=[["from", "Da"], ["to", "A"], ["cc", "CC"], ["bcc", "CCN"], ["subject", "Oggetto"], ["text", "Testo"], ["message_min",document.documentElement.lang==="en"?"Message min (KiB)":"Email min (KiB)"], ["message_max",document.documentElement.lang==="en"?"Message max (KiB)":"Email max (KiB)"], ["part_min",document.documentElement.lang==="en"?"Attachment min (KiB)":"Allegato min (KiB)"], ["part_max",document.documentElement.lang==="en"?"Attachment max (KiB)":"Allegato max (KiB)"], ["duplicate_of",document.documentElement.lang==="en"?"Copies of ID":"Copie ID"], ["thread",document.documentElement.lang==="en"?"Thread ID":"Conversazione ID"], ["extension",document.documentElement.lang==="en"?"Extension (pdf)":"Estensione (pdf)"], ["mime",document.documentElement.lang==="en"?"MIME type (image/jpeg)":"Tipo MIME (image/jpeg)"], ["attachments", "Allegati (nome e contenuto)"], ["folder", "Cartella"], ["all","Email esatta"], ["sender","Mittente esatto"], ["recipient","Destinatario esatto"], ["all_domain","Dominio esatto"], ["sender_domain","Dominio mittente"], ["recipient_domain","Dominio destinatario"]];
const EN=document.documentElement.lang==="en",words={AND:EN?"AND":"E",OR:EN?"OR":"O",NOT:EN?"NOT":"non"};
for(const [field,title] of fields){
  const line=el("div","");line.className="rule";line.dataset.field=field;
  const op=document.createElement("select");op.setAttribute("aria-label",words.AND+" / "+words.OR+" · "+title);
  for(const key of ["AND","OR"])op.add(new Option(words[key],key));
  const value=document.createElement("input");value.placeholder=title;value.setAttribute("aria-label",title);
  const inverse=document.createElement("input");inverse.type="checkbox";
  const label=el("label","");label.append(inverse," "+words.NOT);
  line.append(op,value,label);$("#conditions").append(line);
}
function criteria(){
  const adv=Array.from(document.querySelectorAll(".rule"),line=>({
    field:line.dataset.field,op:line.querySelector("select").value,
    value:line.querySelector("input").value.trim(),not:line.querySelector("input[type=checkbox]").checked,
    regex:line.dataset.field==="text"&&$("#body-regex").checked
  })).filter(a=>a.value);
  const from=$("#since").value,to=$("#until").value,files=$("#has-files").checked;
  const count=adv.length+Number(!!from)+Number(!!to)+Number(files)+Number($("#same-part").checked)+Number($("#any-regex").checked);
  $("#criteria").textContent=count?" · "+count+" "+(document.documentElement.lang==="en"?"active options":"opzioni attive"):"";
  return {adv,date_from:from||null,date_to:to||null,same_attachment:$("#same-part").checked,has_attachments:files,q_regex:$("#any-regex").checked,
          q:$("#q").value,vfolder:$("#folders").value};
}
function applySaved(c){
  $("#q").value=c.q||"";
  $("#since").value=c.date_from||"";
  $("#until").value=c.date_to||"";
  $("#same-part").checked=!!c.same_attachment;
  $("#has-files").checked=!!c.has_attachments;
  $("#any-regex").checked=!!c.q_regex;
  $("#body-regex").checked=false;
  const folders=$("#folders");
  if(c.vfolder&&![...folders.options].some(o=>o.value===c.vfolder))
    folders.add(new Option(c.vfolder,c.vfolder));
  folders.value=c.vfolder||"";
  for(const line of document.querySelectorAll(".rule")){
    const a=(c.adv||[]).find(x=>x.field===line.dataset.field)||{};
    line.querySelector("select").value=a.op||"AND";
    line.querySelector("input").value=a.value||"";
    line.querySelector("input[type=checkbox]").checked=!!a.not;
    if(a.field==="text")$("#body-regex").checked=!!a.regex;
  }
  $("#advanced").open=false;
  search();
}
async function search(n=1){
  const current=++seq;page=n;list.textContent="Ricerca…";
  try{
    const data=await api("search",{page,size:30,...criteria()});
    if(current!==seq)return;
    list.textContent=data.items.length?"":"Nessun messaggio";
    for(const item of data.items){
      const b=el("button","");b.className="item";b.onclick=()=>{pushed=true;location.hash="mail-"+item.id};
      b.append(el("time",item.date),el("b",item.from_addr||"—"),el("span",item.subject||"(senza oggetto)"));
      if(item.attachments)b.append(el("small","📎 "+item.attachments));
      list.append(b);
    }
    $("#pos").textContent=page+" / "+Math.max(1,Math.ceil(data.total/30))+" · "+data.total+" email";
    $("#prev").disabled=page===1;$("#next").disabled=page*30>=data.total;scrollTo(0,0);
  }catch(e){if(current===seq)list.textContent=e.message}
}
async function read(){
  const id=location.hash.match(/^#mail-(\d+)$/)?.[1];
  reader.hidden=!id;
  const frame=$("#read iframe");frameGo(frame,"about:blank");if(!id){pushed=false;return}
  reader.scrollTop=0;$("#read h2").textContent="Caricamento…";$("#read p").textContent="";$("#files").replaceChildren();
  try{
    const msg=await api("emails/"+id);
    if(location.hash!=="#mail-"+id)return;
    $("#read h2").textContent=msg.subject||"(senza oggetto)";
    $("#read p").textContent=msg.from_addr+" → "+msg.to_addrs+" · "+(msg.date||"");
    const thread=el("button",document.documentElement.lang==="en"?"Conversation":"Conversazione");
    thread.onclick=()=>{pushed=false;history.replaceState(history.state,"",location.pathname+location.search);read();applySaved({adv:[{field:"thread",value:String(id)}]})};
    $("#files").append(thread);
    for(const part of msg.parts.filter(x=>x.is_attachment)){
      const a=el("a","📎 "+(part.filename||part.content_type));
      a.dataset.file=part.filename||"";a.dataset.mime=part.content_type||"";
      a.href="__APP__/api/emails/"+id+"/parts/"+encodeURIComponent(part.path||"root");if(/^image\/(jpeg|png|gif|webp|bmp|avif|x-icon)$/i.test(part.content_type)){
        const img=el("img","");img.src=a.href+"?inline=1";img.style="max-width:100%;max-height:35vh;display:block";a.prepend(img);
      }
      $("#files").append(a);
    }
    frameGo(frame,"__APP__/api/emails/"+id+"/html");
  }catch(e){$("#read h2").textContent=e.message}
}
$("#search").onsubmit=e=>{e.preventDefault();$("#advanced").open=false;search()};
$("#search").onreset=()=>setTimeout(()=>{$("#advanced").open=false;search()},0);
$("#folders").onchange=()=>search();$("#prev").onclick=()=>search(page-1);$("#next").onclick=()=>search(page+1);
$("#back").onclick=closeReader;onhashchange=read;
async function init(){
  try{
    const data=await api("folders");
    for(const f of data.folders)$("#folders").add(new Option(f.vfolder+" ("+f.n+")",f.vfolder));
    search();read();
    const saved=await api("smart");
    if(saved.length){
      const picker=el("select","");
      const title=document.documentElement.lang==="en"?"Smart folders":"Cartelle dinamiche";
      picker.setAttribute("aria-label",title);
      picker.add(new Option("★ "+title,""));
      saved.forEach((f,i)=>picker.add(new Option(f.name,String(i))));
      picker.onchange=()=>{
        if(picker.value!=="")applySaved(saved[Number(picker.value)].criteria);
        picker.value="";
      };
      $("#folders").after(picker);
    }
  }catch(e){list.textContent=e.message;setTimeout(init,4000)}
}
init();
