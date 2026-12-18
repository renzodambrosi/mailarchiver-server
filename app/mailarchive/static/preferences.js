(()=>{
 const root=document.documentElement,system=matchMedia("(prefers-color-scheme: dark)");
 const choice=()=>localStorage.getItem("archive-theme__APP__")||"auto";
 function apply(){root.dataset.theme=choice()==="auto"?(system.matches?"dark":"light"):choice()}
 apply();system.addEventListener("change",apply);
 addEventListener("DOMContentLoaded",()=>{
   const en=root.lang==="en",bar=document.createElement("div");bar.className="preferences";
   const language=()=>document.cookie.match(/(?:^|; *)__LANG_COOKIE__=(it|en)/)?.[1]||"auto";
   const setTheme=value=>{localStorage.setItem("archive-theme__APP__",value);apply()};
   const setLanguage=value=>{
     document.cookie="__LANG_COOKIE__="+value+"; Max-Age=31536000; Path=__APP__/; SameSite=Lax";
     location.reload();
   };
   const mobile=document.querySelector(".phone header nav");
   if(mobile){
     function cycle(name,values,current,change){
       const button=document.createElement("button");
       button.type="button";
       const keys=Object.keys(values);
       function draw(){
         const key=current(),next=keys[(keys.indexOf(key)+1)%keys.length];
         const [label,icon,text]=values[key]||values.auto;
         button.title=name+" · "+label+" → "+values[next][0];
         button.setAttribute("aria-label",button.title);
         button.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+icon+'</svg>'+(text||"");
         button.onclick=()=>{change(next);draw()};
       }
       draw();
       bar.append(button);
     }
     cycle(en?"Theme":"Tema",{
       auto:["Auto",'<circle cx="12" cy="12" r="9"/><path fill="currentColor" d="M12 3a9 9 0 0 0 0 18Z"/>'],
       light:[en?"Light":"Chiaro",'<circle cx="12" cy="12" r="4"/><path d="M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2"/>'],
       dark:[en?"Dark":"Scuro",'<path fill="currentColor" d="M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z"/>']
     },choice,setTheme);
     const globe='<circle cx="12" cy="12" r="10"/><ellipse cx="12" cy="12" rx="4" ry="10"/><path d="M2 12h20"/>';
     cycle(en?"Language":"Lingua",{
       auto:["Auto",globe,"Auto"],it:["Italiano",globe,"IT"],en:["English",globe,"EN"]
     },language,setLanguage);
     mobile.prepend(bar);
     return;
   }
   bar.innerHTML='<select aria-label="'+(en?"Theme":"Tema")+'"><option value="auto">◐ Auto</option><option value="light">☀ '+(en?"Light":"Chiaro")+'</option><option value="dark">☾ '+(en?"Dark":"Scuro")+'</option></select> <select aria-label="'+(en?"Language":"Lingua")+'"><option value="auto">Auto</option><option value="it">IT</option><option value="en">EN</option></select>';
   const [theme,lang]=bar.querySelectorAll("select");
   theme.value=choice();lang.value=language();
   theme.onchange=()=>setTheme(theme.value);
   lang.onchange=()=>setLanguage(lang.value);
   (document.querySelector("header")||document.querySelector("main section")||document.body).append(bar);
 });
})();
