# -*- coding: utf-8 -*-
"""Classement public du mois : partageurs et commerces à l'honneur.

Tout part des clics VALIDÉS (CampaignClick.is_paid), c'est-à-dire ceux que
le contrôle anti-fraude a déjà acceptés. Un clic refusé, un partage exclu
par l'admin ou un partageur dont les clics ont été annulés après un
signalement ne comptent jamais.

Ce qui sort de ce module est destiné à une page PUBLIQUE : on ne renvoie que
le nom choisi pour le classement, la commune principale, le rang, le nombre de clics
validés et l'évolution. Jamais un gain, un numéro, une adresse e-mail, ni
User.pseudo, qui est fabriqué à partir de l'adresse e-mail.

Les comptages sont mis en cache quelques minutes par processus : la page est
« en direct » à cinq minutes près, ce qui suffit pour un classement mensuel
et évite de recompter tous les clics du mois à chaque visite. La visibilité
des personnes, elle, est relue à chaque affichage.
"""
import html
import re
import time
import unicodedata
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, distinct

from benin_communes import DEPARTEMENTS_COMMUNES
from models import (
    db, User, Campaign, CampaignShare, CampaignClick, SignalementPartageur,
    SaisonClassement, SystemConfig, ExclusionClassement, ResultatClassement,
)

FUSEAU_BENIN = ZoneInfo("Africa/Porto-Novo")
UTC = ZoneInfo("UTC")

DUREE_CACHE_SECONDES = 300
JOURS_REVELATION = 30
TAILLE_CLASSEMENT = 10
MOIS_FIDELITE = 6
# Dernière ligne droite : la page annonce que la vérification a commencé.
HEURES_VERIFICATION = 48

MOIS_FR = (
    "janvier", "février", "mars", "avril", "mai", "juin", "juillet",
    "août", "septembre", "octobre", "novembre", "décembre",
)

# Teintes des pastilles d'initiales : sombres et assez différentes en
# luminosité pour rester lisibles avec un texte blanc.
TEINTES_AVATAR = (
    "#066FA7", "#08486E", "#B45309", "#0F766E", "#7C3AED",
    "#BE185D", "#4338CA", "#15803D", "#9A3412", "#334155",
)

# Zone de classement : le DÉPARTEMENT de la zone principale, choisie à
# l'inscription. Les communes ajoutées ensuite (zones_partageur) se changent à
# volonté : les prendre en compte permettrait de se placer là où la
# concurrence est la plus faible. Les clics de toutes les zones comptent, mais
# une personne n'est classée que dans un seul département.
DEPARTEMENT_DE = {commune: d for d, communes in DEPARTEMENTS_COMMUNES.items() for commune in communes}

DANS = {
    "Alibori": "dans l'Alibori", "Atacora": "dans l'Atacora", "Atlantique": "dans l'Atlantique",
    "Borgou": "dans le Borgou", "Collines": "dans les Collines", "Couffo": "dans le Couffo",
    "Donga": "dans la Donga", "Littoral": "dans le Littoral", "Mono": "dans le Mono",
    "Ouémé": "dans l'Ouémé", "Plateau": "dans le Plateau", "Zou": "dans le Zou",
}


def departement_de(commune, province):
    """Département de la zone principale. Les comptes anciens n'ont parfois
    qu'un département, sans commune ; « Non spécifiée » ne compte pas."""
    if commune in DEPARTEMENT_DE:
        return DEPARTEMENT_DE[commune]
    return province if province in DEPARTEMENTS_COMMUNES else ""


_cache = {}


# ---------------------------------------------------------------------------
# Dates : un mois de classement suit le calendrier du Bénin, pas celui d'UTC.
# Les clics sont enregistrés en UTC naïf (datetime.utcnow), on convertit donc
# les bornes du mois local en UTC naïf avant de filtrer.
# ---------------------------------------------------------------------------
def maintenant_benin():
    return datetime.now(FUSEAU_BENIN)


