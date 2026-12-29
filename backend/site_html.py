"""Analyse HTML sans réseau des pages collectées et de leurs formulaires."""

import dataclasses
import re
from html import parser
from urllib import parse

import site_urls

type _Attributes = dict[str, str | None]
type Document = dict[str, str]
BOT = "PublicAI"

_VOID = set(
    "area base br col embed hr img input link meta "
    "param source track wbr".split()
)
_BLOCK = set(
    "article br dd div dl dt h1 h2 h3 h4 h5 h6 hr li "
    "main ol p section table tr ul".split()
)
_PROSE = set("p dd td th address blockquote figcaption".split())
_FIELD = set("text date datetime-local time email tel number file".split())
_NAV = re.compile(
    r"(?:^|[\s_-])(?:breadcrumb\w*|fil-ariane|same-level|"
    r"siblings?|social|share|sharing|"
    r"tools|vote|pagination|menu|nav|navigation|sidebar|print|"
    r"export|sr-only|hidden|"
    r"newsletter|feedback|login|search|survey)(?:$|[\s_-])",
    re.I,
)
_HIDDEN = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.I)
_AUXILIARY = re.compile(
    r"search|recherche|newsletter|lettre.d.information|login|"
    r"connexion|feedback|"
    r"sondage|avis|satisfaction|utile|évaluation|survey|usefulness",
    re.I,
)
_PROCEDURE = re.compile(
    r"r[ée]serv|demande|d[ée]marche|inscri|signalement|rendez.vous|candidature|"
    r"salle souhait[ée]e|objet du pr[êe]t",
    re.I,
)
_ROOM_FORM = re.compile(r"salle|r[ée]serv|objet du pr[êe]t", re.I)
_ANCHOR = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,127}")
_PRE_REGISTRATION = re.compile(r"\bpr[ée] ?inscriptions?\b", re.I)
_SUPPLEMENT = re.compile(
    r"\b(?:annexes?|r[èe]glement|tarifs?|pi[èe]ces|justificatifs?|notice|guide|"
    r"calendrier|charte|liste|conditions|attestation|autorisation)\b",
    re.I,
)


def _href(attrs: _Attributes) -> str:
    href = attrs.get("href") or ""
    if (
        0 < len(href) <= 2048
        and "nofollow" not in (attrs.get("rel") or "").lower().split()
    ):
        return href
    return ""


def _registration_document(url: str, documents: list[list[str]]) -> str | None:
    """Choisit parmi les liens publiés sur la page, sans téléchargement."""
    best, score = None, 0
    for href, *label in documents:
        try:
            target = site_urls.normalize_url(parse.urljoin(url, href))
        except ValueError:
            continue
        if parse.urlsplit(target).netloc != parse.urlsplit(
            url
        ).netloc or not target.lower().endswith(".pdf"):
            continue
        name = re.sub(r"[\W_]+", " ", parse.unquote(target.rsplit("/", 1)[-1]))
        title = re.sub(r"[\W_]+", " ", " ".join(label))
        if _SUPPLEMENT.search(name) or _SUPPLEMENT.search(title):
            continue
        priority = (
            2
            if _PRE_REGISTRATION.search(name)
            else int(bool(_PRE_REGISTRATION.search(title)))
        )
        if priority and re.search(
            r"\b(formulaire|fiche|dossier)\b", name, re.I
        ):
            priority += 1
        if priority > score:
            best, score = target, priority
    return best


@dataclasses.dataclass(slots=True)
class _Scope:
    tag: str
    content: bool = False
    prose: bool = False
    hidden: bool = False
    anchor: str = ""
    field_label: bool = False
    document: list[str] | None = None


