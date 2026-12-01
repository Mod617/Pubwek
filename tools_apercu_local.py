# -*- coding: utf-8 -*-
"""Serveur d'apercu local (port 5001) pour la refonte du design.

Demarre Pubwek sur une base SQLite temporaire, remplie de comptes et de
campagnes de demonstration, et expose /_apercu/<role> pour se connecter
d'un clic (partageur, annonceur, admin). Sert uniquement a regarder les
pages migrees : n'affecte ni la base de travail locale ni la production.

    python tools_apercu_local.py
    http://localhost:5001/_apercu/partageur?next=/dashboard/partageur
"""
import os, sys, tempfile, datetime
PROJ = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PROJ)


def _port():
    """Port d'ecoute : --port <n>, puis PORT, puis 5001 par defaut."""
    if "--port" in sys.argv:
        return int(sys.argv[sys.argv.index("--port") + 1])
    return int(os.environ.get("PORT") or 5001)


PORT = _port()
# Base et dossier de travail distincts par port : deux apercus peuvent tourner
# en parallele sans que l'un verrouille ou efface les donnees de l'autre.
_suffixe = "" if PORT == 5001 else f"_{PORT}"
db = os.path.join(tempfile.gettempdir(), f"pubwek_preview{_suffixe}.db")
if os.environ.get("APERCU_RESET", "1") == "1" and os.path.exists(db):
    os.remove(db)
# Dossier de televersement separe : au demarrage, l'application lance un
# nettoyage des fichiers orphelins. Sans cette isolation, l'apercu supprimerait
# de vrais fichiers du dossier uploads_secure du projet.
APERCU_WORKDIR = os.path.join(tempfile.gettempdir(), f"pubwek_apercu{_suffixe}")
os.makedirs(APERCU_WORKDIR, exist_ok=True)

os.chdir(APERCU_WORKDIR)   # -> UPLOAD_FOLDER = <temp>/uploads_secure

os.environ.update({
    # Cle >= 32 caracteres : en dessous, config.py en tire une au hasard a
    # chaque demarrage, ce qui invalide sessions et liens de reinitialisation.
    "ENV": "development", "SECRET_KEY": "apercu_local_pubwek_cle_de_developpement",
    "DATABASE_URL": "sqlite:///" + db.replace("\\", "/"),
    "ADMIN_EMAIL": "admin@x.com", "ADMIN_PASSWORD": "AdminX123!",
    # Sans ce secret, les routes PDF (recus de retraits et de transactions)
    # repondent 500 : elles signent une certification avant le rendu.
    "DOCUMENT_SIGNING_SECRET": "apercu_local_signature_de_documents",
})
import main
from models import db as _db, User, Campaign


app = main.app


