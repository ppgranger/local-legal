'use strict';

// Réponses préparées à partir des pièces fictives, sans interprétation des données du visiteur.
const demoChat = (() => {
  const capacity = 'Quelle salle réserver pour 65 personnes assises ?';
  const timing = 'Quand envoyer le dossier et quelles pièces joindre ?';
  const equipment = 'Quel matériel est disponible dans la salle des Tilleuls ?';
  const threads = [], copies = new Map();
  let serial = 0;

  function prepare(message, ids, piece) {
    const words = message.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
    const room = ids.includes('salles') && demoLibrary.source('salles');
    const tools = ids.includes('materiel') && demoLibrary.source('materiel');
    const sources = [];
    let content;
    if (piece) {
      sources.push({kind:'attachment',source:piece.name,excerpt:piece.text,page:null});
      content = 'Voici les informations à retenir dans **' + piece.name + '**.\n\n' + piece.text;
    } else if (tools && (!room || /micro|boucle|video|materiel|equipement/.test(words))) {
      sources.push(tools);
      content = 'La salle des **Tilleuls** dispose de **3 micros**, d’un vidéoprojecteur et d’une boucle auditive. La salle du Parc dispose d’un seul micro et ne possède pas de boucle auditive.\n\nSource · equipement.csv';
    } else if (room) {
      sources.push(room);
      if (/confirme|signature|convention/.test(words)) {
        content = 'Seule la **signature de la convention** confirme la réservation. L’accusé de réception, envoyé sous cinq jours ouvrés, confirme uniquement que la demande a été reçue.';
      } else if (/depot|dossier|joindre|quand|delai|piece|echeance/.test(words)) {
        content = 'Adressez le dossier au service Vie associative **au moins 30 jours avant la manifestation**.\n\n- Formulaire signé\n- Attestation d’assurance en cours de validité\n- Estimation du nombre de participants';
      } else if (/65|salle|capacite|compar|reserv|synth|resume/.test(words)) {
        content = 'Pour 65 personnes assises, choisissez **la salle des Tilleuls**. Elle offre 80 places en configuration conférence, contre 45 pour la salle du Parc.\n\nDéposez le dossier au service Vie associative **au moins 30 jours** avant la manifestation.';
      } else {
        content = 'Cette démonstration utilise des réponses préparées. Essayez « Quelle salle réserver pour 65 personnes ? » ou « Quelles pièces joindre au dossier ? ». Vous pouvez aussi consulter le règlement ci-dessous.';
      }
      content += '\n\nSource · reservation_salles.md';
    } else {
      for (const id of ids) {
        const sample = demoLibrary.source(id);
        if (sample) sources.push(sample);
      }
      content = sources[0]?.excerpt || 'Cette base est vide. Importez un fichier d’exemple ou choisissez une autre base.';
    }
    return {role:'assistant',content,sources,warnings:[]};
  }

  function create(owner, title, grounding) {
    const item = {id:'fil-' + ++serial,owner,title,grounding,messages:[],updated_at:new Date().toISOString()};
    threads.unshift(item);
    return item;
  }

  function reset() {
    threads.length = serial = 0;
    copies.clear();
    for (const [owner, label, base, question] of [
      ['camille','Matériel disponible','materiel',equipment],
      ['camille','Délai de dépôt','salles',timing],
      ['camille','Réservation de salle','salles',capacity],
      ['lina','Pièces à fournir','salles',timing]
    ]) {
      const row = create(owner,label,[base]);
      row.messages = [{role:'user',content:question},prepare(question,[base])];
    }
  }

  function request(path, method, data, actor, visibleBases) {
    const allowed = ids => ids.every(id => visibleBases.some(b => b.id === id));
    const visible = threads.filter(t => t.owner === actor.id && allowed(t.grounding));
    const payload = data instanceof FormData ? JSON.parse(data.get('payload')) : data;
    if (path === '/conversations') {
      if (method === 'GET') return { conversations:visible.map(({messages,...t})=>({...t,message_count:messages.length})) };
      if (!allowed(payload.grounding)) throw new Error('Choisissez une base accessible.');
      return create(actor.id,payload.title,payload.grounding);
    }
    const id = path.startsWith('/chat') ? payload.conversation_id : path.split('/')[2];
    const row = visible.find(item => item.id === id);
    if (!row) throw new Error('Conversation introuvable.');
    if (method === 'GET') return row;
    if (method === 'DELETE') {
      threads.splice(threads.indexOf(row),1);
      copies.delete(row.id);
      return {};
    }
    if (method === 'PUT') {
      row.title = payload.title;
      return row;
    }
    const { message, affaires, personal_document_id, attachment_id } = payload;
    if (!allowed(affaires)) throw new Error('Cette base est inaccessible.');
    let piece;
    if (personal_document_id) piece = demoLibrary.sourcePerso(actor,personal_document_id);
    else if (attachment_id) piece = copies.get(row.id)?.get(attachment_id);
    else if (data instanceof FormData) {
      const { name, size } = data.get('file');
      if (!Object.hasOwn(demoLibrary.samples,name)) throw new Error('Choisissez une pièce de démonstration.');
      piece = {id:'piece-' + ++serial, name, size, text:demoLibrary.samples[name]};
    }
    const user = {role:'user', content:message};
    const answer = prepare(message,affaires,piece);
    const events = [{type:'sources',sources:answer.sources},{type:'token',text:answer.content}];
    if (piece) {
      if (!copies.has(row.id)) copies.set(row.id,new Map());
      copies.get(row.id).set(piece.id,piece);
      user.attachment = {id:piece.id,name:piece.name,size:piece.size};
      events.push({type:'attachment',attachment:user.attachment});
    }
    row.messages.push(user,answer);
    row.updated_at = new Date().toISOString();
    threads.splice(threads.indexOf(row),1);
    threads.unshift(row);
    events.push({type:'done'});
    return new Response(events.map(event=>JSON.stringify(event)).join('\n') + '\n');
  }
  reset();
  return { request, reset, capacity, timing, equipment };
})();
