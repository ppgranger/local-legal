'use strict';

const $ = selector => document.querySelector(selector);
const all = selector => [...document.querySelectorAll(selector)];
const modal = $('#dialog');
const input = $('#input');
const fileInput = $('#attachment-file');
const questionForm = $('#question');
const mobile = matchMedia('(max-width: 800px)');
let session = {}, server = {}, bases = [], conversations = [], selected = new Set();
let current = null, messages = [], generation = null, lastView = 'workspace';
let sessionId = 0, conversationRequest = 0, historyRequest = 0, baseRequest = 0, lookupRequest = 0;
let toastTimer, locked = false;
let watchUntil = 0, lastBaseCheck = 0;
let webTerms = '';
// Un File reste local jusqu’à l’envoi. Une pièce enregistrée ne circule ensuite que par son identifiant.
let attachment = null, automaticBase = false;

// Les onglets partagent les cookies de session. Au changement de compte,
// effacer les documents et conversations encore affichés pour le compte précédent.
const sessionChanges = typeof BroadcastChannel === 'function' ? new BroadcastChannel('ll:session') : null;
if (sessionChanges) sessionChanges.onmessage = () => location.reload();
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
const isAdmin = () => session.role === 'admin';
const indexBusy = b => ['crawling', 'indexing', 'context'].includes(b.indexing?.state);
const baseURL = id => '/affaires/' + encodeURIComponent(id);
const conversationURL = id => '/conversations/' + encodeURIComponent(id);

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

function reveal(button, visible) {
  const field = $('#' + button.dataset.reveal);
  field.type = visible ? 'text' : 'password';
  button.setAttribute('aria-label', (visible ? 'Masquer ' : 'Afficher ') + (field.id === 'key' ? 'la clé' : 'le mot de passe'));
  button.innerHTML = icon(visible ? 'eye-off' : 'eye');
}
all('[data-reveal]').forEach(button => {
  button.onclick = () => reveal(button, $('#' + button.dataset.reveal).type === 'password');
});

function loginMode(key) {
  $('#with-key').setAttribute('aria-pressed', String(key));
  $('#with-email').setAttribute('aria-pressed', String(!key));
  $('#credentials').hidden = $('#email-help').hidden = $('#email').disabled = $('#password').disabled = key;
  $('#access-key').hidden = $('#key-help').hidden = $('#key').disabled = !key;
  $('#sign-in .error').hidden = true;
  $('#password').value = $('#key').value = '';
  all('[data-reveal]').forEach(button => reveal(button, false));
  $(key ? '#key' : '#email').focus();
}
$('#with-email').onclick = () => loginMode(false);
$('#with-key').onclick = () => loginMode(true);

function passwordForm(container) {
  container.replaceChildren($('#password-form').content.cloneNode(true));
  const form = $('#change-password');
  form.onsubmit = async event => {
    event.preventDefault();
    const error = form.querySelector('.error');
    const submit = form.querySelector('[type=submit]');
    error.hidden = true;
    submit.disabled = true;
    try {
      const password = $('#new-password').value;
      if (password !== $('#confirm-password').value) throw new Error('Les mots de passe ne correspondent pas.');
      await request('/me/password', 'PUT', {current_password: $('#old-password').value, password});
      form.reset();
      sessionChanges?.postMessage('logout');
      sessionStorage.setItem('public-ai:password-changed', '1');
      location.reload();
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
      submit.disabled = false;
    }
  };
}

$('#profile').onclick = () => {
  const role = isAdmin() ? 'Administrateur' : 'Lecteur';
  showDialog('Mon compte', `<dl>
    ${session.user_id ? `<dt>Nom</dt><dd>${esc(session.name)}</dd><dt>E-mail</dt><dd>${esc(session.email)}</dd>` :
      '<dt>Connexion</dt><dd>Clé d’accès</dd>'}
    <dt>Rôle</dt><dd>${role}</dd><dt>Bases accessibles</dt><dd>${bases.length}</dd></dl>
    <div class="actions">${session.user_id ? '<button class="btn" id="edit-password">Changer le mot de passe</button>' : ''}
    <button class="btn" id="logout-profile">Se déconnecter</button></div>`);
  $('#logout-profile').onclick = $('#sign-out').onclick;
  if (session.user_id) $('#edit-password').onclick = () => {
    showDialog('Changer le mot de passe', '');
    passwordForm($('#modal'));
    $('#old-password').focus();
  };
};