def _vers_utc_naif(dt_local):
    return dt_local.astimezone(UTC).replace(tzinfo=None)


def mois_courant():
    m = maintenant_benin()
    return m.year, m.month


def mois_precedent(annee, mois):
    return (annee - 1, 12) if mois == 1 else (annee, mois - 1)


def mois_suivant(annee, mois):
    return (annee + 1, 1) if mois == 12 else (annee, mois + 1)


def cle_mois(annee, mois):
    return f"{annee:04d}-{mois:02d}"


def lire_cle_mois(texte):
    """« 2026-10 » -> (2026, 10), ou None si la valeur est invalide."""
    try:
        annee, mois = (int(x) for x in (texte or "").split("-"))
        if 2024 <= annee <= 2100 and 1 <= mois <= 12:
            return annee, mois
    except ValueError:
        pass
    return None


def nom_du_mois(annee, mois, avec_annee=False):
    nom = MOIS_FR[mois - 1]
    return f"{nom} {annee}" if avec_annee else nom


def de_mois(annee, mois):
    """« de novembre », mais « d'octobre », « d'avril » et « d'août »."""
    nom = MOIS_FR[mois - 1]
    return f"d'{nom}" if nom[0] in "ao" else f"de {nom}"


def debut_de_saison_locale(annee, mois):
    return datetime(annee, mois, 1, tzinfo=FUSEAU_BENIN)


def fin_de_saison_locale(annee, mois):
    """Instant de fin du mois, en heure du Bénin (pour le compte à rebours)."""
    return debut_de_saison_locale(*mois_suivant(annee, mois))


def bornes_du_mois(annee, mois):
    """Début et fin du mois (heure du Bénin), en UTC naïf. Fin exclue."""
    return (_vers_utc_naif(debut_de_saison_locale(annee, mois)),
            _vers_utc_naif(fin_de_saison_locale(annee, mois)))


def mois_termine(annee, mois):
    return datetime.utcnow() >= bornes_du_mois(annee, mois)[1]


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def _en_cache(cle, calcul, frais=False):
    maintenant = time.monotonic()
    trouve = _cache.get(cle)
    if trouve and not frais and maintenant - trouve[0] < DUREE_CACHE_SECONDES:
        return trouve[1]
    valeur = calcul()
    _cache[cle] = (maintenant, valeur)
    if len(_cache) > 60:
        for k, (t, _) in list(_cache.items()):
            if maintenant - t >= DUREE_CACHE_SECONDES:
                _cache.pop(k, None)
    return valeur


def vider_cache():
    _cache.clear()


# ---------------------------------------------------------------------------
# Présentation : ce qu'une page publique a le droit de montrer
# ---------------------------------------------------------------------------
def initiale(texte):
    for c in (texte or "").strip():
        if c.isalnum():
            return c.upper()
    return "P"


def teinte(identifiant):
    return TEINTES_AVATAR[(identifiant or 0) % len(TEINTES_AVATAR)]


NOM_FORME = re.compile(r"[^\W_][\w .\-]{1,18}[^\W_]", re.UNICODE)
NOMS_RESERVES = ("pubwek", "admin", "moderateur", "support")


def cle_nom(nom):
    """Forme normalisée : « Awa_229 », « awa 229 » et « Äwa229 » se confondent."""
    plat = unicodedata.normalize("NFKD", (nom or "").casefold())
    return "".join(c for c in plat if c.isalnum())


