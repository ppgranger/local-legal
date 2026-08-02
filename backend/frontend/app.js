const WEB = '__internet__';
const LEGALREF = '__legalref__';
let affaires = [];
let selected = new Set();
let messages = [];          // messages de la conversation courante {role, content, sources?}
let conversations = [];     // résumés (id, title, updated_at…)
let currentConvId = null;   // conversation ouverte (null = nouvelle, pas encore sauvée)
let openCtx = null;
let busy = false;

/* ---------- data ---------- */
async function loadAffaires(){
  const res = await fetch('/affaires');
  affaires = (await res.json()).affaires;
  selected = new Set([...selected].filter(id => id === WEB || id.startsWith(LEGALREF) || affaires.some(a => a.id === id)));
}

/* ---------- Légifrance : bases sélectionnables ----------
   Le référentiel expose ~170 bases (6 fonds de jurisprudence + tous les codes).
   Une liste déroulante native est inutilisable à cette taille : on ouvre un
   panneau avec un champ de recherche, et on ne rend que ce qui correspond. */
const legalrefLabels = { [LEGALREF]: 'Tout Légifrance' };  // valeur de scope -> libellé lisible
let legalrefBases = { jurisprudence: [], codes: [] };      // dernier catalogue connu

async function loadLegalrefBases(){
  let data = { jurisprudence: [], codes: [] };
  try { data = await (await fetch('/legalref/bases')).json(); } catch(e){ /* service absent */ }
  // « Connecté » = le service a répondu avec au moins une base interrogeable.
  const available = !!((data.jurisprudence && data.jurisprudence.length) || (data.codes && data.codes.length));
  document.getElementById('legalref-section').hidden = !available;
  if(!available){
    // Service déconnecté : on masque la section ET on retire tout scope Légifrance
    // resté sélectionné (sinon un grounding fantôme partirait vers un service absent).
    legalrefBases = { jurisprudence: [], codes: [] };
    closeLegalrefPicker();
    const scopes = [...selected].filter(x => x.startsWith(LEGALREF));
    scopes.forEach(x => selected.delete(x));
    if(scopes.length) renderSidebar();
    return;
  }
  // Le catalogue est seulement mémorisé : la liste n'est rendue qu'à l'ouverture
  // du panneau et à chaque frappe, donc le poll ne peut plus toucher au DOM
  // pendant que l'utilisateur cherche.
  legalrefBases = data;
  data.jurisprudence.forEach(b => { legalrefLabels[`${LEGALREF}|fond|${b.key}`] = b.label; });
  data.codes.forEach(c => { legalrefLabels[`${LEGALREF}|code|${c}`] = c; });
}

function legalrefScopeLabel(value){
  if(legalrefLabels[value]) return legalrefLabels[value];
  const p = value.split('|');                       // fallback si base plus listée
  return p.length === 3 ? p[2] : 'Légifrance';
}

/* Recherche insensible à la casse ET aux accents : « penal » doit trouver
   « Code pénal », sinon le champ est inutilisable au clavier. */
