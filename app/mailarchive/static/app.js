"use strict";
// Cambia il contenuto dell'iframe senza aggiungere passi alla cronologia del browser (il tasto indietro
// altrimenti navigherebbe dentro l'iframe invece di lasciare la pagina).
function frameGo(frame, url) { try { frame.contentWindow.location.replace(url); } catch (e) { frame.src = url; } }
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtBytes = (n) => { if (n == null) return ""; const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + u[i]; };
// istanti del server (ISO con fuso) mostrati nell'ora locale del browser
const STATUS_IT = { held:"Sospesa da Light", waiting:"In attesa di conferma",filter_pending:"In attesa di indicizzazione",paused:"In pausa", queued: "In coda", running: "In corso", done: "Completato", error: "Errore", cancelled: "Annullato" };
const statusLabel = (st) => STATUS_IT[st] || st;
const fmtTs = (s) => { if (!s) return ""; const d = new Date(s); if (isNaN(d)) return s.replace("T", " ").slice(0, 16); const p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`; };

async function api(path, opts = {}) {
  const o = { headers: {}, ...opts };
  if (o.body && typeof o.body !== "string") { o.body = JSON.stringify(o.body); o.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, o);
  if(r.status===401) location.replace("__APP__/login?view=desktop");
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = j.detail || msg; } catch (_) { /* ignore */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  const ct = r.headers.get("content-type") || "";
  return ct.includes("json") ? r.json() : r.text();
}
function toast(msg, ms = 4000) { const t = $("#toast"); t.textContent = msg; t.classList.remove("hidden"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add("hidden"), ms); }

// ---------------------------------------------------------------- tabs
$$(".topbar nav button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
function showTab(name) {
  $$(".topbar nav button").forEach((x) => x.classList.toggle("active", x.dataset.tab === name));
  $$(".tab").forEach((x) => x.classList.toggle("active", x.id === "tab-" + name));
  if (name === "import") loadImport();
  if (name === "accounts") loadAccounts();
  if (name === "jobs") loadJobs();
  if (name === "import") { /* stato server IMAP aggiornato in loadImport */ }
  if (name === "export") loadExport();
  if (name === "filters") loadFilters();
}

// ---------------------------------------------------------------- ricerca
const ADV_FIELDS = [["from", "Da"], ["to", "A"], ["cc", "CC"], ["bcc", "CCN"], ["subject", "Oggetto"], ["text", "Testo"], ["message_min",document.documentElement.lang==="en"?"Message min (KiB)":"Email min (KiB)"], ["message_max",document.documentElement.lang==="en"?"Message max (KiB)":"Email max (KiB)"], ["part_min",document.documentElement.lang==="en"?"Attachment min (KiB)":"Allegato min (KiB)"], ["part_max",document.documentElement.lang==="en"?"Attachment max (KiB)":"Allegato max (KiB)"], ["thread",document.documentElement.lang==="en"?"Thread ID":"Conversazione ID"], ["extension",document.documentElement.lang==="en"?"Extension (pdf)":"Estensione (pdf)"], ["mime",document.documentElement.lang==="en"?"MIME type (image/jpeg)":"Tipo MIME (image/jpeg)"], ["duplicate_of",document.documentElement.lang==="en"?"Copies of ID":"Copie dell’ID"], ["attachments", "Allegati (nome e contenuto)"], ["folder", "Cartella"], ["all","Email esatta"], ["sender","Mittente esatto"], ["recipient","Destinatario esatto"], ["all_domain","Dominio esatto"], ["sender_domain","Dominio mittente"], ["recipient_domain","Dominio destinatario"]];
const state = { sort: "date", dir: "desc", page: 1, size: 50, total: 0, items: [], selected: new Set(), trash: false };

function buildAdv() {
  $("#adv-fields").innerHTML = ADV_FIELDS.map(([k, l], i) => `
    <div class="adv-field">
      <select data-op="${k}" ${i === 0 ? 'title="Operatore rispetto ai campi precedenti"' : ""}><option value="AND">E</option><option value="OR">O</option></select>
      <span class="lbl">${l}</span>
      <input data-field="${k}" placeholder="${l.toLowerCase()}…">
      <label class="chk" title="escludi"><input type="checkbox" data-not="${k}"> non</label>
    </div>`).join("");
}
buildAdv();
$("#q").insertAdjacentHTML("afterend",'<label class="chk"><input type="checkbox" id="q-regex"> Regex</label><button type="button" class="query-info" aria-label="Guida ricerca">ⓘ</button>');
$('[data-field="text"]').parentElement.insertAdjacentHTML("afterend",'<label class="chk"><input type="checkbox" id="text-regex"> Regex nel testo</label><button type="button" class="query-info" aria-label="Guida ricerca">ⓘ</button>');
for(const b of $$(".query-info")) b.onclick=()=>$("#query-guide").showModal();
$("#adv-toggle").addEventListener("click", () => $("#adv").classList.toggle("hidden"));
$("#reset").addEventListener("click", () => {
  $("#q").value = ""; $("#q-regex").checked=false;
  $$("#adv input").forEach((i) => { if (i.type === "checkbox") i.checked = false; else i.value = ""; });
  $$("#adv-fields select[data-op]").forEach((s) => { s.value = "AND"; });
  countKey = null;
  selectFolder("");  // tutte le email, e nuova ricerca
});

function searchParams() {
  const adv = ADV_FIELDS.map(([k]) => ({ field: k, regex:k==="text" && $("#text-regex").checked, value: $(`[data-field="${k}"]`).value, op: $(`[data-op="${k}"]`).value, not: $(`[data-not="${k}"]`).checked })).filter((c) => c.value.trim());
  return {
    q: $("#q").value, q_regex:$("#q-regex").checked, adv, date_from: $("#date_from").value || null, date_to: $("#date_to").value || null,
    same_attachment: $("#same-part").checked, has_attachments: $("#has_att").checked || null, vfolder: state.trash ? null : ($("#vfolder").value || null),
    trash: state.trash || null,
  };
}

// Ricerca: prima la pagina di risultati (veloce), poi il conteggio totale (lento su milioni di email).
// Una nuova ricerca annulla quella in corso.
let searchCtl = null, countCtl = null, countKey = null, busyTimer = null;
function setBusy(on) {
  const el = $("#busy");
  clearInterval(busyTimer);
  $("#search-form button[type=submit]").disabled = on;
  $(".table-wrap").classList.toggle("loading", on);
  if (!on) { el.classList.add("hidden"); return; }
  const t0 = Date.now();
  el.classList.remove("hidden");
  const tick = () => { const s = Math.round((Date.now() - t0) / 1000); $("#busy-text").textContent = s >= 2 ? `Ricerca in corso… ${s} s` : "Ricerca in corso…"; };
  tick(); busyTimer = setInterval(tick, 1000);
}
async function doSearch() {
  const base = searchParams();
  const p = { ...base, group_threads:!!state.grouped, sort: state.sort, dir: state.dir, page: state.page, size: state.size };
  if (searchCtl) searchCtl.abort();
  const ctl = searchCtl = new AbortController();
  setBusy(true);
  const key = JSON.stringify(base);
  const needCount = key !== countKey;
  if(state.grouped){countCtl?.abort();countCtl=null;countKey=null;state.total=null;}
  else if (needCount) {
    if (countCtl) countCtl.abort();
    countKey = key; state.total = null;
    const cctl = countCtl = new AbortController();
    $("#count").innerHTML = '<span class="spinner small"></span> conteggio…';
    api("__APP__/api/search/count", { method: "POST", body: base, signal: cctl.signal })
      .then((r) => { if (cctl === countCtl) { state.total = r.total; renderPager(); } })
      .catch((e) => { if (e.name !== "AbortError" && cctl === countCtl) $("#count").textContent = ""; });
  }
  try {
    const r = await api("__APP__/api/search?count=0", { method: "POST", body: p, signal: ctl.signal });
    if (ctl !== searchCtl) return;
    if(state.grouped)state.total=r.total;
    state.items = r.items; state.selected.clear();
    renderResults();
  } catch (e) {
    if (e.name === "AbortError") return;
    toast(e.message);
  } finally {
    if (ctl === searchCtl) setBusy(false);
  }
}
function renderPager() {
  const known = state.total != null;
  const pages = known ? Math.max(1, Math.ceil(state.total / state.size)) : null;
  if(known&&state.grouped)$("#count").textContent=state.total+dual(" conversazioni"," conversations");
  else if (known) $("#count").textContent = `${state.total.toLocaleString("it-IT")} email`;
  $("#pageinfo").textContent = known ? `pagina ${state.page} di ${pages.toLocaleString("it-IT")}` : `pagina ${state.page}`;
  $("#prev").disabled = state.page <= 1;
  $("#next").disabled = known ? state.page >= pages : state.items.length < state.size;
}

function renderResults() {
  const tb = $("#results tbody");
  tb.innerHTML = state.items.map(messageRow).join("");
  function messageRow(m){return `
    <tr data-id="${m.id}" class="${m.purged ? "purged" : m.seen ? "" : "unread"}">
      <td class="cb"><input type="checkbox" data-sel="${m.id}"></td>
      <td class="date">${esc(m.date)}</td>
      <td title="${esc(m.from_addr)}">${esc(m.from_addr)}</td>
      <td title="${esc(m.to_addrs)}">${esc(m.to_addrs)}</td>
      <td title="${esc(m.cc_addrs)}">${esc(m.cc_addrs)}</td>
      <td title="${esc(m.bcc_addrs)}">${esc(m.bcc_addrs)}</td>
      <td class="subj" title="${esc(m.subject)}">${m.flagged ? "★ " : ""}${esc(m.subject) || "<i>(senza oggetto)</i>"}</td>
      <td title="${esc(m.attachments)}">${esc(m.attachments)}</td>
    </tr>`;}
  for(const m of state.items){
    if(!(m.members?.length>1))continue;
    const tr=tb.querySelector('tr[data-id="'+m.id+'"]');
    const cell=tr.querySelector(".subj");
    let children=[];
    const toggle=control(cell,"▸ "+m.members.length,async()=>{
      if(children.length){
        for(const row of children)row.remove();
        children=[];toggle.textContent="▸ "+m.members.length;return;
      }
      toggle.textContent="▾ "+m.members.length;
      let after=tr;
      async function more(start){
        const subset=m.members.slice(start,start+100);
        const r=await api("__APP__/api/search?count=0",{method:"POST",body:{...searchParams(),subset,size:100,sort:state.sort,dir:state.dir}});
        for(const row of r.items){
          after.insertAdjacentHTML("afterend",messageRow(row));
          after=after.nextElementSibling;
          after.querySelector(".subj").prepend("↳ ");
          after.querySelector("input").checked=state.selected.has(row.id);
          children.push(after);
        }
        if(start+100<m.members.length){
          const next=document.createElement("tr");after.after(next);children.push(next);
          const td=next.insertCell();td.colSpan=8;
          control(td,"+ 100",async()=>{await more(start+100);next.remove()});
        }
      }
      await more(1);
    });
    cell.prepend(toggle);
  }
  renderPager();
  $$("#results th.sortable").forEach((th) => { th.classList.remove("sorted-asc", "sorted-desc"); if (th.dataset.sort === state.sort) th.classList.add("sorted-" + state.dir); });
  $("#sel-all").checked = false; updateSel();
}
function updateSel() {
  const n = state.selected.size;
  $("#sel-count").textContent = n ? `${n} selezionate` : "";
  $("#act-sel").disabled = !n;
  $("#act-sel").options[0].textContent = n ? `Azioni sui ${n.toLocaleString("it-IT")} selezionati…` : "Azioni sui selezionati…";
}

$("#search-form").addEventListener("submit", (e) => { e.preventDefault(); state.page = 1; doSearch(); });
$("#adv").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); state.page = 1; doSearch(); } });
$("#prev").addEventListener("click", () => { state.page--; doSearch(); });
$("#next").addEventListener("click", () => { state.page++; doSearch(); });
$("#size").addEventListener("change", (e) => { state.size = +e.target.value; state.page = 1; doSearch(); });
// ---------------------------------------------------------------- larghezze colonne e pannello cartelle
const COL_DEFAULTS = { cb: 34, date: 135, from: 200, to: 200, cc: 150, bcc: 110, subject: 380, attachments: 200 };
const colW = { ...COL_DEFAULTS, ...JSON.parse(localStorage.getItem("colWidths") || "{}") };
let suppressSortClick = false;
function applyColWidths() {
  let total = 0;
  $$("#results col").forEach((c) => { const w = colW[c.dataset.col]; c.style.width = w + "px"; total += w; });
  $("#results").style.width = total + "px";
}
function startDrag(e, onMove, onEnd) {
  e.preventDefault();
  const x0 = e.clientX;
  document.body.classList.add("resizing");
  const move = (ev) => onMove(ev.clientX - x0);
  const up = () => {
    document.body.classList.remove("resizing");
    window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up);
    onEnd();
  };
  window.addEventListener("pointermove", move); window.addEventListener("pointerup", up);
}
$$("#results thead th").forEach((th, i) => {
  const key = $$("#results col")[i].dataset.col;
  if (key === "cb") return;
  const h = document.createElement("span");
  h.className = "col-resizer"; h.title = "Trascina per cambiare la larghezza · doppio clic per ripristinare";
  th.appendChild(h);
  h.addEventListener("click", (e) => e.stopPropagation());
  h.addEventListener("dblclick", (e) => { e.stopPropagation(); colW[key] = COL_DEFAULTS[key]; applyColWidths(); localStorage.setItem("colWidths", JSON.stringify(colW)); });
  h.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    const w0 = colW[key]; h.classList.add("dragging");
    startDrag(e, (dx) => { colW[key] = Math.max(40, w0 + dx); applyColWidths(); }, () => {
      h.classList.remove("dragging"); localStorage.setItem("colWidths", JSON.stringify(colW));
      suppressSortClick = true; setTimeout(() => { suppressSortClick = false; }, 0);
    });
  });
});
applyColWidths();

const layout = $(".archive-layout");
function setTreeWidth(w) { layout.style.setProperty("--tree-w", w + "px"); }
function setTreeHidden(hidden) {
  layout.classList.toggle("tree-hidden", hidden);
  $("#tree-show").classList.toggle("hidden", !hidden);
  localStorage.setItem("treeHidden", hidden ? "1" : "");
}
setTreeWidth(+localStorage.getItem("treeWidth") || 250);
setTreeHidden(!!localStorage.getItem("treeHidden"));
$("#tree-hide").addEventListener("click", () => setTreeHidden(true));
$("#tree-show").addEventListener("click", () => setTreeHidden(false));
$("#tree-splitter").addEventListener("dblclick", () => setTreeHidden(true));
$("#tree-splitter").addEventListener("pointerdown", (e) => {
  const sp = e.currentTarget;
  const w0 = $(".tree-panel").getBoundingClientRect().width;
  let w = w0;
  sp.classList.add("dragging");
  startDrag(e, (dx) => { w = Math.min(600, Math.max(140, w0 + dx)); setTreeWidth(w); }, () => {
    sp.classList.remove("dragging"); localStorage.setItem("treeWidth", Math.round(w));
  });
});

$$("#results th.sortable").forEach((th) => th.addEventListener("click", () => {
  if (suppressSortClick) return;
  if (state.sort === th.dataset.sort) state.dir = state.dir === "asc" ? "desc" : "asc";
  else { state.sort = th.dataset.sort; state.dir = th.dataset.sort === "date" ? "desc" : "asc"; }
  state.page = 1; doSearch();
}));
$("#results tbody").addEventListener("click", (e) => {
  if(e.target.closest("button"))return;
  const cb = e.target.closest("[data-sel]");
  if (cb) { const id = +cb.dataset.sel; cb.checked ? state.selected.add(id) : state.selected.delete(id); updateSel(); return; }
  if (e.target.closest(".cb")) return;
  const tr = e.target.closest("tr[data-id]"); if (tr) { tr.classList.remove("unread"); openEmail(+tr.dataset.id); }
});
$("#sel-all").addEventListener("change", (e) => {
  $$("[data-sel]").forEach((cb) => { cb.checked = e.target.checked; const id = +cb.dataset.sel; e.target.checked ? state.selected.add(id) : state.selected.delete(id); });
  updateSel();
});

// ---------------------------------------------------------------- albero cartelle
const tree = { data: null, collapsed: new Set(JSON.parse(localStorage.getItem("treeCollapsed") || "[]")) };

function buildTree(folders) {
  const root = { name: "", path: "", n: 0, children: new Map() };
  for (const f of folders) {
    let node = root;
    const segs = f.vfolder.split("/");
    segs.forEach((seg, i) => {
      const path = segs.slice(0, i + 1).join("/");
      if (!node.children.has(seg)) node.children.set(seg, { name: seg, path, n: 0, children: new Map() });
      node = node.children.get(seg);
    });
    node.n = f.n;
  }
  const agg = (n) => { n.total = n.n + [...n.children.values()].reduce((s, c) => s + agg(c), 0); return n.total; };
  agg(root);
  return root;
}
function allFolderPaths() {
  const out = [];
  const walk = (n) => { for (const c of n.children.values()) { out.push(c.path); walk(c); } };
  if (tree.data) walk(tree.data.root);
  return out;
}
function renderTree() {
  if (!tree.data) return;
  const sel = state.trash ? "__trash__" : ($("#vfolder").value || "");
  const nodeHtml = (n) => {
    const kids = [...n.children.values()];
    const open = !tree.collapsed.has(n.path);
    return `<li><div class="tree-node${sel === n.path ? " selected" : ""}" data-path="${esc(n.path)}" title="${esc(n.path)} · trascina per spostarla" draggable="true">
        <span class="tw" data-toggle="${esc(n.path)}">${kids.length ? (open ? "▾" : "▸") : ""}</span>
        <span class="nm">📁 ${esc(n.name)}</span>${n.n ? `<span class="ct">${n.n.toLocaleString("it-IT")}</span>` : ""}<span class="tree-act" data-movefolder="${esc(n.path)}" title="Sposta o rinomina">✎</span>${n.total === 0 ? `<span class="tree-del" data-delfolder="${esc(n.path)}" title="Elimina questa cartella vuota">✕</span>` : ""}</div>
      ${kids.length && open ? `<ul>${kids.map(nodeHtml).join("")}</ul>` : ""}</li>`;
  };
  const top = [...tree.data.root.children.values()];
  $("#folder-tree").innerHTML = `<ul>
      <li><div class="tree-node${sel === "" ? " selected" : ""}" data-path=""><span class="tw"></span><span class="nm">📥 Tutte le email</span><span class="ct">${tree.data.total.toLocaleString("it-IT")}</span></div></li>
      ${top.map(nodeHtml).join("")}
    </ul><div class="tree-sep"></div><ul>
      <li><div class="tree-node${sel === "__trash__" ? " selected" : ""}" data-path="__trash__"><span class="tw"></span><span class="nm">🗑 Cestino locale</span><span class="ct">${tree.data.trash.toLocaleString("it-IT")}</span></div></li>
    </ul>`;
}
function selectFolder(path, search = true) {
  state.trash = path === "__trash__";
  $("#vfolder").value = state.trash ? "" : path;
  if (!state.trash && path && $("#vfolder").value !== path) {  // cartella non ancora nell'elenco
    $("#vfolder").insertAdjacentHTML("beforeend", `<option value="${esc(path)}">${esc(path)}</option>`);
    $("#vfolder").value = path;
  }
  $("#view-title").innerHTML = state.trash
    ? "🗑 Cestino locale <small>· email ridotte ai soli dati: non verranno riscaricate</small>"
    : path ? `📁 ${esc(path)} <small>· incluse le sottocartelle</small>` : "";
  renderTree();
  state.page = 1;
  if (search) doSearch();
}
$("#folder-tree").addEventListener("click", async (e) => {
  const mv = e.target.closest("[data-movefolder]");
  if (mv) {
    e.stopPropagation();
    const src = mv.dataset.movefolder;
    const dst = prompt("Nuovo percorso della cartella (usa / per metterla dentro un'altra):", src);
    if (dst && dst.trim() && dst.trim() !== src) moveFolder(src, dst.trim());
    return;
  }
  const del = e.target.closest("[data-delfolder]");
  if (del) {
    e.stopPropagation();
    const p = del.dataset.delfolder;
    if (!confirm(`Eliminare la cartella vuota "${p}"${p.includes("/") ? "" : ""} e le sue sottocartelle vuote?`)) return;
    try {
      await api(`__APP__/api/folders?path=${encodeURIComponent(p)}`, { method: "DELETE" });
      if ($("#vfolder").value === p || ($("#vfolder").value || "").startsWith(p + "/")) selectFolder("", false);
      await loadFolders(); toast(`Cartella "${p}" eliminata`);
    } catch (err) { toast(err.message, 8000); }
    return;
  }
  const tg = e.target.closest("[data-toggle]");
  if (tg && tg.textContent.trim()) {
    const p = tg.dataset.toggle;
    tree.collapsed.has(p) ? tree.collapsed.delete(p) : tree.collapsed.add(p);
    localStorage.setItem("treeCollapsed", JSON.stringify([...tree.collapsed]));
    renderTree();
    return;
  }
  const n = e.target.closest(".tree-node");
  if (n) selectFolder(n.dataset.path);
});
$("#vfolder").addEventListener("change", () => selectFolder($("#vfolder").value));

// sposta / rinomina cartella
async function moveFolder(src, dst) {
  const exists = allFolderPaths().includes(dst);
  if (dst === src || dst.startsWith(src + "/")) { toast("Non si può spostare una cartella dentro sé stessa"); return; }
  if (!confirm(`Spostare "${src}" in "${dst}"?` + (exists ? `\n\n"${dst}" esiste già: le due cartelle verranno unite.` : "") +
    "\n\nLe email che arriveranno in futuro nella vecchia cartella (sincronizzazioni, importazioni) andranno nella nuova.")) return;
  try {
    const { job_id } = await api("__APP__/api/folders/move", { method: "POST", body: { src, dst } });
    toast("Spostamento in corso…");
    const j = await waitJob(job_id);
    if (j.status !== "done") { toast(j.message || "Spostamento non riuscito", 8000); return; }
    const cur = $("#vfolder").value || "";
    countKey = null;
    await loadFolders();
    if (cur === src || cur.startsWith(src + "/")) selectFolder(dst + cur.slice(src.length)); else doSearch();
    toast(`Cartella spostata in "${dst}"`);
  } catch (e) { toast(e.message, 8000); }
}
let dragSrc = null;
$("#folder-tree").addEventListener("dragstart", (e) => {
  const n = e.target.closest(".tree-node[draggable]");
  if (!n) return;
  dragSrc = n.dataset.path;
  e.dataTransfer.effectAllowed = "move";
  e.dataTransfer.setData("text/plain", dragSrc);
});
$("#folder-tree").addEventListener("dragend", () => { dragSrc = null; $$(".tree-node.drop").forEach((x) => x.classList.remove("drop")); });
$("#folder-tree").addEventListener("dragover", (e) => {
  const n = e.target.closest(".tree-node");
  if (!n || dragSrc == null) return;
  const t = n.dataset.path;
  if (t === "__trash__" || t === dragSrc || t.startsWith(dragSrc + "/")) return;
  e.preventDefault();
  $$(".tree-node.drop").forEach((x) => x !== n && x.classList.remove("drop"));
  n.classList.add("drop");
});
$("#folder-tree").addEventListener("dragleave", (e) => { const n = e.target.closest(".tree-node"); if (n) n.classList.remove("drop"); });
$("#folder-tree").addEventListener("drop", (e) => {
  const n = e.target.closest(".tree-node");
  if (!n || dragSrc == null) return;
  e.preventDefault();
  n.classList.remove("drop");
  const name = dragSrc.split("/").pop();
  const dst = n.dataset.path ? `${n.dataset.path}/${name}` : name;  // "Tutte le email" = primo livello
  const src = dragSrc; dragSrc = null;
  if (dst !== src) moveFolder(src, dst);
});
$("#tree-new").addEventListener("click", async () => {
  const base = state.trash ? "" : ($("#vfolder").value || "");
  const name = prompt("Nome della nuova cartella (usa / per le sottocartelle):", base ? base + "/" : "");
  if (!name || !name.trim() || name.trim() === base + "/") return;
  try {
    const r = await api("__APP__/api/folders", { method: "POST", body: { path: name.trim() } });
    await loadFolders(); selectFolder(r.path); toast(`Cartella "${r.path}" creata`);
  } catch (e) { toast(e.message, 8000); }
});

async function loadFolders() {
  try {
    const f = await api("__APP__/api/folders");
    const root = buildTree(f.folders);
    tree.data = { root, trash: f.trash, total: f.total };
    const cur = $("#vfolder").value;
    const opts = [];
    const walk = (n, depth) => { for (const c of n.children.values()) { opts.push(`<option value="${esc(c.path)}">${"\u00a0\u00a0".repeat(depth)}${esc(c.name)}${c.n ? ` (${c.n})` : ""}</option>`); walk(c, depth + 1); } };
    walk(root, 0);
    $("#vfolder").innerHTML = '<option value="">tutte le cartelle</option>' + opts.join("");
    $("#vfolder").value = cur;
    renderTree();
  } catch (_) { /* ignore */ }
}

// ---------------------------------------------------------------- eliminazione dall'archivio
let adelSel = null;
async function openArchiveDelete(selection) {
  adelSel = selection;
  const { count } = await api("__APP__/api/archive/count", { method: "POST", body: selection });
  if (!count) { toast("Nessuna email da eliminare"); return; }
  adelSel.count = count;
  $("#adel-desc").innerHTML = `Verranno eliminate dall'archivio locale <b>${count.toLocaleString("it-IT")}</b> email` +
    (state.trash ? " (già nel cestino locale)." : ".") + " Le email sul server IMAP non vengono toccate.";
  const purge = $('input[name="adel-mode"][value="purge"]');
  purge.disabled = state.trash;
  (state.trash ? $('input[name="adel-mode"][value="full"]') : purge).checked = true;
  $("#adel-result").classList.add("hidden");
  $("#adel-go").disabled = false;
  $("#adeldlg").classList.remove("hidden");
}
$("#adel-cancel").addEventListener("click", () => $("#adeldlg").classList.add("hidden"));
$("#adel-go").addEventListener("click", async () => {
  const mode = $('input[name="adel-mode"]:checked').value;
  const n = adelSel.count.toLocaleString("it-IT");
  const msg = mode === "purge"
    ? `Spostare ${n} email nel cestino locale eliminando allegati e contenuto? Il contenuto non sarà più recuperabile dall'archivio.`
    : `Eliminare completamente ${n} email dall'archivio locale?`;
  if (!confirm(msg)) return;
  const box = $("#adel-result"); box.classList.remove("hidden"); box.textContent = "Eliminazione in corso…";
  $("#adel-go").disabled = true;
  try {
    const body = { mode };
    if (adelSel.email_ids) body.email_ids = adelSel.email_ids; else body.search = adelSel.search;
    const { job_id } = await api("__APP__/api/archive/delete", { method: "POST", body });
    const j = await waitJob(job_id, (j) => { box.textContent = (j.message || "…") + (j.total ? ` (${j.progress}/${j.total})` : ""); });
    box.innerHTML = `<b>${statusLabel(j.status)}</b>: ${esc(j.message)}`;
    countKey = null; loadFolders(); doSearch(); refreshStats();
  } catch (e) { box.textContent = e.message; $("#adel-go").disabled = false; }
});

