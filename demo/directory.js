'use strict';

// Annuaire fictif de la démonstration statique. Seul l’état de l’onglet est modifié.
const demoDirectory = (() => {
  const users = [], groups = [], events = [];
  const profiles = new Set(['alice', 'camille', 'lina']);
  const now = () => new Date().toISOString();
  const copy = value => JSON.parse(JSON.stringify(value));
  let serial;

  function record(actor, action, target, created_at = now()) {
    events.unshift({ created_at, actor, action, target });
    if (events.length > 100) events.pop();
  }

  // Une modification depuis la fiche d’un groupe se reflète aussi sur ses membres, et inversement.
  function link(rows, field, id, selection) {
    const chosen = new Set(selection);
    for (const row of rows) {
      row[field] = row[field].filter(value => value !== id);
      if (chosen.has(row.id)) row[field].push(id);
    }
  }

  function reset() {
    users.length = groups.length = events.length = serial = 0;
    const ago = minutes => new Date(Date.now() - minutes * 60000).toISOString();
    for (const [id, name, minutes] of [
      ['alice', 'Alice Fontaine', 2], ['camille', 'Camille Martin', 23],
      ['lina', 'Lina Robert', 78], ['mehdi', 'Mehdi Lenoir', 240]
    ]) {
      users.push({
        id, name, email: id + '@example.test', role: id === 'alice' ? 'admin' : 'user',
        active: true, all_bases: false, bases: [], groups: [], must_change_password: false,
        created_at: ago(14400), last_login_at: ago(minutes)
      });
    }
    groups.push(
      { id: 'vie', name: 'Vie associative', description: 'Réservations de salles et vie locale',
        members: ['camille', 'lina'], all_bases: false, bases: ['salles'] },
      { id: 'technique', name: 'Services techniques', description: 'Gestion des équipements',
        members: ['camille'], all_bases: false, bases: ['materiel'] },
      { id: 'accueil', name: 'Accueil du public', description: 'Orientation des usagers',
        members: ['mehdi'], all_bases: true, bases: [] }
    );
    for (const group of groups) link(users, 'groups', group.id, group.members);
    record(users[0].email, 'Compte créé', users[2].email, users[2].created_at);
    record(users[0].email, 'Groupe créé', groups[1].name, ago(7200));
    record(users[0].email, 'Groupe modifié', groups[0].name, ago(130));
  }

  function visibleBases(user, bases) {
    const member = users.find(row => row.id === user?.id);
    if (!member?.active) return [];
    const sources = [member, ...groups.filter(group => member.groups.includes(group.id))];
    if (member.role === 'admin' || sources.some(source => source.all_bases)) return bases.slice();
    const allowed = new Set(sources.flatMap(source => source.bases));
    return bases.filter(base => allowed.has(base.id));
  }

  function ids(values = [], rows) {
    if (!Array.isArray(values) || values.length > 10000 ||
        values.some(id => typeof id !== 'string' || !/^[a-zA-Z0-9._-]{1,64}$/.test(id)
          || (rows && !rows.some(row => row.id === id)))) {
      throw new Error('Compte, groupe ou base introuvable. Actualisez la liste.');
    }
    return [...new Set(values)];
  }

  function flag(value, fallback = false) {
    if (value === undefined) return fallback;
    if (typeof value !== 'boolean') throw new Error('Vérifiez les options sélectionnées.');
    return value;
  }

  function passwordChange(data) {
    // Le mot de passe n’entre jamais dans l’annuaire, une réponse ou le journal.
    const value = data.password;
    if (typeof value !== 'string' || !value.trim() || Array.from(value).length < 15 || Array.from(value).length > 256) {
      throw new Error('Le mot de passe doit comporter de 15 à 256 caractères.');
    }
    return flag(data.must_change_password, true);
  }

  function account(data, old, admin) {
    const email = typeof data.email === 'string' ? data.email.trim().toLowerCase() : '';
    if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
      throw new Error('Adresse électronique invalide.');
    }
    if (users.some(row => row !== old && row.email === email)) {
      throw new Error('Cette adresse électronique est déjà utilisée.');
    }
    const role = data.role ?? 'user', active = flag(data.active, true);
    if (!['user', 'admin'].includes(role)) throw new Error('Rôle invalide.');
    if (old === admin && (!active || role !== 'admin')) {
      throw new Error('Vous devez conserver votre accès administrateur.');
    }
    if (profiles.has(old?.id) && (old.email !== email || old.role !== role || !active)) {
      throw new Error('Ce profil de démonstration conserve son adresse, son rôle et son accès. Essayez sur un nouveau compte.');
    }
    return {
      email, role, active, groups: ids(data.groups, groups),
      must_change_password: old ? old.must_change_password : passwordChange(data),
      created_at: old?.created_at ?? now(), last_login_at: old?.last_login_at ?? null
    };
  }

  function team(data, old, name) {
    if (groups.some(row => row !== old && row.name.toLowerCase() === name.toLowerCase())) {
      throw new Error('Un groupe porte déjà ce nom.');
    }
    const description = data.description ?? '';
    if (typeof description !== 'string' || description.length > 500 || description.includes('\0')) {
      throw new Error('La description doit comporter 500 caractères au maximum.');
    }
    return { description: description.trim(), members: ids(data.members, users) };
  }

  function request(path, method = 'GET', body, actor) {
    const admin = users.find(row => row.id === actor?.id);
    if (!admin?.active || admin.role !== 'admin') throw new Error('Accès réservé à l’administration.');
    if (path === '/admin/audit' && method === 'GET') return { events: copy(events) };
    const route = /^\/admin\/(users|groups)(?:\/([\w.-]+)(?:\/(password|revoke))?)?$/.exec(path);
    if (!route) throw new Error('Opération indisponible dans la démonstration.');
    const [, kind, id, operation] = route;
    const user = kind === 'users', rows = user ? users : groups;
    const data = body ?? {};
    const old = id && rows.find(row => row.id === id);
    if (id && !old) throw new Error(user ? 'Compte introuvable.' : 'Groupe introuvable.');
    if (!id && method === 'GET') {
      return { [kind]: copy(rows).sort((a, b) => a.name.localeCompare(b.name, 'fr')) };
    }
    if (operation) {
      if (!user || method !== 'POST') throw new Error('Action indisponible.');
      if (operation === 'password') {
        if (old === admin) throw new Error('Utilisez le changement de mot de passe de votre profil.');
        old.must_change_password = passwordChange(data);
      }
      record(admin.email, operation === 'password' ? 'Mot de passe réinitialisé' : 'Sessions révoquées', old.email);
      return { ok: true };
    }
    const opposite = user ? groups : users;
    const field = user ? 'members' : 'groups';
    if (old && method === 'DELETE') {
      if (user && profiles.has(old.id)) {
        throw new Error('Ce profil est nécessaire à la démonstration. Essayez sur un autre compte.');
      }
      if (old === admin) throw new Error('Vous ne pouvez pas supprimer votre propre compte.');
      link(opposite, field, id, []);
      rows.splice(rows.indexOf(old), 1);
      record(admin.email, user ? 'Compte supprimé' : 'Groupe supprimé', user ? old.email : old.name);
      return { ok: true };
    }
    if (method !== (old ? 'PUT' : 'POST')) throw new Error('Opération indisponible dans la démonstration.');
    const name = typeof data.name === 'string' ? data.name.trim() : '';
    if (!name || name.length > 120 || /\p{C}|[\u2028\u2029]/u.test(name)) {
      throw new Error('Indiquez un nom de 1 à 120 caractères sur une seule ligne.');
    }
    const item = {
      name, all_bases: flag(data.all_bases), bases: ids(data.bases),
      ...(user ? account(data, old, admin) : team(data, old, name)),
      id: id || kind + '-' + ++serial
    };
    let action = (user ? 'Compte ' : 'Groupe ') + (old ? 'modifié' : 'créé');
    if (old && user && old.active !== item.active) action = item.active ? 'Compte réactivé' : 'Compte désactivé';
    else if (old && user && old.role !== item.role) action = 'Rôle modifié';
    record(admin.email, action, user ? item.email : name);
    if (old) Object.assign(old, item);
    else rows.push(item);
    link(opposite, field, item.id, user ? item.groups : item.members);
    return copy(item);
  }

  reset();
  return { reset, users, groups, events, visibleBases, request };
})();
