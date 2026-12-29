'use strict';

// Ce transport remplace api.js dans la seule distribution statique.
let demoProfile = 'camille';
function demoActor() {
  return demoDirectory.users.find(person => person.id === demoProfile);
}
function demoBases() {
  return demoDirectory.visibleBases(demoActor(), demoLibrary.bases);
}
async function request(path, method = 'GET', body, signal) {
  signal?.throwIfAborted();
  const actor = demoActor();
  if (path === '/session') return {
    organization:'Paris · Démonstration', authenticated:true, auth_required:false,
    user_id:actor.id, role:actor.role, name:actor.name, email:actor.email
  };
  if (path === '/status') return {
    status:'ok',chat_model:'Sans modèle',max_upload_mb:50,
    web_search_enabled:false,web_sites_enabled:false,verify_enabled:false
  };
  if (path.startsWith('/admin/')) return demoDirectory.request(path,method,body,actor);
  if (path.startsWith('/chat')) return demoChat.request(path,method,body,actor,demoBases());
  const api = path.startsWith('/conversations') ? demoChat : demoLibrary;
  return structuredClone(api.request(path,method,body,actor,demoBases()));
}