// ---------------------------------------------------------------- dettaglio
let current = null;
async function openEmail(id) {
  const e = await api(`__APP__/api/emails/${id}`);
  current = e;
  $("#v-meta").innerHTML = `
    <div class="subj">${esc(e.subject) || "(senza oggetto)"}</div>
    <div class="row"><b>Da:</b> ${esc(e.from_addr)}</div>
    <div class="row"><b>A:</b> ${esc(e.to_addrs)}</div>
    ${e.cc_addrs ? `<div class="row"><b>CC:</b> ${esc(e.cc_addrs)}</div>` : ""}
    ${e.bcc_addrs ? `<div class="row"><b>CCN:</b> ${esc(e.bcc_addrs)}</div>` : ""}
    <div class="row"><b>Data:</b> ${esc(e.date)} · ${fmtBytes(e.raw_size)}${e.lang ? " · lingua " + esc(e.lang) : ""}${e.purged ? '<span class="badge-trash">cestino locale · solo dati</span>' : ""}</div>
    ${e.purged && e.attachments ? `<div class="row"><b>Allegati (eliminati):</b> ${esc(e.attachments)}</div>` : ""}`;
  $("#v-eml").classList.toggle("hidden", !!e.purged);
  $("#v-src").classList.toggle("hidden", !!e.purged);
  $("#v-remote").classList.toggle("hidden", !!e.purged);
  $("#v-eml").href = `__APP__/api/emails/${id}/eml`;
  $("#v-src").href = `__APP__/api/emails/${id}/source`;
  frameGo($("#v-frame"), `__APP__/api/emails/${id}/html`);
  $("#v-atts").innerHTML = e.parts.filter((p) => p.is_attachment).map((p) =>
    `<a class="att" data-file="${esc(p.filename)}" data-mime="${esc(p.content_type)}" href="__APP__/api/emails/${id}/parts/${encodeURIComponent(p.path||"root")}" title="${esc(p.content_type)}">${/^image\/(jpeg|png|gif|webp|bmp|avif|x-icon)$/i.test(p.content_type)?`<img loading="lazy" alt="" style="max-width:160px;max-height:105px;display:block" src="__APP__/api/emails/${id}/parts/${encodeURIComponent(p.path||"root")}?inline=1">`:""}📎 ${esc(p.filename || "senza nome")} <small>${fmtBytes(p.size)}${p.ocr ? " · OCR" : ""}</small></a>`).join("");
  const files=e.parts.filter(p=>p.is_attachment);
  $$("#v-atts a.att").forEach((a,i)=>{
    const part=files[i];
    if(!part?.path)return;
    const strip=control(a.parentNode,dual("Rimuovi…","Remove…"),async()=>{
      if(!confirm((part.filename||part.path)+" · "+fmtBytes(part.size)+"\n"+stripWarning()))return;
      await api("__APP__/api/remove-attachment",{method:"POST",body:{email_id:id,path:part.path,raw_sha256:e.raw_sha256}});
      countKey=null;await openEmail(id);doSearch();
    });
    a.after(strip);
  });
  $("#v-headers").innerHTML = `<table>${e.headers.map((h) => `<tr><td>${esc(h.name)}</td><td>${esc(h.value)}</td></tr>`).join("")}</table>`;
  $("#v-parts").innerHTML = e.parts.map((p) => `
    <div class="part">
      <div><b>${esc(p.path || "radice")}</b> · ${esc(p.content_type)} ${p.filename ? "· " + esc(p.filename) : ""} ${p.size != null ? "· " + fmtBytes(p.size) : ""}
        ${p.kind === "leaf" ? `· indicizzazione: <b>${esc(p.extract_status)}</b>${p.extract_method ? " (" + esc(p.extract_method) + ")" : ""}${p.text_lang ? " · lingua " + esc(p.text_lang) : ""}${p.ocr ? " · OCR" : ""}` : ""}
        ${p.kind === "leaf" ? ` · <a href="__APP__/api/emails/${id}/parts/${encodeURIComponent(p.path||"root")}">scarica</a>` : ""}</div>
      ${p.extract_error ? `<div class="status-error">${esc(p.extract_error)}</div>` : ""}
      ${p.text ? `<pre>${esc(p.text)}</pre>` : ""}
    </div>`).join("");
  $("#v-locs").innerHTML = `<table class="grid"><thead><tr><th>Cartella</th><th>Origine</th><th>Account / file</th><th>Cartella remota</th><th>UID</th><th>Cancellata dal server</th></tr></thead><tbody>${
    e.locations.map((l) => `<tr><td>${esc(l.vfolder)}${l.hidden ? ' <small class="hint">(tolta da questa cartella)</small>' : ""}</td><td>${esc(l.source_type)}</td><td>${esc(l.account || l.source_path || "")}</td><td>${esc(l.folder || "")}</td><td>${esc(l.uid || "")}</td><td>${esc(fmtTs(l.remote_deleted_at))}</td></tr>`).join("")}</tbody></table>
    <p class="hint">Message-ID: ${esc(e.message_id || "—")}<br>SHA-256 originale: <code>${esc(e.raw_sha256)}</code></p>`;
  setVTab("body");
  $("#conversation").textContent=dual("Conversazione","Conversation");
  $("#conversation").onclick=()=>{
    $("#viewer").classList.add("hidden");state.selected.clear();
    applyCriteria({adv:[{field:"thread",value:String(id)}]});
  };
  $("#viewer").classList.remove("hidden");
}
function setVTab(t) {
  $$(".v-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.vt === t));
  $("#v-frame").classList.toggle("hidden", t !== "body");
  $("#v-headers").classList.toggle("hidden", t !== "headers");
  $("#v-parts").classList.toggle("hidden", t !== "parts");
  $("#v-locs").classList.toggle("hidden", t !== "locs");
}
$$(".v-tabs button").forEach((b) => b.addEventListener("click", () => setVTab(b.dataset.vt)));
$("#v-close").addEventListener("click", () => { $("#viewer").classList.add("hidden"); frameGo($("#v-frame"), "about:blank"); });
$("#v-remote").addEventListener("click", () => { if (current) frameGo($("#v-frame"), `__APP__/api/emails/${current.id}/html?remote=1`); });
$("#v-del").addEventListener("click", () => current && openDelete({ email_ids: [current.id] }, "1 email"));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $("#viewer").classList.add("hidden"); $("#deldlg").classList.add("hidden"); $("#adeldlg").classList.add("hidden"); $("#syncdlg").classList.add("hidden"); $("#assigndlg").classList.add("hidden"); $("#expdlg").classList.add("hidden"); $("#fadlg").classList.add("hidden"); } });

