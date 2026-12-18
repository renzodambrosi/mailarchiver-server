const view=new URLSearchParams(location.search).get("view")||"auto";
fetch("__APP__/health").then(r=>r.json()).then(data=>{
  const a=document.querySelector("#sso");
  a.hidden=!data.keycloak;
  a.href="__APP__/auth/keycloak?view="+encodeURIComponent(view);
});
document.querySelector("#login").onsubmit=async e=>{
  e.preventDefault();
  const button=e.target.querySelector("button");
  button.disabled=true;
  try{
    const body=Object.fromEntries(new FormData(e.target)); body.view=view;
    const r=await fetch("__APP__/auth/local",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body),redirect:"manual"});
    if(r.type==="opaqueredirect"||r.ok) location.replace(["mobile","desktop"].includes(view)?"__APP__/"+view:"__APP__/");
    else document.querySelector("output").textContent=(await r.json()).detail;
  }catch{document.querySelector("output").textContent="Accesso non riuscito"}
  finally{button.disabled=false}
};
