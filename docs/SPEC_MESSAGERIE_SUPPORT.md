# Messagerie support (support@pubwek.com) — implémentée

**Statut :** codée et testée. Il reste à faire les réglages Resend et serveur (section 3).

## 1. Le problème de départ

| # | Avant | Maintenant |
|---|---|---|
| 1 | Les réponses partaient de `noreply@pubwek.com`. | Elles partent de « Support Pubwek <support@pubwek.com> ». |
| 2 | Quand le client répondait, son email arrivait dans `pubwek1@gmail.com`. | Sa réponse revient dans Pubwek, dans le même fil, et les admins reçoivent une notification. |
| 3 | Une seule réponse possible par message. | Autant de réponses que nécessaire. |
| 4 | Un email écrit directement à une adresse `@pubwek.com` n'arrivait nulle part. | Il ouvre une nouvelle conversation dans `/admin/contacts`. |
| 5 | Le site affichait l'adresse Gmail. | Le site affiche `SUPPORT_EMAIL` (`support@pubwek.com` par défaut). |
| 6 | Les spams arrivaient tels quels. | Le formulaire a un piège à robots, et l'admin a un bouton « Spam ». |

## 2. Ce qui a changé dans le code

- **`models.py`**
  - Nouveau modèle `ContactEchange` : un message d'un fil de conversation, de sens `client` ou `admin`.
  - Nouvelles colonnes sur `ContactMessage` : `origine`, `resend_email_id`, `message_id_email`.
  - Les colonnes sont ajoutées au démarrage, comme les autres migrations légères. La table `contact_echanges` est créée par `db.create_all()`.
- **`config.py`** : nouvelles variables `SUPPORT_EMAIL` et `RESEND_WEBHOOK_SECRET`.
- **`main.py`**
  - `repondre_message_contact` : accepte plusieurs réponses. Chaque réponse devient un `ContactEchange`.
  - `construire_email_reponse_support` :
    - expéditeur `support@` et `reply_to` sur la même adresse ;
    - objet `Re: <objet> [#id]` ;
    - en-têtes `In-Reply-To` et `References` pour que la réponse reste dans le fil chez le client.
  - Nouvelle route `POST /webhooks/resend-inbound` :
    - vérifie la signature Svix (`svix-id`, `svix-timestamp`, `svix-signature`) et refuse tout webhook de plus de 5 minutes ;
    - relit le contenu de l'email par `GET /emails/receiving/<id>` ;
    - rattache l'email à sa conversation grâce au repère `[#id]`, seulement si l'expéditeur est le bon. Sinon, elle prend la dernière conversation de la même adresse dans les 60 jours. Sinon, elle crée une nouvelle conversation ;
    - coupe la citation des emails précédents ;
    - ignore les doublons, les réponses automatiques (`Auto-Submitted`) et les emails venant du domaine Pubwek lui-même.
  - Nouvelle action admin « spam » : la conversation est archivée, et les emails suivants du même fil restent archivés sans notifier les admins.
  - Formulaire `/contact` : un champ invisible `site_web` sert de piège à robots.
- **`templates/admin_contacts.html`** : chaque message s'affiche en fil de conversation (client à gauche, Pubwek à droite), avec un bouton « Spam ».
- **Pages contact, CGU, confidentialité, mentions légales et `base_v2`** : l'adresse affichée vient maintenant de `{{ config.SUPPORT_EMAIL }}`.
- **`static/css/pubwek.css`** : recompilé (`npm run build:css`).
- **`test_messagerie_support.py`** : 25 vérifications.

## 3. Mise en service (dans cet ordre)

1. **Resend → Domains → pubwek.com** : activer **Receiving**, puis ajouter chez l'hébergeur DNS l'enregistrement **MX** indiqué par Resend. S'il existe déjà un MX sur `pubwek.com`, utiliser un sous-domaine et changer `SUPPORT_EMAIL` en conséquence.
2. **Resend → Webhooks** : ajouter `https://pubwek.com/webhooks/resend-inbound` avec l'événement `email.received`, puis copier le **signing secret** (`whsec_…`).
3. **Railway → Variables** :
   - ajouter `RESEND_WEBHOOK_SECRET` avec ce secret ;
   - ajouter `SUPPORT_EMAIL`, mais seulement si l'adresse n'est pas `support@pubwek.com`.
4. **Déployer.**
5. **Tester :**
   - envoyer un email depuis un téléphone à `support@pubwek.com` : il doit apparaître dans `/admin/contacts` ;
   - y répondre depuis Pubwek, puis répondre à cette réponse depuis le téléphone : la réponse doit revenir dans le même fil.

Tant que l'étape 1 n'est pas faite, les réponses partent bien de `support@pubwek.com`, mais les réponses des clients ne peuvent pas encore revenir. Il faut donc faire l'étape 1 avant de déployer, ou juste après.

## 4. Lancer les tests

Lancer depuis un dossier jetable, hors du projet :

    ENV=development SECRET_KEY=x DATABASE_URL=sqlite:///t.db ADMIN_EMAIL=admin@pubwek-test.com \
    ADMIN_PASSWORD='TestAdmin123!' PYTHONPATH=/chemin/vers/Pubwek python3 /chemin/vers/Pubwek/test_messagerie_support.py

Résultat obtenu :
- `test_messagerie_support.py` : 25/25 ;
- non-régression : `test_correctifs_audit.py` 46/46, `test_e2e_flux.py` 22/22, `test_classement.py` 136/136.

## Références Resend

- https://resend.com/docs/webhooks/emails/received
- https://resend.com/docs/api-reference/emails/retrieve-received-email
- https://resend.com/docs/dashboard/receiving/create-receiving-webhook
- https://resend.com/docs/dashboard/webhooks/verify-webhooks-requests