class _Preview:
    """Isole le contenu éditorial sans modifier la collecte des liens."""

    def __init__(self) -> None:
        self.stack = [_Scope("")]
        self.main: list[str] = []
        self.other: list[str] = []
        self.form_anchor: str | None = None
        self.form_priority = 0
        self.in_form = False
        self.panels: set[str] = set()
        self.documents: list[list[str]] = []

    def start(self, tag: str, attrs: _Attributes) -> None:
        parent = self.stack[-1]
        role = (attrs.get("role") or "").lower()
        identifier = attrs.get("id") or ""
        hint = " ".join(
            (
                identifier,
                attrs.get("class") or "",
                attrs.get("aria-label") or "",
            )
        )
        content = (
            parent.content
            or tag in {"main", "article"}
            or role in {"main", "article"}
        )
        prose = parent.prose or tag in _PROSE
        hidden = self._hidden(tag, attrs, content, role, hint)
        document = parent.document
        if tag == "a" and not hidden and not self.in_form:
            href = _href(attrs)
            if (
                href.lower().endswith(".pdf")
                and "?" not in href
                and "#" not in href
            ):
                document = [
                    href,
                    attrs.get("aria-label") or "",
                    attrs.get("title") or "",
                ]
                self.documents.append(document)
            elif not prose and not href.lower().startswith(("mailto:", "tel:")):
                hidden = True
        anchor = parent.anchor
        if _ANCHOR.fullmatch(identifier) and (
            tag == "form" or _PROCEDURE.search(hint) or "gform_wrapper" in hint
        ):
            anchor = identifier
        if tag not in _VOID:
            label = parent.field_label or tag in {"legend", "label"}
            self.stack.append(
                _Scope(
                    tag, content, prose, bool(hidden), anchor, label, document
                )
            )
        if tag in _BLOCK and not hidden and not self.in_form:
            self.break_line(content)

        self._inspect_form(tag, attrs, content, hidden, hint, anchor)

    def _hidden(
        self, tag: str, attrs: _Attributes, content: bool, role: str, hint: str
    ) -> bool:
        identifier = attrs.get("id") or ""
        parent = self.stack[-1]
        # Un accordéon replié reste public si sa commande est elle-même visible.
        controls = attrs.get("aria-controls") or ""
        toggle = (
            tag == "button"
            and content
            and not self.in_form
            and _ANCHOR.fullmatch(controls)
        )
        panel = (
            content and tag in {"div", "section"} and identifier in self.panels
        )
        hidden = (
            parent.hidden
            or "inert" in attrs
            or (
                not panel
                and (
                    "hidden" in attrs
                    or (attrs.get("aria-hidden") or "").lower() == "true"
                    or _HIDDEN.search(attrs.get("style") or "")
                )
            )
            or tag in {"nav", "aside", "footer"}
            or (tag == "button" and not toggle)
            or role in {"navigation", "search", "menu", "menubar", "toolbar"}
            or _NAV.search(hint)
        )
        if toggle and not hidden:
            self.panels.add(controls)
        return bool(hidden)

    def _inspect_form(
        self,
        tag: str,
        attrs: _Attributes,
        content: bool,
        hidden: bool,
        hint: str,
        anchor: str,
    ) -> None:
        # Seuls la structure et les libellés des contrôles visibles servent à
        # identifier la démarche. Ne jamais collecter les valeurs saisies.
        if tag == "form":
            self.in_form = True
            self.fields = 0
            self.auxiliary = (
                not content or bool(hidden) or bool(_AUXILIARY.search(hint))
            )
            self.procedure = bool(
                _PROCEDURE.search(hint) or _PROCEDURE.search(anchor)
            )
            self.room_form = bool(
                _ROOM_FORM.search(hint) or _ROOM_FORM.search(anchor)
            )
        elif (
            self.in_form
            and not hidden
            and tag in {"input", "select", "textarea"}
        ):
            kind = (attrs.get("type") or "text").lower()
            if kind in {"password", "search"}:
                self.auxiliary = True
            elif kind in _FIELD:
                self.fields += 1

    def end(self, tag: str) -> None:
        if tag in _VOID or len(self.stack) == 1:
            return
        # Des balises HTML comme li et option peuvent ne pas être fermées.
        # Limiter le coût de la remontée en cas de HTML mal formé.
        for depth in range(1, min(len(self.stack), 65)):
            scope = self.stack[-depth]
            if scope.tag == tag:
                del self.stack[-depth:]
                break
        else:
            return
        if tag == "form" and self.in_form:
            self.in_form = False
            if not self.auxiliary and self.fields and self.procedure:
                # Un simple formulaire de contact peut lui aussi comporter de
                # nombreux champs. Privilégier les libellés de la démarche.
                priority = 2 if self.room_form else 1
                if priority > self.form_priority:
                    self.form_anchor = scope.anchor
                    self.form_priority = priority
        if tag in _BLOCK and not scope.hidden and not self.in_form:
            self.break_line(scope.content)

    def break_line(self, content: bool) -> None:
        parts = self.main if content else self.other
        if parts and parts[-1] != "\n":
            parts.append("\n")

    def data(self, value: str) -> None:
        scope = self.stack[-1]
        if scope.hidden:
            return
        if self.in_form:
            if scope.field_label:
                self.auxiliary |= bool(_AUXILIARY.search(value))
                self.procedure |= bool(_PROCEDURE.search(value))
                self.room_form |= bool(_ROOM_FORM.search(value))
        else:
            if scope.document is not None:
                scope.document.append(value)
                if not scope.prose:
                    return
            # Respecter les espaces autour des balises en ligne.
            parts = self.main if scope.content else self.other
            if parts or value.strip():
                parts.append(re.sub(r"\s+", " ", value))

    def text(self) -> str:
        lines = "".join(self.main or self.other).splitlines()
        return "\n".join(
            " ".join(line.split()) for line in lines if line.strip()
        )