function legalrefFold(s){
  return s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

function renderLegalrefResults(){
  const q = legalrefFold(document.getElementById('legalref-search').value.trim());
  const box = document.getElementById('legalref-results');
  const match = label => !q || legalrefFold(label).includes(q);
  const rows = [];

  const row = (value, label, meta) => {
    const on = selected.has(value);
    rows.push(`<div class="lr-opt${on ? ' on' : ''}" data-value="${escapeHtml(value)}" role="option" aria-selected="${on}">
      <span class="lr-opt-l">${escapeHtml(label)}</span>
      ${meta ? `<span class="lr-opt-m">${escapeHtml(meta)}</span>` : ''}
    </div>`);
  };
  const group = title => rows.push(`<div class="lr-grp">${title}</div>`);

  if(match('Tout Légifrance')) { group('Tout'); row(LEGALREF, 'Tout Légifrance', 'codes + jurisprudence'); }

  const juris = (legalrefBases.jurisprudence || []).filter(b => match(b.label));
  if(juris.length){
    group('Jurisprudence');
    juris.forEach(b => row(`${LEGALREF}|fond|${b.key}`, b.label,
      b.count ? `${b.count.toLocaleString('fr-FR')} décisions` : ''));
  }
  const codes = (legalrefBases.codes || []).filter(c => match(c));
  if(codes.length){
    group(`Codes${q ? '' : ` · ${codes.length}`}`);
    codes.forEach(c => row(`${LEGALREF}|code|${c}`, c, ''));
  }
  box.innerHTML = rows.length ? rows.join('')
    : `<div class="lr-empty">Aucune base ne correspond à « ${escapeHtml(document.getElementById('legalref-search').value.trim())} ».</div>`;

  box.querySelectorAll('.lr-opt').forEach(el => {
    el.onclick = () => {
      const v = el.dataset.value;
      selected.has(v) ? selected.delete(v) : selected.add(v);
      renderSidebar();
      renderLegalrefResults();     // reflète l'état coché sans refermer : ajouts en série
    };
  });
}

function openLegalrefPicker(){
  document.getElementById('legalref-picker').hidden = false;
  document.getElementById('legalref-open').classList.add('on');
  const s = document.getElementById('legalref-search');
  s.value = '';
  renderLegalrefResults();
  s.focus();
}
function closeLegalrefPicker(){
  document.getElementById('legalref-picker').hidden = true;
  document.getElementById('legalref-open').classList.remove('on');
}
function toggleLegalrefPicker(){
  document.getElementById('legalref-picker').hidden ? openLegalrefPicker() : closeLegalrefPicker();
}

/* ---------- conversations ---------- */
async function loadConversations(){
  conversations = (await (await fetch('/conversations')).json()).conversations;
}
function renderConversations(){
  const list = document.getElementById('conv-list');
  if(!conversations.length){ list.innerHTML = '<div class="side-empty">Aucune conversation.</div>'; return; }
  list.innerHTML = '';
  conversations.forEach(c => {
    const el = document.createElement('div');
    el.className = 'conv-item' + (c.id === currentConvId ? ' on' : '');
    el.innerHTML = `<span class="ct">${escapeHtml(c.title)}</span>
      <button class="cbtn" data-ren title="Renommer">✎</button>
      <button class="cbtn" data-del title="Supprimer">✕</button>`;
    el.onclick = (e) => { if(!e.target.closest('.cbtn')) openConversation(c.id); };
    el.querySelector('[data-ren]').onclick = (e) => { e.stopPropagation(); renameConversation(c.id); };
    el.querySelector('[data-del]').onclick = (e) => { e.stopPropagation(); deleteConversation(c.id); };
    list.appendChild(el);
  });
}
// Source unique de l'écran d'accueil : le gabarit vit dans index.html et est
// recopié ici. Le texte était auparavant dupliqué entre les deux fichiers, et
// une modification n'avait été répercutée que d'un côté.
const WELCOME_HTML = document.getElementById('welcome')?.outerHTML || '';
function clearChatDom(){
  chatEl.innerHTML = WELCOME_HTML;
}
function renderStored(m){
  if(m.role === 'user'){ addUser(m.content); return; }
  const row = document.createElement('div'); row.className = 'row bot';
  row.innerHTML = `<div class="avatar">⚖</div><div class="bubble md"></div>`;
  row.querySelector('.bubble').innerHTML = warningBanner(m.warnings) + verdictBadge(m.verdict) + renderMarkdown(m.content) + retrievalRecap(m.probes) + sourceChips(m.sources);
  chatInner().appendChild(row);
}
function newConversation(){
  currentConvId = null; messages = [];
  clearChatDom(); showView('chat'); closeSidebar(); renderConversations();
  input.focus();
}
async function openConversation(id){
  const c = await (await fetch('/conversations/' + id)).json();
  currentConvId = c.id; messages = c.messages || [];
  selected = new Set(c.grounding || []);   // restaure le grounding de la conversation
  clearChatDom();
  if(messages.length){ const w = document.getElementById('welcome'); if(w) w.remove(); messages.forEach(renderStored); }
  chatEl.scrollTop = chatEl.scrollHeight;
  showView('chat'); closeSidebar(); renderSidebar(); renderConversations();
}
async function persistConversation(){
  const title = (messages.find(m => m.role === 'user')?.content || 'Nouvelle conversation').slice(0, 60);
  if(!currentConvId){
    const c = await (await fetch('/conversations', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title})})).json();
    currentConvId = c.id;
  }
  await fetch('/conversations/' + currentConvId, {method:'PUT', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({title, grounding:[...selected], messages})});
  await loadConversations(); renderConversations();
}
async function deleteConversation(id){
  if(!confirm('Supprimer cette conversation ?')) return;
  await fetch('/conversations/' + id, {method:'DELETE'});
  if(id === currentConvId){ currentConvId = null; messages = []; clearChatDom(); }
  await loadConversations(); renderConversations();
}
async function renameConversation(id){
  const c = conversations.find(x => x.id === id);
  const title = prompt('Renommer la conversation :', c ? c.title : '');
  if(title === null || !title.trim()) return;
  await fetch('/conversations/' + id, {method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title: title.trim()})});
  await loadConversations(); renderConversations();
}

