# -*- coding: utf-8 -*-
"""Classement du mois (instance LOCALE, base SQLite jetable).

Vie privée, justesse du comptage, éligibilité, publication des résultats et
droits d'accès. À lancer comme les autres suites, après `rm -f instance/t.db`.
"""
import os
import sys
from datetime import datetime, timedelta

os.environ.setdefault("DOCUMENT_SIGNING_SECRET", "secret_de_test_des_documents_pubwek")

import main
import classement as clt
from main import app, db
from models import (User, Campaign, CampaignShare, CampaignClick, SignalementPartageur, SystemConfig,
                    SaisonClassement, ExclusionClassement, ResultatClassement, Notification, ZonePartageur,
                    DocumentCertification, WalletTransaction, masquer_pseudo)

app.config["WTF_CSRF_ENABLED"] = False
app.config["RATELIMIT_ENABLED"] = False
main.limiter.enabled = False

R = {"ok": 0, "ko": 0}


def verifier(nom, condition, detail=""):
    if condition:
        R["ok"] += 1
        print(f"  OK     {nom}")
    else:
        R["ko"] += 1
        print(f"  ECHEC  {nom} {detail}")


MDP = "MotDePasse123!"
HACHE = main.bcrypt.generate_password_hash(MDP).decode()
compteur = [0]


def creer(role, email, **kw):
    compteur[0] += 1
    nom = kw.get("nom_classement")
    u = User(email=email, role=role, password_hash=HACHE, is_confirmed=kw.pop("is_confirmed", True),
             has_accepted_terms=True, province="Littoral", commune=kw.pop("commune", "Cotonou"),
             whatsapp_number=f"+22901{compteur[0]:08d}", created_at=kw.pop("created_at", datetime(2025, 1, 1)),
             nom_classement_cle=clt.cle_nom(nom) if nom else None, **kw)
    db.session.add(u)
    db.session.flush()
    return u


def campagne(annonceur, cree):
    c = Campaign(user_id=annonceur.id, promotion_type="produit", promotion_detail="Offre", description="x",
                 display_option="A", media_type="photo", provinces="Littoral", communes="Cotonou", duration_days=30,
                 target_whatsapp_views=9999, views_per_day=300, total_cost=9999, paid=True, validated=True,
                 is_active=True, status="active", shared_to_partageurs=True, created_at=cree)
    db.session.add(c)
    db.session.flush()
    return c


def partage(camp, user, **kw):
    s = CampaignShare(campaign_id=camp.id, sharer_id=user.id, **kw)
    db.session.add(s)
    db.session.flush()
    return s


def cliquer(share, instants, paye=True):
    for t in instants:
        db.session.add(CampaignClick(campaign_share_id=share.id, link_type="whatsapp", is_paid=paye, ip="10.0.0.1",
                                     clicked_at=t, day_number=1))


def connecte(email):
    c = app.test_client()
    c.post("/login", data={"email": email, "password": MDP}, follow_redirects=True)
    return c


courant = clt.mois_courant()
prec = clt.mois_precedent(*courant)
D, F = clt.bornes_du_mois(*prec)
cle = clt.cle_mois(*prec)


def jours(n, par_jour=1):
    return [D + timedelta(days=j, hours=12, minutes=k) for j in range(n) for k in range(par_jour)]


print("=" * 60)
print("Classement du mois")
print("=" * 60)

