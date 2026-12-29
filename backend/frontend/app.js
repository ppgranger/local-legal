'use strict';

const $ = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const modal = $('#dialog');
const input = $('#input');
const fileInput = $('#attachment-file');
const questionForm = $('#question');
const mobile = matchMedia('(max-width: 800px)');
let session = {}, server = {}, bases = [], selected = new Set();
let current = null, messages = [], generation = null, lastView = 'workspace';
let sessionId = 0, lookupRequest = 0;
let toastTimer, locked = false;
let webTerms = '';
// Un File reste local jusqu’à l’envoi. Une pièce enregistrée ne circule ensuite que par son identifiant.
let attachment = null, automaticBase = false;
const isAdmin = () => session.role === 'admin';
const indexBusy = b => ['crawling', 'indexing', 'context'].includes(b.indexing?.state);

all('[data-icon]').forEach(span => span.outerHTML = icon(span.dataset.icon));

function toast(message) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  $('#toast').hidden = false;
  toastTimer = setTimeout(() => { $('#toast').hidden = true; }, 5000);
}

function report(error) {
  if (error.name === 'AbortError') return;
  const message = error.message || 'Cette opération a échoué.';
  if (!modal.open) return toast(message);
  $('#modal-error').textContent = message;
  $('#modal-error').hidden = false;
}

function handle(fn) {
  return async event => {
    event?.preventDefault();
    try { await fn(event); } catch (error) { report(error); }
  };
}

function showDialog(title, html, wide = false) {
  $('#modal-title').textContent = title;
  $('#modal-error').hidden = true;
  modal.classList.toggle('wide', wide);
  $('#modal').innerHTML = html;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
  $('#modal [autofocus]')?.focus();
  all('#modal [data-close]').forEach(button => button.onclick = () => modal.close());
}

function lockDialog(value) {
  locked = value;
  all('#dialog button, #dialog input, #dialog textarea, #dialog select').forEach(el => {
    if (value) {
      if (!el.disabled) el.dataset.locked = 'yes';
      el.disabled = true;
    } else if (el.dataset.locked) {
      delete el.dataset.locked;
      el.disabled = false;
    }
  });
}

function dialogAction(fn) {
  return handle(async () => {
    if (locked) return;
    $('#modal-error').hidden = true;
    lockDialog(true);
    try { await fn(); } finally { lockDialog(false); }
  });
}

$('#close').onclick = () => modal.close();
modal.oncancel = event => { if (locked) event.preventDefault(); };

function sidebar(open) {
  const small = mobile.matches;
  $('#app').classList.toggle('folded', !small && !open);
  $('#app').classList.toggle('drawer', small && open);
  $('#sidebar').inert = small && !open;
  $('#main').inert = small && open;
  $('.scrim').hidden = !small || !open;
  (open ? $('#hide-sidebar') : $('#show-sidebar')).focus();
}

function closeDrawer() {
  if ($('#app').classList.contains('drawer')) sidebar(false);
}

$('#show-sidebar').onclick = () => sidebar(true);
$('#hide-sidebar').onclick = () => sidebar(false);
$('.scrim').onclick = closeDrawer;
mobile.onchange = () => sidebar(!mobile.matches);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !modal.open) closeDrawer();
});

function showView(name) {
  closeDrawer();
  lastView = name;
  for (const id of ['workspace', 'catalog', 'lookup', 'admin', 'personal']) $('#' + id).hidden = name !== id;
  $('#administration').setAttribute('aria-current', name === 'admin' ? 'page' : 'false');
  $('#my-documents').setAttribute('aria-current', name === 'personal' ? 'page' : 'false');
  $('#library').setAttribute('aria-current', name === 'catalog' ? 'page' : 'false');
  $('#search').setAttribute('aria-current', name === 'lookup' ? 'page' : 'false');
  $('#export').hidden = name !== 'workspace' || !messages.length;
  if (name === 'catalog') {
    renderCatalog();
    $('#filter').focus();
  } else if (name === 'lookup') $('#query').focus();
  else if (name === 'workspace' && !mobile.matches) input.focus({ preventScroll: true });
}

$('#library').onclick = () => showView('catalog');
$('#administration').onclick = handle(() => openAdmin());
$('#my-documents').onclick = handle(() => openPersonal());
$('#search').onclick = () => showView('lookup');
all('.return').forEach(button => button.onclick = () => showView('workspace'));