/* ---------- sidebar grounding ---------- */
function renderLegalrefScopes(){
  const box = document.getElementById('legalref-scopes');
  const scopes = [...selected].filter(x => x.startsWith(LEGALREF));
  box.innerHTML = scopes.map(v =>
    `<span class="lr-chip" data-scope="${escapeHtml(v)}">${escapeHtml(legalrefScopeLabel(v))}<span class="lr-x">×</span></span>`
  ).join('');
  box.querySelectorAll('.lr-chip').forEach(chip => {
    chip.querySelector('.lr-x').onclick = () => { selected.delete(chip.dataset.scope); renderSidebar(); };
  });
}
function renderSidebar(){
  document.getElementById('web-toggle').classList.toggle('on', selected.has(WEB));
  renderLegalrefScopes();
  const list = document.getElementById('ground-list');
  if(!affaires.length){
    list.innerHTML = '<div class="side-empty">Aucune affaire.<br>Cliquez sur « Gérer les affaires ».</div>';
    updateGroundSub(); return;
  }
  list.innerHTML = '';
  affaires.forEach(a => {
    const el = document.createElement('div');
    el.className = 'g-item' + (selected.has(a.id) ? ' on' : '');
    const busyIdx = a.indexing && (a.indexing.state === 'indexing' || a.indexing.state === 'context');
    el.innerHTML = `<span class="g-check">✓</span><span class="g-name">${escapeHtml(a.name)}</span><span class="g-count">${busyIdx ? '⏳' : a.documents}</span>`;
    el.onclick = () => { selected.has(a.id) ? selected.delete(a.id) : selected.add(a.id); renderSidebar(); };
    list.appendChild(el);
  });
  updateGroundSub();
}
function updateGroundSub(){
  const nAff = [...selected].filter(x => x !== WEB && !x.startsWith(LEGALREF)).length;
  const nLaw = [...selected].filter(x => x.startsWith(LEGALREF)).length;
  const parts = [];
  if(nAff) parts.push(`<b>${nAff}</b> affaire${nAff>1?'s':''}`);
  if(selected.has(WEB)) parts.push('<b>internet</b>');
  // On NOMME les bases retenues : « Légifrance » seul ne dit pas où l'on cherche,
  // or c'est ce qui explique qu'une recherche ne remonte rien.
  if(nLaw){
    const noms = [...selected].filter(x => x.startsWith(LEGALREF)).map(legalrefScopeLabel);
    parts.push(noms.length <= 2
      ? noms.map(n => `<b>${escapeHtml(n)}</b>`).join(' + ')
      : `<b>${escapeHtml(noms[0])}</b> + ${noms.length - 1} bases`);
  }
  // Sans sélection, aucune recherche n'est lancée : la réponse vient du modèle
  // seul. Le dire franchement — l'ancien libellé « tout le corpus » laissait
  // croire à une réponse documentée, et à un ratissage de TOUS les dossiers.
  const sub = document.getElementById('ground-sub');
  sub.classList.toggle('warn', !parts.length);
  sub.innerHTML = parts.length
    ? 'Grounding : ' + parts.join(' + ')
    : '⚠ Aucune source — <b>modèle seul</b>';
}
document.getElementById('web-toggle').onclick = () => {
  selected.has(WEB) ? selected.delete(WEB) : selected.add(WEB); renderSidebar();
};
document.getElementById('legalref-open').onclick = (e) => { e.stopPropagation(); toggleLegalrefPicker(); };
document.getElementById('legalref-search').oninput = renderLegalrefResults;
document.getElementById('legalref-picker').onclick = (e) => e.stopPropagation();
// Fermeture au clic extérieur / à Échap — un panneau ouvert masque la liste des affaires.
document.addEventListener('click', () => closeLegalrefPicker());
document.addEventListener('keydown', (e) => { if(e.key === 'Escape') closeLegalrefPicker(); });