$('#sign-in').onsubmit = handle(async () => {
  const button = $('#sign-in [type=submit]');
  const errorBox = $('#sign-in .error');
  errorBox.hidden = true;
  button.disabled = true;
  try {
    const credentials = $('#key').disabled ?
      { email: $('#email').value.trim(), password: $('#password').value } : { token: $('#key').value.trim() };
    const data = await request('/session', 'POST', credentials);
    $('#key').value = $('#password').value = '';
    sessionChanges?.postMessage('login');
    await boot(data);
  } catch (error) {
    errorBox.hidden = false;
    errorBox.textContent = error.message;
    $($('#key').disabled ? '#password' : '#key').focus();
  } finally { button.disabled = false; }
});

$('#leave-renew').onclick = $('#sign-out').onclick = handle(async () => {
  generation?.abort();
  await request('/session', 'DELETE');
  sessionId++;
  sessionChanges?.postMessage('logout');
  location.reload();
});

async function boot(data) {
  try {
    session = data || await request('/session');
    all('[data-org]').forEach(el => { el.textContent = session.organization || 'Espace documentaire'; });
    $('#loading').hidden = true;
    $('#login').hidden = session.authenticated && !session.must_change_password;
    $('#app').hidden = !$('#login').hidden;
    $('#sign-in').hidden = !!session.must_change_password;
    $('#renew').hidden = !session.must_change_password;
    if (!session.authenticated) {
      if (sessionStorage.getItem('public-ai:password-changed')) {
        sessionStorage.removeItem('public-ai:password-changed');
        toast('Mot de passe enregistré. Reconnectez-vous avec votre nouveau mot de passe.');
      }
      return;
    }
    if (session.must_change_password) {
      $('#renew-email').textContent = session.email;
      passwordForm($('#renew-form'));
      $('#old-password').focus();
      return;
    }
    $('#my-documents').hidden = $('#my-name').hidden = !session.user_id;
    $('#my-name').textContent = session.name || '';
    $('#administration').hidden = !isAdmin();
    $('#sidebar').inert = mobile.matches;
    $('#role').textContent = isAdmin() ? 'Administrateur' : 'Lecteur';
    $('#sign-out').hidden = !session.auth_required;
    $('#create').hidden = !isAdmin();
    $('.reader-info').hidden = isAdmin();
    refreshStatus();
    await Promise.all([loadBases(true), loadHistory()]);
  } catch (error) {
    $('#login').hidden = $('#app').hidden = true;
    $('#loading').hidden = $('#retry').hidden = false;
    $('#loading p').textContent = error.message;
  }
}
$('#retry').onclick = () => location.reload();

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

