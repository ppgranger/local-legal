'use strict';

// La connexion ne connaît ni le catalogue ni la structure de l’historique.
function createLogin({
  ui, request, updateSession, endSession, stopGeneration, baseCount, onReady,
  browser = window
}) {
  const { $, all, handle, showDialog, toast, mobile } = ui;
  let session = {};
  const isAdmin = () => session.role === 'admin';

  // Les onglets partagent les cookies de session. Au changement de compte,
  // effacer les documents et conversations encore affichés pour le compte précédent.
  const sessionChanges = typeof browser.BroadcastChannel === 'function' ? new browser.BroadcastChannel('ll:session') : null;
  if (sessionChanges) sessionChanges.onmessage = () => browser.location.reload();
  browser.addEventListener('pageshow', event => { if (event.persisted) browser.location.reload(); });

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
        browser.sessionStorage.setItem('public-ai:password-changed', '1');
        browser.location.reload();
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
      <dt>Rôle</dt><dd>${role}</dd><dt>Bases accessibles</dt><dd>${baseCount()}</dd></dl>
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
    stopGeneration();
    await request('/session', 'DELETE');
    endSession();
    sessionChanges?.postMessage('logout');
    browser.location.reload();
  });

  async function boot(data) {
    try {
      session = data || await request('/session');
      updateSession(session);
      all('[data-org]').forEach(el => { el.textContent = session.organization || 'Espace documentaire'; });
      $('#loading').hidden = true;
      $('#login').hidden = session.authenticated && !session.must_change_password;
      $('#app').hidden = !$('#login').hidden;
      $('#sign-in').hidden = !!session.must_change_password;
      $('#renew').hidden = !session.must_change_password;
      if (!session.authenticated) {
        if (browser.sessionStorage.getItem('public-ai:password-changed')) {
          browser.sessionStorage.removeItem('public-ai:password-changed');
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
      await onReady();
    } catch (error) {
      $('#login').hidden = $('#app').hidden = true;
      $('#loading').hidden = $('#retry').hidden = false;
      $('#loading p').textContent = error.message;
    }
  }
  $('#retry').onclick = () => browser.location.reload();

  return { boot };
}
