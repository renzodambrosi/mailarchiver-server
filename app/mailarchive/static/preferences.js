(()=>{
 const root=document.documentElement,system=matchMedia("(prefers-color-scheme: dark)");
 const choice=()=>localStorage.getItem("archive-theme")||"auto";
 function apply(){root.dataset.theme=choice()==="auto"?(system.matches?"dark":"light"):choice()}
 apply();system.addEventListener("change",apply);
 addEventListener("DOMContentLoaded",()=>{
   const en=root.lang==="en",bar=document.createElement("div");bar.className="preferences";
   bar.innerHTML='<select aria-label="'+(en?"Theme":"Tema")+'"><option value="auto">◐ Auto</option><option value="light">☀ '+(en?"Light":"Chiaro")+'</option><option value="dark">☾ '+(en?"Dark":"Scuro")+'</option></select> <select aria-label="'+(en?"Language":"Lingua")+'"><option value="auto">Auto</option><option value="it">IT</option><option value="en">EN</option></select>';
   const [theme,lang]=bar.querySelectorAll("select");
   theme.value=choice();lang.value=document.cookie.match(/(?:^|; *)archive_lang=(it|en)/)?.[1]||"auto";
   theme.onchange=()=>{localStorage.setItem("archive-theme",theme.value);apply()};
   lang.onchange=()=>{document.cookie="archive_lang="+lang.value+"; Max-Age=31536000; Path=/; SameSite=Lax";location.reload()};
   (document.querySelector("header")||document.querySelector("main section")||document.body).append(bar);
 });
})();