with app.app_context():
    cfg = SystemConfig.get_config()
    cfg.classement_jours_actifs_min, cfg.classement_participants_min, cfg.classement_lots_departement_max = 3, 2, 5
    A1 = creer("annonceur", "a1@t.com", company_name="Rose &amp; Fils", commerce_visible=True, commune=None)
    A2 = creer("annonceur", "a2@t.com", company_name="Discret SARL", commune=None)
    A3 = creer("annonceur", "a3@t.com", company_name="Tout Neuf", commerce_visible=True, commune=None)
    c1, c2 = campagne(A1, D - timedelta(days=90)), campagne(A2, D - timedelta(days=90))
    c3 = campagne(A3, D + timedelta(days=1))

    def joueur(email, nom, n, par_jour=1, visible=True, camp=c1, **kw):
        u = creer("partageur", email, pseudo=email.split("@")[0] + "123", nom_classement=nom,
                  classement_visible=visible, **kw)
        s = partage(camp, u)
        cliquer(s, jours(n, par_jour))
        return u, s

    un, s_un = joueur("jean.dupont@t.com", "Awa Calavi", 10, 5)
    deux, _ = joueur("p2@t.com", "Koffi B", 10, 4, camp=c2)
    trois, _ = joueur("p3@t.com", "Marie", 10, 3, commune="Parakou")
    # Zone principale Cotonou, deux zones ajoutées ailleurs : classé dans le Littoral seulement
    quatre, _ = joueur("p13@t.com", "Quatre", 10, 2)
    for prov, com in (("Borgou", "Parakou"), ("Zou", "Bohicon")):
        db.session.add(ZonePartageur(user_id=quatre.id, province=prov, commune=com))
    # Seule dans le Zou : place officielle, mais pas de lot sous le minimum
    seule, _ = joueur("p14@t.com", "Seule du Zou", 8, 1, commune="Bohicon")
    nouveau, _ = joueur("p4@t.com", "Le Nouveau", 5, 2, created_at=F - timedelta(days=10), camp=c3)
    peu, _ = joueur("p5@t.com", "Eclair", 1, 200)
    cache, _ = joueur("p6@t.com", "Invisible", 10, 9, visible=False)
    sans_nom, _ = joueur("p7@t.com", None, 10, 9)
    attente, _ = joueur("p8@t.com", "Pas valide", 10, 9, is_confirmed=False)
    desactive, _ = joueur("p9@t.com", "Desactive", 10, 9, is_disabled=True)
    triche, s_triche = joueur("p10@t.com", "Tricheur", 10, 9)
    db.session.add(SignalementPartageur(campaign_share_id=s_triche.id, annonceur_id=A1.id, motif="x",
                                        statut="clics_annules", traite_le=F + timedelta(hours=1)))
    exclu, s_exclu = joueur("p11@t.com", "Partage exclu", 10, 9)
    s_exclu.exclu = True
    malnote, s_m1 = joueur("p12@t.com", "Mal Note", 10, 6)
    s_m2 = partage(c2, malnote)
    for s in (s_m1, s_m2):
        s.note_annonceur, s.note_annonceur_le = "aucun_contact", D + timedelta(days=3)
    # Clics refusés et hors du mois : aucun effet
    s_bord = partage(c2, trois)
    cliquer(s_bord, jours(20, 5), paye=False)
    cliquer(s_bord, [D - timedelta(seconds=1), F, F + timedelta(days=1)])
    SA = creer("sous_admin", "sa@t.com", admin_permissions="valider_campagnes", is_active_admin=True)
    SAC = creer("sous_admin", "sac@t.com", admin_permissions="gerer_classement", is_active_admin=True)
    AD = creer("admin", "ad@t.com")
    db.session.add(SaisonClassement(mois=cle, recompense_premier="Lot A", recompense_podium="Lot B",
                                    recompense_departement="Lot C", recompense_revelation="Lot D",
                                    recompense_commerces="Lot E"))
    db.session.commit()
    ids = {n: u.id for n, u in dict(un=un, deux=deux, trois=trois, nouveau=nouveau, quatre=quatre, peu=peu, triche=triche,
                                    malnote=malnote, a1=A1, a2=A2, c3=c3).items()}

print("\n[1] Comptage")
with app.app_context():
    lignes = clt.lignes_du_mois(*prec, frais=True)
    noms = [l["nom"] for l in lignes]
    verifier("ordre par clics valides", noms == ["Eclair", "Mal Note", "Awa Calavi", "Koffi B", "Marie", "Quatre", "Le Nouveau", "Seule du Zou"], noms)
    par_nom = {l["nom"]: l for l in lignes}
    verifier("clics refuses et hors du mois ignores", par_nom["Marie"]["clics"] == 30, par_nom["Marie"]["clics"])
    verifier("jours actifs comptes", par_nom["Awa Calavi"]["jours"] == 10)
    verifier("pas assez de jours : non eligible", par_nom["Eclair"]["eligible"] is False)
    verifier("mal note par deux commerces : non eligible", par_nom["Mal Note"]["eligible"] is False)
    verifier("clics annules apres signalement, traite pendant la verification : sorti", "Tricheur" not in noms)
    verifier("partage exclu : clics ignores", "Partage exclu" not in noms)
    verifier("revelation : inscrits recents seulement",
             [l["nom"] for l in clt.lignes_du_mois(*prec, revelation=True, frais=True)] == ["Le Nouveau"])
    verifier("departement de la zone principale seulement, malgre des zones ajoutees",
             [(l["rang"], l["nom"]) for l in clt.lignes_du_mois(*prec, departement="Borgou")] == [(1, "Marie")]
             and [l["nom"] for l in clt.lignes_du_mois(*prec, departement="Zou")] == ["Seule du Zou"])
    verifier("departement deduit de la commune, sinon de la province",
             [clt.departement_de(*x) for x in (("Cotonou", "Zou"), (None, "Zou"), (None, "Non spécifiée"), (None, "Toutes"))]
             == ["Littoral", "Zou", "", ""])
    verifier("les 77 communes ont un departement, les 12 departements un nom",
             len(clt.DEPARTEMENT_DE) == 77 and set(clt.DANS) == set(clt.DEPARTEMENTS_COMMUNES))

    def faux(dep, n, clics=10, ok=True):
        return [{"departement": dep, "clics": clics, "eligible": ok}] * n
    etats, ouverts = clt.etat_lots_departement(faux("Zou", 2) + faux("Mono", 1) + faux("Donga", 9, ok=False))
    verifier("lot ouvert au minimum, ferme en dessous", ouverts == ["Zou"] and etats["Mono"]["manque"] == 1)
    verifier("participants sans les conditions : ne debloquent rien", etats["Donga"]["nombre"] == 0)
    cfg = SystemConfig.get_config()
    cfg.classement_lots_departement_max = 2
    etats, ouverts = clt.etat_lots_departement(
        faux("Donga", 3) + faux("Mono", 4) + faux("Zou", 3, clics=50) + faux("Borgou", 2))
    verifier("plafond : les plus nombreux, puis les plus actifs", ouverts == ["Mono", "Zou"] and etats["Donga"]["plafonne"])
    cfg.classement_lots_departement_max = 0
    verifier("plafond a zero : aucun lot de departement", clt.etat_lots_departement(faux("Zou", 9))[1] == [])
    cfg.classement_lots_departement_max = 5
    verifier("budget maximum annonce", clt.maximum_de_lots(clt.saison(*prec)) == 1 + 2 + 1 + 5 + 3)
    verifier("plafond jamais au-dessus de 12 departements",
             [setattr(cfg, "classement_lots_departement_max", 99), clt.maximum_de_lots(clt.saison(*prec))][1] == 1 + 2 + 1 + 12 + 3)
    db.session.rollback()
    # 0 h 30 et 23 h 30 le 1er au Bénin : un seul jour actif, mais deux dates UTC
    s = partage(db.session.get(Campaign, ids["c3"]), db.session.get(User, ids["deux"]))
    cliquer(s, [D + timedelta(minutes=30), D + timedelta(hours=23, minutes=30)])
    db.session.flush()
    j = db.session.query(clt._jour_benin()).select_from(CampaignClick).filter_by(campaign_share_id=s.id).distinct().count()
    verifier("jour actif suivant le calendrier du Benin", j == 1, j)
    premier = db.session.query(db.func.min(clt._jour_benin())).select_from(CampaignClick).filter_by(campaign_share_id=s.id).scalar()
    verifier("le premier jour du mois n'est pas rattache au mois d'avant", str(premier) == f"{cle}-01", premier)
    db.session.rollback()

