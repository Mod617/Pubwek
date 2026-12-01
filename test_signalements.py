# -*- coding: utf-8 -*-
"""Annulation de clics après un signalement, partage d'une campagne et push.

A lancer sur une base JETABLE, hors du dossier du projet (voir les autres
suites) : ENV=development SECRET_KEY=x DATABASE_URL=sqlite:///t.db
ADMIN_EMAIL=... ADMIN_PASSWORD=... python test_signalements.py
"""
import os
import sys
from datetime import datetime, timedelta

import main
from main import app, db
from models import (User, Campaign, CampaignShare, CampaignClick, Notification, PushSubscription,
                    SignalementPartageur, SystemConfig, WalletTransaction)

app.config["WTF_CSRF_ENABLED"] = False
main.limiter.enabled = False
R = {"ok": 0, "ko": 0}
MAINTENANT = datetime.utcnow()
COMPTEUR = [0]


def verifier(nom, condition, detail=""):
    R["ok" if condition else "ko"] += 1
    print(f"  {'OK   ' if condition else 'ECHEC'} {nom} {'' if condition else detail}")


def compte(role, **kw):
    COMPTEUR[0] += 1
    n = COMPTEUR[0]
    champs = dict(email=f"sig{n}@pubwek-test.com", role=role, password_hash="x", pseudo=f"sig{n}", is_confirmed=True,
                  province="Littoral", commune="Cotonou", whatsapp_number=f"+22901{n:08d}")
    champs.update(kw)
    u = User(**champs)
    db.session.add(u)
    db.session.flush()
    return u


def campagne(annonceur, **kw):
    champs = dict(user_id=annonceur.id, promotion_type="produit", promotion_detail="Offre test", description="d",
                  media_type="photo", provinces="Toutes", duration_days=30, target_whatsapp_views=100, views_per_day=10,
                  whatsapp_views=10, total_cost=1000, whatsapp_number="+2290101000001", paid=True, payment_status="paid",
                  validated=True, admin_status="approved", is_active=True, status="active", reward_per_click_locked=0.5)
    champs.update(kw)
    c = Campaign(**champs)
    db.session.add(c)
    db.session.flush()
    return c


