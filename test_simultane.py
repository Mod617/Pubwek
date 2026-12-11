# -*- coding: utf-8 -*-
"""Opérations d'argent lancées au même instant : le solde doit toujours valoir
la somme des mouvements, et rien ne doit être payé ou crédité deux fois.

PostgreSQL obligatoire (SQLite ne connaît pas les verrous de ligne), sur une
base JETABLE : DATABASE_URL=postgresql://... python test_simultane.py
"""
import os
import sys
import threading
from datetime import datetime, timedelta

import main
from main import app, db
from sqlalchemy import text
from models import (User, Campaign, CampaignShare, CampaignClick, CampaignShareProof, RefundRequest,
                    SignalementPartageur, SystemConfig, Transaction, WalletTransaction, WithdrawalRequest)

if not app.config["SQLALCHEMY_DATABASE_URI"].startswith("postgresql"):
    print("RESULTAT SIMULTANE : ignore, PostgreSQL requis")
    sys.exit(0)

app.config["WTF_CSRF_ENABLED"] = False
main.limiter.enabled = False
main.VAPID_PUBLIC_KEY = None
MAINTENANT = datetime.utcnow()
R = {"ok": 0, "ko": 0}
N = [0]
HACHE = main.bcrypt.generate_password_hash("MotDePasse1", 4).decode()


def verifier(nom, condition, detail=""):
    R["ok" if condition else "ko"] += 1
    print(f"  {'OK   ' if condition else 'ECHEC'} {nom} {'' if condition else detail}", flush=True)


def suivant():
    N[0] += 1
    return N[0]


def compte(role, solde=0.0, **kw):
    n = suivant()
    champs = dict(email=f"sim{n}@pubwek-test.com", role=role, password_hash=HACHE, pseudo=f"sim{n}", is_confirmed=True,
                  province="Littoral", commune="Cotonou", whatsapp_number=f"+22901{n:08d}", wallet_balance=solde,
                  has_accepted_terms=True, company_name=f"Commerce {n}" if role == "annonceur" else None)
    champs.update(kw)
    u = User(**champs)
    db.session.add(u)
    db.session.flush()
    if solde:
        db.session.add(WalletTransaction(user_id=u.id, amount=solde, balance_after=solde, transaction_type="initial"))
    return u


def campagne(uid, **kw):
    champs = dict(user_id=uid, promotion_type="produit", promotion_detail="Offre", description="d", media_type="photo",
                  display_option="C", provinces="Toutes", duration_days=30, target_whatsapp_views=100000, views_per_day=3000,
                  total_cost=1000, whatsapp_number="+2290101000001", paid=True, payment_status="paid", validated=True,
                  admin_status="approved", is_active=True, status="active", shared_to_partageurs=True,
                  reward_per_click_locked=1.0)
    champs.update(kw)
    c = Campaign(**champs)
    db.session.add(c)
    db.session.flush()
    return c


def partage(cid, uid):
    s = CampaignShare(campaign_id=cid, sharer_id=uid, tracking_token=f"jeton-{suivant()}")
    db.session.add(s)
    db.session.flush()
    return s


def reglages(**kw):
    with app.app_context():
        c = SystemConfig.get_config()
        base = dict(exiger_preuve_partage=False, min_seconds_between_paid_clicks=0, max_paid_clicks_per_share_per_day=0,
                    max_paid_clicks_per_ip_per_day=0, part_max_objectif_par_partageur=0, minimum_withdrawal_amount=100,
                    referral_reward_partageur_fixe=200, referral_reward_rate=3, commission_rate=10)
        base.update(kw)
        for k, v in base.items():
            setattr(c, k, v)
        db.session.commit()


def client(uid=None, email=None, mdp="MotDePasse1"):
    c = app.test_client()
    if uid:
        with app.app_context():
            email = db.session.get(User, uid).email
    c.post("/login", data={"email": email, "password": mdp})
    return c


def admins(n):
    return [client(email=os.environ["ADMIN_EMAIL"], mdp=os.environ["ADMIN_PASSWORD"]) for _ in range(n)]


def ensemble(actions):
    """Lance toutes les actions au même instant ; renvoie les erreurs."""
    barriere, erreurs = threading.Barrier(len(actions)), []

    def lancer(f):
        barriere.wait()
        try:
            r = f()
            if getattr(r, "status_code", 200) >= 500:
                erreurs.append(r.status_code)
        except Exception as e:
            erreurs.append(repr(e)[:200])
    fils = [threading.Thread(target=lancer, args=(f,)) for f in actions]
    [t.start() for t in fils]
    [t.join(60) for t in fils]
    if any(t.is_alive() for t in fils):
        erreurs.append("bloque plus de 60 s")
    return erreurs


