'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

function load(file, name) {
  const script = readFileSync(join(__dirname, '../backend/frontend', file), 'utf8');
  return runInNewContext(script + '\n' + name, { DOMException, File, FormData, TextDecoder });
}

const createChatStream = load('stream.js', 'createChatStream');
const createHttpClient = load('api.js', 'createHttpClient');

function exchange(attachment) {
  return {
    payload: { message: 'Quelle salle ?', conversation_id: 'fil', affaires: [] },
    attachment,
    signal: new AbortController().signal,
    user: {},
    draft: { content: '', warnings: [] },
    view: { status() {}, update() {} }
  };
}

test('Le lecteur réassemble les caractères et les lignes avant la correction', async () => {
  const events = [
    { type: 'token', text: 'Début' },
    { type: 'warning', text: 'À vérifier' },
    { type: 'revised', text: 'Réponse complète' },
    { type: 'verdict', verdict: 'APPROVED' },
    { type: 'done' }
  ];
  const bytes = new TextEncoder().encode(events.map(e => JSON.stringify(e)).join('\r\n'));
  const response = new Response(new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte));
      controller.close();
    }
  }));
  const turn = exchange();
  await createChatStream(async () => response)(turn);
  assert.equal(turn.draft.content, 'Réponse complète');
  assert.deepEqual(turn.draft.warnings, ['À vérifier']);
  assert.equal(turn.draft.verdict.verdict, 'APPROVED');
  assert.equal(response.body.locked, false);
});

test('Chaque type de pièce utilise exclusivement son mode de transmission', async () => {
  const file = new File(['texte'], 'fiche.txt');
  for (const item of [file, { personalId: 'original' }, { id: 'copie' }]) {
    const turn = exchange(item);
    const send = async (path, method, data, signal) => {
      assert.equal(method, 'POST');
      assert.equal(signal, turn.signal);
      if (item === file) {
        assert.equal(path, '/chat/attachment');
        assert.equal(data.get('file').name, file.name);
        assert.deepEqual(JSON.parse(data.get('payload')), turn.payload);
      } else {
        assert.equal(path, '/chat');
        assert.equal(data.personal_document_id, item.personalId);
        assert.equal(data.attachment_id, item.id);
      }
      return new Response('{"type":"token","text":"OK"}\n{"type":"done"}');
    };
    await createChatStream(send)(turn);
    assert.deepEqual(Object.keys(turn.payload), ['message', 'conversation_id', 'affaires']);
  }
});

test('Un flux interrompu reste un brouillon', async () => {
  const response = new Response('{"type":"token","text":"Texte partiel"}\n');
  await assert.rejects(createChatStream(async () => response)(exchange()), /interrompue/);
  assert.equal(response.body.locked, false);
});

test('Un changement de compte invalide aussi un décodage JSON en cours', async () => {
  let version = 1;
  const request = createHttpClient({
    sessionVersion: () => version,
    expired: () => assert.fail('L’onglet a déjà changé de session'),
    send: async () => ({
      status: 200, ok: true,
      json: async () => { version++; return { title: 'Fil privé précédent' }; }
    })
  });
  await assert.rejects(request('/conversations'), { name: 'AbortError' });
});

test('Le catalogue écarte les listes arrivées dans le désordre', async () => {
  const createCatalog = load('catalog.js', 'createCatalog');
  const pending = [], displayed = [];
  const catalog = createCatalog({
    ui: { $: () => ({}), handle: action => action },
    request: () => new Promise(resolve => pending.push(resolve)),
    onBases: items => displayed.push(items),
    visible: () => false
  });
  const first = catalog.loadBases(true);
  const second = catalog.loadBases(true);
  pending[1]({ affaires: [{ id: 'nouveau' }] });
  await second;
  pending[0]({ affaires: [{ id: 'ancien' }] });
  await first;
  assert.deepEqual(displayed, [[{ id: 'nouveau' }]]);
});

test('Le renouvellement du mot de passe précède le chargement du compte', async () => {
  const createLogin = load('login.js', 'createLogin');
  const elements = new Map();
  function $(id) {
    if (!elements.has(id)) elements.set(id, {});
    return elements.get(id);
  }
  let ready = 0;
  let focused = false;
  $('#password-form').content = { cloneNode: () => ({}) };
  $('#renew-form').replaceChildren = () => {};
  $('#old-password').focus = () => { focused = true; };
  const { boot } = createLogin({
    ui: { $, all: () => [], handle: action => action, mobile: { matches: false } },
    browser: { addEventListener() {} },
    updateSession() {},
    onReady: () => { ready++; }
  });
  const reader = { authenticated: true, role: 'user', email: 'agent@example.test' };
  await boot({ ...reader, must_change_password: true });
  assert.equal(ready, 0);
  assert.equal(focused, true);
  assert.equal($('#renew').hidden, false);
  assert.equal($('#app').hidden, true);
  await boot(reader);
  assert.equal(ready, 1);
  assert.equal($('#administration').hidden, true);
  assert.equal($('#app').hidden, false);
});