def verifier_nom_public(nom, user):
    """Nom choisi pour le classement. Renvoie (nom nettoyé, erreur ou None)."""
    nom = " ".join((nom or "").split())
    cle = cle_nom(nom)
    if not (3 <= len(nom) <= 20) or not NOM_FORME.fullmatch(nom) or not (3 <= len(cle) <= 40):
        return nom, "Choisissez un nom de 3 à 20 caractères : lettres, chiffres, espaces, points ou tirets."
    if sum(c.isdigit() for c in nom) > 4:
        return nom, "Quatre chiffres au maximum : ce nom est public, n'y mettez pas de numéro de téléphone."
    if any(r in cle for r in NOMS_RESERVES):
        return nom, "Ce nom est réservé, choisissez-en un autre."
    if User.query.filter(User.nom_classement_cle == cle, User.id != user.id).first():
        return nom, "Ce nom est déjà pris par un autre partageur, choisissez-en un autre."
    return nom, None


# ---------------------------------------------------------------------------
# Comptage des clics validés
# ---------------------------------------------------------------------------
def _jour_benin():
    """Jour calendaire du clic au Bénin (UTC+1 toute l'année)."""
    if db.engine.dialect.name == "sqlite":
        return func.date(CampaignClick.clicked_at, "+1 hour")
    return func.date(CampaignClick.clicked_at + timedelta(hours=1))


def _condition_partageur():
    """Compte doté du profil partageur, validé et actif."""
    return db.and_(
        db.or_(User.role == "partageur", User.profils.like("%partageur%")),
        User.profil_partageur_en_attente.is_(False),
        User.is_disabled.is_(False),
        User.is_confirmed.is_(True),
    )


def _partageurs_sanctionnes(debut, fin):
    """Partageurs sortis du classement du mois : des clics leur ont été annulés
    après un signalement traité pendant le mois, ou traité ensuite (période de
    vérification) mais portant sur un partage actif ce mois-là."""
    actif_ce_mois = db.session.query(CampaignClick.id).filter(
        CampaignClick.campaign_share_id == CampaignShare.id,
        CampaignClick.clicked_at >= debut, CampaignClick.clicked_at < fin,
    ).correlate(CampaignShare).exists()
    lignes = db.session.query(distinct(CampaignShare.sharer_id)).join(
        SignalementPartageur, SignalementPartageur.campaign_share_id == CampaignShare.id
    ).filter(
        SignalementPartageur.statut == "clics_annules",
        SignalementPartageur.traite_le >= debut,
        db.or_(SignalementPartageur.traite_le < fin, actif_ce_mois),
    ).all()
    return {l[0] for l in lignes}


def _partageurs_mal_notes(debut, fin):
    """Au moins deux annonceurs différents ont noté « Aucun contact » pendant
    le mois, et ces notes l'emportent sur les bonnes : pas de récompense."""
    negatives, positives = {}, {}
    notes = db.session.query(
        CampaignShare.sharer_id, CampaignShare.note_annonceur, Campaign.user_id
    ).join(Campaign, Campaign.id == CampaignShare.campaign_id).filter(
        CampaignShare.note_annonceur.isnot(None),
        CampaignShare.note_annonceur_le >= debut, CampaignShare.note_annonceur_le < fin,
    )
    for sharer, note, annonceur in notes:
        if note == "aucun_contact":
            negatives.setdefault(sharer, []).append(annonceur)
        elif note == "bons_contacts":
            positives[sharer] = positives.get(sharer, 0) + 1
    return {s for s, l in negatives.items() if len(set(l)) >= 2 and len(l) > positives.get(s, 0)}


def _ecartes(annee, mois):
    return {l[0] for l in db.session.query(ExclusionClassement.user_id).filter_by(mois=cle_mois(annee, mois))}


