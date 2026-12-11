# -*- coding: utf-8 -*-
"""Remboursement d'une campagne rejetée : jamais payé deux fois.

1. l'admin active le remboursement -> + montant sur le portefeuille ;
2. l'annonceur demande le virement -> - montant ;
3a. l'admin valide (virement fait) -> rien ne bouge ;
3b. l'admin refuse la demande      -> + montant.
Un ancien double remboursement (virement + crédit) peut être annulé, une seule fois.

Base JETABLE : DATABASE_URL=sqlite:///test_rembourse.db python test_remboursement_virement.py
"""
import sys

import main
from main import app, db
from models import Campaign, RefundRequest, User, WalletTransaction

app.config["WTF_CSRF_ENABLED"] = False
main.limiter.enabled = False
main.VAPID_PUBLIC_KEY = None
R = {"ok": 0, "ko": 0}
N = [0]


def verifier(nom, cond, info=""):
    R["ok" if cond else "ko"] += 1
    print(("  OK    " if cond else "  ECHEC ") + nom, "" if cond else info)


def cas(solde=0.0):
    with app.app_context():
        N[0] += 1
        u = User(email=f"rv{N[0]}@pubwek-test.com", role="annonceur", password_hash="x", is_confirmed=True,
                 pseudo=f"rv{N[0]}", wallet_balance=solde)
        db.session.add(u)
        db.session.flush()
        c = Campaign(user_id=u.id, promotion_type="service", promotion_detail="Offre", description="d",
                     media_type="texte", display_option="C", provinces="Toutes", duration_days=7,
                     target_whatsapp_views=100, views_per_day=14, total_cost=550.0, status="rejete",
                     admin_status="rejected", paid=True, payment_status="refund_requested",
                     refund_status="requested", whatsapp_number="+2290101000001")
        db.session.add(c)
        db.session.flush()
        d = RefundRequest(campaign_id=c.id, user_id=u.id, reason="r", payment_method_details="MTN : +22901000000")
        db.session.add(d)
        db.session.commit()
        return u.id, c.id, d.id


def solde(uid):
    with app.app_context():
        return db.session.get(User, uid).wallet_balance or 0.0


def statut(did):
    with app.app_context():
        return db.session.get(RefundRequest, did).status


with app.app_context():
    admin_ident = User.query.filter_by(role="admin").first().get_id()
admin = app.test_client()
with admin.session_transaction() as s:
    s["_user_id"] = admin_ident
    s["_fresh"] = True

def annonceur_client(uid):
    cl = app.test_client()
    with app.app_context():
        ident = db.session.get(User, uid).get_id()
    with cl.session_transaction() as s:
        s["_user_id"] = ident
        s["_fresh"] = True
    return cl


def campagne_rejetee():
    """Campagne payée puis rejetée, remboursement pas encore activé."""
    u, c, d = cas()
    with app.app_context():
        db.session.delete(db.session.get(RefundRequest, d))
        camp = db.session.get(Campaign, c)
        camp.refund_status = None
        camp.payment_status = "paid"
        db.session.commit()
    return u, c


def derniere_demande(c):
    with app.app_context():
        return RefundRequest.query.filter_by(campaign_id=c).order_by(RefundRequest.id.desc()).first().id


COORD = {"refund_method": "MTN Mobile Money", "refund_phone": "+22901000000"}

print("1. Activation : le montant arrive sur le portefeuille, une seule fois")
u, c = campagne_rejetee()
admin.post(f"/admin/campaign/{c}/autoriser_remboursement")
admin.post(f"/admin/campaign/{c}/autoriser_remboursement")
verifier("550 crédités une fois", solde(u) == 550, solde(u))
cl = annonceur_client(u)
r = cl.post(f"/annonceur/campaign/{c}/resoumettre", data={"promotion_detail": "x", "description": "y"})
with app.app_context():
    verifier("plus de correction possible", db.session.get(Campaign, c).refund_status == "available")

m = cl.get("/mes-campagnes")
verifier("Mes campagnes s'affiche avec le bouton de virement", m.status_code == 200 and "Demander le virement" in m.get_data(as_text=True))
print("2. Demande : le montant quitte le portefeuille")
cl.post(f"/annonceur/campaign/{c}/reclamer_remboursement", data=COORD)
d = derniere_demande(c)
verifier("portefeuille à 0", solde(u) == 0, solde(u))
verifier("historique du portefeuille s'affiche", cl.get("/partageur/mes-retraits").status_code == 200 and "Remboursement vers Mobile Money" in cl.get("/partageur/mes-retraits").get_data(as_text=True))

