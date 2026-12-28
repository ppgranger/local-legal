'use strict';

// Seule l’application produit des balises. Le HTML, les images Markdown et les liens
// fournis par un document ou par le modèle restent du texte.
function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  })[c]);
}

function icon(name) {
  return `<svg class="icon" aria-hidden="true"><use href="icons.svg#${name}"/></svg>`;
}

function markdown(text, { excerpt = false, refs } = {}) {
  // Ne jamais réinterpréter un titre de page comme du Markdown.
  const inline = text => esc(text).split(/(`[^`]+`)/g).map((part, i) => {
    if (i % 2) return '<code>' + part.slice(1, -1) + '</code>';
    const formatted = part.replace(/\*\*([^*]+)\*\*|\*([^*]+)\*/g,
      (_, bold, italics) => bold ? '<strong>' + bold + '</strong>' : '<em>' + italics + '</em>');
    return refs ? cite(formatted, refs, 'html') : formatted;
  }).join('');
  const lines = String(text || '').replace(/\r\n?/g, '\n').split('\n');
  const cells = row => row.trim().replace(/^\||\|$/g, '').split('|');
  const tableAt = n => lines[n]?.includes('|') && lines[n + 1]?.includes('|') &&
    cells(lines[n + 1]).every(v => /^\s*:?-+:?\s*$/.test(v));
  const blocks = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i++].trim();
    if (!line) continue;
    if (line.startsWith('```')) {
      const code = [];
      while (i < lines.length && !lines[i].startsWith('```')) code.push(lines[i++]);
      i++;
      blocks.push(`<pre><code>${esc(code.join('\n'))}</code></pre>`);
    } else if (tableAt(i - 1)) {
      i++;
      const head = cells(line).map(v => `<th>${inline(v)}</th>`).join('');
      let body = '';
      while (lines[i]?.includes('|')) {
        body += `<tr>${cells(lines[i++]).map(v => `<td>${inline(v)}</td>`).join('')}</tr>`;
      }
      blocks.push(`<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`);
    } else if (/^#{1,6}\s/.test(line)) {
      const level = Math.min(6, 2 + line.match(/^#+/)[0].length);
      blocks.push(`<h${level}>${inline(line.replace(/^#+\s+/, ''))}</h${level}>`);
    } else if (/^([-*+]|\d+[.)])\s/.test(line)) {
      const ordered = /^\d/.test(line);
      const item = ordered ? /^\d+[.)]\s+/ : /^[-*+]\s+/;
      const tag = ordered ? 'ol' : 'ul';
      const items = [line];
      // Les modèles séparent souvent les éléments d’une même liste par une ligne vide.
      while (i < lines.length) {
        while (i < lines.length && !lines[i].trim()) i++;
        if (i === lines.length || !item.test(lines[i].trim())) break;
        items.push(lines[i++].trim());
      }
      const first = excerpt && ordered && line.match(/^\d{1,9}(?=[.)])/);
      const start = first ? ` start="${first[0]}"` : '';
      blocks.push(`<${tag}${start}>${items.map(v => `<li>${inline(v.replace(item, ''))}</li>`).join('')}</${tag}>`);
    } else if (line.startsWith('>')) {
      blocks.push(`<blockquote>${inline(line.slice(1))}</blockquote>`);
    } else {
      // Reconstituer les paragraphes des fichiers repliés à largeur fixe.
      let paragraph = inline(line);
      while (excerpt && lines[i]?.trim() && !tableAt(i) &&
             !/^(?:```|>|(?:#{1,6}|[-*+]|\d+[.)])\s)/.test(lines[i].trim())) {
        paragraph += (/ {2}$/.test(lines[i - 1]) ? '<br>' : ' ') + inline(lines[i++].trim());
      }
      blocks.push(`<p>${paragraph}</p>`);
    }
  }
  return blocks.join('');
}

const number = new Intl.NumberFormat('fr-FR');
function count(n, label) {
  return `${number.format(n || 0)} ${label}${n > 1 ? 's' : ''}`;
}

function bytes(size) {
  if (size < 1024) return `${size} o`;
  if (size < 1024 ** 2) return `${Math.ceil(size / 1024)} Ko`;
  return `${(size / 1024 ** 2).toLocaleString('fr-FR', { maximumFractionDigits: 1 })} Mo`;
}

function docLink(base, name, page) {
  const label = esc(name) + (page ? ` · p. ${esc(page)}` : '');
  if (!base) return label;
  const href = `/affaires/${encodeURIComponent(base)}/file?rel=${encodeURIComponent(name)}`
    + (page ? `#page=${encodeURIComponent(page)}` : '');
  return `<a class="doc" href="${href}" target="_blank" rel="noopener noreferrer">${icon('doc')}<span>${label}</span>${icon('open')}</a>`;
}

function httpsTarget(url) {
  if (typeof url !== 'string' || !/^https:\/\/[^\s\\<>"]+$/i.test(url)) return null;
  try {
    const target = new URL(url);
    if (target.protocol === 'https:' && !target.username && !target.password && !target.port) {
      return target;
    }
  } catch { /* Une source mal formée reste du texte. */ }
  return null;
}

function externalLink(url, label) {
  const target = httpsTarget(url);
  if (!target) return esc(label);
  return `<a class="doc" href="${esc(target.href)}" target="_blank" rel="noopener noreferrer">${icon('globe')}<span>${esc(label)}</span>${icon('open')}</a>`;
}

function pageReference(source) {
  const target = httpsTarget(source.url);
  const title = String(source.title || '').replace(/\s+/g, ' ').trim();
  // Les anciennes copies locales n'enregistraient que l'URL comme titre.
  const fallback = target ? target.hostname + target.pathname.replace(/\/$/, '') : 'Source indisponible';
  return {
    title: title && title !== source.url && title !== source.source ? title : fallback,
    href: target?.href
  };
}

function pageReferences(sources) {
  const refs = new Map();
  for (const s of sources || []) {
    if ((s.kind === 'web' && /^Web \d+$/.test(s.source)) ||
        (s.kind === 'site' && /^Site \d+$/.test(s.source))) {
      refs.set(s.source, pageReference(s));
    }
  }
  return refs;
}

function pageLabel({ title, href }, format) {
  if (format === 'html') {
    return href ? `<a class="citation" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(title)}</a>` : esc(title);
  }
  if (format === 'markdown') {
    const label = title.replace(/([\\[\]`*_!|])/g, '\\$1');
    return href ? `[${label}](${href.replace(/[()]/g, c => c === '(' ? '%28' : '%29')})` : label;
  }
  return href ? `« ${title} » (${href})` : title;
}

// Un repère est propre à une seule réponse. La cible provient exclusivement
// des métadonnées de cette réponse, jamais de son texte ou d'un lien Markdown.
function cite(text, refs, format) {
  return text.replace(/\[((?:Web|Site) (?:\d+|N))\]/g, (_, key) => {
    const ref = refs.get(key);
    return ref ? pageLabel(ref, format) : '(source indisponible)';
  });
}

function documentExcerpt({ source, excerpt }) {
  if (!excerpt) return '';
  if (/\.md$/i.test(source)) {
    return `<div class="md excerpt">${markdown(excerpt, { excerpt: true })}</div>`;
  }
  // Un extrait peut commencer au milieu du tableau. Ne pas inventer d’en-tête
  // ni découper les valeurs entre guillemets ou les lignes incomplètes.
  if (/\.csv$/i.test(source) && !excerpt.includes('"')) {
    const lines = excerpt.trim().split(/\r?\n/);
    const separators = [';', ',', '\t'].filter(s => excerpt.includes(s));
    if (lines.length > 1 && separators.length === 1) {
      const rows = lines.map(line => line.split(separators[0]));
      if (rows[0].length > 1 && rows.every(row => row.length === rows[0].length)) {
        const cells = rows.map(row => `<tr>${row.map(v => `<td>${esc(v)}</td>`).join('')}</tr>`);
        return `<div class="table-wrap excerpt"><table><tbody>${cells.join('')}</tbody></table></div>`;
      }
    }
  }
  return `<p>${esc(excerpt)}</p>`;
}

function webDestination(terms, sitesEnabled) {
  const direct = /^(?:site:|https:\/\/)(\S*)$/i.exec(terms.trim());
  if (direct) {
    return {
      label: 'Lecture directe',
      blocked: !sitesEnabled || !direct[1],
      hint: !sitesEnabled ? 'Lecture directe désactivée. Ajoutez des mots-clés pour chercher avec DuckDuckGo.'
        : !direct[1] ? 'Complétez l’adresse du site à consulter.'
        : 'Public AI consultera des pages du site indiqué en HTTPS, puis sélectionnera les extraits localement.'
    };
  }
  return { label: 'DuckDuckGo', blocked: false, hint: 'DuckDuckGo recevra uniquement les termes publics affichés.' };
}

function localSearchLabel(mode) {
  if (mode === 'hybrid') return 'Recherche hybride locale (sens et mots-clés)';
  if (mode === 'lexical') return 'Recherche locale par mots-clés';
  return '';
}

function siteInfo(base, enabled) {
  const cadence = enabled ? 'Synchronisation quotidienne' : 'Synchronisation désactivée';
  const last = base.site_synced_at
    ? ' · Dernière réussite le ' + new Date(base.site_synced_at).toLocaleString('fr-FR')
    : base.documents ? ' · Copie partielle' : '';
  return `<p class="site-info">${externalLink(base.site_url, base.site_url)}<br>${cadence}${last}</p>`;
}

function crawlProgress(idx) {
  const read = idx.done ? `${count(idx.done, 'page')} traitée${idx.done > 1 ? 's' : ''}` : 'Lecture des pages publiques…';
  return `<p class="working">${read}${idx.file ? ' · ' + esc(idx.file) : ''}</p>`;
}

function sourcesHtml(items, bases) {
  return items.filter(s => s?.source).map(s => {
    const base = bases.find(b => b.id === s.affaire);
    if (s.kind === 'web' || s.kind === 'site') {
      const label = s.kind === 'site' ? (base?.name || 'Site internet') + ' · Copie locale'
        : s.provider === 'direct' ? 'Lecture directe du site' : 'DuckDuckGo · Extrait de recherche';
      const { title, href } = pageReference(s);
      return `<div class="source"><span class="caption">${esc(label)}</span>
        ${externalLink(href, title)}
        ${href ? `<span class="caption">${esc(href)}</span>` : ''}
        <p>${esc(s.excerpt)}</p></div>`;
    }
    const attached = s.kind === 'attachment';
    const caption = attached ? 'Pièce jointe' : base?.name;
    return `<div class="source">
      ${caption ? `<span class="caption">${esc(caption)}</span>` : ''}
      ${docLink(attached ? null : s.affaire, s.source, s.page)}
      ${documentExcerpt(s)}
    </div>`;
  }).join('');
}

function warning(text, refs) {
  const label = refs ? cite(esc(text), refs, 'html') : esc(text);
  return `<div class="warning">${icon('alert')}<span>${label}</span></div>`;
}

function review(v, refs) {
  if (!v?.verdict) return '';
  const approved = v.verdict === 'APPROVED';
  const label = !approved ? 'Réponse à vérifier'
    : v.method === 'extractive' ? 'Extraits vérifiés dans la source' : 'Contrôle automatique effectué';
  const badge = `<span class="verdict ${approved ? 'ok' : ''}">${icon(approved ? 'shield' : 'alert')}${label}${v.revised ? ' après révision' : ''}</span>`;
  const issues = Array.isArray(v.issues) ? v.issues.filter(i => i?.problem) : [];
  if (!issues.length) return badge;
  const detail = text => cite(esc(text).replace('Citez les repères [Web N] exacts des extraits',
    'Précisez les sources'), refs, 'html');
  return `<details ${approved ? '' : 'open'}><summary>${badge}</summary>
    <ul>${issues.map(i => `<li>${detail(i.problem)} ${i.claim ? `« ${detail(i.claim)} »` : ''}</li>`).join('')}</ul></details>`;
}

// Seule la ligne finale ajoutée par le serveur peut devenir un bouton.
// Les liens suggérés par le modèle restent du texte, y compris pendant la rédaction.
function answerBody(content, sources, refs) {
  const text = String(content || '');
  const line = /(?:^|\n)(Formulaire de réservation|Accéder au formulaire|Formulaire de pré-inscription) : (https:\/\/[^\s?#\\<>"]+(?:#[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,127})?)$/.exec(text);
  if (!line) return markdown(text, { refs });
  const [, label, href] = line;
  const url = httpsTarget(href);
  const verified = url?.href === href && sources.some(s => {
    const direct = s.kind === 'web' && s.provider === 'direct' && /^Web \d+$/.test(s.source);
    const local = s.kind === 'site' && s.affaire && /^Site \d+$/.test(s.source)
      && text.includes(`[${s.source}]`);
    if (!direct && !local) return false;
    if (label === 'Formulaire de pré-inscription') {
      return s.document_url === href && !url.hash && /\.pdf$/i.test(url.pathname)
        && httpsTarget(s.url)?.origin === url.origin;
    }
    return s.form_url === href && s.url === href.split('#')[0];
  });
  if (!verified) return markdown(text, { refs });
  return markdown(text.slice(0, line.index), { refs })
    + `<p><a class="btn primary" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(label)}${icon('open')}</a></p>`;
}

function draftHtml(message) {
  return markdown(message.content, { refs: pageReferences(message.sources) });
}

function answerHtml(message, bases) {
  const items = Array.isArray(message.sources) ? message.sources : [];
  const refs = pageReferences(items);
  const local = items.filter(s => s.kind !== 'web');
  const web = items.filter(s => s.kind === 'web');
  const mode = localSearchLabel(message.probes?.find(p => p.kind === 'affaires')?.mode);
  const notes = Array.isArray(message.warnings) ? message.warnings : [];
  return `${notes.map(note => warning(note, refs)).join('')}<div class="md">${answerBody(message.content, items, refs)}</div>
    ${review(message.verdict, refs)}
    ${local.length ? `<details class="sources"><summary>${count(local.length, 'extrait')} en référence${mode ? ' · ' + mode : ''}</summary>
      ${sourcesHtml(local, bases)}</details>` : ''}
    ${web.length ? `<details class="sources"><summary>${count(web.length, 'résultat')} Web</summary>
      ${sourcesHtml(web, bases)}</details>` : ''}
    <button class="link small copy">${icon('copy')}Copier la réponse</button>`;
}
