const $=q=>document.querySelector(q), list=$("#items"), reader=$("#read");
let page=1,seq=0;
async function api(url,body){
  const r=await fetch("__APP__/api/"+url,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});
  if(r.status===401) location.replace("__APP__/login?view=mobile");
  if(!r.ok) throw Error("Archivio non disponibile. Riprova tra poco.");
  return r.json();
}
function el(tag,text){const node=document.createElement(tag);node.textContent=text;return node}
async function search(n=1){
  const current=++seq;page=n;list.textContent="Ricerca…";
  try{
    const data=await api("search",{page,size:30,q:$("#q").value,vfolder:$("#folders").value});
    if(current!==seq)return;
    list.textContent=data.items.length?"":"Nessun messaggio";
    for(const item of data.items){
      const b=el("button","");b.className="item";b.onclick=()=>location.hash="mail-"+item.id;
      b.append(el("time",item.date),el("b",item.from_addr||"—"),el("span",item.subject||"(senza oggetto)"));
      if(item.attachments)b.append(el("small","📎 "+item.attachments));
      list.append(b);
    }
    $("#pos").textContent=page+" / "+Math.max(1,Math.ceil(data.total/30))+" · "+data.total+" email";
    $("#prev").disabled=page===1;$("#next").disabled=page*30>=data.total;scrollTo(0,0);
  }catch(e){list.textContent=e.message}
}
async function read(){
  const id=location.hash.match(/^#mail-(\d+)$/)?.[1];
  reader.hidden=!id;
  const frame=$("#read iframe");frame.src="about:blank";if(!id)return;
  reader.scrollTop=0;$("#read h2").textContent="Caricamento…";$("#read p").textContent="";$("#files").replaceChildren();
  try{
    const msg=await api("emails/"+id);
    if(location.hash!=="#mail-"+id)return;
    $("#read h2").textContent=msg.subject||"(senza oggetto)";
    $("#read p").textContent=msg.from_addr+" → "+msg.to_addrs+" · "+(msg.date||"");
    for(const part of msg.parts.filter(x=>x.is_attachment)){
      const a=el("a","📎 "+(part.filename||part.content_type));
      a.href="__APP__/api/emails/"+id+"/parts/"+encodeURIComponent(part.path||"1");if(/^image\/(jpeg|png|gif|webp|bmp|avif|x-icon)$/i.test(part.content_type)){
        const img=el("img","");img.src=a.href+"?inline=1";img.style="max-width:100%;max-height:35vh;display:block";a.prepend(img);
      }
      $("#files").append(a);
    }
    frame.src="__APP__/api/emails/"+id+"/html";
  }catch(e){$("#read h2").textContent=e.message}
}
$("#search").onsubmit=e=>{e.preventDefault();search()};
$("#folders").onchange=()=>search();$("#prev").onclick=()=>search(page-1);$("#next").onclick=()=>search(page+1);
$("#back").onclick=()=>{location.hash=""};onhashchange=read;
async function init(){
  try{
    const data=await api("folders");
    for(const f of data.folders)$("#folders").add(new Option(f.vfolder+" ("+f.n+")",f.vfolder));
    search();read();
  }catch(e){list.textContent=e.message;setTimeout(init,4000)}
}
init();