def clic(jeton, ip, ua="Mozilla/5.0 (Linux; Android 13) Chrome/120"):
    return lambda: app.test_client().get(f"/t/{jeton}/whatsapp", headers={"User-Agent": ua, "X-Forwarded-For": ip},
                                         environ_overrides={"REMOTE_ADDR": ip})


def un(sql, **k):
    with app.app_context():
        return db.session.execute(text(sql), k).scalar()


def ecart(uid):
    """Solde affiché moins somme des mouvements : doit être nul."""
    return round(un("select wallet_balance from users where id=:u", u=uid)
                 - float(un("select coalesce(sum(amount),0) from wallet_transactions where user_id=:u", u=uid)), 4)


def ip():
    n = suivant()
    return f"41.{n // 62500 % 250}.{n // 250 % 250}.{n % 250 + 1}"


TOURS = int(os.environ.get("TOURS", "3"))

print("Clics simultanés, un partageur sur quatre campagnes")
reglages()
pertes = erreurs = 0
for _ in range(TOURS):
    with app.app_context():
        a, p = compte("annonceur"), compte("partageur")
        jetons = [partage(campagne(a.id).id, p.id).tracking_token for _ in range(4)]
        pid = p.id
        db.session.commit()
    erreurs += len(ensemble([clic(jetons[i % 4], ip()) for i in range(8)]))
    payes = un("select count(*) from campaign_clicks c join campaign_shares s on s.id=c.campaign_share_id "
               "where s.sharer_id=:u and c.is_paid", u=pid)
    pertes += abs(ecart(pid)) + abs(8 - payes) + abs(un("select wallet_balance from users where id=:u", u=pid) - 8)
verifier("aucun clic ni gain perdu", pertes == 0 and not erreurs, (pertes, erreurs))

print("Clics simultanés sur une même campagne")
ecarts = erreurs = 0
for _ in range(TOURS):
    with app.app_context():
        c = campagne(compte("annonceur").id)
        jetons, cid = [partage(c.id, compte("partageur").id).tracking_token for _ in range(8)], c.id
        db.session.commit()
    erreurs += len(ensemble([clic(j, ip()) for j in jetons]))
    ecarts += abs(8 - un("select whatsapp_views from campaigns where id=:c", c=cid))
    ecarts += abs(8 - un("select views_today from campaigns where id=:c", c=cid))
verifier("le compteur de la campagne est exact", ecarts == 0 and not erreurs, (ecarts, erreurs))

print("Objectif presque atteint : pas de clic payé en trop")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        c = campagne(compte("annonceur").id, target_whatsapp_views=3, duration_days=1, views_per_day=3)
        jetons, cid = [partage(c.id, compte("partageur").id).tracking_token for _ in range(8)], c.id
        db.session.commit()
    ensemble([clic(j, ip()) for j in jetons])
    payes = un("select count(*) from campaign_clicks c join campaign_shares s on s.id=c.campaign_share_id "
               "where s.campaign_id=:c and c.is_paid", c=cid)
    trop += abs(3 - payes)
verifier("exactement 3 clics payés sur un objectif de 3", trop == 0, trop)

print("Le même téléphone clique huit fois au même instant")
doubles = 0
for _ in range(TOURS):
    with app.app_context():
        s = partage(campagne(compte("annonceur").id).id, compte("partageur").id)
        jeton, sid = s.tracking_token, s.id
        db.session.commit()
    meme = ip()
    ensemble([clic(jeton, meme) for _ in range(8)])
    doubles += un("select count(*) from campaign_clicks where campaign_share_id=:s and is_paid", s=sid) - 1
verifier("payé une seule fois", doubles == 0, doubles)

print("Retrait demandé pendant que des clics arrivent")
ecarts = erreurs = 0
for _ in range(TOURS):
    with app.app_context():
        a, p = compte("annonceur"), compte("partageur", 1000.0)
        jetons, pid = [partage(campagne(a.id).id, p.id).tracking_token for _ in range(6)], p.id
        db.session.commit()
    c = client(pid)
    champs = dict(amount="500", montant="500", payout_channel="MTN Mobile Money", payout_phone="+2290157290905")
    erreurs += len(ensemble([lambda: c.post("/partageur/retrait/demander", data=champs)] + [clic(j, ip()) for j in jetons]))
    faits = un("select count(*) from withdrawal_requests where user_id=:u", u=pid)
    ecarts += abs(ecart(pid)) + abs(un("select wallet_balance from users where id=:u", u=pid) - 506) + abs(faits - 1)