// ---------------------------------------------------------------- cancellazione dal server
let delSel = null;
async function openDelete(selection, desc) {
  delSel = selection;
  const accs = await api("__APP__/api/accounts");
  if (!accs.length) { toast("Nessun account IMAP configurato"); return; }
  $("#del-account").innerHTML = accs.map((a) => `<option value="${a.id}">${esc(a.name)} (${esc(a.username)})</option>`).join("");
  $("#del-desc").textContent = `Selezione: ${desc}. Verranno cercate sul server solo le email presenti e verificate nell'archivio.`;
  $("#del-result").classList.add("hidden"); $("#del-go").classList.add("hidden"); $("#del-sim").disabled = false;
  $("#del-local").checked = false; $("#del-local-warn").classList.add("hidden");
  $("#deldlg").classList.remove("hidden");
}
$("#del-local").addEventListener("change", (e) => {
  $("#del-local-warn").classList.toggle("hidden", !e.target.checked);
  $("#del-go").classList.add("hidden");  // va rifatta la simulazione con la nuova opzione
  $("#del-result").classList.add("hidden");
});
// ---------------------------------------------------------------- filtri
$("#make-filter").addEventListener("click", async () => {
  if (state.trash) { toast("I filtri non si creano dal cestino locale"); return; }
  const c = searchParams(); delete c.trash;
  const empty = !c.q && !c.adv.length && !c.date_from && !c.date_to && !c.has_attachments && !c.vfolder;
  if (empty) { toast("Imposta prima qualche condizione di ricerca"); return; }
  const guess = c.adv.length ? c.adv[0].value : (c.q || c.vfolder || "");
  const name = prompt("Nome del filtro:", guess);
  if (!name || !name.trim()) return;
  try {
    await api("__APP__/api/filters", { method: "POST", body: { name: name.trim(), criteria: c } });
    toast(`Filtro "${name.trim()}" creato: scegli l'azione nella pagina Filtri`);
    showTab("filters");
  } catch (e) { toast(e.message, 8000); }
});
let filtersCache = [];
async function loadFilters() {
  const r = await api("__APP__/api/filters");
  filtersCache = r.filters;
  $("#filters-pending").textContent = r.pending ? `Email nuove in attesa di controllo: ${r.pending.toLocaleString("it-IT")}` : "";
  const n = r.filters.length;
  $("#filters-table tbody").innerHTML = r.filters.map((f, i) => `
    <tr class="${f.enabled ? "" : "disabled-row"}">
      <td>${i + 1}</td>
      <td><input type="checkbox" data-fen="${f.id}" ${f.enabled ? "checked" : ""}></td>
      <td><b>${esc(f.name)}</b></td>
      <td>${esc(f.summary)}</td>
      <td><ol class="fa-list">${f.actions.map((a, k) => `<li><b>${esc(a.label)}</b>${a.detail ? ` <small class="hint">${esc(a.detail)}</small>` : ""}
          <button class="fa-rm" data-farm="${f.id}:${k}" title="Rimuovi azione">✕</button></li>`).join("")}</ol>
        ${f.actions.length ? "" : '<span class="hint">Nessuna azione</span><br>'}
        ${f.can_add ? `<button data-faadd="${f.id}">＋ Aggiungi azione</button>` : '<small class="hint">l\'ultima azione elimina le email dall\'archivio</small>'}</td>
      <td>${(f.matched_total || 0).toLocaleString("it-IT")}${f.last_matched_at ? `<br><small class="hint">ultima ${esc(fmtTs(f.last_matched_at))}</small>` : ""}</td>
      <td class="nowrap">
        <button data-fup="${f.id}" ${i === 0 ? "disabled" : ""} title="Più priorità">↑</button>
        <button data-fdown="${f.id}" ${i === n - 1 ? "disabled" : ""} title="Meno priorità">↓</button>
        <button data-fapply="${f.id}" ${f.actions.length ? "" : "disabled"} class="primary">Applica adesso</button><br>
        <button data-fshow="${f.id}">Mostra risultati</button>
        <button data-fren="${f.id}">Rinomina</button>
        <button data-fdel="${f.id}">Elimina</button>
      </td></tr>`).join("") || '<tr><td colspan="7" class="hint">Nessun filtro. Crealo dalla ricerca avanzata con "Crea filtro da questa ricerca".</td></tr>';
  const byId = (id) => filtersCache.find((f) => f.id === +id);
  $$("#filters-table [data-fen]").forEach((b) => b.addEventListener("change", async () => { await api(`__APP__/api/filters/${b.dataset.fen}`, { method: "PUT", body: { enabled: b.checked } }); loadFilters(); }));
  $$("#filters-table [data-fup]").forEach((b) => b.addEventListener("click", async () => { await api(`__APP__/api/filters/${b.dataset.fup}/move`, { method: "POST", body: { dir: "up" } }); loadFilters(); }));
  $$("#filters-table [data-fdown]").forEach((b) => b.addEventListener("click", async () => { await api(`__APP__/api/filters/${b.dataset.fdown}/move`, { method: "POST", body: { dir: "down" } }); loadFilters(); }));
  $$("#filters-table [data-fren]").forEach((b) => b.addEventListener("click", async () => {
    const f = byId(b.dataset.fren); const name = prompt("Nuovo nome del filtro:", f.name);
    if (name && name.trim()) { await api(`__APP__/api/filters/${f.id}`, { method: "PUT", body: { name: name.trim() } }); loadFilters(); }
  }));
  $$("#filters-table [data-fdel]").forEach((b) => b.addEventListener("click", async () => {
    const f = byId(b.dataset.fdel);
    if (confirm(`Eliminare il filtro "${f.name}"? Le email non vengono toccate.`)) { await api(`__APP__/api/filters/${f.id}`, { method: "DELETE" }); loadFilters(); }
  }));
  $$("#filters-table [data-fshow]").forEach((b) => b.addEventListener("click", () => applyCriteria(byId(b.dataset.fshow).criteria)));
  $$("#filters-table [data-faadd]").forEach((b) => b.addEventListener("click", () => openFilterAction(byId(b.dataset.faadd))));
  $$("#filters-table [data-farm]").forEach((b) => b.addEventListener("click", async () => {
    const [id, k] = b.dataset.farm.split(":"); const f = byId(id);
    if (!confirm(`Togliere l'azione ${+k + 1} ("${f.actions[k].label}") dal filtro "${f.name}"?`)) return;
    try { await api(`__APP__/api/filters/${id}/actions/${k}`, { method: "DELETE" }); loadFilters(); } catch (e) { toast(e.message, 8000); }
  }));
  $$("#filters-table [data-fapply]").forEach((b) => b.addEventListener("click", () => applyFilterNow(byId(b.dataset.fapply))));
}
async function applyFilterNow(f) {
  const crit = { ...f.criteria, adv: f.criteria.adv || [] };
  let n;
  try { n = (await api("__APP__/api/search/count", { method: "POST", body: crit })).total; } catch (e) { toast(e.message, 8000); return; }
  if (!n) { toast(`Nessuna email dell'archivio corrisponde al filtro "${f.name}"`); return; }
  const steps = f.actions.map((a, k) => `  ${k + 1}. ${a.label}${a.detail ? " — " + a.detail : ""}`).join("\n");
  let msg = `Applicare adesso il filtro "${f.name}" a ${n.toLocaleString("it-IT")} email dell'archivio?\n\nAzioni, in ordine:\n${steps}`;
  const danger = f.actions.some((a) => a.type === "del" || a.type === "adel");
  if (danger) msg += "\n\nATTENZIONE: la coda contiene eliminazioni, eseguite senza simulazione.";
  if (!confirm(msg)) return;
  if (danger && !confirm(`Confermi le eliminazioni su ${n.toLocaleString("it-IT")} email?`)) return;
  try {
    await api(`__APP__/api/filters/${f.id}/apply`, { method: "POST" });
    toast("Filtro in esecuzione: segui l'avanzamento in Attività");
    refreshBadge();
  } catch (e) { toast(e.message, 8000); }
}
function applyCriteria(c) {
  $("#q").value = c.q || ""; $("#q-regex").checked=!!c.q_regex;
  $$("#adv input").forEach((i) => { if (i.type === "checkbox") i.checked = false; else i.value = ""; });
  $$("#adv-fields select[data-op]").forEach((s) => { s.value = "AND"; });
  for (const a of c.adv || []) {
    const inp = $(`[data-field="${a.field}"]`); if (!inp) continue;
    if(a.field==="text")$("#text-regex").checked=!!a.regex; inp.value = a.value; $(`[data-op="${a.field}"]`).value = String(a.op || "AND").toUpperCase(); $(`[data-not="${a.field}"]`).checked = !!a.not;
  }
  $("#date_from").value = c.date_from || ""; $("#date_to").value = c.date_to || ""; $("#same-part").checked = !!c.same_attachment; $("#has_att").checked = !!c.has_attachments;
  if ((c.adv || []).length || c.date_from || c.date_to || c.has_attachments) $("#adv").classList.remove("hidden");
  showTab("search");
  countKey = null;
  selectFolder(c.vfolder || "");
}
let faFilter = null;
function faShow() {
  const a = $("#fa-action").value;
  $$("#fadlg [data-fa]").forEach((d) => d.classList.toggle("hidden", d.dataset.fa !== a));
}
async function openFilterAction(f) {
  faFilter = f;
  $("#fa-name").textContent = `"${f.name}"`;
  $("#fa-pos").textContent = f.actions.length
    ? `Sarà l'azione n. ${f.actions.length + 1}, eseguita dopo: ${f.actions.map((a) => a.label).join(" → ")}.`
    : "Sarà la prima azione del filtro.";
  $("#fa-action").value = "assign";
  $("#fa-folder").value = ""; $("#fa-excl").checked = false;
  $("#folder-list").innerHTML = allFolderPaths().map((x) => `<option value="${esc(x)}">`).join("");
  $('input[name="fa-fmt"][value="mbox"]').checked = true;
  $('input[name="fa-adel"][value="purge"]').checked = true;
  const accs = await api("__APP__/api/accounts");
  // proponi per primo un account non ancora usato da questo filtro
  const used = new Set(f.actions.filter((a) => a.type === "del").map((a) => a.params.account_id));
  accs.sort((x, y) => used.has(x.id) - used.has(y.id));
  $("#fa-account").innerHTML = accs.map((a) => `<option value="${a.id}">${esc(a.name)} (${esc(a.username)})${used.has(a.id) ? " — già nella coda" : ""}</option>`).join("");
  $("#fa-mode").value = "trash";
  $("#fa-local").checked = false; $("#fa-local-warn").classList.add("hidden");
  faShow();
  $("#fadlg").classList.remove("hidden");
}
$("#fa-action").addEventListener("change", faShow);
$("#fa-local").addEventListener("change", (e) => $("#fa-local-warn").classList.toggle("hidden", !e.target.checked));
$("#fa-cancel").addEventListener("click", () => $("#fadlg").classList.add("hidden"));
$("#fa-save").addEventListener("click", async () => {
  const type = $("#fa-action").value;
  let params = {};
  if (type === "assign") {
    params = { folder: $("#fa-folder").value.trim(), exclusive: $("#fa-excl").checked };
    if (!params.folder) { toast("Indica la cartella"); return; }
  }
  if (type === "export") params = { format: $('input[name="fa-fmt"]:checked').value };
  if (type === "adel") {
    params = { mode: $('input[name="fa-adel"]:checked').value };
    if (!confirm(`Le email che corrispondono al filtro "${faFilter.name}" verranno eliminate dall'archivio locale` +
      (params.mode === "full" ? " COMPLETAMENTE." : " (solo dati, nel cestino locale).") + "\n\nAggiungere l'azione?")) return;
  }
  if (type === "del") {
    if (!$("#fa-account").value) { toast("Nessun account IMAP configurato"); return; }
    params = { account_id: +$("#fa-account").value, mode: $("#fa-mode").value, delete_local: $("#fa-local").checked };
    let msg = `Le email che corrispondono al filtro "${faFilter.name}" verranno ${params.mode === "permanent" ? "CANCELLATE DEFINITIVAMENTE" : "spostate nel Cestino"} dal server ${$("#fa-account").selectedOptions[0].textContent}, senza simulazione.`;
    if (params.delete_local) msg += "\n\nATTENZIONE: verranno eliminate anche dall'archivio locale e saranno PERSE PER SEMPRE.";
    if (!confirm(msg + "\n\nAggiungere l'azione?")) return;
  }
  try {
    await api(`__APP__/api/filters/${faFilter.id}/actions`, { method: "POST", body: { type, params } });
    $("#fadlg").classList.add("hidden"); loadFilters(); toast("Azione aggiunta al filtro");
  } catch (e) { toast(e.message, 8000); }
});

// ---------------------------------------------------------------- menu azioni
function actionSelection(scope) {
  if (scope === "sel") return { sel: { email_ids: [...state.selected] }, desc: `${state.selected.size.toLocaleString("it-IT")} email selezionate` };
  return { sel: { search: searchParams() }, desc: !state.grouped && state.total != null ? `tutti i ${state.total.toLocaleString("it-IT")} risultati della ricerca corrente` : "tutti i risultati della ricerca corrente" };
}
async function runAction(act, scope) {
  const { sel, desc } = actionSelection(scope);
  try {
    if(act==="strip")await bulkAttachments(sel);
    if (act === "restore") await restoreMessages(sel);
    if (act === "adel") await openArchiveDelete(sel);
    if (act === "del") await openDelete(sel, desc);
    if (act === "assign") await openAssign(sel);
    if (act === "export") await openExport(sel);
  } catch (e) { toast(e.message, 8000); }
}
for (const [id, scope] of [["#act-sel", "sel"], ["#act-all", "all"]]) {
  $(id).addEventListener("change", (e) => { const v = e.target.value; e.target.value = ""; if (v) runAction(v, scope); });
}
async function countSel(sel) {
  if (sel.email_ids) return sel.email_ids.length;
  return (await api("__APP__/api/archive/count", { method: "POST", body: sel })).count;
}