print("\n[2] Vie privee")
anonyme = app.test_client()
page = anonyme.get(f"/classement?mois={cle}").get_data(as_text=True)
verifier("page publique accessible", "Awa Calavi" in page)
for secret in ("jean.dupont", "dupont123", "@t.com", "+22901", "Invisible", "Pas valide", "Desactive"):
    verifier(f"rien de prive dans la page : {secret}", secret not in page)
frag = anonyme.get(f"/classement?mois={cle}&fragment=1").get_data(as_text=True)
verifier("le fragment ne contient que le bloc", "<html" not in frag and "classement-direct" in frag)
verifier("commerce non volontaire absent", "Discret SARL" not in page)
verifier("nom de commerce affiche sans double echappement", "Rose &amp; Fils" in page and "&amp;amp;" not in page)
verifier("parametres farfelus sans erreur",
         all(anonyme.get("/classement" + q).status_code == 200 for q in
             ("?mois=2099-01", "?mois=a-b", "?mois=2026-13", "?vue=x", "?vue=departement&departement=%3Cb%3E", "?vue=commune", "?vue=revelation")))
dossier = app.config["UPLOAD_FOLDER"]
import os
os.makedirs(dossier, exist_ok=True)
for nom in ("test_logo_a1.png", "test_logo_a2.png"):
    with open(os.path.join(dossier, nom), "wb") as f:
        f.write(b"png")
with app.app_context():
    db.session.get(User, ids["a1"]).logo = "test_logo_a1.png"
    db.session.get(User, ids["a2"]).logo = "test_logo_a2.png"
    db.session.get(User, ids["un"]).logo = "test_logo_a1.png"
    db.session.commit()
verifier("logo d'un commerce a l'honneur lisible", anonyme.get(f"/classement/logo/{ids['a1']}").status_code == 200)
verifier("logo d'un commerce non volontaire refuse", anonyme.get(f"/classement/logo/{ids['a2']}").status_code == 404)
verifier("fichier d'un partageur refuse", anonyme.get(f"/classement/logo/{ids['un']}").status_code == 404)
with app.app_context():
    db.session.get(User, ids["a1"]).logo = "../main.py"
    db.session.commit()
with app.app_context():
    sans_clic = creer("annonceur", "a4@t.com", company_name="Sans clic", commerce_visible=True, logo="test_logo_a2.png")
    db.session.commit()
    sans_clic_id = sans_clic.id
verifier("logo refuse a un volontaire qui n'est pas a l'honneur", anonyme.get(f"/classement/logo/{sans_clic_id}").status_code == 404)
verifier("pas d'evasion du dossier", anonyme.get(f"/classement/logo/{ids['a1']}").status_code == 404)
with app.app_context():
    u = db.session.get(User, ids["a1"])
    u.logo, u.commerce_visible = "test_logo_a1.png", False
    db.session.commit()
verifier("logo masque des que le commerce se retire", anonyme.get(f"/classement/logo/{ids['a1']}").status_code == 404)
with app.app_context():
    for n in ("a1", "a2", "un"):
        db.session.get(User, ids[n]).logo = None
    db.session.get(User, ids["a1"]).commerce_visible = True
    db.session.commit()