function modelLabel(model) {
  if (!model) return 'Serveur local';
  const [family, tag] = model.split(':');
  const label = {
    'ministral-3': 'Ministral 3', 'mistral-small3.2': 'Mistral Small 3.2',
    'mistral-medium-3.5': 'Mistral Medium 3.5', 'mistral-5-nano': 'Mistral 5 Nano',
    'mistral-5-flash': 'Mistral 5 Flash'
  }[family] || family;
  const size = tag?.match(/^([0-9]+)b/i)?.[1];
  return size ? label + ' · ' + size + 'B' : label;
}

async function refreshStatus() {
  try { server = await request('/status'); }
  catch (error) {
    if (error.name === 'AbortError') return;
    server = { warnings: [error.message] };
  }
  const ok = server.status === 'ok';
  $('#web-toggle').hidden = !server.web_search_enabled;
  if (webTerms && (!server.web_search_enabled || webDestination(webTerms, server.web_sites_enabled).blocked)) setWebTerms('');
  all('[data-health]').forEach(el => el.className = 'dot ' + (ok ? 'good' : 'bad'));
  $('#model-name').textContent = modelLabel(server.chat_model);
  $('#model').title = ok ? 'Serveur opérationnel' : 'Vérifier l’état du serveur';
  renderScope();
}

function showStatus() {
  const available = bool => bool == null ? 'Inconnu' : bool ? 'Disponible' : 'Indisponible';
  const verification = [server.verify_model, available(server.verify_installed),
    server.verify_num_ctx && count(server.verify_num_ctx, 'jeton')].filter(Boolean).join(' · ');
  const lines = [
    ['Serveur', location.origin], ['Base de données', available(server.database)],
    ['Moteur Ollama', available(server.ollama)],
    ['Recherche Web sur demande', server.web_search_enabled ? 'Autorisée' : 'Désactivée'],
    ['Lecture et import de sites publics', server.web_sites_enabled ? 'Autorisés' : 'Désactivés'],
    ['Réponses', server.chat_model && `${server.chat_model} · ${available(server.chat_installed)}`],
    ['Indexation', server.embed_model && `${server.embed_model} · ${available(server.embed_installed)}`],
    ['Choix du modèle', server.automatic == null ? null : server.automatic ? 'Automatique' : 'Manuel'],
    ['Modèle recommandé', server.recommended_model],
    ['Modèles compatibles', server.compatible_models?.join(', ')],
    ['Contexte', server.num_ctx && count(server.num_ctx, 'jeton')],
    ['Vérification automatique', server.verify_enabled == null ? null : server.verify_enabled ? verification : 'Désactivée'],
    ['Calcul', server.hardware_accelerator?.toUpperCase()],
    ['Mémoire vive', server.hardware_ram_gb && `${server.hardware_ram_gb} Gio`],
    ['Mémoire vidéo', server.hardware_vram_gb && `${server.hardware_vram_gb} Gio`]
  ];
  showDialog('État du serveur', `
    <p class="lead">${server.status === 'ok' ? 'Tous les services sont disponibles.' : 'Certains services sont indisponibles.'}</p>
    ${(server.warnings || []).map(note => warning(note)).join('')}
    <dl>${lines.filter(([,v]) => v).map(([label, value]) => `<dt>${label}</dt><dd>${esc(value)}</dd>`).join('')}</dl>
    <div class="actions"><button class="btn" id="refresh">${icon('refresh')}Actualiser</button>
    <button class="btn primary" data-close>Fermer</button></div>`);
  $('#refresh').onclick = dialogAction(async () => { await refreshStatus(); showStatus(); });
}
$('#service').onclick = $('#model').onclick = showStatus;