// assegna cartella
let assignSel = null;
async function openAssign(sel) {
  const n = await countSel(sel);
  if (!n) { toast("Nessuna email da assegnare"); return; }
  assignSel = sel;
  $("#assign-desc").innerHTML = `Email da assegnare: <b>${n.toLocaleString("it-IT")}</b>.`;
  $("#folder-list").innerHTML = allFolderPaths().map((p) => `<option value="${esc(p)}">`).join("");
  $("#assign-folder").value = state.trash ? "" : ($("#vfolder").value || "");
  $("#assign-excl").checked = false;
  $("#assign-result").classList.add("hidden");
  $("#assign-go").disabled = false;
  $("#assigndlg").classList.remove("hidden");
  $("#assign-folder").focus();
}
$("#assign-cancel").addEventListener("click", () => $("#assigndlg").classList.add("hidden"));
$("#assign-go").addEventListener("click", async () => {
  const folder = $("#assign-folder").value.trim();
  if (!folder) { toast("Indica la cartella"); return; }
  const box = $("#assign-result"); box.classList.remove("hidden"); box.textContent = "Assegnazione in corso…";
  $("#assign-go").disabled = true;
  try {
    const { job_id } = await api("__APP__/api/folders/assign", { method: "POST", body: { ...assignSel, folder, exclusive: $("#assign-excl").checked } });
    const j = await waitJob(job_id, (j) => { box.textContent = (j.message || "…") + (j.total ? ` (${j.progress}/${j.total})` : ""); });
    box.innerHTML = `<b>${statusLabel(j.status)}</b>: ${esc(j.message)}`;
    countKey = null; await loadFolders(); doSearch();
  } catch (e) { box.textContent = e.message; }
  $("#assign-go").disabled = false;
});

// esporta selezione
let expSel = null;
async function openExport(sel) {
  const n = await countSel(sel);
  if (!n) { toast("Nessuna email da esportare"); return; }
  expSel = sel;
  $("#exp-desc").innerHTML = `Email da esportare: <b>${n.toLocaleString("it-IT")}</b>.`;
  $("#exp-result").classList.add("hidden");
  $("#exp-go").disabled = false;
  $("#expdlg").classList.remove("hidden");
}
$("#exp-cancel").addEventListener("click", () => $("#expdlg").classList.add("hidden"));
$("#exp-go").addEventListener("click", async () => {
  const box = $("#exp-result"); box.classList.remove("hidden"); box.textContent = "Esportazione in corso…";
  $("#exp-go").disabled = true;
  try {
    const { job_id } = await api("__APP__/api/archive/export", { method: "POST", body: { ...expSel, format: $('input[name="exp-fmt"]:checked').value } });
    const j = await waitJob(job_id, (j) => { box.textContent = (j.message || "…") + (j.total ? ` (${j.progress}/${j.total})` : ""); });
    box.innerHTML = `<b>${statusLabel(j.status)}</b>: ${esc(j.message)}` + (j.status === "done" && j.result
      ? `<br><a class="btn primary" href="__APP__/api/exports/${encodeURIComponent(j.result.file)}">Scarica ${esc(j.result.file)} (${fmtBytes(j.result.size)})</a>` : "");
  } catch (e) { box.textContent = e.message; }
  $("#exp-go").disabled = false;
});
$("#del-cancel").addEventListener("click", () => $("#deldlg").classList.add("hidden"));
$("#del-sim").addEventListener("click", () => runDelete(true));
$("#del-go").addEventListener("click", () => {
  const mode = $("#del-mode").value;
  let msg = mode === "permanent" ? "Cancellare DEFINITIVAMENTE dal server le email trovate?" : "Spostare nel Cestino del server le email trovate?";
  if ($("#del-local").checked) msg += "\n\nATTENZIONE: verranno eliminate anche dall'archivio locale e saranno PERSE PER SEMPRE, sia in locale sia sul server.";
  if (!confirm(msg)) return;
  runDelete(false);
});
async function runDelete(dry) {
  const aid = $("#del-account").value;
  const box = $("#del-result"); box.classList.remove("hidden"); box.textContent = dry ? "Simulazione in corso…" : "Cancellazione in corso…";
  $("#del-sim").disabled = true; $("#del-go").classList.add("hidden");
  try {
    const { job_id } = await api(`__APP__/api/accounts/${aid}/delete`, { method: "POST", body: { ...delSel, mode: $("#del-mode").value, dry_run: dry, delete_local: $("#del-local").checked } });
    const j = await waitJob(job_id, (j) => { box.textContent = (j.message || "…") + (j.total ? ` (${j.progress}/${j.total})` : ""); });
    box.innerHTML = `<b>${statusLabel(j.status)}</b>: ${esc(j.message)}` + (j.result && j.result.folders ? "<br>" + Object.entries(j.result.folders).map(([f, n]) => `${esc(f)}: ${n}`).join("<br>") : "");
    if (dry && j.status === "done" && j.result && j.result.matched > 0) $("#del-go").classList.remove("hidden");
    if (!dry && j.result && j.result.local_deleted) { countKey = null; loadFolders(); doSearch(); refreshStats(); }
  } catch (e) { box.textContent = e.message; }
  $("#del-sim").disabled = false;
}
async function waitJob(id, onTick) {
  for (;;) {
    const j = await api(`__APP__/api/jobs/${id}`);
    if (onTick) onTick(j);
    if (["done", "error", "cancelled"].includes(j.status)) return j;
    await new Promise((r) => setTimeout(r, 1500));
  }
}

// ---------------------------------------------------------------- import
const browse = { root: null, path: "" };
function takeoutOptions(){
  const target=$("#gmail-target").value;
  if(!target)return {};
  const en=document.documentElement.lang==="en";
  if(!$("#gmail-complete").checked)throw Error(en?"Confirm the complete Takeout first.":"Conferma prima il Takeout completo.");
  const date=$("#gmail-date").value;
  if(date && new Date(date)>new Date())throw Error(en?"Future date":"Data futura");
  return {gmail_account_id:Number(target),takeout_complete:true,takeout_date:date?new Date(date).toISOString():""};
}
$("#gmail-target").onchange=()=>{
  $("#gmail-options").hidden=!$("#gmail-target").value;
  $("#gmail-complete").checked=false;
  $("#gmail-date").value="";
};
async function loadImport() {
  const selector=$("#gmail-target");
  selector.length=1;
  selector.onchange();
  for(const a of await api("__APP__/api/accounts")){
    if(a.provider==="gmail")selector.add(new Option(a.name+" · "+a.username,a.id));
  }

  const roots = await api("__APP__/api/import/roots");
  $("#import-roots").innerHTML = roots.length ? roots.map((r) => `<button data-root="${r.id}">📁 ${esc(r.label)}</button>`).join("")
    : '<div class="card">Nessuna cartella di import configurata.</div>';
  $$("#import-roots [data-root]").forEach((b) => b.addEventListener("click", () => { browse.root = b.dataset.root; browse.label = b.textContent; browse.path = ""; loadBrowse(); }));
}
async function loadBrowse() {
  const r = await api(`__APP__/api/import/browse?root=${browse.root}&path=${encodeURIComponent(browse.path)}`);
  $("#browser").classList.remove("hidden");
  const segs = browse.path ? browse.path.split("/") : [];
  $("#crumbs").innerHTML = `<a data-p="">${esc(browse.label)}</a>` + segs.map((s, i) => ` / <a data-p="${esc(segs.slice(0, i + 1).join("/"))}">${esc(s)}</a>`).join("");
  $$("#crumbs a").forEach((a) => a.addEventListener("click", () => { browse.path = a.dataset.p; loadBrowse(); }));
  $("#entries").innerHTML = r.entries.map((e) => {
    const p = (browse.path ? browse.path + "/" : "") + e.name;
    return `<tr><td>${e.dir ? `📁 <a data-dir="${esc(p)}">${esc(e.name)}</a>` : "📄 " + esc(e.name)}</td><td>${e.dir ? "" : fmtBytes(e.size)}</td>
      <td><button data-imp="${esc(p)}">Importa</button> ${e.token ? `<button data-remove-import="${esc(p)}" data-token="${e.token}">Elimina file</button>` : ""}</td></tr>`;
  }).join("") || '<tr><td colspan="3" class="hint">cartella vuota</td></tr>';
  $$("#entries [data-dir]").forEach((a) => a.addEventListener("click", () => { browse.path = a.dataset.dir; loadBrowse(); }));
  $$("#entries [data-remove-import]").forEach(b=>b.onclick=async()=>{
    const path=b.dataset.removeImport;
    if(!confirm("Eliminare definitivamente questo file da Importa? Le email archiviate resteranno intatte."+ "\n"+path))return;
    b.disabled=true;
    try{
      await api("__APP__/api/import/file",{method:"DELETE",body:{root:browse.root,path,token:b.dataset.token}});
    }catch(error){toast(error.message)}
    finally{await loadBrowse()}
  });
  $$("#entries [data-imp]").forEach((b) => b.addEventListener("click", () => startImport(b.dataset.imp)));
}
$("#import-here").addEventListener("click", () => startImport(browse.path));
async function startImport(path) {
  try {
    const { job_id } = await api("__APP__/api/import/path", { method: "POST", body: { restore_filters:$("#restore-active").checked,backup_password:$("#restore-password").value, ...takeoutOptions(),cache_stream:$("#cache-stream").checked, root: browse.root, path, vfolder: $("#import-vfolder").value || null } });
    $("#gmail-target").value=""; $("#gmail-target").onchange();
    toast(`Importazione avviata (attività #${job_id})`);
    refreshBadge();
  } catch (e) { toast(e.message); }
}