/* ---------- view switch ---------- */
function toggleAdmin(){
  const admin = document.getElementById('view-admin').hidden;
  showView(admin ? 'admin' : 'chat');
  closeSidebar();
}
function showView(name){
  document.getElementById('view-chat').hidden = name !== 'chat';
  document.getElementById('view-admin').hidden = name !== 'admin';
  document.getElementById('main-title').textContent = name === 'admin' ? 'Affaires' : 'Conversation';
  document.getElementById('manage-btn').innerHTML = name === 'admin' ? '←&nbsp; Retour à la conversation' : '⚙&nbsp; Gérer les affaires';
  document.getElementById('ground-sub').style.display = name === 'admin' ? 'none' : '';
  if(name === 'admin') renderAdmin();
}
function openSidebar(){ document.getElementById('sidebar').classList.add('open'); document.getElementById('scrim').classList.add('show'); }
function closeSidebar(){ document.getElementById('sidebar').classList.remove('open'); document.getElementById('scrim').classList.remove('show'); }

/* ---------- admin ---------- */
function indexStatusHtml(a){
  const s = a.indexing || {};
  if(s.state === 'indexing'){
    let t = `Indexation… fichier ${Math.min((s.done||0)+1, s.total||1)}/${s.total||1}`;
    if(s.ocr) t += ` — OCR page ${s.ocr.page}/${s.ocr.total}`;
    if(s.file) t += ` · ${s.file}`;
    return `<div class="idx"><span class="spin"></span>${escapeHtml(t)}</div>`;
  }
  if(s.state === 'context') return `<div class="idx"><span class="spin"></span>Génération de la note de contexte…</div>`;
  return '';
}
function renderAdmin(){
  const list = document.getElementById('affaires-list');
  if(!affaires.length){ list.innerHTML = '<div class="empty">Aucune affaire. Créez-en une ci-dessus en pointant vers un dossier.</div>'; return; }
  list.innerHTML = '';
  affaires.forEach(a => {
    const card = document.createElement('div');
    card.className = 'card';
    let badge = '';
    if(a.path && !a.path_exists) badge = '<span class="badge warn">dossier introuvable</span>';
    else if(a.has_context) badge = '<span class="badge ok">contexte ✓</span>';
    // Le chemin est saisi par l'utilisateur : il s'échappe comme tout le reste.
    // Un dossier peut légitimement s'appeler « Dupont <c/ Martin> » — sans
    // échappement, son nom serait interprété comme du balisage.
    const pathLine = `<div class="path">${a.path ? escapeHtml(a.path) : '— aucun dossier lié —'}</div>`;
    const filesList = (a.files && a.files.length) ? `<details class="files"><summary>${a.files.length} fichier(s) indexé(s)</summary><ul>${a.files.map(f=>`<li>${escapeHtml(f)}</li>`).join('')}</ul></details>` : '';
    const ctxBtn = a.path ? `<button class="btn sm" data-ctx="${a.id}">Contexte</button>` : '';
    const rescanBtn = a.path ? `<button class="btn sm" data-rescan="${a.id}">Rescanner</button>` : '';
    card.innerHTML = `
      <div class="top">
        <div style="min-width:0"><h3>${escapeHtml(a.name)} ${badge}</h3>${pathLine}
          <div class="meta"><span><b>${a.documents}</b> document(s)</span><span><b>${a.chunks}</b> chunk(s)</span></div>${indexStatusHtml(a)}</div>
        <div class="actions">${ctxBtn}${rescanBtn}<button class="btn sm danger" data-del="${a.id}">Supprimer</button></div>
      </div>${filesList}<div class="ctx" id="ctx-${a.id}" ${openCtx===a.id?'':'hidden'}></div>`;
    card.querySelector('[data-del]').onclick = () => deleteAffaire(a.id, a.name);
    const rb = card.querySelector('[data-rescan]'); if(rb) rb.onclick = () => rescan(a.id);
    const cb = card.querySelector('[data-ctx]'); if(cb) cb.onclick = () => toggleContext(a.id);
    list.appendChild(card);
    if(openCtx === a.id) renderContextEditor(a.id);
  });
}
async function createAffaire(){
  const name = document.getElementById('new-name').value.trim();
  const path = document.getElementById('new-path').value.trim();
  if(!name || !path){ alert('Renseignez le nom ET le chemin du dossier.'); return; }
  const res = await fetch('/affaires', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name, path}) });
  if(!res.ok){ let d=await res.text(); try{ d=JSON.parse(d).detail||d; }catch(_){} alert('Création impossible : '+d); return; }
  document.getElementById('new-name').value=''; document.getElementById('new-path').value='';
  await loadAffaires(); renderAdmin(); renderSidebar();
}
async function deleteAffaire(id, name){
  if(!confirm(`Supprimer l'affaire « ${name} » de l'index ? (les fichiers du dossier ne sont PAS supprimés)`)) return;
  await fetch('/affaires/'+id, {method:'DELETE'});
  selected.delete(id); if(openCtx===id) openCtx=null;
  await loadAffaires(); renderAdmin(); renderSidebar();
}
async function rescan(id){ await fetch('/affaires/'+id+'/rescan', {method:'POST'}); await loadAffaires(); renderAdmin(); renderSidebar(); }
function toggleContext(id){ openCtx = (openCtx===id)?null:id; renderAdmin(); }
async function renderContextEditor(id){
  const box = document.getElementById('ctx-'+id); if(!box) return;
  box.innerHTML = '<div class="hint">chargement du contexte…</div>';
  const content = ((await (await fetch('/affaires/'+id+'/context')).json()).content) || '';
  box.innerHTML = `
    <textarea id="ctxarea-${id}" placeholder="local-legal.md — note de contexte (éditable)">${escapeHtml(content)}</textarea>
    <div class="ctx-actions"><button class="btn sm primary" data-save="${id}">Enregistrer</button>
      <button class="btn sm" data-regen="${id}">Régénérer depuis les pièces</button><span class="saved" id="ctxsaved-${id}"></span></div>
    <div class="hint">Injecté comme mémoire dans les conversations groundées sur cette affaire. « Régénérer » écrase le fichier.</div>`;
  box.querySelector('[data-save]').onclick = async () => {
    await fetch('/affaires/'+id+'/context', { method:'PUT', headers:{'Content-Type':'application/json'}, body:JSON.stringify({content: document.getElementById('ctxarea-'+id).value}) });
    document.getElementById('ctxsaved-'+id).textContent = 'enregistré ✓';
  };
  box.querySelector('[data-regen]').onclick = async () => {
    const s = document.getElementById('ctxsaved-'+id); s.textContent = 'régénération…';
    const r = await fetch('/affaires/'+id+'/context/regenerate', {method:'POST'});
    if(r.ok){ document.getElementById('ctxarea-'+id).value = (await r.json()).content; s.textContent='régénéré ✓'; } else s.textContent='échec';
  };
}

