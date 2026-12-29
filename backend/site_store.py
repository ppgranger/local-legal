"""Persistance de la copie des pages, des empreintes et de leurs passages."""

import contextlib
import dataclasses
import hashlib
import json
from collections.abc import AsyncIterator, Mapping

import psycopg

import db
import passages
import rag
import site_html
import sitesearch

_INDEXED = """EXISTS (
    SELECT 1 FROM chunks c WHERE c.affaire = p.affaire AND c.source = p.url
)"""


async def documents(aid: str) -> list[dict[str, str | int | bool]]:
    """Inventorie les pages sans transférer leur texte."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT p.title, p.url, octet_length(p.texte), {_INDEXED} "
            "FROM site_pages p WHERE p.affaire = %s ORDER BY p.title, p.url",
            (aid,),
        )
        return [
            {"name": name, "url": url, "size": size, "indexed": indexed}
            for name, url, size, indexed in await cur.fetchall()
        ]


def normalized(page: Mapping[str, str | None]) -> site_html.Document:
    """Normalise les champs d’une page avant le calcul de son empreinte."""
    return {
        key: (page.get(key) or "").replace("\0", " ")
        for key in ("url", "title", "text", "form_url", "document_url")
    }


def fingerprint(page: site_html.Document) -> str:
    """Détecte les changements de texte ou de liens, quel que soit l’ordre."""
    return hashlib.sha256(
        json.dumps(page, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


async def pending_rebuilds() -> set[str]:
    """Renvoie les identifiants des copies dont l’index reste à reconstruire."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT DISTINCT p.affaire FROM site_pages p "
            f"WHERE p.fingerprint IS NULL OR NOT {_INDEXED}"
        )
        return {aid for (aid,) in await cur.fetchall()}


async def inventory(aid: str) -> dict[str, str | None]:
    """Renvoie les empreintes des pages avec des passages disponibles."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            f"SELECT p.url, p.fingerprint, {_INDEXED} "
            "FROM site_pages p WHERE p.affaire = %s",
            (aid,),
        )
        return {
            url: fingerprint if indexed else None
            for url, fingerprint, indexed in await cur.fetchall()
        }


async def candidates(
    ids: list[str], question: str, rows: list[passages.SearchHit]
) -> list[sitesearch.IndexedPage]:
    """Hydrater seulement les pages candidates de la sélection autorisée.

    Le canal des titres complète la recherche hybride. Les deux utilisent la
    paire (base, URL), y compris si plusieurs copies ont la même adresse.
    """
    terms, actions, subjects = sitesearch.query_terms(question)
    pairs = list(
        dict.fromkeys(
            (r["affaire"], r["source"]) for r in rows if r["affaire"] in ids
        )
    )
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            """
            WITH titles AS (
                SELECT p.affaire, p.url, cardinality(ARRAY(
                    SELECT unnest(p.title_terms)
                    INTERSECT SELECT unnest(%(terms)s::text[])
                )) AS matches
                FROM site_pages p
                WHERE p.affaire = ANY(%(ids)s)
                  AND p.title_terms && %(terms)s::text[]
                  AND EXISTS (
                      SELECT 1 FROM chunks c
                      WHERE c.affaire=p.affaire AND c.source=p.url
                  )
                ORDER BY (p.title_terms && %(actions)s::text[]
                      AND p.title_terms && %(subjects)s::text[]) DESC,
                      matches DESC,
                      (p.form_url IS NOT NULL OR p.document_url IS NOT NULL)
                          DESC,
                      p.affaire, p.url LIMIT 16
            ), hits AS (
                SELECT * FROM unnest(%(aids)s::text[], %(urls)s::text[])
                    WITH ORDINALITY AS h(affaire, url, pos)
            )
            SELECT p.affaire, p.url, p.title, p.texte,
                   p.form_url, p.document_url,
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
        pages = []
        for row in await cur.fetchall():
            aid, url, title, text, form, document, matches = row
            page: sitesearch.IndexedPage = {
                "affaire": aid,
                "url": url,
                "title": title,
                "text": text,
                "matches": matches or 0,
            }
            if form:
                page["form_url"] = form
            if document:
                page["document_url"] = document
            pages.append(page)
        return pages


async def first_copy(aid: str) -> bool:
    """Indique si aucune synchronisation complète n’a encore abouti."""
    async with db.pool.connection() as conn:
        cur = await conn.execute(
            "SELECT site_synced_at IS NULL FROM affaires WHERE id = %s", (aid,)
        )
        row = await cur.fetchone()
        if row is None:
            raise LookupError("Base supprimée pendant la synchronisation.")
        return bool(row[0])


@dataclasses.dataclass(frozen=True)
class _Transaction:
    """Lie chaque opération à la base et à la connexion de la transaction."""

    conn: psycopg.AsyncConnection
    aid: str

    async def write(
        self,
        page: site_html.Document,
    ) -> int:
        """Enregistre le texte et ses vecteurs dans la même transaction."""
        url, title = page["url"], page["title"]
        await self.conn.execute(
            """INSERT INTO site_pages
                (affaire, url, title, texte, form_url, document_url,
                 fingerprint, title_terms)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT (affaire, url) DO UPDATE SET
                title=EXCLUDED.title, texte=EXCLUDED.texte,
                form_url=EXCLUDED.form_url,
                document_url=EXCLUDED.document_url,
                fingerprint=EXCLUDED.fingerprint,
                title_terms=EXCLUDED.title_terms""",
            (
                self.aid,
                url,
                title,
                page["text"],
                page["form_url"] or None,
                page["document_url"] or None,
                fingerprint(page),
                sitesearch.title_terms(title),
            ),
        )
        return await rag.index_document(
            page["text"],
            source=url,
            affaire=self.aid,
            connection=self.conn,
            title=title,
        )

    async def read(self, url: str) -> site_html.Document:
        """Lit les données locales utiles à une réindexation sans réseau."""
        cur = await self.conn.execute(
            "SELECT title, texte, form_url, document_url FROM site_pages "
            "WHERE affaire=%s AND url=%s",
            (self.aid, url),
        )
        row = await cur.fetchone()
        if row is None:
            raise LookupError("Page supprimée pendant la réindexation.")
        title, text, form, document = row
        return normalized(
            {
                "url": url,
                "title": title,
                "text": text,
                "form_url": form,
                "document_url": document,
            }
        )

    async def publish(self, removed: list[str]) -> None:
        """Retire les pages absentes et date la synchronisation complète."""
        if removed:
            await self.conn.execute(
                "DELETE FROM chunks WHERE affaire = %s AND source = ANY(%s)",
                (self.aid, removed),
            )
            await self.conn.execute(
                "DELETE FROM site_pages WHERE affaire = %s AND url = ANY(%s)",
                (self.aid, removed),
            )
        await self.conn.execute(
            "UPDATE affaires SET site_synced_at = clock_timestamp() "
            "WHERE id = %s",
            (self.aid,),
        )


@contextlib.asynccontextmanager
async def transaction(aid: str) -> AsyncIterator[_Transaction]:
    """Valide les écritures ensemble uniquement en cas de succès."""
    async with db.pool.connection() as conn:
        yield _Transaction(conn, aid)