// ---------------------------------------------------------------- account
async function loadAccounts() {
  const accs = await api("__APP__/api/accounts");
  $("#acc-table tbody").innerHTML = accs.map((a) => `
    <tr><td>${esc(a.name)}${a.enabled && a.sync_minutes ? `<br><small>↻ ${a.sync_minutes} min</small>` : ""}</td><td>${esc(a.provider)}</td><td>${esc(a.username)}</td><td>${esc(fmtTs(a.last_sync_at))}</td>
      <td>${a.last_error ? `<span class="status-error" title="${esc(a.last_error)}">errore</span>` : a.auth_type === "oauth2_ms" && !a.authorized ? '<span class="status-error">da autorizzare</span>' : "ok"}</td>
      <td>
        <button data-auto="${a.id}">Automazione</button> <button data-act="sync" data-id="${a.id}">Sincronizza</button> ${a.provider==="gmail"?'<button data-act="takeout" data-id="'+a.id+'">'+(document.documentElement.lang==="en"?"Link existing Takeout archive":"Associa archivio Takeout esistente")+'</button> <button data-act="reconcile" data-id="'+a.id+'">'+(document.documentElement.lang==="en"?"Reconcile Gmail":"Riconcilia Gmail")+'</button>':""}
        <button data-act="test" data-id="${a.id}">Prova</button>
        ${a.auth_type === "oauth2_ms" ? `<button data-act="oauth" data-id="${a.id}">Autorizza Microsoft</button>` : ""}
        <button data-act="edit" data-id="${a.id}">Modifica</button>
        <button data-act="del" data-id="${a.id}">Rimuovi</button>
      </td></tr>`).join("") || '<tr><td colspan="6" class="hint">nessun account</td></tr>';
  $("#range-account").innerHTML = accs.map((a) => `<option value="${a.id}">${esc(a.name)}</option>`).join("");
  $$("#acc-table [data-act]").forEach((b) => b.addEventListener("click", () => accAction(b.dataset.act, +b.dataset.id, accs.find((a) => a.id === +b.dataset.id))));
}
// ---------------------------------------------------------------- sincronizzazione con intervallo
let syncAcc = null;
function toLocalInput(d) {
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
// Native datetime-local returns an empty value while its time is incomplete.
// Keep the calendar independent and fill just the missing time on blur.
function syncBound(side, fallback) {
  const day = $("#sync-" + side);
  const clock = $("#sync-" + side + "-time");
  function complete() {
    if (day.value && !clock.value && !clock.validity.badInput) clock.value = fallback;
  }
  day.addEventListener("blur", complete);
  clock.addEventListener("blur", complete);
  day.addEventListener("change", () => {
    if (!day.value && !day.validity.badInput) clock.value = "";
  });
  return {
    set(value = "") {
      const [d, t] = value.split("T");
      day.value = d;
      clock.value = t || "";
    },
    read() {
      complete();
      if (!day.reportValidity() || !clock.reportValidity()) return undefined;
      if (!day.value && clock.value) {
        day.focus();
        toast(document.documentElement.lang === "en" ? "Select a date for this time" : "Seleziona la data per questo orario");
        return undefined;
      }
      if (!day.value) return "";
      const time = clock.value.length === 5 ? clock.value + ":00" : clock.value;
      const local = day.value + "T" + time;
      const instant = new Date(local);
      if (!Number.isFinite(instant.getTime()) || toLocalInput(instant) !== local.slice(0,16)) {
        toast(document.documentElement.lang === "en" ? "Invalid local time" : "Ora locale non valida");
        return undefined;
      }
      return local;
    }
  };
}
const syncStart = syncBound("from", "00:00:00");
const syncEnd = syncBound("to", "23:59:59");
function openSync(acc) {
  syncAcc = acc;
  $("#sync-acc").textContent = `"${acc.name}"`;
  syncStart.set(); syncEnd.set();
  $("#sync-since-last").disabled = !(acc.takeout_cursor_at || acc.last_sync_at);
  if(acc.takeout_cursor_at)syncStart.set(toLocalInput(new Date(new Date(acc.takeout_cursor_at).getTime()-3600e3)));
  $("#syncdlg").classList.remove("hidden");
}
$$("#syncdlg .quick-range button").forEach((b) => b.addEventListener("click", () => {
  syncEnd.set();
  if (b.dataset.sinceLast) {
    // margine di un'ora: la data di ricezione può precedere di poco l'ultima sincronizzazione
    syncStart.set(toLocalInput(new Date(new Date(syncAcc.takeout_cursor_at||syncAcc.last_sync_at).getTime() - 3600e3)));
    return;
  }
  const h = +b.dataset.hours;
  syncStart.set(h ? toLocalInput(new Date(Date.now() - h * 3600e3)) : "");
}));
$("#sync-cancel").addEventListener("click", () => $("#syncdlg").classList.add("hidden"));
$("#sync-go").addEventListener("click", async () => {
  const from = syncStart.read(), to = syncEnd.read();
  if (from === undefined || to === undefined) return;
  if (from && to && from > to) { toast("La data iniziale è successiva a quella finale"); return; }
  try {
    // inviate con il fuso orario del browser, così non dipendono dal TZ del server
    const iso = (v) => v ? new Date(v).toISOString() : null;
    const r = await api(`__APP__/api/accounts/${syncAcc.id}/sync`, { method: "POST", body: { full: !from&&!to, date_from: iso(from), date_to: iso(to) } });
    $("#syncdlg").classList.add("hidden");
    toast(`Sincronizzazione avviata (#${r.job_id})`); refreshBadge();
  } catch (e) { toast(e.message, 8000); }
});

async function existingTakeout(acc) {
  const en=document.documentElement.lang==="en";
  const t=(it,eng)=>en?eng:it;
  await loadFolders();
  const dlg=document.createElement("dialog");
  dlg.style.maxWidth="min(34rem,92vw)";
  dlg.innerHTML=`<h2>${t("Associa archivio Takeout esistente","Link existing Takeout archive")}</h2>
    <p><b>${esc(acc.name)} · ${esc(acc.username)}</b></p>
    <label>${t("Cartella e sottocartelle","Folder and subfolders")} <select required><option value="">—</option></select></label>
    <p>${t("Solo file già importati con X-Gmail-Labels. Nessuna connessione a Gmail, cancellazione o nuova indicizzazione.","Only imported files with X-Gmail-Labels. No Gmail connection, deletion or reindexing.")}</p>
    <p role="status"></p><section hidden>
    <label>${t("Riparti da (ora locale)","Resume from (local time)")} <input type="datetime-local" required></label>
    <p>${t("La data proposta anticipa di 48 ore l’ultima ricezione Google. La conferma sostituisce la data di ripresa. I messaggi precedenti saranno esclusi dalla sincronizzazione incrementale.","Suggested date is 48 hours before the latest Google receipt. Confirmation replaces the sync cursor. Earlier mail is excluded from incremental sync.")}</p>
    <label class="chk"><input type="checkbox"> ${t("Confermo che il Takeout è completo e appartiene a","I confirm the Takeout is complete and belongs to")} ${esc(acc.username)}</label></section>
    <div><button data-run></button> <button data-close>${t("Chiudi","Close")}</button></div>`;
  const el=s=>dlg.querySelector(s), folder=el("select"), run=el("[data-run]"), status=el("[role=status]");
  const date=el("[type=datetime-local]"), check=el("[type=checkbox]");
  for(const path of allFolderPaths())folder.add(new Option(path,path));
  let preview=null;
  function reset(){
    preview=null;check.checked=false;el("section").hidden=true;
    status.textContent=folder.options.length===1?t("Nessuna cartella disponibile","No folders available"):"";
    run.textContent=t("Anteprima","Preview");run.disabled=!folder.value;
  }
  folder.onchange=reset;reset();
  el("[data-close]").onclick=()=>dlg.close();
  dlg.onclose=()=>dlg.remove();
  run.onclick=async()=>{
    const apply=preview!==null;
    if(apply && (!date.reportValidity()||!check.checked)){
      toast(t("Conferma account e data di ripresa","Confirm the account and resume date"));return;
    }
    run.disabled=folder.disabled=check.disabled=date.disabled=true;
    try{
      const body={folder:folder.value,username:acc.username};
      if(apply)Object.assign(body,{preview,confirm:true,since:new Date(date.value).toISOString()});
      const {job_id}=await api("__APP__/api/accounts/"+acc.id+"/takeout",{method:"POST",body});
      const job=await waitJob(job_id,j=>status.textContent="#"+job_id+" · "+j.progress+" / "+(j.total??"…"));
      if(job.status!=="done")throw Error(job.message||job.status);
      const r=job.result;
      if(apply){
        dlg.close();toast(t("Associazione completata. Ripresa dal ","Linked. Resume from ")+fmtTs(r.applied),8000);
        await loadAccounts();return;
      }
      status.textContent=t("Messaggi Takeout","Takeout messages")+": "+r.count+" / "+r.scanned+
        " · "+t("Con data Google","With Google date")+": "+r.dated+
        " · "+t("Ultima ricezione","Latest receipt")+": "+(r.latest?fmtTs(r.latest):"—");
      if(!r.count)return;
      preview=job_id;el("section").hidden=false;
      date.value=r.since?toLocalInput(new Date(r.since)):"";
      run.textContent=t("Conferma associazione","Confirm link");
    }catch(e){reset();status.textContent=e.message}
    finally{run.disabled=folder.disabled=check.disabled=date.disabled=false}
  };
  document.body.append(dlg);dlg.showModal();
}

async function accAction(act, id, acc) {
  try {
    if(act==="takeout")return await existingTakeout(acc);
    if(act==="reconcile"){
      if(!confirm(document.documentElement.lang==="en"?"Read Gmail headers and verify matching archived messages. No deletion.":"Leggere le intestazioni Gmail e verificare i messaggi candidati? Nessuna cancellazione."))return;
      await api("__APP__/api/accounts/"+id+"/sync",{method:"POST",body:{reconcile:true,full:true}});
      showTab("jobs");return;
    }
    if (act === "sync") openSync(acc);
    if (act === "test") { toast("Connessione in corso…"); const r = await api(`__APP__/api/accounts/${id}/test`, { method: "POST" }); toast(r.ok ? `OK: ${r.folders.length} cartelle (${r.folders.slice(0, 6).join(", ")}…)` : "Errore: " + r.error, 8000); }
    if (act === "del") { if (confirm(`Rimuovere l'account "${acc.name}"? Le email archiviate restano.`)) { await api(`__APP__/api/accounts/${id}`, { method: "DELETE" }); loadAccounts(); } }
    if (act === "edit") fillAccForm(acc);
    if (act === "oauth") openOAuth(id);
  } catch (e) { toast(e.message, 8000); }
}
let oauthRun = 0;
async function openOAuth(id) {
  const run = ++oauthRun;
  const st = $("#oauth-status");
  st.textContent = "Preparo la richiesta…";
  $("#oauth-paste").value = "";
  $("#oauthdlg").classList.remove("hidden");
  $("#device-box").classList.add("hidden");
  $("#oauth-device").onclick = () => startDeviceFlow(id);
  let d;
  try { d = await api(`__APP__/api/accounts/${id}/oauth/authorize`, { method: "POST" }); }
  catch (e) { st.textContent = e.message; return; }
  $("#oauth-open").href = d.auth_url;
  $("#oauth-redirect").textContent = d.redirect_uri;
  const manual=/^https:\/\/localhost\/?$/i.test(d.redirect_uri);
  $("#oauth-paste").closest("details").open=manual;
  if(manual)$("#oauth-paste").placeholder="https://localhost/?code=…&state=…";
  window.open(d.auth_url, "_blank", "noopener");
  st.textContent = "In attesa dell'accesso nella scheda Microsoft… (se non si è aperta, usa il pulsante qui sopra)";
  $("#oauth-paste-go").onclick = async () => {
    try { await api("__APP__/api/oauth/ms/complete", { method: "POST", body: { url: $("#oauth-paste").value } }); }
    catch (e) { st.textContent = "Errore: " + e.message; }
  };
  for (let i = 0; i < 400 && run === oauthRun; i++) {
    await new Promise((r) => setTimeout(r, 1500));
    let s;
    try { s = await api(`__APP__/api/oauth/ms/status?state=${encodeURIComponent(d.state)}`); } catch (_) { continue; }
    if (s.status === "done") { st.textContent = "Account Microsoft autorizzato ✓"; toast("Account Microsoft autorizzato"); loadAccounts(); setTimeout(() => $("#oauthdlg").classList.add("hidden"), 1500); return; }
    if (s.status === "error") { st.textContent = "Errore: " + s.error; return; }
    if (s.status === "unknown") { st.textContent = "Richiesta scaduta: chiudi e riprova."; return; }
  }
}
async function copyText(input) {
  const text = input.value;
  try { await navigator.clipboard.writeText(text); return true; } catch (_) { /* contesto non sicuro (http da rete) */ }
  input.focus(); input.select();
  try { return document.execCommand("copy"); } catch (_) { return false; }
}
$("#device-copy").addEventListener("click", async () => {
  const b = $("#device-copy");
  const ok = await copyText($("#device-code"));
  b.textContent = ok ? "Copiato ✓" : "Seleziona e copia";
  setTimeout(() => { b.textContent = "Copia"; }, 2000);
});

async function startDeviceFlow(id) {
  const run = ++oauthRun;  // interrompe l'attesa del flusso via browser
  const st = $("#oauth-status");
  const btn = $("#oauth-device");
  btn.disabled = true;
  st.textContent = "Richiedo il codice a Microsoft…";
  let d;
  try { d = await api(`__APP__/api/accounts/${id}/oauth/start`, { method: "POST" }); }
  catch (e) { st.textContent = "Errore: " + e.message; btn.disabled = false; return; }
  finally { btn.disabled = false; }
  $("#device-url").href = d.verification_uri;
  $("#device-url").textContent = d.verification_uri;
  $("#device-code").value = d.user_code;
  $("#device-box").classList.remove("hidden");
  const expires = Date.now() + (d.expires_in || 900) * 1000;
  st.textContent = "In attesa che inserisca il codice e acceda su Microsoft…";
  while (run === oauthRun) {
    const left = Math.max(0, Math.round((expires - Date.now()) / 1000));
    $("#device-expiry").textContent = left ? `Il codice scade tra ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "Codice scaduto";
    if (!left) { st.textContent = "Codice scaduto: premi di nuovo \"Usa codice dispositivo\"."; return; }
    await new Promise((r) => setTimeout(r, (d.interval || 5) * 1000));
    if (run !== oauthRun) return;
    try {
      const p = await api(`__APP__/api/accounts/${id}/oauth/poll`, { method: "POST", body: { device_code: d.device_code } });
      if (p.done) {
        st.textContent = "Account Microsoft autorizzato ✓";
        $("#device-box").classList.add("hidden");
        toast("Account Microsoft autorizzato"); loadAccounts();
        setTimeout(() => $("#oauthdlg").classList.add("hidden"), 1500);
        return;
      }
    } catch (e) { st.textContent = "Errore: " + e.message; return; }
  }
}

$("#oauth-close").addEventListener("click", () => { oauthRun++; $("#oauthdlg").classList.add("hidden"); });

function fillAccForm(a) {
  const f = $("#acc-form");
  f.reset();
  $("#acc-form-title").textContent = a ? `Modifica account ${a.name}` : "Nuovo account";
  if (!a) { f.id.value = ""; return; }
  for (const k of ["id", "name", "provider", "host", "port", "username", "auth_type", "folders_exclude"]) f[k].value = a[k] ?? "";
  f.security.value = a.security; authHint(); f.tls_verify.checked = a.tls_verify; f.enabled.checked = a.enabled;
}
$("#acc-new").addEventListener("click", () => fillAccForm(null));
$("#acc-form").provider.addEventListener("change", (e) => { $("#acc-form").auth_type.value = e.target.value === "office365" ? "oauth2_ms" : "password"; });
$("#acc-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const body = { name: f.name.value, provider: f.provider.value, host: f.host.value || null, port: f.port.value ? +f.port.value : null,
    security:f.security.value, tls_verify: f.tls_verify.checked, username: f.username.value, auth_type: f.auth_type.value, password: f.password.value || null,
    folders_exclude: f.folders_exclude.value, enabled: f.enabled.checked };
  try {
    if(body.security==="none"&&!confirm("Senza TLS il contenuto e la password normale viaggiano in chiaro. Continuare?"))return;
    if(body.auth_type==="external"&&f.p12.files.length){
      const file=f.p12.files[0];if(file.size>1048576)throw Error("Certificato oltre 1 MiB");
      const bytes=new Uint8Array(await file.arrayBuffer());let binary="";
      for(const byte of bytes)binary+=String.fromCharCode(byte);
      body.p12=btoa(binary);
    }
    if (f.id.value) await api(`__APP__/api/accounts/${f.id.value}`, { method: "PUT", body });
    else await api("__APP__/api/accounts", { method: "POST", body });
    toast("Account salvato"); fillAccForm(null); loadAccounts();
  } catch (err) { toast(err.message); }
});
$("#range-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  if (!f.date_from.value && !f.date_to.value) { toast("Indica almeno una data"); return; }
  openDelete({ date_from: f.date_from.value || null, date_to: f.date_to.value || null }, `email archiviate dal ${f.date_from.value || "inizio"} al ${f.date_to.value || "oggi"}`)
    .then(() => { $("#del-account").value = f.account.value; $("#del-mode").value = f.mode.value; });
});

// ---------------------------------------------------------------- attività
const JOB_NAMES = { light_pending:"Attività Light", takeout_link:"Google Takeout · Gmail", integrity:"Verifica integrità archivio", deposit:"Deposito IMAP", light:"Importazione Light", filter_run: "Azioni del filtro", move_folder: "Spostamento cartella", assign_folder: "Assegnazione cartella", export_selection: "Esportazione selezione", archive_delete: "Eliminazione dall'archivio", vacuum: "Compattazione database", import_path: "Importazione", imap_sync: "Sincronizzazione IMAP", imap_delete: "Cancellazione dal server", export: "Esportazione", import_archive: "Import esportazione", reindex: "Reindicizzazione" };
function jobDetail(j) {
  if(j.type==="light_pending")return "#"+j.params.original_id+" · "+j.params.original_type+" · "+j.params.original_status;
  const d = jobDetail0(j) || "";
  return j.params && j.params.filter ? `filtro «${j.params.filter}»${d ? " · " + d : ""}` : d;
}
function jobDetail0(j) {
  const p = j.params || {};
  if (j.type === "filter_run") return (p.apply_now ? "applica adesso" : `${p.count??(p.email_ids || []).length} email nuove`) + ` · ${(p.actions || []).length} azioni`;
  if (j.type === "import_path") return p.display || p.path;
  if (j.type === "imap_sync" && (p.date_from || p.date_to)) return `${p.date_from ? fmtTs(p.date_from) : "…"} → ${p.date_to ? fmtTs(p.date_to) : "…"}`;
  if (j.type === "move_folder") return `${p.src} → ${p.dst}`;
  if (j.type === "assign_folder") return `${p.folder}${p.exclusive ? " (solo questa)" : ""}` + (p.email_ids ? ` · ${p.email_ids.length} email` : " · da ricerca");
  if (j.type === "export_selection") return (p.format) + (p.email_ids ? ` · ${p.email_ids.length} email` : " · da ricerca");
  if (j.type === "archive_delete") return (p.mode === "purge" ? "solo dati → cestino locale" : "completa") + (p.email_ids ? ` · ${p.email_ids.length} email` : " · da ricerca");
  if (j.type === "imap_delete") return (p.dry_run ? "simulazione · " : "") + (p.mode === "permanent" ? "definitiva" : "cestino") + (p.date_from || p.date_to ? ` · ${p.date_from || "…"} → ${p.date_to || "…"}` : p.email_ids ? ` · ${p.email_ids.length} email` : " · da ricerca") + (p.delete_local ? " · anche dall'archivio locale" : "");
  if (j.type === "import_archive") return p.path;
  return "";
}
let jobsRequest = 0;
async function cleanJobs(what) {
  const label = what === "done" ? "completate (e annullate)" : "in errore";
  if (!confirm(`Togliere dall'elenco tutte le attività ${label}?`)) return;
  const buttons = $$("#jobs-clean-done, #jobs-clean-error");
  buttons.forEach(b => b.disabled = true);
  try {
    const r = await api("__APP__/api/jobs/clean", { method: "POST", body: { what } });
    toast(`${r.deleted} attività tolte dall'elenco`);
    $("#job-log").classList.add("hidden");
    $("#job-log").textContent = "";
    const removed = what === "done" ? ["done", "cancelled"] : ["error"];
    $$("#jobs-table tbody tr").forEach(row => {
      if (removed.includes(row.dataset.status)) row.remove();
    });
    await loadJobs();
  } catch (e) { toast(e.message, 8000); }
  finally { buttons.forEach(b => b.disabled = false); }
}
$("#jobs-clean-done").addEventListener("click", () => cleanJobs("done"));
$("#jobs-clean-error").addEventListener("click", () => cleanJobs("error"));
// Automatic removal of old completed and cancelled jobs from the list (0 = never).
async function loadRetention() {
  try {
    const r = await api("__APP__/api/jobs/retention", { cache: "no-store" });
    const select = $("#jobs-retention");
    if (![...select.options].some(o => o.value === String(r.days))) select.add(new Option(String(r.days), String(r.days)));
    select.value = String(r.days);
  } catch (e) { /* the list still works without this setting */ }
}
$("#jobs-retention").addEventListener("change", async (event) => {
  try {
    const r = await api("__APP__/api/jobs/retention", { method: "POST", body: { days: Number(event.target.value) } });
    toast(r.days ? `Pulizia automatica attiva · ${r.deleted} attività tolte dall'elenco` : "Pulizia automatica disattivata");
    await loadJobs();
  } catch (e) { toast(e.message, 8000); loadRetention(); }
});
loadRetention();


async function loadJobs() {
  const request = ++jobsRequest;
  const jobs = await api("__APP__/api/jobs", {cache:"no-store"});
  if (request !== jobsRequest) return;
  $("#jobs-table tbody").innerHTML = jobs.map((j) => {
    const zip=j.metrics?.zip_progress;
    const pct = zip?.total ? Math.floor(zip.done*100/zip.total) : j.total ? Math.min(100, Math.round(100 * j.progress / j.total)) : (j.status === "done" ? 100 : 0);
    return `<tr data-status="${esc(j.status)}"><td>${j.id}</td><td>${esc(JOB_NAMES[j.type] || j.type)}</td><td>${esc(jobDetail(j))}</td>
      <td class="status-${esc(j.status)}">${statusLabel(j.status)}</td>
      <td><span class="progress"><div style="width:${pct}%"></div></span> ${pct}%</td>
      <td>${esc(j.message || "")}${jobControls(j)}</td>
      <td>${j.type==="restore_imap"&&["error","cancelled"].includes(j.status)?`<button data-retry-restore="${j.id}">${dual("Riprendi IMAP","Resume IMAP")}</button>`:""} <button data-log="${j.id}">Log</button>${["queued", "running","paused"].includes(j.status) ? ` <button data-cancel="${j.id}">Annulla</button>` : ""}</td></tr>`;
  }).join("");
  $$("#jobs-table [data-retry-restore]").forEach(b=>b.onclick=async()=>{
    if(!confirm(dual("Riprendere la copia su IMAP?","Resume IMAP copy?")))return;
    try{await api("__APP__/api/restore-imap",{method:"POST",body:{resume:+b.dataset.retryRestore}});loadJobs()}catch(e){toast(e.message)}
  });
  $$("#jobs-table [data-log]").forEach((b) => b.addEventListener("click", async () => { const j = await api(`__APP__/api/jobs/${b.dataset.log}`); const el = $("#job-log"); el.textContent = j.log || "(vuoto)"; el.classList.remove("hidden"); }));
  $$("#jobs-table [data-cancel]").forEach((b) => b.addEventListener("click", async () => { await api(`__APP__/api/jobs/${b.dataset.cancel}/cancel`, { method: "POST" }); loadJobs(); }));
}
async function refreshBadge() {
  try {
    const jobs = await api("__APP__/api/jobs?limit=30");
    const n = jobs.filter((j) => ["queued", "running","paused","waiting","filter_pending"].includes(j.status)).length;
    const b = $("#jobs-badge"); b.textContent = n; b.classList.toggle("hidden", !n);
  } catch (_) { /* ignore */ }
}

// ---------------------------------------------------------------- export / manutenzione
async function loadExport() {
  const ex = await api("__APP__/api/exports");
  $("#exports tbody").innerHTML = ex.map((x) => `<tr><td>${esc(x.name)}</td><td>${fmtBytes(x.size)}</td>
    <td><a class="btn" href="__APP__/api/exports/${encodeURIComponent(x.name)}">Scarica</a>
      ${x.name.startsWith("mailarchive-") && !x.name.endsWith(".sqlite") ? `<button data-impx="${esc(x.name)}">Importa in questa istanza</button>` : ""}
      <button data-delx="${esc(x.name)}">Elimina file</button></td></tr>`).join("")
    || '<tr><td colspan="3" class="hint">nessuna esportazione</td></tr>';
  $$("#exports [data-delx]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm(`Eliminare il file ${b.dataset.delx}? Le email nell'archivio non vengono toccate.`)) return;
    await api(`__APP__/api/exports/${encodeURIComponent(b.dataset.delx)}`, { method: "DELETE" }); loadExport();
  }));
  $$("#exports [data-impx]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Importare questo file? Le email già presenti verranno saltate.")) return;
    const r = await api("__APP__/api/exports/import", { method: "POST", body: { name: b.dataset.impx,restore_filters:$("#restore-file-active").checked,backup_password:$("#restore-file-password").value } }); toast(`Import avviato (#${r.job_id})`);
  }));
  const s = await api("__APP__/api/stats");
  $("#index-stats").innerHTML = `Email: <b>${s.emails.toLocaleString("it-IT")}</b> (${fmtBytes(s.raw_bytes)} originali) ·
    nel cestino locale ${s.trash.toLocaleString("it-IT")} · database ${fmtBytes(s.db_bytes)}`;
  loadIndexProgress();
}