/* ---------- chat (streaming) ---------- */
const chatEl = document.getElementById('chat');
const form = document.getElementById('form');
const input = document.getElementById('input');
const sendBtn = document.getElementById('send');

function chatInner(){
  let inner = chatEl.querySelector('.chat-inner');
  if(!inner){ const w=document.getElementById('welcome'); if(w) w.remove(); inner=document.createElement('div'); inner.className='chat-inner'; chatEl.appendChild(inner); }
  return inner;
}
function addUser(text){
  const row = document.createElement('div'); row.className='row user';
  row.innerHTML = `<div class="avatar">V</div><div class="bubble"></div>`;
  row.querySelector('.bubble').textContent = text;
  chatInner().appendChild(row); chatEl.scrollTop = chatEl.scrollHeight;
}

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  const message = input.value.trim();
  if(!message || busy) return;
  addUser(message);
  messages.push({role:'user', content:message});
  input.value=''; input.style.height='auto';
  busy = true; sendBtn.disabled = true;

  // bulle assistant
  const row = document.createElement('div'); row.className='row bot';
  row.innerHTML = `<div class="avatar">⚖</div><div class="bubble"><div class="status"><span class="dots"><i></i><i></i><i></i></span><span class="stxt">…</span></div></div>`;
  chatInner().appendChild(row); chatEl.scrollTop = chatEl.scrollHeight;
  const bubble = row.querySelector('.bubble');
  const setStatus = (t) => { const s=bubble.querySelector('.stxt'); if(s) s.textContent = t; };

  // Un tour complet enchaîne jusqu'à 4 passes du modèle (rédaction, vérification,
  // révision, re-vérification) et dure facilement plusieurs minutes sur un 24B
  // local. Sans temps écoulé ni bouton d'arrêt, l'attente est indiscernable d'un
  // blocage — d'où le compteur et l'abandon ci-dessous.
  const startedAt = Date.now();
  const ctrl = new AbortController();
  let stopped = false;
  const fmtDur = (s) => {
    s = Math.max(0, Math.round(s));
    return s < 60 ? `${s} s` : `${Math.floor(s/60)} min ${String(s%60).padStart(2,'0')}`;
  };

  // Suivi des étapes : le serveur annonce chaque phase avec un identifiant `step`,
  // ce qui permet de mesurer sa durée réelle et de projeter le temps restant à
  // partir des étapes qu'il reste à parcourir.
  const est = stepTimes();
  const samples = {};                 // durées mesurées sur ce tour
  let curStep = null, curStepAt = startedAt, maxPct = 0;
  // Sans révision, le tour s'arrête après `verify` ; on ajoute revise/verify2 dès
  // que le serveur les annonce, plutôt que de promettre un temps qu'on ignore.
  let plan = ['rag', 'draft', 'verify'];
  const closeStep = () => {
    if(curStep) samples[curStep] = (Date.now() - curStepAt) / 1000;
  };
  const enterStep = (step) => {
    if(step === curStep) return;
    closeStep();
    if(!plan.includes(step)) plan = plan.concat(step);   // étape non prévue (web, révision…)
    curStep = step; curStepAt = Date.now();
  };
  const projection = () => {
    const i = plan.indexOf(curStep);
    if(i < 0) return null;
    const inStep = (Date.now() - curStepAt) / 1000;
    // Une étape déjà terminée compte pour sa durée RÉELLE, jamais pour son
    // estimation : sans ça la barre reculerait à chaque changement d'étape.
    const eff = (s) => (samples[s] != null ? samples[s] : (est[s] || 0));
    const cur = Math.max(est[curStep] || 0, 1);
    const done = plan.slice(0, i).reduce((a, s) => a + eff(s), 0);
    const rest = plan.slice(i + 1).reduce((a, s) => a + eff(s), 0);
    const total = done + cur + rest;

    // Avancement DANS l'étape : approche asymptotiquement son budget sans jamais
    // l'atteindre. Strictement croissant, donc la barre ne peut ni reculer ni se
    // figer, même quand l'étape dure trois fois plus longtemps que prévu — et
    // elle n'empiète jamais sur le budget de l'étape suivante.
    const within = cur * (1 - Math.exp(-inStep / cur));
    const pct = total ? Math.min(97, ((done + within) / total) * 100) : 0;

    // Le temps restant, lui, a le droit d'AUGMENTER : c'est l'information
    // honnête quand une étape déborde. Seule la barre doit rester monotone.
    const overrun = Math.max(0, inStep - cur);
    const left = Math.max(0, cur - inStep) + rest + overrun * 0.25;
    return { pct, left };
  };
  const paintElapsed = () => {
    const el = bubble.querySelector('.el-time');
    if(el) el.textContent = fmtDur((Date.now() - startedAt) / 1000);
    const p = projection();
    const bar = bubble.querySelector('.el-fill');
    // Cliquet de sûreté : la formule est monotone, ce garde-fou couvre les cas
    // qu'elle ne prévoit pas (étape ajoutée en cours de route, horloge qui saute).
    if(p) maxPct = Math.max(maxPct, p.pct);
    if(bar && p) bar.style.width = maxPct.toFixed(1) + '%';
    const left = bubble.querySelector('.el-left');
    if(left && p) left.textContent = p.left > 3 ? `il reste ≈ ${fmtDur(p.left)}` : 'bientôt terminé';
    const hint = bubble.querySelector('.el-hint');
    if(hint) hint.hidden = (Date.now() - startedAt) < 30000;
  };
  const ticker = setInterval(paintElapsed, 1000);
  // Bloc « barre + écoulé + restant + arrêter », commun au statut initial et à la vérification.
  const meter = () => `<div class="el-bar"><span class="el-fill"></span></div>`
    + `<div class="el-row"><span class="el-time">0 s</span><span class="el-left"></span>`
    + `<button type="button" class="el-stop" title="Arrêter la génération">Arrêter</button></div>`;
  bubble.querySelector('.status').insertAdjacentHTML('afterend', `<div class="el-wrap">${meter()}</div>`);
  const bindStop = () => {
    const b = bubble.querySelector('.el-stop');
    if(b) b.onclick = () => { stopped = true; ctrl.abort(); };
  };
  bindStop();

  let full=''; let sources=[]; let warnings=[]; let verdict=null; let phase=''; let renderScheduled=false; let probes=[];
  let finished = false;
  const renderNow = () => {
    renderScheduled=false; bubble.className='bubble md';
    const { thinking, answer, open } = splitReasoning(full);
    // Tant que le tour n'est pas terminé, la jauge reste affichée — y compris
    // pendant que les tokens arrivent, sinon le bouton « Arrêter » disparaîtrait
    // au moment où la génération est justement la plus longue à interrompre.
    // "phase" = statut post-rédaction (vérification / révision), s'il y en a un.
    const pending = !finished
      ? `<div class="verify-pending">`
        + (phase ? `<div class="el-lbl"><span class="dots"><i></i><i></i><i></i></span>${escapeHtml(phase)}</div>` : '')
        + meter()
        + `<div class="el-hint" hidden>Un second modèle relit la réponse ligne à ligne. Comptez une passe complète par étape.</div></div>`
      : '';
    bubble.innerHTML = warningBanner(warnings) + verdictBadge(verdict) + thinkingBlock(thinking, open)
      + renderMarkdown(answer) + retrievalRecap(probes) + sourceChips(sources) + pending;
    paintElapsed(); bindStop();
    chatEl.scrollTop = chatEl.scrollHeight;
  };
  const scheduleRender = () => { if(!renderScheduled){ renderScheduled=true; requestAnimationFrame(renderNow); } };

  // Crée la conversation AVANT le streaming : le serveur y persiste le tour
  // (filet de sécurité si l'onglet se ferme avant la sauvegarde côté client).
  if(!currentConvId){
    try {
      const c = await (await fetch('/conversations', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title: message.slice(0,60)})})).json();
      currentConvId = c.id;
      await loadConversations(); renderConversations();
    } catch(_){ /* on tente quand même le chat ; la persistance client prendra le relais */ }
  }

  try {
    const res = await fetch('/chat', { method:'POST', headers:{'Content-Type':'application/json'}, signal: ctrl.signal,
      body:JSON.stringify({message, history:messages.slice(0,-1).map(m => ({role:m.role, content:m.content})), affaires:[...selected], conversation_id: currentConvId}) });
    if(!res.ok || !res.body){ const t=await res.text(); bubble.className='bubble md'; bubble.innerHTML = renderMarkdown(`**Erreur** (HTTP ${res.status}) : ${t}`); return; }

    const reader = res.body.getReader(); const dec = new TextDecoder(); let buf='';
    while(true){
      const {value, done} = await reader.read(); if(done) break;
      buf += dec.decode(value, {stream:true});
      let nl; while((nl = buf.indexOf('\n')) >= 0){
        const line = buf.slice(0, nl).trim(); buf = buf.slice(nl+1);
        if(!line) continue;
        let ev; try{ ev = JSON.parse(line); }catch(_){ continue; }
        if(ev.type === 'status'){
          if(ev.step) enterStep(ev.step);
          // `phase` est toujours renseigné : c'est le libellé affiché sous la
          // réponse une fois la rédaction commencée. Tant qu'aucun token n'est
          // arrivé, la bulle affiche encore son statut initial.
          phase = ev.text;
          if(!full) { setStatus(ev.text); paintElapsed(); } else { scheduleRender(); }
        }
        else if(ev.type === 'sources') sources = ev.sources || [];
        else if(ev.type === 'retrieval'){ probes = ev.probes || []; scheduleRender(); }
        else if(ev.type === 'warning'){ warnings.push(ev.text); scheduleRender(); }
        else if(ev.type === 'token'){ full += ev.text; scheduleRender(); }
        else if(ev.type === 'revised'){ full = ev.text; scheduleRender(); }   // remplace le draft par la version revue
        else if(ev.type === 'verdict'){ verdict = ev; phase=''; scheduleRender(); }
        else if(ev.type === 'error'){ full += `\n\n**Erreur : ${ev.text}**`; scheduleRender(); }
      }
    }
    phase = ''; finished = true;   // fin du flux : plus d'indicateur ni de jauge
    closeStep();
    recordStepTimes(samples);      // calibre les estimations sur cette machine
    renderNow();
    // on ne conserve que la réponse (le raisonnement <analyse> reste éphémère)
    const { answer } = splitReasoning(full);
    if(answer.trim()){
      messages.push({role:'assistant', content:answer, sources, warnings, verdict, probes});
      persistConversation();   // sauvegarde la conversation (persistante)
    }
  } catch(err) {
    phase = ''; finished = true;
    if(stopped || err.name === 'AbortError'){
      // Arrêt demandé : on garde ce qui a déjà été rédigé, sans le persister
      // (une réponse non vérifiée ne doit pas entrer dans l'historique).
      renderNow();
      bubble.insertAdjacentHTML('beforeend',
        '<div class="stopped">⏹ Génération interrompue. La réponse ci-dessus est un brouillon non vérifié.</div>');
    } else {
      bubble.className='bubble md';
      bubble.innerHTML = renderMarkdown(`**Erreur de connexion** (le backend tourne-t-il ?). Détail : ${err.message}`);
    }
  } finally {
    clearInterval(ticker);
    busy=false; sendBtn.disabled=false; input.focus();
  }
});

