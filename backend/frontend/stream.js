'use strict';

// Le lecteur traite les coupures au milieu d’un caractère UTF-8 ou d’un objet JSON.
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

// Le transport peut livrer un flux HTTP ou une réponse préparée en mémoire.
function createChatStream(request) {
  function sendQuestion(payload, attachment, signal) {
    if (attachment instanceof File) {
      const form = new FormData();
      form.append('file', attachment);
      form.append('payload', JSON.stringify(payload));
      return request('/chat/attachment', 'POST', form, signal);
    }
    if (attachment?.personalId) payload = { ...payload, personal_document_id: attachment.personalId };
    else if (attachment) payload = { ...payload, attachment_id: attachment.id };
    return request('/chat', 'POST', payload, signal);
  }

  return async function streamQuestion({ payload, attachment, signal, user, draft, view }) {
    const response = await sendQuestion(payload, attachment, signal);
    let completed = false;
    await readEvents(response, event => {
      switch (event.type) {
        case 'status': view.status(event.text); break;
        case 'attachment': user.attachment = event.attachment; break;
        case 'sources':
          draft.sources = event.sources || [];
          if (draft.content) view.update(draft);
          break;
        case 'retrieval': draft.probes = event.probes || []; break;
        case 'warning': draft.warnings.push(event.text); break;
        case 'token': draft.content += event.text; view.update(draft); break;
        case 'revised': draft.content = event.text; view.update(draft); break;
        case 'verdict': draft.verdict = event; break;
        case 'error': throw new Error(event.text || 'Échec de la génération.');
        case 'done': completed = true; break;
      }
    });
    signal.throwIfAborted();
    if (!completed) throw new Error('La connexion a été interrompue avant la fin de la réponse.');
    if (!draft.content.trim() && !draft.warnings.length) throw new Error('Le moteur n’a renvoyé aucune réponse.');
  };
}
