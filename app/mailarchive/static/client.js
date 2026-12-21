(()=>{
const post=(path,body)=>api(path,{method:"POST",body});
const guard=fn=>async e=>{e.preventDefault();try{await fn(e)}catch(err){toast(err.message,9000)}};
api("__APP__/auth/me").then(me=>{
  $("#admin-link").hidden=!me.admin;
  $("#profile").textContent=me.login;$("#profile").disabled=!me.local;
  const it=document.documentElement.lang==="it", btn=$("#totp");
  btn.textContent=me.mfa?(it?"Disattiva TOTP":"Disable TOTP"):(it?"Attiva TOTP":"Enable TOTP");
  btn.onclick=guard(async()=>{
    const old=$("#password-box [name=old]");
    if(!old.reportValidity())return;
    const password=old.value;
    let r={};
    if(!me.mfa)r=await post("__APP__/auth/totp",{action:"start",password});
    const code=prompt(me.mfa?"TOTP":(it?"Inserisci questa chiave nell’app di autenticazione e digita il codice":"Enter this key in your authenticator and type the code")+" (SHA1, 30 s)\n"+r.key);
    if(!code)return;
    await post("__APP__/auth/totp",{action:me.mfa?"disable":"enable",ticket:r.ticket,code,password});
    location.reload();
  });
  $("#profile").onclick=()=>$("#password-box").showModal();
});
$("#password-box form").onsubmit=guard(async e=>{
  await post("__APP__/auth/password",Object.fromEntries(new FormData(e.target)));location.replace("__APP__/login");
});
const result=$("#up-result"),progress=$("#up-progress"),go=$("#upload-go"),stop=$("#upload-stop");
let paused=false;
async function migrate(path){
  const f=$("#light-key").files[0];
  if(f&&f.size!==32)throw Error("La chiave deve essere di 32 byte");
  const key=f?btoa(String.fromCharCode(...new Uint8Array(await f.arrayBuffer()))):"";
  const certs=Object.create(null);
  for(const file of $("#light-certs").files){
    if(certs[file.name]||file.size>4194304)throw Error("PKCS#12");
    const bytes=new Uint8Array(await file.arrayBuffer());let raw="";
    for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.slice(i,i+8192));
    certs[file.name]=btoa(raw);
  }
  const restore_filters=$("#light-filters").checked;
  if(restore_filters&&!confirm("Riattivare i filtri di Light? Le regole potrebbero eliminare automaticamente email anche dal server IMAP."))return;
  await post("__APP__/api/light",{path,key,certs,restore_filters,confirm_filters:restore_filters,
    restore_pending:$("#light-pending").checked,portable_password:$("#portable-read").value});$("#portable-read").value="";$("#light-certs").value="";$("#light-key").value="";$("#light-filters").checked=false;showTab("jobs");
}
$("#light-go").onclick=guard(()=>migrate($("#light-path").value));
stop.onclick=()=>{paused=true};
go.onclick=guard(async()=>{
  const f=$("#upload-file").files[0];if(!f)throw Error("Scegli un file");
  const takeout=takeoutOptions();
  go.disabled=true;stop.disabled=false;paused=false;result.textContent="Preparazione…";
  try{
    const bytes=await new Blob([f.slice(0,65536),f.slice(-65536)]).arrayBuffer();
    const sample=crypto.subtle?btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)))):"";
    let {id,offset,chunk}=await post("__APP__/api/uploads",{name:f.name,size:f.size,stamp:f.lastModified,sample});
    progress.max=f.size;progress.value=offset;
    while(offset<f.size){
      if(paused){result.textContent="In pausa. Premi Carica e importa per riprendere.";return}
      const r=await fetch("__APP__/api/uploads/"+id+"?offset="+offset,{method:"PUT",body:f.slice(offset,offset+chunk)});
      if(!r.ok)throw Error("Trasferimento interrotto. Riprova per riprendere.");
      offset=(await r.json()).offset;progress.value=offset;
      result.textContent=fmtBytes(offset)+" / "+fmtBytes(f.size)+" · "+(100*offset/f.size).toFixed(1)+"%";
    }
    const {path}=await post("__APP__/api/uploads/"+id+"/finish",{});
    result.textContent="Caricato in "+path;
    if(/\.(sqlite3?|db)$/i.test(path)){$("#light-path").value=path;await migrate(path)}
    else{await post("__APP__/api/import/path",{...takeout,root:"1",path,cache_stream:$("#cache-stream").checked,restore_filters:$("#restore-active").checked,backup_password:$("#restore-password").value,vfolder:$("#import-vfolder").value});$("#gmail-target").value="";$("#gmail-target").onchange();showTab("jobs")}
  }finally{go.disabled=false;stop.disabled=true}
});
const box=$("#auto-box"),form=box.querySelector("form");
document.addEventListener("click",e=>{
  const id=e.target.dataset.auto;if(!id)return;
  guard(async()=>{
    const a=(await api("__APP__/api/accounts")).find(x=>x.id===Number(id));
    if(!a.enabled)toast("Per attivare la pianificazione abilita anche la casella in Modifica account.",7000);
    for(const input of form.elements)if(input.name){if(input.type==="checkbox")input.checked=!!a[input.name];else input.value=a[input.name]}
    form.dataset.id=id;box.showModal();
  })(e);
});
form.onsubmit=guard(async()=>{
  const data=Object.fromEntries(new FormData(form));
  data.auto_filters=form.elements.auto_filters.checked;
  if(data.auto_filters&&!confirm("Eseguire anche le azioni distruttive dei filtri senza anteprima?"))return;
  if(+data.retention_days&&!confirm(data.retention_mode==="permanent"?
    "Attenzione! Le email più vecchie di "+data.retention_days+" giorni verranno eliminate definitivamente dal server IMAP dopo le sincronizzazioni scelte. Confermi?":
    "Spostare automaticamente nel cestino remoto le email archiviate più vecchie di "+data.retention_days+" giorni?"))return;
  await post("__APP__/api/accounts/"+form.dataset.id+"/automation",data);box.close();toast("Automazione salvata");
});
})();
(()=>{
const form=$("#address-form");
let page=1,sort="n",desc=true,seq=0,timer;
const expanded=new Map();
async function load(n=1,refresh=false){
  if(!refresh)expanded.clear();
  clearTimeout(timer);
  const revision=++seq,p=new URLSearchParams(new FormData(form));
  p.set("page",n);p.set("sort",sort);p.set("desc",desc);
  const domainMode=p.has("domains"),role=p.get("role");
  const url="__APP__/api/addresses?";
  $("#address-info").textContent="Ricerca…";
  const data=await api(url+p);
  if(revision!==seq)return;
  page=n;
  const processed=data.total-data.pending;
  $("#address-info").textContent=data.pending?
    Math.floor(100*processed/data.total)+"% · "+processed+" / "+data.total+" · "+data.pending+" messaggi ancora da indicizzare.":"Conteggio dei messaggi distinti.";
  if(data.pending)timer=setTimeout(()=>{
    if($("#tab-addresses").classList.contains("active"))load(page,true).catch(e=>toast(e.message));
  },5000);
  $("#address-csv").href=url+p+"&download=true";
  const body=$("#addresses");body.replaceChildren();
  function link(item,domain){
    const a=document.createElement("a");a.href="#";a.textContent=item.value;
    a.onclick=e=>{e.preventDefault();applyCriteria({adv:[{field:role+(domain?"_domain":""),value:item.value}]})};
    return a;
  }
  for(const item of data.items){
    const row=body.insertRow(),cell=row.insertCell();
    if(domainMode){
      const expand=document.createElement("button"),area=document.createElement("div");
      expand.textContent="▸";expand.title="Mostra indirizzi";
      const label=item.value;
      expand.setAttribute("aria-expanded","false");
      expand.onclick=()=>{
        if(area.childElementCount){
          area.replaceChildren();expand.textContent="▸";expanded.delete(label);
          expand.setAttribute("aria-expanded","false");return;
        }
        expand.textContent="▾";expand.setAttribute("aria-expanded","true");
        const sub=new URLSearchParams({domain:label,role,sort,desc});
        const csv=document.createElement("a");csv.href=url+sub+"&download=true";csv.textContent="Esporta CSV del dominio";
        const prev=document.createElement("button"),next=document.createElement("button"),pos=document.createElement("span"),entries=document.createElement("div");
        prev.textContent="←";next.textContent="→";prev.type=next.type="button";
        prev.title=document.documentElement.lang==="en"?"Previous page":"Pagina precedente";
        next.title=document.documentElement.lang==="en"?"Next page":"Pagina successiva";
        area.append(csv,entries,prev,pos,next);
        async function members(num){
          prev.disabled=next.disabled=true;
          try{
            const d=await api(url+sub+"&page="+num);
            if(!entries.isConnected)return;
            expanded.set(label,num);
            entries.replaceChildren();
            for(const addr of d.items){
              const entry=document.createElement("div");entry.append(link(addr,false)," · "+addr.n);entries.append(entry);
            }
            pos.textContent=" "+num+" ";
            prev.disabled=num===1;next.disabled=!d.more;
            prev.onclick=()=>members(num-1);next.onclick=()=>members(num+1);
          }catch(e){toast(e.message)}
        }
        members(expanded.get(label)||1);
      };
      cell.append(expand," ",link(item,true),area);
      if(expanded.has(label))expand.click();
    }else cell.append(link(item,false));
    row.insertCell().textContent=item.n;
  }
  $("#addr-page").textContent="Pagina "+page;$("#addr-back").disabled=page===1;$("#addr-next").disabled=!data.more;
}
$('[data-tab="addresses"]').addEventListener("click",()=>load());
form.onsubmit=e=>{e.preventDefault();load()};
form.onchange=()=>load();
$("#addr-back").onclick=()=>load(page-1);$("#addr-next").onclick=()=>load(page+1);
for(const button of $$("[data-sort-addr]"))button.onclick=()=>{
  const col=button.dataset.sortAddr;desc=sort===col?!desc:col==="n";sort=col;load();
};
})();
(async()=>{
 const info=await api("__APP__/auth/deposit");
 const en=document.documentElement.lang==="en";
 const panel=document.createElement("details");panel.className="card";
 const label=document.createElement("summary");label.textContent=en?"IMAP deposit":"Deposito IMAP";panel.append(label);
 $("#tab-import").append(panel);
 const line=document.createElement("p");panel.append(line);
 if(!info.available){line.textContent=en?"Disabled by administrator":"Disattivato dall’amministratore";return}
 line.textContent=(en?"Copy messages here. Folders appear empty. ":"Copia qui le email. Le cartelle appariranno vuote. ")+info.login+" · "+info.host+" · TLS "+info.tls+" · STARTTLS "+info.starttls;
 const enable=document.createElement("button"),off=document.createElement("button"),pw=document.createElement("input");
 pw.readOnly=true;pw.hidden=true;
 const update=on=>{enable.textContent=on?(en?"Replace password":"Sostituisci password"):(en?"Enable":"Attiva");off.hidden=!on};
 off.textContent=en?"Disable":"Disattiva";update(info.enabled);
 panel.append(enable,off,pw);
 const auto=document.createElement("input"),option=document.createElement("label");
 auto.type="checkbox";
 auto.checked=(await api("__APP__/api/deposit/filters")).enabled;
 option.append(auto,en?" Apply filters automatically to new deposits":" Applica i filtri automaticamente ai nuovi messaggi depositati");
 panel.append(option);
 auto.onchange=async()=>{
   if(auto.checked&&!confirm(en?"Run filters including deletions without confirmation?":"Eseguire i filtri, incluse le cancellazioni, senza conferma?")){auto.checked=false;return}
   auto.disabled=true;
   try{auto.checked=(await api("__APP__/api/deposit/filters",{method:"POST",body:{enabled:auto.checked}})).enabled}
   catch(e){auto.checked=!auto.checked;toast(e.message)}
   finally{auto.disabled=false}
 };
 async function change(enabled){
  if(!off.hidden&&!confirm(en?"Revoke the current deposit password?":"Revocare la password di deposito attuale?"))return;
  try{
   const result=await api("__APP__/auth/deposit",{method:"POST",body:{enabled}});
   pw.hidden=!enabled;pw.value=result.password||"";update(enabled);
   if(enabled){pw.select();toast(en?"Copy this password now. It is shown once.":"Copia subito la password. Viene mostrata una sola volta.",9000)}
  }catch(e){toast(e.message)}
 }
 enable.onclick=()=>change(true);off.onclick=()=>change(false);
})();

for(const id of ["restore","restore-file"]){
  const password=document.getElementById(id+"-password");
  const option=document.createElement("label"),box=document.createElement("input");
  box.type="checkbox"; box.id=id+"-active";
  const en=document.documentElement.lang==="en";
  option.append(box,en?" Restore active filters from native backup":" Ripristina filtri attivi dal backup nativo");
  box.onchange=()=>{if(box.checked&&!confirm(en?"Allow automatic deletions by restored filters?":"Consentire cancellazioni automatiche tramite i filtri ripristinati?"))box.checked=false};
  password.parentElement.after(option);
}

document.querySelector("#cache-stream").nextElementSibling.textContent=document.documentElement.lang==="en"?
 "Fast archive resume · requires temporary space for all extracted messages":
 "Ripresa rapida archivi compressi · richiede spazio temporaneo per tutti i messaggi estratti";
