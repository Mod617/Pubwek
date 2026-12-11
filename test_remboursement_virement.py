# -*- coding: utf-8 -*-
"""Remboursement d'une campagne rejetée : jamais payé deux fois.

- "virement"     : l'admin a déjà envoyé l'argent, le portefeuille ne bouge pas ;
- "portefeuille" : le portefeuille est crédité une seule fois ;
- sans choix     : rien n'est fait ;
- un ancien double remboursement (virement + crédit) peut être annulé, une seule fois.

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

print("Sans choix : rien ne se passe")
u, c, d = cas()
admin.post(f"/admin/remboursements/{d}/traiter")
verifier("demande toujours en attente", statut(d) == "pending", statut(d))
verifier("portefeuille intact", solde(u) == 0, solde(u))

print("Virement déjà fait : le portefeuille n'est pas crédité")
admin.post(f"/admin/remboursements/{d}/traiter", data={"mode": "virement"})
verifier("demande traitée", statut(d) == "processed", statut(d))
verifier("portefeuille à 0", solde(u) == 0, solde(u))
with app.app_context():
    verifier("note claire", "virement" in (db.session.get(Campaign, c).refund_processed_note or ""))

print("Crédit portefeuille : crédité une seule fois")
u, c, d = cas()
admin.post(f"/admin/remboursements/{d}/traiter", data={"mode": "portefeuille"})
admin.post(f"/admin/remboursements/{d}/traiter", data={"mode": "portefeuille"})
verifier("550 crédités une fois", solde(u) == 550, solde(u))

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
