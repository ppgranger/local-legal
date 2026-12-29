"""Sessions et limitation des tentatives, propres à une instance du serveur."""

import dataclasses
import secrets
import time
from collections.abc import Callable

TTL = 12 * 3600


@dataclasses.dataclass(frozen=True)
class Identity:
    """Identité d’une session et périmètre de ses bases documentaires."""

    role: str
    owner: str
    key_id: str
    bases: frozenset[str] | None = None
    user_id: str | None = None
    version: int = 0
    name: str = ""
    email: str = ""
    must_change_password: bool = False

    def allows(self, aid: str) -> bool:
        """Indique si la base demandée est dans le périmètre de lecture."""
        return self.bases is None or aid in self.bases


class Store:
    """Conserve les sessions d’un seul serveur sur sa boucle asynchrone."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Permet d’avancer le temps sans attendre dans les tests."""
        self._clock = clock
        self._entries: dict[str, tuple[float, Identity]] = {}

    def get(self, sid: str) -> Identity | None:
        """Renvoie uniquement une identité dont la session est encore valide."""
        item = self._entries.get(sid)
        if not item:
            return None
        expires, user = item
        if expires <= self._clock():
            self.revoke(sid)
            return None
        return user

    def replace(self, previous: str, user: Identity) -> str:
        """Renouvelle l’identifiant du navigateur et purge les expirations."""
        now = self._clock()
        self.revoke(previous)
        for sid, (expiry, _) in list(self._entries.items()):
            if expiry <= now:
                self.revoke(sid)
        sid = secrets.token_urlsafe(32)
        self._entries[sid] = (now + TTL, user)
        return sid

    def revoke(self, sid: str) -> None:
        """Ferme la session, y compris si une vérification est en cours."""
        self._entries.pop(sid, None)


class LoginAttempts:
    """Compte les échecs et les vérifications en cours sur une minute."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Mesure le délai depuis le début de la vérification."""
        self._clock = clock
        self._attempts: dict[str, list[float]] = {}

    def reserve(self, ip: str) -> float | None:
        """Réserve une tentative ou renvoie None si le plafond est atteint."""
        now = self._clock()
        for host, times in list(self._attempts.items()):
            recent = [t for t in times if now - t < 60]
            if recent:
                self._attempts[host] = recent
            else:
                del self._attempts[host]
        attempts = self._attempts.setdefault(ip, [])
        if len(attempts) >= 15:
            return None
        attempts.append(now)
        return now

    def success(self, ip: str, started: float) -> None:
        """Libère la place réservée pour ce succès et conserve les échecs."""
        attempts = self._attempts.get(ip, [])
        if started in attempts:
            attempts.remove(started)