class Page(parser.HTMLParser):
    """Ne retenir que le titre, le texte visible et les liens de navigation."""

    _SKIP = {"script", "style", "noscript", "template", "iframe", "svg"}

    def __init__(self, *, preview: bool = False) -> None:
        """Active le filtre éditorial pour les aperçus et les copies locales."""
        super().__init__()
        self.skipped: list[str] = []
        self.in_title = False
        self.preview = _Preview() if preview else None
        self.title: list[str] = []
        self.text: list[str] = []
        self.links: list[str] = []
        self.noindex = self.nofollow = False

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        """Collecte les directives de publication et les liens autorisés."""
        if tag in self._SKIP or (tag == "form" and not self.preview):
            self.skipped.append(tag)
        if self.skipped:
            return
        attributes = dict(attrs)
        if self.preview:
            self.preview.start(tag, attributes)
            if self.preview.in_form:
                return
        if tag == "title":
            self.in_title = True
        elif tag == "meta" and (attributes.get("name") or "").lower() in {
            "robots",
            BOT.lower(),
        }:
            flags = re.split(
                r"[\s,]+", (attributes.get("content") or "").lower()
            )
            self.noindex |= "noindex" in flags or "none" in flags
            self.nofollow |= "nofollow" in flags or "none" in flags
        elif tag == "a" and (self.preview or len(self.links) < 500):
            href = _href(attributes)
            if href:
                self.links.append(href)

    def handle_endtag(self, tag: str) -> None:
        """Termine la section courante et restaure le contexte du parent."""
        if self.skipped:
            if self.skipped[-1] == tag:
                self.skipped.pop()
            return
        if self.preview:
            self.preview.end(tag)
        if tag == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        """Sépare le titre de la prose affichée."""
        if not self.skipped:
            value = data.replace("\0", " ")
            if self.in_title:
                self.title.append(value)
            elif self.preview:
                self.preview.data(value)
            else:
                self.text.append(value)

    def document(self, url: str, *, limit: int | None = 60000) -> Document:
        """Réunit le texte public, son titre et les liens vérifiés."""
        title = " ".join(" ".join(self.title).split())[:240]
        text = (
            self.preview.text()
            if self.preview
            else " ".join(" ".join(self.text).split())
        )
        result = {"url": url, "title": title or url, "text": text[:limit]}
        if self.preview and self.preview.form_anchor is not None:
            anchor = self.preview.form_anchor
            result["form_url"] = f"{url}#{anchor}" if anchor else url
        if self.preview and not self.nofollow:
            document = _registration_document(url, self.preview.documents)
            if document:
                result["document_url"] = document
        return result
