'use strict';

// La navigation de démonstration et ses exemples restent hors du service installé.
appReady.then(() => {
  const selector = $('#demo-profile');
  const choices = [
    ['chat','Réserver une salle','Comparer les capacités, puis ouvrir le règlement cité.'],
    ['folder','Essayer un document privé','Ouvrir les fichiers fictifs de Camille et choisir Interroger.'],
    ['shield','Gérer les accès','Passer au profil d’Alice et modifier un groupe.'],
    ['user','Vérifier le point de vue de Lina','Voir les bases accessibles à cette agente.']
  ];
  const scenarios = ['conversation','documents','administration','droits'];

  async function visit(id, target) {
    if (generation || locked) return;
    if (modal.open) modal.close();
    sessionId++;
    demoProfile = selector.value = id;
    newConversation();
    setScope([]);
    $('#history-query').value = $('#filter').value = $('#query').value = '';
    $('#personal').replaceChildren();
    $('#admin').replaceChildren();
    await boot(await request('/session'));
    if (target === 'documents') return openPersonal();
    if (id === 'alice') return openAdmin();
    if (id === 'lina') return showView('catalog');
    $('.open-conversation')?.click();
  }

  function guide() {
    showDialog('Explorer Public AI', '<p class="lead">Changez de profil pour suivre le même dossier côté agent et côté administration.</p>' +
      '<div id="demo-choices">' + choices.map(([symbol,title,detail],i) =>
        '<button type="button" data-tour="' + scenarios[i] + '">' + icon(symbol) +
        '<span>' + title + '<small>' + detail + '</small></span></button>').join('') +
      '</div><p class="demo-notice">Comptes et pièces fictifs. Les réponses sont préparées, sans modèle. Vos essais restent en mémoire dans cet onglet. Rechargez la page pour tout effacer. N’utilisez aucune donnée réelle.</p>' +
      '<div class="actions"><a href="https://github.com/ppgranger/local-legal" target="_blank" rel="noopener noreferrer">Voir le projet sur GitHub ↗</a></div>');
    $('#demo-choices').onclick = handle(async event => {
      const target = event.target.closest('button')?.dataset.tour;
      if (target) await visit(({administration:'alice',droits:'lina'})[target] || 'camille',target);
    });
  }

  function selectExample(field) {
    const picker = document.createElement('dialog');
    picker.id = 'demo-sample';
    picker.setAttribute('aria-label','Fichier de démonstration');
    picker.innerHTML = '<h2>Choisir un exemple</h2><p class="lead">L’import est simulé. Utilisez l’un des deux fichiers fictifs fournis.</p>';
    for (const [name,text] of Object.entries(demoLibrary.samples)) {
      const button = document.createElement('button');
      button.className = 'btn';
      button.innerHTML = icon('doc') + esc(name);
      button.onclick = () => {
        const transfer = new DataTransfer();
        transfer.items.add(new File([text],name,{type:'text/plain'}));
        field.files = transfer.files;
        picker.close();
        field.dispatchEvent(new Event('change',{bubbles:true}));
      };
      picker.append(button);
    }
    const cancel = document.createElement('button');
    cancel.className = 'btn';
    cancel.textContent = 'Annuler';
    cancel.onclick = () => picker.close();
    picker.append(cancel);
    document.body.append(picker);
    picker.onclose = () => picker.remove();
    picker.showModal();
  }

  // Bloquer aussi les dépôts de fichiers et conserver les téléchargements en mémoire.
  document.addEventListener('drop', event => {
    event.preventDefault();
    event.stopPropagation();
    questionForm.classList.remove('over');
    toast('Utilisez Joindre ou Importer pour sélectionner un exemple fictif.');
  },true);
  document.addEventListener('click', event => {
    const field = event.target.closest('input[type=file]');
    const link = event.target.closest('a[href^="/affaires/"],a[href^="/me/documents/"]');
    if (!field && !link) return;
    event.preventDefault();
    event.stopPropagation();
    if (field) return selectExample(field);
    try { demoLibrary.download(link.getAttribute('href'), demoActor(), demoBases()); }
    catch (error) { report(error); }
  }, true);
  // L’administration fictive ne demande jamais de vrai mot de passe.
  new MutationObserver(() => {
    const field = $('#dir-password');
    if (!field || field.readOnly) return;
    field.readOnly = true;
    field.value = 'Demonstration-fictive';
    field.closest('.dir-password').querySelector('.caption').textContent =
      'Mot de passe fictif. Aucun compte réel ne sera créé.';
  }).observe($('#modal'),{childList:true});
  selector.onchange = handle(() => visit(selector.value));
  $('#demo-reset').onclick = () => location.reload();
  $('#demo-guide').onclick = $('#profile').onclick = $('#model').onclick = $('#help').onclick = guide;
  $('#model').title = 'Fonctionnement de la démonstration';
  $('#welcome p').textContent = 'Essayez une question préparée ou choisissez un document fictif.';
  all('#suggestions button').forEach((button, i) => {
    button.dataset.sample = i;
    button.innerHTML = icon(['building','calendar','doc'][i]) +
      ['Choisir une salle','Préparer le dossier','Vérifier le matériel'][i];
  });
  $('#suggestions').onclick = event => {
    const button = event.target.closest('[data-sample]');
    if (!button) return;
    const i = Number(button.dataset.sample);
    const id = i === 2 ? 'materiel' : 'salles';
    if (!demoBases().some(b => b.id === id)) return toast('Cette base est inaccessible. Essayez le profil de Camille.');
    setAttachment(null);
    setScope([id]);
    input.value = [demoChat.capacity,demoChat.timing,demoChat.equipment][i];
    resizeInput();
    input.focus();
  };
  $('#input').placeholder = 'Essayez « Quelles pièces joindre au dossier ? »';
  $('.open-conversation')?.click();
});