// ---------------------------------------------------------------- avanzamento indicizzazione
const nf = (n) => (n || 0).toLocaleString("it-IT");
function fmtEta(min) {
  if (min == null) return "";
  if (min < 1) return "meno di un minuto";
  min = Math.round(min);
  if (min < 60) return `circa ${min} min`;
  const h = Math.floor(min / 60), m = min % 60;
  if (h < 48) return `circa ${h} h ${m ? m + " min" : ""}`;
  return `circa ${Math.round(h / 24)} giorni`;
}
async function loadIndexProgress() {
  let p;
  try { p = await api("__APP__/api/index/progress"); } catch (_) { return; }
  const active = p.pending + p.running > 0;
  $("#idx-state").textContent = active
    ? (p.rate_per_min > 0 ? `Indicizzazione in corso · ${fmtEta(p.eta_minutes)} alla fine` : "Indicizzazione in corso · calcolo del tempo rimanente…")
    : "Indicizzazione completata";
  $("#idx-pct").textContent = `${p.percent.toLocaleString("it-IT")}%`;
  $("#idx-fill").style.width = p.percent + "%";
  $("#idx-numbers").innerHTML = `
    <span><b>${nf(p.finished)}</b> di ${nf(p.total)} parti elaborate</span>
    <span>da indicizzare <b>${nf(p.pending)}</b></span>
    <span>in elaborazione <b>${nf(p.running)}</b></span>
    <span>indicizzate <b>${nf(p.done)}</b></span>
    <button data-idx="empty">senza testo <b>${nf(p.empty)}</b></button>
    <button data-idx="errors">in errore <b>${nf(p.errors)}</b></button>
    <button data-idx="ocr">con OCR <b>${nf(p.ocr)}</b></button>
    ${active ? `<span>velocità <b>${nf(p.rate_per_min)}</b> parti/min</span>` : ""}`;
  $("#idx-current").innerHTML = p.current.length
    ? "Adesso: " + p.current.map((c) => esc(c.filename || c.content_type) + (c.size ? ` (${fmtBytes(c.size)})` : "")).join(", ")
    : "";
  $$("[data-idx]").forEach(b=>b.onclick=()=>loadIndexErrors(b.dataset.idx));
}
async function retryGroup(group,mime="",office=false){
  if(!confirm("Rimettere in coda tutte le parti del gruppo "+(mime||"selezionato")+"? Il lavoro comprende tutte le pagine."))return;
  await api("__APP__/api/index/retry/"+group+"?"+new URLSearchParams({mime,office}),{method:"POST"});
  $("#idx-errors").classList.add("hidden");toast("Reindicizzazione in coda");
}
$$("[data-retry]").forEach(b=>b.onclick=()=>retryGroup(b.dataset.retry));
let listSequence=0;
async function loadIndexErrors(group="errors",mime="",page=1,office=false) {
  const request=++listSequence;
  const data=await api("__APP__/api/index/list/"+group+"?"+new URLSearchParams({mime,page,office}));
  if(request!==listSequence)return;
  const rows=data.items.map(r=>({...r,category:r.extract_method||"—"}));
  $("#idx-errors h3").textContent=({ocr:"Con OCR",errors:"In errore",empty:"Senza testo"})[group]+" · "+nf(data.total);
  $("#idx-err-summary").innerHTML=`<label><input id="office-only" type="checkbox"> Solo Office e OpenDocument</label><select id="mime-choice"><option value="">Tutti i tipi MIME</option>
    ${data.types.map(t=>`<option value="${esc(t.mime)}">${esc(t.mime)} (${nf(t.n)})</option>`).join("")}</select>
    <button id="mime-retry">Riprova solo questo tipo MIME</button>
    <button id="mime-prev">←</button> ${data.page} / ${data.pages} <button id="mime-next">→</button>`;
  $("#office-only").checked=office;
  $("#office-only").onchange=e=>loadIndexErrors(group,"",1,e.target.checked);
  $("#mime-choice").value=mime;
  $("#mime-choice").onchange=e=>loadIndexErrors(group,e.target.value,1,office);
  $("#mime-retry").disabled=!mime||!data.total;
  $("#mime-retry").onclick=()=>retryGroup(group,mime,office);
  $("#mime-prev").disabled=data.page<=1; $("#mime-next").disabled=data.page>=data.pages;
  $("#mime-prev").onclick=()=>loadIndexErrors(group,mime,data.page-1,office);
  $("#mime-next").onclick=()=>loadIndexErrors(group,mime,data.page+1,office);
  $("#idx-err-table tbody").innerHTML = rows.map((r) => `
    <tr><td><a href="#" data-open="${r.email_id}">${esc(r.subject) || "(senza oggetto)"}</a><br><small class="hint">${esc(r.from_addr)} · ${esc(fmtTs(r.date))}</small></td>
      <td>${esc(r.filename) || "—"}</td><td>${esc(r.content_type)}</td><td>${fmtBytes(r.size || 0)}</td>
      <td><b>${esc(r.category)}</b><br><small class="hint" title="${esc(r.extract_error)}">${esc((r.extract_error || "").slice(0, 160))}</small></td></tr>`).join("");
  $$("#idx-err-table [data-open]").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); openEmail(+a.dataset.open); }));
  $("#idx-errors").classList.remove("hidden");
  $("#idx-errors").scrollIntoView({ behavior: "smooth", block: "start" });
}
$("#vacuum").addEventListener("click", async () => {
  if (!confirm("Compattare il database? Durante l'operazione archivio e importazioni restano bloccati.")) return;
  const r = await api("__APP__/api/vacuum", { method: "POST" }); toast(`Compattazione avviata (#${r.job_id})`); refreshBadge();
});
$("#new-light-key").onclick=()=>{
  const link=document.createElement("a");
  link.download="credentials.key";
  link.href=URL.createObjectURL(new Blob([crypto.getRandomValues(new Uint8Array(32))]));
  link.click();
  setTimeout(()=>URL.revokeObjectURL(link.href),30000);
};
function vaultOptions(){
  const format=$("#full-format").value,include=$("#secrets").checked;
  $("#vault").hidden=!["backup","sqlite"].includes(format);
  $("#backup-password").hidden=!include;
  $("#sqlite-vault").hidden=!include||format!=="sqlite";
  $("#vault-warning").hidden=include&&format==="sqlite";
  $("#vault-warning").textContent=include?"Conserva la password separatamente. La cifratura protegge solo le credenziali.":"Dovrai reinserire le password e ripetere OAuth.";
}
$("#save-pending").nextElementSibling.textContent=document.documentElement.lang==="en"?"Include pending jobs without running them":"Includi le attività in sospeso senza avviarle";
$("#save-active").nextElementSibling.textContent=document.documentElement.lang==="en"?"Preserve active filters, including automatic deletions":"Conserva i filtri attivi, incluse le cancellazioni automatiche";
$("#full-format").onchange=()=>{
    $("#light-options").hidden=!["backup","sqlite"].includes($("#full-format").value);
    $("#save-active").parentElement.hidden=$("#full-format").value!=="sqlite";
    $("#save-active").checked=$("#save-pending").checked=false;
  $("#secrets").checked=false;
  $("#backup-password").value=$("#export-light-key").value="";
  vaultOptions();
};
$("#secrets").onchange=vaultOptions;
$("#do-export").onclick=async()=>{
  try{
    const format=$("#full-format").value,include_credentials=["backup","sqlite"].includes(format)&&$("#secrets").checked;
    const body={format,include_credentials,pending:$("#save-pending").checked};
    if(format==="sqlite"){
      body.keep_filters=$("#save-active").checked;
    }
    if(include_credentials && format==="sqlite" && !$("#backup-password").value){
      const key=$("#export-light-key").files[0];
      if(key?.size!==32)throw Error("Seleziona credentials.key di 32 byte");
      body.light_key=btoa(String.fromCharCode(...new Uint8Array(await key.arrayBuffer())));
    }else if(include_credentials)body.password=$("#backup-password").value;
    const r=await api("__APP__/api/export",{method:"POST",body});
    $("#full-format").onchange();
    toast("Esportazione avviata #"+r.job_id);refreshBadge();
  }catch(err){toast(err.message)}
};
$("#reindex-errors").addEventListener("click", async () => { await api("__APP__/api/reindex?only_errors=true", { method: "POST" }); toast("Parti in errore rimesse in coda"); $("#idx-errors").classList.add("hidden"); setTimeout(loadIndexProgress, 1500); });
$("#reindex-all").addEventListener("click", async () => { if (confirm("Reindicizzare tutti gli allegati (OCR incluso)? Può richiedere molto tempo.")) { await api("__APP__/api/reindex", { method: "POST" }); toast("Reindicizzazione avviata"); } });

async function refreshStats() {
  try {
    const s = await api("__APP__/api/stats");
    $("#stats").textContent = `${s.emails.toLocaleString("it-IT")} email · ${fmtBytes(s.db_bytes)}` + (s.pending + s.running ? ` · indicizzazione: ${nf(s.pending + s.running)} parti in coda ›` : "");
  } catch (_) { /* ignore */ }
}

// ---------------------------------------------------------------- avvio
const polling = new Set();
async function pollOnce(task) {
  if (polling.has(task)) return;
  polling.add(task);
  try { await task(); }
  catch (error) { console.warn(error.message); }
  finally { polling.delete(task); }
}
setInterval(() => {
  if (document.hidden) return;
  pollOnce(refreshStats);
  pollOnce(refreshBadge);
  if ($("#tab-jobs").classList.contains("active")) pollOnce(loadJobs);
  if ($("#tab-export").classList.contains("active")) pollOnce(loadIndexProgress);
}, 4000);
$("#stats").addEventListener("click", () => showTab("export"));
pollOnce(refreshStats); pollOnce(refreshBadge); loadFolders(); doSearch();

function jobControls(j){
  if(j.status==="held"){
    const restart=j.params.account_id?"sync":j.params.original_type==="import_path"?"file":"";
    return `<div>${restart?`<button data-batch="restart-${restart}" data-id="${j.id}">Riavvia</button>`:""} <button data-batch="close-held" data-id="${j.id}">Chiudi attività</button></div>`;
  }
  if(j.status==="waiting")return `<div><button data-batch="preview" data-id="${j.id}">Applica filtri</button> <button data-batch="skip" data-id="${j.id}">Concludi senza filtri</button></div>`;
  if(!["running","paused"].includes(j.status)||!["light","import_path","import_archive","imap_sync","integrity"].includes(j.type))return "";
  const m=j.metrics||{};
  return `<div><button data-id="${j.id}" data-batch="${j.pause_requested?"resume":"pause"}">${j.pause_requested?"Riprendi":"Pausa"}</button> ${m.mbps||0} MB/s · ${m.eps||0} email/s · ${m.eta==null?"…":fmtEta(m.eta/60)}${m.zip_progress?`<br>ZIP · ${fmtBytes(m.zip_progress.done)} / ${fmtBytes(m.zip_progress.total)} · ${esc(m.zip_progress.file)}`:""}${m.tar_entry?`<br><small style="overflow-wrap:anywhere">TAR · ${esc(m.tar_entry)}</small>`:""}</div>`;
}
$("#jobs-table").addEventListener("click",async e=>{
  const b=e.target.closest("[data-batch]");if(!b)return;
  const mode=b.dataset.batch,base="__APP__/api/jobs/"+b.dataset.id;
  const request=(suffix,body={})=>api(base+suffix,{method:"POST",body});
  try{
    b.disabled=true;
    if(mode==="close-held"){
      if(confirm("Chiudere questa attività senza eseguirla?"))await request("/recover",{action:"close"});
    }else if(mode.startsWith("restart-")){
      const path=mode==="restart-file"?prompt("Percorso relativo nella cartella di importazione del server"):"";
      if((mode==="restart-sync"||path)&&confirm("Riavviare con deduplicazione e senza pulizia IMAP automatica?"))
        await request("/recover",{action:"restart",confirm:true,path});
    }else if(mode==="skip"){
      if(confirm("Concludere senza applicare alcun filtro?"))await request("/filters/skip");
    }else if(mode==="preview"){
      const preview=await request("/filters/preview"),dlg=document.createElement("dialog");
      dlg.innerHTML='<h2>Anteprima filtri</h2><p>Ogni email è contata solo nel primo filtro corrispondente.</p>';
      for(const row of preview.items){
        const line=document.createElement("p");
        line.textContent=row.name+" · "+row.count+" email — "+(row.actions.map(a=>a.label+(a.detail?" · "+a.detail:"")).join(" → ")||"Nessuna azione");
        dlg.append(line);
      }
      const danger=preview.items.some(x=>x.count&&x.actions.some(a=>["adel","del"].includes(a.type)));
      dlg.insertAdjacentHTML("beforeend",(danger?"<p><b>Attenzione! Sono previste cancellazioni anche irreversibili.</b></p>":"")+'<button class="primary">Conferma azioni</button> <button>Annulla</button>');
      const [ok,no]=dlg.querySelectorAll("button");no.onclick=()=>dlg.close();
      dlg.onclose=()=>dlg.remove();
      ok.onclick=async()=>{ok.disabled=true;try{await request("/filters/apply",{token:preview.token});loadJobs()}catch(err){toast(err.message)}finally{dlg.close()}};
      document.body.append(dlg);dlg.showModal();
    }else await request("/pause",{pause:mode==="pause"});
    loadJobs();
  }catch(err){toast(err.message,8000)}finally{b.disabled=false}
});
let microsoftSettings={};
api("__APP__/api/config").then(config=>{microsoftSettings=config;authHint()}).catch(()=>{});
function authHint(){
  const f=$("#acc-form"),auth=f.auth_type.value;
  $("#cert-field").hidden=auth!=="external";
  $("#auth-info").innerHTML=auth==="external"?"Indica la password del certificato.":auth==="oauth2_ms"?
    "Non serve una password. Dopo il salvataggio autorizza Microsoft e, se il browser si ferma su localhost, incolla l’URL completo con il codice.":
    f.provider.value==="gmail"&&auth==="password"?'<a href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener">Genera una password per le app Gmail</a>':"";
  const note=$("#auth-info"),en=document.documentElement.lang==="en";
  if(auth==="oauth2_ms" && microsoftSettings.ms_tenant){
    note.textContent=(en?"No password required. Authorize Microsoft after saving.":"Password non necessaria. Autorizza Microsoft dopo il salvataggio.")+" ("+microsoftSettings.ms_tenant+")";
    if(/^https:\/\/localhost\/?$/i.test(microsoftSettings.ms_redirect_uri))
      note.append(en?" Paste the full localhost URL including the code.":" Incolla l’URL completo di localhost con il codice.");
  }
  if(auth==="scram")note.append(en?"SCRAM-SHA-256 requires compatible credentials and server support.":"SCRAM-SHA-256 richiede credenziali compatibili e il supporto del server.");
  if(f.security.value==="none")note.append(en?" Warning: no encryption for mail or normal passwords.":" Attenzione, posta e password normali viaggiano in chiaro.");
}
$("#acc-form").onchange=authHint;
$("#acc-form").onreset=()=>setTimeout(authHint);
authHint();
$("#discover").onclick=async()=>{
  const f=$("#acc-form"),box=$("#detected");
  box.textContent="Ricerca…";
  try{
    const address=f.username.value.trim(),domain=address.split("@")[1];
    const results=await api("__APP__/api/accounts/discover",{method:"POST",body:{domain,host:f.host.value.trim()}});
    box.replaceChildren();
    if(!results.length)box.textContent=document.documentElement.lang==="en"?"No verified IMAP settings":"Nessuna configurazione IMAP verificata";
    for(const r of results){
      const b=document.createElement("button");b.type="button";b.textContent=r.host+" · "+r.port+" · "+r.security+" ("+r.source+")";
      const methods=[...f.auth_type.options].filter(o=>r.auth.includes(o.value));
      b.textContent+=" · "+methods.map(o=>o.textContent).join(", ");
      b.onclick=()=>{
        f.username.value=r.localpart?address.split("@")[0]:address;
        f.tls_verify.checked=true;
        f.host.value=r.host;f.port.value=r.port;f.security.value=r.security;
        f.provider.value=r.host==="outlook.office365.com"?"office365":r.host==="imap.gmail.com"?"gmail":"generic";
        if(!r.auth.includes(f.auth_type.value)&&methods.length)f.auth_type.value=methods[0].value;
        authHint();
      };
      box.append(b);
    }
  }catch(e){box.textContent=e.message}
};

