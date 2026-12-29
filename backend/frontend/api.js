'use strict';

// Transport HTTP du service local. Les réponses de conversation restent des flux.
async function request(path, method = 'GET', body, signal) {
  const started = sessionId;
  const options = { method, signal, cache: 'no-store', credentials: 'same-origin' };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  let result;
  try {
    result = await fetch(path, options);
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('Serveur inaccessible. Vérifiez la connexion puis réessayez.');
  }
  if (started !== sessionId) throw new DOMException('Session terminée', 'AbortError');
  if (result.status === 401 && path !== '/session') {
    location.reload();
    throw new DOMException('Session expirée', 'AbortError');
  }
  if (!result.ok) {
    const data = await result.json().catch(() => ({}));
    throw new Error(typeof data.detail === 'string' ? data.detail :
      `Opération impossible (erreur ${result.status}).${result.status === 422 ? ' Vérifiez les champs saisis.' : ''}`);
  }
  if (path === '/chat' || path === '/chat/attachment') return result;
  return result.status === 204 ? {} : await result.json();
}
