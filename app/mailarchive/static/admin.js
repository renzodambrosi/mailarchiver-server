const $=q=>document.querySelector(q),form=$("#member"),fields=form.elements;
let id=0, me, sso;
function edit(u={enabled:true}){
  id=u.id||0; form.reset(); fields.login.value=u.login||"";fields.login.readOnly=!!id;
  fields.quota_mib.value=u.quota_mib||0;fields.reset_totp.disabled=!u.mfa;
  fields.sub.value=u.sub||""; fields.sub.disabled=fields.sso_only.disabled=!sso;
  fields.admin.checked=!!u.admin;fields.enabled.checked=u.enabled;fields.enabled.disabled=!id;
  fields.sso_only.checked=!!id&&!u.local;
  $("output").textContent="";$("#edit").showModal();
}
$("#new").onclick=()=>edit();
$("#cancel").onclick=()=>$("#edit").close();
form.onsubmit=async e=>{
  e.preventDefault();
  const data={id,quota_mib:Number(fields.quota_mib.value),reset_totp:fields.reset_totp.checked,login:fields.login.value,password:fields.password.value,sub:fields.sub.value};
  for(const name of ["admin","enabled","sso_only"]) data[name]=fields[name].checked;
  const r=await fetch("__APP__/manage/users",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  if(!r.ok){$("output").textContent=(await r.json()).detail;return}
  $("#edit").close();form.reset();refresh();
};
async function refresh(){
  const r=await fetch("__APP__/manage/users");if(!r.ok){location.replace("__APP__/");return}
  const data=await r.json(); sso=data.keycloak;
  me=await (await fetch("__APP__/auth/me")).json();
  $("#status").textContent=data.users.length+" utenti · Keycloak "+(sso?"configurato":"non configurato");
  $("#list").replaceChildren();
  for(const u of data.users){
    const row=document.createElement("section");row.className="account";
    const text=document.createElement("div");text.textContent=u.login+(u.admin?" · Admin":"")+" · "+(!u.enabled?"Disattivato":u.ready?"Attivo":"Avvio…");
    const info=document.createElement("small");
    info.textContent=[u.mfa?"TOTP":"",Math.ceil((u.bytes+u.files)/1048576)+" / "+(u.quota_mib||"∞")+" MiB",u.local?"Locale":"",u.sub?"Keycloak":"",Math.round(u.bytes/1048576)+" MiB su PostgreSQL","storage/"+u.id+"/{import,export}"].filter(Boolean).join(" · ");
    text.append(info);row.append(text);
    if(u.id!==me.id){
      const b=document.createElement("button");b.textContent="Modifica";b.onclick=()=>edit(u);row.append(b);
    }
    $("#list").append(row);
  }
}
refresh();setInterval(refresh,15000);