$('#help').onclick = () => showDialog('Utiliser Public AI', `
  <div class="instructions">
    ${session.user_id ? `<h3>Mes documents</h3>
      <p>Pour conserver un original dans votre espace privé, ouvrez « Mes documents ». Le bouton « Interroger » ouvre un nouveau fil sans base sélectionnée. Supprimer l’original laisse les copies des conversations en place.</p>` : ''}
    ${isAdmin() ? `<h3>Gérer les accès</h3>
      <p>Dans « Administration », créez les groupes et les comptes. Un agent peut consulter les bases attribuées à son compte et celles de tous ses groupes. Pour donner accès à un document à plusieurs agents, ajoutez-le à une base partagée.</p>` : ''}
    <h3>Analyser un document dans une conversation</h3>
    <p>Cliquez sur « Joindre » ou déposez un fichier sur le champ de saisie. Choisissez « Résumer » ou écrivez votre question, puis envoyez-la. Vous pouvez joindre un PDF, DOCX, ODT, XLSX, CSV, TXT ou MD${server.max_upload_mb ? ` de ${Number(server.max_upload_mb)} Mo maximum` : ''}, même sans base sélectionnée.</p>
    <p>Le texte extrait reste dans ce fil. Vous pouvez poursuivre l’analyse, retirer la pièce de la prochaine question avec la croix, ou cliquer sur son nom dans un message pour la réutiliser. Supprimer la conversation supprime également ses pièces jointes.</p>
    ${isAdmin() ? `<h3>1. Préparez vos documents</h3>
      <p>Dans « Bases documentaires », choisissez « Nouvelle base ». Importez des fichiers, associez un dossier du serveur ou indiquez un site public si cette option est activée. Les personnes ayant accès à la base pourront consulter ses documents.</p>` :
      '<h3>1. Consultez les bases</h3><p>Votre service rattache les documents à des bases thématiques. Contactez un administrateur pour en ajouter.</p>'}
    <h3>2. Sélectionnez les bases utiles</h3>
    <p>Utilisez le bouton de dossier sous la question. Changer de bases ouvre une nouvelle conversation. Le fil précédent reste dans l’historique tant que vous avez accès à toutes ses bases.</p>
    ${server.web_sites_enabled || bases.some(b => b.site_url) ? `<p>Pour interroger un site indexé, choisissez sa base et laissez « Web » désactivé. La recherche combine le sens des phrases et les mots-clés dans la copie locale. Les premières pages sont disponibles pendant l’indexation.</p>` : ''}
    <h3>3. Posez une question précise</h3>
    <p>Donnez le sujet, la période et le format attendu. ${mobile.matches
      ? 'Utilisez le bouton « Envoyer » pour poser votre question. La touche Entrée permet de changer de ligne.'
      : 'Appuyez sur Entrée pour envoyer ou sur Maj + Entrée pour changer de ligne.'}</p>
    ${server.web_search_enabled ? `<p>Pour une seule question, cliquez sur Web et saisissez des mots-clés publics à envoyer à DuckDuckGo. ${server.web_sites_enabled ? 'Pour consulter directement un site, collez son adresse HTTPS ou saisissez <code>site:exemple.fr</code> sans autres mots-clés. ' : ''}Votre question, vos documents et l’historique restent sur le serveur.</p>` : ''}
    <h3>4. Vérifiez les sources</h3>
    <p>Dépliez les extraits sous la réponse. Pour un fichier d’une base, cliquez sur son nom pour ouvrir l’original. Pour une pièce jointe, consultez votre copie du fichier. Le contrôle automatique ne garantit pas l’exactitude d’une réponse. Utilisez « Rechercher un extrait » pour retrouver un passage dans les bases sans attendre la rédaction.</p>
    <h3>Public AI</h3>
    <p>L’assistant documentaire libre du service public. Logiciel libre sous licence GNU AGPL v3.</p>
    <h3>Historique</h3>
    <p>Avec un compte e-mail ou une clé individuelle, vous retrouvez votre historique sur chaque appareil. Avec une clé générale, l’historique est lié au navigateur et la déconnexion vous en fait perdre l’accès. Utilisez le menu de la conversation pour la renommer ou la supprimer. Pour l’exporter en Markdown, ouvrez-la puis utilisez le bouton de téléchargement.</p>
  </div>`);

function updateBases(items, first) {
  const liveIds = items => new Set(items.filter(b => b.path_exists !== false).map(b => b.id));
  const previous = liveIds(bases);
  bases = items;
  const live = liveIds(bases);
  const remaining = [...selected].filter(id => live.has(id));
  if (remaining.length !== selected.size) setScope(remaining, { withdrawn: true });
  if (first && live.size === 1 && !attachment && !current && !generation) {
    selected = live;
    automaticBase = true;
  }
  if (!first && (live.size !== previous.size || [...previous].some(id => !live.has(id)))) {
    // Masquer les anciens titres sans attendre la réponse du serveur, même en cas d’échec.
    threadList.prune(live);
    loadHistory().catch(report);
  }
  renderScope();
}