def _compter_partageurs(debut, fin, inscrits_depuis=None):
    """Clics validés et jours actifs de chaque participant sur [debut, fin)."""
    requete = db.session.query(
        User.id, User.commune, User.province,
        func.count(CampaignClick.id).label("clics"),
        func.count(distinct(_jour_benin())).label("jours"),
        func.max(CampaignClick.clicked_at).label("dernier"),
    ).join(
        CampaignShare, CampaignShare.sharer_id == User.id
    ).join(
        CampaignClick, CampaignClick.campaign_share_id == CampaignShare.id
    ).filter(
        _condition_partageur(),
        User.classement_visible.is_(True),
        User.nom_classement.isnot(None),
        CampaignShare.exclu.is_(False),
        CampaignClick.is_paid.is_(True),
        CampaignClick.clicked_at >= debut,
        CampaignClick.clicked_at < fin,
    )
    if inscrits_depuis is not None:
        requete = requete.filter(User.created_at >= inscrits_depuis)
    lignes = requete.group_by(User.id, User.commune, User.province).all()
    exclus = _partageurs_sanctionnes(debut, fin)
    # Égalité de clics : celui qui a été actif le plus de jours passe devant,
    # puis celui qui a atteint ce total le premier.
    return sorted((l for l in lignes if l.id not in exclus),
                  key=lambda l: (-l.clics, -l.jours, l.dernier, l.id))


def _tous(annee, mois, revelation=False, frais=False):
    """Liste complète du mois, sans découpage : la seule partie en cache."""
    def calcul():
        debut, fin = bornes_du_mois(annee, mois)
        maintenant = datetime.utcnow()
        depuis = min(fin, maintenant) - timedelta(days=JOURS_REVELATION) if revelation else None
        lignes = _compter_partageurs(debut, fin, depuis)
        hier = []
        # Évolution sur 24 h : même calcul, arrêté à hier à la même heure. Pas
        # d'évolution pour un mois terminé, ni pendant le premier jour.
        if debut <= maintenant < fin and maintenant - debut > timedelta(days=1):
            hier = _compter_partageurs(debut, maintenant - timedelta(days=1), depuis)
        mal_notes = _partageurs_mal_notes(debut, fin)
        return (
            [{"id": l.id, "commune": l.commune or "", "departement": departement_de(l.commune, l.province),
              "clics": int(l.clics), "jours": int(l.jours),
              "mal_note": l.id in mal_notes} for l in lignes],
            [(l.id, departement_de(l.commune, l.province)) for l in hier],
        )
    return _en_cache(("tous", annee, mois, bool(revelation)), calcul, frais)


def _noms_visibles():
    """Nom public actuel de chaque participant. Relu à chaque affichage : le
    cache est propre à chaque processus du serveur, un retrait ou un
    changement de nom doit pourtant se voir tout de suite partout."""
    return dict(db.session.query(User.id, User.nom_classement).filter(
        _condition_partageur(), User.classement_visible.is_(True), User.nom_classement.isnot(None)).all())


def jours_minimum():
    return SystemConfig.get_config().classement_jours_actifs_min or 0


def lignes_du_mois(annee, mois, departement=None, revelation=False, frais=False):
    """Classement provisoire complet, calculé sur les clics."""
    lignes, hier = _tous(annee, mois, revelation, frais)
    noms, ecartes, minimum = _noms_visibles(), _ecartes(annee, mois), jours_minimum()

    def garder(uid, lieu):
        return uid in noms and uid not in ecartes and (not departement or lieu == departement)

    rangs_hier = {uid: i + 1 for i, uid in enumerate(uid for uid, lieu in hier if garder(uid, lieu))}
    resultat = []
    for l in lignes:
        if not garder(l["id"], l["departement"]):
            continue
        rang = len(resultat) + 1
        avant = rangs_hier.get(l["id"])
        if not rangs_hier:
            evo, sens = None, "stable"
        elif avant is None:
            evo, sens = "Entrée", "nouveau"
        elif avant > rang:
            evo, sens = f"+{avant - rang}", "monte"
        elif avant < rang:
            evo, sens = f"-{rang - avant}", "descend"
        else:
            evo, sens = "=", "stable"
        nom = noms[l["id"]]
        resultat.append({**l, "nom": nom, "rang": rang, "initiale": initiale(nom), "teinte": teinte(l["id"]),
                         "eligible": l["jours"] >= minimum and not l["mal_note"],
                         "evolution": evo, "sens": sens})
    return resultat