verifier("solde exact (1000 - 500 + 6 clics)", ecarts == 0 and not erreurs, (ecarts, erreurs))

print("Deux retraits demandés au même instant")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        pid = compte("partageur", 1000.0).id
        db.session.commit()
    cs = [client(pid) for _ in range(4)]
    ensemble([(lambda c: lambda: c.post("/partageur/retrait/demander", data=champs))(c) for c in cs])
    trop += abs(un("select count(*) from withdrawal_requests where user_id=:u", u=pid) - 1) + abs(ecart(pid))
verifier("une seule demande, une seule retenue", trop == 0, trop)

print("Deux campagnes payées au même instant avec le même portefeuille")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        a = compte("annonceur", 1000.0)
        aid = a.id
        cids = [campagne(aid, paid=False, payment_status="unpaid", validated=False, admin_status="pending_review",
                         is_active=False, status="non_payee").id for _ in range(2)]
        db.session.commit()
    cs = [client(aid) for _ in range(4)]
    ancien = main._lancer_paiement_fedapay
    main._lancer_paiement_fedapay = lambda *a, **k: main.redirect("/")
    ensemble([(lambda c, i: lambda: c.post(f"/dashboard/annonceur/campagne/{i}/payer/confirmer", data={"utiliser_wallet": "on"}))(c, cids[k % 2])
              for k, c in enumerate(cs)])
    main._lancer_paiement_fedapay = ancien
    payees = un("select count(*) from campaigns where user_id=:u and paid", u=aid)
    depense = -float(un("select coalesce(sum(amount),0) from wallet_transactions where user_id=:u and amount<0", u=aid))
    trop += abs(payees - 1) + abs(depense - 1000) + abs(ecart(aid)) + abs(un("select wallet_balance from users where id=:u", u=aid))
verifier("le solde ne paie qu'une campagne, une fois", trop == 0, trop)

print("La même preuve validée par quatre admins au même instant")
trop = 0
ad = admins(4)
for _ in range(TOURS):
    reglages(exiger_preuve_partage=True)
    with app.app_context():
        p = compte("partageur")
        s = partage(campagne(compte("annonceur").id).id, p.id)
        for _i in range(10):
            db.session.add(CampaignClick(campaign_share_id=s.id, link_type="whatsapp", ip=ip(), user_agent="m", is_paid=True, day_number=1))
        pr = CampaignShareProof(campaign_share_id=s.id, day_number=1, proof_type="fin", filename="x.jpg")
        db.session.add(pr)
        db.session.commit()
        pid, prid = p.id, pr.id
    ensemble([(lambda c: lambda: c.post(f"/admin/preuve/{prid}/valider"))(c) for c in ad])
    trop += abs(un("select count(*) from notifications where user_id=:u and title like 'Clics du jour%'", u=pid) - 1)
    trop += abs(un("select count(*) from wallet_transactions where user_id=:u", u=pid) - 10) + abs(ecart(pid))
verifier("10 clics crédités une seule fois", trop == 0, trop)

print("Preuve validée pendant que des clics arrivent")
oublis = 0
for _ in range(TOURS * 2):
    with app.app_context():
        p = compte("partageur")
        s = partage(campagne(compte("annonceur").id).id, p.id)
        pr = CampaignShareProof(campaign_share_id=s.id, day_number=1, proof_type="fin", filename="x.jpg")
        db.session.add(pr)
        db.session.commit()
        pid, prid, sid, jeton = p.id, pr.id, s.id, s.tracking_token
    ensemble([clic(jeton, ip()) for _ in range(5)] + [lambda: ad[0].post(f"/admin/preuve/{prid}/valider")])
    oublis += un("select count(*) from campaign_clicks where campaign_share_id=:s and is_paid and rewarded_at is null and day_number=1", s=sid)
    oublis += abs(ecart(pid))
verifier("aucun clic payable oublié", oublis == 0, oublis)
reglages()

