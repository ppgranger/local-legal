"""Indexation incrémentale des sites publics et reconstruction depuis leur copie locale."""

import hashlib
import json
from contextlib import aclosing
from tempfile import SpooledTemporaryFile

import config
import rag
import sitecrawl
import sitesearch
from db import pool

_INDEXED = """EXISTS (
    SELECT 1 FROM chunks c WHERE c.affaire = p.affaire AND c.source = p.url
)"""


async def documents(aid: str) -> list[dict]:
    """Inventaire de la dernière copie publiée, sans transfert du texte des pages."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT p.title, p.url, octet_length(p.texte), {_INDEXED} "
            "FROM site_pages p WHERE p.affaire = %s ORDER BY p.title, p.url",
            (aid,),
        )
        return [
            {"name": name, "url": url, "size": size, "indexed": indexed}
            for name, url, size, indexed in await cur.fetchall()
        ]


def _normalized(page):
    return {
        key: (page.get(key) or "").replace("\0", " ")
        for key in ("url", "title", "text", "form_url", "document_url")
    }


def _fingerprint(page):
    return hashlib.sha256(json.dumps(page, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


async def _write(conn, aid, page, report, *, existing):
    url, title = page["url"], page["title"]
    await conn.execute(
        """INSERT INTO site_pages
            (affaire, url, title, texte, form_url, document_url, fingerprint, title_terms)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (affaire, url) DO UPDATE SET
            title=EXCLUDED.title, texte=EXCLUDED.texte, form_url=EXCLUDED.form_url,
            document_url=EXCLUDED.document_url, fingerprint=EXCLUDED.fingerprint,
            title_terms=EXCLUDED.title_terms""",
        (
            aid,
            url,
            title,
            page["text"],
            page["form_url"] or None,
            page["document_url"] or None,
            _fingerprint(page),
            sitesearch.title_terms(title),
        ),
    )
    count = await rag.index_document(
        page["text"], source=url, affaire=aid, connection=conn, title=title
    )
    report["updated" if existing else "added"].append({"source": url, "chunks": count})


async def pending_rebuilds() -> set[str]:
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT DISTINCT p.affaire FROM site_pages p WHERE p.fingerprint IS NULL OR NOT {_INDEXED}"
        )
        return {aid for (aid,) in await cur.fetchall()}


async def _inventory(aid):
    async with pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT p.url, p.fingerprint, {_INDEXED} FROM site_pages p WHERE p.affaire = %s",
            (aid,),
        )
        return {
            url: fingerprint if indexed else None
            for url, fingerprint, indexed in await cur.fetchall()
        }


async def _rebuild(aid, force, status, report):
    cached = await _inventory(aid)
    if not cached:
        raise sitecrawl.SiteError("Aucune copie locale. Lancez une synchronisation du site.")
    todo = [url for url, fingerprint in cached.items() if force or not fingerprint]
    status(
        aid, state="indexing", error=None, failed=[], total=len(todo), done=0, file=None, ocr=None
    )
    for i, url in enumerate(todo):
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT title, texte, form_url, document_url FROM site_pages WHERE affaire=%s AND url=%s",
                (aid, url),
            )
            title, text, form, document = await cur.fetchone()
            status(aid, done=i, file=title)
            page = _normalized(
                dict(url=url, title=title, text=text, form_url=form, document_url=document)
            )
            await _write(conn, aid, page, report, existing=True)


async def sync(aid: str, site_url: str, *, refresh: bool, force: bool, status) -> dict:
    """Rendre la première copie consultable en cours de chargement.

    Une fois la première copie complète, chaque mise à jour est atomique. Seules
    les pages modifiées sont mises de côté, sans garder de transaction ouverte
    pendant le parcours réseau. Une interruption ne valide jamais la date.
    """
    report = {"added": [], "updated": [], "removed": [], "failed": []}
    if not refresh:
        await _rebuild(aid, force, status, report)
        status(aid, state="done", done=len(report["updated"]), file=None)
        return report
    if not config.WEB_SITES_ENABLED:
        raise sitecrawl.SiteError("La synchronisation des sites est désactivée.")
    status(aid, state="crawling", error=None, failed=[], file=None, ocr=None, total=0, done=0)
    seen = set()
    changed = 0
    with SpooledTemporaryFile(max_size=4 * 1024**2, mode="w+t", encoding="utf-8") as pending:
        async with aclosing(sitecrawl.iter_site_pages(site_url)) as pages:
            async for raw in pages:
                if not seen:
                    cached = await _inventory(aid)
                    async with pool.connection() as conn:
                        cur = await conn.execute(
                            "SELECT site_synced_at IS NULL FROM affaires WHERE id = %s", (aid,)
                        )
                        initial = (await cur.fetchone())[0]
                page = _normalized(raw)
                url = page["url"]
                if url in seen:
                    continue
                if force or cached.get(url) != _fingerprint(page):
                    if initial:
                        async with pool.connection() as conn:
                            await _write(conn, aid, page, report, existing=url in cached)
                    else:
                        pending.write(json.dumps(page, ensure_ascii=False) + "\n")
                        changed += 1
                seen.add(url)
                status(aid, done=len(seen), file=page["title"])
        if not seen:
            raise sitecrawl.SiteError("Aucune page exploitable. Vérifiez l’adresse du site.")

        async with pool.connection() as conn:
            if changed:
                status(aid, state="indexing", total=changed, done=0, file=None)
                pending.seek(0)
                for i, line in enumerate(pending):
                    page = json.loads(line)
                    status(aid, done=i, file=page["title"])
                    await _write(conn, aid, page, report, existing=page["url"] in cached)
            removed = sorted(cached.keys() - seen)
            if removed:
                await conn.execute(
                    "DELETE FROM chunks WHERE affaire = %s AND source = ANY(%s)", (aid, removed)
                )
                await conn.execute(
                    "DELETE FROM site_pages WHERE affaire = %s AND url = ANY(%s)", (aid, removed)
                )
                report["removed"] = removed
            await conn.execute(
                "UPDATE affaires SET site_synced_at = clock_timestamp() WHERE id = %s", (aid,)
            )
    status(aid, state="done", done=len(seen), total=len(seen), file=None)
    return report


async def candidates(ids, question, rows):
    """Hydrater seulement les pages candidates de la sélection autorisée.

    Le canal des titres complète la recherche hybride. Les deux utilisent la
    paire (base, URL), y compris si plusieurs copies ont la même adresse.
    """
    terms, actions, subjects = sitesearch.query_terms(question)
    pairs = list(dict.fromkeys((r["affaire"], r["source"]) for r in rows if r["affaire"] in ids))
    async with pool.connection() as conn:
        cur = await conn.execute(
            """
            WITH titles AS (
                SELECT p.affaire, p.url, cardinality(ARRAY(
                    SELECT unnest(p.title_terms) INTERSECT SELECT unnest(%(terms)s::text[])
                )) AS matches
                FROM site_pages p
                WHERE p.affaire = ANY(%(ids)s) AND p.title_terms && %(terms)s::text[]
                  AND EXISTS (SELECT 1 FROM chunks c WHERE c.affaire=p.affaire AND c.source=p.url)
                ORDER BY (p.title_terms && %(actions)s::text[]
                      AND p.title_terms && %(subjects)s::text[]) DESC,
                      matches DESC, (p.form_url IS NOT NULL OR p.document_url IS NOT NULL) DESC,
                      p.affaire, p.url LIMIT 16
            ), hits AS (
                SELECT * FROM unnest(%(aids)s::text[], %(urls)s::text[])
                    WITH ORDINALITY AS h(affaire, url, pos)
            )
            SELECT p.affaire, p.url, p.title, p.texte, p.form_url, p.document_url,
                   t.matches
            FROM hits h FULL JOIN titles t USING (affaire, url)
            JOIN site_pages p USING (affaire, url)
            WHERE p.affaire = ANY(%(ids)s)
            ORDER BY h.pos, t.matches DESC, p.affaire, p.url
            """,
            {
                "ids": ids,
                "terms": terms,
                "actions": actions,
                "subjects": subjects,
                "aids": [a for a, _ in pairs],
                "urls": [u for _, u in pairs],
            },
        )
        return [
            {
                "affaire": aid,
                "url": url,
                "title": title,
                "text": text,
                "matches": matches or 0,
                **({"form_url": form} if form else {}),
                **({"document_url": document} if document else {}),
            }
            for aid, url, title, text, form, document, matches in await cur.fetchall()
        ]
