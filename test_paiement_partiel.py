# -*- coding: utf-8 -*-
"""Paiement d'une campagne en partie par le portefeuille, en partie par FedaPay.

Invariant : au bout du compte, l'annonceur a payé exactement le prix de sa
campagne, ni plus ni moins (à moins d'un franc près). Base JETABLE.
"""
import os
import random
import re
import sys
import threading

import main
from main import app, db
from models import (User, Campaign, Notification, RefundRequest, SystemConfig, Transaction, WalletTransaction)

app.config["WTF_CSRF_ENABLED"] = False
main.limiter.enabled = False
main.VAPID_PUBLIC_KEY = None
R, N, LIENS = {"ok": 0, "ko": 0}, [0], []
HACHE = main.bcrypt.generate_password_hash("MotDePasse1", 4).decode()
PG = app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql")
VERROU = threading.Lock()


def faux_creer(montant, **k):
    assert int(montant) == round(montant, 6) or montant > 0
    with VERROU:
        N[0] += 1
        LIENS.append((N[0], int(montant)))
        return {"id": N[0]}


main.creer_transaction = faux_creer
main.generer_lien_paiement = lambda i: f"https://fedapay.test/{i}"
main.verifier_transaction = lambda i: {"status": "approved"}


def verifier(nom, condition, detail=""):
    R["ok" if condition else "ko"] += 1
    print(f"  {'OK   ' if condition else 'ECHEC'} {nom} {'' if condition else detail}", flush=True)


def prix_exact(cout, config):
    """Prix donné par les tarifs du site pour un objectif choisi (texte seul)."""
    return round(cout * config.cost_per_click_text * (1 + config.commission_rate / 100.0), 2)


def cas(solde, clics=1000):
    """Annonceur avec ce solde et une campagne non payée (1 000 clics = 1 100 FCFA)."""
    with app.app_context():
        N[0] += 1
        n = N[0]
        u = User(email=f"pp{n}@pubwek-test.com", role="annonceur", password_hash=HACHE, pseudo=f"pp{n}", is_confirmed=True,
                 has_accepted_terms=True, company_name=f"C{n}", wallet_balance=solde, whatsapp_number=f"+22901{n:08d}")
        db.session.add(u)
        db.session.flush()
        if solde:
            db.session.add(WalletTransaction(user_id=u.id, amount=solde, balance_after=solde, transaction_type="initial"))
        c = Campaign(user_id=u.id, promotion_type="produit", promotion_detail="Offre", description="d", media_type="texte",
                     display_option="C", provinces="Toutes", duration_days=3, target_whatsapp_views=clics, views_per_day=300,
                     total_cost=prix_exact(clics, SystemConfig.get_config()), status="non_payee", payment_status="unpaid",
                     admin_status="pending_review", whatsapp_number="+2290101000001")
        db.session.add(c)
        db.session.commit()
        x = dict(u=u.id, c=c.id, email=u.email, url=f"/dashboard/annonceur/campagne/{c.id}/payer")
    x["cl"] = client(x)
    return x


def client(x):
    c = app.test_client()
    c.post("/login", data={"email": x["email"], "password": "MotDePasse1"})
    return c


def page(x):
    r = x["cl"].get(x["url"])
    return r.get_data(as_text=True) if r.status_code == 200 else r.headers["Location"]


def confirmer(x, wallet=True):
    return x["cl"].post(x["url"] + "/confirmer", data={"utiliser_wallet": "on"} if wallet else {})


def payer_lien(lien):
    """FedaPay confirme le paiement de ce lien (comme le webhook)."""
    with app.test_request_context("/"):
        t = Transaction.query.filter_by(fedapay_transaction_id=str(lien)).first()
        r = main.appliquer_paiement_confirme(t, {"status": "approved"})
        db.session.commit()
        return r


def dernier():
    return LIENS[-1]