def _semer_classement(partageur_demo, annonceur_demo):
    """Donnees du classement du mois : une trentaine de partageurs inscrits
    au classement, cinq commerces et des clics valides repartis sur le mois
    en cours et les precedents (palmares, evolution sur 24 h, fidelite)."""
    import random
    from models import CampaignShare, CampaignClick, SaisonClassement
    import classement as clt

    hasard = random.Random(2026)
    maintenant = datetime.datetime.utcnow()
    annee, mois = clt.mois_courant()
    debut_mois, _ = clt.bornes_du_mois(annee, mois)
    precedent = clt.mois_precedent(annee, mois)
    debut_prec, fin_prec = clt.bornes_du_mois(*precedent)

    commerces = [
        ("Chez Maman Rose", "Cotonou", 4), ("Elegance Coiffure", "Abomey-Calavi", 3),
        ("Tech Plus Benin", "Parakou", 0), ("Ayaba Jus Naturels", "Porto-Novo", 1),
        ("Ets Gbedo Electro", "Cotonou", 2),
    ]
    campagnes = []
    for i, (nom, commune, mois_avant) in enumerate(commerces):
        u = User(email=f"commerce{i}@example.com", role="annonceur", company_name=nom,
                 commune=commune, commerce_visible=True, has_accepted_terms=True,
                 password_hash=annonceur_demo.password_hash)
        _db.session.add(u)
        _db.session.flush()
        cree = debut_mois + datetime.timedelta(days=2) if mois_avant == 0 \
            else maintenant - datetime.timedelta(days=31 * mois_avant + 5)
        c = Campaign(user_id=u.id, promotion_type="produit", promotion_detail=f"Offre {nom}",
                     description="Campagne de demonstration du classement.", display_option="A",
                     media_type="photo", provinces="Littoral", communes=commune, duration_days=30,
                     target_whatsapp_views=50000, views_per_day=2000, total_cost=50000,
                     shared_to_partageurs=True, paid=True, validated=True, is_active=True,
                     status="active", created_at=cree)
        _db.session.add(c)
        _db.session.flush()
        campagnes.append((c, mois_avant))

    pseudos = [
        ("Awa229", "Abomey-Calavi", 1.00), ("KoffiLeVrai", "Cotonou", 0.93), ("MarietteShop", "Porto-Novo", 0.82),
        ("Rodrigue_pk", "Parakou", 0.71), ("Grace229", "Cotonou", 0.68), ("Senan", "Ouidah", 0.62),
        ("Tobi_bj", "Abomey-Calavi", 0.60), ("Edwige", "Bohicon", 0.55), ("Ulrich229", "Cotonou", 0.53),
        ("Fifame", "Porto-Novo", 0.50), ("Nadege", "Abomey-Calavi", 0.47), ("Mawuli", "Cotonou", 0.45),
        ("Rachida", "Cotonou", 0.42), ("Sylvain", "Abomey-Calavi", 0.41), ("Josiane", "Cotonou", 0.36),
        ("Chimene", "Abomey-Calavi", 0.38), ("Kevin229", "Cotonou", 0.33), ("Prisca", "Cotonou", 0.31),
        ("Sika", "Lokossa", 0.25), ("Dossou", "Abomey", 0.23), ("Pelagie", "Natitingou", 0.21),
        ("Romaric", "Djougou", 0.19), ("Ines229", "Cotonou", 0.18), ("Hugues", "Parakou", 0.17),
        ("Odile", "Ouidah", 0.15), ("Arnaud_cal", "Abomey-Calavi", 0.36), ("Bio_ctn", "Cotonou", 0.29),
        ("Hermann", "Cotonou", 0.27),
    ]
    nouveaux = {"Fifame", "Kevin229", "Arnaud_cal", "Sika", "Pelagie", "Ines229", "Odile"}
    jours_ecoules = max(1, (maintenant - debut_mois).days)
    ip = [0]

    def cliquer(share, nombre, depuis, jusqu_a, jours_actifs):
        jours = sorted(hasard.sample(range(max(1, (jusqu_a - depuis).days) or 1),
                                     min(jours_actifs, max(1, (jusqu_a - depuis).days))))
        for n in range(nombre):
            jour = jours[n % len(jours)]
            moment = depuis + datetime.timedelta(days=jour, minutes=hasard.randint(0, 1439))
            if moment >= jusqu_a:
                moment = jusqu_a - datetime.timedelta(minutes=hasard.randint(1, 600))
            ip[0] += 1
            _db.session.add(CampaignClick(campaign_share_id=share.id, link_type="whatsapp", is_paid=True,
                                          ip=f"10.{ip[0] // 60000 % 250}.{ip[0] // 250 % 250}.{ip[0] % 250}",
                                          clicked_at=moment, day_number=1))

    for i, (pseudo, commune, poids) in enumerate(pseudos):
        u = User(email=f"cl{i}@example.com", role="partageur", pseudo=f"prenom.nom{i}", commune=commune,
                 nom_classement=pseudo, nom_classement_cle=clt.cle_nom(pseudo),
                 province="Littoral", whatsapp_number=f"+2290150{i:06d}", is_confirmed=True,
                 has_accepted_terms=True, classement_visible=(pseudo != "Hermann"),
                 password_hash=partageur_demo.password_hash,
                 created_at=(maintenant - datetime.timedelta(days=hasard.randint(4, 25))) if pseudo in nouveaux
                 else maintenant - datetime.timedelta(days=200))
        _db.session.add(u)
        _db.session.flush()
        camp, _ = campagnes[i % len(campagnes)]
        s = CampaignShare(campaign_id=camp.id, sharer_id=u.id, created_at=debut_mois)
        _db.session.add(s)
        _db.session.flush()
        total = int(1300 * poids * jours_ecoules / 29) + hasard.randint(0, 25)
        actifs = min(jours_ecoules, max(3, int(jours_ecoules * (0.35 + poids * 0.6))))
        # Une partie des clics tombe dans les dernieres 24 h, de facon inegale,
        # pour que l'evolution du classement bouge.
        recents = int(total * hasard.choice((0.02, 0.05, 0.09, 0.14)))
        cliquer(s, total - recents, debut_mois, maintenant - datetime.timedelta(days=1), actifs)
        cliquer(s, recents, maintenant - datetime.timedelta(days=1), maintenant, 1)
        if pseudo not in nouveaux:
            autre = campagnes[(i + 1) % len(campagnes)][0]
            s2 = CampaignShare(campaign_id=autre.id, sharer_id=u.id, created_at=debut_prec)
            _db.session.add(s2)
            _db.session.flush()
            cliquer(s2, int(1100 * (1.05 - poids) * hasard.uniform(0.6, 1.2)) // 3, debut_prec, fin_prec, 12)

    # Fidelite : contacts sur les mois precedents pour les commerces anciens
    fidele = User(email="cl-fidele@example.com", role="partageur", pseudo="Ancien", commune="Cotonou",
                  province="Littoral", whatsapp_number="+2290159999999", is_confirmed=True,
                  has_accepted_terms=True, password_hash=partageur_demo.password_hash)
    _db.session.add(fidele)
    _db.session.flush()
    for camp, mois_avant in campagnes:
        if not mois_avant:
            continue
        s = CampaignShare(campaign_id=camp.id, sharer_id=fidele.id, created_at=camp.created_at)
        _db.session.add(s)
        _db.session.flush()
        a_, m_ = annee, mois
        for _ in range(mois_avant):
            a_, m_ = clt.mois_precedent(a_, m_)
            d, f = clt.bornes_du_mois(a_, m_)
            cliquer(s, 20, d, f, 5)

    # Le partageur de demo a quelques clics, sans participer : on voit l'invitation.
    s = CampaignShare(campaign_id=campagnes[0][0].id, sharer_id=partageur_demo.id, created_at=debut_mois)
    _db.session.add(s)
    _db.session.flush()
    cliquer(s, int(540 * jours_ecoules / 29), debut_mois, maintenant, max(3, jours_ecoules * 2 // 3))

    for saison_demo in (precedent, (annee, mois)):
      _db.session.add(SaisonClassement(
        mois=clt.cle_mois(*saison_demo),
        recompense_premier="Exemple : 15 000 FCFA sur le portefeuille",
        recompense_podium="Exemple : forfait internet 10 Go",
        recompense_departement="Exemple : 2 000 FCFA sur le portefeuille",
        recompense_revelation="Exemple : forfait internet 5 Go",
        recompense_commerces="Exemple : 1 000 clics offerts sur la prochaine campagne",
    ))
    _db.session.commit()


with app.app_context():
    _db.create_all()
    if not User.query.filter_by(email="partageur@example.com").first():
        p = User(email="partageur@example.com", role="partageur", pseudo="Testeur",
                 province="Littoral", commune="Cotonou",
                 whatsapp_number="+2290157290905",
                 is_confirmed=True,
                 password_hash=main.bcrypt.generate_password_hash("MotDePasse123!").decode())
        a = User(email="annonceur@example.com", role="annonceur",
                 company_name="Delices Alapkgo",
                 password_hash=main.bcrypt.generate_password_hash("MotDePasse123!").decode())
        p.has_accepted_terms = True
        a.has_accepted_terms = True
        _db.session.add_all([p, a]); _db.session.commit()

        # Quelques campagnes de demonstration ciblant la zone du partageur
        demos = [
            ("Menu Burger + Frites a 3 500 FCFA",
             "Livraison gratuite a Cotonou. Commandez avant 20h.", "A", 1200),
            ("Promo rentree : -30% sur les sacs",
             "Sacs, cahiers et fournitures scolaires.", "B", 800),
            ("Salon de coiffure Elegance",
             "Ouvert 7j/7 de 8h a 20h, quartier Fidjrosse.", "C", 450),
            ("Offre speciale fin d'annee",
             "Visuel refuse par la moderation, a corriger.", "A", 600),
        ]
        # Une campagne par etat d'affichage, pour voir toutes les sections
        etats = [
            {"paid": False, "validated": False, "is_active": False, "status": "pending_review"},
            {"paid": True,  "validated": False, "is_active": False, "status": "pending_review"},
            {"paid": True,  "validated": True,  "is_active": True,  "status": "active"},
            {"paid": True,  "validated": False, "is_active": False, "status": "rejete",
             "admin_status": "rejected", "can_claim_refund": True,
             "rejection_reason": "Le visuel contient un texte illisible sur mobile."},
        ]
        for (detail, desc, opt, cible), etat in zip(demos, etats):
            _db.session.add(Campaign(
                user_id=a.id, promotion_type="produit", promotion_detail=detail,
                description=desc, display_option=opt, media_type="photo",
                provinces="Littoral", communes="Cotonou", duration_days=7,
                target_whatsapp_views=cible, views_per_day=cible // 7,
                total_cost=cible * 25, whatsapp_views=cible // 3,
                views_today=cible // 20, current_day_number=2,
                shared_to_partageurs=True, **etat))
        _db.session.commit()

        # Partages de demonstration sur la campagne active : le partageur de
        # demo (statut expire) et deux autres, dont un signale par l'annonceur
        from models import CampaignShare, CampaignClick, SignalementPartageur
        active = Campaign.query.filter_by(is_active=True).first()
        autres = []
        for n, pseudo in enumerate(("Koffi229", "Awa_ctn")):
            u = User(email=f"{pseudo.lower()}@example.com", role="partageur", pseudo=pseudo,
                     whatsapp_number=f"+229015729091{n}",
                     province="Littoral", commune="Cotonou", is_confirmed=True, has_accepted_terms=True,
                     password_hash=p.password_hash)
            _db.session.add(u)
            autres.append(u)
        _db.session.commit()
        heure = datetime.datetime.utcnow()
        for u, nb_clics, il_y_a in ((p, 12, 30), (autres[0], 95, 20), (autres[1], 40, 10)):
            s = CampaignShare(campaign_id=active.id, sharer_id=u.id,
                              created_at=heure - datetime.timedelta(hours=il_y_a))
            _db.session.add(s)
            _db.session.flush()
            for i in range(nb_clics):
                _db.session.add(CampaignClick(campaign_share_id=s.id, link_type="whatsapp", is_paid=True,
                                              ip=f"10.9.{i // 200}.{i % 200}", day_number=1))
            if u is autres[0]:
                s.note_annonceur = "aucun_contact"
                _db.session.add(SignalementPartageur(
                    campaign_share_id=s.id, annonceur_id=a.id,
                    motif="95 clics mais seulement deux messages recus avec son pseudo."))
        _db.session.commit()

        _semer_classement(p, a)

        # Notifications de demonstration, a des heures variees, pour la cloche
        from models import Notification
        maintenant = datetime.datetime.utcnow()
        exemples = [
            ("Votre statut WhatsApp a expiré", "Republiez-le pour continuer à recevoir des clics.", "warning", 3),
            ("Preuve validée", "Votre preuve du jour 1 a été validée, vos clics sont crédités.", "success", 50),
            ("Nouvelle campagne disponible", "Une nouvelle campagne est disponible dans votre zone.", "info", 60 * 20),
            ("Retrait effectué", "Votre retrait de 1 500 FCFA a été envoyé.", "success", 60 * 24 * 4),
            ("Bienvenue sur Pubwek", "Votre compte est validé.", "info", 60 * 24 * 30),
        ]
        for u in (p, a):
            for i, (titre, message, categorie, minutes) in enumerate(exemples):
                _db.session.add(Notification(
                    user_id=u.id, title=titre, message=message, category=categorie,
                    link="/", is_read=i >= 2,
                    created_at=maintenant - datetime.timedelta(minutes=minutes)))
        _db.session.commit()
    # L'admin cree au demarrage n'a pas accepte les CGU : la fenetre modale
    # bloquerait chaque page de l'apercu.
    admin = User.query.filter_by(email=os.environ["ADMIN_EMAIL"]).first()
    if admin and not admin.has_accepted_terms:
        admin.has_accepted_terms = True
        _db.session.commit()

    print("Comptes de demo : partageur@example.com / annonceur@example.com  (MotDePasse123!)")


# --- Raccourci d'apercu : connexion automatique (uniquement sur ce serveur local) ---
from flask import redirect, request
from flask_login import login_user

@app.route("/_apercu/<role>")
def _apercu_connexion(role):
    email = {"partageur": "partageur@example.com",
             "annonceur": "annonceur@example.com",
             "admin": os.environ["ADMIN_EMAIL"]}.get(role)
    u = User.query.filter_by(email=email).first()
    if not u:
        return "compte de demo introuvable : " + str(email), 404
    login_user(u, force=True)
    return redirect(request.args.get("next") or "/")

app.run(port=PORT, debug=False, threaded=True)