input.addEventListener('input', () => { input.style.height='auto'; input.style.height=Math.min(input.scrollHeight,160)+'px'; });
input.addEventListener('keydown', (e) => { if(e.key==='Enter' && !e.shiftKey){ e.preventDefault(); form.requestSubmit(); } });

/* ---------- estimation de durée des étapes ----------
   Une passe du modèle dure de quelques dizaines de secondes à plusieurs minutes
   selon la machine et la taille du dossier : aucune valeur codée en dur ne peut
   être juste. On mesure donc les durées réelles observées ICI et on les moyenne
   (moyenne mobile exponentielle) dans localStorage. Les valeurs ci-dessous ne
   servent que de point de départ, au premier lancement. */
const STEP_SEED = { web:6, legalref:3, rag:2, draft:75, verify:60, revise:75, verify2:60 };
const STEP_KEY = 'll.stepTimes.v1';
function storedTimes(){
  try { return JSON.parse(localStorage.getItem(STEP_KEY) || '{}'); } catch(_){ return {}; }
}
function stepTimes(){ return { ...STEP_SEED, ...storedTimes() }; }
function recordStepTimes(samples){
  const raw = storedTimes(); const out = { ...raw };
  for(const [step, sec] of Object.entries(samples)){
    if(sec <= 0.5) continue;
    out[step] = raw[step] == null
      // Première mesure réelle : elle REMPLACE la graine, qui n'est qu'un pari.
      // La lisser reviendrait à traîner plusieurs tours une estimation fausse.
      ? Math.round(sec * 10) / 10
      // Ensuite seulement, moyenne mobile (α = 0.3) : on s'adapte à la machine
      // sans qu'un tour atypique fasse tout basculer.
      : Math.round((raw[step] * 0.7 + sec * 0.3) * 10) / 10;
  }
  try { localStorage.setItem(STEP_KEY, JSON.stringify(out)); } catch(_){}
}