function renderScope() {
  const active = bases.filter(b => selected.has(b.id));
  const names = active.map(b => b.name);
  const sitesOnly = active.length > 0 && active.every(b => b.site_url);
  const label = names.length > 1 ? count(names.length, 'base') + ' sélectionnées' :
    names[0] || (!bases.length && isAdmin() ? 'Créer une base' : 'Choisir les bases');
  $('#scope-name').textContent = $('#lookup-name').textContent = label;
  $('#scope').title = $('#lookup-scope').title = names.join(', ') || label;
  const guide = $('#guide');
  const unavailable = server.chat_installed === false || server.ollama === false;
  let text = '';
  if (webTerms) text = webDestination(webTerms, server.web_sites_enabled).hint;
  else if (unavailable) text = attachment || !bases.length
    ? 'Assistant indisponible. Vérifiez l’état du serveur.'
    : 'Assistant indisponible. <button class="link">Rechercher directement un extrait</button>';
  else if (attachment) text = selected.size ? 'La réponse pourra aussi utiliser les bases sélectionnées.' : '';
  else if (!bases.length && isAdmin())
    text = 'Joignez un document ou <button class="link">créez votre première base</button>.';
  else if (sitesOnly) {
    const pages = active.reduce((n, b) => n + (b.documents || 0), 0);
    if (pages) {
      text = `Copie locale · ${count(pages, 'page')} disponible${pages > 1 ? 's' : ''}`;
      if (active.some(indexBusy)) text += ' · Synchronisation en cours';
      else if (active.some(b => !b.site_synced_at)) text += ' · Copie partielle';
    } else text = active.some(indexBusy) ? 'Indexation des premières pages en cours…' :
      'Aucune page indexée. <button class="link">Voir les bases</button>';
  } else if (names.length && active.every(b => !b.documents))
    text = active.some(indexBusy) ? 'Indexation des documents en cours…' :
      'Aucun document indexé. <button class="link">Voir les bases</button>';
  guide.hidden = !text;
  guide.innerHTML = text;
  if (guide.querySelector('button')) guide.querySelector('button').onclick = () => {
    if (!bases.length) return createBase();
    showView(unavailable ? 'lookup' : 'catalog');
  };
}

function setScope(ids, { opening = false, withdrawn = false } = {}) {
  automaticBase = false;
  const next = new Set(ids);
  const changed = next.size !== selected.size || [...selected].some(id => !next.has(id));
  if (changed && !opening) {
    threadList.invalidate();
    if (withdrawn) generation?.abort();
    else if (generation) return toast('Arrêtez la génération avant de changer de bases.');
    if (withdrawn) setWebTerms('');
    if (current || generation) {
      const question = withdrawn ? '' : input.value;
      current = null;
      messages = [];
      resetThread();
      input.value = question;
      resizeInput();
      $('#export').hidden = true;
      renderHistory();
      toast(withdrawn ? 'Une base est indisponible. Conversation fermée.' :
        'Nouvelle conversation ouverte pour les bases sélectionnées.');
    }
  }
  selected = next;
  lookupRequest++;
  $('#results').replaceChildren();
  renderScope();
}