print("3b. Refus : le montant revient")
admin.post(f"/admin/remboursements/{d}/refuser", data={"admin_note": "mauvais numéro"})
verifier("550 rendus", solde(u) == 550, solde(u))
admin.post(f"/admin/remboursements/{d}/refuser", data={"admin_note": "encore"})
verifier("rendus une seule fois", solde(u) == 550, solde(u))

print("Nouvelle demande puis 3a. validation : rien ne bouge")
cl.post(f"/annonceur/campaign/{c}/reclamer_remboursement", data=COORD)
d = derniere_demande(c)
verifier("portefeuille à 0 après la 2e demande", solde(u) == 0, solde(u))
admin.post(f"/admin/remboursements/{d}/traiter")
verifier("demande traitée", statut(d) == "processed", statut(d))
verifier("portefeuille toujours à 0", solde(u) == 0, solde(u))
page = admin.get("/admin/remboursements").get_data(as_text=True)
verifier("aucun bouton de rattrapage", f"/admin/remboursements/{d}/annuler_credit" not in page)
with app.app_context():
    mvts = WalletTransaction.query.filter_by(user_id=u).all()
    verifier("journal cohérent", round(sum(m.amount for m in mvts), 2) == solde(u))

print("Montant déjà dépensé : la demande est refusée")
u, c = campagne_rejetee()
admin.post(f"/admin/campaign/{c}/autoriser_remboursement")
with app.app_context():
    db.session.get(User, u).wallet_balance = 100.0
    db.session.commit()
annonceur_client(u).post(f"/annonceur/campaign/{c}/reclamer_remboursement", data=COORD)
with app.app_context():
    verifier("pas de demande créée", RefundRequest.query.filter_by(campaign_id=c).count() == 0)
verifier("solde intact", solde(u) == 100, solde(u))

print("Ancienne demande (activée avant ce correctif) : validation sans crédit")
u, c, d = cas()
admin.post(f"/admin/remboursements/{d}/traiter")
verifier("portefeuille à 0", solde(u) == 0, solde(u))
u, c, d = cas()
admin.post(f"/admin/remboursements/{d}/refuser", data={"admin_note": "x"})
verifier("refus sans argent inventé", solde(u) == 0, solde(u))

print("Rattrapage d'un ancien double remboursement (cas gagnon.carmel)")
u, c, d = cas()
with app.app_context():
    # État laissé par l'ancienne version : demande traitée ET portefeuille crédité
    usr = db.session.get(User, u)
    usr.wallet_balance = 550.0
    db.session.add(WalletTransaction(user_id=u, amount=550.0, balance_after=550.0, transaction_type="refund_credit",
                                     description=f"Remboursement de la campagne #{c} crédité sur le portefeuille"))
    db.session.get(RefundRequest, d).status = "processed"
    db.session.commit()
page = admin.get("/admin/remboursements").get_data(as_text=True)
verifier("le bouton de correction s'affiche", f"/admin/remboursements/{d}/annuler_credit" in page)
admin.post(f"/admin/remboursements/{d}/annuler_credit")
verifier("portefeuille ramené à 0", solde(u) == 0, solde(u))
admin.post(f"/admin/remboursements/{d}/annuler_credit")
verifier("pas de seconde annulation", solde(u) == 0, solde(u))
page = admin.get("/admin/remboursements").get_data(as_text=True)
verifier("le bouton disparaît", f"/admin/remboursements/{d}/annuler_credit" not in page)
with app.app_context():
    mvts = WalletTransaction.query.filter_by(user_id=u).all()
    verifier("journal cohérent", round(sum(m.amount for m in mvts), 2) == solde(u))

print("Somme déjà dépensée : on refuse plutôt que de mettre le solde en négatif")
u, c, d = cas()
with app.app_context():
    db.session.add(WalletTransaction(user_id=u, amount=550.0, balance_after=550.0, transaction_type="refund_credit",
                                     description=f"Remboursement de la campagne #{c} crédité sur le portefeuille"))
    db.session.get(User, u).wallet_balance = 100.0
    db.session.get(RefundRequest, d).status = "processed"
    db.session.commit()
admin.post(f"/admin/remboursements/{d}/annuler_credit")
verifier("solde inchangé", solde(u) == 100, solde(u))

print("=" * 60)
print(f"RESULTAT REMBOURSEMENT : {R['ok']} reussis, {R['ko']} echoues")
sys.exit(1 if R["ko"] else 0)
