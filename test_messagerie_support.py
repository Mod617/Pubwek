# -*- coding: utf-8 -*-
"""Messagerie support : réponses depuis support@pubwek.com, emails reçus par
le webhook Resend, fils de conversation, spam et piège à robots.

A lancer sur une base JETABLE, hors du dossier du projet (voir les autres
suites) : ENV=development SECRET_KEY=x DATABASE_URL=sqlite:///t.db
ADMIN_EMAIL=... ADMIN_PASSWORD=... python test_messagerie_support.py
"""
import base64
import hashlib
import hmac
import json
import os
import sys
import time

import main
from main import app, db
from models import ContactMessage, ContactEchange, Notification

app.config["WTF_CSRF_ENABLED"] = False
app.config["RESEND_API_KEY"] = ""  # pas d'envoi réel pendant les tests
main.limiter.enabled = False
SECRET = "whsec_" + base64.b64encode(b"cle-de-test-pubwek-support").decode()
R = {"ok": 0, "ko": 0}
EMAILS = {}  # email_id -> contenu renvoyé par la fausse API Resend


def verifier(nom, condition, detail=""):
    R["ok" if condition else "ko"] += 1
    print(f"  {'OK   ' if condition else 'ECHEC'} {nom} {'' if condition else detail}")


def client_admin():
    c = app.test_client()
    c.post("/login", data={"email": os.environ["ADMIN_EMAIL"], "password": os.environ["ADMIN_PASSWORD"]})
    return c


META = {"e7": {"from": "moussa@client.test", "subject": "Besoin d'aide", "message_id": "<e7@mail.test>"}}


def webhook(email_id, signer=True, horodatage=None, evenement="email.received"):
    corps = json.dumps({"type": evenement, "data": dict(email_id=email_id, **META.get(email_id, {}))}).encode()
    sid, ts = f"msg_{email_id}", str(int(horodatage or time.time()))
    cle = base64.b64decode(SECRET.split("_", 1)[1])
    sig = base64.b64encode(hmac.new(cle, f"{sid}.{ts}.".encode() + corps, hashlib.sha256).digest()).decode()
    entetes = {"svix-id": sid, "svix-timestamp": ts, "svix-signature": f"v1,{sig}" if signer else "v1,faux"}
    return app.test_client().post("/webhooks/resend-inbound", data=corps, headers=entetes,
                                  content_type="application/json")


def recu(email_id, expediteur, objet, texte, **extra):
    EMAILS[email_id] = dict(dict(id=email_id, subject=objet, text=texte, html="", headers={},
                                 message_id=f"<{email_id}@mail.test>", **{"from": expediteur}), **extra)