for nom in ("test_logo_a1.png", "test_logo_a2.png"):
    os.remove(os.path.join(dossier, nom))

p2 = connecte("p2@t.com")
verifier("participation refusee sans connexion",
         anonyme.post("/classement/participation", data={"participer": "1"}).status_code in (302, 401))
p2.post("/classement/participation", data={"participer": "0"})
verifier("retrait immediat, meme avec le cache", "Koffi B" not in anonyme.get(f"/classement?mois={cle}").get_data(as_text=True))


def nom_de(uid):
    with app.app_context():
        u = db.session.get(User, uid)
        return u.nom_classement, u.classement_visible


for mauvais, pourquoi in (("ab", "trop court"), ("x" * 21, "trop long"), ("0197001234 a", "telephone"),
                          ("a@b.com", "adresse e-mail"), ("<b>moi</b>", "balise"), ("Pubwek officiel", "reserve"),
                          ("awa.calavi", "deja pris a la ponctuation pres"), ("ÀWA CALAVI", "deja pris aux accents pres")):
    p2.post("/classement/participation", data={"participer": "1", "nom_classement": mauvais})
    verifier(f"nom refuse : {pourquoi}", nom_de(ids["deux"]) == ("Koffi B", False), nom_de(ids["deux"]))
p2.post("/classement/participation", data={"participer": "1", "nom_classement": "  Koffi   Bis "})
verifier("nom accepte et nettoye", nom_de(ids["deux"]) == ("Koffi Bis", True), nom_de(ids["deux"]))
verifier("nouveau nom visible tout de suite", "Koffi Bis" in anonyme.get(f"/classement?mois={cle}").get_data(as_text=True))
a2 = connecte("a2@t.com")
verifier("un annonceur ne peut pas entrer chez les partageurs",
         a2.post("/classement/participation", data={"participer": "1", "nom_classement": "Intrus"}).status_code == 403)
verifier("un partageur ne peut pas entrer chez les commerces",
         p2.post("/classement/commerce", data={"participer": "1"}).status_code == 403)
a2.post("/classement/commerce", data={"participer": "1"})
with app.app_context():
    u = db.session.get(User, ids["a2"])
    verifier("participation du commerce, sans exposer un profil partageur", u.commerce_visible and not u.classement_visible)
a2.post("/classement/commerce", data={"participer": "0"})
tdb = p2.get("/dashboard/partageur").get_data(as_text=True)
encart = tdb[tdb.index('id="classement-du-mois"'):tdb.index("Double récompense")]
verifier("encart et image de rang sans le pseudo tire de l'e-mail", "p2123" not in encart and "@t.com" not in encart)
verifier("tableau de bord partageur", "Koffi Bis" in p2.get("/dashboard/partageur").get_data(as_text=True))
verifier("tableau de bord annonceur", "Commerces" in a2.get("/dashboard/annonceur").get_data(as_text=True))

print("\n[3] Droits d'administration")
sa, sac, ad = connecte("sa@t.com"), connecte("sac@t.com"), connecte("ad@t.com")
for nom, client in (("partageur", p2), ("annonceur", a2), ("sous-admin sans la permission", sa)):
    codes = [client.get("/admin/classement").status_code] + [
        client.post("/admin/classement/" + r, data={"mois": cle, "user_id": ids["un"], "motif": "x", "jours_min": 1, "participants_min": 1, "lots_max": 1}).status_code
        for r in ("recompenses", "reglages", "ecarter", "reintegrer/1", "publier", "depublier", "remise/1")]
    verifier(f"tout est refuse : {nom}", all(c in (403, 404, 302) for c in codes) and codes[0] != 200
             and 403 in codes, codes)
with app.app_context():
    verifier("rien n'a bouge", not clt.est_publie(*prec) and ExclusionClassement.query.count() == 0
             and clt.jours_minimum() == 3 and clt.saison(*prec).recompense_premier == "Lot A")
verifier("sous-admin autorise", sac.get(f"/admin/classement?mois={cle}").status_code == 200)
verifier("depublier reserve au super-admin", sac.post("/admin/classement/depublier", data={"mois": cle}).status_code == 403)

print("\n[4] Preparation du mois")
with app.app_context():
    SystemConfig.get_config().classement_jours_actifs_min = 0
    s = CampaignShare.query.filter_by(sharer_id=ids["deux"]).first()
    cliquer(s, [clt.bornes_du_mois(*courant)[0]])
    db.session.commit()
    verifier("le mois en cours a bien des places a publier", len(clt.preparer_resultats(*courant)) > 0)
sac.post("/admin/classement/publier", data={"mois": clt.cle_mois(*courant)})
with app.app_context():
    verifier("mois en cours impossible a publier", not clt.est_publie(*courant))
    CampaignClick.query.filter_by(clicked_at=clt.bornes_du_mois(*courant)[0]).filter(
        CampaignClick.campaign_share_id == CampaignShare.query.filter_by(sharer_id=ids["deux"]).first().id).delete()
    SystemConfig.get_config().classement_jours_actifs_min = 3
    db.session.commit()
    clt.vider_cache()
