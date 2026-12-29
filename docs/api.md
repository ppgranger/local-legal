# Utiliser l’API locale de Public AI

[Accueil](../README.md) · [Guide d’utilisation](../README.fr.md) · [Comptes et groupes](administration.md) · [Installation](installation.md) · [Modèles](modeles.md) · [Développement et tests](developpement.md)

Pour [retrouver un passage](#rechercher-un-extrait), utilisez `POST /search`. Pour [obtenir une réponse rédigée](#demander-une-réponse) et suivre sa vérification, utilisez `POST /chat`. Dans les deux cas, `affaires` désigne la liste des **identifiants de bases documentaires** obtenus avec `GET /affaires`.

Sans base, vous pouvez [joindre un document à une conversation](#joindre-un-document-à-une-conversation) ou, avec un compte e-mail, [conserver vos originaux](#gérer-ses-documents-personnels). Pour partager un fichier avec un service, un administrateur peut [l’importer dans une base](#importer-un-fichier-dans-une-base) et [accorder l’accès au groupe](#gérer-les-comptes-et-les-groupes) concerné.

## Authentification et droits

**Pour un agent**, utilisez une session avec adresse e-mail et mot de passe. Le compte donne accès aux mêmes conversations, pièces jointes et documents personnels sur chaque poste. Les autres comptes, même administrateurs, ne peuvent pas les consulter avec leur propre session.

| Requête | Résultat |
|---|---|
| `POST /session` | Envoyez en JSON soit `{"email":"agent@example.test","password":"<mot de passe>"}`, soit `{"token":"<clé>"}`. Une connexion réussie renvoie l’état de la session et pose le cookie `ll_session` (HttpOnly, SameSite Strict). Durée maximale de 12 h, avec invalidation au redémarrage du serveur. |
| `GET /session` | Renvoie `authenticated`, `role` (`user`, `admin` ou `null`), `auth_required`, `organization`, `user_id`, `name`, `email` et `must_change_password`. Avant connexion ou avec une clé, `user_id` vaut `null` et les champs `name` et `email` sont vides. |
| `PUT /me/password` | Compte e-mail uniquement. Envoyez `current_password` et le nouveau `password`. Un mot de passe actuel incorrect ou un nouveau mot de passe identique renvoie 400. En cas de succès, la réponse `{"ok":true}` confirme la révocation de toutes les sessions du compte. Reconnectez-vous. |
| `DELETE /session` | Ferme la session courante et efface aussi `ll_browser`, qui identifie l’historique des clés générales. L’historique d’un compte e-mail reste accessible à la reconnexion. |

Conservez les cookies entre les appels. Un compte désactivé, une adresse inconnue ou un mauvais mot de passe donnent la même erreur 401. Lorsque `must_change_password` vaut `true`, les autres routes protégées renvoient 403 jusqu’au changement du mot de passe. Un nouveau mot de passe doit comporter **15 à 256 caractères**, avec au moins un caractère autre qu’un espace blanc.

Cet exemple utilise `httpx` sur l’hôte du serveur. Pour un autre poste, utilisez l’adresse HTTPS de l’instance. Les mots de passe sont lus sans affichage. Si l’administrateur impose un changement à la première connexion, le script demande un nouveau mot de passe puis rétablit la session.

```python
import getpass
import httpx

with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=30) as api:
    email = input("Adresse e-mail : ")
    password = getpass.getpass("Mot de passe : ")
    session = api.post("/session", json={"email": email, "password": password})
    session.raise_for_status()
    try:
        if session.json()["must_change_password"]:
            new = getpass.getpass("Nouveau mot de passe : ")
            if new != getpass.getpass("Confirmez le mot de passe : "):
                raise SystemExit("Les mots de passe ne correspondent pas.")
            change = {"current_password": password, "password": new}
            api.put("/me/password", json=change).raise_for_status()
            api.post("/session", json={"email": email, "password": new}).raise_for_status()
        inventory = api.get("/me/documents").raise_for_status().json()
        print(len(inventory["documents"]), "documents personnels")
    finally:
        api.delete("/session").raise_for_status()
```

**Pour une intégration par clé**, envoyez une [clé nominative](installation.md#clés-nominatives) dans l’en-tête `Authorization: Bearer <clé>`. Cet en-tête a priorité sur les cookies. Omettez-le pour utiliser la session e-mail. Gardez clés et mots de passe hors des URL et des journaux.

Une clé nominative donne accès aux mêmes conversations dans le navigateur et en mode Bearer. Son renouvellement invalide les anciennes sessions et conserve l’historique. Avec une clé générale, chaque navigateur possède son propre historique et les clients Bearer partagent le leur. Ces historiques restent distincts de ceux des comptes e-mail. `ALLOW_SHARED_READER=false` désactive la clé générale de lecture.

Un lecteur peut interroger les bases autorisées, consulter leurs fichiers et notes, joindre un document à une question et gérer ses propres conversations. Les écritures sous `/affaires` et toutes les routes sous `/admin` exigent le rôle `admin`.

Pour les requêtes d’écriture, le serveur limite le corps à 2 Mio hors envoi de fichiers. Pour les trois routes d’envoi de fichiers, prévoyez un `Content-Length` et respectez la limite de `MAX_UPLOAD_MB` pour le fichier. Le corps multipart complet peut dépasser cette limite de 1 Mio au maximum. Laissez votre bibliothèque HTTP calculer la longueur et construire l’en-tête `Content-Type` avec le séparateur des parties.

## Gérer les comptes et les groupes

Le [guide d’administration](administration.md) décrit les opérations dans l’interface. Pour créer les premiers comptes par API, utilisez la clé d’administration. Les routes ci-dessous gèrent les comptes e-mail et leurs groupes. Les clés nominatives restent gérées séparément sur le serveur.

### Comptes

| Méthode et route | Utilisation |
|---|---|
| `GET /admin/users` | Renvoie `users`. Chaque compte contient son `id`, ses champs de profil et de droits, `must_change_password`, `created_at` et `last_login_at` (valeur `null` avant la première connexion). |
| `POST /admin/users` | Créer un compte. Envoyez `name`, `email`, `password` et les options souhaitées. Retour 201 avec le compte créé, sans mot de passe ni empreinte. |
| `PUT /admin/users/{id}` | Remplacer le profil et les droits en envoyant `name`, `email`, `role`, `active`, `all_bases`, `bases` et `groups`. Retour 200 avec le compte mis à jour. |
| `POST /admin/users/{id}/password` | Réinitialiser le mot de passe d’un autre compte avec `password` et, si nécessaire, `must_change_password`. Révoque ses sessions. |
| `POST /admin/users/{id}/revoke` | Révoquer toutes les sessions de ce compte sans modifier son mot de passe. Aucun corps requis. |
| `DELETE /admin/users/{id}` | Supprimer le compte, ses appartenances, ses conversations, leurs pièces jointes et ses documents personnels. Les bases partagées subsistent. |

Le nom comporte de 1 à 120 caractères sur une ligne. L’adresse e-mail est unique, normalisée sans distinction de casse et limitée à 254 caractères à l’enregistrement. La création et la réinitialisation attendent un mot de passe conforme aux [règles de connexion](#authentification-et-droits). Le champ `must_change_password` vaut `true` par défaut dans ces deux opérations. Le serveur stocke une empreinte Argon2id.

Par défaut, un compte est actif (`"active": true`), lecteur (`"role": "user"`) et sans accès aux bases (`"all_bases": false`, `"bases": []`, `"groups": []`). Un administrateur (`"role": "admin"`) accède à toutes les bases.

Pour suspendre l’accès sans perdre les documents ni les fils, conservez le profil et les droits et passez `active` à `false`. Un changement d’adresse, de rôle ou d’état révoque les sessions. Un administrateur connecté par e-mail ne peut ni se désactiver, ni se retirer le rôle administrateur, ni supprimer son compte. Pour modifier son propre mot de passe, il utilise `PUT /me/password`.

### Groupes et journal

| Méthode et route | Utilisation |
|---|---|
| `GET /admin/groups` | Renvoie `groups`. Chaque groupe contient `id`, `name`, `description`, `all_bases`, `bases` et `members`. |
| `POST /admin/groups` | Envoyez un nom unique de 1 à 120 caractères et, si besoin, une description de 500 caractères au maximum, les bases et les membres. Retour 201 avec le groupe créé. |
| `PUT /admin/groups/{id}` | Remplacer le groupe avec `name`, `description`, `all_bases`, `bases` et `members`. Retour 200 avec le groupe mis à jour. |
| `DELETE /admin/groups/{id}` | Retirer le groupe et les droits qu’il accorde. Les comptes des membres et les bases sont conservés. |
| `GET /admin/audit` | Renvoie dans `events` les 100 dernières opérations de gestion, de la plus récente à la plus ancienne. Chaque entrée donne `created_at`, `actor`, `action` et `target`. |

Pour donner à deux agents l’accès à une base « Urbanisme », envoyez par exemple ce corps à `POST /admin/groups`. Remplacez les valeurs de `bases` par les identifiants de `GET /affaires` et celles de `members` par les identifiants de `GET /admin/users`.

```json
{
  "name": "Accueil urbanisme",
  "description": "Agents chargés de renseigner le public",
  "all_bases": false,
  "bases": ["a12b345c678d"],
  "members": ["9d0706de656746cb8c0bc62165db0001", "9d0706de656746cb8c0bc62165db0002"]
}
```

Chaque agent cumule ses bases directes et celles de ses groupes. Pour donner accès à toutes les bases actuelles et futures, passez `all_bases` à `true` sur un groupe ou un compte. Cette option conserve le rôle lecteur. Les changements d’habilitation prennent effet dès la requête suivante. Vous pouvez aussi ajouter l’identifiant du groupe au tableau `groups` de la fiche de l’agent.

**Avant un PUT sur un compte ou un groupe**, relisez la fiche dans la liste et renvoyez tous les champs modifiables. Les champs facultatifs omis reprennent leur valeur par défaut. Omettre `members` retire par exemple tous les membres du groupe. N’envoyez ni `id`, ni dates, ni champs de mot de passe.

Une référence inexistante dans `bases`, `members` ou `groups` renvoie 400 et annule l’opération. Un doublon de nom de groupe ou d’adresse e-mail renvoie 409. Les suppressions sous `/admin`, les réinitialisations et les révocations réussies renvoient `{"ok":true}`.

## Gérer ses documents personnels

Utilisez une [session e-mail](#authentification-et-droits). Ces routes renvoient 403 avec une clé, même administrateur. Chaque compte dispose d’un espace distinct, limité à **200 documents et 500 Mio** au total pour les fichiers originaux.

| Méthode et route | Utilisation |
|---|---|
| `GET /me/documents` | Renvoie `documents`, du plus récent au plus ancien, ainsi que `used_bytes`, `quota_bytes`, `max_documents` et `max_upload_bytes`. |
| `POST /me/documents` | Déposer un original dans le champ `file` en `multipart/form-data` avec `Content-Length`. Retour 201 avec `id`, `name`, `size` en octets et `created_at`. La liste reprend ces mêmes champs. |
| `GET /me/documents/{id}/file` | Télécharger l’original en `application/octet-stream`. Le nom est indiqué dans `Content-Disposition`. |
| `DELETE /me/documents/{id}` | Supprimer l’original et son texte extrait de l’espace personnel. Retour 204 sans corps. Les copies déjà jointes à des fils restent disponibles. |

Les [formats et limites des pièces jointes](#joindre-un-document-à-une-conversation) s’appliquent. Un nom déjà utilisé dans cet espace, même avec une casse différente, renvoie 409. Un dépassement de quota renvoie 413. Un document absent ou appartenant à un autre compte renvoie 404.

Pour interroger un document personnel, créez un fil avec `POST /conversations` puis appelez `POST /chat` avec les identifiants renvoyés par le serveur. Dans cet exemple, `conversation_id` désigne le fil et `personal_document_id` désigne l’original dans votre espace.

```json
{
  "conversation_id": "eadfe2727750",
  "personal_document_id": "f40b2ecf940d4f1cb372e7f7ff767883",
  "affaires": [],
  "message": "Quelle salle peut accueillir 65 personnes assises ?"
}
```

Chaque envoi de `personal_document_id` crée une copie du texte dans le fil lorsque l’échange est enregistré. Pour poursuivre dans ce même fil, utilisez **`attachment_id`** avec l’identifiant reçu dans l’événement `attachment` du [flux de réponse](#demander-une-réponse). Cet identifiant est distinct de celui de l’original. La suppression du fil efface ses copies et préserve l’original personnel. La recherche `POST /search` se limite aux bases partagées.

## Rechercher un extrait

Ce script Python utilise uniquement la bibliothèque standard. Exécutez-le sur l’hôte du serveur, dans un terminal privé, car il affiche les extraits. Pour un accès distant, adaptez `base` à l’adresse HTTPS de l’instance et utilisez le certificat approuvé par votre service informatique.

```python
import getpass
import json
import urllib.request

base = "http://127.0.0.1:8000"
key = getpass.getpass("Clé individuelle : ")
local = urllib.request.build_opener(urllib.request.ProxyHandler({}))

def request(path, body=None):
    req = urllib.request.Request(
        base + path,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None,
    )
    return local.open(req, timeout=300)

with request("/affaires") as response:
    collections = [item for item in json.load(response)["affaires"] if item["path_exists"]]
if not collections:
    raise SystemExit("Aucune base accessible. Vérifiez vos droits ou joignez un document.")
for collection in collections:
    print(collection["id"], collection["name"], "— documents indexés", collection["documents"])

payload = {"affaires": [input("Identifiant : ")], "message": input("Recherche : ")}
with request("/search", payload) as response:
    result = json.load(response)
    print(result["mode"])
    for source in result["sources"]:
        print(source.get("title") or source["source"], source.get("url") or source["page"] or "")
        print(source["excerpt"])
```

`POST /search` attend un `message` non vide de 1 à 4 000 caractères et une liste `affaires` de 1 à 100 identifiants autorisés. Si une seule base est inaccessible, toute la requête renvoie 404. En cas de succès, `sources` contient de zéro à douze passages, sans rédaction. Le mode `hybrid` combine recherche vectorielle et plein texte. Si le modèle d’encodage est absent, injoignable ou renvoie un vecteur inexploitable, le mode `lexical` utilise l’index texte existant. Les titres des pages locales contribuent au classement dans les deux modes.

Chaque passage local contient `affaire`, `source`, `page`, `excerpt` et `score`. Pour un fichier, `source` est le chemin relatif et `page` est le numéro de page du PDF ou `null`. Pour une page indexée, utilisez aussi `kind`, `title` et `url`. Conservez l’ordre des résultats. Les scores des deux modes ne sont pas directement comparables.

## Demander une réponse

`POST /chat` reprend les mêmes champs. La liste `affaires` reste obligatoire et peut être vide avec une [recherche Web ponctuelle](#ajouter-une-recherche-web-à-une-question), une [pièce jointe du fil](#joindre-un-document-à-une-conversation) ou un [document personnel](#gérer-ses-documents-personnels). Le serveur retient jusqu’à cinq passages des bases et quatre résultats Web par question. Les extraits de la pièce jointe s’y ajoutent.

La réponse HTTP est un flux `application/x-ndjson` avec un objet JSON par ligne. Le champ `type` détermine comment traiter chaque événement. Ajoutez ce bloc à la suite du script précédent pour poser la même question sans l’enregistrer. Si vous voulez [conserver la conversation](#conserver-une-conversation), insérez d’abord le bloc de création du fil.

```python
answer = ""
with request("/chat", payload) as response:
    for line in response:
        event = json.loads(line)
        kind = event["type"]
        if kind == "token":
            answer += event["text"]
        elif kind == "revised":
            answer = event["text"]
        elif kind == "error":
            raise RuntimeError(event["text"])
        elif kind in {"status", "retrieval", "sources", "warning", "verdict", "attachment"}:
            print(event)
        elif kind == "done":
            print(answer)
            break
    else:
        raise RuntimeError("Réponse interrompue")
```

| Événement | Traitement côté client |
|---|---|
| `status` | Affichez `text` pendant l’étape `step`. La recherche locale utilise `rag`, la recherche ponctuelle `web`, l’analyse d’un document joint `attachment` et la rédaction `draft`. Les étapes de contrôle sont détaillées ci-dessous. |
| `retrieval` | Lisez `probes` pour identifier les recherches effectuées. Chaque entrée donne `kind` (`affaires`, `web` ou `attachment`) et `count`. La recherche locale précise le nombre de bases dans `affaires` et le `mode`. Pour une pièce jointe, `partial` indique si le modèle n’a reçu qu’une sélection de passages. |
| `sources` | Gardez le tableau `sources` de cet échange pour afficher les citations. |
| `token` | Ajoutez `text` au texte courant. Un lien de formulaire peut encore arriver après le verdict. |
| `revised` | Remplacez tout le texte courant par `text`, puis continuez à lire le flux. |
| `verdict` | Consultez `verdict`, le booléen `revised` et la liste `issues` de huit problèmes au maximum. Chaque entrée donne `severity` (`critical`, `major` ou `minor`), le passage en cause dans `claim` et l’explication dans `problem`. |
| `warning` | Conservez chaque avertissement et affichez son champ `text` séparément de la réponse. Plusieurs avertissements peuvent suivre un même verdict, y compris un contrôle réussi. |
| `attachment` | Après enregistrement de l’échange, récupérez `attachment.id`, `attachment.name` et `attachment.size` en octets, puis attendez `done`. Cet événement est aussi émis quand la pièce est réutilisée. |
| `error` | Interrompez l’affichage du brouillon et signalez l’erreur décrite dans `text`. Le flux peut échouer après un HTTP 200. |
| `done` | Le serveur a terminé le traitement. Si la connexion se ferme avant cet événement, considérez la réponse comme incomplète. |

### Rédaction et contrôle

Dès qu’au moins une source est disponible, le modèle rédige la réponse, même si une seule page suffit. Sans source, le serveur envoie un message d’aide par `token` et termine sans rédaction ni verdict.

Avec la vérification activée par défaut, le serveur contrôle le brouillon (`verify`). Si le vérificateur demande une correction, le serveur tente une révision (`revise`) puis contrôle le texte corrigé (`verify2`). La limite `VERIFY_MAX_REVISIONS` vaut 1 par défaut, de 0 à 3. La valeur 0 conserve le contrôle initial. Avec `VERIFY_ENABLED=false`, le serveur omet le contrôle et le verdict.

Le verdict final peut être `APPROVED` (contrôle réussi), `REVISE` (correction encore nécessaire ou contrôle indisponible) ou `REJECT` (réponse rejetée). Consultez les avertissements et les sources originales avant toute décision. Un verdict favorable ne garantit pas l’exactitude des informations.

## Conserver une conversation

Créez un fil avec `POST /conversations`. Les champs `title` et `grounding` sont facultatifs. Le serveur conserve au plus 120 caractères du titre. Le champ `grounding` accepte jusqu’à 100 identifiants de bases. Pour enregistrer les prochains échanges, ajoutez l’identifiant du fil au corps de chaque appel à `POST /chat` et renvoyez la liste `affaires`.

```python
with request("/conversations", {"title": "Démarches", "grounding": payload["affaires"]}) as response:
    thread = json.load(response)
payload["conversation_id"] = thread["id"]
```

Exécutez ensuite la boucle de lecture de `/chat` ci-dessus. Le serveur enregistre les deux messages ensemble en fin de traitement. Si le fil a été supprimé ou sa sélection modifiée entre-temps, un `warning` signale l’échec de l’enregistrement avant `done`. En cas de coupure, relisez `GET /conversations/{id}` avant de renvoyer la question pour éviter un doublon.

Dans le tableau `messages`, chaque message contient `role` et `content`. Celui de l’utilisateur peut aussi contenir `attachment` et `web_query`. Celui de l’assistant contient le texte final dans `content` et les champs `sources`, `probes`, `warnings` (liste de textes) et `verdict` (objet ou `null` en l’absence de contrôle).

- Une sélection non vide lie immédiatement le fil à ces bases. Tant que le fil est vide et sans base, vous pouvez définir la sélection avec `PUT /conversations/{id}` ou au premier échange.
- Après un premier échange sans base (Web, pièce jointe ou les deux), la sélection reste vide. Ouvrez un nouveau fil pour ajouter une base. Tout changement de sélection valide sur un fil déjà lié renvoie 409. L’ordre des identifiants ne compte pas.
- Si une base devient inaccessible, le fil disparaît de la liste et sa consultation renvoie 404. Pour un compte e-mail, rendre l’accès à toutes les bases du fil permet de le retrouver.
- Sans `conversation_id`, le serveur ne conserve pas l’échange. Vous pouvez fournir `history`, une liste de 200 objets au maximum avec `role` (`user` ou `assistant`) et `content`. Avec un fil existant, seul l’historique enregistré est utilisé. Le modèle reçoit les messages récents selon la place disponible, jusqu’à 20 par défaut (`MAX_HISTORY_MESSAGES`).

## Joindre un document à une conversation

Un lecteur ou un administrateur peut analyser **un document par question** dans son propre fil, sans le verser dans une base partagée. Créez d’abord le fil avec `POST /conversations`. Les trois appels suivants renvoient le [même flux NDJSON](#demander-une-réponse).

| Action | Requête |
|---|---|
| Envoyer un nouveau document | `POST /chat/attachment` en `multipart/form-data` avec `Content-Length`. Envoyez exactement un fichier `file` et un champ texte `payload` contenant la question au format JSON. Omettez `attachment_id` et `personal_document_id`. |
| Joindre un [document personnel](#gérer-ses-documents-personnels) | `POST /chat` en JSON avec `personal_document_id` choisi dans `GET /me/documents`. Une session e-mail est nécessaire. |
| Réutiliser un document déjà enregistré | `POST /chat` en JSON. Ajoutez `attachment_id` (1 à 64 caractères) avec la valeur reçue dans `attachment.id` ou retrouvée dans le message utilisateur via `GET /conversations/{id}`. |

Dans chaque cas, renseignez `conversation_id`, `message` et `affaires`. Pour interroger la pièce seule, utilisez `"affaires": []` dès le premier échange. Pour la comparer à vos bases, conservez leurs identifiants à chaque envoi. Vous pouvez ajouter une requête publique `web_query` distincte. Sans `attachment_id` ni `personal_document_id` dans une relance par `/chat`, le serveur ne relit pas la pièce. Il faut alors fournir au moins une base ou une recherche Web.

Exécutez cet exemple Python depuis la racine du projet avec `httpx` installé dans votre [environnement Python](developpement.md#préparer-un-environnement-isolé). Il crée un fil, analyse le [règlement fictif](../examples/reservation_salles.md) et pose une deuxième question sur la même pièce. Vérifiez que la réponse cite la salle des Tilleuls, qui accueille 80 personnes assises.

```python
import getpass
import json
from pathlib import Path

import httpx

def read_turn(response):
    response.raise_for_status()
    answer, ref = "", None
    for line in response.iter_lines():
        event = json.loads(line)
        kind = event["type"]
        if kind == "token":
            answer += event["text"]
        elif kind == "revised":
            answer = event["text"]
        elif kind == "attachment":
            ref = event["attachment"]
        elif kind in {"warning", "verdict", "sources"}:
            print(event)
        elif kind == "error":
            raise RuntimeError(event["text"])
        elif kind == "done":
            print(answer)
            if ref is None:
                raise RuntimeError("Pièce non enregistrée dans le fil")
            return ref["id"]
    raise RuntimeError("Réponse interrompue")

key = getpass.getpass("Clé individuelle : ")
path = Path("examples/reservation_salles.md")
with httpx.Client(
    base_url="http://127.0.0.1:8000",
    headers={"Authorization": f"Bearer {key}"},
    trust_env=False,
    timeout=300,
) as api:
    thread = api.post("/conversations", json={"title": "Location de salle"})
    thread.raise_for_status()
    query = {"conversation_id": thread.json()["id"], "affaires": [], "message": "Résumez le règlement."}
    with path.open("rb") as file:
        with api.stream("POST", "/chat/attachment", data={"payload": json.dumps(query)},
                        files={"file": (path.name, file)}) as response:
            query["attachment_id"] = read_turn(response)
    query["message"] = "Quelle salle peut accueillir 65 personnes assises ?"
    with api.stream("POST", "/chat", json=query) as response:
        read_turn(response)
```

Le serveur accepte les fichiers PDF, DOCX, ODT, XLSX, CSV, TXT et MD. Envoyez un nom simple sans chemin, deux-points ni caractère de contrôle, de 240 octets UTF-8 au maximum. Les noms commençant par `.` ou `~$` et le nom réservé `local-legal.md` sont refusés. Ces règles valent aussi pour les fichiers importés dans les bases.

Pour une pièce jointe, un document vide, illisible ou sans texte exploitable renvoie 400. La limite est de 50 Mio par défaut (`MAX_UPLOAD_MB`) et de 2 millions de caractères après extraction. Un dépassement renvoie 413.

Les extraits portent `"kind": "attachment"`, le nom du fichier dans `source`, le texte dans `excerpt` et le numéro de page du PDF ou `null` dans `page`. Ils n’ont ni identifiant de base ni score. Si la pièce dépasse le contexte disponible, le serveur signale `partial: true` dans `retrieval.probes` et émet un avertissement. Une question plus précise peut faire ressortir d’autres passages.

Avec l’échange, PostgreSQL conserve le texte extrait, les repères de pages et les métadonnées de la pièce. Pour un fichier envoyé directement par `/chat/attachment`, conservez vous-même l’original. La pièce est accessible uniquement dans le fil de son propriétaire. Les clients partageant la même clé générale en mode Bearer partagent aussi ces pièces. Supprimer le fil supprime ses pièces jointes.

Pour joindre un document, l’absence de `conversation_id` ou l’envoi de plusieurs éléments parmi `file`, `attachment_id` et `personal_document_id` renvoie 422. Une pièce ou une conversation inaccessible renvoie 404. Un changement de sélection de bases sur un fil déjà lié renvoie 409.

## Ajouter une recherche Web à une question

Sans `web_query`, la recherche reste locale. Faites valider une requête publique distincte pour chaque envoi. Ce champ accepte de 1 à 300 caractères imprimables sur une seule ligne. N’y recopiez ni la question privée ni des extraits de documents. Le serveur garde `message`, les documents et l’historique en local.

```json
{
  "message": "Quels services proposent un guide pour organiser une manifestation associative ?",
  "affaires": [],
  "web_query": "guide organisation manifestation associative site:gouv.fr"
}
```

| Contenu de `web_query` | Traitement |
|---|---|
| Mots-clés, même accompagnés de `site:` | Seul le texte de `web_query` est envoyé à DuckDuckGo. Le serveur utilise les extraits renvoyés sans suivre les liens. |
| Adresse HTTPS seule ou filtre isolé comme `site:example.org/demarches/` | Le serveur consulte directement le site en respectant `robots.txt`. Il parcourt jusqu’à 30 pages du même hôte sous le chemin demandé en 15 secondes maximum. La question sert à classer localement les passages après la lecture. |

La lecture directe peut exploiter les pages déjà reçues si le parcours est interrompu. Elle ne crée aucune base. Si la recherche Web échoue, le serveur ne bascule pas automatiquement vers l’autre mode. Il peut répondre à partir des passages locaux disponibles et signaler l’échec par `warning`.

Pour combiner les résultats, renseignez aussi les identifiants des bases dans `affaires`. Retirez `web_query` de la requête suivante tant que l’utilisateur n’a pas validé un nouvel envoi. `WEB_SEARCH_ENABLED=false` interdit les deux modes ponctuels. `WEB_SITES_ENABLED=false` interdit la consultation directe, la création et la synchronisation des bases de sites. Les copies existantes restent consultables.

### Afficher les citations et les formulaires

Les pages indexées portent `"kind": "site"` et un repère comme `"source": "Site 1"`. Les résultats ponctuels portent `"kind": "web"` et un repère comme `"source": "Web 1"`. La lecture directe ajoute `"provider": "direct"`. Dans la réponse, associez `[Site 1]` ou `[Web 1]` à la source de cet échange et affichez son `title` avec un lien vers `url`. Le texte retenu est dans `excerpt`.

Le serveur ajoute un lien de formulaire après les éventuelles corrections **si la réponse finale cite la source et qu’un seul lien est éligible** parmi les pages citées, indexées ou consultées directement. Pour créer un bouton, vérifiez que la dernière ligne reçue correspond au champ fourni par la source.

- `form_url` ouvre la page HTTPS de réservation, éventuellement avec une ancre de formulaire. Sans l’ancre, l’adresse doit correspondre à `url`.
- `document_url` ouvre un PDF de pré-inscription lié par la page HTTPS de même origine, sans paramètres ni fragment.

Le serveur ne soumet aucun formulaire et ne télécharge pas ces PDF. Traitez les autres liens produits par le modèle comme du texte.

## Importer un fichier dans une base

Avec le rôle administrateur, vous pouvez rendre un fichier accessible à tous les lecteurs autorisés sur cette base.

1. Relevez l’identifiant `id` de la base de fichiers dans `GET /affaires`. Pour en créer une, envoyez par exemple `{"name":"Vie associative"}` à `POST /affaires` et récupérez `id` dans la réponse 201.
2. Envoyez le [règlement fictif](../examples/reservation_salles.md) à `POST /affaires/{id}/documents` en `multipart/form-data`, dans le champ `file`. La réponse 202 `{"name":"reservation_salles.md","status":"pending"}` confirme la réception. L’indexation se poursuit en arrière-plan.
3. Vérifiez dans `GET /affaires/{id}/documents` que l’entrée portant ce nom affiche `"indexed": true`. Si le fichier reste en attente, consultez `indexing` dans `GET /affaires`. Même avec `"state": "done"`, la liste `failed` peut contenir des noms de fichiers en échec.
4. Pour relancer le traitement après correction, appelez `POST /affaires/{id}/rescan`. Les listes `added` et `updated` contiennent des objets avec le chemin `source` et le nombre de passages `chunks`. Les listes `removed` et `failed` contiennent des chemins relatifs. Si le fichier a déjà été indexé en arrière-plan, les quatre listes peuvent être vides.

Un second envoi sous le même nom renvoie 409. Pour actualiser un fichier existant, modifiez-le dans le dossier surveillé sur le serveur. Pour ouvrir l’original à partir d’une citation, utilisez `affaire` comme identifiant de base et passez `source` comme paramètre `rel` à `GET /affaires/{id}/file`.

## Créer une base à partir d’un site internet

Avec le rôle administrateur, envoyez à `POST /affaires` un nom et l’URL HTTPS publique finale du site ou de la rubrique. Remplacez l’adresse d’exemple. Utilisez un nom de domaine sans identifiants, paramètres ni fragment. Les champs `site_url` et `path` sont exclusifs.

```json
{
  "name": "Démarches en ligne",
  "site_url": "https://www.example.org/demarches/"
}
```

Le retour 201 confirme la création de la base. Le serveur suit ensuite les liens HTML et les plans XML autorisés dans le [périmètre de la copie](installation.md#indexer-un-site-internet-ou-une-rubrique). Pour interroger la copie, indiquez la valeur du champ `id` dans la liste `affaires` et omettez `web_query`.

Suivez la progression dans `GET /affaires`. Le champ `indexing.state` peut valoir `idle`, `crawling`, `indexing`, `done` ou `error`. Pendant le parcours, `indexing.done` compte les pages traitées. Les premières pages sont consultables avant la fin du premier import. Le champ `site_synced_at` reste à `null` jusqu’à la première réussite complète et fixe l’échéance suivante 24 h plus tard. Lors des synchronisations suivantes, la dernière copie complète reste disponible jusqu’à la publication de la nouvelle. En cas d’échec, consultez `indexing.error` et la date de la dernière réussite.

## Points d’entrée

Les chemins ci-dessous sont relatifs à l’origine du serveur. Les réponses avec contenu sont en JSON, sauf les flux de `/chat` et `/chat/attachment` et les téléchargements de fichiers. Les routes de [session](#authentification-et-droits), de [gestion des comptes et des groupes](#gérer-les-comptes-et-les-groupes) et des [documents personnels](#gérer-ses-documents-personnels) figurent en début de guide.

| Méthode et route | Utilisation |
|---|---|
| `GET /health` | Sonde publique du processus. |
| `HEAD /health` | Vérifie que le processus répond, sans télécharger de contenu. |
| `GET /health/ready` | Sonde publique de PostgreSQL, d’Ollama et de la présence des modèles requis. Retour 200 ou 503. |
| `HEAD /health/ready` | Même contrôle de disponibilité, avec le code HTTP 200 ou 503 et sans corps de réponse. Utilisez `GET` pour identifier la dépendance indisponible. |
| `GET /status` | État des services, profil matériel et modèles. Adaptez votre client selon `max_upload_mb`, `verify_enabled`, `web_search_enabled` et `web_sites_enabled`. Le champ `status` peut valoir `degraded` même avec un HTTP 200. |
| `GET /affaires` | Liste `affaires` des bases accessibles, compteurs, état d’indexation et date de synchronisation. Le champ `path` est masqué pour les lecteurs. |
| `POST /affaires` | Administration. `name` de 1 à 120 caractères. Avec le nom seul, le serveur crée un dossier. Pour un dossier existant, indiquez son chemin relatif dans `path`. Pour un site, utilisez `site_url`. Retour 201 puis indexation en arrière-plan. |
| `GET /affaires/{id}/documents` | Liste `documents` avec `name`, `size` en octets et `indexed`. Pour un site, chaque entrée décrit une page avec son titre dans `name`, son `url` et la taille du texte. |
| `POST /affaires/{id}/documents` | Administration. Un fichier par requête `multipart/form-data`, champ `file`, avec `Content-Length`. Limite par défaut de 50 Mio. Retour 202 puis indexation en arrière-plan. Retour 409 pour un site ou un doublon de nom. |
| `GET /affaires/{id}/file?rel=…` | Nom relatif encodé. Le navigateur peut ouvrir les PDF avec le fragment `#page=3`. Pour une base de site, cette route renvoie 404. Utilisez l’URL de la page. |
| `POST /affaires/{id}/rescan` | Administration. Pour un dossier, la requête attend le bilan `added`, `updated`, `removed`, `failed`. Ajoutez `?force=true` pour retraiter tous les fichiers. Pour un site, le serveur programme une synchronisation différentielle (202, ou 409 si déjà en cours). Le paramètre `force` est ignoré pour les sites. |
| `GET /affaires/{id}/context` | Lire la note de contexte dans `content`. |
| `PUT /affaires/{id}/context` | Administration. Enregistrer `content`, jusqu’à 50 000 caractères. |
| `POST /affaires/{id}/context/regenerate` | Administration. Remplacer la note par une synthèse locale des passages indexés. |
| `DELETE /affaires/{id}` | Administration. Supprimer la base, ses vecteurs et les pages copiées. Les fichiers d’origine restent sur disque. Un site en cours de synchronisation peut renvoyer 409. |
| `GET /conversations` | Liste `conversations` des fils accessibles, avec `message_count`, sans le texte des messages. |
| `POST /conversations` | Créer un fil avec un objet JSON, éventuellement vide. Le serveur renvoie le fil et son `id`. |
| `GET /conversations/{id}` | Charger le fil avec ses `messages` et sa sélection `grounding`. |
| `PUT /conversations/{id}` | Renommer via `title` ou définir la sélection initiale via `grounding`. Les messages sont ajoutés par `/chat` et `/chat/attachment`. |
| `DELETE /conversations/{id}` | Supprimer le fil, son historique et ses pièces jointes. |
| `POST /search` | [Rechercher un extrait](#rechercher-un-extrait) dans les bases locales. |
| `POST /chat` | [Demander une réponse](#demander-une-réponse) avec ou sans conservation de l’échange. |
| `POST /chat/attachment` | [Joindre un document](#joindre-un-document-à-une-conversation) à une question dans un fil existant. |

Depuis la racine du projet sur l’hôte, un administrateur peut aussi enregistrer un dossier existant avec `python3 backend/ingest.py "Urbanisme" urbanisme`. Précisez `--port` si nécessaire.

### Diagnostiquer une erreur

Avant le début du flux, les erreurs de requête comportent généralement un champ JSON `detail`. Il peut contenir un message ou une liste d’erreurs de validation avec le champ en cause dans `loc` et le motif dans `msg`. Évitez de journaliser le corps intégral, qui peut reprendre des données envoyées par le client. Après le début du flux, surveillez les événements `warning`, `error` et `done`.

| Code | Vérification |
|---|---|
| 400 ou 422 | Vérifiez les champs, les longueurs, le format du fichier et l’URL publique. |
| 401 ou 403 | Vérifiez la session avec `GET /session`, notamment `authenticated`, `must_change_password` et `role`. Contrôlez l’en-tête `Authorization`, l’origine de la requête et les options Web du serveur. |
| 404 | Vérifiez l’identifiant, les droits sur chaque base et la disponibilité de la conversation ou du fichier. |
| 409 | Vérifiez les doublons, les actions sur votre propre compte administrateur, les dossiers qui se recouvrent, les changements de sélection et les synchronisations en cours. |
| 411 ou 413 | Fournissez la longueur du contenu et respectez les limites de taille et les quotas de votre espace personnel. |
| 429 | Après 15 tentatives de connexion échouées ou encore en cours en une minute depuis la même adresse IP, attendez une minute avant de réessayer. |
| 503 | Pour `/health/ready`, lisez directement `database`, `ollama`, `chat_installed`, `embed_installed` et `verify_installed` dans le corps JSON. Pour un échec d’indexation ou de génération de la note, vérifiez aussi les journaux du serveur. |