function chooseBases(after) {
  if (!bases.length) return isAdmin() ? createBase() : showView('catalog');
  const draft = new Set(selected);
  const optional = !after && lastView === 'workspace';
  showDialog('Choisir les bases', `
    <p class="lead">La recherche portera sur les bases cochées.${optional ? ' Vous pouvez tout décocher pour utiliser une pièce jointe seule.' : ''}${current ? ' Changer de sélection ouvre une nouvelle conversation sans les pièces du fil précédent.' : ''}</p>
    <input type="search" id="select-filter" aria-label="Filtrer les bases" placeholder="Filtrer les bases…" autofocus>
    <div class="selection"></div>
    <div class="actions"><button class="link" id="view-bases">Gérer les bases</button>
      <button class="btn primary" id="apply">${after ? 'Continuer' : 'Appliquer'}</button></div>`);
  const render = () => {
    const items = bases.filter(b => b.path_exists !== false && matches(b.name, $('#select-filter').value));
    $('.selection').innerHTML = items.map(b => `<label><input type="checkbox" value="${esc(b.id)}" ${draft.has(b.id) ? 'checked' : ''}>
      <span>${esc(b.name)}<span class="caption">${b.site_url ? 'Copie locale · ' + count(b.documents, 'page') : count(b.documents, 'document')}</span></span></label>`).join('')
      || '<p class="lead">Aucune base trouvée.</p>';
    $('#apply').disabled = !optional && !draft.size;
  };
  $('#select-filter').oninput = render;
  $('.selection').onchange = e => {
    if (e.target.checked && draft.size >= 100) {
      e.target.checked = false;
      return report(new Error('Vous pouvez sélectionner jusqu’à 100 bases par recherche.'));
    }
    $('#modal-error').hidden = true;
    if (e.target.checked) draft.add(e.target.value);
    else draft.delete(e.target.value);
    $('#apply').disabled = !optional && !draft.size;
  };
  $('#view-bases').textContent = isAdmin() ? 'Gérer les bases' : 'Voir les bases';
  $('#view-bases').onclick = () => { modal.close(); showView('catalog'); };
  $('#apply').onclick = () => {
    setScope(draft);
    modal.close();
    if (after) after();
  };
  render();
}

$('#scope').onclick = $('#lookup-scope').onclick = () => chooseBases();

function setAttachment(item) {
  attachment = item;
  $('#attachment-origin').textContent = item?.personalId ? 'Copie de Mes documents' : 'Ce fil uniquement';
  $('#attach').title = item ? 'Remplacer la pièce jointe pour cette question' : 'Joindre un document à cette conversation';
  $('#attachment-preview').hidden = !item;
  $('#attachment-name').title = $('#attachment-name').textContent = item?.name || '';
  $('#attachment-size').textContent = item ? bytes(item.size) : '';
  $('#summarize-attachment').hidden = !!input.value.trim();
  $('[data-preset=summary]').hidden = !!item;
  input.placeholder = item ? 'Posez une question sur la pièce jointe…' : 'Posez une question sur vos documents…';
  renderScope();
}

function attachFiles(files) {
  if (generation || !files.length) return;
  if (files.length > 1) return toast('Joignez un seul document par question.');
  const file = files[0];
  if (!fileInput.accept.split(',').some(ext => file.name.toLowerCase().endsWith(ext)))
    return toast('Choisissez un document PDF, DOCX, ODT, XLSX, CSV, TXT ou MD.');
  if (!file.size) return toast('Le document est vide.');
  if (server.max_upload_mb && file.size > server.max_upload_mb * 1024 ** 2)
    return toast(`Choisissez un fichier de ${server.max_upload_mb} Mo maximum.`);
  // Ne pas inclure la base cochée par défaut si l’agent souhaite simplement lire son fichier.
  if (automaticBase && !current) setScope([]);
  setAttachment(file);
  input.focus();
}

$('#attach').onclick = () => fileInput.click();
fileInput.onchange = () => {
  attachFiles(fileInput.files);
  fileInput.value = '';
};
$('#remove-attachment').onclick = () => { setAttachment(null); input.focus(); };
$('#summarize-attachment').onclick = () => {
  input.value = 'Résumez le document joint. Présentez les points clés, les décisions et les échéances éventuelles. Citez les pages si elles sont disponibles.';
  resizeInput();
  input.focus();
};
questionForm.ondragover = event => {
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = generation ? 'none' : 'copy';
  questionForm.classList.toggle('over', !generation);
};
questionForm.ondragleave = event => {
  if (!questionForm.contains(event.relatedTarget)) questionForm.classList.remove('over');
};
questionForm.ondrop = event => {
  questionForm.classList.remove('over');
  if (!event.dataTransfer.types.includes('Files')) return;
  event.preventDefault();
  attachFiles(event.dataTransfer.files);
};

function setWebTerms(terms) {
  webTerms = terms;
  $('#web-toggle').setAttribute('aria-pressed', String(Boolean(terms)));
  $('#web-preview').hidden = !terms;
  $('#web-terms').textContent = terms ? webDestination(terms, server.web_sites_enabled).label + ' · ' + terms : '';
  $('#web-terms').title = terms;
  renderScope();
}