# ---------------------------------------------------------------------------
# Ce que montrent les pages
# ---------------------------------------------------------------------------
def saison(annee, mois):
    return SaisonClassement.query.filter_by(mois=cle_mois(annee, mois)).first()


def est_publie(annee, mois):
    s = saison(annee, mois)
    return bool(s and s.resultats_publies_le)


def etat_saison(annee, mois):
    """en_cours | derniere_ligne (48 dernières heures) | verification | officiel"""
    if est_publie(annee, mois):
        return "officiel"
    if mois_termine(annee, mois):
        return "verification"
    reste = bornes_du_mois(annee, mois)[1] - datetime.utcnow()
    return "derniere_ligne" if reste <= timedelta(hours=HEURES_VERIFICATION) else "en_cours"


def _officiels(annee, mois, categorie, departement=""):
    """Places figées, sans les personnes qui ne souhaitent plus apparaître.
    Leur rang n'est pas réattribué : un résultat officiel ne bouge plus."""
    noms = _noms_visibles()
    lignes = ResultatClassement.query.filter_by(
        mois=cle_mois(annee, mois), categorie=categorie, departement=departement or ""
    ).order_by(ResultatClassement.rang).all()
    return [{
        "id": r.user_id, "rang": r.rang, "nom": noms[r.user_id], "commune": r.commune_affichee,
        "clics": r.clics, "jours": r.jours, "eligible": True, "initiale": initiale(noms[r.user_id]),
        "teinte": teinte(r.user_id), "evolution": None, "sens": "stable",
    } for r in lignes if r.user_id in noms]


def classement_partageurs(annee, mois, departement=None, revelation=False, taille=TAILLE_CLASSEMENT):
    """Ce que montre la page publique : `lignes` (rang 1 en tête) et `total`
    (participants classés, 0 pour un résultat officiel)."""
    if est_publie(annee, mois):
        categorie = "revelation" if revelation else ("departement" if departement else "benin")
        return {"lignes": _officiels(annee, mois, categorie, departement)[:taille], "total": 0}
    lignes = lignes_du_mois(annee, mois, departement, revelation)
    return {"lignes": lignes[:taille], "total": len(lignes)}


def position_partageur(user, annee, mois):
    """Rang d'un partageur au Bénin et dans son département, pour son tableau de
    bord. Calculé même s'il ne participe pas, pour lui montrer où il se
    situerait : rien de tout cela n'est public."""
    debut, fin = bornes_du_mois(annee, mois)
    base = db.session.query(
        func.count(CampaignClick.id), func.count(distinct(_jour_benin()))
    ).join(CampaignShare, CampaignShare.id == CampaignClick.campaign_share_id).filter(
        CampaignShare.sharer_id == user.id,
        CampaignShare.exclu.is_(False),
        CampaignClick.is_paid.is_(True),
        CampaignClick.clicked_at >= debut,
        CampaignClick.clicked_at < fin,
    ).one()
    mes_clics, mes_jours = int(base[0] or 0), int(base[1] or 0)

    exclusion = ExclusionClassement.query.filter_by(mois=cle_mois(annee, mois), user_id=user.id).first()
    sanctionne = user.id in _partageurs_sanctionnes(debut, fin)

    national = lignes_du_mois(annee, mois)
    departement = departement_de(user.commune, user.province)
    local = [l for l in national if l["departement"] == departement] if departement else []

    def rang_dans(lignes):
        # Pour un non-participant : le rang qu'il occuperait avec ses clics.
        for i, l in enumerate(lignes):
            if l["id"] == user.id:
                return i + 1
        return 1 + sum(1 for l in lignes if l["clics"] > mes_clics)

    rang_national = rang_dans(national) if mes_clics else None
    manque = 0
    if rang_national and rang_national > TAILLE_CLASSEMENT and len(national) >= TAILLE_CLASSEMENT:
        manque = max(1, national[TAILLE_CLASSEMENT - 1]["clics"] - mes_clics + 1)

    return {
        "clics": mes_clics,
        "jours": mes_jours,
        "jours_min": jours_minimum(),
        "rang_national": rang_national,
        "rang_departement": rang_dans(local) if (mes_clics and departement) else None,
        "departement": departement,
        "dans_departement": DANS.get(departement, ""),
        "manque_top": manque,
        "dans_le_top": bool(rang_national and rang_national <= TAILLE_CLASSEMENT),
        "ecarte": bool(exclusion or sanctionne),
        "motif": exclusion.motif if exclusion else
                 ("Des clics ont été annulés après un signalement." if sanctionne else None),
    }


