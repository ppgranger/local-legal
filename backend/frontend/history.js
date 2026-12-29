'use strict';

// Les tickets empêchent une requête tardive de rouvrir un ancien fil.
function createHistory({
  ui, request, organization, currentId, getMessages,
  isGenerating, openThread, newConversation
}) {
  const { $, modal, handle, showDialog, dialogAction, toast, matches } = ui;
  const conversationURL = id => '/conversations/' + encodeURIComponent(id);
  let conversations = [], historyRequest = 0, conversationRequest = 0;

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
    $('#history').innerHTML = items.map(c => `<div class="history-item ${c.id === currentId() ? 'active' : ''}" data-id="${esc(c.id)}">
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

  $('#history').onclick = handle(async e => {
    const button = e.target.closest('button');
    if (!button) return;
    if (isGenerating()) return toast('Arrêtez la génération en cours avant de changer de conversation.');
    const id = button.closest('[data-id]').dataset.id;
    const item = conversations.find(c => c.id === id);
    if (!item) return;
    if (!button.classList.contains('open-conversation')) return conversationOptions(item);
    const ticket = ++conversationRequest;
    const data = await request(conversationURL(id));
    if (ticket !== conversationRequest || isGenerating()) return;
    openThread(id, data);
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
        if (currentId() === item.id) newConversation();
        await loadHistory();
      });
    };
  }

  $('#export').onclick = () => {
    const title = conversations.find(c => c.id === currentId())?.title || 'Conversation';
    const lines = [`# ${title}`, organization(), new Date().toLocaleDateString('fr-FR')];
    for (const m of getMessages()) {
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
    download(text);
  };

  function download(text) {
    const url = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'conversation-public-ai.md';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function prune(live) {
    conversations = conversations.filter(c => (c.grounding || []).every(id => live.has(id)));
    renderHistory();
  }

  function remember(data) {
    conversations.unshift(data);
    renderHistory();
  }

  function invalidate() { conversationRequest++; }

  return { loadHistory, renderHistory, prune, remember, invalidate };
}