$('#remove-web').onclick = () => { setWebTerms(''); input.focus(); };
$('#web-toggle').onclick = () => {
  showDialog('Recherche Web', `<form id="web-form">
    <p class="lead">Le Web sera utilisé pour votre prochain message uniquement. Votre question, vos documents et l’historique restent sur le serveur.</p>
    <label for="web-query">${server.web_sites_enabled ? 'Mots-clés publics ou adresse HTTPS' : 'Mots-clés publics'}</label>
    <input id="web-query" type="text" autocomplete="off" maxlength="300" required autofocus aria-describedby="web-destination web-privacy" placeholder="${server.web_sites_enabled ? 'Ex. https://exemple.fr/demarches/' : 'Ex. location de salle site:exemple.fr'}">
    <p class="caption" id="web-destination" aria-live="polite"></p>
    <p class="caption" id="web-privacy">N’indiquez aucune donnée personnelle ou confidentielle.</p>
    ${selected.size ? `<label class="web-option"><input id="web-only" type="checkbox"> ${attachment && !current ? 'Web et pièce jointe' : 'Web uniquement'}, sans les bases sélectionnées</label>` : ''}
    ${current && selected.size ? '<p class="caption">Le mode Web uniquement ouvre une nouvelle conversation sans les pièces du fil précédent.</p>' : ''}
    <div class="actions"><button type="button" class="btn" data-close>Annuler</button><button type="submit" class="btn primary">Ajouter à cette question</button></div>
  </form>`);
  const field = $('#web-query');
  field.value = webTerms;
  function preview() {
    const terms = field.value.trim();
    const target = webDestination(terms, server.web_sites_enabled);
    const hint = !terms && server.web_sites_enabled
      ? 'Collez une adresse HTTPS ou indiquez « site:exemple.fr » seul pour consulter le site. Les recherches avec des mots-clés passent par DuckDuckGo.'
      : target.hint;
    const info = $('#web-destination');
    if (info.textContent !== hint) info.textContent = hint;
    $('#web-form [type=submit]').disabled = !terms || target.blocked;
  }
  field.oninput = preview;
  preview();
  $('#web-form').onsubmit = handle(() => {
    const terms = field.value.trim();
    if (!terms || webDestination(terms, server.web_sites_enabled).blocked) return preview();
    if ($('#web-only')?.checked) setScope([]);
    setWebTerms(terms);
    modal.close();
    input.focus();
  });
};
function matches(name, query) {
  const fold = s => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
  return fold(name).includes(fold(query.trim()));
}

$('#lookup-form').onsubmit = handle(async () => {
  const message = $('#query').value.trim();
  if (!message) return $('#query').focus();
  if (!selected.size) return chooseBases(() => $('#lookup-form').requestSubmit());
  const ticket = ++lookupRequest;
  $('#results').textContent = 'Recherche en cours…';
  try {
    const result = await request('/search', 'POST', { message, affaires: [...selected] });
    if (ticket !== lookupRequest) return;
    const mode = localSearchLabel(result.mode);
    $('#results').innerHTML = `<p class="caption">${mode ? mode + ' · ' : ''}${count(result.sources.length, 'extrait')}</p>`
      + (sourcesHtml(result.sources, bases) || '<p>Aucun extrait trouvé. Vérifiez les bases sélectionnées ou reformulez votre recherche.</p>');
  } catch (error) {
    if (ticket === lookupRequest) $('#results').textContent = error.message;
  }
});

function resetThread() {
  setAttachment(null);
  setWebTerms('');
  $('#thread').replaceChildren();
  $('#workspace').classList.add('home');
  $('#chat').hidden = true;
  $('#welcome').hidden = $('#suggestions').hidden = false;
  input.value = '';
  input.rows = 2;
  resizeInput();
}

function newConversation() {
  if (generation) return toast('Arrêtez la génération en cours avant de changer de conversation.');
  threadList.invalidate();
  current = null;
  messages = [];
  resetThread();
  showView('workspace');
  renderHistory();
}

$('#new').onclick = newConversation;
function usePersonalDocument(document) {
  if (generation) return toast('Arrêtez la génération en cours avant de changer de conversation.');
  newConversation();
  setScope([]);
  setAttachment({personalId: document.id, name: document.name, size: document.size});
  input.focus();
}

function openThread(id, data) {
  current = id;
  messages = data.messages || [];
  resetThread();
  setScope(data.grounding || [], { opening: true });
  setAttachment(messages.findLast(m => m.role === 'user')?.attachment || null);
  showView('workspace');
  messages.forEach(addMessage);
  renderHistory();
  scrollThread();
}

