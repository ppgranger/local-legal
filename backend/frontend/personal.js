'use strict';

(() => {
  const endpoint = '/me/documents';
  const date = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium' });
  const sortNames = new Intl.Collator('fr-FR', { numeric: true, sensitivity: 'base' });
  let library, requestId = 0, uploading = false;

  function mount() {
    $('#personal').innerHTML = `<div class="inner">
      <button class="link return" id="personal-back">${icon('back')}Conversation</button>
      <div class="page-head">
        <h1>Mes documents</h1>
        <button class="btn primary" id="personal-import" disabled>${icon('upload')}Importer</button>
        <input id="personal-files" type="file" accept="${esc(fileInput.accept)}" multiple hidden>
      </div>
      <p class="lead">${icon('lock')} Ces fichiers restent privés. Vous seul pouvez les interroger ou les télécharger.</p>
      <div id="personal-usage" hidden>
        <div><strong id="personal-total"></strong><span id="personal-size"></span></div>
        <progress id="personal-space" aria-label="Espace personnel utilisé"></progress>
        <p id="personal-limit"></p>
      </div>
      <p id="personal-progress" role="status"></p>
      <p id="personal-errors" class="error" role="alert" hidden></p>
      <div id="personal-controls" hidden>
        <input id="personal-query" type="search" aria-label="Rechercher un document par nom" placeholder="Rechercher par nom…">
        <select id="personal-sort" aria-label="Trier les documents">
          <option value="recent">Plus récents</option>
          <option value="name">Nom de A à Z</option>
          <option value="size">Plus volumineux</option>
        </select>
      </div>
      <div id="personal-list"></div>
      <p id="personal-hint" class="small" hidden>Au premier envoi, une copie du texte est enregistrée dans la conversation. Supprimer le fichier ici ne supprime pas cette copie.</p>
    </div>`;
    $('#personal-back').onclick = () => showView('workspace');
    $('#personal-query').oninput = render;
    $('#personal-sort').onchange = render;
    $('#personal-import').onclick = () => $('#personal-files').click();
    $('#personal-files').onchange = handle(() => upload([...$('#personal-files').files]));
    $('#personal-list').onclick = async event => {
      const button = event.target.closest('button[data-personal]');
      if (!button) return;
      const item = library.documents.find(doc => doc.id === button.dataset.id);
      if (!item) return;
      if (button.dataset.personal === 'delete') return confirmDelete(item);
      try {
        await usePersonalDocument({ id: item.id, name: item.name, size: item.size });
      } catch (error) { report(error); }
    };
  }

  function row(item) {
    const name = esc(item.name), id = esc(item.id);
    const ext = esc(item.name.split('.').pop().toUpperCase());
    return `<li>
      <span class="personal-format" data-format="${ext}" aria-hidden="true">${ext}</span>
      <div><h2>${name}</h2><p class="caption">${bytes(item.size)} · Importé le ${date.format(new Date(item.created_at))}</p></div>
      <div class="personal-actions">
        <button class="btn" data-personal="ask" data-id="${id}" aria-label="Interroger ${name}">Interroger ${icon('arrow')}</button>
        <a class="bare" href="${endpoint}/${encodeURIComponent(item.id)}/file" data-personal="download"
          aria-label="Télécharger ${name}" title="Télécharger" download>${icon('download')}</a>
        <button class="bare" data-personal="delete" data-id="${id}" aria-label="Supprimer ${name}" title="Supprimer">${icon('trash')}</button>
      </div>
    </li>`;
  }

  function render() {
    const { documents, used_bytes, quota_bytes, max_documents, max_upload_bytes } = library;
    $('#personal-usage').hidden = false;
    $('#personal-controls').hidden = $('#personal-hint').hidden = !documents.length;
    $('#personal-total').textContent = count(documents.length, 'document') + ' sur ' + max_documents;
    $('#personal-size').textContent = bytes(used_bytes) + ' sur ' + bytes(quota_bytes);
    $('#personal-space').max = quota_bytes;
    $('#personal-space').value = used_bytes;
    $('#personal-limit').textContent = `PDF, DOCX, ODT, XLSX, CSV, TXT et MD · ${bytes(max_upload_bytes)} par fichier au maximum`;
    const visible = documents.filter(item => matches(item.name, $('#personal-query').value));
    const order = $('#personal-sort').value;
    if (order === 'name') visible.sort((a, b) => sortNames.compare(a.name, b.name));
    if (order === 'size') visible.sort((a, b) => b.size - a.size);
    $('#personal-list').innerHTML = visible.length
      ? `<ul>${visible.map(row).join('')}</ul>`
      : `<div class="empty">${icon(documents.length ? 'find' : 'doc')}<p>${documents.length
        ? 'Aucun fichier ne correspond à ce nom.'
        : 'Importez un premier document pour le retrouver et l’interroger dans de nouvelles conversations.'}</p></div>`;
  }

  async function refresh() {
    const id = ++requestId;
    const data = await request(endpoint);
    if (id !== requestId) return;
    library = data;
    render();
    $('#personal-import').disabled = uploading;
  }

  async function upload(files) {
    if (!files.length || uploading) return;
    uploading = true;
    $('#personal-import').disabled = true;
    $('#personal-files').value = '';
    $('#personal-errors').hidden = true;
    const errors = [];
    let imported = 0;
    try {
      for (const [i, file] of files.entries()) {
        $('#personal-progress').textContent = `Import ${i + 1}/${files.length} · ${file.name}`;
        try {
          if (file.size > library.max_upload_bytes) throw new Error('Fichier trop volumineux.');
          const form = new FormData();
          form.append('file', file);
          await request(endpoint, 'POST', form);
          imported++;
        } catch (error) {
          if (error.name === 'AbortError') throw error;
          errors.push(file.name + ' — ' + error.message);
        }
      }
      $('#personal-errors').hidden = !errors.length;
      $('#personal-errors').textContent = errors.join('\n');
      if (imported) {
        $('#personal-query').value = '';
        $('#personal-sort').value = 'recent';
        await refresh();
        toast(count(imported, 'document') + (imported === 1 ? ' importé.' : ' importés.'));
      }
    } finally {
      uploading = false;
      $('#personal-progress').textContent = '';
      $('#personal-import').disabled = false;
    }
  }

  function confirmDelete(item) {
    showDialog('Supprimer ce document ?', `<p>Le fichier « ${esc(item.name)} » sera définitivement retiré de votre espace personnel. Les copies du texte dans vos conversations seront conservées.</p>
      <div class="actions"><button class="btn" data-close autofocus>Annuler</button>
      <button class="btn primary danger" id="personal-delete">Supprimer</button></div>`);
    $('#personal-delete').onclick = dialogAction(async () => {
      await request(endpoint + '/' + encodeURIComponent(item.id), 'DELETE');
      modal.close();
      if (!generation && attachment?.personalId === item.id) setAttachment(null);
      await refresh();
      toast('Document supprimé.');
    });
  }

  window.openPersonal = async function openPersonal() {
    showView('personal');
    if (!$('#personal-list')) mount();
    if (uploading) return;
    $('#personal-errors').hidden = true;
    $('#personal-query').value = '';
    $('#personal-progress').textContent = 'Chargement des documents…';
    try {
      await refresh();
    } finally {
      if (!uploading) $('#personal-progress').textContent = '';
    }
  };
})();