def departements_participants(annee, mois):
    """Départements qui ont au moins un participant classé ce mois-ci, et celui
    qui en compte le plus (choix par défaut)."""
    if est_publie(annee, mois):
        noms = _noms_visibles()
        lieux = [d for d, uid in db.session.query(ResultatClassement.departement, ResultatClassement.user_id)
                 .filter_by(mois=cle_mois(annee, mois), categorie="departement") if uid in noms]
    else:
        lieux = [l["departement"] for l in lignes_du_mois(annee, mois) if l["departement"]]
    effectifs = {}
    for lieu in lieux:
        effectifs[lieu] = effectifs.get(lieu, 0) + 1
    plus_actif = max(effectifs, key=lambda d: (effectifs[d], d)) if effectifs else ""
    return sorted(effectifs), plus_actif


def etat_lots_departement(lignes):
    """Pour chaque département : participants remplissant les conditions, et
    si son lot est ouvert. Le plafond va aux départements qui en ont le plus,
    puis à ceux qui ont le plus de clics. On compte les participants qui
    remplissent les conditions : quatre comptes vides ne débloquent rien."""
    config = SystemConfig.get_config()
    minimum = max(1, config.classement_participants_min or 1)
    plafond = max(0, config.classement_lots_departement_max or 0)
    nombre, clics = {d: 0 for d in DEPARTEMENTS_COMMUNES}, {d: 0 for d in DEPARTEMENTS_COMMUNES}
    for l in lignes:
        if l["eligible"] and l["departement"] in nombre:
            nombre[l["departement"]] += 1
            clics[l["departement"]] += l["clics"]
    qualifies = sorted((d for d in nombre if nombre[d] >= minimum), key=lambda d: (-nombre[d], -clics[d], d))
    ouverts = qualifies[:plafond]
    return {d: {"nombre": nombre[d], "manque": max(0, minimum - nombre[d]), "ouvert": d in ouverts,
                "plafonne": d in qualifies and d not in ouverts} for d in nombre}, ouverts


# ---------------------------------------------------------------------------
# Commerces à l'honneur : trois distinctions, pas un classement.
# Le volume de contacts dépend surtout du budget, on ne classe donc pas les
# annonceurs entre eux : on met en avant un profil de chaque sorte.
# ---------------------------------------------------------------------------
TITRES_COMMERCE = {"contacte": "Le plus contacté", "fidele": "Le plus fidèle", "nouveau": "Nouveau commerce"}


def _clics_par_annonceur(debut, fin):
    lignes = db.session.query(
        Campaign.user_id, func.count(CampaignClick.id)
    ).join(
        CampaignShare, CampaignShare.campaign_id == Campaign.id
    ).join(
        CampaignClick, CampaignClick.campaign_share_id == CampaignShare.id
    ).filter(
        CampaignClick.is_paid.is_(True),
        CampaignClick.clicked_at >= debut,
        CampaignClick.clicked_at < fin,
    ).group_by(Campaign.user_id).all()
    return {uid: int(n) for uid, n in lignes}