def client_admin():
    c = app.test_client()
    c.post("/login", data={"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]})
    return c


def scenario():
    """10 clics payés, dont les 4 premiers déjà versés (0,5 FCFA chacun)."""
    with app.app_context():
        a, p = compte("annonceur"), compte("partageur", wallet_balance=100.0)
        c = campagne(a)
        s = CampaignShare(campaign_id=c.id, sharer_id=p.id, tracking_token=f"jeton-sig-{p.id}")
        db.session.add(s)
        db.session.flush()
        clics = []
        for i in range(10):
            k = CampaignClick(campaign_share_id=s.id, link_type="whatsapp", ip=f"41.0.0.{i}", user_agent="Mozilla/5.0",
                              is_paid=True, day_number=1, clicked_at=MAINTENANT - timedelta(minutes=100 - i),
                              rewarded_at=MAINTENANT if i < 4 else None)
            db.session.add(k)
            clics.append(k)
        sig = SignalementPartageur(campaign_share_id=s.id, annonceur_id=a.id, motif="clics douteux")
        db.session.add(sig)
        db.session.commit()
        return dict(a=a.id, p=p.id, c=c.id, s=s.id, sig=sig.id, clics=[k.id for k in clics])


def etat(x):
    with app.app_context():
        sig = db.session.get(SignalementPartageur, x["sig"])
        payes = {k.id for k in CampaignClick.query.filter_by(campaign_share_id=x["s"], is_paid=True)}
        n = Notification.query.filter_by(user_id=x["p"]).order_by(Notification.id.desc()).first()
        return dict(payes=[x["clics"].index(i) for i in sorted(payes)], statut=sig.statut, nb=sig.clics_annules,
                    repris=sig.montant_repris, solde=db.session.get(User, x["p"]).wallet_balance,
                    vues=db.session.get(Campaign, x["c"]).whatsapp_views, exclu=db.session.get(CampaignShare, x["s"]).exclu,
                    message=n.message if n else "",
                    mouvements=WalletTransaction.query.filter_by(user_id=x["p"]).count())


admin = client_admin()


def annuler(x, **donnees):
    return admin.post(f"/admin/signalements/{x['sig']}/annuler", data=donnees)


print("Annulation d'une partie des clics")
x = scenario()
annuler(x, portee="partie", nombre_clics="4", reprendre_gains="1")
e = etat(x)
verifier("les non versés les plus récents d'abord", e["payes"] == [0, 1, 2, 3, 4, 5], e)
verifier("rien n'est repris si aucun clic annulé n'était versé", e["repris"] == 0 and e["solde"] == 100 and e["mouvements"] == 0, e)
verifier("4 clics rendus à l'objectif", e["vues"] == 6 and e["nb"] == 4 and e["statut"] == "clics_annules", e)
verifier("le message dit 4 de vos 10", "4 de vos 10 clics payés" in e["message"] and "restent comptés" in e["message"], e)
verifier("non exclu si la case est décochée", e["exclu"] is False, e)

x = scenario()
annuler(x, portee="partie", nombre_clics="8", reprendre_gains="1", exclure="1")
e = etat(x)
verifier("au-delà, les versés les plus récents", e["payes"] == [0, 1], e)
verifier("seuls les 2 clics versés annulés sont repris", e["repris"] == 1.0 and e["solde"] == 99.0 and e["mouvements"] == 1, e)
verifier("exclu si la case est cochée", e["exclu"] is True, e)

x = scenario()
annuler(x, portee="partie", nombre_clics="8")
e = etat(x)
verifier("sans reprise des gains, le solde ne bouge pas", e["solde"] == 100 and e["repris"] == 0 and e["payes"] == [0, 1], e)

print("Annulation de tous les clics (comportement d'origine)")
for nom, donnees in (("portée tous", dict(portee="tous", nombre_clics="3")), ("ancien formulaire", {}),
                     ("partie égale au total", dict(portee="partie", nombre_clics="10"))):
    x = scenario()
    annuler(x, reprendre_gains="1", **donnees)
    e = etat(x)
    verifier(f"{nom} : tout est annulé", e["payes"] == [] and e["nb"] == 10 and e["vues"] == 0, e)
    verifier(f"{nom} : 2 FCFA repris", e["repris"] == 2.0 and e["solde"] == 98.0, e)
    verifier(f"{nom} : message d'origine", "vos 10 clic(s)" in e["message"], e)

print("Saisies refusées : rien ne change")
for saisie in ("", "0", "-3", "11", "2.5", "abc", "1e1", "²", "٣", "9" * 30):
    x = scenario()
    avant = etat(x)
    r = annuler(x, portee="partie", nombre_clics=saisie, reprendre_gains="1", exclure="1")
    verifier(f"nombre {saisie!r}", r.status_code == 302 and etat(x) == avant, etat(x))

print("Un signalement ne se traite qu'une fois")
x = scenario()
annuler(x, portee="partie", nombre_clics="2")
avant = etat(x)
annuler(x, portee="partie", nombre_clics="2")
verifier("second envoi sans effet", etat(x) == avant, etat(x))

print("Un appareil dont le clic est annulé ne redevient pas payable")
with app.app_context():
    s, c, cfg = db.session.get(CampaignShare, x["s"]), db.session.get(Campaign, x["c"]), SystemConfig.get_config()
    cfg.min_seconds_between_paid_clicks = cfg.max_paid_clicks_per_share_per_day = cfg.max_paid_clicks_per_ip_per_day = 0
    cfg.part_max_objectif_par_partageur = 0
    c.views_today, c.daily_quota_paused = 0, False
    annule = main.evaluer_clic(s, c, "41.0.0.9", "Mozilla/5.0", cfg)
    paye = main.evaluer_clic(s, c, "41.0.0.0", "Mozilla/5.0", cfg)
    neuf = main.evaluer_clic(s, c, "41.9.9.9", "Mozilla/5.0", cfg)
    autre = main.evaluer_clic(s, c, "41.0.0.9", "Autre navigateur/5.0", cfg)
    db.session.rollback()
verifier("appareil annulé refusé", annule == (False, main.MOTIF_DOUBLON_IP), annule)
verifier("appareil déjà payé refusé", paye == (False, main.MOTIF_DOUBLON_IP), paye)
verifier("nouvel appareil payé", neuf == (True, None), neuf)
verifier("autre appareil de la même connexion payé", autre == (True, None), autre)

print("Pages")
x = scenario()
page = admin.get("/admin/signalements").get_data(as_text=True)
verifier("le choix d'une partie est proposé", 'name="portee" value="partie"' in page and 'name="nombre_clics"' in page)
verifier("accès refusé sans connexion", app.test_client().post(f"/admin/signalements/{x['sig']}/annuler",
                                                             data={"portee": "tous"}).status_code in (302, 401, 403))
verifier("et rien n'a changé", etat(x)["statut"] == "en_attente")

print("Partage d'une campagne : comptes désactivés, délai à 0, second essai")
with app.app_context():
    SystemConfig.get_config().delai_campagnes_partageur_en_retrait = 0
    a = compte("annonceur")
    actif, desactive = compte("partageur"), compte("partageur", is_disabled=True)
    retrait = db.session.get(User, x["p"])
    sig = db.session.get(SignalementPartageur, x["sig"])
    sig.statut, sig.traite_le = "clics_annules", MAINTENANT
    c1, c2 = campagne(a, shared_to_partageurs=False), campagne(a, shared_to_partageurs=False)
    db.session.commit()
    ids = dict(actif=actif.id, desactive=desactive.id, retrait=retrait.id, c1=c1.id, c2=c2.id)


def recues(uid):
    with app.app_context():
        return Notification.query.filter_by(user_id=uid, title="Nouvelle campagne disponible !").count()


admin.post(f"/admin/partager_campagne/{ids['c1']}")
verifier("un partageur actif est prévenu", recues(ids["actif"]) == 1)
verifier("un compte désactivé ne l'est pas", recues(ids["desactive"]) == 0)
verifier("délai à 0 : le mal noté est prévenu", recues(ids["retrait"]) == 1)
admin.post(f"/admin/partager_campagne/{ids['c1']}")
verifier("un second essai ne double rien", recues(ids["actif"]) == 1)
with app.app_context():
    SystemConfig.get_config().delai_campagnes_partageur_en_retrait = 24
    db.session.commit()
admin.post(f"/admin/partager_campagne/{ids['c2']}")
verifier("délai à 24 h : le mal noté n'est pas prévenu", recues(ids["retrait"]) == 1 and recues(ids["actif"]) == 2)

print("Push")
appels = []
main.VAPID_PUBLIC_KEY = main.VAPID_PRIVATE_KEY = main.VAPID_CLAIM_EMAIL = "x"
main.webpush = lambda **k: appels.append(k)
with app.app_context():
    db.session.add(PushSubscription(user_id=ids["actif"], endpoint="https://push.invalid/sig", p256dh="x", auth="y"))
    db.session.commit()
    main.envoyer_push(db.session.get(User, ids["actif"]), "t", "m")
verifier("délai maximal de réponse transmis", appels and appels[0].get("timeout") == 10, appels)
verifier("message gardé 12 h pour un téléphone hors ligne", appels and appels[0].get("ttl") == 43200, appels)

print("=" * 60)
print(f"RESULTAT SIGNALEMENTS : {R['ok']} reussis, {R['ko']} echoues")
sys.stdout.flush()
os._exit(1 if R["ko"] else 0)
