(() => {
  const en=document.documentElement.lang==="en";
  const label=(it,eng)=>en?eng:it;
  document.addEventListener("click", event=>{
    const link=event.target.closest("#v-atts a.att,#files a");
    if(!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const {file,mime}=link.dataset;
    if(!/\.(pdf|doc[xm]?|xls[xmb]?|pp[ts][xm]?|od[stp]|rtf)$/i.test(file) &&
       !/^application\/(pdf|rtf|msword|vnd\.(ms-|openxmlformats-|oasis\.opendocument))/.test(mime)) return;
    event.preventDefault();
    const box=document.createElement("dialog");
    box.id="attachment-preview";
    box.style.cssText="width:min(94vw,48rem);max-height:92dvh;overflow:auto;background:var(--panel,var(--paper));color:var(--text,var(--ink));border:1px solid var(--line);border-radius:14px;padding:1rem";
    function add(tag,text){
      const item=document.createElement(tag);
      item.textContent=text;
      box.append(item," ");
      return item;
    }
    const title=add("h3",file||mime);
    title.style.overflowWrap="anywhere";
    const view=add("button",label("Anteprima","Preview"));
    if(/\.pdf$/i.test(file)||mime==="application/pdf"){
      const native=add("a",label("Apri PDF nel browser","Open PDF in browser"));
      native.href=link.href+"?inline=1";
      native.target="_blank";
      native.rel="noopener noreferrer";
      native.style.cssText="margin:0 .6em;color:var(--accent)";
    }
    const download=add("a",label("Scarica originale","Download original"));
    download.href=link.href;
    download.download="";
    download.style.cssText="color:var(--accent);margin:0 .6em";
    add("button",label("Chiudi","Close")).onclick=()=>box.close();
    const status=add("p","");
    status.setAttribute("role","status");
    const prev=add("button","←"),next=add("button","→"),img=add("img","");
    img.alt=title.textContent;
    img.style.cssText="width:100%;margin-top:.6em;cursor:zoom-in";
    img.onclick=()=>{img.style.width=img.style.width==="100%"?"auto":"100%"};
    prev.hidden=next.hidden=img.hidden=true;
    const controller=new AbortController();
    let url,page=1;
    async function show(n){
      view.disabled=prev.disabled=next.disabled=true;
      status.textContent=label("Preparazione anteprima…","Preparing preview…");
      try{
        const r=await fetch(link.href+"/preview?page="+n,{signal:controller.signal});
        if(!r.ok||r.headers.get("content-type")!=="image/jpeg") throw r.status;
        const blob=await r.blob();
        if(!box.open)return;
        if(url)URL.revokeObjectURL(url);
        img.src=url=URL.createObjectURL(blob);
        img.hidden=false;
        const count=Number(r.headers.get("X-Pages"));
        page=n;
        status.textContent=label("Pagina ","Page ")+page+" / "+count;
        prev.hidden=next.hidden=count<=1;
        prev.disabled=page<=1;
        next.disabled=page>=count;
      }catch(error){
        status.textContent=error===413?label("Limite anteprima superato.","Preview size limit exceeded."):
          label("Anteprima non disponibile. Puoi scaricare il file.","Preview unavailable. Download the file instead.");
        view.disabled=false;
      }
    }
    view.onclick=()=>show(1);
    prev.onclick=()=>show(page-1);
    next.onclick=()=>show(page+1);
    box.onclose=()=>{controller.abort();if(url)URL.revokeObjectURL(url);box.remove()};
    document.body.append(box);
    box.showModal();
  });
})();