def _chiffres_commerces(annee, mois, frais=False):
    """Clics du mois, mois de suite et première campagne, par annonceur."""
    def calcul():
        clics = _clics_par_annonceur(*bornes_du_mois(annee, mois))
        suite = {uid: 1 for uid in clics}
        actifs = set(clics)
        a, m = annee, mois
        for _ in range(MOIS_FIDELITE - 1):
            if not actifs:
                break
            a, m = mois_precedent(a, m)
            actifs &= set(_clics_par_annonceur(*bornes_du_mois(a, m)))
            for uid in actifs:
                suite[uid] += 1
        premieres = dict(
            db.session.query(Campaign.user_id, func.min(Campaign.created_at))
            .filter(Campaign.user_id.in_(list(clics))).group_by(Campaign.user_id).all()
        ) if clics else {}
        return clics, suite, premieres
    return _en_cache(("commerces", annee, mois), calcul, frais)


def _annonceurs_visibles(ids):
    if not ids:
        return {}
    return {u.id: u for u in User.query.filter(
        User.id.in_(list(ids)), User.commerce_visible.is_(True), User.is_disabled.is_(False),
        User.company_name.isnot(None), User.company_name != "")}


def nom_commerce(user):
    # Les noms modifiés depuis le tableau de bord sont stockés échappés
    # (bleach), ceux de l'inscription ne le sont pas.
    return html.unescape(user.company_name or "").strip()


def _fiche_commerce(user, distinction, detail):
    # Pas de commune : un annonceur n'en déclare pas, User.commune est celle du
    # profil partageur quand le compte a les deux.
    nom = nom_commerce(user)
    return {
        "id": user.id, "cle": distinction, "titre": TITRES_COMMERCE[distinction], "nom": nom,
        "commune": "", "detail": detail, "initiale": initiale(nom),
        "teinte": teinte(user.id), "logo": bool(user.logo),
    }


def calculer_commerces(annee, mois, frais=False):
    """Au plus trois commerces, une distinction chacun. Provisoire."""
    clics, suite, premieres = _chiffres_commerces(annee, mois, frais)
    debut, fin = bornes_du_mois(annee, mois)
    ecartes = _ecartes(annee, mois)
    visibles = {uid: u for uid, u in _annonceurs_visibles(clics).items() if uid not in ecartes}
    candidats = sorted(visibles, key=lambda uid: (-clics[uid], uid))
    choisis, deja = [], set()

    def retenir(uid, distinction, detail):
        choisis.append(_fiche_commerce(visibles[uid], distinction, detail))
        deja.add(uid)

    if candidats:
        retenir(candidats[0], "contacte", "Record de contacts")
    fideles = sorted((u for u in candidats if u not in deja and suite[u] >= 2),
                     key=lambda u: (-suite[u], -clics[u], u))
    if fideles:
        n = suite[fideles[0]]
        retenir(fideles[0], "fidele", f"{n} mois de suite" + (" ou plus" if n == MOIS_FIDELITE else ""))
    nouveaux = [u for u in candidats if u not in deja and premieres.get(u) and debut <= premieres[u] < fin]
    if nouveaux:
        retenir(nouveaux[0], "nouveau", "Première campagne")
    return choisis


def commerces_a_l_honneur(annee, mois):
    if not est_publie(annee, mois):
        return calculer_commerces(annee, mois)
    lignes = ResultatClassement.query.filter_by(
        mois=cle_mois(annee, mois), categorie="commerce").order_by(ResultatClassement.rang).all()
    visibles = _annonceurs_visibles([r.user_id for r in lignes if r.user_id])
    return [_fiche_commerce(visibles[r.user_id], r.distinction, r.detail)
            for r in lignes if r.user_id in visibles and r.distinction in TITRES_COMMERCE]