$("#integrity").onclick=async()=>{
  try{await api("__APP__/api/integrity",{method:"POST"});showTab("jobs")}
  catch(e){toast(e.message)}
};

// Protection settings and persistent job warnings
;(()=>{
  const en=document.documentElement.lang==="en",t=(it,eng)=>en?eng:it;
  const path="__APP__/api/protection";
  const banner=document.createElement("details");
  banner.style.cssText="padding:5px 12px;border-left:5px solid #d99000;overflow-wrap:anywhere";
  banner.hidden=true;
  const summary=document.createElement("summary"), alerts=document.createElement("div");
  banner.append(summary,alerts);
  document.querySelector("header").after(banner);
  const panel=document.createElement("details"), title=document.createElement("summary");
  title.textContent=t("Protezione dati e pianificazione","Data protection and schedules");
  const form=document.createElement("form");
  form.style.cssText="display:flex;flex-wrap:wrap;gap:12px;align-items:end;padding:12px 0";
  const hint=document.createElement("p");
  hint.textContent=t("Intervalli in ore, 0 disattiva. Il primo controllo o backup parte entro un ciclo. I backup automatici escludono le credenziali. La rotazione elimina solo le vecchie copie automatiche dopo la verifica della nuova.","Intervals in hours, 0 disables. The first run starts on the next cycle. Automatic backups exclude credentials. Only older automatic copies are removed after the new copy passes verification.");
  const fields={backup:t("Backup ogni (ore)","Backup interval (hours)"),keep:t("Copie da tenere","Copies to keep"),verify:t("Verifica SHA-256 ogni (ore)","SHA-256 interval (hours)"),reserve:t("Spazio minimo (MiB)","Free space reserve (MiB)")};
  for(const [name,text] of Object.entries(fields)){
    const label=document.createElement("label"),input=document.createElement("input");
    label.textContent=text+" ";
    Object.assign(input,{type:"number",name,required:true,min:name==="keep"?1:0,max:1000000});
    input.style.width="8em";label.append(input);form.append(label);
  }
  const save=document.createElement("button"),status=document.createElement("output");
  save.textContent=t("Salva","Save");save.disabled=true;
  form.append(save,status);panel.append(title,hint,form);
  document.querySelector("#tab-export").prepend(panel);
  // The deletion limit belongs with the accounts: it guards server cleanup and automatic filters.
  const limitForm=document.createElement("form"),limitLabel=document.createElement("label"),limitInput=document.createElement("input");
  const limitSave=document.createElement("button"),limitStatus=document.createElement("output"),limitHint=document.createElement("p");
  limitForm.id="deletion-limit";
  limitForm.style.cssText="display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:12px 0";
  limitLabel.textContent=t("Massimo email da cancellare per volta","Maximum messages deleted at a time")+" ";
  Object.assign(limitInput,{type:"number",name:"limit",required:true,min:1,max:1000000});
  limitInput.style.width="8em";limitLabel.append(limitInput);
  limitSave.textContent=t("Salva","Save");limitSave.disabled=true;
  limitHint.className="hint";limitHint.style.cssText="flex-basis:100%;margin:0";
  limitHint.textContent=t("Protezione valida per tutti gli account. Se le email da togliere dal server sono di più, la pulizia si ferma. I filtri automatici che cancellano attendono la tua conferma.","Safety limit for all accounts. If more messages would be removed from the server, cleanup stops. Automatic filters that delete wait for your confirmation.");
  limitForm.append(limitLabel,limitSave,limitStatus,limitHint);
  document.querySelector("#acc-table").after(limitForm);
  // Both forms save the same settings object: change only the submitted values.
  async function store(changes){
    const now=await api(path),body={limit:now.limit};
    for(const key in fields)body[key]=now[key];
    await api(path,{method:"POST",body:Object.assign(body,changes)});
  }
  async function refresh(){
    try{
      const data=await api(path);
      if(save.disabled){
        for(const key in fields)form.elements.namedItem(key).value=data[key];
        limitInput.value=data.limit;
        save.disabled=limitSave.disabled=false;
      }
      banner.hidden=!data.low&&!data.alerts.length;
      summary.textContent=(data.low?t("Spazio insufficiente. ","Low disk space. "):"")+t("Attività da verificare","Jobs to review")+" ("+data.alerts.length+")";
      alerts.textContent=data.alerts.map(a=>"#"+a.id+" "+a.type).join(" · ");
    }catch(e){status.textContent=e.message}
  }
  form.onsubmit=async e=>{
    e.preventDefault();
    try{
      await store(Object.fromEntries([...new FormData(form)].map(([k,v])=>[k,Number(v)])));status.textContent=t("Salvato","Saved");refresh();
    }catch(e){status.textContent=e.message}
  };
  limitForm.onsubmit=async e=>{
    e.preventDefault();
    try{
      await store({limit:Number(limitInput.value)});limitStatus.textContent=t("Salvato","Saved");
    }catch(e){limitStatus.textContent=e.message}
  };
  refresh();setInterval(refresh,60000);
})();