def main_tests():
    with app.app_context():
        app.config["RESEND_WEBHOOK_SECRET"] = SECRET
        main.lire_email_recu_resend = lambda email_id: EMAILS[email_id]

        print("Formulaire de contact")
        c = app.test_client()
        c.post("/contact", data=dict(name="Robot", email="robot@spam.test", message="Gagnez $$$", site_web="http://x"))
        verifier("piège à robots : rien enregistré", ContactMessage.query.filter_by(email="robot@spam.test").count() == 0)
        c.post("/contact", data=dict(name="Awa", email="Awa@Client.test", subject="Retrait bloqué", message="Mon retrait ne passe pas."))
        conv = ContactMessage.query.filter_by(email="Awa@Client.test").first()
        verifier("message humain enregistré", conv is not None and conv.status == "nouveau")
        page = c.get("/contact").get_data(as_text=True)
        verifier("le site affiche l'adresse du support", "support@pubwek.com" in page and "pubwek1@gmail.com" not in page)

        print("Réponses de l'admin")
        admin = client_admin()
        admin.post(f"/admin/contacts/{conv.id}/repondre", data={"reply_message": "Bonjour, on regarde."})
        admin.post(f"/admin/contacts/{conv.id}/repondre", data={"reply_message": "C'est réglé."})
        db.session.refresh(conv)
        verifier("deux réponses possibles dans le même fil",
                 [e.sens for e in conv.echanges] == ["admin", "admin"] and conv.status == "traite")
        email = main.construire_email_reponse_support(conv.echanges[0])
        verifier("envoyé depuis support@pubwek.com", email["from"] == "Support Pubwek <support@pubwek.com>"
                 and email["reply_to"] == "support@pubwek.com", email)
        verifier("repère de conversation dans l'objet", email["subject"] == f"Re: Retrait bloqué [#{conv.id}]", email["subject"])
        verifier("pas d'en-tête de fil sans email reçu", "headers" not in email)

        print("Webhook Resend : sécurité")
        app.config["RESEND_API_KEY"] = "re_test"  # requis par le webhook (la lecture est simulée)
        recu("e1", "Awa K. <awa@client.test>", f"Re: Retrait bloqué [#{conv.id}]",
             "Merci, ça marche !\n\nLe jeu. 18 déc. 2026 à 10:00, Support Pubwek <support@pubwek.com> a\nécrit :\n> C'est réglé.")
        verifier("signature absente ou fausse : refusé (401)", webhook("e1", signer=False).status_code == 401)
        verifier("vieux webhook (rejeu) : refusé (401)", webhook("e1", horodatage=time.time() - 3600).status_code == 401)
        verifier("autre événement : ignoré", webhook("e1", evenement="email.sent").status_code == 200
                 and ContactEchange.query.filter_by(resend_email_id="e1").count() == 0)

        print("Webhook Resend : réponse du client")
        notifs_avant = Notification.query.count()
        verifier("webhook signé accepté", webhook("e1").status_code == 200)
        db.session.refresh(conv)
        dernier = conv.echanges[-1]
        verifier("réponse rangée dans le bon fil", dernier.sens == "client" and dernier.corps == "Merci, ça marche !", dernier.corps)
        verifier("conversation repassée en « Sans réponse »", conv.status == "nouveau")
        verifier("admins notifiés", Notification.query.count() > notifs_avant)
        webhook("e1")
        verifier("même webhook renvoyé : pas de doublon", ContactEchange.query.filter_by(resend_email_id="e1").count() == 1)
        email = main.construire_email_reponse_support(conv.echanges[0])
        verifier("notre réponse suit le fil du client", email.get("headers", {}).get("In-Reply-To") == "<e1@mail.test>", email.get("headers"))

        print("Webhook Resend : nouveaux emails")
        recu("e2", "Koffi <koffi@client.test>", "Question annonceur", "Bonjour, comment payer par carte ?")
        webhook("e2")
        nouveau = ContactMessage.query.filter_by(resend_email_id="e2").first()
        verifier("email direct : nouvelle conversation", nouveau is not None and nouveau.origine == "email"
                 and nouveau.name == "Koffi" and nouveau.email == "koffi@client.test")
        recu("e3", "pirate@mechant.test", f"Re: [#{conv.id}]", "Je m'invite dans la conversation")
        webhook("e3")
        verifier("faux repère d'un autre expéditeur : pas rattaché",
                 ContactEchange.query.filter_by(resend_email_id="e3").count() == 0
                 and ContactMessage.query.filter_by(resend_email_id="e3").count() == 1)
        recu("e4", "awa@client.test", "Absent", "Je suis en congé", headers={"Auto-Submitted": "auto-replied"})
        webhook("e4")
        verifier("réponse automatique ignorée", ContactEchange.query.filter_by(resend_email_id="e4").count() == 0)
        recu("e5", "noreply@pubwek.com", "Boucle", "x")
        webhook("e5")
        verifier("email de notre propre domaine ignoré", ContactMessage.query.filter_by(resend_email_id="e5").count() == 0)

        print("Contenu illisible chez Resend")
        def refus(email_id):
            raise RuntimeError('Resend 401 : {"message":"This API key is restricted to only send emails"}')
        main.lire_email_recu_resend = refus
        reponse = webhook("e7")  # les métadonnées viennent du webhook lui-même
        main.lire_email_recu_resend = lambda email_id: EMAILS[email_id]
        secours = ContactMessage.query.filter_by(resend_email_id="e7").first()
        verifier("l'email arrive quand même dans Pubwek", reponse.status_code == 200 and secours is not None
                 and secours.email == "moussa@client.test" and secours.subject == "Besoin d'aide", reponse.status_code)
        verifier("la raison s'affiche pour l'admin", secours is not None and "restricted to only send" in secours.message)

        print("Spam")
        spam = ContactMessage.query.filter_by(resend_email_id="e3").first()
        admin.post(f"/admin/contacts/{spam.id}/spam")
        db.session.refresh(spam)
        verifier("classé spam et archivé", spam.status == "spam" and spam.archive_le is not None)
        notifs_avant = Notification.query.count()
        recu("e6", "pirate@mechant.test", f"Re: [#{spam.id}]", "Encore moi")
        webhook("e6")
        db.session.refresh(spam)
        verifier("spam suivant : reste archivé, sans notification",
                 spam.archive_le is not None and Notification.query.count() == notifs_avant)

        print("Page admin")
        page = admin.get("/admin/contacts").get_data(as_text=True)
        verifier("le fil s'affiche", "Merci, ça marche !" in page and "C&#39;est réglé." in page and "Reçu par email" in page)

        print("Réparation des emails reçus sans contenu")
        recu("e7", "moussa@client.test", "Besoin d'aide", "Mon retrait est bloqué depuis hier.")
        admin.get("/admin/contacts")
        db.session.refresh(secours)
        verifier("le vrai texte remplace le message de secours",
                 secours.message == "Mon retrait est bloqué depuis hier.", secours.message)

        print("Nettoyage du corps")
        texte = main.nettoyer_corps_email("Oui merci\r\n\r\nOn Thu, Dec 18, 2026 Support <support@pubwek.com> wrote:\r\n> avant")
        verifier("citation anglaise coupée", texte == "Oui merci", texte)
        texte = main.nettoyer_corps_email("", "<p>Bonjour <b>Pubwek</b></p><script>alert(1)</script>")
        verifier("HTML seul : texte propre sans script", "Bonjour Pubwek" in texte and "<" not in texte, texte)

    print(f"\n{R['ok']} OK, {R['ko']} échec(s)")
    sys.exit(1 if R["ko"] else 0)


if __name__ == "__main__":
    main_tests()
