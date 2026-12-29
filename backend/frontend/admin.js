'use strict';

// L’annuaire affiche uniquement les droits du service. Le serveur arbitre chaque requête.
const openAdmin = (() => {
  const page = $('#admin');
  const sections = {
    users: ['Utilisateurs', 'user', 'Nouvel utilisateur'],
    groups: ['Groupes', 'building', 'Nouveau groupe'],
    access: ['Accès par base', 'folder'],
    audit: ['Journal', 'activity']
  };
  const pageSize = 20;
  const dates = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'short', timeStyle: 'short' });
  const sortNames = (a, b) => a.name.localeCompare(b.name, 'fr', { sensitivity: 'base' });
  const fold = value => value.trim().normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
  const checked = value => value ? 'checked' : '';
  const allAccess = item => item.role === 'admin' || item.all_bases;
  let section = 'users', offset = 0, ticket = 0;
  let users, groups, events, libraries, groupById;

  function memberships(person) {
    return person.groups.map(id => groupById.get(id)).filter(Boolean);
  }

  function grants(person) {
    const inherited = memberships(person);
    if (allAccess(person) || inherited.some(allAccess)) return null;
    return new Set([...person.bases, ...inherited.flatMap(group => group.bases)]);
  }

  function accessLabel(item) {
    const ids = item.groups ? grants(item) : item.all_bases ? null : item.bases;
    if (ids === null) return 'Toutes les bases';
    const n = ids.size ?? ids.length;
    return n ? count(n, 'base') : 'Aucune base';
  }

  function origin(person, baseId) {
    const routes = memberships(person)
      .filter(group => group.all_bases || group.bases.includes(baseId))
      .map(group => `Groupe « ${group.name} »`);
    if (person.role === 'admin') routes.unshift('Administration');
    else if (person.all_bases) routes.unshift('Accès direct à toutes les bases');
    else if (person.bases.includes(baseId)) routes.unshift('Accès direct');
    return routes.join(' · ');
  }

  function options(rows) {
    return rows.map(row => `<option value="${esc(row.id)}">${esc(row.name)}</option>`).join('');
  }

  function searchTools() {
    const hint = { users: 'Nom, e-mail ou groupe', groups: 'Nom ou description',
      access: 'Nom ou e-mail', audit: 'Auteur, action ou cible' }[section];
    return `<div class="dir-tools">
      ${section === 'access' ? `<select id="dir-base" aria-label="Base documentaire">
        ${libraries.length ? options(libraries) : '<option>Aucune base</option>'}</select>` : ''}
      <div class="dir-search">${icon('find')}
        <input type="search" id="admin-search" placeholder="${hint}" aria-label="Rechercher par ${hint.toLowerCase()}">
      </div>
      ${section === 'users' ? `<select id="dir-role" aria-label="Filtrer par rôle">
        <option value="">Tous les rôles</option><option value="user">Lecteurs</option>
        <option value="admin">Administrateurs</option></select>
        <select id="dir-status" aria-label="Filtrer par état">
        <option value="">Tous les états</option><option value="active">Actifs</option>
        <option value="inactive">Désactivés</option><option value="pending">Mot de passe à changer</option>
      </select>` : ''}
    </div>`;
  }

  function draw() {
    const create = sections[section][2];
    page.innerHTML = `<div class="inner">
      <div class="page-head">
        <h1 tabindex="-1">Administration</h1>
        <div class="dir-toolbar">
          <button type="button" class="bare" data-refresh title="Actualiser" aria-label="Actualiser">${icon('refresh')}</button>
          ${create ? `<button type="button" class="btn primary" id="admin-create">${icon('plus')}${create}</button>` : ''}
        </div>
      </div>
      <div class="dir-tabs" role="group" aria-label="Rubriques de l’administration">
        ${Object.entries(sections).map(([key, [title, symbol]]) => {
          const total = { users: users.length, groups: groups.length }[key];
          return `<button type="button" data-section="${key}" aria-pressed="${key === section}">
            ${icon(symbol)}${title}${total == null ? '' : `<span class="count">${total}</span>`}</button>`;
        }).join('')}
      </div>
      ${searchTools()}
      <div id="dir-list"></div>
      <p class="dir-note">${icon(section === 'audit' ? 'activity' : 'shield')}<span>${{
        users: 'Les conversations et les documents personnels restent privés. Les clés d’accès se gèrent séparément.',
        groups: 'Chaque membre cumule les accès de ses groupes et ceux accordés à son compte.',
        access: 'Seuls les comptes actifs avec un accès à cette base figurent ici. Les clés d’accès se gèrent séparément.',
        audit: 'Les 100 dernières opérations sont affichées, de la plus récente à la plus ancienne. Les heures sont celles de votre appareil.'
      }[section]}</span></p>
    </div>`;
    page.scrollTop = 0;
    renderRows();
  }

  function personLabel(person) {
    const parts = person.name.trim().split(/\s+/);
    const initials = parts.slice(0, 1).concat(parts.length > 1 ? parts.at(-1) : [])
      .map(s => Array.from(s)[0]).join('').toUpperCase();
    return `<div class="dir-profile">
      <span class="avatar" aria-hidden="true">${esc(initials)}</span>
      <div><strong>${esc(person.name)}</strong>${person.id === session.user_id ? ' <small>(vous)</small>' : ''}
      <small>${esc(person.email)}</small></div>
    </div>`;
  }

  function editButton(item) {
    const label = `Modifier ${esc(item.name)}`;
    return `<td class="dir-edit"><button type="button" class="bare" data-edit="${esc(item.id)}"
      aria-label="${label}" title="${label}">${icon('edit')}</button></td>`;
  }

  function userRow(person) {
    const memberOf = memberships(person).map(group => group.name);
    const status = person.active ? 'Actif' : 'Désactivé';
    const admin = person.role === 'admin';
    return `<tr>
      <td>${personLabel(person)}</td>
      <td><span class="dir-role ${admin ? 'dir-admin' : ''}">${admin ? 'Administrateur' : 'Lecteur'}</span></td>
      <td class="dir-scope">${esc(memberOf.join(', ') || 'Aucun groupe')}
        <small>${accessLabel(person)}</small></td>
      <td><span class="dir-status ${person.active ? 'enabled' : ''}">${status}</span>
        ${person.must_change_password ? '<small>Mot de passe à changer</small>' : ''}</td>
      ${editButton(person)}</tr>`;
  }

  function groupRow(group) {
    return `<tr><td><div class="dir-profile"><span class="avatar">${icon('building')}</span>
      <div><strong>${esc(group.name)}</strong><small>${esc(group.description)}</small></div></div></td>
      <td>${count(group.members.length, 'membre')}</td><td>${accessLabel(group)}</td>${editButton(group)}</tr>`;
  }

  function eventRow(event) {
    return `<tr><td>${esc(dates.format(new Date(event.created_at)))}</td>
      <td>${esc(event.actor)}</td><td><strong>${esc(event.action)}</strong></td><td>${esc(event.target)}</td></tr>`;
  }

  function results() {
    const search = fold($('#admin-search').value);
    const matches = text => fold(text).includes(search);
    if (section === 'audit') return [
      ['Date', 'Auteur', 'Action', 'Cible'], eventRow,
      events.filter(e => matches([e.actor, e.action, e.target].join(' ')))
    ];
    if (section === 'groups') return [
      ['Groupe', 'Effectif', 'Accès', ''], groupRow, groups.filter(g => matches(`${g.name} ${g.description}`))
    ];
    if (section === 'access') {
      const base = $('#dir-base').value;
      return [['Utilisateur', 'Origine des droits', ''],
        person => `<tr><td>${personLabel(person)}</td><td>${esc(origin(person, base))}</td>${editButton(person)}</tr>`,
        libraries.length ? users.filter(p => p.active && origin(p, base) && matches(`${p.name} ${p.email}`)) : []];
    }
    const role = $('#dir-role').value, status = $('#dir-status').value;
    return [['Utilisateur', 'Rôle', 'Groupes et accès', 'État', ''], userRow, users.filter(p =>
      (!role || role === p.role) && (!status || { active: p.active, inactive: !p.active, pending: p.must_change_password }[status])
      && matches([p.name, p.email, ...memberships(p).map(g => g.name)].join(' ')))];
  }

  function renderRows() {
    const [columns, render, rows] = results();
    const list = $('#dir-list');
    const total = rows.length;
    if (!total) {
      let help = 'Modifiez votre recherche ou vos filtres.';
      if (section === 'users' && !users.length) help = 'Créez un premier compte avec « Nouvel utilisateur ».';
      if (section === 'groups' && !groups.length) help = 'Créez un groupe pour attribuer les mêmes bases à plusieurs agents.';
      if (section === 'access' && !$('#admin-search').value) help = libraries.length
        ? 'Aucun compte actif ne peut consulter cette base.' : 'Créez une base documentaire pour consulter ses accès.';
      if (section === 'audit' && !events.length) help = 'Les opérations sur les comptes et les groupes apparaîtront ici.';
      list.innerHTML = `<div class="empty" role="status">${icon(sections[section][1])}<h3>Aucun résultat</h3><p>${help}</p></div>`;
      return;
    }
    if (offset >= total) offset = Math.floor((total - 1) / pageSize) * pageSize;
    const end = Math.min(offset + pageSize, total);
    list.innerHTML = `<div class="dir-frame"><table class="dir-${section}" aria-label="${sections[section][0]}">
      <thead><tr>${columns.map(title => `<th scope="col">${title}</th>`).join('')}</tr></thead>
      <tbody>${rows.slice(offset, end).map(render).join('')}</tbody></table></div>
      ${total <= pageSize ? '' : `<div class="dir-pagination">
        <span role="status">${offset + 1} à ${end} sur ${total}</span>
        <button type="button" class="btn" data-step="-1" ${offset ? '' : 'disabled'}>Précédent</button>
        <button type="button" class="btn" data-step="1" ${end < total ? '' : 'disabled'}>Suivant</button></div>`}`;
  }

  async function refresh(preserve = false) {
    const id = ++ticket;
    const filters = preserve ? all('#admin .dir-tools :is(input, select)').map(el => [el.id, el.value]) : [];
    const scroll = preserve ? page.scrollTop : 0;
    page.innerHTML = '<div class="inner"><p class="working" role="status">Chargement de l’annuaire…</p></div>';
    try {
      const [people, teams, log, data] = await Promise.all([
        request('/admin/users'), request('/admin/groups'), request('/admin/audit'), request('/affaires')
      ]);
      if (id !== ticket) return;
      users = people.users.sort(sortNames);
      groups = teams.groups.sort(sortNames);
      groupById = new Map(groups.map(g => [g.id, g]));
      libraries = data.affaires.sort(sortNames);
      events = log.events;
      draw();
      for (const [field, value] of filters) {
        const el = $('#' + field);
        el.value = value;
        if (el.selectedIndex === -1) el.selectedIndex = 0;
      }
      if (filters.length) renderRows();
      page.scrollTop = scroll;
      if (!page.hidden && !modal.open) $('#admin h1').focus({ preventScroll: true });
    } catch (error) {
      if (id !== ticket || error.name === 'AbortError') return;
      page.innerHTML = `<div class="inner"><h1>Administration</h1><p class="error" role="alert">${esc(error.message)}</p>
        <button type="button" class="link" data-refresh>${icon('refresh')}Réessayer</button></div>`;
    }
  }

  function choices(key, rows, ids, emptyText) {
    if (!rows.length) return `<p class="caption">${emptyText}</p>`;
    const selected = new Set(ids);
    return `<div class="dir-choices">${rows.length > 6 ? `<input type="search" aria-label="Filtrer les ${key === 'members' ? 'membres' : key === 'groups' ? 'groupes' : 'bases'}" placeholder="Filtrer…">` : ''}
      <div class="dir-options">${rows.map(item => {
        const note = { groups: item.all_bases ? 'Toutes les bases' : count(item.bases?.length, 'base'),
          members: item.email + (item.active ? '' : ' · Désactivé'), bases: item.path_exists === false ? 'Indisponible' : '' }[key];
        return `<label><input type="checkbox" name="${key}" value="${esc(item.id)}" ${checked(selected.has(item.id))}>
          <span>${esc(item.name)}${note ? `<small>${esc(note)}</small>` : ''}</span></label>`;
      }).join('')}<span class="caption" hidden>Aucun résultat</span></div></div>`;
  }

  function passwordFields() {
    return `<div class="dir-password">
      <label for="dir-password">Mot de passe</label>
      <div><input id="dir-password" name="password" type="password" autocomplete="new-password"
          spellcheck="false" required minlength="15" maxlength="256" placeholder="15 caractères minimum">
        <button type="button" class="bare" id="dir-reveal" aria-label="Afficher le mot de passe">${icon('eye')}</button>
        <button type="button" class="btn" id="dir-generate">Générer</button>
      </div>
      <label class="dir-check"><input type="checkbox" name="must_change_password" checked>
        Imposer un changement de mot de passe à la prochaine connexion</label>
      <p class="caption">Transmettez le mot de passe par un canal sécurisé. Aucun e-mail automatique ne sera envoyé.</p>
    </div>`;
  }

  function bindPassword() {
    const field = $('#dir-password');
    if (!field) return;
    const toggle = visible => {
      field.type = visible ? 'text' : 'password';
      $('#dir-reveal').innerHTML = icon(visible ? 'eye-off' : 'eye');
      $('#dir-reveal').setAttribute('aria-label', visible ? 'Masquer le mot de passe' : 'Afficher le mot de passe');
    };
    $('#dir-reveal').onclick = () => toggle(field.type === 'password');
    $('#dir-generate').onclick = () => {
      const bytes = crypto.getRandomValues(new Uint8Array(18));
      field.value = btoa(String.fromCharCode(...bytes));
      field.setCustomValidity('');
      toggle(true);
      field.select();
    };
    modal.addEventListener('close', () => { field.value = ''; }, { once: true });
  }

  function controls(label, danger = false) {
    return `<div class="actions">
      <button type="button" class="btn" data-close>Annuler</button>
      <button type="submit" class="btn primary${danger ? ' danger' : ''}">${label}</button></div>`;
  }

  function bindForm(form, fn) {
    bindPassword();
    form.oninput = event => event.target.setCustomValidity('');
    form.onsubmit = async event => {
      event.preventDefault();
      const pwd = form.elements.password, name = form.elements.namedItem('name');
      if (pwd && (Array.from(pwd.value).length < 15 || !pwd.value.trim())) {
        pwd.setCustomValidity('Saisissez un mot de passe de 15 à 256 caractères, avec au moins un caractère autre qu’une espace.');
      }
      if (name && !name.value.trim()) name.setCustomValidity('Saisissez un nom.');
      if (!form.reportValidity()) return;
      await dialogAction(fn)();
      if (modal.open && !$('#modal-error').hidden) $('#modal-error').scrollIntoView({ block: 'nearest' });
    };
  }

  function saved(message, keepFilters = true) {
    modal.close();
    toast(message);
    if (!keepFilters) offset = 0;
    return refresh(keepFilters);
  }

  function operation(kind, item, action) {
    const user = kind === 'users';
    const url = `/admin/${kind}/${encodeURIComponent(item.id)}`;
    const name = `<strong>${esc(user ? item.email : item.name)}</strong>`;
    const reset = action === 'reset', revoke = action === 'revoke';
    const noun = user ? 'le compte' : 'le groupe';
    const title = reset ? 'Réinitialiser le mot de passe' : revoke ? 'Fermer les sessions' : `Supprimer ${noun}`;
    const detail = reset ? `Le nouveau mot de passe remplacera celui de ${name} et fermera toutes les sessions de ce compte.`
      : revoke ? `Toutes les sessions de ${name} seront fermées. Le compte restera actif et pourra se reconnecter.`
      : user ? `Le compte ${name}, ses conversations et ses documents personnels seront définitivement supprimés. Les bases partagées seront conservées.`
      : `Les membres de ${name} perdront les accès accordés par ce groupe. Leurs comptes, leurs autres accès et les bases seront conservés.`;
    showDialog(title, `<form id="directory-confirm"><p>${detail}</p>
      ${reset ? passwordFields() : ''}${controls(reset ? 'Réinitialiser' : revoke ? title : 'Supprimer', !reset)}</form>`);
    const form = $('#directory-confirm');
    bindForm(form, async () => {
      if (reset) {
        await request(url + '/password', 'POST', {
          password: form.elements.password.value, must_change_password: form.elements.must_change_password.checked
        });
      } else if (revoke) await request(url + '/revoke', 'POST');
      else await request(url, 'DELETE');
      await saved(reset ? 'Mot de passe réinitialisé.' : revoke ? 'Sessions fermées.' : user ? 'Compte supprimé.' : 'Groupe supprimé.');
    });
  }

  function editor(kind, item) {
    const user = kind === 'users', editing = Boolean(item), self = editing && user && item.id === session.user_id;
    const noun = user ? 'un utilisateur' : 'un groupe';
    const path = '/admin/' + kind;
    const data = item || { name: '', email: '', role: 'user', active: true, description: '' };
    showDialog(editing ? (user ? 'Modifier le compte' : 'Modifier le groupe') : `Créer ${noun}`, `
      <form id="directory-form" autocomplete="off">
        <div class="dir-fields">
          <div><label for="dir-name">${user ? 'Nom complet' : 'Nom du groupe'}</label>
            <input id="dir-name" name="name" maxlength="120" value="${esc(data.name)}" required autofocus
             placeholder="${user ? 'Camille Martin' : 'Ex. Urbanisme'}"></div>
          ${user ? `<div><label for="dir-email">Adresse e-mail</label>
            <input id="dir-email" name="email" type="email" autocomplete="off" spellcheck="false"
              maxlength="254" value="${esc(data.email)}" required placeholder="agent@exemple.fr"></div>
          <div><label for="dir-user-role">Rôle</label>
            <select id="dir-user-role" name="role" ${self ? 'disabled' : ''}>
              <option value="user">Lecteur</option><option value="admin" ${data.role === 'admin' ? 'selected' : ''}>Administrateur</option>
            </select></div>
          <label class="dir-check"><input type="checkbox" name="active" ${checked(data.active)} ${self ? 'disabled' : ''}>Compte actif</label>`
          : `<div><label for="dir-description">Description (facultative)</label>
            <textarea name="description" rows="1" maxlength="500" id="dir-description">${esc(data.description)}</textarea></div>`}
        </div>
        ${user && !editing ? passwordFields() : ''}
        ${user && editing ? `<p class="caption">Dernière connexion · ${item.last_login_at ? dates.format(new Date(item.last_login_at)) : 'Jamais'}
          ${item.must_change_password ? ' · Changement de mot de passe requis' : ''}</p>` : ''}
        <div class="dir-fields dir-grants">
          <fieldset><legend>${user ? 'Groupes' : 'Membres'}</legend>
            ${user ? choices('groups', groups, data.groups, 'Aucun groupe créé.') : choices('members', users, data.members, 'Aucun compte créé.')}
          </fieldset>
          <fieldset id="dir-permissions"><legend>${user ? 'Accès directs' : 'Bases du groupe'}</legend>
            <label class="dir-check"><input type="checkbox" name="all_bases" ${checked(data.all_bases)}>Toutes les bases actuelles et futures</label>
            <div id="dir-individual">${choices('bases', libraries, data.bases, 'Aucune base créée.')}</div>
          </fieldset>
          <p id="dir-admin-help" hidden>Les administrateurs gèrent les comptes, les groupes et toutes les bases.</p>
        </div>
        <div class="dir-preview" role="status">${icon('shield')}<div></div></div>
        ${editing && !self ? `<div class="dir-operations">
          ${user ? `<button type="button" class="link" data-operation="reset">${icon('lock')}Réinitialiser le mot de passe</button>
          <button type="button" class="link" data-operation="revoke">${icon('logout')}Fermer les sessions</button>` : ''}
          <button type="button" class="link danger" data-operation="delete">${icon('trash')}Supprimer ${user ? 'le compte' : 'le groupe'}</button>
        </div>` : ''}
        ${controls(editing ? 'Enregistrer' : user ? 'Créer le compte' : 'Créer le groupe')}
      </form>`, true);
    const form = $('#directory-form');
    const value = key => form.elements.namedItem(key).value.trim();
    const ids = key => all(`#directory-form [name="${key}"]:checked`).map(el => el.value);

    function grantsFromForm() {
      const all_bases = form.elements.all_bases.checked;
      const direct = { all_bases, bases: all_bases ? [] : ids('bases') };
      return user ? { ...direct, groups: ids('groups'), role: value('role'), active: form.elements.active.checked }
        : { ...direct, members: ids('members') };
    }

    function preview() {
      const draft = grantsFromForm();
      const admin = draft.role === 'admin';
      $('#dir-permissions').hidden = admin;
      $('#dir-admin-help').hidden = !admin;
      $('#dir-individual').hidden = draft.all_bases;
      const labels = [];
      if (user && !draft.active) labels.push('Le compte désactivé ne peut pas se connecter.');
      if (!user) labels.push(count(draft.members.length, 'membre'));
      if (user && !allAccess(draft)) {
        const groups = memberships(draft);
        const inherited = groups.filter(group => group.all_bases || group.bases.length);
        if (inherited.length) labels.push('Accès hérités de ' + inherited.map(g => `« ${g.name} »`).join(', '));
      }
      const selected = user ? grants(draft) : draft.all_bases ? null : new Set(draft.bases);
      if (selected === null) labels.push('Les prochaines bases seront aussi accessibles.');
      else if (selected.size) labels.unshift(libraries.filter(b => selected.has(b.id)).map(b => b.name).join(', '));
      else if (user) labels.push('Le lecteur peut utiliser ses propres documents.');
      const text = $('#directory-form .dir-preview div');
      text.innerHTML = `<strong>${accessLabel(draft)}</strong>${labels.length ? ' · ' + esc(labels.join(' · ')) : ''}`;
    }

    form.onchange = preview;
    preview();
    all('#directory-form .dir-choices input[type=search]').forEach(field => {
      field.oninput = () => {
        const needle = fold(field.value);
        const labels = [...field.parentElement.querySelectorAll('label')];
        labels.forEach(label => label.hidden = !fold(label.textContent).includes(needle));
        field.parentElement.querySelector('.dir-options > .caption').hidden = labels.some(label => !label.hidden);
      };
      field.onkeydown = event => { if (event.key === 'Enter') event.preventDefault(); };
    });
    all('#directory-form [data-operation]').forEach(button => {
      button.onclick = () => operation(kind, item, button.dataset.operation);
    });
    bindForm(form, async () => {
      const body = { name: value('name'), ...grantsFromForm() };
      if (user) {
        body.email = value('email');
        if (!editing) {
          body.password = form.elements.password.value;
          body.must_change_password = form.elements.must_change_password.checked;
        }
      } else body.description = value('description');
      const result = await request(editing ? path + '/' + encodeURIComponent(item.id) : path, editing ? 'PUT' : 'POST', body);
      if (self && result.email !== item.email) return location.reload();
      if (self) {
        session.name = result.name;
        $('#my-name').textContent = session.name;
      }
      await saved(editing ? 'Modifications enregistrées.' : user ? 'Compte créé.' : 'Groupe créé.', editing);
    });
  }

  page.oninput = event => {
    if (event.target.closest('.dir-tools')) {
      offset = 0;
      renderRows();
    }
  };

  page.onclick = event => {
    const button = event.target.closest('button');
    if (!button && !event.target.closest('tr') || locked) return;
    if (button?.hasAttribute('data-refresh')) return refresh(true);
    if (button?.dataset.section) {
      section = button.dataset.section;
      offset = 0;
      draw();
      $(`#admin [data-section="${section}"]`).focus();
      return;
    }
    if (button?.dataset.step) {
      offset += Number(button.dataset.step) * pageSize;
      renderRows();
      page.scrollTop = 0;
      $('#admin-search').focus({ preventScroll: true });
      return;
    }
    const kind = section === 'access' ? 'users' : section;
    if (button?.id === 'admin-create') return editor(kind);
    const edit = event.target.closest('tr')?.querySelector('[data-edit]');
    if (edit) editor(kind, (kind === 'groups' ? groups : users).find(item => item.id === edit.dataset.edit));
  };

  return async function openAdmin() {
    if (!isAdmin()) return;
    showView('admin');
    section = 'users';
    offset = 0;
    await refresh();
  };
})();