/* ---------- presets de synthèse multi-pièces ---------- */
const PRESETS = {
  chrono: "Établis la chronologie détaillée des faits de cette affaire, date par date, en citant la pièce (et la page) pour chaque événement.",
  synthese: "Fais une synthèse structurée de l'affaire : parties, objet du litige, prétentions, moyens de droit et pièces principales. Cite tes sources.",
  contradictions: "Compare les pièces du dossier et relève les contradictions ou incohérences entre elles (déclarations, dates, montants, versions des faits), en citant chaque source.",
  parties: "Liste les parties en présence puis dresse l'inventaire des pièces du dossier avec, pour chacune, une phrase de description. Cite tes sources."
};
document.getElementById('presets').addEventListener('click', (e) => {
  const btn = e.target.closest('.preset'); if(!btn) return;
  const t = PRESETS[btn.dataset.p]; if(!t) return;
  input.value = t; input.style.height='auto'; input.style.height=Math.min(input.scrollHeight,160)+'px';
  input.focus();
});

/* ---------- init ---------- */
(async () => {
  await loadAffaires();
  await loadLegalrefBases();
  await loadConversations();
  renderSidebar();
  renderConversations();
  if(conversations.length) openConversation(conversations[0].id);  // reprend la plus récente
})();
// Les affaires bougent vite (indexation en cours, compteurs de chunks) : sondage
// court. Le catalogue Légifrance, lui, ne sert qu'à détecter la présence du
// service et ne change qu'à une réindexation — le sonder au même rythme faisait
// tourner un GROUP BY sur plus d'un million de décisions toutes les 2,5 s.
setInterval(async () => {
  await loadAffaires(); renderSidebar();
  // ne pas ré-afficher l'admin si un éditeur de contexte est ouvert (éviter d'écraser une saisie)
  if(!document.getElementById('view-admin').hidden && openCtx === null) renderAdmin();
}, 2500);
setInterval(loadLegalrefBases, 15000);   // affiche/masque la section Légifrance