sac.post("/admin/classement/recompenses", data={"mois": clt.cle_mois(*clt.mois_suivant(*courant)), "recompense_premier": "Futur"})
with app.app_context():
    verifier("recompenses du mois prochain preparees", clt.saison(*clt.mois_suivant(*courant)).recompense_premier == "Futur")
for j, p, l in (("-1", "5", "5"), ("29", "5", "5"), ("abc", "5", "5"), ("4", "0", "5"), ("4", "5", "13"), ("4", "5", "-1"), ("4", "", "5")):
    sac.post("/admin/classement/reglages", data={"mois": cle, "jours_min": j, "participants_min": p, "lots_max": l})
with app.app_context():
    cfg = SystemConfig.get_config()
    verifier("reglages hors limites refuses en bloc", (cfg.classement_jours_actifs_min, cfg.classement_participants_min,
                                                      cfg.classement_lots_departement_max) == (3, 2, 5))
sac.post("/admin/classement/reglages", data={"mois": cle, "jours_min": 3, "participants_min": 3, "lots_max": 4})
with app.app_context():
    cfg = SystemConfig.get_config()
    verifier("reglages valides enregistres", (cfg.classement_participants_min, cfg.classement_lots_departement_max) == (3, 4))
    cfg.classement_participants_min = 2
    db.session.commit()
verifier("lot debloque annonce", "Lot débloqué" in anonyme.get(f"/classement?mois={cle}&vue=departement&departement=Littoral").get_data(as_text=True))
verifier("participants manquants annonces", "Encore 1 participant" in anonyme.get(
    f"/classement?mois={cle}&vue=departement&departement=Borgou").get_data(as_text=True))
sac.post("/admin/classement/ecarter", data={"mois": cle, "user_id": ids["un"], "motif": "  "})
with app.app_context():
    verifier("ecarter exige un motif", ExclusionClassement.query.count() == 0)
sac.post("/admin/classement/ecarter", data={"mois": cle, "user_id": ids["un"], "motif": "Clics suspects"})
sac.post("/admin/classement/ecarter", data={"mois": cle, "user_id": ids["un"], "motif": "Deux fois"})
verifier("ecarte : disparu de la page", "Awa Calavi" not in anonyme.get(f"/classement?mois={cle}").get_data(as_text=True))
with app.app_context():
    e = ExclusionClassement.query.one()
    verifier("une seule mise a l'ecart, motif conserve", e.motif == "Clics suspects")
    verifier("la personne est prevenue une fois, avec le motif", Notification.query.filter(
        Notification.user_id == ids["un"], Notification.message.like("%Clics suspects%")).count() == 1)
    verifier("ecarte de ce mois seulement", ids["un"] not in clt._ecartes(*courant))
    verifier("le tableau de bord le signale", clt.position_partageur(db.session.get(User, ids["un"]), *prec)["motif"] == "Clics suspects")
    eid = e.id
sac.post(f"/admin/classement/reintegrer/{eid}")
verifier("reintegration", "Awa Calavi" in anonyme.get(f"/classement?mois={cle}").get_data(as_text=True))

print("\n[5] Publication")
sac.post("/admin/classement/publier", data={"mois": cle})
sac.post("/admin/classement/publier", data={"mois": cle})


def places(categorie, departement=""):
    with app.app_context():
        return [(r.rang, r.nom, r.recompense) for r in ResultatClassement.query.filter_by(
            mois=cle, categorie=categorie, departement=departement).order_by(ResultatClassement.rang)]


with app.app_context():
    verifier("mois publie", clt.est_publie(*prec) and clt.etat_saison(*prec) == "officiel")
verifier("podium officiel limite aux eligibles", places("benin") == [
    (1, "Awa Calavi", "Lot A"), (2, "Koffi Bis", "Lot B"), (3, "Marie", "Lot B"), (4, "Quatre", None), (5, "Le Nouveau", None), (6, "Seule du Zou", None)], places("benin"))
verifier("lot du departement : passe au premier qui n'a rien gagne, les places ne bougent pas", places("departement", "Littoral") == [
    (1, "Awa Calavi", None), (2, "Koffi Bis", None), (3, "Quatre", "Lot C"), (4, "Le Nouveau", None)], places("departement", "Littoral"))
verifier("departement sous le minimum : place officielle, pas de lot", places("departement", "Borgou") == [(1, "Marie", None)]
         and places("departement", "Zou") == [(1, "Seule du Zou", None)])
with app.app_context():
    gagnants = [r.user_id for r in ResultatClassement.query.filter(ResultatClassement.mois == cle, ResultatClassement.recompense.isnot(None))]
    verifier("un seul lot par personne", len(gagnants) == len(set(gagnants)) == 7, gagnants)
verifier("revelation", places("revelation") == [(1, "Le Nouveau", "Lot D")])
verifier("commerces : volontaires seulement, une distinction chacun",
         [(n, r) for _, n, r in places("commerce")] == [("Rose & Fils", "Lot E"), ("Tout Neuf", "Lot E")], places("commerce"))