function scrollThread() {
  const chat = $('#chat');
  chat.scrollTop = chat.scrollHeight;
}

function addMessage(message) {
  $('#workspace').classList.remove('home');
  $('#chat').hidden = false;
  $('#welcome').hidden = $('#suggestions').hidden = true;
  input.rows = 1;
  const row = document.createElement('article');
  if (message.role === 'user') {
    row.className = 'user';
    row.textContent = message.content;
    if (message.attachment) {
      const file = document.createElement('button');
      file.className = 'attached-file';
      file.innerHTML = icon('paperclip') + '<span>' + esc(message.attachment.name) + '</span>';
      file.title = 'Réutiliser cette pièce dans la prochaine question';
      file.disabled = !message.attachment.id;
      file.onclick = () => {
        if (generation) return toast('Attendez la fin de la réponse avant de changer de pièce.');
        setAttachment(message.attachment);
        input.focus();
      };
      row.append(file);
    }
    if (message.web_query) {
      const note = document.createElement('div');
      note.className = 'site-info';
      note.textContent = webDestination(message.web_query, server.web_sites_enabled).label + ' · ' + message.web_query;
      row.append(note);
    }
  } else {
    row.className = 'assistant';
    row.innerHTML = `<h2><img src="logo.svg" alt="" width="29" height="29">Public AI</h2><div class="response"></div>`;
    if (message.content) renderAnswer(row, message);
  }
  $('#thread').append(row);
  return row;
}

function renderAnswer(row, message) {
  const response = row.querySelector('.response');
  response.innerHTML = answerHtml(message, bases);
  response.querySelector('.copy').onclick = async () => {
    const text = cite(message.content, pageReferences(message.sources), 'text');
    try {
      await navigator.clipboard.writeText(text);
      toast('Réponse copiée.');
    } catch {
      // Une sélection du seul contenu rendu perdrait les URL des liens.
      const manual = document.createElement('textarea');
      manual.readOnly = true;
      manual.rows = 4;
      manual.setAttribute('aria-label', 'Réponse à copier');
      manual.value = text;
      manual.onblur = () => manual.remove();
      response.append(manual);
      manual.focus();
      manual.select();
      toast('Copiez le texte sélectionné avec Ctrl+C ou ⌘C.');
    }
  };
}

function resizeInput() {
  input.style.height = '';
  if (input.value) input.style.height = input.scrollHeight + 'px';
  $('#summarize-attachment').hidden = !!input.value.trim();
}

const presets = {
  summary: 'Résumez les points clés de ce dossier et les décisions à prendre. Citez les documents et les pages correspondantes.',
  compare: 'Comparez les textes sur ce sujet. Présentez les différences et les éventuelles contradictions dans un tableau avec les sources.',
  dates: 'Dressez la liste chronologique des échéances. Précisez pour chacune l’action attendue, le service concerné et le document source.'
};
$('#suggestions').onclick = e => {
  const button = e.target.closest('button');
  if (!button) return;
  input.value = presets[button.dataset.preset];
  resizeInput();
  input.focus();
};
input.oninput = resizeInput;
input.onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !mobile.matches) {
    e.preventDefault();
    if (!generation) questionForm.requestSubmit();
  }
};