def etat(x):
    with app.app_context():
        c, u = db.session.get(Campaign, x["c"]), db.session.get(User, x["u"])
        mvts = WalletTransaction.query.filter_by(user_id=x["u"]).all()
        fed = sum(t.amount for t in Transaction.query.filter_by(campaign_id=x["c"], status="approved")
                  if t.fedapay_transaction_id)
        wal = -sum(m.amount for m in mvts if m.transaction_type in ("campaign_payment", "refund_credit"))
        return dict(paye=c.paid, statut=c.status, prix=c.total_cost, solde=round(u.wallet_balance, 2), fedapay=fed,
                    net=round(fed + wal, 2), ecart=round(u.wallet_balance - sum(m.amount for m in mvts), 2),
                    trop=sum(m.amount for m in mvts if m.transaction_type == "refund_credit"),
                    factures=[t.amount for t in Transaction.query.filter_by(campaign_id=x["c"], status="approved").order_by(Transaction.id)])


print("Le cas signalé : 1 100 FCFA, 400 au portefeuille, FedaPay abandonné")
x = cas(400.0)
confirmer(x)
verifier("premier lien à 700", dernier()[1] == 700, dernier())
premier = dernier()[0]
r = page(x)
verifier("la relance réutilise le lien à 700, sans rien redemander", r == f"https://fedapay.test/{premier}" and len(LIENS) == 1, (r, LIENS))
confirmer(x, wallet=False)
verifier("pareil sans cocher le portefeuille", dernier()[1] == 700, dernier())
confirmer(x)
verifier("pareil en recochant, solde vide", dernier()[1] == 700, dernier())
payer_lien(premier)
e = etat(x)
verifier("payée exactement 1 100", e["paye"] and e["net"] == 1100 and e["solde"] == 0 and e["trop"] == 0 and e["ecart"] == 0, e)
payer_lien(premier)
verifier("confirmation reçue deux fois : rien ne change", etat(x) == e, etat(x))

print("L'annonceur regagne du solde entre les deux passages")
x = cas(400.0)
confirmer(x)
with app.app_context():
    u = db.session.get(User, x["u"])
    u.wallet_balance = 250.0
    db.session.add(WalletTransaction(user_id=u.id, amount=250, balance_after=250, transaction_type="refund"))
    db.session.commit()
p = page(x)
verifier("la page annonce 400 déjà réglés et 700 restants", "déjà réglé <strong>400 XOF" in p and "Il ne manque que <strong>700 XOF" in p)
verifier("elle propose 250 du portefeuille et 450 par FedaPay", "Continuer : 450 XOF via FedaPay" in p)
confirmer(x)
verifier("lien à 450", dernier()[1] == 450, dernier())
payer_lien(dernier()[0])
e = etat(x)
verifier("payée exactement 1 100", e["paye"] and e["net"] == 1100 and e["solde"] == 0 and e["ecart"] == 0, e)

print("Le solde regagné suffit à tout régler")
x = cas(400.0)
confirmer(x)
with app.app_context():
    u = db.session.get(User, x["u"])
    u.wallet_balance = 900.0
    db.session.add(WalletTransaction(user_id=u.id, amount=900, balance_after=900, transaction_type="refund"))
    db.session.commit()
avant = len(LIENS)
confirmer(x)
e = etat(x)
verifier("payée par le portefeuille seul, il reste 200", e["paye"] and e["net"] == 1100 and e["solde"] == 200 and len(LIENS) == avant, e)
verifier("une facture de 1 100", e["factures"] == [1100.0], e)

print("Ancien lien à 1 100 resté ouvert, payé après l'usage du portefeuille")
x = cas(400.0)
confirmer(x, wallet=False)
vieux = dernier()
confirmer(x)
verifier("le vieux lien vaut bien 1 100, le nouveau 700", vieux[1] == 1100 and dernier()[1] == 700, (vieux, dernier()))
payer_lien(vieux[0])
e = etat(x)
verifier("les 400 de trop reviennent au portefeuille", e["paye"] and e["trop"] == 400 and e["solde"] == 400 and e["net"] == 1100, e)
nouveau = dernier()[0]
payer_lien(nouveau)
e = etat(x)
verifier("second lien payé aussi : les 700 reviennent", e["trop"] == 1100 and e["solde"] == 1100 and e["net"] == 1100, e)
with app.app_context():
    verifier("l'annonceur est prévenu", Notification.query.filter_by(user_id=x["u"], title="Trop-perçu rendu").count() == 2)