with app.app_context():
    def notifs(uid):
        return Notification.query.filter(Notification.user_id == uid, Notification.title.like("%bravo%")).all()
    verifier("double publication sans doublon", ResultatClassement.query.filter_by(mois=cle, categorie="benin").count() == 6
             and len(notifs(ids["un"])) == 1)
    verifier("le premier du Benin n'a que son lot", "Lot A" in notifs(ids["un"])[0].message
             and "Lot C" not in notifs(ids["un"])[0].message)
    verifier("gagnant du lot de departement prevenu", "3e place dans le Littoral : Lot C" in notifs(ids["quatre"])[0].message,
             notifs(ids["quatre"])[0].message)
    verifier("non eligible non prevenu", not notifs(ids["peu"]) and not notifs(ids["malnote"]))
    un_ = db.session.get(User, ids["un"])
    solde = un_.wallet_balance
    s = CampaignShare.query.filter_by(sharer_id=ids["un"]).first()
    CampaignClick.query.filter_by(campaign_share_id=s.id).update({"is_paid": False})
    db.session.commit()
    clt.vider_cache()
verifier("resultat fige : des clics annules apres coup n'y changent rien",
         "Awa Calavi" in anonyme.get(f"/classement?mois={cle}").get_data(as_text=True))
sac.post("/admin/classement/recompenses", data={"mois": cle, "recompense_premier": "Change"})
sac.post("/admin/classement/ecarter", data={"mois": cle, "user_id": ids["deux"], "motif": "trop tard"})
with app.app_context():
    verifier("recompenses et mises a l'ecart verrouillees", clt.saison(*prec).recompense_premier == "Lot A"
             and ExclusionClassement.query.count() == 0)
connecte("jean.dupont@t.com").post("/classement/participation", data={"participer": "0"})
for vue in ("", "&vue=departement&departement=Littoral", "&vue=revelation"):
    r = anonyme.get(f"/classement?mois={cle}{vue}")
    verifier(f"gagnant retire : masque, page intacte {vue}", r.status_code == 200 and "Awa Calavi" not in r.get_data(as_text=True))
with app.app_context():
    verifier("les autres gardent leur rang", [(l["rang"], l["nom"]) for l in clt.classement_partageurs(*prec)["lignes"]][0] == (2, "Koffi Bis"))
    rid = ResultatClassement.query.filter_by(mois=cle, categorie="benin", rang=1).one().id
    sans_lot = ResultatClassement.query.filter_by(mois=cle, categorie="benin", rang=4).one().id
with open(os.path.join(dossier, "test_logo_a1.png"), "wb") as f:
    f.write(b"png")
with app.app_context():
    u = db.session.get(User, ids["a1"])
    u.logo, u.commerce_visible = "test_logo_a1.png", False
    db.session.commit()
verifier("logo masque apres retrait, meme avec un resultat publie", anonyme.get(f"/classement/logo/{ids['a1']}").status_code == 404)
os.remove(os.path.join(dossier, "test_logo_a1.png"))
admin_page = sac.get(f"/admin/classement?mois={cle}").get_data(as_text=True)
verifier("l'admin garde la trace du gagnant retire", "Awa Calavi" in admin_page and "Lot A" in admin_page)
verifier("rien a remettre sur une place sans lot", sac.post(f"/admin/classement/remise/{sans_lot}").status_code == 404)
sac.post(f"/admin/classement/remise/{rid}")
with app.app_context():
    r = db.session.get(ResultatClassement, rid)
    verifier("remise notee, sans mouvement d'argent", r.remise_le and db.session.get(User, ids["un"]).wallet_balance == solde)
ad.post("/admin/classement/depublier", data={"mois": cle})
with app.app_context():
    verifier("depublier impossible apres une remise", clt.est_publie(*prec))
sac.post(f"/admin/classement/remise/{rid}")
ad.post("/admin/classement/depublier", data={"mois": cle})
with app.app_context():
    verifier("depublier possible sans remise", not clt.est_publie(*prec) and ResultatClassement.query.count() == 0)

print("\n[6] Accueil et mois en cours")
verifier("accueil sans bloc tant qu'il n'y a pas trois participants",
         "Le podium" not in app.test_client().get("/").get_data(as_text=True))
with app.app_context():
    maintenant = datetime.utcnow()
    for uid in (ids["deux"], ids["trois"], ids["nouveau"]):
        s = CampaignShare.query.filter_by(sharer_id=uid).first()
        cliquer(s, [max(clt.bornes_du_mois(*courant)[0], maintenant - timedelta(minutes=1))] * 3)
    db.session.commit()
    clt.vider_cache()
accueil = app.test_client().get("/").get_data(as_text=True)
verifier("accueil : podium affiche, sans donnee privee", "Le podium" in accueil and "Koffi Bis" in accueil and "@t.com" not in accueil)
verifier("de mois : elision", clt.de_mois(2026, 10) == "d'octobre" and clt.de_mois(2026, 8) == "d'août"
         and clt.de_mois(2026, 11) == "de novembre")