print("Le même remboursement traité quatre fois au même instant")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        a = compte("annonceur")
        c = campagne(a.id, total_cost=700, status="rejete", is_active=False, validated=False, admin_status="rejected")
        d = RefundRequest(campaign_id=c.id, user_id=a.id, reason="r")
        db.session.add(d)
        db.session.commit()
        aid, did = a.id, d.id
    ensemble([(lambda c: lambda: c.post(f"/admin/remboursements/{did}/traiter", data={"mode": "portefeuille"}))(c) for c in ad])
    trop += abs(un("select wallet_balance from users where id=:u", u=aid) - 700) + abs(ecart(aid))
verifier("700 FCFA rendus une seule fois", trop == 0, trop)

print("Le même retrait refusé quatre fois, pendant que des clics arrivent")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        a, p = compte("annonceur"), compte("partageur")
        w = WithdrawalRequest(user_id=p.id, amount=300, status="pending", payout_channel="MTN Mobile Money", payout_phone="+22901")
        db.session.add(w)
        jetons = [partage(campagne(a.id).id, p.id).tracking_token for _ in range(4)]
        db.session.commit()
        pid, wid = p.id, w.id
    ensemble([(lambda c: lambda: c.post(f"/admin/retraits/{wid}/refuser", data={"admin_note": "motif"}))(c) for c in ad]
             + [clic(j, ip()) for j in jetons])
    trop += abs(un("select wallet_balance from users where id=:u", u=pid) - 304) + abs(ecart(pid))
verifier("300 FCFA rendus une fois, 4 clics gardés", trop == 0, trop)

print("La même campagne validée quatre fois : le parrain n'est payé qu'une fois")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        parrain = compte("partageur")
        a = compte("annonceur", referrer_id=parrain.id)
        c = campagne(a.id, total_cost=1100, validated=False, admin_status="pending_review", is_active=False, status="en_attente")
        db.session.commit()
        pid, cid = parrain.id, c.id
    ensemble([(lambda c: lambda: c.post(f"/admin/validate_campaign/{cid}"))(c) for c in ad])
    trop += abs(un("select count(*) from wallet_transactions where user_id=:u", u=pid) - 1) + abs(ecart(pid))
verifier("un seul gain de parrainage", trop == 0, trop)

print("Deux premières campagnes du même filleul validées au même instant")
trop = 0
for _ in range(TOURS):
    with app.app_context():
        parrain = compte("partageur")
        a = compte("annonceur", referrer_id=parrain.id)
        cids = [campagne(a.id, total_cost=1100, validated=False, admin_status="pending_review", is_active=False, status="en_attente").id
                for _ in range(4)]
        db.session.commit()
        pid = parrain.id
    ensemble([(lambda c, i: lambda: c.post(f"/admin/validate_campaign/{i}"))(c, i) for c, i in zip(ad, cids)])
    trop += abs(un("select count(*) from wallet_transactions where user_id=:u", u=pid) - 1) + abs(ecart(pid))
verifier("un seul gain de parrainage", trop == 0, trop)

print("Huit filleuls inscrits au même instant chez le même parrain")
pertes = 0


def inscrire(parrain_id):
    def f():
        with app.test_request_context("/"):
            u = compte("partageur", referrer_id=parrain_id)
            main.crediter_parrainage_partageur(db.session.get(User, parrain_id), u, "1.2.3.4")
            db.session.commit()
    return f


for _ in range(TOURS):
    with app.app_context():
        pid = compte("partageur").id
        db.session.commit()
    ensemble([inscrire(pid) for _ in range(8)])
    pertes += abs(un("select wallet_balance from users where id=:u", u=pid) - 1600) + abs(ecart(pid))
verifier("8 x 200 FCFA", pertes == 0, pertes)

print("Clics annulés (signalement) pendant que d'autres arrivent")
ecarts = 0
for _ in range(TOURS):
    with app.app_context():
        a, p = compte("annonceur"), compte("partageur", 10.0)
        c = campagne(a.id, whatsapp_views=10, views_today=10, current_day_number=1, last_quota_date=MAINTENANT.date())
        s = partage(c.id, p.id)
        for _i in range(10):
            db.session.add(CampaignClick(campaign_share_id=s.id, link_type="whatsapp", ip=ip(), user_agent="m", is_paid=True,
                                         day_number=1, rewarded_at=MAINTENANT, clicked_at=MAINTENANT - timedelta(hours=1)))
        g = SignalementPartageur(campaign_share_id=s.id, annonceur_id=a.id, motif="m")
        db.session.add(g)
        autres = [partage(c.id, compte("partageur").id).tracking_token for _ in range(6)]
        db.session.commit()
        pid, cid, gid = p.id, c.id, g.id
    ensemble([lambda: ad[0].post(f"/admin/signalements/{gid}/annuler", data={"reprendre_gains": "1"})] + [clic(j, ip()) for j in autres])
    ecarts += abs(ecart(pid)) + abs(un("select wallet_balance from users where id=:u", u=pid))
    ecarts += abs(6 - un("select whatsapp_views from campaigns where id=:c", c=cid))