# ---------------------------------------------------------------------------
# Résultats officiels
# ---------------------------------------------------------------------------
def preparer_resultats(annee, mois):
    """Places qui deviendraient officielles si on publiait maintenant, calculées
    sans cache. Seuls les participants éligibles (jours actifs suffisants, pas
    mal notés) y figurent.

    UN SEUL LOT PAR PERSONNE. Les lots sont attribués du plus prestigieux au
    plus local : podium du Bénin, révélation, départements, commerces. Quand
    le premier d'un classement est déjà récompensé, son lot passe au suivant ;
    sa place, elle, ne change pas.
    """
    places = []
    s = saison(annee, mois)

    def ajouter(categorie, lignes, departement=""):
        for i, l in enumerate(lignes[:TAILLE_CLASSEMENT]):
            places.append({
                "categorie": categorie, "departement": departement, "rang": i + 1, "user_id": l["id"],
                "nom": l["nom"], "commune_affichee": l["commune"], "clics": l["clics"], "jours": l["jours"],
                "recompense": None,
            })

    toutes = lignes_du_mois(annee, mois, frais=True)
    eligibles = [l for l in toutes if l["eligible"]]
    ajouter("benin", eligibles)
    for d in sorted({l["departement"] for l in eligibles if l["departement"]}):
        ajouter("departement", [l for l in eligibles if l["departement"] == d], d)
    ajouter("revelation", [l for l in lignes_du_mois(annee, mois, revelation=True, frais=True) if l["eligible"]])
    for i, c in enumerate(calculer_commerces(annee, mois, frais=True)):
        places.append({
            "categorie": "commerce", "departement": "", "rang": i + 1, "user_id": c["id"], "nom": c["nom"][:150],
            "commune_affichee": c["commune"], "clics": 0, "jours": 0, "distinction": c["cle"],
            "detail": c["detail"], "recompense": None,
        })
    if not s:
        return places

    recompenses = set()

    def lot(texte):
        return (texte or "").strip() or None

    def attribuer(texte, candidates):
        """Le lot va au mieux placé qui n'a encore rien gagné."""
        if not texte:
            return
        for p in candidates:
            if p["user_id"] not in recompenses:
                p["recompense"] = texte
                recompenses.add(p["user_id"])
                return

    def du_groupe(categorie, departement=""):
        return [p for p in places if p["categorie"] == categorie and p["departement"] == departement]

    benin = du_groupe("benin")
    for rang, texte in ((1, s.recompense_premier), (2, s.recompense_podium), (3, s.recompense_podium)):
        attribuer(lot(texte), [p for p in benin if p["rang"] == rang])
    attribuer(lot(s.recompense_revelation), du_groupe("revelation"))
    _, ouverts = etat_lots_departement(toutes)
    for d in ouverts:
        attribuer(lot(s.recompense_departement), du_groupe("departement", d))
    for p in du_groupe("commerce"):
        attribuer(lot(s.recompense_commerces), [p])
    return places


def libelle_place(place):
    """« 1re place au Bénin », « 2e place dans le Zou », « Révélation du mois »."""
    lire = (lambda c: place.get(c)) if isinstance(place, dict) else (lambda c: getattr(place, c))
    categorie, rang = lire("categorie"), lire("rang")
    if categorie == "commerce":
        return TITRES_COMMERCE.get(lire("distinction"), "Commerce à l'honneur")
    if categorie == "revelation" and rang == 1:
        return "Révélation du mois"
    ordinal = "1re" if rang == 1 else f"{rang}e"
    if categorie == "revelation":
        return f"{ordinal} place parmi les nouveaux"
    return f"{ordinal} place " + ("au Bénin" if categorie == "benin" else DANS.get(lire("departement"), ""))


def maximum_de_lots(s):
    """Nombre de lots au plus pour un mois, selon les champs remplis."""
    if not s:
        return 0
    rempli = lambda t: bool((t or "").strip())
    return (rempli(s.recompense_premier) + 2 * rempli(s.recompense_podium) + rempli(s.recompense_revelation)
            + min(len(DEPARTEMENTS_COMMUNES), max(0, SystemConfig.get_config().classement_lots_departement_max or 0))
            * rempli(s.recompense_departement)
            + len(TITRES_COMMERCE) * rempli(s.recompense_commerces))