const dual=(it,en)=>document.documentElement.lang==="en"?en:it;
function control(host,name,fn){
  const b=document.createElement("button");
  b.type="button";b.textContent=name;
  b.onclick=async()=>{b.disabled=true;try{await fn()}catch(err){alert(err.message)}finally{b.disabled=false}};
  host.append(b);
  return b;
}
const groupToggle=control($("#search-form"),dual("Conversazioni","Conversations"),()=>{
  state.grouped=!state.grouped;state.page=1;
  groupToggle.textContent=(state.grouped?"✓ ":"")+dual("Conversazioni","Conversations");
  groupToggle.setAttribute("aria-pressed",String(state.grouped));
  return doSearch();
});
function stripWarning(){
  return dual("L’EML locale cambia per sempre. Le firme possono perdere validità. Il testo resta. Continuare?","The local EML changes permanently. Signatures can break. The body remains. Continue?");
}
function reviewPlan(rows,title,summary,run){
  if(!rows.length)return toast(dual("Nessuna corrispondenza","No matches"));
  const dlg=document.createElement("dialog");
  dlg.style.cssText="max-width:min(850px,93vw);max-height:85vh;color:CanvasText;background:Canvas;border:1px solid;border-radius:10px;padding:20px;overflow:auto";
  document.body.append(dlg);dlg.onclose=()=>dlg.remove();
  const heading=document.createElement("h3"),body=document.createElement("div"),status=document.createElement("p");
  heading.textContent=title;dlg.append(heading,status,body);
  const picked=new Set(rows);
  let page=0,stopped=false,busy=false;
  const refresh=()=>{status.textContent=summary(picked)+" · "+(page+1)+" / "+Math.ceil(rows.length/30)};
  const render=()=>{
    body.replaceChildren();refresh();
    for(const row of rows.slice(page*30,page*30+30)){
      const line=document.createElement("label"),cb=document.createElement("input");
      line.style.cssText="display:block;overflow-wrap:anywhere;padding:4px";
      cb.type="checkbox";cb.checked=picked.has(row);
      cb.onchange=()=>{cb.checked?picked.add(row):picked.delete(row);refresh()};
      line.append(cb," "+row.text);body.append(line);
    }
  };
  control(dlg,"←",()=>{if(page>0)page--;render()});
  control(dlg,"→",()=>{if((page+1)*30<rows.length)page++;render()});
  control(dlg,dual("Tutti","All"),()=>{rows.forEach(x=>picked.add(x));render()});
  control(dlg,dual("Nessuno","None"),()=>{picked.clear();render()});
  control(dlg,dual("Procedi…","Proceed…"),async()=>{
    if(!picked.size)return;
    busy=true;
    for(const b of dlg.querySelectorAll("input,button"))b.disabled=true;
    stop.disabled=false;
    try{
      await run([...picked],msg=>{status.textContent=msg;return stopped});
    }finally{busy=false;dlg.close()}
  });
  const stop=control(dlg,dual("Annulla","Cancel"),()=>{stopped=true;if(!busy)dlg.close()});
  dlg.oncancel=e=>{if(busy){e.preventDefault();stopped=true}};
  render();dlg.showModal();
}
async function bulkAttachments(sel){
  const files=[];
  const selected=sel.email_ids;
  const base=sel.search||{};
  setBusy(true);
  try{
    for(let i=0;;i+=250){
      const params=selected?{subset:selected.slice(i,i+250)}:{...base,page:1+i/250};
      const r=await api("__APP__/api/search?count=0",{method:"POST",body:{...params,sort:"date",size:250,attachment_preview:true}});
      for(const row of r.items)for(const p of row.parts||[]){
        files.push({...p,email_id:row.id,text:"#"+row.id+" · "+row.subject+" · "+(p.filename||p.path)+" · "+fmtBytes(p.size)});
      }
      if(selected?i+250>=selected.length:r.items.length<250)break;
    }
  }finally{setBusy(false)}
  reviewPlan(files,dual("Allegati da rimuovere","Attachments to remove"),
    set=>set.size+" / "+files.length+" · "+fmtBytes([...set].reduce((n,x)=>n+Number(x.size),0)),
    async(picked,progress)=>{
      const groups=new Map();
      for(const p of picked){
        if(!groups.has(p.email_id))groups.set(p.email_id,{email_id:p.email_id,raw_sha256:p.raw_sha256,paths:new Set()});
        groups.get(p.email_id).paths.add(p.path);
      }
      if(!confirm(picked.length+dual(" allegati in "," attachments in ")+groups.size+" email\n"+stripWarning()))return;
      let done=0;
      try{
        for(const row of groups.values()){
          if(progress(done+" / "+groups.size))break;
          await api("__APP__/api/remove-attachment",{method:"POST",body:{...row,paths:[...row.paths]}});
          done++;
        }
      }finally{countKey=null;doSearch();toast(dual("Email modificate ","Changed messages ")+done+" / "+groups.size)}
    });
}
async function globalDuplicates(){
  const mode=Number(prompt(dual("Conserva in ogni gruppo\n1 · Più grande\n2 · Più allegati\n3 · Più recente\n4 · Più vecchia","Keep in each group\n1 · Largest\n2 · Most attachments\n3 · Newest\n4 · Oldest"),"1"));
  if(![1,2,3,4].includes(mode))return;
  const rows=await api("__APP__/api/duplicate-plan",{method:"POST",body:{mode}});
  for(const row of rows)row.text=dual("Conserva #","Keep #")+row.keeper+dual(" · Elimina #"," · Delete #")+row.id+" · "+fmtBytes(row.raw_size)+" · "+row.subject;
  reviewPlan(rows,dual("Duplicati locali · le copie possono differire","Local duplicates · copies may differ"),
    set=>set.size+dual(" copie in "," copies in ")+new Set([...set].map(r=>r.keeper)).size+dual(" gruppi"," groups"),
    picked=>openArchiveDelete({email_ids:picked.map(r=>r.id)}));
}
async function chooseCopies(row){
  const mode=prompt(dual("Conserva una copia nel gruppo\n1 · Più grande\n2 · Più allegati\n3 · Più recente\n4 · Più vecchia","Keep one copy in group\n1 · Largest\n2 · Most attachments\n3 · Newest\n4 · Oldest"),"1");
  if(!["1","2","3","4"].includes(mode))return;
  const items=[];
  for(let page=1;items.length<row.copies;page++){
    const r=await api("__APP__/api/search?count=0",{method:"POST",body:{adv:[{field:"duplicate_of",value:String(row.anchor)}],sort:"date",dir:mode==="4"?"asc":"desc",page,size:500}});
    if(!r.items.length)break;
    items.push(...r.items);
  }
  if(items.length!==Number(row.copies)||new Set(items.map(x=>x.id)).size!==items.length)throw Error(dual("Aggiorna l’elenco","Refresh the list"));
  if(+mode<=2)items.sort((a,b)=>(mode==="2"?b.attachment_count-a.attachment_count:0)||b.raw_size-a.raw_size);
  const keep=items.shift();
  if(!confirm(dual("Le copie possono avere contenuti diversi. Conservo","Copies may differ. Keeping")+" #"+keep.id+" · "+keep.subject+" · "+keep.date+" · "+fmtBytes(keep.raw_size)+"\n"+dual("Da eliminare","To delete")+" ("+items.length+")\n"+items.slice(0,20).map(x=>"#"+x.id+" · "+x.date+" · "+fmtBytes(x.raw_size)).join("\n")+(items.length>20?"\n…":"")))return;
  await openArchiveDelete({email_ids:items.map(x=>x.id)});
}
async function largeFiles(box,page){
  const rows=await api("__APP__/api/largest?page="+page);
  box.replaceChildren();
  box.append(dual("Lo spazio degli allegati condivisi resta occupato finché esistono altre copie.","Shared attachments remain while still referenced."));
  for(const row of rows.slice(0,50)){
    const el=document.createElement("div");el.className="overview-line";box.append(el);
    control(el,dual("Apri","Open"),()=>openEmail(row.email_id));
    control(el,dual("Elimina email…","Delete email…"),()=>openArchiveDelete({email_ids:[row.email_id]}));
    if(row.path)control(el,dual("Rimuovi allegato…","Remove attachment…"),async()=>{
      if(!confirm((row.filename||row.path)+" · "+fmtBytes(row.size)+"\n"+row.subject+"\n"+dual("Rimozione locale irreversibile. Il testo resta, ma l’EML cambia e le firme possono perdere validità. Continuare?","Permanent local removal. The body remains but the EML changes and signatures may become invalid. Continue?")))return;
      await api("__APP__/api/remove-attachment",{method:"POST",body:row});
      await largeFiles(box,page);countKey=null;doSearch();
    });
    el.append(fmtBytes(row.size)+" · "+(row.filename||"—")+" · "+row.subject);
  }
  if(page>1)control(box,"←",()=>largeFiles(box,page-1));
  if(rows.length>50)control(box,"→",()=>largeFiles(box,page+1));
  control(box,dual("Aggiorna","Refresh"),()=>largeFiles(box,page));
}
async function smartFolders(){
  const rows=await api("__APP__/api/smart");
  const box=$("#smart");
  box.replaceChildren();
  control(box,dual("☆ Salva ricerca","☆ Save search"),async()=>{
    if(state.trash)throw Error(dual("Esci dal cestino","Leave trash first"));
    const name=prompt(dual("Nome cartella dinamica (Gruppo/Nome)","Smart folder name (Group/Name)"))?.trim();
    if(!name)return;
    await api("__APP__/api/smart",{method:"POST",body:{name,criteria:searchParams()}});
    await smartFolders();
  });
  const previous=JSON.parse(JSON.stringify(rows));
  rows.sort((a,b)=>(a.criteria._order??Infinity)-(b.criteria._order??Infinity));
  async function save(next){
    if(new Set(next.map(x=>x.name)).size!==next.length)throw Error(dual("Nome già usato","Name already used"));
    await api("__APP__/api/smart",{method:"POST",body:{replace:next,previous}});
    await smartFolders();
  }
  const counts=[];
  function dropZone(el,target){
    el.ondragover=e=>{if(e.dataTransfer.types.includes("application/x-smart")){e.preventDefault();e.stopPropagation()}};
    el.ondrop=async e=>{
      const from=e.dataTransfer.getData("application/x-smart");if(!from)return;
      e.preventDefault();e.stopPropagation();
      if(target===from||target.startsWith(from+"/"))return;
      const to=(target?target+"/":"")+from.split("/").pop();
      if(to===from||!confirm(from+" → "+to+"?"))return;
      try{await save(rows.map(x=>x.name===from||x.name.startsWith(from+"/")?{...x,name:to+x.name.slice(from.length)}:x))}
      catch(err){toast(err.message)}
    };
  }
  dropZone(box.firstElementChild,"");
  const parents=new Map([["",box]]);
  function parent(path){
    if(!parents.has(path)){
      const d=document.createElement("details");d.open=true;
      const title=document.createElement("summary");title.textContent=path.split("/").pop();
      dropZone(title,path);
      d.append(title);d.style.marginLeft="8px";
      parent(path.split("/").slice(0,-1).join("/")).append(d);parents.set(path,d);
    }
    return parents.get(path);
  }
  for(const [i,row] of rows.entries()){
    const line=document.createElement("div");
    const parts=row.name.split("/"),name=parts.pop();
    parent(parts.join("/")).append(line);
    const entry=control(line,"★ "+name,()=>{state.selected.clear();applyCriteria(row.criteria)});
    entry.draggable=true;entry.title=dual("Trascina su una cartella o su Salva ricerca per tornare alla radice","Drop onto a folder or Save search to move to root");
    entry.ondragstart=e=>{e.stopPropagation();e.dataTransfer.setData("application/x-smart",row.name)};
    dropZone(entry,row.name);
    counts.push(async()=>{
      if(!entry.isConnected)return;
      try{const r=await api("__APP__/api/search/count",{method:"POST",body:row.criteria});entry.textContent="★ "+name+" ("+r.total+")"}catch{entry.textContent="★ "+name+" (?)"}
    });
    const tools=document.createElement("details");
    const label=document.createElement("summary");label.textContent=dual("Conteggio e modifica","Count and edit");tools.append(label);line.append(tools);
    tools.ontoggle=async()=>{
      if(!tools.open)return;
      try{const r=await api("__APP__/api/search/count",{method:"POST",body:row.criteria});label.textContent=r.total+dual(" email · Modifica"," messages · Edit")}
      catch(e){label.textContent=e.message}
    };
    for(const delta of [-1,1])if(rows[i+delta]){
      control(tools,delta<0?"↑":"↓",()=>{
        const next=rows.slice();next.splice(i,1);next.splice(i+delta,0,row);return save(next);
      });
    }
    control(tools,dual("Rinomina","Rename"),()=>{
      const key=prompt(dual("Percorso, es. Lavoro/Fatture","Path, e.g. Work/Invoices"),row.name)?.trim();
      if(key)return save(rows.map(x=>x===row||x.name.startsWith(row.name+"/")?{...x,name:key+x.name.slice(row.name.length)}:x));
    });
    control(tools,dual("Usa ricerca corrente","Use current search"),()=>{
      if(!state.trash&&confirm(dual("Sostituire i criteri di ","Replace criteria for ")+row.name+"?"))return save(rows.map(x=>x===row?{...x,criteria:searchParams()}:x));
    });
    control(tools,"×",()=>{if(confirm(dual("Rimuovere ","Remove ")+row.name+"?"))return save(rows.filter(x=>x!==row))});
  }
  let pending=false;
  async function refreshCounts(){
    if(pending||!box.isConnected||document.hidden)return;
    pending=true;
    try{for(const fn of counts)await fn()}finally{pending=false}
  }
  clearInterval(smartFolders.timer);
  smartFolders.timer=setInterval(refreshCounts,300000);
  refreshCounts();
}
async function restoreMessages(sel){
  const accounts=await api("__APP__/api/accounts");
  const {count}=await api("__APP__/api/archive/count",{method:"POST",body:sel});
  if(!count || !accounts.length)throw Error(dual("Seleziona email e configura un account","Select mail and configure an account"));
  const choice=prompt(dual("ID account IMAP di destinazione","Destination IMAP account ID")+"\n"+accounts.map(a=>a.id+" · "+a.name+" ("+a.username+")").join("\n"));
  if(!choice)return;
  const account=accounts.find(a=>a.id===Number(choice));
  if(!account)throw Error(dual("Account non trovato","Account not found"));
  const folder=prompt(dual("Cartella IMAP da creare o usare. Aggiungi /* per ricreare le cartelle dell’archivio al suo interno.","IMAP mailbox to use or create. Append /* to recreate archive folders inside it."),"INBOX")?.trim();
  if(!folder)return;
  const tree=folder.endsWith("/*");
  const original=tree&&confirm(dual("Usare i percorsi IMAP di origine? Annulla per usare le cartelle locali.","Use source IMAP paths? Cancel to use local folders."));
  const tolerant=confirm(dual("Riconoscere anche copie con lo stesso Message-ID e sole differenze di trasporto o fine riga? Annulla per il confronto esatto.","Also recognize copies with the same Message-ID and only transport or line-ending changes? Cancel for exact comparison."));
  if(!confirm(dual("Copiare su IMAP con la data originale? Il provider potrebbe riscrivere i messaggi.","Copy to IMAP with original date? Providers may rewrite messages.")+"\n"+count+" → "+account.name+" ("+account.username+") / "+folder))return;
  await api("__APP__/api/restore-imap",{method:"POST",body:{...sel,account_id:account.id,tree,original,tolerant,folder:tree?folder.slice(0,-2):folder}});
  showTab("jobs");
}
for(const menu of [$("#act-sel"),$("#act-all")]){
  if(menu)menu.add(new Option(dual("Rimuovi allegati…","Remove attachments…"),"strip"));
  if(menu)menu.add(new Option(dual("Ripristina su IMAP…","Restore to IMAP…"),"restore"));
}
smartFolders().catch(e=>$("#smart").textContent=e.message);
;(()=>{
  const t=(it,en)=>document.documentElement.lang==="en"?en:it;
  const panel=$("#tab-overview");
  const count=n=>Number(n).toLocaleString();
  const button=(name,fn)=>{const b=document.createElement("button");b.textContent=name;b.onclick=fn;return b};
  function inspect(id){
    showTab("search");
    $("#q").value="";$("#q-regex").checked=false;
    $$("#adv input").forEach(i=>i.type==="checkbox"?i.checked=false:i.value="");
    $$("#adv-fields select[data-op]").forEach(s=>s.value="AND");
    selectFolder("",false);
    state.selected.clear();state.page=1;countKey=null;
    $('#adv').classList.remove("hidden");
    $('[data-field="duplicate_of"]').value=id;
    doSearch();
  }
  async function duplicates(box,page){
    box.textContent=t("Ricerca in corso…","Searching…");
    try{
      const data=await api("__APP__/api/duplicates?page="+page);
      box.replaceChildren();
      box.append(t("Stesso Message-ID e mittente. Confronta le versioni prima di scegliere le copie da eliminare dall’archivio. Una mail in più cartelle conta una volta.","Same Message-ID and sender. Compare versions before selecting copies for local deletion. A message in several folders counts once."));
      const list=document.createElement("div");
      box.append(list);
      if(!data.length)list.textContent=t("Nessun gruppo trovato.","No groups found.");
      if(data.length)control(box,dual("Tutti i gruppi…","All groups…"),globalDuplicates);
      for(const row of data.slice(0,25)){
        const line=document.createElement("div");
        line.className="overview-line";
        line.append(button(t("Confronta","Review"),()=>inspect(row.anchor)),
          count(row.copies)+t(" copie"," copies")+" · "+row.variants+t(" versioni SHA-256"," SHA-256 variants")+" · "+fmtBytes(row.bytes)+" · "+(row.from_addr||"—")+" · "+(row.subject||"—"));
        control(line,dual("Scegli automaticamente…","Auto-select…"),()=>chooseCopies(row));
        list.append(line);
      }
      if(page>1)box.append(button("←",()=>duplicates(box,page-1)));
      box.append(" "+page+" ");
      if(data.length>25)box.append(button("→",()=>duplicates(box,page+1)));
    }catch(e){box.textContent=e.message}
  }
  async function overview(){
    panel.textContent=t("Calcolo in corso…","Calculating…");
    try{
      const [d,stats]=await Promise.all([api("__APP__/api/overview"),api("__APP__/api/stats")]);
      panel.innerHTML='<div class="overview-grid"></div><div class="card timeline"></div><div class="card sources"></div><div class="card copies"></div>';
      function add(parent,tag,text){
        const e=document.createElement(tag);e.textContent=text;parent.append(e);return e;
      }
      for(const [label,value] of [[t("Messaggi attivi","Active messages"),count(d.messages)],[t("Dimensione EML","Original EML size"),fmtBytes(d.bytes)],[t("Database e indici","Database and indexes"),fmtBytes(stats.db_bytes)],[t("Risparmio stimato da allegati condivisi","Estimated savings from shared attachments"),fmtBytes(d.saved)]]){
        const card=add(panel.querySelector(".overview-grid"),"div",label);card.className="card";add(card,"strong",value);
      }
      const trend=panel.querySelector(".timeline"),sources=panel.querySelector(".sources"),box=panel.querySelector(".copies");
      add(trend,"h3",t("Ultimi 12 mesi con messaggi · data email","Last 12 active months · message date"));
      const max=Math.max(1,...d.months.map(x=>+x.messages));
      for(const m of d.months){
        const line=add(trend,"div",m.period);line.className="overview-line";
        const bar=add(line,"progress","");bar.max=max;bar.value=m.messages;line.append(count(m.messages));
      }
      add(sources,"h3",t("Account IMAP · messaggi distinti e dimensione EML","IMAP accounts · distinct messages and EML size"));
      if(!d.accounts.length)add(sources,"p",t("Nessun account configurato.","No accounts configured."));
      for(const a of d.accounts)add(sources,"p",a.name+" · "+count(a.messages)+" · "+fmtBytes(a.bytes));
      const large=add(panel,"div","");large.className="card";
      control(large,t("Allegati più grandi","Largest attachments"),()=>largeFiles(large,1));
      add(box,"h3",t("Possibili duplicati","Possible duplicates"));
      const results=add(box,"div","");
      results.append(button(t("Cerca duplicati","Find duplicates"),()=>duplicates(results,1)));
    }catch(e){panel.textContent=e.message}
  }
  $('[data-tab="overview"]').addEventListener("click",overview);
  if(panel.classList.contains("active")) overview();
})();
;(()=>{
  const project="mailarchiver-server";
  const version=$(".brand").textContent.match(/\d+\.\d+\.\d+/)[0];
  const key=project+".check";
  const note=document.createElement("span");
  const check=async()=>{
    note.textContent="…";
    try{
      const response=await fetch("https://api.github.com/repos/renzodambrosi/"+project+"/releases/latest",
        {credentials:"omit",referrerPolicy:"no-referrer",signal:AbortSignal.timeout(15000)});
      if(!response.ok)throw Error(String(response.status));
      const tag=(await response.json()).tag_name;
      if(!/^v\d+\.\d+\.\d+$/.test(tag))throw Error("version");
      const latest=tag.slice(1).split(".").map(Number),current=version.split(".").map(Number);
      const idx=latest.findIndex((v,i)=>v!==current[i]);
      const link=document.createElement("a");
      link.href="https://github.com/renzodambrosi/"+project+"/releases/tag/"+tag;
      link.rel="noreferrer";link.target="_blank";
      link.textContent=(idx>=0 && latest[idx]>current[idx]?dual("Aggiornamento disponibile ","Update available "):dual("Ultima release ","Latest release "))+tag;
      note.replaceChildren(link);
      const release="https://github.com/renzodambrosi/"+project+"/releases/download/"+tag+"/";
      const names=project.endsWith("server")?[project+"-"+tag.slice(1)+".tar.gz"]:["MailArchiver-Light-"+tag.slice(1)+"-windows-x86_64.zip","MailArchiver-Light-"+tag.slice(1)+"-linux-x86_64.tar.gz","mailarchiver-light_"+tag.slice(1)+"-1_amd64.deb","mailarchiver-light-"+tag.slice(1)+"-1.x86_64.rpm"];
      for(const name of [...names,"SHA256SUMS","SHA256SUMS.asc"]){
        const a=document.createElement("a");a.href=release+name;a.textContent=name;a.rel="noreferrer";a.target="_blank";
        note.append(document.createElement("br"),a);
      }
      if(idx>=0&&latest[idx]>current[idx]&&!$("#admin-link")?.hidden){
        control(note,dual("Richiedi aggiornamento firmato","Request signed upgrade"),async()=>{
          if(!confirm(tag+"\n"+dual("Richiede il programma di aggiornamento configurato sul computer. Procedere?","Requires the host updater to be configured. Proceed?")))return;
          const result=await api("__APP__/manage/update-request",{method:"POST",body:{version:tag.slice(1)}});
          note.append(document.createElement("br"),dual("Richiesta salvata in ","Request saved in ")+result.path);
        });
      }
      localStorage.setItem(key+".last",Date.now());
      if(idx>=0 && latest[idx]>current[idx])toast(link.textContent,8000);
    }catch(e){note.textContent=dual("Verifica non riuscita","Check failed")}
  };
  const host=document.createElement("div");host.className="card";
  const label=document.createElement("label"),auto=document.createElement("input");
  auto.type="checkbox";
  label.append(auto,dual(" Controllo giornaliero su GitHub"," Daily check on GitHub"));
  control(host,dual("Verifica aggiornamenti","Check for updates"),check);
  host.append(" ",label," ",note);
  const panel=$("#tab-overview");
  const place=()=>{if(panel.querySelector(".overview-grid")&&!host.isConnected)panel.append(host)};
  new MutationObserver(place).observe(panel,{childList:true});
  place();
  auto.checked=localStorage.getItem(key)==="1";
  auto.onchange=()=>{localStorage.setItem(key,auto.checked?"1":"0");if(auto.checked)check()};
  function scheduled(){if(auto.checked && Date.now()-Number(localStorage.getItem(key+".last")||0)>86400000)check()}
  scheduled();setInterval(scheduled,3600000);
})();
