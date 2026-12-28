'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const read = path => readFileSync(join(__dirname, '..', path), 'utf8');
const render = runInNewContext(read('backend/frontend/render.js')
  + '\n({ sourcesHtml, answerHtml, draftHtml, webDestination, markdown, pageReferences, cite, siteInfo, crawlProgress })', { URL });
const card = (source, excerpt) => render.sourcesHtml([{ source, excerpt, affaire: 'salles' }], []);

test('La pièce jointe reste distincte des bases et son nom ne crée ni lien ni balise', () => {
  const file = {
    kind: 'attachment', source: '<img src=x>.pdf', page: 2, excerpt: '<script>exemple</script>'
  };
  const html = render.answerHtml({ sources: [file] }, []);
  assert.match(html, /Pièce jointe/);
  assert.match(html, /&lt;img src=x&gt;\.pdf · p\. 2/);
  assert.match(html, /&lt;script&gt;exemple/);
  assert.doesNotMatch(html, /<a |<img|<script|\/affaires\//);
  const mixed = render.sourcesHtml([file, { affaire: 'a', source: file.source }], [{ id: 'a', name: 'Fonds' }]);
  assert.match(mixed, /Fonds/);
  assert.equal((mixed.match(/\/affaires\//g) || []).length, 1);
});

test('Un filtre site ou une adresse HTTPS seuls indiquent la lecture directe et respectent sa désactivation', () => {
  for (const terms of ['site:www.ville-chatillon.fr', ' SITE:exemple.fr/demarches/ ',
    'https://www.ville-chatillon.fr/', ' HTTPS://exemple.fr/demarches/ ']) {
    const direct = render.webDestination(terms, true);
    assert.equal(direct.label, 'Lecture directe');
    assert.equal(direct.blocked, false);
    assert.match(direct.hint, /HTTPS/);
    assert.doesNotMatch(direct.hint, /DuckDuckGo/);
    const unavailable = render.webDestination(terms, false);
    assert.equal(unavailable.blocked, true);
    assert.match(unavailable.hint, /Ajoutez des mots-clés/);
  }
  for (const terms of ['site:', 'https://']) {
    const target = render.webDestination(terms, true);
    assert.equal(target.blocked, true);
    assert.match(target.hint, /Complétez/);
  }
  for (const terms of ['location de salle', 'salle site:exemple.fr', 'site:exemple.fr horaires',
    'horaires https://exemple.fr/', 'https://exemple.fr/ horaires']) {
    for (const enabled of [false, true]) {
      const target = render.webDestination(terms, enabled);
      assert.equal(target.label, 'DuckDuckGo');
      assert.equal(target.blocked, false);
    }
  }
});

test('Les sources distinguent lecture directe, recherche historique et copie locale', () => {
  const hit = { kind: 'web', source: 'Web 1', url: 'https://exemple.fr/', title: 'Salles', excerpt: 'Horaires' };
  const html = render.answerHtml({ sources: [{ ...hit, provider: 'direct' }] }, []);
  assert.match(html, /1 résultat Web/);
  assert.match(html, /Lecture directe du site/);
  assert.match(html, /<span>Salles<\/span>/);
  assert.doesNotMatch(html, /Web 1|DuckDuckGo|Copie locale/);
  assert.match(render.sourcesHtml([hit], []), /DuckDuckGo/);
  assert.match(render.sourcesHtml([{ ...hit, kind: 'site' }], []), /Copie locale/);
});

const page = 'https://exemple.fr/salles/';
const direct = { kind: 'web', provider: 'direct', source: 'Web 1', url: page, form_url: page + '#gform_42' };

test('La fiche du site distingue la copie partielle, la dernière réussite et le suivi suspendu', () => {
  const site = { site_url: page, documents: 72 };
  const initial = render.siteInfo(site, true);
  assert.match(initial, /Synchronisation quotidienne · Copie partielle/);
  assert.doesNotMatch(initial, /Dernière réussite/);
  const last = render.siteInfo({ ...site, site_synced_at: '2026-01-02T10:00:00Z' }, false);
  assert.match(last, /Synchronisation désactivée · Dernière réussite le .*2026/);
  assert.doesNotMatch(last, /Copie partielle/);
  assert.match(render.crawlProgress({ done: 0 }), /Lecture des pages/);
  const progress = render.crawlProgress({ done: 72, total: 0, file: '<img src=x>' });
  assert.match(progress, /72 pages traitées · &lt;img src=x&gt;/);
  assert.doesNotMatch(progress, /<img|\/0/);
});

const local = { kind: 'site', affaire: 'ville', source: 'Site 1', url: page, title: 'Démarches' };
const pdf = 'https://exemple.fr/inscription.pdf';
test('Les démarches de la copie locale gardent leurs boutons, leurs titres et le mode de recherche réel', () => {
  for (const [field, href, label] of [
    ['form_url', direct.form_url, 'Formulaire de réservation'],
    ['document_url', pdf, 'Formulaire de pré-inscription']
  ]) {
    const message = {
      content: `Voir [Site 1].\n\n${label} : ${href}`,
      sources: [{ ...local, [field]: href }],
      probes: [{ kind: 'affaires', mode: 'hybrid' }]
    };
    const bases = [{ id: 'ville', name: 'Ville' }];
    const html = render.answerHtml(message, bases);
    assert.match(html, /Ville · Copie locale/);
    assert.match(html, /Recherche hybride locale \(sens et mots-clés\)/);
    assert.match(html, />Démarches<\/a>/);
    assert.ok(html.includes(`class="btn primary" href="${href}" target="_blank" rel="noopener noreferrer">${label}`));
    assert.doesNotMatch(html, /Site 1|Web|DuckDuckGo/);
    assert.doesNotMatch(render.draftHtml(message), /class="btn primary"/);
    assert.equal(render.answerHtml(JSON.parse(JSON.stringify(message)), bases), html);
    message.probes[0].mode = 'lexical';
    const fallback = render.answerHtml(message, bases);
    assert.match(fallback, /Recherche locale par mots-clés/);
    assert.doesNotMatch(fallback, /hybride/);
    delete message.probes;
    assert.doesNotMatch(render.answerHtml(message, bases), /hybride|mots-clés/);
  }
});

test('Un document, une autre origine ou une page non citée ne peuvent pas produire un bouton de formulaire local', () => {
  const content = `Voir [Site 1].\n\nFormulaire de pré-inscription : ${pdf}`;
  const source = { ...local, document_url: pdf };
  for (const [text, item] of [
    [content, { ...source, url: 'https://autre.fr/' }],
    [content, { ...source, url: 'http://exemple.fr/' }],
    [content, { ...source, source: 'Site 2' }],
    [content, { ...source, affaire: undefined }],
    [content, { ...source, kind: 'document' }],
    [content, { ...source, document_url: pdf + '.pdf' }],
    [content.replace('[Site 1]', '[Web 1]'), source],
    [`Voir [Site 1].\n\nFormulaire de réservation : ${direct.form_url}`,
      { ...local, form_url: direct.form_url, url: page + 'autre/' }]
  ]) {
    assert.doesNotMatch(render.answerHtml({ content: text, sources: [item] }, []), /class="btn primary"/);
  }
});

test('Les vrais titres suivent les références de chaque réponse, du brouillon à la réouverture', () => {
  const sources = [
    { ...direct, title: 'Réserver une salle' },
    { kind: 'site', source: 'Site 1', title: 'Tarifs & horaires', url: 'https://exemple.fr/tarifs' }
  ];
  const message = {
    content: '**Démarche [Web 1]**\n\n- Prix [Site 1]\n\n|Voir|\n|---|\n|[Web 1]|',
    warnings: ['Vérifiez [Site 1].'], sources,
    verdict: { verdict: 'REVISE', issues: [
      { problem: 'Relire [Web 1].', claim: 'Voir [Site 1]' },
      { problem: 'Citez les repères [Web N] exacts des extraits qui étayent la réponse.', claim: '[Web N]' }
    ] }
  };
  const html = render.answerHtml(message, []);
  const draft = render.draftHtml(message);
  assert.ok(html.includes(draft));
  assert.doesNotMatch(html, /(?:Web|Site) [1N]/);
  assert.equal((html.match(/class="citation"/g) || []).length, 6);
  assert.ok(draft.includes(`href="${page}" target="_blank" rel="noopener noreferrer">Réserver une salle</a>`));
  assert.match(draft, /href="https:\/\/exemple.fr\/tarifs" [^>]+>Tarifs &amp; horaires<\/a>/);
  assert.match(html, /Précisez les sources qui étayent la réponse/);
  assert.equal(render.answerHtml(JSON.parse(JSON.stringify(message)), []), html);
  assert.ok(message.content.includes('[Web 1]'));
  const next = render.draftHtml({ content: '[Web 1]', sources: [{ ...direct, title: 'Autre page' }] });
  assert.match(next, />Autre page<\/a>/);
  assert.doesNotMatch(next, /Réserver une salle/);
});

test('Le titre est échappé et seul le HTTPS fourni par la bonne source est cliquable', () => {
  const title = '<img src=x> **titre** [cliquer](javascript:alert)';
  const content = '[Web 1] [Site 5] [Web 12] [Cliquer](https://ailleurs.fr/)';
  const html = render.draftHtml({ content, sources: [
    { ...direct, title },
    { source: 'Site 5', kind: 'web', url: 'https://ailleurs.fr/' },
    { source: 'Web 12', kind: 'web', title: 'Page sans URL' }
  ] });
  assert.equal((html.match(/<a /g) || []).length, 1);
  assert.match(html, /&lt;img src=x&gt; \*\*titre\*\*/);
  assert.match(html, /source indisponible/);
  assert.match(html, /Page sans URL/);
  assert.doesNotMatch(html, /<img|<strong|href="https:\/\/ailleurs|href="javascript:|\[(Site|Web) /);
  for (const url of ['http://exemple.fr/', 'https://user:pass@exemple.fr/', 'https://exemple.fr:8888/',
    'javascript:alert(1)', 'https://exemple.fr/"onclick="alert', undefined]) {
    const invalid = render.answerHtml({ content: '[Web 1]', sources: [{ ...direct, title: 'Titre', url }] }, []);
    assert.match(invalid, /Titre/);
    assert.doesNotMatch(invalid, /<a |Web 1/);
  }
  const old = render.draftHtml({ content: '[Site 1]', sources: [{ kind: 'site', source: 'Site 1', title: page, url: page }] });
  assert.match(old, />exemple.fr\/salles<\/a>/);
  assert.doesNotMatch(render.draftHtml({ content: '`[Web 1]`\n```\n[Web 1]\n```', sources: [direct] }), /<a /);
});

test('La copie et l’export nomment les pages et conservent les cibles et le formulaire', () => {
  const refs = render.pageReferences([{ ...direct, title: 'Réservation [salles]' },
    { source: 'Site 2', kind: 'site', title: 'Horaires', url: 'https://exemple.fr/horaires(1)' }]);
  const content = `Voir [Web 1] et [Site 2].\n\nFormulaire de réservation : ${direct.form_url}`;
  const text = render.cite(content, refs, 'text');
  const exported = render.cite(content, refs, 'markdown');
  assert.ok(text.includes(`« Réservation [salles] » (${page})`));
  assert.ok(text.includes('« Horaires » (https://exemple.fr/horaires(1))'));
  assert.ok(exported.includes(`[Réservation \\[salles\\]](${page})`));
  assert.ok(exported.includes('[Horaires](https://exemple.fr/horaires%281%29)'));
  for (const value of [text, exported]) {
    assert.doesNotMatch(value, /Web 1|Site 2/);
    assert.ok(value.endsWith(direct.form_url));
  }
});

test('Le formulaire vérifié est cliquable dans la réponse terminée et reste dans le texte brut', () => {
  for (const [label, href] of [['Formulaire de réservation', direct.form_url], ['Accéder au formulaire', page]]) {
    const content = `Prévoyez un mois [Web 1].\n\n${label} : ${href}`;
    const message = {
      content, sources: [{ ...direct, form_url: href }],
      verdict: { verdict: 'APPROVED', revised: false, issues: [] }
    };
    const html = render.answerHtml(message, []);
    const body = html.split('<details')[0];
    assert.ok(body.includes(`href="${href}" target="_blank" rel="noopener noreferrer">${label}`));
    assert.match(body, /icons.svg#open/);
    assert.match(body, /Contrôle automatique effectué/);
    assert.equal(message.content, content);
    assert.doesNotMatch(render.markdown(content), /<a /);
    assert.equal(render.answerHtml(JSON.parse(JSON.stringify(message)), []), html);
  }
});

test('Une ancienne réponse par extraction garde son libellé dans l’historique', () => {
  const message = { content: 'Ancienne réponse', verdict: { verdict: 'APPROVED', method: 'extractive' } };
  const html = render.answerHtml(message, []);
  assert.match(html, /Extraits vérifiés dans la source/);
  assert.doesNotMatch(html, /Contrôle automatique effectué/);
});

test('Les liens non confirmés et le Markdown généré restent inertes dans la réponse', () => {
  const line = 'Formulaire de réservation : ' + direct.form_url;
  for (const [content, source] of [
    [line, { ...direct, provider: 'other' }],
    [line, { ...direct, kind: 'site' }],
    [line, { ...direct, form_url: undefined }],
    [line, { ...direct, url: page + 'autre/' }],
    [line + '0', direct],
    [line + '\nSuite.', direct],
    [`[Réserver](${direct.form_url})`, direct],
    ['Accéder au formulaire : javascript:alert(1)', direct],
    ...['http://exemple.fr/', 'https://exemple.fr:8000/', 'https://nom@exemple.fr/',
        page + '?page=1', page + '#mauvais%20fragment', page + '#x"onfocus="alert(1)'].map(href =>
      ['Accéder au formulaire : ' + href, { ...direct, url: href.split('#')[0], form_url: href }])
  ]) {
    const html = render.answerHtml({ content, sources: [source], verdict: { verdict: 'REVISE' } }, []);
    assert.doesNotMatch(html.split('<details')[0], /<a |Contrôle automatique effectué/);
  }
});

test('Le PDF de pré-inscription doit être confirmé par la page directe de même origine', () => {
  const href = 'https://exemple.fr/formulaires/pre-inscription.pdf';
  const source = { ...direct, title: 'Crèches', document_url: href };
  const line = url => 'Formulaire de pré-inscription : ' + url;
  const message = { content: 'Voir [Web 1].\n\n' + line(href), sources: [source] };
  const html = render.answerHtml(message, []).split('<details')[0];
  assert.match(html, />Crèches<\/a>/);
  assert.ok(html.includes(`href="${href}" target="_blank" rel="noopener noreferrer">Formulaire de pré-inscription`));
  assert.doesNotMatch(render.draftHtml(message), /class="btn primary"/);
  for (const [content, item] of [
    [line(href), direct],
    [line(href), { ...source, provider: undefined }],
    [line(href), { ...source, kind: 'site' }],
    [line(href), { ...source, url: 'https://autre.fr/' }],
    [line(href), { ...source, url: 'http://exemple.fr/' }],
    [line(href), { ...source, document_url: href + '.pdf' }],
    [line(href) + '\nSuite', source],
    ['Formulaire de réservation : ' + href, source],
    ...['http://exemple.fr/d.pdf', 'https://nom@exemple.fr/d.pdf', 'https://exemple.fr:8888/d.pdf',
      'https://autre.exemple.fr/d.pdf', href + '.html', href + '?a=1', href + '#form',
      href + '#form.pdf', href + '"onclick="x.pdf'].map(url => [line(url), { ...source, document_url: url }])
  ]) {
    const body = render.answerHtml({ content, sources: [item] }, []).split('<details')[0];
    assert.doesNotMatch(body, /<a /);
  }
});

test('Les vrais titres du document de recette apparaissent en recherche et dans la conversation', () => {
  const source = 'reservation_salles.md';
  const excerpt = read('examples/' + source);
  const html = card(source, excerpt);
  assert.match(html, /<h3>Réservation des salles municipales<\/h3>/);
  assert.match(html, /<h4>Dépôt de la demande<\/h4>/);
  assert.match(html, /au moins 30 jours avant la manifestation/);
  assert.doesNotMatch(html, /##? /);
  assert.ok(render.answerHtml({ sources: [{ source, excerpt, affaire: 'salles' }] }, []).includes(html));
});

test('Les listes et les tableaux Markdown gardent leur structure', () => {
  const html = card('notice.MD', '3. **Dossier**\n\n4. Dépôt\n\nPièces\n|Nom|Coût|\n|---|---|\n|Copie|0|');
  assert.match(html, /<ol start="3"><li><strong>Dossier<\/strong><\/li><li>Dépôt<\/li><\/ol>/);
  assert.match(html, /<p>Pièces<\/p>/);
  assert.match(html, /<th>Nom<\/th><th>Coût<\/th>/);
  assert.match(html, /<td>Copie<\/td><td>0<\/td>/);
});

test('Les tableaux CSV simples restent lisibles, les valeurs ambiguës restent intactes', () => {
  const html = card('equipement.csv', read('examples/recette-salles/equipement.csv'));
  assert.match(html, /<td>Tilleuls<\/td><td>3<\/td>/);
  assert.equal(html.match(/<tr>/g).length, 3);
  for (const raw of ['a;b\n"un;deux";c', 'a;b\nc;d;e', 'a;b\nc;1,5']) {
    assert.doesNotMatch(card('texte.csv', raw), /<table>/);
  }
});

test('Les extraits restent inertes et les liens PDF conservent leur page', () => {
  for (const source of ['test.md', 'test.csv', 'test.txt']) {
    const html = card(source, 'Champ;Contenu\nNom;<img src=x onerror=alert(1)>');
    assert.doesNotMatch(html, /<img/);
    assert.match(html, /&lt;img/);
  }
  const html = render.sourcesHtml([{ affaire: 'salles', source: 'cles.pdf', page: 2, excerpt: '# 1 **clé**' }], []);
  assert.ok(html.includes('href="/affaires/salles/file?rel=cles.pdf#page=2"'));
  assert.ok(html.includes('<p># 1 **clé**</p>'));
});
