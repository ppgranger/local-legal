// Rendu markdown (marked + DOMPurify, vendorés localement) et helpers de
// présentation. Chargé avant app.js ; expose des fonctions globales.

marked.setOptions({ gfm: true, breaks: true });

function renderMarkdown(src) {
  return DOMPurify.sanitize(marked.parse(src ?? ''));
}

function escapeHtml(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function stripReasoningTags(s) {
  return (s || '').replace(/<\/?(analyse|reponse)>/ig, '').trim();
}

// Sépare le flux du modèle en {thinking, answer, open}. `open` = le bloc
// <analyse> est encore en cours (utilisé pour l'affichage live du raisonnement).
function splitReasoning(raw) {
  raw = raw || '';
  const aOpen = raw.search(/<analyse>/i);
  if (aOpen === -1) {
    const t = raw.trim();
    // début d'une balise d'ouverture non encore complète → on attend
    if (t.startsWith('<') && !t.includes('>')) return { thinking: '', answer: '', open: true };
    return { thinking: '', answer: stripReasoningTags(raw), open: false };
  }
  const rest = raw.slice(aOpen + '<analyse>'.length);
  const aClose = rest.search(/<\/analyse>/i);
  if (aClose === -1) return { thinking: rest.trim(), answer: '', open: true };
  const thinking = rest.slice(0, aClose).trim();
  let after = rest.slice(aClose + '</analyse>'.length);
  const rOpen = after.search(/<reponse>/i);
  if (rOpen !== -1) after = after.slice(rOpen + '<reponse>'.length);
  return { thinking, answer: stripReasoningTags(after), open: false };
}

function thinkingBlock(thinking, open) {
  if (!thinking || !thinking.trim()) {
    return open ? '<details class="thinking" open><summary>🧠 Analyse en cours…</summary></details>' : '';
  }
  return `<details class="thinking"${open ? ' open' : ''}><summary>🧠 Analyse</summary>`
    + `<div class="think-body">${renderMarkdown(thinking)}</div></details>`;
}

// Badge du verdict de l'agent vérificateur (+ détail repliable des défauts).
function verdictBadge(v) {
  if (!v || !v.verdict) return '';
  const map = {
    APPROVED: ['ok', '✓ Réponse vérifiée'],
    REVISE: ['warn', '⚠ Vérifiée avec réserves — à contrôler'],
    REJECT: ['bad', '⛔ Non validée — à contrôler'],
  };
  const [cls, label] = map[v.verdict] || ['warn', 'Vérification'];
  const rev = v.revised ? ' <span class="vrev">révisée</span>' : '';
  const head = `<span class="vbadge ${cls}">${label}</span>${rev}`;
  const issues = (v.issues || []).filter(i => i && i.problem);
  if (!issues.length) return `<div class="verify-flat">${head}</div>`;
  const items = issues.map(i =>
    `<li><b>${escapeHtml(i.severity || '')}</b> — ${escapeHtml(i.problem || '')}`
    + (i.claim ? ` <i>(« ${escapeHtml(i.claim)} »)</i>` : '') + '</li>').join('');
  const open = v.verdict !== 'APPROVED' ? ' open' : '';
  return `<details class="verify"${open}><summary>${head}</summary>`
    + `<div class="think-body"><ul>${items}</ul></div></details>`;
}

function warningBanner(warnings) {
  if (!warnings || !warnings.length) return '';
  const items = warnings.map(w => `<div class="warn-line">⚠️ ${escapeHtml(w)}</div>`).join('');
  return `<div class="warn-banner">${items}</div>`;
}

// Relevé de recherche : ce que CHAQUE source cochée a rendu, y compris zéro.
// C'est ce qui distingue « cette base ne contient rien sur la question » (le
// Code civil ne traite pas la procédure pénale) d'une base en panne. Sans ce
// relevé, les deux se ressemblent : une réponse sans source, sans explication.
function retrievalRecap(probes) {
  if (!probes || !probes.length) return '';
  const items = probes.map(p => {
    let icon = '🌐', label = 'Internet';
    if (p.kind === 'legalref') {
      icon = '📚';
      label = typeof legalrefScopeLabel === 'function' ? legalrefScopeLabel(p.scope) : p.scope;
    } else if (p.kind === 'affaires') {
      icon = '🗂';
      label = `Pièces (${p.affaires} affaire${p.affaires > 1 ? 's' : ''})`;
    }
    const n = p.count === 0
      ? '<b class="rz">aucun extrait</b>'
      : `${p.count} extrait${p.count > 1 ? 's' : ''}`;
    return `<span class="rprobe">${icon} ${escapeHtml(label)} — ${n}</span>`;
  }).join('');
  return `<div class="recap"><span class="rtitle">Recherche</span>${items}</div>`;
}

function sourceChips(sources) {
  if (!sources || !sources.length) return '';
  const seen = new Set();
  const chips = [];
  for (const s of sources) {
    const page = s.page || null;
    const key = (s.url || '') + '|' + (s.source || '') + '|' + (page || '');
    if (seen.has(key)) continue;   // dédupe : plusieurs chunks d'une même pièce/page
    seen.add(key);
    if (s.url) {
      // source web
      chips.push(`<a class="chip web" href="${encodeURI(s.url)}" target="_blank" rel="noopener">${escapeHtml(s.source || s.url)}</a>`);
    } else if (s.affaire) {
      // pièce locale → ouvre le fichier (PDF à la bonne page)
      const href = `/affaires/${encodeURIComponent(s.affaire)}/file?rel=${encodeURIComponent(s.source)}`
        + (page ? `#page=${page}` : '');
      const label = escapeHtml(s.source) + (page ? ` · p.${page}` : '');
      chips.push(`<a class="chip doc" href="${href}" target="_blank" rel="noopener">${label}</a>`);
    } else if (s.law) {
      // référence Légifrance (texte officiel, source locale)
      chips.push(`<span class="chip law">${escapeHtml(s.source)}</span>`);
    } else {
      // ancienne conversation (sources sans affaire/page) → non cliquable
      chips.push(`<span class="chip">${escapeHtml(s.source)}</span>`);
    }
  }
  return `<div class="sources"><span class="stitle">Sources</span>${chips.join('')}</div>`;
}
