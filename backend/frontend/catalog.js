'use strict';

// Une seule instance suit les imports et maintient la liste des bases à jour.
function createCatalog({
  ui, request, getServer, isAdmin, acceptedTypes, indexBusy,
  setScope, getSelection, onBases, canSelectDestination, newConversation,
  isGenerating, visible, canPoll
}) {
  const { $, all, modal, handle, showDialog, dialogAction, toast, report,
    matches, showView, isLocked } = ui;
  const baseURL = id => '/affaires/' + encodeURIComponent(id);
  let bases = [], baseRequest = 0, watchUntil = 0, lastBaseCheck = 0;

  async function loadBases(first = false) {
    const ticket = ++baseRequest;
    const data = await request('/affaires');
    if (ticket !== baseRequest) return;
    lastBaseCheck = Date.now();
    if (!first && JSON.stringify(data.affaires) === JSON.stringify(bases)) return;
    bases = data.affaires;
    onBases(bases, first);
    $('#base-count').textContent = bases.length;
    if (visible()) renderCatalog();
  }

  let polling = false;
  async function poll() {
    if (polling || !canPoll()) return;
    // Suivre de près les imports et synchronisations. Espacer ensuite les requêtes
    // pour limiter le trafic lorsque de nombreux agents gardent leur fenêtre ouverte.
    const follow = Date.now() < watchUntil || bases.some(indexBusy);
    if (!follow && Date.now() - lastBaseCheck < (visible() ? 15000 : 60000)) return;
    polling = true;
    try { await loadBases(); } catch { /* Le contrôle de l’état du serveur signale les pannes. */ }
    finally { polling = false; }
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
          'Créez une base pour importer des fichiers' + (getServer().web_sites_enabled ? ', associer un dossier ou indexer un site public.' : ' ou associer un dossier.') :
          'Contactez votre administrateur pour ajouter des documents.'}</p></div>`;
      return;
    }
    list.innerHTML = items.map(b => `<article class="base" data-id="${esc(b.id)}">
      <div class="base-info">
        <span class="avatar">${icon(b.site_url ? 'globe' : 'folder')}</span>
        <div><h2>${esc(b.name)}</h2>
        <p class="caption">${count(b.documents, b.site_url ? 'page' : 'document')} · ${count(b.chunks, 'extrait')}${b.has_context ? ' · Note de contexte' : ''}</p>
        ${b.site_url ? siteInfo(b, getServer().web_sites_enabled) : ''}
        ${isAdmin() ? `<p class="path">Identifiant <code>${esc(b.id)}</code>${b.path && !b.site_url ? ' · ' + esc(b.path) : ''}</p>` : ''}${progress(b)}</div>
        <button class="btn" data-action="ask">Interroger ${icon('arrow')}</button>
      </div>
      <div class="base-actions">
        <button class="link" data-action="files">${icon('doc')}${b.site_url ? 'Pages' : 'Documents'}</button>
        <button class="link" data-action="context">${icon('edit')}Contexte</button>
        ${isAdmin() ? `${b.site_url ? '' : `<button class="link" data-action="upload">${icon('upload')}Importer</button>`}
         <button class="link" data-action="rescan" ${indexBusy(b) || (b.site_url && !getServer().web_sites_enabled) ? 'disabled' : ''}>${icon('refresh')}Synchroniser</button>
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
        if (isGenerating()) return toast('Arrêtez la génération en cours avant de changer de conversation.');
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
        ${getServer().web_sites_enabled ? `<button type="button" data-mode="site" aria-pressed="false">${icon('globe')}Site internet</button>` : ''}
      </div>
      <p data-panel="files">Vous pourrez sélectionner plusieurs fichiers après la création de la base.</p>
      <div data-panel="folder" hidden>
        <label for="base-path">Chemin dans ${esc(getServer().root || '/documents')}</label>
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
      setScope(getSelection());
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
    const id = base?.id || [...getSelection()][0];
    const limit = getServer().max_upload_mb;
    const accept = acceptedTypes();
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
      if (isLocked()) return;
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
      if (done && canSelectDestination()) setScope([target]);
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

  return { loadBases, renderCatalog, createBase, poll };
}
