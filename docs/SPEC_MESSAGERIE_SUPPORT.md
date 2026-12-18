# Spécification — Messagerie support professionnelle (support@pubwek.com)

Destinataire : le développeur de Pubwek.
But : écrire aux utilisateurs **et recevoir leurs réponses** depuis Pubwek, avec une adresse `@pubwek.com`, sans passer par Gmail.

## 1. Ce qui existe déjà (vérifié dans `main.py` et `models.py` sur `main`)

- Le formulaire `/contact` enregistre chaque message dans `ContactMessage` et prévient les admins. Il envoie aussi une copie à `pubwek1@gmail.com`.
- Dans `/admin/contacts`, l'admin peut déjà répondre. La réponse part par Resend : les lignes « Re: … » visibles dans le tableau de bord Resend viennent de là.

## 2. Ce qui ne va pas

| # | Problème | Où |
|---|---|---|
| 1 | La réponse part de `noreply@pubwek.com` : l'adresse dit au client « ne réponds pas ». | `envoyer_email_reponse_contact_async` |
| 2 | `reply_to` vaut `pubwek1@gmail.com` : quand le client répond, son email arrive dans Gmail, et la suite de la conversation se fait dans Gmail. | idem |
| 3 | Une seule réponse possible par message : dès que le statut passe à `traite`, Pubwek refuse d'en envoyer une autre. Impossible de tenir une vraie conversation. | `repondre_message_contact` |
| 4 | Un email envoyé directement à une adresse `@pubwek.com` n'arrive nulle part dans Pubwek. | rien n'existe |
| 5 | Le site affiche `pubwek1@gmail.com` comme contact officiel. | `contact.html`, `cgu.html`, `confidentialite.html`, `_blocs/legal.html`, `base_v2.html` |
| 6 | L'admin répond aussi aux spams du formulaire (ex. « Read the news and vector toward $50,000,000 », renvoyé en erreur par Resend). | `/admin/contacts` |

## 3. Solution

### Étape A — Réglages Resend (à faire par le propriétaire, sans code)

1. Dans le tableau de bord Resend, ouvrir **Domains → pubwek.com**, puis activer **Receiving**. Ajouter chez l'hébergeur DNS l'enregistrement **MX** indiqué par Resend.
   - Si `pubwek.com` a déjà une boîte mail (MX existant), ne pas l'écraser : utiliser un sous-domaine, par exemple `support.pubwek.com`.
2. Dans **Webhooks**, créer un webhook vers `https://pubwek.com/webhooks/resend-inbound` avec l'événement `email.received`. Copier le **signing secret**.
3. Sur le serveur, ajouter la variable d'environnement `RESEND_WEBHOOK_SECRET` avec ce secret.

### Étape B — Envoi depuis la bonne adresse (petit changement)

- Ajouter dans la configuration `SUPPORT_EMAIL = "support@pubwek.com"`.
- Dans `envoyer_email_reponse_contact_async` :
  - `from` : `"Support Pubwek <support@pubwek.com>"`.
  - `reply_to` : `support@pubwek.com`.
  - Ajouter les en-têtes `In-Reply-To` et `References` avec le `Message-ID` du dernier email reçu du client. Le client voit alors une seule conversation dans sa boîte mail.
- Garder `noreply@` uniquement pour les emails automatiques, comme la réinitialisation de mot de passe.

### Étape C — Recevoir les réponses dans Pubwek

1. **Nouveau modèle `ContactEchange`.** C'est un message dans une conversation :
   - `id` ;
   - `contact_message_id` (FK vers `ContactMessage`) ;
   - `sens` : `client` ou `admin` ;
   - `corps` ;
   - `message_id_email` (en-tête Message-ID) ;
   - `admin_id` (nullable) ;
   - `created_at`.

   Le premier message du formulaire et la première réponse admin existants sont repris comme les deux premiers échanges.
2. **Nouvelle route `POST /webhooks/resend-inbound`**, sans CSRF et avec un rate-limit, comme `/webhooks/fedapay` :
   - Vérifier la signature Svix (en-têtes `svix-id`, `svix-timestamp`, `svix-signature`) avec `RESEND_WEBHOOK_SECRET`. Refuser si elle est invalide ou trop ancienne (plus de 5 minutes).
   - Le webhook ne contient que des métadonnées. Récupérer le contenu avec `GET https://api.resend.com/emails/receiving/{email_id}` : texte, HTML et en-têtes.
   - Retrouver la conversation, dans cet ordre :
     1. `In-Reply-To` / `References` comparé aux `message_id_email` connus ;
     2. sinon, le dernier `ContactMessage` non archivé du même expéditeur ;
     3. sinon, créer un nouveau `ContactMessage`. Un email écrit directement à `support@` devient ainsi un nouveau message.
   - Nettoyer le corps : garder le texte brut, couper la citation de l'email précédent (lignes `>` et bloc « Le … a écrit : »), puis passer par `bleach.clean`.
   - Remettre la conversation au statut `nouveau` et prévenir les admins avec `notifier_admins_avec_permission("gerer_contacts", …)`, comme pour le formulaire.
   - Rendre la route idempotente : ignorer un `email_id` déjà traité.
3. **Modifier `repondre_message_contact`.** Autoriser plusieurs réponses : supprimer le blocage `status == "traite"`. Chaque réponse crée un `ContactEchange` de sens `admin`.
4. **Modifier `/admin/contacts`.** Afficher chaque conversation sous forme de fil : bulles client à gauche, admin à droite, avec la date. Ajouter le champ « Répondre » en bas du fil.

### Étape D — Finitions

- Remplacer `pubwek1@gmail.com` par `support@pubwek.com` dans les pages listées au problème 5.
- La notification interne envoyée à Gmail devient facultative. Si on la garde, l'envoyer avec `reply_to: support@pubwek.com` pour que toute réponse revienne dans Pubwek.
- Ajouter un bouton « Spam » dans `/admin/contacts` qui archive le message sans y répondre. Ajouter un champ caché anti-robot (honeypot) dans `contact.html`.

## 4. Tests à faire

1. Envoyer un message par le formulaire, y répondre depuis l'admin. L'email doit arriver de `support@pubwek.com`.
2. Répondre à cet email depuis Gmail. La réponse doit apparaître dans le même fil de `/admin/contacts` en moins d'une minute, et les admins doivent recevoir une notification.
3. Envoyer un email directement à `support@pubwek.com`. Un nouveau message doit apparaître dans `/admin/contacts`.
4. Envoyer un faux webhook sans signature : la route doit répondre 401.
5. Rejouer le même webhook : aucun doublon ne doit être créé.

## Références Resend

- Événement `email.received` : https://resend.com/docs/webhooks/emails/received
- Récupérer un email reçu : https://resend.com/docs/api-reference/emails/retrieve-received-email
- Créer un webhook de réception : https://resend.com/docs/dashboard/receiving/create-receiving-webhook