async function loadBases(first = false) {
  const ticket = ++baseRequest;
  const data = await request('/affaires');
  if (ticket !== baseRequest) return;
  lastBaseCheck = Date.now();
  if (!first && JSON.stringify(data.affaires) === JSON.stringify(bases)) return;
  const liveIds = items => new Set(items.filter(b => b.path_exists !== false).map(b => b.id));
  const previous = liveIds(bases);
  bases = data.affaires;
  const live = liveIds(bases);
  const remaining = [...selected].filter(id => live.has(id));
  if (remaining.length !== selected.size) setScope(remaining, { withdrawn: true });
  if (first && live.size === 1 && !attachment && !current && !generation) {
    selected = live;
    automaticBase = true;
  }
  if (!first && (live.size !== previous.size || [...previous].some(id => !live.has(id)))) {
    // Masquer les anciens titres sans attendre la réponse du serveur, même en cas d’échec.
    conversations = conversations.filter(c => (c.grounding || []).every(id => live.has(id)));
    renderHistory();
    loadHistory().catch(report);
  }
  $('#base-count').textContent = bases.length;
  renderScope();
  if (lastView === 'catalog') renderCatalog();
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
    conversationRequest++;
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
/* Bases documentaires */
function progress(base) {
  const idx = base.indexing || {};
  if (base.path_exists === false) return warning('Le dossier associé est inaccessible.');
  if (idx.state === 'crawling') return crawlProgress(idx);
  if (idx.state === 'context') return '<p class="working">Création de la note de contexte…</p>';
  if (idx.state === 'indexing') {
    const file = Math.min((idx.done || 0) + 1, idx.total || 1);
    const page = idx.ocr ? ` · OCR page ${idx.ocr.page}/${idx.ocr.total}` : '';
    return `<p class="working">Indexation ${Number(file)}/${Number(idx.total || 1)}${esc(page)} · ${esc(idx.file)}</p>`;
  }
  if (idx.state === 'error') return warning(idx.error || 'Indexation interrompue. Vérifiez le serveur.');
  if (idx.failed?.length) return warning(`${count(idx.failed.length, 'fichier')} sans texte indexé.`);
  return '';
}

function renderCatalog() {
  const items = bases.filter(b => matches(b.name, $('#filter').value));
  const totals = [count(bases.length, 'base')];
  for (const site of [false, true]) {
    const group = bases.filter(b => Boolean(b.site_url) === site);
    if (group.length) totals.push(count(group.reduce((n, b) => n + (b.documents || 0), 0), site ? 'page' : 'document'));
  }
  $('#totals').textContent = totals.join(' · ');
  $('#filter').hidden = !bases.length;
  const list = $('#list');
  if (!items.length) {
    list.innerHTML = `<div class="empty">${icon('folder')}<h3>${bases.length ? 'Aucun résultat' : 'Aucune base documentaire'}</h3>
      <p>${bases.length ? 'Essayez un autre nom de base.' : isAdmin() ?
        'Créez une base pour importer des fichiers' + (server.web_sites_enabled ? ', associer un dossier ou indexer un site public.' : ' ou associer un dossier.') :
        'Contactez votre administrateur pour ajouter des documents.'}</p></div>`;
    return;
  }
  list.innerHTML = items.map(b => `<article class="base" data-id="${esc(b.id)}">
    <div class="base-info">
      <span class="avatar">${icon(b.site_url ? 'globe' : 'folder')}</span>
      <div><h2>${esc(b.name)}</h2>
      <p class="caption">${count(b.documents, b.site_url ? 'page' : 'document')} · ${count(b.chunks, 'extrait')}${b.has_context ? ' · Note de contexte' : ''}</p>
      ${b.site_url ? siteInfo(b, server.web_sites_enabled) : ''}
      ${isAdmin() ? `<p class="path">Identifiant <code>${esc(b.id)}</code>${b.path && !b.site_url ? ' · ' + esc(b.path) : ''}</p>` : ''}${progress(b)}</div>
      <button class="btn" data-action="ask">Interroger ${icon('arrow')}</button>
    </div>
    <div class="base-actions">
      <button class="link" data-action="files">${icon('doc')}${b.site_url ? 'Pages' : 'Documents'}</button>
      <button class="link" data-action="context">${icon('edit')}Contexte</button>
      ${isAdmin() ? `${b.site_url ? '' : `<button class="link" data-action="upload">${icon('upload')}Importer</button>`}
       <button class="link" data-action="rescan" ${indexBusy(b) || (b.site_url && !server.web_sites_enabled) ? 'disabled' : ''}>${icon('refresh')}Synchroniser</button>
       <button class="bare danger" data-action="remove" aria-label="Retirer la base ${esc(b.name)}" title="Retirer cette base">${icon('trash')}</button>` : ''}
    </div>
  </article>`).join('');
}
$('#filter').oninput = renderCatalog;
$('#list').onclick = handle(async e => {
  const button = e.target.closest('button');
  if (!button) return;
  const base = bases.find(b => b.id === button.closest('.base').dataset.id);
  if (!base) return;
  switch (button.dataset.action) {
    case 'ask':
      if (generation) return toast('Arrêtez la génération en cours avant de changer de conversation.');
      setScope([base.id]);
      newConversation();
      break;
    case 'files': await documentsForBase(base); break;
    case 'context': await contextEditor(base); break;
    case 'upload': uploadDialog(base); break;
    case 'remove': confirmRemove(base); break;
    case 'rescan': {
      button.disabled = true;
      button.textContent = 'Synchronisation…';
      try {
        const result = await request(baseURL(base.id) + '/rescan', 'POST');
        if (result.error) throw new Error(result.error);
        if (result.status === 'pending') {
          watchUntil = Date.now() + 30000;
          toast('Actualisation du site en cours.');
        } else toast(result.failed?.length ? `Échec de lecture pour ${count(result.failed.length, 'fichier')}.` : 'Synchronisation effectuée.');
      } finally {
        renderCatalog();
        await loadBases();
      }
    }
  }
});

function createBase() {
  let mode = 'files';
  showDialog('Nouvelle base documentaire', `<form id="create-base">
    <p class="lead">Toutes les personnes connectées disposant de l’accès à cette base pourront consulter ses documents.</p>
    <label for="base-name">Nom de la base</label>
    <input id="base-name" required autofocus maxlength="120" placeholder="Ex. Délibérations du conseil municipal">
    <div class="source-tabs" role="group" aria-label="Source des documents">
      <button type="button" data-mode="files" aria-pressed="true">${icon('upload')}Fichiers</button>
      <button type="button" data-mode="folder" aria-pressed="false">${icon('folder')}Dossier serveur</button>
      ${server.web_sites_enabled ? `<button type="button" data-mode="site" aria-pressed="false">${icon('globe')}Site internet</button>` : ''}
    </div>
    <p data-panel="files">Vous pourrez sélectionner plusieurs fichiers après la création de la base.</p>
    <div data-panel="folder" hidden>
      <label for="base-path">Chemin dans ${esc(server.root || '/documents')}</label>
      <input id="base-path" maxlength="4096" placeholder="Ex. services/urbanisme" spellcheck="false">
      <p class="caption">Indiquez un dossier existant. Ses modifications seront indexées automatiquement.</p>
    </div>
    <div data-panel="site" hidden>
      <label for="site-url">Adresse publique du site ou de la rubrique</label>
      <input id="site-url" type="url" maxlength="2048" placeholder="https://www.exemple.fr/" autocomplete="off" spellcheck="false" aria-describedby="site-hint">
      <p class="caption" id="site-hint">Indiquez l’adresse HTTPS finale du site ou d’une rubrique, sans identifiant ni paramètres. Public AI indexe les pages HTML publiques accessibles et conserve les liens vers les formulaires détectés. La copie locale se synchronise chaque jour.</p>
    </div>
    <div class="actions"><button type="button" class="btn" data-close>Annuler</button>
      <button type="submit" class="btn primary">Créer la base</button></div></form>`);
  const choose = next => {
    mode = next;
    for (const button of all('#create-base [data-mode]')) button.setAttribute('aria-pressed', String(mode === button.dataset.mode));
    for (const panel of all('#create-base [data-panel]')) {
      panel.hidden = mode !== panel.dataset.panel;
      const field = panel.querySelector('input');
      if (field) {
        field.disabled = panel.hidden;
        field.required = !panel.hidden;
      }
    }
    $('#modal-error').hidden = true;
  };
  choose(mode);
  for (const button of all('#create-base [data-mode]')) button.onclick = () => choose(button.dataset.mode);
  $('#create-base').onsubmit = dialogAction(async () => {
    const path = mode === 'folder' ? $('#base-path').value.trim() : '';
    const site = mode === 'site' ? $('#site-url').value.trim() : '';
    const name = $('#base-name').value.trim();
    if (!name) throw new Error('Saisissez un nom de base.');
    if (mode === 'folder' && !path) throw new Error('Indiquez le chemin du dossier.');
    if (mode === 'site' && !site) throw new Error('Indiquez une adresse HTTPS.');
    const base = await request('/affaires', 'POST', { name, ...(path ? {path} : {}), ...(site ? {site_url: site} : {}) });
    $('#filter').value = '';
    watchUntil = Date.now() + 30000;
    setScope([base.id]);
    modal.close();
    await loadBases();
    if (mode === 'files') uploadDialog(base);
    else {
      showView('catalog');
      toast(site ? 'Base créée. Vous pourrez interroger les pages dès leur indexation.' : 'Base créée. L’indexation démarre en arrière-plan.');
    }
  });
}
$('#create').onclick = createBase;

function confirmRemove(base) {
  showDialog('Retirer la base', `<p>Retirer « ${esc(base.name)} » pour tous les utilisateurs&nbsp;? ${base.site_url ? 'La copie locale des pages sera supprimée.' : 'Les documents d’origine resteront sur le serveur.'} Les conversations liées seront conservées en base de données mais ne seront plus consultables.</p>
    <div class="actions"><button class="btn" data-close>Annuler</button>
    <button class="btn primary danger" id="remove">Retirer de l’index</button></div>`);
  $('#remove').onclick = dialogAction(async () => {
    await request(baseURL(base.id), 'DELETE');
    modal.close();
    await loadBases();
    setScope(selected);
    toast('Base retirée.');
  });
}

async function documentsForBase(base, query = '') {
  const { documents } = await request(baseURL(base.id) + '/documents');
  showDialog(base.name, `
    <p class="lead">${base.site_url ? count(documents.length, 'page') + ' dans la copie locale. Les liens ouvrent le site public.' : count(documents.length, 'document') + ' dans le dossier'}</p>
    <input type="search" id="doc-filter" placeholder="Rechercher…" aria-label="${base.site_url ? 'Filtrer les pages' : 'Filtrer les documents'}" autofocus>
    <div class="doc-list"></div>
    <div class="actions"><button id="refresh-docs" class="btn">${icon('refresh')}Actualiser</button>
    ${isAdmin() && !base.site_url ? `<button class="btn primary" id="import">${icon('upload')}Importer</button>` : ''}</div>`, true);
  const field = $('#doc-filter');
  const list = $('.doc-list');
  field.value = query;
  const filter = () => {
    // Filtrer toute la copie, mais ne pas créer des milliers de liens d’un coup.
    const term = field.value.trim();
    const found = term ? documents.filter(doc => matches(doc.name + ' ' + (doc.url || ''), term)) : documents;
    list.scrollTop = 0;
    list.innerHTML = found.length ? '' : `<p class="lead">${base.site_url ? 'Aucune page trouvée.' : 'Aucun document trouvé.'}</p>`;
    const more = document.createElement('button');
    more.className = 'link';
    let start = 0;
    const append = () => {
      more.remove();
      const batch = found.slice(start, start + 100);
      list.insertAdjacentHTML('beforeend', batch.map(doc => `<div>${doc.url ? externalLink(doc.url, doc.name) : docLink(base.id, doc.name)}
        <span class="caption">${bytes(doc.size)} · ${doc.indexed ? 'Indexé' : 'Non indexé'}</span></div>`).join(''));
      start += batch.length;
      if (start < found.length) {
        more.textContent = `Afficher la suite (${start} sur ${found.length})`;
        list.append(more);
      }
    };
    more.onclick = append;
    append();
  };
  field.oninput = filter;
  $('#refresh-docs').onclick = dialogAction(() => documentsForBase(base, field.value));
  if ($('#import')) $('#import').onclick = () => uploadDialog(base);
  filter();
}

function uploadDialog(base) {
  const destinations = bases.filter(b => !b.site_url);
  if (!destinations.length) return createBase();
  const id = base?.id || [...selected][0];
  const limit = server.max_upload_mb;
  const accept = fileInput.accept;
  showDialog('Importer des documents', `<form id="upload">
    <label for="destination">Base de destination</label>
    <select id="destination">${destinations.map(b => `<option value="${esc(b.id)}" ${b.id === id ? 'selected' : ''}>${esc(b.name)}</option>`).join('')}</select>
    <label for="files" class="drop">
      ${icon('upload')}<strong>Déposez vos fichiers ou cliquez pour les choisir</strong>
      <span>PDF, DOCX, ODT, XLSX, CSV, TXT et MD${limit ? ` · ${Number(limit)} Mo maximum par fichier` : ''}</span>
      <input id="files" type="file" accept="${accept}" multiple>
    </label>
    <div id="queue"></div>
    <p class="caption">Chaque fichier sera visible par toutes les personnes connectées disposant de l’accès à cette base. Les fichiers existants sont conservés.</p>
    <p role="status" id="upload-progress"></p>
    <div class="actions"><button type="button" class="btn" data-close>Fermer</button>
      <button type="submit" class="btn primary" disabled>Importer</button></div></form>`);
  let files = [];
  const submit = $('#upload [type=submit]');
  const renderFiles = () => {
    $('#queue').innerHTML = files.map(f => `<p>${esc(f.name)} · ${bytes(f.size)}</p>`).join('');
    submit.disabled = !files.length;
    submit.textContent = files.length ? `Importer (${files.length})` : 'Importer';
  };
  $('#files').onchange = e => { files = [...e.target.files]; renderFiles(); };
  $('.drop').ondragover = e => { e.preventDefault(); $('.drop').classList.add('over'); };
  $('.drop').ondragleave = () => $('.drop').classList.remove('over');
  $('.drop').ondrop = e => {
    e.preventDefault();
    $('.drop').classList.remove('over');
    if (locked) return;
    $('#files').value = '';
    files = [...e.dataTransfer.files];
    renderFiles();
  };
  $('#upload').onsubmit = dialogAction(async () => {
    const target = $('#destination').value;
    const failed = [], errors = [];
    let done = 0;
    for (const [i, file] of files.entries()) {
      $('#upload-progress').textContent = `Envoi ${i + 1}/${files.length} · ${file.name}`;
      try {
        if (limit && file.size > limit * 1024 ** 2) throw new Error('Fichier trop volumineux.');
        if (!accept.split(',').some(ext => file.name.toLowerCase().endsWith(ext))) throw new Error('Format non accepté.');
        const data = new FormData();
        data.append('file', file);
        await request(baseURL(target) + '/documents', 'POST', data);
        done++;
      } catch (error) {
        failed.push(file);
        errors.push(`${file.name} — ${error.message}`);
      }
    }
    const summary = `${count(done, 'fichier')} reçu${done > 1 ? 's' : ''}.${done ? ' Indexation en arrière-plan.' : ''}`;
    if (done) watchUntil = Date.now() + 30000;
    if (done && !messages.length && !generation) setScope([target]);
    if (failed.length) {
      files = failed;
      $('#files').value = '';
      renderFiles();
      $('#upload-progress').textContent = summary;
      report(new Error(errors.join('\n')));
    } else {
      modal.close();
      toast(summary);
    }
    await loadBases();
  });
}

async function contextEditor(base) {
  const url = baseURL(base.id) + '/context';
  const data = await request(url);
  showDialog('Note de contexte', `<p class="lead">Cette note accompagne les questions sur la base « ${esc(base.name)} ».</p>
    <textarea id="note" rows="12" maxlength="50000" aria-label="Note de contexte" placeholder="Aucune note pour cette base." ${isAdmin() ? '' : 'readonly'}>${esc(data.content)}</textarea>
    ${isAdmin() ? `<div class="actions">
      <button class="btn" id="regenerate">${icon('refresh')}Régénérer</button>
      <button class="btn primary" id="save">Enregistrer</button></div>
      <div id="replace" hidden><p>La régénération remplacera la note enregistrée et les modifications en cours.</p>
      <div class="actions"><button class="btn" id="keep">Annuler</button><button class="btn primary danger" id="confirm">Remplacer la note</button></div></div>` : ''}`, true);
  if (!isAdmin()) return;
  $('#save').onclick = dialogAction(async () => {
    await request(url, 'PUT', { content: $('#note').value });
    modal.close();
    toast('Note enregistrée.');
    await loadBases();
  });
  $('#regenerate').onclick = () => { $('#replace').hidden = false; $('#keep').focus(); };
  $('#keep').onclick = () => { $('#replace').hidden = true; };
  $('#confirm').onclick = dialogAction(async () => {
    $('#confirm').textContent = 'Génération…';
    try {
      $('#note').value = (await request(url + '/regenerate', 'POST')).content;
      $('#replace').hidden = true;
      $('#regenerate').textContent = 'Note régénérée';
      await loadBases();
    } finally { $('#confirm').textContent = 'Remplacer la note'; }
  });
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

/* Le serveur associe chaque fil à son propriétaire et conserve son historique. */
async function loadHistory() {
  const ticket = ++historyRequest;
  const data = await request('/conversations');
  if (ticket !== historyRequest) return;
  conversations = data.conversations;
  renderHistory();
}

function renderHistory() {
  const items = conversations.filter(c => matches(c.title, $('#history-query').value));
  $('#history').innerHTML = items.map(c => `<div class="history-item ${c.id === current ? 'active' : ''}" data-id="${esc(c.id)}">
    <button class="open-conversation" title="${esc(c.title)}">${icon('chat')}<span>${esc(c.title)}</span></button>
    <button class="bare" aria-label="Options de la conversation ${esc(c.title)}" title="Options">${icon('more')}</button>
  </div>`).join('') || `<p>${conversations.length ? 'Aucune conversation trouvée.' : 'Vos conversations apparaîtront ici.'}</p>`;
}

$('#filter-history').onclick = () => {
  const filter = $('#history-query');
  filter.hidden = !filter.hidden;
  $('#filter-history').setAttribute('aria-expanded', String(!filter.hidden));
  filter.value = '';
  if (!filter.hidden) filter.focus();
  renderHistory();
};
$('#history-query').oninput = renderHistory;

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
  conversationRequest++;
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
$('#history').onclick = handle(async e => {
  const button = e.target.closest('button');
  if (!button) return;
  if (generation) return toast('Arrêtez la génération en cours avant de changer de conversation.');
  const id = button.closest('[data-id]').dataset.id;
  const item = conversations.find(c => c.id === id);
  if (!item) return;
  if (!button.classList.contains('open-conversation')) return conversationOptions(item);
  const ticket = ++conversationRequest;
  const data = await request(conversationURL(id));
  if (ticket !== conversationRequest || generation) return;
  current = id;
  messages = data.messages || [];
  resetThread();
  setScope(data.grounding || [], { opening: true });
  setAttachment(messages.findLast(m => m.role === 'user')?.attachment || null);
  showView('workspace');
  messages.forEach(addMessage);
  renderHistory();
  scrollThread();
});

function conversationOptions(item) {
  const url = conversationURL(item.id);
  showDialog('Modifier la conversation', `<form id="rename">
    <label for="title">Titre</label>
    <input id="title" value="${esc(item.title)}" required maxlength="120" autofocus>
    <div class="actions"><button type="button" class="link danger" id="delete">${icon('trash')}Supprimer</button>
    <button type="submit" class="btn primary">Enregistrer</button></div></form>`);
  $('#rename').onsubmit = dialogAction(async () => {
    const title = $('#title').value.trim();
    if (!title) throw new Error('Le titre est obligatoire.');
    await request(url, 'PUT', { title });
    modal.close();
    await loadHistory();
  });
  $('#delete').onclick = () => {
    showDialog('Supprimer la conversation', `<p>Supprimer définitivement « ${esc(item.title)} », ses messages et ses pièces jointes&nbsp;?</p>
      <div class="actions"><button class="btn" data-close>Annuler</button>
      <button class="btn danger primary" id="confirm">Supprimer</button></div>`);
    $('#confirm').onclick = dialogAction(async () => {
      await request(url, 'DELETE');
      modal.close();
      if (current === item.id) newConversation();
      await loadHistory();
    });
  };
}

$('#export').onclick = () => {
  const title = conversations.find(c => c.id === current)?.title || 'Conversation';
  const lines = [`# ${title}`, session.organization, new Date().toLocaleDateString('fr-FR')];
  for (const m of messages) {
    if (m.role === 'user') {
      lines.push('## Question', m.content);
      if (m.attachment) lines.push('Pièce jointe · ' + pageLabel({ title: m.attachment.name }, 'markdown'));
      continue;
    }
    const refs = pageReferences(m.sources);
    lines.push('## Réponse', cite(m.content, refs, 'markdown'));
    for (const item of m.warnings || []) lines.push(`> ${cite(item, refs, 'markdown')}`);
    if (m.verdict?.verdict) {
      const method = m.verdict.method === 'extractive' ? 'Contrôle des extraits' : 'Contrôle automatique';
      lines.push(`${method} · ${m.verdict.verdict}`);
    }
    for (const source of m.sources || []) {
      const label = source.kind === 'web' || source.kind === 'site'
        ? pageLabel(pageReference(source), 'markdown') : pageLabel({ title: source.source }, 'markdown');
      lines.push(`- ${label}${source.page ? ` · p. ${source.page}` : ''}`);
    }
  }
  // Le lecteur Markdown utilisé pour ouvrir l’export peut interpréter le HTML.
  const text = lines.join('\n\n').replace(/</g, '&lt;').replace(/!\[/g, '!\\[');
  const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'conversation-public-ai.md';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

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

async function readEvents(response, receive) {
  if (!response.body) throw new Error('Réponse vide du serveur.');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const lines = buffer.split('\n');
      buffer = lines.pop();
      if (done) lines.push(buffer);
      for (const line of lines) if (line.trim()) receive(JSON.parse(line));
      if (done) return;
    }
  } finally { reader.releaseLock(); }
}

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

function sendQuestion(payload, signal) {
  if (attachment instanceof File) {
    const form = new FormData();
    form.append('file', attachment);
    form.append('payload', JSON.stringify(payload));
    return request('/chat/attachment', 'POST', form, signal);
  }
  if (attachment?.personalId) payload.personal_document_id = attachment.personalId;
  else if (attachment) payload.attachment_id = attachment.id;
  return request('/chat', 'POST', payload, signal);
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
  conversationRequest++;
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
      conversations.unshift(data);
      renderHistory();
    }
    const response = await sendQuestion({ message, affaires, conversation_id: current, ...web }, controller.signal);
    let completed = false;
    await readEvents(response, event => {
      switch (event.type) {
        case 'status': pendingView.status(event.text); break;
        case 'attachment': user.attachment = event.attachment; break;
        case 'sources':
          draft.sources = event.sources || [];
          if (draft.content) pendingView.update(draft);
          break;
        case 'retrieval': draft.probes = event.probes || []; break;
        case 'warning': draft.warnings.push(event.text); break;
        case 'token': draft.content += event.text; pendingView.update(draft); break;
        case 'revised': draft.content = event.text; pendingView.update(draft); break;
        case 'verdict': draft.verdict = event; break;
        case 'error': throw new Error(event.text || 'Échec de la génération.');
        case 'done': completed = true; break;
      }
    });
    controller.signal.throwIfAborted();
    if (!completed) throw new Error('La connexion a été interrompue avant la fin de la réponse.');
    if (!draft.content.trim() && !draft.warnings.length) throw new Error('Le moteur n’a renvoyé aucune réponse.');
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

const appReady = boot();
let polling = false;
setInterval(async () => {
  if (document.hidden || !session.authenticated || session.must_change_password || polling || !$('#loading').hidden) return;
  // Suivre de près les imports et synchronisations. Espacer ensuite les requêtes
  // pour limiter le trafic lorsque de nombreux agents gardent leur fenêtre ouverte.
  const follow = Date.now() < watchUntil || bases.some(indexBusy);
  if (!follow && Date.now() - lastBaseCheck < (lastView === 'catalog' ? 15000 : 60000)) return;
  polling = true;
  try { await loadBases(); } catch { /* Le contrôle de l’état du serveur signale les pannes. */ }
  finally { polling = false; }
}, 5000);
setInterval(() => {
  if (!document.hidden && session.authenticated && !session.must_change_password) refreshStatus();
}, 30000);