print("Ancien paiement approuvé, sans date de vérification, confirmé de nouveau")
x = cas(0.0)
page(x)
ancien = dernier()[0]
payer_lien(ancien)
with app.app_context():
    Transaction.query.filter_by(fedapay_transaction_id=str(ancien)).first().verified_at = None
    db.session.commit()
payer_lien(ancien)
verifier("rien n'est rendu à tort", etat(x)["trop"] == 0 and etat(x)["solde"] == 0, etat(x))

print("Paiements ordinaires : rien ne change")
x = cas(0.0)
r = page(x)
verifier("sans solde : directement FedaPay à 1 100", dernier()[1] == 1100 and "fedapay.test" in r, r)
payer_lien(dernier()[0])
e = etat(x)
verifier("payée 1 100, rien de rendu", e["paye"] and e["net"] == 1100 and e["trop"] == 0, e)
x = cas(5000.0)
verifier("page : tout par le portefeuille", "Payer 1,100 XOF avec mon portefeuille" in page(x))
confirmer(x)
e = etat(x)
verifier("payée par le portefeuille", e["paye"] and e["solde"] == 3900 and e["factures"] == [1100.0], e)
x = cas(5000.0)
confirmer(x, wallet=False)
verifier("portefeuille refusé : FedaPay à 1 100", dernier()[1] == 1100)
payer_lien(dernier()[0])
verifier("solde intact", etat(x)["solde"] == 5000 and etat(x)["trop"] == 0, etat(x))

print("Centimes")
for solde in (0.4, 400.6, 1099.5, 1099.99, 999.01, 1100.0, 1100.01):
    x = cas(solde)
    avant = len(LIENS)
    confirmer(x) if page(x).startswith("\n") or "utiliser_wallet" in page(x) else None
    for _ in range(3):
        if etat(x)["paye"]:
            break
        page(x)
        if len(LIENS) > avant:
            payer_lien(dernier()[0])
    e = etat(x)
    verifier(f"solde {solde} : payée, au franc près, solde jamais négatif",
             e["paye"] and abs(e["net"] - 1100) < 1 and e["solde"] >= 0 and e["ecart"] == 0 and all(m > 0 for _, m in LIENS[avant:]), e)

print("Prix corrigé à la baisse après un paiement partiel")
x = cas(1000.0)
confirmer(x)
with app.app_context():
    db.session.get(Campaign, x["c"]).total_cost = 600.0
    db.session.commit()
p = page(x)
verifier("la page dit qu'il ne reste rien à payer", "Il ne reste rien à payer" in p and "Envoyer ma campagne" in p)
confirmer(x, wallet=False)
e = etat(x)
verifier("payée 600, les 400 reviennent", e["paye"] and e["net"] == 600 and e["solde"] == 400 and e["factures"] == [600.0], e)

print("Tarifs changés par l'admin après un paiement partiel")
x = cas(400.0)
confirmer(x)
with app.app_context():
    SystemConfig.get_config().cost_per_click_text *= 2
    db.session.commit()
page(x)
with app.app_context():
    verifier("le prix ne bouge plus", db.session.get(Campaign, x["c"]).total_cost == 1100)
    SystemConfig.get_config().cost_per_click_text /= 2
    db.session.commit()

print("Autres campagnes du même annonceur")
x = cas(400.0)
confirmer(x)
with app.app_context():
    c = db.session.get(Campaign, x["c"])
    d = Campaign(user_id=x["u"], promotion_type="p", promotion_detail="Autre", description="d", media_type="texte", display_option="C",
                 provinces="Toutes", duration_days=3, target_whatsapp_views=1000, views_per_day=300, total_cost=1100.0, status="non_payee")
    db.session.add(d)
    db.session.commit()
    verifier("le déjà réglé ne concerne que sa campagne", main.reste_a_regler(c) == 700 and main.reste_a_regler(d) == 1100)
    d2 = Campaign(user_id=x["u"], promotion_type="p", promotion_detail="x", description="d", media_type="texte", display_option="C",
                  provinces="Toutes", duration_days=3, target_whatsapp_views=1, views_per_day=1, total_cost=50.0)
    d2.id = int(f"{x['c']}0")
    verifier("pas de confusion #12 / #120", main.regle_par_portefeuille(d2) == 0)