verifier("passage d'annee", clt.mois_suivant(2026, 12) == (2027, 1) and clt.mois_precedent(2027, 1) == (2026, 12))
deb, fin = clt.bornes_du_mois(2026, 12)
verifier("bornes en heure du Benin", deb == datetime(2026, 11, 30, 23) and fin == datetime(2026, 12, 31, 23))

print("\n[7] Le meme compte annonceur et partageur : un seul lot")
with app.app_context():
    db.session.get(User, ids["a1"]).commerce_visible = True
    s1 = CampaignShare.query.filter_by(sharer_id=ids["un"]).first()
    CampaignClick.query.filter(CampaignClick.campaign_share_id == s1.id, CampaignClick.clicked_at < F).update({"is_paid": True})
    un_ = db.session.get(User, ids["un"])
    un_.classement_visible, un_.commerce_visible, un_.company_name, un_.profils = True, True, "Commerce d'Awa", "annonceur,partageur"
    c4 = campagne(un_, D - timedelta(days=60))
    s4 = partage(c4, db.session.get(User, ids["malnote"]))
    cliquer(s4, jours(10, 200))
    db.session.commit()
    clt.vider_cache()
    prep = clt.preparer_resultats(*prec)
    lots = [(p["categorie"], p["recompense"]) for p in prep if p["user_id"] == ids["un"] and p["recompense"]]
    distinction = [p for p in prep if p["user_id"] == ids["un"] and p["categorie"] == "commerce"]
    verifier("distinction conservee, sans second lot", lots == [("benin", "Lot A")] and len(distinction) == 1, (lots, distinction))
    s_ = clt.saison(*prec)
    s_.recompense_premier = None
    prep = clt.preparer_resultats(*prec)
    lots = [(p["categorie"], p["recompense"]) for p in prep if p["user_id"] == ids["un"] and p["recompense"]]
    verifier("pas de lot national : il peut gagner celui de son departement", lots == [("departement", "Lot C")], lots)
    db.session.rollback()

print("\n[8] Le pseudo tire de l'e-mail ne sort plus")
with app.app_context():
    un_ = db.session.get(User, ids["un"])
    code, pseudo = un_.code_public, un_.pseudo
    share = CampaignShare.query.filter_by(sharer_id=ids["un"]).first()
    jeton, campagne_id = share.tracking_token, share.campaign_id
    db.session.get(Campaign, campagne_id).whatsapp_number = "+2290157290905"
    db.session.commit()
    codes = [u.code_public for u in User.query.all()]
    verifier("chaque compte a un code, tous differents", None not in codes and len(set(codes)) == len(codes))
    verifier("le code ne contient ni le pseudo ni l'identifiant de l'e-mail", code.startswith("PW-") and len(code) == 9
             and "jean" not in code.lower())
r = app.test_client().get(f"/t/{jeton}/whatsapp")
import urllib.parse
message = urllib.parse.unquote(r.headers.get("Location", ""))
verifier("message WhatsApp : code, pas de pseudo", r.status_code == 302 and f"Partageur : {code}" in message and "dupont" not in message, message)
a1 = connecte("a1@t.com")
page = a1.get(f"/annonceur/campagne/{campagne_id}/partageurs")
if page.status_code == 404:
    with app.test_request_context():
        page = a1.get(main.url_for("campagne_partageurs", campaign_id=campagne_id))
page = page.get_data(as_text=True)
verifier("page de l'annonceur : code, pas de pseudo", code in page and "dupont" not in page and "@t.com" not in page.replace("a1@t.com", ""))
verifier("partage recent : aucun indice de pseudo", "avant :" not in page)
with app.app_context():
    share = CampaignShare.query.filter_by(sharer_id=ids["un"]).first()
    share.created_at = datetime(2026, 1, 1)
    db.session.get(User, ids["un"]).code_public_le = datetime(2026, 6, 1)
    db.session.commit()
    with app.test_request_context():
        url_page = main.url_for("campagne_partageurs", campaign_id=campagne_id)
page = a1.get(url_page).get_data(as_text=True)
verifier("partage ancien : indice masque seulement", "avant : je…123" in page and "dupont" not in page)
with app.app_context():
    sid = CampaignShare.query.filter_by(sharer_id=ids["un"]).first().id
    with app.test_request_context():
        url_note = main.url_for("noter_partageur", share_id=sid)
suite = a1.post(url_note, data={"note": "bons_contacts"}, follow_redirects=True).get_data(as_text=True)
verifier("message apres notation : code", f"votre avis sur {code}" in suite and "dupont" not in suite)

for ref, quoi in ((code, "code"), (code.lower(), "code en minuscules"), (pseudo, "ancien pseudo"), (str(ids["un"]), "numero de compte")):
    c = app.test_client()
    c.get(f"/?ref={ref}")
    with c.session_transaction() as sess:
        verifier(f"lien de parrainage par {quoi}", sess.get("referrer_id") == ids["un"], sess.get("referrer_id"))
for ref in ("PW-XXXXXX", "9" * 40, "²", "' OR 1=1", ""):
    c = app.test_client()
    r = c.get("/", query_string={"ref": ref})
    with c.session_transaction() as sess:
        verifier(f"reference inconnue ignoree : {ref[:12]!r}", r.status_code == 200 and "referrer_id" not in sess)