verifier("compteur et solde exacts", ecarts == 0, ecarts)

print("Exigence de preuve coupée pendant que des clics arrivent")
ecarts = 0
for _ in range(TOURS):
    reglages(exiger_preuve_partage=True)
    with app.app_context():
        a, p = compte("annonceur"), compte("partageur")
        ss = [partage(campagne(a.id).id, p.id) for _ in range(5)]
        for s in ss:
            for _i in range(5):
                db.session.add(CampaignClick(campaign_share_id=s.id, link_type="whatsapp", ip=ip(), user_agent="m", is_paid=True, day_number=1))
        jetons, pid = [s.tracking_token for s in ss], p.id
        db.session.commit()
    ensemble([lambda: ad[0].post("/admin/toggle-preuve-partage")] + [clic(j, ip()) for j in jetons])
    ecarts += abs(ecart(pid)) + abs(un("select count(*) from wallet_transactions where user_id=:u", u=pid) - 30)
verifier("30 clics crédités une fois chacun", ecarts == 0, ecarts)
reglages()

print("Tout en même temps (recherche de blocages)")
probleme = []
for _ in range(TOURS):
    with app.app_context():
        a, p1, p2 = compte("annonceur", 500.0), compte("partageur", 1000.0), compte("partageur", 1000.0)
        c1, c2 = campagne(a.id), campagne(a.id)
        s = {(c.id, p.id): partage(c.id, p.id) for c in (c1, c2) for p in (p1, p2)}
        for x in s.values():
            for _i in range(3):
                db.session.add(CampaignClick(campaign_share_id=x.id, link_type="whatsapp", ip=ip(), user_agent="m", is_paid=True,
                                             day_number=1, rewarded_at=MAINTENANT))
        gs, ws = [], []
        for k in ((c1.id, p1.id), (c2.id, p2.id)):
            g = SignalementPartageur(campaign_share_id=s[k].id, annonceur_id=a.id, motif="m")
            db.session.add(g)
            gs.append(g)
        for p in (p1, p2):
            w = WithdrawalRequest(user_id=p.id, amount=50, status="pending", payout_channel="MTN Mobile Money", payout_phone="+22901")
            db.session.add(w)
            ws.append(w)
        db.session.commit()
        uids, jetons = [a.id, p1.id, p2.id], [x.tracking_token for x in s.values()]
        gids, wids = [g.id for g in gs], [w.id for w in ws]
    probleme += ensemble(
        [(lambda i: lambda: ad[0].post(f"/admin/signalements/{i}/annuler", data={"reprendre_gains": "1"}))(gids[0]),
         (lambda i: lambda: ad[1].post(f"/admin/signalements/{i}/annuler", data={"reprendre_gains": "1"}))(gids[1]),
         (lambda i: lambda: ad[2].post(f"/admin/retraits/{i}/refuser", data={"admin_note": "m"}))(wids[0]),
         (lambda i: lambda: ad[3].post(f"/admin/retraits/{i}/refuser", data={"admin_note": "m"}))(wids[1])]
        + [clic(j, ip()) for j in jetons * 2])
    probleme += [e for e in (ecart(u) for u in uids) if e]
    probleme += [x for x in [un("select count(*) from signalements_partageur where id = any(:g) and statut='en_attente'", g=gids),
                             un("select count(*) from withdrawal_requests where id = any(:g) and status='pending'", g=wids)] if x]
verifier("soldes exacts, aucune opération perdue ni bloquée", not probleme, probleme)

blocages = un("select deadlocks from pg_stat_database where datname = current_database()")
verifier("aucun interblocage PostgreSQL", blocages == 0, blocages)

print("=" * 60)
print(f"RESULTAT SIMULTANE : {R['ok']} reussis, {R['ko']} echoues")
sys.stdout.flush()
os._exit(1 if R["ko"] else 0)