function pending(row, controller) {
  const response = row.querySelector('.response');
  response.innerHTML = `<div class="md"></div><div class="pending">
    <span role="status" class="working">Préparation…</span><span class="time"></span>
    <button class="btn">Arrêter</button></div>`;
  const started = Date.now();
  const timer = setInterval(() => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    response.querySelector('.time').textContent = seconds < 60 ? `${seconds} s` :
      `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
  }, 1000);
  response.querySelector('button').onclick = () => controller.abort();
  let frame;
  return {
    status(text) { response.querySelector('.working').textContent = text; },
    update(message) {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        const chat = $('#chat');
        const following = chat.scrollHeight - chat.scrollTop - chat.clientHeight < 120;
        response.querySelector('.md').innerHTML = draftHtml(message);
        if (following) scrollThread();
      });
    },
    close() { clearInterval(timer); cancelAnimationFrame(frame); }
  };
}

function lockQuestion(value) {
  for (const control of questionForm.querySelectorAll('button, input')) control.disabled = value;
}

questionForm.onsubmit = handle(async () => {
  const message = input.value.trim();
  if (!message || generation) return;
  if (!selected.size && !webTerms && !attachment) {
    if (!bases.length) return toast('Joignez un document pour poser votre question.');
    return chooseBases(() => questionForm.requestSubmit());
  }
  const web = webTerms ? { web_query: webTerms } : {};
  setWebTerms('');
  threadList.invalidate();
  const affaires = [...selected];
  const controller = new AbortController();
  generation = controller;
  lockQuestion(true);
  const user = { role: 'user', content: message, ...web };
  if (attachment) user.attachment = { id: attachment.id, name: attachment.name, size: attachment.size };
  const draft = { role: 'assistant', content: '', sources: [], warnings: [] };
  const userRow = addMessage(user);
  input.value = '';
  resizeInput();
  const row = addMessage(draft);
  const pendingView = pending(row, controller);
  if (attachment instanceof File) pendingView.status('Envoi et lecture du document…');
  scrollThread();
  try {
    if (!current) {
      const title = attachment ? `${attachment.name} · ${message}` : message;
      const data = await request('/conversations', 'POST', {
        title: Array.from(title).slice(0, 60).join(''), grounding: affaires
      }, controller.signal);
      controller.signal.throwIfAborted();
      current = data.id;
      threadList.remember(data);
    }
    await streamQuestion({
      payload: { message, affaires, conversation_id: current, ...web },
      attachment, signal: controller.signal, user, draft, view: pendingView
    });
    pendingView.close();
    if (draft.content.trim()) {
      if (user.attachment?.id) {
        setAttachment(user.attachment);
        userRow.querySelector('.attached-file').disabled = false;
      }
      messages.push(user, draft);
      $('#export').hidden = lastView !== 'workspace';
      renderAnswer(row, draft);
    } else {
      const refs = pageReferences(draft.sources);
      row.querySelector('.response').innerHTML = draft.warnings.map(note => warning(note, refs)).join('');
    }
    loadHistory().catch(report);
  } catch (error) {
    pendingView.close();
    const reason = controller.signal.aborted ? 'Génération arrêtée.' : error.message;
    row.querySelector('.response').innerHTML = warning(reason + (draft.content ? ' Brouillon incomplet, non vérifié.' : ''))
      + `<div class="md">${draftHtml(draft)}</div><button class="link">Reprendre la question</button>`;
    row.querySelector('button').onclick = () => { input.value = message; resizeInput(); input.focus(); };
  } finally {
    generation = null;
    lockQuestion(false);
    if (!mobile.matches && !modal.open && lastView === 'workspace') input.focus({ preventScroll: true });
    const chat = $('#chat');
    if (chat.scrollHeight - chat.scrollTop - chat.clientHeight < 300) scrollThread();
  }
});

// Point d’assemblage. Les propriétés variables restent lues à la demande.
const ui = {
  $, all, modal, handle, showDialog, dialogAction, toast, report,
  matches, showView, mobile, isLocked: () => locked
};
const isGenerating = () => Boolean(generation);
const streamQuestion = createChatStream(request);
const threadList = createHistory({
  ui, request, isGenerating, newConversation, openThread,
  organization: () => session.organization,
  currentId: () => current, getMessages: () => messages
});
const { loadHistory, renderHistory } = threadList;
const { loadBases, renderCatalog, createBase, poll } = createCatalog({
  ui, request, isAdmin, indexBusy, setScope, newConversation, isGenerating,
  getServer: () => server, acceptedTypes: () => fileInput.accept,
  getSelection: () => selected, onBases: updateBases,
  canSelectDestination: () => !messages.length && !generation,
  visible: () => lastView === 'catalog',
  canPoll: () => !document.hidden && session.authenticated &&
    !session.must_change_password && $('#loading').hidden
});
const { boot } = createLogin({
  ui, request,
  updateSession: data => { session = data; },
  endSession: () => { sessionId++; },
  stopGeneration: () => generation?.abort(),
  baseCount: () => bases.length,
  onReady: () => {
    refreshStatus();
    return Promise.all([loadBases(true), loadHistory()]);
  }
});

const appReady = boot();
setInterval(poll, 5000);
setInterval(() => {
  if (!document.hidden && session.authenticated && !session.must_change_password) refreshStatus();
}, 30000);