m = x["cl"].get("/mes-campagnes").get_data(as_text=True)
verifier("Mes campagnes affiche le reste", re.search(r"Reste à régler :</dt>\s*<dd class=\"inline\">700 XOF", m) is not None)
etranger = cas(0.0)
verifier("la page d'un autre annonceur est refusée", etranger["cl"].get(x["url"]).headers.get("Location", "").endswith("/mes-campagnes"))

print("Remboursement d'une campagne payée en deux fois")
x = cas(400.0)
confirmer(x)
payer_lien(dernier()[0])
with app.app_context():
    c = db.session.get(Campaign, x["c"])
    c.status = c.admin_status = "rejete"
    d = RefundRequest(campaign_id=c.id, user_id=x["u"], reason="r")
    db.session.add(d)
    db.session.commit()
    did = d.id
admin = app.test_client()
admin.post("/login", data={"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]})
admin.post(f"/admin/remboursements/{did}/traiter", data={"mode": "portefeuille"})
verifier("1 100 rendus, une seule fois", etat(x)["solde"] == 1100 and etat(x)["net"] == 0, etat(x))

print("Parcours au hasard : 150 annonceurs")
hasard, mauvais = random.Random(3), []
for _ in range(150):
    solde = hasard.choice([0, 0.5, 120, 399.6, 400, 1099.2, 1100, 2500])
    x = cas(float(solde))
    for _ in range(hasard.randint(1, 5)):
        g = hasard.random()
        if g < .35:
            page(x)
        elif g < .75:
            confirmer(x, hasard.random() < .7)
        else:
            with app.app_context():
                liens = [t.fedapay_transaction_id for t in Transaction.query.filter_by(campaign_id=x["c"]) if t.fedapay_transaction_id]
            if liens:
                payer_lien(hasard.choice(liens))
    for _ in range(4):
        if etat(x)["paye"]:
            break
        confirmer(x)
        if not etat(x)["paye"]:
            page(x)
            with app.app_context():
                t = Transaction.query.filter_by(campaign_id=x["c"], status="pending").order_by(Transaction.id.desc()).first()
            payer_lien(t.fedapay_transaction_id)
    e = etat(x)
    if not (e["paye"] and abs(e["net"] - e["prix"]) < 1 and e["solde"] >= 0 and e["ecart"] == 0):
        mauvais.append((solde, e))
verifier("chacun a payé exactement le prix", not mauvais, (len(mauvais), mauvais[:2]))

if PG:
    print("Au même instant (PostgreSQL)")
    mauvais = []
    for _ in range(15):
        x = cas(400.0)
        confirmer(x, wallet=False)
        vieux = dernier()[0]
        cs = [client(x) for _ in range(3)]
        actions = [(lambda c: lambda: c.post(x["url"] + "/confirmer", data={"utiliser_wallet": "on"}))(c) for c in cs]
        actions += [lambda: payer_lien(vieux), lambda: payer_lien(vieux)]
        b = threading.Barrier(len(actions))
        fils = [threading.Thread(target=lambda f=f: (b.wait(), f())) for f in actions]
        [t.start() for t in fils]
        [t.join(30) for t in fils]
        e = etat(x)
        if not (e["paye"] and abs(e["net"] - 1100) < 1 and e["ecart"] == 0 and e["solde"] == 400):
            mauvais.append(e)
    verifier("portefeuille et FedaPay ensemble : exactement 1 100", not mauvais, (len(mauvais), mauvais[:2]))

print("=" * 60)
print(f"RESULTAT PAIEMENT PARTIEL : {R['ok']} reussis, {R['ko']} echoues")
sys.stdout.flush()
os._exit(1 if R["ko"] else 0)