with app.app_context():
    parrain, filleul = db.session.get(User, ids["un"]), db.session.get(User, ids["deux"])
    parrain.last_seen_ip, filleul.last_seen_ip = "1.1.1.1", "2.2.2.2"
    with app.test_request_context():
        main.crediter_parrainage_partageur(parrain, filleul, "3.3.3.3")
    db.session.commit()
    textes = [n.message for n in Notification.query.filter_by(user_id=ids["un"])] + [
        w.description or "" for w in WalletTransaction.query.filter_by(user_id=ids["un"])]
    verifier("parrain : le code du filleul, ni pseudo ni e-mail", any(filleul.code_public in t for t in textes)
             and not any("p2123" in t or "@t.com" in t for t in textes), textes[-2:])
p_un = connecte("jean.dupont@t.com")
tdb = p_un.get("/dashboard/partageur").get_data(as_text=True)
verifier("lien de parrainage affiche avec le code", f"ref={code}" in tdb and f"ref={pseudo}" not in tdb)
with app.app_context():
    cree = datetime(2026, 11, 1)
    db.session.get(User, ids["un"]).company_name = None   # le nom du commerce passerait avant
    db.session.add(DocumentCertification(
        doc_uuid="doc-test-1", doc_type="retraits", user_id=ids["un"], montant_reference=500.0, nb_lignes=1, created_at=cree,
        signature=main._signer_certification("retraits", ids["un"], 500.0, 1, cree.isoformat())))
    db.session.add(User(email="vide@t.com", role="partageur", password_hash=HACHE, pseudo="vide999", code_public="X"))
    db.session.commit()
verif = app.test_client().get("/verifier/doc-test-1").get_data(as_text=True)
verifier("page publique d'un recu : code et indice, pas de pseudo", code in verif and "je…123" in verif and "dupont" not in verif)
with app.app_context():
    vide = User.query.filter_by(email="vide@t.com").one()
    avant = {u.id: u.code_public for u in User.query if u.id != vide.id}
    vide.code_public = None
    db.session.commit()
    verifier("attribution : un seul compte sans code", main.attribuer_codes_publics() == 1)
    verifier("attribution : rejouee, elle ne touche plus a rien", main.attribuer_codes_publics() == 0)
    db.session.expire_all()
    vide = User.query.filter_by(email="vide@t.com").one()
    verifier("attribution : pseudo conserve, date notee, autres codes intacts", vide.pseudo == "vide999" and vide.code_public_le
             and vide.code_public.startswith("PW-") and avant == {u.id: u.code_public for u in User.query if u.id != vide.id})
verifier("masquage des pseudos courts", [masquer_pseudo(x) for x in (None, "", "abc", "ab123", "moi45123")] == ["…", "…", "…", "…123", "mo…123"])
for recherche in (code, "dupont"):
    verifier(f"l'admin retrouve le compte par {recherche[:3]}", "jean.dupont@t.com" in ad.get(
        "/admin/utilisateurs", query_string={"q": recherche, "tab": "partageurs"}).get_data(as_text=True))
cgu = app.test_client().get("/cgu").get_data(as_text=True)
conf = app.test_client().get("/confidentialite").get_data(as_text=True)
verifier("CGU : classement decrit, reglages reels repris", "Une même personne ne reçoit qu'un seul lot" in cgu and "au moins 2 participants" in cgu
         and "article-10" in cgu)
verifier("confidentialite : classement et code public decrits", "Classement public" in conf and "code public" in conf)

r = ad.get("/admin/utilisateurs", query_string={"tab": "partageurs"}).get_data(as_text=True)
verifier("l'admin voit le code dans la liste des comptes", code in r)
with app.app_context():
    u = User.query.filter_by(email="vide@t.com").one()
    u.classement_visible, u.nom_classement, u.nom_classement_cle, uid = True, "Parti", "parti", u.id
    main.anonymiser_compte(u)
    db.session.commit()
    u = db.session.get(User, uid)
    verifier("compte supprime : hors du classement, nom choisi efface et libere", not u.classement_visible and not u.commerce_visible
             and u.nom_classement is None and u.nom_classement_cle is None and u.code_public)
# SQLite ne peut pas le montrer : sur PostgreSQL, lire SystemConfig ou User
# avant d'avoir ajoute ses colonnes echoue au premier demarrage.
with open(main.__file__, encoding="utf-8") as f:
    source = f.read()
verifier("migrations : colonnes de system_config ajoutees avant sa premiere lecture",
         0 < source.index("ADD COLUMN IF NOT EXISTS classement_lots_departement_max") < source.index("SystemConfig.get_config()"))
verifier("migrations : codes attribues apres la derniere colonne de users",
         source.rindex("ALTER TABLE users ADD COLUMN") < source.index("nb_codes = attribuer_codes_publics()"))

print("\n" + "=" * 60)
print(f"RESULTAT CLASSEMENT : {R['ok']} reussis, {R['ko']} echoues")
print("=" * 60)
sys.exit(1 if R["ko"] else 0)
