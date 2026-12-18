(()=>{
 const root=document.documentElement,system=matchMedia("(prefers-color-scheme: dark)");
 const choice=()=>localStorage.getItem("archive-theme__APP__")||"auto";
 function apply(){root.dataset.theme=choice()==="auto"?(system.matches?"dark":"light"):choice()}
 apply();system.addEventListener("change",apply);
 addEventListener("DOMContentLoaded",()=>{
   const en=root.lang==="en",bar=document.createElement("div");bar.className="preferences";
   bar.innerHTML='<select aria-label="'+(en?"Theme":"Tema")+'"><option value="auto">◐ Auto</option><option value="light">☀ '+(en?"Light":"Chiaro")+'</option><option value="dark">☾ '+(en?"Dark":"Scuro")+'</option></select> <select aria-label="'+(en?"Language":"Lingua")+'"><option value="auto">Auto</option><option value="it">IT</option><option value="en">EN</option></select>';
   const [theme,lang]=bar.querySelectorAll("select");
   theme.value=choice();lang.value=document.cookie.match(/(?:^|; *)__LANG_COOKIE__=(it|en)/)?.[1]||"auto";
   theme.onchange=()=>{localStorage.setItem("archive-theme__APP__",theme.value);apply()};
   lang.onchange=()=>{document.cookie="__LANG_COOKIE__="+lang.value+"; Max-Age=31536000; Path=__APP__/; SameSite=Lax";location.reload()};
   (document.querySelector("header")||document.querySelector("main section")||document.body).append(bar);
 });
})();
