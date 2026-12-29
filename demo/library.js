'use strict';

// Démonstration en mémoire. Les deux originaux reproduisent les fichiers de examples/.
const demoLibrary = (() => {
  const rules = `# Réservation des salles municipales

Document fictif pour tester l’assistant. Ce texte ne décrit aucune collectivité réelle.

## Dépôt de la demande

Les associations adressent leur dossier au service Vie associative au moins 30 jours
avant la manifestation. Le dossier contient le formulaire signé, une attestation
d’assurance en cours de validité et une estimation du nombre de participants.

## Examen

Le service Vie associative accuse réception sous cinq jours ouvrés. La réservation
est confirmée uniquement après la signature de la convention de mise à disposition.

## Capacité des salles

La salle des Tilleuls accueille 80 personnes assises. La salle du Parc accueille
45 personnes assises. Ces capacités correspondent à une disposition en conférence.

## Annulation

L’association doit prévenir le service par écrit dès qu’elle souhaite annuler.
`;
  const equipment = `Salle;Nombre de micros;Vidéoprojecteur;Boucle auditive
Tilleuls;3;Oui;Oui
Parc;1;Oui;Non
`;
  const samples = Object.freeze({
    'note-accueil.txt': 'La réunion des associations commence à 9 h dans la salle des Tilleuls. Deux agents accueillent les participants à partir de 8 h 30.',
    'programme.txt': 'Le forum des associations propose deux ateliers. À 10 h, les bénévoles découvrent les outils numériques. À 14 h, les responsables préparent le budget annuel.'
  });
  const bases = [], catalog = new Map(), personal = new Map();
  let nextId = 0;
  const file = (name, text) => ({ id: 'doc-' + ++nextId, name, text, size: new Blob([text]).size, created_at: new Date().toISOString() });
  const summary = ({ id, name, size, created_at }) => ({ id, name, size, created_at });

  function addBase(id, name, files = [], context = '') {
    const base = { id, name, path: '/documents/' + id, path_exists: true, indexing: { state: 'done' },
      documents: files.length, chunks: files.length, has_context: Boolean(context) };
    bases.push(base);
    catalog.set(id, { files, context });
    return { ...base };
  }

  function reset() {
    bases.length = nextId = 0;
    catalog.clear();
    personal.clear();
    addBase('salles', 'Salles municipales', [file('reservation_salles.md', rules)],
      'Règles de réservation des salles des Tilleuls et du Parc par les associations.');
    addBase('materiel', 'Équipements', [file('equipement.csv', equipment)],
      'Inventaire du matériel audiovisuel et des équipements d’accessibilité des salles.');
  }

  function privateFiles(actor) {
    if (!actor?.id || actor.active === false) throw new Error('Choisissez un compte actif.');
    if (!personal.has(actor.id)) {
      const files = [];
      if (actor.id === 'camille') {
        files.push(file('Suivi des inscriptions.txt', 'Le forum des associations compte 65 participants inscrits. La liste définitive sera transmise au service Vie associative le 12 mai.'));
        files.push(file('Préparation du forum.txt', 'Prévoir trois micros et vérifier le fonctionnement de la boucle auditive avant l’ouverture de la salle des Tilleuls.'));
      } else if (actor.id === 'alice') {
        files.push(file('Calendrier des services.txt', 'La revue des habilitations des services est prévue le 4 juin. Chaque responsable doit vérifier la liste de son équipe avant le 31 mai.'));
      } else if (actor.id === 'lina') {
        files.push(file('Accueil des associations.txt', 'La permanence des associations a lieu chaque mercredi de 14 h à 17 h. Prévoir un exemplaire du règlement et un formulaire par association.'));
      }
      personal.set(actor.id, files);
    }
    return personal.get(actor.id);
  }

  function sourcePerso(actor, id) {
    const doc = privateFiles(actor).find(item => item.id === id);
    if (!doc) throw new Error('Document personnel introuvable.');
    return { id, name: doc.name, size: doc.size, text: doc.text };
  }

  function source(id, doc = catalog.get(id)?.files[0]) {
    return doc ? { affaire: id, source: doc.name, page: null, excerpt: doc.text } : null;
  }

  function allowed(id, visibleBases) {
    const base = bases.find(item => item.id === id);
    if (!base || !visibleBases.some(item => item.id === id)) throw new Error('Base inaccessible.');
    return base;
  }

  function importSample(files, data) {
    // Seul le nom sert à choisir un texte prédéfini. Aucun contenu local n’est lu.
    const name = data.get('file')?.name;
    if (!Object.hasOwn(samples, name)) throw new Error('Choisissez un fichier de démonstration.');
    if (files.some(item => item.name === name)) throw new Error('Un fichier de ce nom existe déjà.');
    return file(name, samples[name]);
  }

  function search(data, visibleBases) {
    const fold = value => value.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
    const terms = [...new Set(fold(data.message).match(/[a-z]{3,}|\d+/g))]
      .filter(word => !/^(les|des|une|dans|pour|quel|quelle|quels|quelles|avec|sont|est|comment|faut|sur)$/.test(word));
    const hits = [];
    for (const id of new Set(data.affaires)) {
      const base = allowed(id, visibleBases);
      for (const doc of catalog.get(id).files) {
        const text = fold(base.name + ' ' + doc.name + ' ' + doc.text);
        const score = terms.filter(word => text.includes(word.replace(/s$/, ''))).length;
        if (score) hits.push({ score, item: source(id, doc) });
      }
    }
    hits.sort((a, b) => b.score - a.score);
    return { mode: 'lexical', sources: hits.slice(0, 12).map(hit => hit.item) };
  }

  function request(path, method = 'GET', data, actor, visibleBases) {
    if (!actor?.id || actor.active === false) throw new Error('Choisissez un compte actif.');
    const [area, id, action, sub] = path.split('?')[0].slice(1).split('/');
    if (area === 'search' && method === 'POST') return search(data, visibleBases);
    if (area === 'me' && id === 'documents') {
      const files = privateFiles(actor);
      if (!action && method === 'GET') return {
        documents: files.map(summary), used_bytes: files.reduce((total, doc) => total + doc.size, 0),
        quota_bytes: 500 * 1024 ** 2, max_documents: 200, max_upload_bytes: 50 * 1024 ** 2
      };
      if (!action && method === 'POST') {
        const doc = importSample(files, data);
        files.unshift(doc);
        return summary(doc);
      }
      if (action && !sub && method === 'DELETE') {
        const index = files.findIndex(item => item.id === action);
        if (index < 0) throw new Error('Document personnel introuvable.');
        files.splice(index, 1);
        return {};
      }
    }
    if (area !== 'affaires') throw new Error('Action indisponible dans la démonstration.');
    const admin = actor.role === 'admin';
    if (!admin && method !== 'GET') throw new Error('Accès réservé à l’administration.');
    if (!id && method === 'GET') return {
      affaires: visibleBases.map(item => ({ ...item, path: admin ? item.path : null }))
    };
    if (!id && method === 'POST') {
      const name = data.name?.trim();
      if (!name || bases.some(b => b.name.toLowerCase() === name.toLowerCase())) throw new Error('Choisissez un nom de base unique.');
      if (data.path || data.site_url) throw new Error('Dans la démonstration, choisissez Fichiers pour utiliser les exemples intégrés.');
      return addBase('base-' + ++nextId, name);
    }
    const base = allowed(id, visibleBases), entry = catalog.get(id);
    if (!action && method === 'DELETE') {
      bases.splice(bases.indexOf(base), 1);
      catalog.delete(id);
      return { deleted: id };
    }
    if (action === 'documents' && method === 'GET') {
      return { documents: entry.files.map(({ name, size }) => ({ name, size, indexed: true })) };
    }
    if (action === 'documents' && method === 'POST') {
      const doc = importSample(entry.files, data);
      entry.files.push(doc);
      base.chunks = base.documents = entry.files.length;
      return { name: doc.name, status: 'pending' };
    }
    if (action === 'rescan' && method === 'POST') return { added: [], updated: [], removed: [], failed: [] };
    if (action === 'context') {
      if (!sub && method === 'GET') return { content: entry.context };
      if (sub === 'regenerate' && method === 'POST') {
        if (!entry.files.length) throw new Error('Aucun document indexé à résumer.');
        entry.context = base.name + ' — ' + entry.files.map(doc => doc.name).join(', ');
        base.has_context = true;
        return { content: entry.context };
      }
      if (!sub && method === 'PUT') {
        entry.context = data.content.trim();
        base.has_context = Boolean(entry.context);
        return { saved: true };
      }
    }
    throw new Error('Action indisponible dans la démonstration.');
  }

  function download(path, actor, visibleBases) {
    const url = new URL(path, location.href);
    const mine = url.pathname.match(/^\/me\/documents\/([^/]+)\/file$/);
    const shared = url.pathname.match(/^\/affaires\/([^/]+)\/file$/);
    if (!mine && !shared) return false;
    if (!actor?.id || actor.active === false) throw new Error('Choisissez un compte actif.');
    let doc;
    if (mine) doc = sourcePerso(actor, mine[1]);
    else {
      const base = allowed(shared[1], visibleBases);
      doc = catalog.get(base.id).files.find(item => item.name === url.searchParams.get('rel'));
    }
    if (!doc) throw new Error('Document introuvable.');
    const link = document.createElement('a');
    link.download = doc.name;
    link.href = URL.createObjectURL(new Blob([doc.text], { type: 'text/plain;charset=utf-8' }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    return true;
  }

  reset();
  return { reset, bases, samples, request, source, sourcePerso, download };
})();
