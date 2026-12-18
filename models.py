import secrets
import hashlib
import uuid

from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin
from datetime import datetime, timedelta
from sqlalchemy import Index, UniqueConstraint, CheckConstraint

db = SQLAlchemy()

# =========================================================================
# 🌐 NOUVEAUX MODÈLES DE CLUSTERING ET DE RÉSIDU RÉSEAU (ANTI-FERMES & BOTNETS)
# =========================================================================

class DeviceCluster(db.Model):
    """
    Regroupement algorithmique d'appareils partageant des caractéristiques 
    identiques ou fortement corrélées (ex: Canvas Hash identique mais Fingerprint variable).
    """
    __tablename__ = "device_clusters"

    id = db.Column(db.Integer, primary_key=True)
    cluster_name = db.Column(db.String(100), nullable=True)
    cluster_hash = db.Column(db.String(64), unique=True, index=True, nullable=False)
    risk_score = db.Column(db.Float, default=0.0, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relations
    devices = db.relationship("Device", backref="cluster", lazy=True)


# =========================================================================
# 📬 MESSAGES DE CONTACT (formulaire public "Nous contacter")
# =========================================================================

class ContactMessage(db.Model):
    """
    Message envoyé via le formulaire public de contact (visiteurs, annonceurs
    ou partageurs). Stocké en base pour ne jamais perdre un message même en
    cas de souci d'envoi d'email — l'email via Resend n'est qu'une notification.

    La réponse de l'admin est envoyée ET conservée ici : historique complet
    de l'échange consultable directement depuis Pubwek, sans dépendre d'une
    boîte mail externe.
    """
    __tablename__ = "contact_messages"

    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(120), nullable=False, index=True)
    subject = db.Column(db.String(200), nullable=True)
    message = db.Column(db.Text, nullable=False)

    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)

    ip = db.Column(db.String(45), nullable=True)  # traçabilité / anti-spam

    # "nouveau" (en attente de réponse) | "traite" (réponse envoyée)
    status = db.Column(db.String(20), default="nouveau", nullable=False, index=True)

    # Réponse envoyée par l'admin, conservée pour historique
    admin_reply = db.Column(db.Text, nullable=True)
    replied_at = db.Column(db.DateTime, nullable=True)
    replied_by_admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    # Rangé par un admin (répondu ailleurs, spam, sans suite) : sort des listes
    # « Nouveaux » et « Traités » sans rien perdre. Vide = non archivé.
    archive_le = db.Column(db.DateTime, nullable=True, index=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    # 🆕 D'où vient la conversation : "formulaire" (page /contact) ou
    # "email" (email écrit directement à support@pubwek.com, reçu par Resend).
    origine = db.Column(db.String(20), default="formulaire", nullable=True)
    # Identifiant Resend de l'email reçu qui a ouvert la conversation (évite
    # les doublons si Resend renvoie le même webhook) et son en-tête Message-ID
    # (sert à rattacher notre réponse au bon fil dans la boîte du client).
    resend_email_id = db.Column(db.String(100), nullable=True, index=True)
    message_id_email = db.Column(db.String(255), nullable=True)

    user = db.relationship("User", foreign_keys=[user_id])
    replied_by = db.relationship("User", foreign_keys=[replied_by_admin_id])
    echanges = db.relationship("ContactEchange", backref="conversation", lazy=True,
                               order_by="ContactEchange.created_at", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<ContactMessage #{self.id} {self.email} status={self.status}>"


class ContactEchange(db.Model):
    """
    🆕 Un message dans une conversation de support, après le message initial
    (ContactMessage.message) : réponse de l'admin envoyée depuis Pubwek, ou
    réponse du client reçue par email sur support@pubwek.com (webhook Resend).
    Toute la conversation reste ainsi dans Pubwek, sans passer par Gmail.
    """
    __tablename__ = "contact_echanges"

    id = db.Column(db.Integer, primary_key=True)
    contact_message_id = db.Column(db.Integer, db.ForeignKey("contact_messages.id"), nullable=False, index=True)

    # "client" (reçu par email) | "admin" (envoyé depuis /admin/contacts)
    sens = db.Column(db.String(10), nullable=False)
    corps = db.Column(db.Text, nullable=False)

    admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    # Email reçu : identifiant Resend (anti-doublon) et en-tête Message-ID
    resend_email_id = db.Column(db.String(100), nullable=True, unique=True)
    message_id_email = db.Column(db.String(255), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    admin = db.relationship("User", foreign_keys=[admin_id])

    def __repr__(self):
        return f"<ContactEchange #{self.id} conv={self.contact_message_id} {self.sens}>"


class AccountDeletionRequest(db.Model):
    """
    Demande de suppression de compte soumise par un annonceur ou un partageur.

    Comme sur les grandes plateformes (TikTok, Facebook...), la suppression
    n'est jamais immédiate : l'administration examine le motif et, si elle
    l'approuve, DÉSACTIVE le compte (User.is_disabled=True) plutôt que de le
    supprimer réellement — aucune donnée n'est perdue, et le compte reste
    réactivable par un admin en cas d'erreur ou de changement d'avis.
    """
    __tablename__ = "account_deletion_requests"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    reason = db.Column(db.Text, nullable=False)  # Motif fourni par l'utilisateur

    # "pending" (en attente) | "approved" (compte désactivé) | "rejected" (refusée, compte inchangé)
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)

    admin_notes = db.Column(db.Text, nullable=True)  # Motif de refus, ou note libre de l'admin
    processed_by_admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    processed_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("deletion_requests", lazy=True, cascade="all, delete-orphan")
    )
    processed_by = db.relationship("User", foreign_keys=[processed_by_admin_id])

    def __repr__(self):
        return f"<AccountDeletionRequest user_id={self.user_id} status={self.status}>"


class NetworkCluster(db.Model):
    """
    Regroupement d'adresses IP suspectées d'appartenir à la même entité d'attaque 
    (ex: Blocs CIDR /24, même ASN frauduleux, infrastructures coordonnées).
    """
    __tablename__ = "network_clusters"

    id = db.Column(db.Integer, primary_key=True)
    cluster_name = db.Column(db.String(100), nullable=True)
    cluster_hash = db.Column(db.String(64), unique=True, index=True, nullable=False)
    risk_score = db.Column(db.Float, default=0.0, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relations
    ip_addresses = db.relationship("IPAddress", backref="network_cluster", lazy=True)


# =========================================================================
# 🌍 MODÈLE DE NORMALISATION ET RENSEIGNEMENT IP (INTÉGRES ET INDEXÉS)
# =========================================================================

class IPAddress(db.Model):
    """
    Base de connaissances normalisée des adresses IP. Évite la redondance textuelle,
    optimise les jointures et stocke les indicateurs Cyber/Threat Intelligence.
    """
    __tablename__ = "ip_addresses"

    id = db.Column(db.Integer, primary_key=True)
    ip = db.Column(db.String(45), unique=True, index=True, nullable=False)  # Supporte IPv4 et IPv6
    network_cluster_id = db.Column(db.Integer, db.ForeignKey("network_clusters.id"), nullable=True)

    # Données de géolocalisation
    country = db.Column(db.String(100), nullable=True, index=True)
    country_code = db.Column(db.String(10), nullable=True, index=True)
    continent = db.Column(db.String(50), nullable=True)
    region = db.Column(db.String(100), nullable=True)
    city = db.Column(db.String(100), nullable=True)
    postal_code = db.Column(db.String(20), nullable=True)
    latitude = db.Column(db.Float, nullable=True)
    longitude = db.Column(db.Float, nullable=True)

    # Métadonnées réseau & ASN
    timezone = db.Column(db.String(100), nullable=True)
    timezone_offset = db.Column(db.Integer, nullable=True)
    isp = db.Column(db.String(150), nullable=True, index=True)
    organization = db.Column(db.String(150), nullable=True)
    asn = db.Column(db.Integer, nullable=True, index=True)
    reverse_dns = db.Column(db.String(255), nullable=True)

    # Indicateurs avancés Anti-Fraude (Proxy, VPN, Datacenter, Tor)
    hosting = db.Column(db.Boolean, default=False, index=True)
    mobile = db.Column(db.Boolean, default=False, index=True)
    proxy = db.Column(db.Boolean, default=False, index=True)
    vpn = db.Column(db.Boolean, default=False, index=True)
    tor = db.Column(db.Boolean, default=False, index=True)
    relay = db.Column(db.Boolean, default=False, index=True)

    # Notation du risque et contrôle d'accès
    risk_score = db.Column(db.Float, default=0.0, index=True)
    blocked = db.Column(db.Boolean, default=False, index=True)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relations
    views = db.relationship("View", backref="ip_relation", lazy=True)
    user_sessions = db.relationship("UserSession", backref="ip_relation", lazy=True)

import uuid as uuidlib

class DocumentCertification(db.Model):
    """Preuve d'authenticité d'un document PDF généré par la plateforme.

    Chaque PDF émis (retraits, transactions...) a une ligne ici, créée au
    moment de la génération. L'UUID est imprimé sur le PDF (QR code + code
    court) et permet à quiconque de vérifier les données réelles du document
    sur /verifier/<uuid>, indépendamment du contenu du fichier PDF lui-même.
    """
    __tablename__ = "document_certifications"

    id = db.Column(db.Integer, primary_key=True)
    doc_uuid = db.Column(db.String(36), unique=True, nullable=False, index=True,
                          default=lambda: str(uuidlib.uuid4()))
    doc_type = db.Column(db.String(50), nullable=False)   # "retraits" ou "transactions"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    # Données figées au moment de la génération (jamais modifiées après coup)
    montant_reference = db.Column(db.Float, nullable=False)
    nb_lignes = db.Column(db.Integer, nullable=False)

    # Empreinte HMAC calculée sur les champs ci-dessus : détecte toute
    # altération de CETTE ligne elle-même (pas seulement du PDF).
    signature = db.Column(db.String(64), nullable=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship("User")


# =========================================================================
# 🧍 MODÈLES MÉTIERS ET SESSIONS UTILISATEURS
# =========================================================================

# Sans 0/O, 1/I/L : le code se lit et se dicte sans erreur.
ALPHABET_CODE = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def nouveau_code_public():
    return "PW-" + "".join(secrets.choice(ALPHABET_CODE) for _ in range(6))


def masquer_pseudo(pseudo):
    """« jean.dupont482 » -> « je…482 » : assez pour reconnaître un message déjà
    reçu, pas assez pour retrouver l'adresse e-mail."""
    pseudo = pseudo or ""
    if len(pseudo) < 4:
        return "…"
    return (pseudo[:2] if len(pseudo) >= 8 else "") + "…" + pseudo[-3:]


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False)  # "annonceur", "partageur", "admin" ou "sous_admin"
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # --- NOUVEAU CHAMP : ACCEPTATION DES CGU & APDP BÉNIN ---
    has_accepted_terms = db.Column(db.Boolean, default=False)

    # --- NOUVEAUX CHAMPS POUR LE PARRAINAGE ---
    referrer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)  # Qui a parrainé cet utilisateur
    has_launched_first_campaign = db.Column(db.Boolean, default=False)  # True dès que la 1ère campagne est payée/validée

    # --- CHAMPS PRO & DESIGN STYLE FACEBOOK ---
    company_name = db.Column(db.String(150), nullable=True)
    profile_picture = db.Column(db.String(255), nullable=True, default="default_profile.png") 
    cover_photo = db.Column(db.String(255), nullable=True, default="default_cover.png")
    bio = db.Column(db.String(500), nullable=True)
    profile_slogan = db.Column(db.String(255), nullable=True)
    logo = db.Column(db.String(255), nullable=True)
    
    cover_position_x = db.Column(db.Float, nullable=False, default=50.0)
    cover_position_y = db.Column(db.Float, nullable=False, default=50.0)
    logo_position_x = db.Column(db.Float, nullable=False, default=50.0)
    logo_position_y = db.Column(db.Float, nullable=False, default=50.0)

    province = db.Column(db.String(100), nullable=False, default="Non spécifiée")
    commune = db.Column(db.String(100), nullable=True)  # 🆕 Ciblage fin des notifications de campagne (partageurs uniquement)
    is_confirmed = db.Column(db.Boolean, default=False)

    # Derniere adresse IP utilisee en session authentifiee. Sert uniquement a
    # reperer un partageur qui clique sur son propre lien de tracking.
    last_seen_ip = db.Column(db.String(45), nullable=True)
    whatsapp_number = db.Column(db.String(20), unique=True, nullable=True)
    # Fabriqué à l'inscription à partir de l'adresse e-mail : jamais montré à un
    # autre utilisateur ni au public. Il sert à l'admin et aux anciens liens de
    # parrainage. Partout ailleurs, c'est code_public qui identifie le compte.
    pseudo = db.Column(db.String(50), nullable=True)
    code_public = db.Column(db.String(12), nullable=True, unique=True, default=nouveau_code_public)
    # Date d'attribution du code aux comptes créés avant lui (NULL sinon) : les
    # partages plus anciens ont envoyé des messages qui portaient le pseudo.
    code_public_le = db.Column(db.DateTime, nullable=True)

    # =========================================================================
    # 🆕 PORTEFEUILLE (partageurs) — solde crédité par les clics et le parrainage
    # =========================================================================
    wallet_balance = db.Column(db.Float, default=0.0, nullable=False)

    # =========================================================================
    # 🆕 SOUS-ADMINISTRATION — permissions accordées à un sous-admin
    # =========================================================================
    # Liste de permissions séparées par des virgules, ex: "valider_campagnes,gerer_retraits"
    # Permissions possibles : valider_utilisateurs, valider_campagnes, suivre_campagnes,
    #                          gerer_retraits, voir_transactions, configurer_tarifs, configurer_video
    admin_permissions = db.Column(db.Text, nullable=True)

    # Trace de qui a créé ce sous-admin, et quand — utile pour l'audit
    created_by_admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    is_active_admin = db.Column(db.Boolean, default=True)  # Permet une désactivation rapide sans suppression

    # =========================================================================
    # 🆕 VÉRIFICATION D'IDENTITÉ (partageurs en attente de validation)
    # =========================================================================
    # Marque quel admin/sous-admin a déjà envoyé le message de vérification à ce partageur.
    # Verrouille le dossier : seul cet admin/sous-admin pourra ensuite confirmer ou refuser.
    contacted_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    contacted_at = db.Column(db.DateTime, nullable=True)

    # =========================================================================
    # 🆕 DÉSACTIVATION DE COMPTE (suite à une demande de suppression traitée)
    #
    # Un compte désactivé (annonceur ou partageur) ne peut plus se connecter
    # (voir load_user / login), mais ses données restent intactes en base
    # (campagnes, historique, portefeuille) — rien n'est supprimé. Réactivable
    # uniquement par un admin, jamais automatiquement.
    # =========================================================================
    is_disabled = db.Column(db.Boolean, default=False, nullable=False, index=True)
    disabled_at = db.Column(db.DateTime, nullable=True)
    disabled_by_admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    # =========================================================================
    # CLASSEMENT PUBLIC DU MOIS (page /classement)
    #
    # Participation volontaire : tant que la case n'est pas cochée, le compte
    # n'apparaît nulle part dans le classement et ne peut rien y gagner.
    #
    # Le nom affiché est CHOISI par la personne (nom_classement). Ne jamais
    # montrer User.pseudo en public : il est fabriqué à l'inscription à partir
    # de l'adresse e-mail et dévoile souvent le vrai nom.
    # nom_classement_cle est sa forme normalisée (sans accent, casse ni
    # séparateur), unique, pour que deux noms ne se confondent pas.
    #
    # commerce_visible est l'équivalent pour les commerces à l'honneur : un
    # compte à deux profils peut accepter l'un sans l'autre.
    # =========================================================================
    classement_visible = db.Column(db.Boolean, default=False, nullable=False)
    classement_visible_le = db.Column(db.DateTime, nullable=True)
    nom_classement = db.Column(db.String(20), nullable=True)
    nom_classement_cle = db.Column(db.String(40), nullable=True, unique=True)
    commerce_visible = db.Column(db.Boolean, default=False, nullable=False)

    # =========================================================================
    # DEUX PROFILS SUR UN MÊME COMPTE (annonceur et partageur)
    #
    # role reste le profil ACTIF : tout le code qui teste current_user.role
    # continue de fonctionner, la bascule ne fait que changer role.
    # profils : "annonceur,partageur" quand le compte a les deux ; vide sinon.
    # profil_partageur_en_attente : un annonceur a ajouté le profil partageur,
    # que l'admin doit encore valider (même règle qu'une inscription).
    # =========================================================================
    profils = db.Column(db.Text, nullable=True)
    profil_partageur_en_attente = db.Column(db.Boolean, nullable=False, default=False)

    PROFILS_PUBLICS = ("annonceur", "partageur")

    def nom_pour_les_autres(self):
        """Ce qu'un autre utilisateur peut lire : jamais le pseudo ni l'e-mail."""
        return self.code_public or f"Partageur n° {self.id}"

    def liste_profils(self):
        """Profils du compte, le profil actif en premier."""
        if self.role not in self.PROFILS_PUBLICS:
            return [self.role]
        autres = [p for p in (self.profils or "").split(",") if p in self.PROFILS_PUBLICS and p != self.role]
        return [self.role] + autres

    def a_le_profil(self, profil, y_compris_en_attente=False):
        if profil not in self.liste_profils():
            return False
        if profil == "partageur" and self.profil_partageur_en_attente and not y_compris_en_attente:
            return False
        return True

    def autre_profil(self):
        """L'autre profil public (ajouté ou non), ou None pour un admin."""
        if self.role == "annonceur":
            return "partageur"
        if self.role == "partageur":
            return "annonceur"
        return None

    def peut_basculer(self):
        autre = self.autre_profil()
        return bool(autre and self.a_le_profil(autre))

    # Relations Existantes
    products = db.relationship("Product", backref="owner", lazy=True, cascade="all, delete-orphan")
    shares = db.relationship("Share", backref="sharer", lazy=True, cascade="all, delete-orphan")
    campaigns = db.relationship("Campaign", backref="annonceur", lazy=True, cascade="all, delete-orphan")
    fraud_logs = db.relationship("FraudLog", backref="user", lazy=True, cascade="all, delete-orphan")
    views = db.relationship("View", backref="sharer", lazy=True, cascade="all, delete-orphan")
    user_sessions = db.relationship("UserSession", backref="user", lazy=True, cascade="all, delete-orphan")

    # 🆕 Relation de parrainage (auto-référencement) — foreign_keys précisé car il existe
    # maintenant PLUSIEURS colonnes users.id -> users.id (referrer_id, created_by_admin_id,
    # contacted_by_id, disabled_by_admin_id), donc SQLAlchemy ne peut plus deviner seul
    # laquelle utiliser pour cette relation.
    referrals = db.relationship(
        "User",
        backref=db.backref("referrer", remote_side=[id]),
        foreign_keys=[referrer_id],
        lazy=True
    )

    # 🆕 Relation vers l'admin/sous-admin qui a pris en charge le contact de ce partageur
    contacte_par = db.relationship(
        "User",
        remote_side=[id],
        foreign_keys=[contacted_by_id],
        lazy=True
    )

    # 🆕 Relation vers l'admin qui a désactivé ce compte (audit)
    disabled_par = db.relationship(
        "User",
        remote_side=[id],
        foreign_keys=[disabled_by_admin_id],
        lazy=True
    )

    def empreinte_session(self):
        """Empreinte courte du mot de passe actuel.

        Intégrée à l'identifiant de session et aux jetons de réinitialisation :
        elle change dès que le mot de passe change, ce qui invalide d'un coup
        les sessions ouvertes et les liens de réinitialisation en circulation.
        """
        return hashlib.sha256((self.password_hash or "").encode("utf-8")).hexdigest()[:16]

    def get_id(self):
        """Identifiant stocké dans le cookie de session (Flask-Login)."""
        return f"{self.id}|{self.empreinte_session()}"

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"

    # =========================================================================
    # 🆕 MÉTHODES DE GESTION DES PERMISSIONS SOUS-ADMIN
    # =========================================================================
    def get_permissions_list(self):
        """Retourne la liste des permissions de ce sous-admin sous forme de liste Python."""
        if not self.admin_permissions:
            return []
        return [p.strip() for p in self.admin_permissions.split(",") if p.strip()]

    def has_permission(self, permission_key):
        """
        Vérifie si l'utilisateur a le droit d'accéder à une section admin donnée.
        Le super-admin (role == "admin") a TOUJOURS accès à tout, sans restriction.
        Un sous-admin doit avoir explicitement la permission ET être actif.
        """
        if self.role == "admin":
            return True
        if self.role == "sous_admin" and self.is_active_admin:
            return permission_key in self.get_permissions_list()
        return False

    def empreinte_session(self):
        """Empreinte courte du mot de passe actuel.

        Intégrée à l'identifiant de session et aux jetons de réinitialisation :
        elle change dès que le mot de passe change, ce qui invalide d'un coup
        les sessions ouvertes et les liens de réinitialisation en circulation.
        """
        return hashlib.sha256((self.password_hash or "").encode("utf-8")).hexdigest()[:16]

    def get_id(self):
        """Identifiant stocké dans le cookie de session (Flask-Login)."""
        return f"{self.id}|{self.empreinte_session()}"

    def __repr__(self):
        return f"<User {self.email} ({self.role})>"

    # =========================================================================
    # 🆕 MÉTHODES DE GESTION DES PERMISSIONS SOUS-ADMIN
    # =========================================================================
    def get_permissions_list(self):
        """Retourne la liste des permissions de ce sous-admin sous forme de liste Python."""
        if not self.admin_permissions:
            return []
        return [p.strip() for p in self.admin_permissions.split(",") if p.strip()]

    def has_permission(self, permission_key):
        """
        Vérifie si l'utilisateur a le droit d'accéder à une section admin donnée.
        Le super-admin (role == "admin") a TOUJOURS accès à tout, sans restriction.
        Un sous-admin doit avoir explicitement la permission ET être actif.
        """
        if self.role == "admin":
            return True
        if self.role == "sous_admin" and self.is_active_admin:
            return permission_key in self.get_permissions_list()
        return False

class CampaignShareProof(db.Model):
    """
    Preuve (capture d'écran) envoyée par un partageur pour justifier qu'un
    statut WhatsApp est resté publié pendant un jour de diffusion donné.
    Une seule preuve par jour est désormais exigée : la capture de FIN de
    journée (proof_type="fin"). Les clics du jour ne sont crédités au
    portefeuille retirable qu'une fois cette preuve validée par un admin,
    dans une fenêtre de Campaign.FENETRE_RATTRAPAGE_HEURES après la fin du
    jour concerné — passé ce délai, les clics du jour sont définitivement
    perdus.
    """
    __tablename__ = "campaign_share_proofs"
    id = db.Column(db.Integer, primary_key=True)
    campaign_share_id = db.Column(db.Integer, db.ForeignKey("campaign_shares.id"), nullable=False, index=True)
    day_number = db.Column(db.Integer, nullable=False)  # jour de diffusion : 1, 2, 3...
    proof_type = db.Column(db.String(10), nullable=False)  # "fin" uniquement désormais
    filename = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), default="en_attente", nullable=False, index=True)  # en_attente / validee / rejetee
    submitted_at = db.Column(db.DateTime, default=datetime.utcnow)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    rejection_reason = db.Column(db.String(255), nullable=True)
    campaign_share = db.relationship(
        "CampaignShare",
        backref=db.backref("proofs", lazy=True, cascade="all, delete-orphan")
    )
    reviewed_by = db.relationship("User", foreign_keys=[reviewed_by_id])
    __table_args__ = (
        UniqueConstraint("campaign_share_id", "day_number", "proof_type", name="uq_share_day_prooftype"),
        Index("idx_share_day_status", "campaign_share_id", "day_number", "status"),
    )
    def __repr__(self):
        return f"<CampaignShareProof share={self.campaign_share_id} jour={self.day_number} type={self.proof_type} statut={self.status}>"


class Transaction(db.Model):
    """
    Journal des transactions de paiement FedaPay : paiements de campagnes
    et abonnements vidéo. Distinct de WalletTransaction (portefeuille des partageurs).
    """
    __tablename__ = "transactions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=True, index=True)

    reference = db.Column(db.String(100), unique=True, nullable=False, index=True)
    fedapay_transaction_id = db.Column(db.String(100), nullable=True, index=True)

    amount = db.Column(db.Float, nullable=False)
    currency = db.Column(db.String(10), default="XOF", nullable=False)

    # "campaign_payment", "video_subscription_monthly", "video_subscription_yearly"
    transaction_type = db.Column(db.String(50), nullable=False, index=True)

    # "pending", "approved", "canceled", "declined"
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)

    # 🆕 Horodatage de la vérification réelle auprès de FedaPay (verifier_transaction()).
    # Sert à distinguer une transaction "approved" déjà pleinement traitée d'une
    # transaction dont le statut vient d'être copié sans vérification. Utilisé par
    # appliquer_paiement_confirme() pour l'idempotence (webhook vs retour navigateur).
    verified_at = db.Column(db.DateTime, nullable=True)

    # 🆕 Réponse brute renvoyée par FedaPay lors de la vérification, conservée pour
    # audit/litige (ex: préciser le moyen de paiement utilisé, l'opérateur mobile money).
    raw_response = db.Column(db.JSON, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship("User", backref=db.backref("transactions", lazy=True, cascade="all, delete-orphan"))
    campaign = db.relationship("Campaign", backref=db.backref("transactions", lazy=True))

    def __repr__(self):
        return f"<Transaction #{self.id} user_id={self.user_id} type={self.transaction_type} status={self.status}>"


class WithdrawalRequest(db.Model):
    """
    Demande de retrait d'un partageur depuis son portefeuille.
    Traçabilité complète exigée : preuve de paiement obligatoire côté FedaPay,
    confirmation explicite de l'admin côté manuel.
    """
    __tablename__ = "withdrawal_requests"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    amount = db.Column(db.Float, nullable=False)

    # "pending" (en attente) | "processing" (prise en charge) | "paid" (payé) | "rejected" (refusé)
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)

    # "manual" (paiement manuel par l'admin) | "fedapay" (transfert automatisé)
    payment_method = db.Column(db.String(20), nullable=True)

    # Coordonnées de réception fournies par le partageur au moment de la demande
    payout_channel = db.Column(db.String(50), nullable=False)  # MTN Mobile Money, Moov Money, Celtiis Cash, Wave
    payout_phone = db.Column(db.String(20), nullable=False)

    # Preuve de paiement : soit une capture uploadée (manuel), soit l'ID de transaction FedaPay
    proof_file = db.Column(db.String(255), nullable=True)
    fedapay_transfer_id = db.Column(db.String(100), nullable=True)

    admin_note = db.Column(db.Text, nullable=True)  # Motif si refusé, ou note libre de l'admin
    processed_by = db.Column(db.Integer, nullable=True)  # ID de l'admin qui a traité la demande

    requested_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    processed_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", backref=db.backref("withdrawal_requests", lazy=True, cascade="all, delete-orphan"))

    def __repr__(self):
        return f"<WithdrawalRequest #{self.id} user_id={self.user_id} amount={self.amount} status={self.status}>"        


class UserSession(db.Model):
    """
    Mémorise l'historique d'authentification des utilisateurs indépendamment des terminaux,
    pour tracer le multi-compte et le piratage de session.
    """
    __tablename__ = "user_sessions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=False)
    ip_id = db.Column(db.Integer, db.ForeignKey("ip_addresses.id"), nullable=False)
    
    login_time = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    logout_time = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    remember_me = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=True, index=True)
    last_activity = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


# =========================================================================
# 🛍️ PRODUITS, PARTAGES ET CLICS (STRICTEMENT INTACTS)
# =========================================================================

class Product(db.Model):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.String(500), nullable=False)
    price = db.Column(db.Float, nullable=True)
    media_url = db.Column(db.String(255))
    landing_url = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    shares = db.relationship("Share", backref="product", lazy=True, cascade="all, delete-orphan")


class Share(db.Model):
    __tablename__ = "shares"

    id = db.Column(db.Integer, primary_key=True)
    sharer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    channel = db.Column(db.String(50), nullable=False)
    token = db.Column(db.String(100), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    clicks = db.relationship("Click", backref="share", lazy=True, cascade="all, delete-orphan")


class Click(db.Model):
    __tablename__ = "clicks"

    id = db.Column(db.Integer, primary_key=True)
    share_id = db.Column(db.Integer, db.ForeignKey("shares.id"), nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    ip = db.Column(db.String(45))
    user_agent = db.Column(db.String(255))


# =========================================================================
# 🎯 CAMPAGNES PUBLICITAIRES
# =========================================================================

class Campaign(db.Model):
    __tablename__ = "campaigns"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    promotion_type = db.Column(db.String(50), nullable=False)
    promotion_detail = db.Column(db.String(255), nullable=True)
    description = db.Column(db.String(500), nullable=True) 
    media_files = db.Column(db.Text, nullable=True) 
    
    # --- Type de média pour la tarification ---
    media_type = db.Column(db.String(10), nullable=False, default="photo") # "photo" ou "video"

    display_option = db.Column(db.String(20), default="A") 
    generated_video = db.Column(db.String(255), nullable=True) 

    # --- Lien externe optionnel (site web / application web de la structure) ---
    website_url = db.Column(db.String(255), nullable=True)

    provinces = db.Column(db.Text, nullable=False)

    # --- 🆕 Raffinement optionnel du ciblage : communes précises dans les départements choisis ---
    communes = db.Column(db.Text, nullable=True)

    duration_days = db.Column(db.Integer, default=7) # Sera limité à un max de 30 jours dans le formulaire
    end_date = db.Column(db.DateTime, nullable=True) 

    # ATTENTION au nom de ces colonnes : elles datent de la tarification à la
    # vue et comptent désormais des CLICS rémunérés. Le nom est conservé pour
    # éviter une migration risquée ; l'interface, elle, parle bien de clics.
    whatsapp_views = db.Column(db.Integer, default=0) 
    target_whatsapp_views = db.Column(db.Integer, default=0)
    
    # --- Vues quotidiennes consécutives ---
    # 🆕 Reste un indicateur informatif (affiché comme "rythme moyen prévu"),
    # mais le quota réellement exigé chaque jour est désormais recalculé
    # dynamiquement par quota_effectif_du_jour(), pour ne jamais perdre de
    # clics par troncature/arrondi et pour rattraper automatiquement les
    # jours sous-performants sur les jours restants.
    views_per_day = db.Column(db.Integer, default=0) # Calculé automatiquement (ex: target_views / duration_days)

    # =========================================================================
    # 🆕 GESTION DU QUOTA JOURNALIER DE VUES (clics WhatsApp vérifiés)
    # =========================================================================
    views_today = db.Column(db.Integer, default=0)  # Compteur du jour en cours, remis à 0 chaque nouveau jour
    current_day_number = db.Column(db.Integer, default=0)  # Jour 1, jour 2, jour 3... de la diffusion — resynchronisé sur jour_diffusion_campagne()
    last_quota_date = db.Column(db.Date, nullable=True)  # Informatif uniquement : date du dernier reset détecté (traçabilité/support)
    daily_quota_paused = db.Column(db.Boolean, default=False)  # True quand le quota du jour est atteint
    daily_quota_alert_sent = db.Column(db.Boolean, default=False)  # Empêche de spammer les partageurs plusieurs fois le même jour
    quota_atteint_le = db.Column(db.DateTime, nullable=True)  # Instant où le quota du jour a été atteint (départ du délai de grâce) — remis à None à chaque nouveau jour
    quota_prealerte_envoyee = db.Column(db.Boolean, nullable=False, default=False)  # 🆕 [PRÉ-ALERTE] Pré-alerte à ~80 % déjà envoyée aujourd'hui — remis à False chaque nouveau jour
    # 🆕 [PROLONGATION] Notification "durée dépassée, objectif pas atteint"
    # déjà envoyée à l'annonceur — une seule fois, jamais réinitialisée
    # (contrairement aux drapeaux journaliers ci-dessus).
    prolongation_notifiee = db.Column(db.Boolean, nullable=False, default=False)
    total_cost = db.Column(db.Float, nullable=False)

    # =========================================================================
    # 🆕 RÉCOMPENSE PAR CLIC DU PARTAGEUR — VERROUILLÉE AU MOMENT DU PAIEMENT
    #
    # Tant que la campagne n'est pas payée, ce champ reste None : la
    # récompense affichée/versée au partageur suit alors les tarifs actuels
    # de SystemConfig (comportement normal pour une campagne pas encore
    # lancée). Dès que le paiement est confirmé (camp.paid passe à True),
    # ce champ est rempli UNE SEULE FOIS avec la récompense par clic calculée
    # à cet instant précis (SystemConfig.reward_per_click_video/photo/text,
    # multiplié par le nombre de photos pour l'option B) — voir
    # appliquer_paiement_confirme() et confirmer_paiement_wallet() dans
    # app.py. Une fois rempli, recompense_pour() utilise TOUJOURS cette
    # valeur figée, plus jamais SystemConfig en direct : un changement de
    # tarif par l'admin n'affecte donc plus une campagne déjà payée et en
    # cours de diffusion, seulement les futures campagnes (ou celles pas
    # encore payées).
    # =========================================================================
    reward_per_click_locked = db.Column(db.Float, nullable=True)

    # =========================================================================
    # 🆕 VERROU DE PRIX : un paiement PARTIEL via le portefeuille a-t-il déjà
    # eu lieu sur cette campagne ? Si oui, total_cost ne doit plus jamais être
    # recalculé pour elle (voir payer_campagne dans app.py), pour ne jamais
    # désynchroniser le montant déjà déduit du portefeuille de l'annonceur
    # avec un nouveau total recalculé.
    # =========================================================================
    wallet_partiel_utilise = db.Column(db.Boolean, nullable=False, default=False)

    whatsapp_number = db.Column(db.String(20), nullable=True)

    # =========================================================================
    # 🆕 FORMAT wa.me CONFIRMÉ POUR CE NUMÉRO (nouveau vs ancien numérotage Bénin)
    #
    # Certains comptes WhatsApp (créés/réindexés après la réforme du
    # 30/11/2024) sont indexés AVEC le "01" du numéro stocké — pour eux,
    # numero_pour_wa_me() ne doit pas le retirer. False par défaut = reproduit
    # exactement l'ancien comportement pour toutes les campagnes existantes ;
    # confirmé au cas par cas via le test à deux boutons côté formulaire.
    # =========================================================================
    whatsapp_garder_01 = db.Column(db.Boolean, nullable=False, default=False)
    
    # =========================================================================
    # 🎯 STATUTS ET WORKFLOW DE VALIDATION / PAIEMENT / REMBOURSEMENT
    # =========================================================================
    status = db.Column(db.String(50), default="pending_review", nullable=False, index=True)
    payment_status = db.Column(db.String(20), default="unpaid", nullable=False, index=True)
    admin_status = db.Column(db.String(20), default="pending_review", nullable=False, index=True)
    rejection_reason = db.Column(db.Text, nullable=True)
    can_claim_refund = db.Column(db.Boolean, default=False)

    # =========================================================================
    # 🆕 💸 SUIVI DÉDIÉ DU PARCOURS DE REMBOURSEMENT
    #
    # Indépendant de `status` (qui décrit l'état du CONTENU de la campagne :
    # non_payee / active / terminee / rejete...). refund_status ne décrit que
    # l'état de la démarche de remboursement, pour éviter que les deux se
    # marchent dessus dans les templates.
    #
    # Valeurs possibles :
    #   None        -> jamais concerné par un remboursement
    #   "available" -> admin a autorisé le remboursement, annonceur n'a pas
    #                  encore soumis sa demande
    #   "requested" -> demande envoyée par l'annonceur, en attente de décision admin
    #   "rejected"  -> admin a refusé LA DEMANDE (coordonnées invalides, etc.) ;
    #                  l'annonceur peut renvoyer directement une demande corrigée,
    #                  sans repasser par une nouvelle autorisation admin
    #   "processed" -> remboursement viré manuellement par l'admin, terminé
    # =========================================================================
    refund_status = db.Column(db.String(20), nullable=True, index=True)

    # Motif du refus de LA DEMANDE de remboursement (distinct de rejection_reason,
    # qui concerne le refus de la CAMPAGNE elle-même par l'admin)
    refund_rejection_reason = db.Column(db.Text, nullable=True)

    # Message final affiché en vert une fois le remboursement traité manuellement
    refund_processed_note = db.Column(db.Text, nullable=True)

    # =========================================================================
    # 🆕 SUIVI DES RESOUMISSIONS APRÈS REJET
    #
    # Permet à l'admin de distinguer, dans un tableau séparé et trié par ordre
    # d'envoi, les campagnes qui reviennent après correction d'un rejet, des
    # nouvelles campagnes jamais encore soumises.
    # =========================================================================
    is_resubmission = db.Column(db.Boolean, default=False, nullable=False)
    resubmitted_at = db.Column(db.DateTime, nullable=True, index=True)

    # --- 🆕 Partage manuel de la campagne validée aux partageurs ciblés ---
    shared_to_partageurs = db.Column(db.Boolean, default=False)  # Empêche les doublons de partage
    shared_at = db.Column(db.DateTime, nullable=True)  # Horodatage du partage

    validated = db.Column(db.Boolean, default=False)
    paid = db.Column(db.Boolean, default=False)
    is_active = db.Column(db.Boolean, default=False)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    views = db.relationship("View", backref="campaign", lazy=True, cascade="all, delete-orphan")
    fraud_logs = db.relationship("FraudLog", backref="campaign", lazy=True, cascade="all, delete-orphan")
    refund_requests = db.relationship("RefundRequest", backref="campaign", lazy=True, cascade="all, delete-orphan")

    # =========================================================================
    # 🆕 FENÊTRE DE RATTRAPAGE DES PREUVES
    #
    # Au-delà de ce délai après la fin d'un jour de diffusion, la preuve de ce
    # jour n'est plus acceptée et les clics correspondants sont perdus.
    # =========================================================================
    FENETRE_RATTRAPAGE_HEURES = 48

    # =========================================================================
    # 🆕 DÉLAI DE GRÂCE SUR LE QUOTA JOURNALIER
    #
    # Quand le quota du jour est atteint, les partageurs sont prévenus, mais
    # leurs statuts WhatsApp restent en ligne et continuent de recevoir des
    # clics de vrais visiteurs. Pendant ce court délai, ces clics restent
    # payés, dans la limite d'un pourcentage du quota. Ce n'est pas un clic
    # gratuit pour le partageur : il est emprunté aux jours suivants (le
    # quota de demain se recalcule à la baisse), la durée choisie par
    # l'annonceur n'est donc jamais raccourcie.
    # =========================================================================
    GRACE_QUOTA_MINUTES = 30
    GRACE_QUOTA_POURCENT = 20

    # =========================================================================
    # 🆕 [PRÉ-ALERTE] Prévient les partageurs AVANT que le quota soit atteint.
    # Inactive pour les très petits quotas, où elle tomberait quasiment en
    # même temps que l'alerte "quota atteint".
    # =========================================================================
    PREALERTE_QUOTA_POURCENT = 80
    PREALERTE_QUOTA_MIN = 5

    def check_progress(self):
        """Désactive la campagne si l'objectif est atteint ou la date dépassée."""
        now = datetime.utcnow()
        if self.target_whatsapp_views and self.whatsapp_views >= self.target_whatsapp_views:
            self.is_active = False
        if self.end_date and now > self.end_date:
            self.is_active = False
        db.session.commit()

    def vues_du_jour(self):
        """Clics obtenus aujourd'hui, lecture seule. views_today n'est remis à
        zéro que lorsqu'un clic arrive : tant qu'aucun clic n'a eu lieu depuis
        minuit, il contient encore la valeur de la veille."""
        if not self.compteurs_du_jour_a_jour():
            return 0
        return self.views_today or 0

    def compteurs_du_jour_a_jour(self):
        """Les compteurs journaliers (views_today, daily_quota_paused) portent-ils
        bien sur la journée en cours ? Le numéro de jour ne suffit pas : il est
        plafonné à la durée, donc il ne change plus une fois la campagne en
        prolongation. On compare aussi la date du dernier reset."""
        return (
            self.current_day_number == self.jour_diffusion_campagne()
            and self.last_quota_date == datetime.utcnow().date()
        )

    def quota_en_pause(self):
        """Le quota du jour est-il réellement atteint aujourd'hui ? Lecture
        seule, pour l'affichage : le drapeau daily_quota_paused seul peut dater
        d'un jour précédent."""
        return bool(
            self.daily_quota_paused
            and self.compteurs_du_jour_a_jour()
            and self.quota_du_jour_atteint()
        )

    def quota_effectif_du_jour(self):
        """Quota de clics exigé aujourd'hui : l'objectif restant EN DÉBUT DE
        JOURNÉE, réparti sur les jours de diffusion restants (jour courant
        inclus). Recalculé dynamiquement — pas de valeur figée à la
        création, donc aucune perte par troncature/arrondi au fil des jours,
        et rattrapage automatique d'un jour sous-performant sur les jours
        suivants.

        Le point de départ est figé pour la journée : on réintègre les clics
        déjà obtenus aujourd'hui, sinon le quota rétrécirait à chaque clic
        (l'objectif restant baisse à chaque clic payé)."""
        jour_actuel = self.jour_diffusion_campagne()
        jours_restants = max(1, (self.duration_days or 1) - jour_actuel + 1)

        # views_today n'est fiable que s'il a été resynchronisé sur le jour
        # réel (voir verifier_et_reset_quota_journalier) ; sinon aucun clic
        # n'a encore été reçu aujourd'hui et il faut le considérer comme 0.
        deja_fait_aujourdhui = (self.views_today or 0) if self.compteurs_du_jour_a_jour() else 0

        restant_debut_journee = max(
            0,
            (self.target_whatsapp_views or 0) - ((self.whatsapp_views or 0) - deja_fait_aujourdhui)
        )
        # Arrondi au-dessus : mieux vaut viser large que perdre des clics à la fin.
        return -(-restant_debut_journee // jours_restants)  # équivalent d'un ceil() en entier

    def verifier_et_reset_quota_journalier(self):
        """
        Resynchronise l'état de la campagne sur jour_diffusion_campagne(), l'unique
        source de vérité pour le jour de diffusion. Si le jour calculé a changé
        depuis le dernier passage : reset le compteur du jour, réactive la campagne
        et efface l'instant d'atteinte du quota (fin du délai de grâce de la veille)
        ainsi que le drapeau de pré-alerte.
        En prolongation, le jour calculé reste bloqué sur le dernier jour prévu :
        c'est alors last_quota_date (date du dernier reset) qui déclenche la
        remise à zéro quotidienne.
        Retourne True si un changement de jour a eu lieu.
        """
        nouveau_jour = self.jour_diffusion_campagne()

        # Jamais initialisé (première vue de la campagne)
        if self.last_quota_date is None:
            self.last_quota_date = datetime.utcnow().date()
            self.current_day_number = nouveau_jour
            self.views_today = 0
            self.daily_quota_paused = False
            self.daily_quota_alert_sent = False
            self.quota_atteint_le = None
            self.quota_prealerte_envoyee = False  # 🆕 [PRÉ-ALERTE]
            return True

        # Changement de jour détecté : le jour calculé a changé, ou bien la date
        # a changé alors que le jour calculé est plafonné (prolongation)
        if nouveau_jour != self.current_day_number or self.last_quota_date != datetime.utcnow().date():
            self.last_quota_date = datetime.utcnow().date()
            self.current_day_number = nouveau_jour
            self.views_today = 0
            self.daily_quota_paused = False
            self.daily_quota_alert_sent = False
            self.quota_atteint_le = None
            self.quota_prealerte_envoyee = False  # 🆕 [PRÉ-ALERTE]
            return True

        return False

    def quota_du_jour_atteint(self):
        """Retourne True si le quota effectif du jour en cours est atteint ou dépassé."""
        quota = self.quota_effectif_du_jour()
        if quota <= 0:
            return False
        return self.views_today >= quota

    def prealerte_quota_due(self):
        """🆕 [PRÉ-ALERTE] Faut-il envoyer maintenant la pré-alerte de quota ?
        Vrai une seule fois par jour, quand le seuil (PREALERTE_QUOTA_POURCENT %
        du quota) est franchi sans que le quota lui-même soit atteint."""
        if self.quota_prealerte_envoyee:
            return False
        quota = self.quota_effectif_du_jour()
        if quota < self.PREALERTE_QUOTA_MIN:
            return False
        seuil = (quota * self.PREALERTE_QUOTA_POURCENT) // 100
        vues = self.views_today or 0
        return seuil <= vues < quota

    def marquer_quota_atteint(self, moment=None):
        """Enregistre l'instant où le quota du jour est atteint (une seule fois
        par jour : un second appel ne repousse pas le délai de grâce)."""
        if self.quota_atteint_le is None:
            self.quota_atteint_le = moment or datetime.utcnow()

    def depassement_max_grace(self):
        """Nombre maximum de clics payables AU-DELÀ du quota du jour pendant le
        délai de grâce : GRACE_QUOTA_POURCENT % du quota, arrondi au-dessus
        (un petit quota garde donc au moins 1 clic de marge)."""
        quota = self.quota_effectif_du_jour()
        if quota <= 0:
            return 0
        return -((-quota * self.GRACE_QUOTA_POURCENT) // 100)  # équivalent d'un ceil() en entier

    def grace_quota_disponible(self, moment=None):
        """Un clic reçu APRÈS l'atteinte du quota peut-il encore être payé ?

        Trois conditions, toutes obligatoires :
          1. On est encore dans la fenêtre de GRACE_QUOTA_MINUTES qui suit
             l'atteinte du quota.
          2. Le dépassement du quota du jour n'a pas déjà atteint son plafond
             (GRACE_QUOTA_POURCENT %).
          3. GARDE-FOU DE DURÉE : après ce clic, il doit rester dans l'objectif
             au moins autant de clics que de jours de diffusion restants après
             aujourd'hui. Ainsi chaque jour à venir garde toujours de quoi
             être diffusé, et la campagne ne peut jamais se terminer avant le
             dernier jour choisi par l'annonceur. Le dernier jour, cette règle
             ne pèse plus (aucun jour ne suit), et seul l'objectif total limite.
        """
        moment = moment or datetime.utcnow()

        # 1. Fenêtre de temps
        if self.quota_atteint_le is None:
            return False
        if moment > self.quota_atteint_le + timedelta(minutes=self.GRACE_QUOTA_MINUTES):
            return False

        # 2. Plafond de dépassement du quota du jour
        quota = self.quota_effectif_du_jour()
        if (self.views_today or 0) >= quota + self.depassement_max_grace():
            return False

        # 3. Garde-fou de durée
        jour_actuel = self.jour_diffusion_campagne()
        jours_apres_aujourdhui = max(0, (self.duration_days or 1) - jour_actuel)
        restant_apres_ce_clic = (self.target_whatsapp_views or 0) - ((self.whatsapp_views or 0) + 1)
        if restant_apres_ce_clic < jours_apres_aujourdhui:
            return False

        return True

    def jour_diffusion_campagne(self, moment=None):
        """Numéro du jour de diffusion (1, 2, 3...) à un instant donné.
        Calculé sur la date calendaire, indépendamment des clics reçus : un jour
        sans clic doit quand même pouvoir recevoir une preuve de publication.
        Le point de départ est shared_at (date de mise à disposition aux
        partageurs) ; à défaut, created_at.
        """
        moment = moment or datetime.utcnow()
        reference = self.shared_at or self.created_at
        delta_jours = (moment.date() - reference.date()).days + 1
        plafond = self.duration_days or 1
        return max(1, min(delta_jours, plafond))

    def fin_du_jour(self, day_number):
        """Instant exact (minuit) où se termine le jour de diffusion `day_number`."""
        reference = self.shared_at or self.created_at
        date_du_jour = reference.date() + timedelta(days=day_number - 1)
        return datetime.combine(date_du_jour + timedelta(days=1), datetime.min.time())

    def date_limite_preuve(self, day_number):
        """Instant après lequel la preuve de `day_number` n'est plus acceptée."""
        return self.fin_du_jour(day_number) + timedelta(hours=self.FENETRE_RATTRAPAGE_HEURES)

    def jour_encore_reclamable(self, day_number, moment=None):
        """La preuve de ce jour peut-elle encore être envoyée/validée ?"""
        moment = moment or datetime.utcnow()
        return moment < self.date_limite_preuve(day_number)
    


class CampaignShare(db.Model):
    __tablename__ = "campaign_shares"

    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=False, index=True)
    sharer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    # 🆕 Token unique pour générer les liens de tracking (whatsapp + site web)
    tracking_token = db.Column(db.String(32), unique=True, nullable=False, index=True, default=lambda: uuid.uuid4().hex[:12])

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    # =========================================================================
    # 🆕 SUIVI DES RAPPELS DE PREUVE URGENTS
    #
    # Liste de numéros de jour (séparés par des virgules, ex: "1,3") pour
    # lesquels l'alerte "deadline proche" a déjà été envoyée à ce partageur.
    # Évite de le notifier plusieurs fois du même rappel à chaque passage de
    # la tâche périodique qui scanne les preuves en attente.
    # =========================================================================
    jours_rappel_urgent_envoyes = db.Column(db.Text, nullable=True)
    # =========================================================================
    # 🆕 SUIVI DE LA RÉPUBLICATION QUOTIDIENNE DU STATUT
    #
    # Un statut WhatsApp expire au bout de 24h. Beaucoup de partageurs
    # pensaient qu'un seul partage suffisait pour toute la durée de la
    # campagne. Ces deux champs permettent au partageur de confirmer
    # explicitement, chaque jour, qu'il vient de republier son statut —
    # au lieu de le déduire indirectement des clics reçus (un jour sans
    # clic ne veut pas dire un jour sans republication).
    # =========================================================================
    dernier_jour_republication = db.Column(db.Integer, nullable=True)
    derniere_republication_le = db.Column(db.DateTime, nullable=True)
    # 🆕 Date (jour calendaire) du dernier rappel proactif de republication
    # envoyé à ce partageur pour ce partage. Évite de le notifier plusieurs
    # fois le même jour à chaque passage du job périodique.
    dernier_rappel_republication_le = db.Column(db.Date, nullable=True)
    # Instant du dernier rappel « votre statut a expiré ». Remplace la colonne
    # ci-dessus, qui ne gardait que le jour : un seul rappel par expiration.
    dernier_rappel_expiration_le = db.Column(db.DateTime, nullable=True)

    # =========================================================================
    # QUALITÉ DES CLICS
    # exclu : écarté de la campagne après un signalement traité par l'admin ;
    #         ses clics suivants ne sont ni payés ni comptés.
    # note_annonceur : appréciation de l'annonceur sur les contacts reçus via
    #         ce partageur (NOTES_ANNONCEUR).
    # =========================================================================
    exclu = db.Column(db.Boolean, nullable=False, default=False)
    exclu_le = db.Column(db.DateTime, nullable=True)
    note_annonceur = db.Column(db.String(20), nullable=True)
    note_annonceur_le = db.Column(db.DateTime, nullable=True)

    campaign = db.relationship(
        "Campaign",
        backref=db.backref("campaign_shares", lazy=True, cascade="all, delete-orphan")
    )
    sharer = db.relationship(
        "User",
        backref=db.backref("campaign_shares", lazy=True, cascade="all, delete-orphan")
    )

    clicks = db.relationship("CampaignClick", backref="campaign_share", lazy=True, cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("campaign_id", "sharer_id", name="uq_campaign_share_unique"),
    )

    def rappel_urgent_deja_envoye(self, jour):
        """Le rappel urgent a-t-il déjà été envoyé pour ce jour précis ?"""
        if not self.jours_rappel_urgent_envoyes:
            return False
        return str(jour) in self.jours_rappel_urgent_envoyes.split(",")

    def marquer_rappel_urgent_envoye(self, jour):
        """Enregistre que le rappel urgent vient d'être envoyé pour ce jour."""
        jours = set(self.jours_rappel_urgent_envoyes.split(",")) if self.jours_rappel_urgent_envoyes else set()
        jours.discard("")
        jours.add(str(jour))
        self.jours_rappel_urgent_envoyes = ",".join(sorted(jours, key=int))

    NOTES_ANNONCEUR = {
        "bons_contacts": "De vrais clients",
        "peu_de_contacts": "Peu de contacts",
        "aucun_contact": "Aucun contact",
    }

    # Un statut WhatsApp disparaît 24 heures après sa publication.
    DUREE_STATUT_HEURES = 24

    def derniere_publication(self):
        """Instant de la dernière publication connue du statut : le partage
        initial, ou la dernière republication confirmée par le partageur."""
        instants = [d for d in (self.created_at, self.derniere_republication_le) if d]
        return max(instants) if instants else None

    def statut_expire_le(self):
        """Instant où le dernier statut publié disparaît de WhatsApp."""
        publie = self.derniere_publication()
        return publie + timedelta(hours=self.DUREE_STATUT_HEURES) if publie else None

    def statut_en_ligne(self, moment=None):
        """Le dernier statut publié est-il encore visible ?"""
        expire = self.statut_expire_le()
        return bool(expire and (moment or datetime.utcnow()) < expire)

    def __repr__(self):
        return f"<CampaignShare campaign_id={self.campaign_id} sharer_id={self.sharer_id}>"


class CampaignClick(db.Model):
    """
    Enregistre chaque clic effectué sur un lien de tracking (WhatsApp ou site web)
    inséré par un partageur dans son statut, pour une campagne donnée.
    """
    __tablename__ = "campaign_clicks"
    id = db.Column(db.Integer, primary_key=True)
    campaign_share_id = db.Column(db.Integer, db.ForeignKey("campaign_shares.id"), nullable=False, index=True)
    link_type = db.Column(db.String(20), nullable=False)  # "whatsapp" ou "website"
    ip = db.Column(db.String(45), nullable=True, index=True)
    user_agent = db.Column(db.String(255), nullable=True)
    clicked_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    # --- Decision anti-fraude ---
    # Tous les clics sont enregistres ; seuls ceux marques is_paid ont donne
    # lieu a une remuneration. rejection_reason garde la trace du motif, ce qui
    # permet de justifier un solde aupres d'un partageur qui conteste.
    is_paid = db.Column(db.Boolean, default=False, nullable=False, index=True)
    rejection_reason = db.Column(db.String(40), nullable=True)
    # 🆕 Jour de diffusion de la campagne (1, 2, 3...) auquel appartient ce clic.
    # Sert à rattacher le clic aux preuves (captures) validées pour ce jour précis
    # — même convention de nommage que CampaignShareProof.day_number.
    day_number = db.Column(db.Integer, nullable=True)
    # 🆕 Horodatage de la récompense effective du partageur pour ce clic (audit/litiges).
    rewarded_at = db.Column(db.DateTime, nullable=True)
    __table_args__ = (
        Index("idx_share_type_clicked", "campaign_share_id", "link_type", "clicked_at"),
        # Sert la deduplication : "ce couple (partage, IP) a-t-il deja ete paye
        # dans la fenetre ?" est la requete la plus frequente du dispositif.
        Index("idx_share_ip_paid", "campaign_share_id", "ip", "is_paid", "clicked_at"),
        Index("idx_ip_paid_date", "ip", "is_paid", "clicked_at"),
    )

# =========================================================================
# 📎 PROPRIÉTÉ DES FICHIERS TÉLÉVERSÉS (PROTECTION IDOR)
# =========================================================================

class UploadedFile(db.Model):
    """
    Rattache chaque fichier de uploads_secure/ à son propriétaire.

    Sans cette table, la route /uploads/<filename> ne peut pas savoir à qui
    appartient un fichier : tout utilisateur connecté pouvait donc télécharger
    les visuels, logos et vidéos de tous les autres.
    """
    __tablename__ = "uploaded_files"

    id = db.Column(db.Integer, primary_key=True)
    filename = db.Column(db.String(255), unique=True, nullable=False, index=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    # "image", "video", "audio", "logo", "cover" — informatif, facilite le ménage
    kind = db.Column(db.String(20), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    owner = db.relationship(
        "User",
        backref=db.backref("uploaded_files", lazy=True, cascade="all, delete-orphan")
    )

    @classmethod
    def enregistrer(cls, filename, owner_id, kind=None):
        """Déclare un fichier comme appartenant à un utilisateur.

        Idempotent : si le nom existe déjà (collision d'UUID hautement
        improbable, ou double appel), l'enregistrement existant est conservé.
        """
        existant = cls.query.filter_by(filename=filename).first()
        if existant:
            return existant
        enreg = cls(filename=filename, owner_id=owner_id, kind=kind)
        db.session.add(enreg)
        return enreg

    def __repr__(self):
        return f"<UploadedFile {self.filename} owner_id={self.owner_id}>"

# =========================================================================
# 🔔 ABONNEMENTS AUX NOTIFICATIONS PUSH (Web Push — alertes même app fermée)
# =========================================================================

class PushSubscription(db.Model):
    """
    Abonnement Web Push d'un navigateur pour un utilisateur donné.

    Un même utilisateur peut avoir plusieurs abonnements actifs (plusieurs
    appareils/navigateurs) : téléphone + PC, par exemple. Chaque triplet
    (endpoint, p256dh, auth) est fourni par le navigateur au moment de
    l'abonnement (PushManager.subscribe) et sert à chiffrer/adresser les
    messages envoyés depuis le serveur, via pywebpush.
    """
    __tablename__ = "push_subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    # URL unique fournie par le service de push du navigateur (FCM, Mozilla...).
    # Sert d'identifiant naturel : un même navigateur/appareil ne doit pas
    # être enregistré deux fois pour le même utilisateur.
    endpoint = db.Column(db.Text, unique=True, nullable=False)

    # Clés de chiffrement fournies par le navigateur à l'abonnement (norme
    # Web Push / RFC 8291), nécessaires à pywebpush pour chiffrer le message.
    p256dh = db.Column(db.String(255), nullable=False)
    auth = db.Column(db.String(255), nullable=False)

    user_agent = db.Column(db.String(255), nullable=True)  # Informatif : quel navigateur/appareil
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used_at = db.Column(db.DateTime, nullable=True)  # Mis à jour à chaque envoi réussi

    user = db.relationship(
        "User",
        backref=db.backref("push_subscriptions", lazy=True, cascade="all, delete-orphan")
    )

    def __repr__(self):
        return f"<PushSubscription user_id={self.user_id} endpoint={self.endpoint[:40]}...>"


# =========================================================================
# 📱 MODÈLE DEVICE ENRICHI (FINGERPRINTING & AUTOMATION DETECTION)
# =========================================================================

class Device(db.Model):
    """
    Représentation matérielle et logicielle unique d'un terminal utilisateur.
    Stocke les hashes de fingerprinting et les flags de détection d'outils de triche.
    """
    __tablename__ = "devices"

    id = db.Column(db.Integer, primary_key=True)
    fingerprint = db.Column(db.String(255), unique=True, index=True, nullable=False)
    device_cluster_id = db.Column(db.Integer, db.ForeignKey("device_clusters.id"), nullable=True)

    # Données d'origine (compatibilité descendante préservée)
    user_agent = db.Column(db.String(500), nullable=True)
    navigateur = db.Column(db.String(100), nullable=True)
    systeme = db.Column(db.String(100), nullable=True)
    langue = db.Column(db.String(50), nullable=True)
    timezone = db.Column(db.String(100), nullable=True)
    resolution_ecran = db.Column(db.String(50), nullable=True)
    plateforme = db.Column(db.String(100), nullable=True)
    cpu = db.Column(db.String(50), nullable=True)
    memoire = db.Column(db.Integer, nullable=True)  
    webgl = db.Column(db.Text, nullable=True)
    canvas = db.Column(db.Text, nullable=True)
    audio = db.Column(db.Text, nullable=True)
    
    premiere_connexion = db.Column(db.DateTime, default=datetime.utcnow)
    derniere_activite = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    nombre_total_de_vues = db.Column(db.Integer, default=0)
    trust_score = db.Column(db.Float, default=100.0, index=True)  
    is_blocked = db.Column(db.Boolean, default=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # --- CHAMPS SUPPLÉMENTAIRES PRO AVANCÉS (EXTRACTEURS COMPORTEMENTAUX) ---
    device_type = db.Column(db.String(50), nullable=True, index=True)  # mobile, tablet, desktop
    manufacturer = db.Column(db.String(100), nullable=True, index=True)  # Apple, Samsung, Google
    brand = db.Column(db.String(100), nullable=True)
    model = db.Column(db.String(100), nullable=True, index=True)
    
    os_name = db.Column(db.String(100), nullable=True, index=True)
    os_version = db.Column(db.String(50), nullable=True)
    browser_name = db.Column(db.String(100), nullable=True, index=True)
    browser_version = db.Column(db.String(50), nullable=True)
    engine = db.Column(db.String(100), nullable=True)
    engine_version = db.Column(db.String(50), nullable=True)

    # Métriques matérielles avancées
    screen_width = db.Column(db.Integer, nullable=True)
    screen_height = db.Column(db.Integer, nullable=True)
    screen_color_depth = db.Column(db.Integer, nullable=True)
    pixel_ratio = db.Column(db.Float, nullable=True)
    hardware_concurrency = db.Column(db.Integer, nullable=True)  # Cores CPU
    device_memory = db.Column(db.Integer, nullable=True)  # RAM alternative
    gpu = db.Column(db.String(255), nullable=True)
    gpu_vendor = db.Column(db.String(255), nullable=True)
    cpu_architecture = db.Column(db.String(50), nullable=True)
    touch_support = db.Column(db.Boolean, default=False)
    max_touch_points = db.Column(db.Integer, default=0)

    # API Navigateurs & Stockage
    cookies_enabled = db.Column(db.Boolean, default=True)
    local_storage = db.Column(db.Boolean, default=True)
    session_storage = db.Column(db.Boolean, default=True)
    indexed_db = db.Column(db.Boolean, default=True)
    do_not_track = db.Column(db.String(10), nullable=True)
    languages = db.Column(db.Text, nullable=True)  # Liste complète acceptée (navigator.languages)

    # Statut matériel dynamique (lors du premier enregistrement/check)
    battery_level = db.Column(db.Float, nullable=True)
    charging = db.Column(db.Boolean, nullable=True)
    network_type = db.Column(db.String(50), nullable=True)  # wifi, cellular, ethernet
    connection_speed = db.Column(db.String(50), nullable=True)

    # Signatures cryptographiques et Canvas avancés
    webgl_vendor = db.Column(db.String(255), nullable=True)
    webgl_renderer = db.Column(db.String(255), nullable=True)
    audio_fingerprint = db.Column(db.String(255), nullable=True)
    fonts_hash = db.Column(db.String(255), nullable=True)
    canvas_hash = db.Column(db.String(255), nullable=True)
    timezone_offset = db.Column(db.Integer, nullable=True)

    # Flags d'intégrité de l'environnement (Security Signals)
    rooted = db.Column(db.Boolean, default=False, index=True)
    jailbreak = db.Column(db.Boolean, default=False, index=True)
    virtual_machine = db.Column(db.Boolean, default=False, index=True)
    emulator = db.Column(db.Boolean, default=False, index=True)
    headless = db.Column(db.Boolean, default=False, index=True)

    # Détection d'automatisation (Bots & Headless Frameworks)
    webdriver = db.Column(db.Boolean, default=False, index=True)
    selenium = db.Column(db.Boolean, default=False, index=True)
    playwright = db.Column(db.Boolean, default=False, index=True)
    puppeteer = db.Column(db.Boolean, default=False, index=True)
    automation_detected = db.Column(db.Boolean, default=False, index=True)

    # Historique de géolocalisation réseau éphémère (Derniers états connus)
    last_ip = db.Column(db.String(45), nullable=True)
    last_country = db.Column(db.String(100), nullable=True)
    last_city = db.Column(db.String(100), nullable=True)

    # Compteurs d'activité et de réputation comportementale
    accepted_views = db.Column(db.Integer, default=0)
    blocked_views = db.Column(db.Integer, default=0)
    failed_views = db.Column(db.Integer, default=0)
    warning_count = db.Column(db.Integer, default=0)
    fraud_count = db.Column(db.Integer, default=0, index=True)
    reputation = db.Column(db.Float, default=1.0)  # Coefficient multiplicateur de confiance
    risk_level = db.Column(db.String(20), default="LOW", index=True)  # LOW, MEDIUM, HIGH, CRITICAL
    last_risk_update = db.Column(db.DateTime, nullable=True)

    # Relations
    views = db.relationship("View", backref="device", lazy=True, cascade="all, delete-orphan")
    fraud_logs = db.relationship("FraudLog", backref="device", lazy=True, cascade="all, delete-orphan")
    history = db.relationship("DeviceHistory", backref="device", lazy=True, cascade="all, delete-orphan")
    sessions = db.relationship("DeviceSession", backref="device", lazy=True, cascade="all, delete-orphan")
    risk_history = db.relationship("DeviceRiskHistory", backref="device", lazy=True, cascade="all, delete-orphan")
    user_sessions = db.relationship("UserSession", backref="device", lazy=True, cascade="all, delete-orphan")


# =========================================================================
# 👁️ MODÈLE VIEW ENRICHI (ANALYSE TÉLÉMÉTRIQUE ET PAYLOADS HTTP)
# =========================================================================

class View(db.Model):
    """
    Enregistrement granulaire complet de chaque transaction de vue. 
    Contient les données comportementales de télémétrie client pour bloquer la simulation de clics.
    """
    __tablename__ = "views"

    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=False)
    sharer_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=True)
    ip_id = db.Column(db.Integer, db.ForeignKey("ip_addresses.id"), nullable=True)  # Clé étrangère vers l'IP normalisée

    # Données originales préservées pour la compatibilité stricte de vos requêtes actuelles
    viewer_ip = db.Column(db.String(45), index=True, nullable=False)
    country = db.Column(db.String(100), nullable=True, index=True)
    city = db.Column(db.String(100), nullable=True)
    isp = db.Column(db.String(150), nullable=True)
    vpn_detected = db.Column(db.Boolean, default=False, index=True)
    proxy_detected = db.Column(db.Boolean, default=False, index=True)
    datacenter_detected = db.Column(db.Boolean, default=False, index=True)
    duplicate_view = db.Column(db.Boolean, default=False)
    suspicious = db.Column(db.Boolean, default=False, index=True)
    counted = db.Column(db.Boolean, default=False, index=True)
    duration = db.Column(db.Integer, default=0)  # Temps cumulé en secondes
    viewed_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    # --- ENRICHISSEMENT DU BLOC EN-TÊTES CLIENT & CONTEXTE ---
    referer = db.Column(db.String(500), nullable=True)
    origin = db.Column(db.String(255), nullable=True)
    accept_language = db.Column(db.String(255), nullable=True)
    sec_ch_ua = db.Column(db.String(500), nullable=True)  # Client Hints (sécurité contre l'usurpation d'User-Agent)
    view_source = db.Column(db.String(50), nullable=True)  # whatsapp_web, app, embed
    campaign_position = db.Column(db.Integer, nullable=True)

    # --- TÉLÉMÉTRIE COMPORTEMENTALE (ANTI FERMES ET SIMULATEURS) ---
    network_latency = db.Column(db.Integer, nullable=True)  # Latence mesurée en ms (anti-proxys lents)
    connection_type = db.Column(db.String(50), nullable=True)  # cellular, wifi, etc.
    screen_orientation = db.Column(db.String(20), nullable=True)  # portrait, landscape
    watch_percent = db.Column(db.Float, nullable=True)  # % global de complétion de visionnage
    scroll_activity = db.Column(db.Boolean, default=False)
    interaction_detected = db.Column(db.Boolean, default=False)  # Global flag
    mouse_activity = db.Column(db.Boolean, default=False)  # Présence de courbes de mouvements naturelles (anti-sélénium)
    touch_activity = db.Column(db.Boolean, default=False)
    keyboard_activity = db.Column(db.Boolean, default=False)

    # --- PIVOT DÉCISIONNEL MOTEUR ANTI-FRAUDE ---
    duplicate_reason = db.Column(db.String(100), nullable=True)
    validation_reason = db.Column(db.String(255), nullable=True)
    fraud_score = db.Column(db.Float, default=0.0, index=True)  # Calculé par le moteur asynchrone
    decision_time = db.Column(db.Integer, nullable=True)  # Temps système requis pour valider le calcul (ms)
    processing_time = db.Column(db.Integer, nullable=True)

    # --- SUIVI DE L'AUDIT HUMAIN / MODÉRATION ---
    reviewed = db.Column(db.Boolean, default=False, index=True)
    reviewed_by = db.Column(db.Integer, nullable=True)  # ID du modérateur ou de l'admin
    reviewed_at = db.Column(db.DateTime, nullable=True)

    # Configuration des Index Multi-Colonnes pour de hautes performances
    __table_args__ = (
        Index("idx_campaign_viewed", "campaign_id", "viewed_at"),
        Index("idx_campaign_device", "campaign_id", "device_id"),
        Index("idx_campaign_ip", "campaign_id", "ip_id"),
        Index("idx_device_viewed", "device_id", "viewed_at"),
    )


# =========================================================================
# 🛡️ MODÈLE FRAUDLOG ENRICHI (SIGNATURES D'ATTAQUES ET LOGS BRUTS)
# =========================================================================

class FraudLog(db.Model):
    """
    Journal d'audit des attaques de fraude détectées sur la plateforme.
    Permet d'alimenter les algorithmes de Machine Learning par analyse rétrospective.
    """
    __tablename__ = "fraud_logs"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)  
    
    reason = db.Column(db.String(255), nullable=False)  
    severity = db.Column(db.String(20), nullable=False, default="LOW", index=True)  # LOW, MEDIUM, HIGH, CRITICAL
    ip = db.Column(db.String(45), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    # --- EXTENSIONS D'ARCHITECTURE SIEM ET MACHINE LEARNING ---
    fraud_code = db.Column(db.String(50), nullable=True, index=True)  # Ex: FR-001, BOT-SEL, NET-VPN
    fraud_category = db.Column(db.String(100), nullable=True, index=True)  # Automation, Repetitive, Network
    risk_score = db.Column(db.Float, default=0.0, index=True)
    detected_by = db.Column(db.String(50), nullable=True)  # Engine_V1, Manual, Threshold_Check
    
    # Flags opérationnels
    automatic = db.Column(db.Boolean, default=True)
    manual_review = db.Column(db.Boolean, default=False)
    resolved = db.Column(db.Boolean, default=False, index=True)
    resolved_at = db.Column(db.DateTime, nullable=True)
    resolved_by = db.Column(db.Integer, nullable=True)
    
    notes = db.Column(db.Text, nullable=True)
    raw_data = db.Column(db.Text, nullable=True)  # Dump texte brut
    json_data = db.Column(db.JSON, nullable=True)  # Payload JSON structuré de l'anomalie


# =========================================================================
# 📜 MODÈLES D'HISTORIQUE ET DE TRAÇABILITÉ DES APPAREILS
# =========================================================================

class DeviceHistory(db.Model):
    __tablename__ = "device_history"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=False)
    change_type = db.Column(db.String(100), nullable=False, index=True)  
    old_value = db.Column(db.Text, nullable=True)
    new_value = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class DeviceRiskHistory(db.Model):
    """
    Enregistre les variations successives du score de confiance d'un terminal.
    Indispensable pour calculer des courbes comportementales dans le temps.
    """
    __tablename__ = "device_risk_history"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=False)
    old_score = db.Column(db.Float, nullable=False)
    new_score = db.Column(db.Float, nullable=False)
    reason = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class DeviceSession(db.Model):
    __tablename__ = "device_sessions"

    id = db.Column(db.Integer, primary_key=True)
    device_id = db.Column(db.Integer, db.ForeignKey("devices.id"), nullable=False)
    fingerprint = db.Column(db.String(255), nullable=False, index=True)
    ip = db.Column(db.String(45), nullable=False)
    login_time = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    logout_time = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.utcnow() + timedelta(days=30))
    active = db.Column(db.Boolean, default=True, index=True)

class SystemConfig(db.Model):
    """
    Table de configuration globale permettant à l'administrateur
    de modifier dynamiquement les tarifs et commissions du site.
    """
    __tablename__ = "system_config"

    id = db.Column(db.Integer, primary_key=True)

    # =========================================================================
    # 🆕 TARIFICATION PAR CLIC (remplace l'ancienne tarification par vue)
    # Prix facturé à l'ANNONCEUR pour chaque clic généré, selon le type de contenu
    # =========================================================================
    cost_per_click_video = db.Column(db.Float, default=3.0)  # Option A : Vidéo
    cost_per_click_photo = db.Column(db.Float, default=1.0)  # Option B : Photo / Image
    cost_per_click_text = db.Column(db.Float, default=1.0)   # Option C : Texte statut pro

    # =========================================================================
    # 🆕 RÉMUNÉRATION DU PARTAGEUR PAR CLIC, selon le type de contenu qu'il a partagé
    # Crédité automatiquement sur son portefeuille à chaque clic généré
    # =========================================================================
    reward_per_click_video = db.Column(db.Float, default=1.0)  # Option A : Vidéo
    reward_per_click_photo = db.Column(db.Float, default=0.4)  # Option B : Photo / Image
    reward_per_click_text = db.Column(db.Float, default=0.3)   # Option C : Texte statut pro

    commission_rate = db.Column(db.Float, default=10.0)     # Par défaut 10%
    referral_reward_rate = db.Column(db.Float, default=3.0) # Par défaut 3% du montant total de la commission

    # =========================================================================
    # 🆕 PARRAINAGE PARTAGEUR → PARTAGEUR : montant FIXE (distinct du % ci-dessus,
    # qui ne s'applique qu'au parrainage d'un annonceur). Crédité immédiatement
    # à l'inscription du filleul partageur — voir crediter_parrainage_partageur()
    # dans app.py. Colonne ajoutée le 19/09/2026, pas encore utilisée par le code
    # tant que les étapes suivantes ne sont pas déployées.
    # =========================================================================
    referral_reward_partageur_fixe = db.Column(db.Float, default=200.0, nullable=False)

    # 🆕 Seuil minimum de retrait pour les partageurs (portefeuille)
    minimum_withdrawal_amount = db.Column(db.Float, default=500.0)

    # =========================================================================
    # 🛡️ GARDE-FOUS ANTI-FRAUDE SUR LES CLICS
    #
    # Les liens de tracking sont publics et chaque clic paie le partageur : sans
    # ces limites, il suffit d'ouvrir son propre lien en boucle pour se créditer.
    # Réglables ici pour pouvoir être resserrés sans redéployer.
    # =========================================================================

    # Un même couple (partage, adresse IP) n'est payé qu'une fois par fenêtre.
    # C'est la protection principale.
    click_dedup_hours = db.Column(db.Integer, default=24)

    # Plafond de clics payés par partage et par jour : borne ce qu'un partageur
    # peut gagner sur une campagne même en changeant d'adresse IP.
    max_paid_clicks_per_share_per_day = db.Column(db.Integer, default=50)

    # Plafond de clics payés par adresse IP et par jour, toutes campagnes
    # confondues : borne une machine qui ferait le tour des campagnes.
    max_paid_clicks_per_ip_per_day = db.Column(db.Integer, default=20)

    # Délai minimal entre deux clics payés sur un même partage (anti-rafale).
    min_seconds_between_paid_clicks = db.Column(db.Integer, default=20)

    # =========================================================================
    # QUALITÉ DES CLICS : éviter qu'un partageur fasse cliquer ses proches
    #
    # Part maximale de l'objectif d'une campagne qu'un seul partageur peut
    # obtenir (en %, 0 = pas de limite). Au-delà, ses clics ne sont ni payés
    # ni comptés : ils reviennent aux autres partageurs. Le plancher évite de
    # bloquer les petites campagnes : la limite n'est jamais inférieure à
    # plancher_clics_par_partageur clics.
    # =========================================================================
    part_max_objectif_par_partageur = db.Column(db.Integer, nullable=False, default=25)
    plancher_clics_par_partageur = db.Column(db.Integer, nullable=False, default=30)

    # Un partageur mal noté par les annonceurs (voir partageur_en_retrait dans
    # main.py) ne voit les nouvelles campagnes qu'après ce délai, en heures.
    delai_campagnes_partageur_en_retrait = db.Column(db.Integer, nullable=False, default=24)

    # =========================================================================
    # 🆕 EXIGENCE DE PREUVE DE PARTAGE (capture d'écran de fin de journée)
    #
    # True (défaut) : chaque partageur doit envoyer sa capture de fin de
    # journée avant que ses clics payables ne soient crédités à son
    # portefeuille — c'est le comportement actuel, inchangé.
    #
    # False : les clics payables sont crédités automatiquement, sans preuve
    # à fournir. Réservé au VRAI super-admin uniquement (jamais un
    # sous-admin, quelles que soient ses permissions) — voir la route de
    # bascule dans app.py.
    # =========================================================================
    exiger_preuve_partage = db.Column(db.Boolean, default=True, nullable=False)

    # =========================================================================
    # 🆕 EXIGENCE DE VALIDATION ADMIN À L'INSCRIPTION (partageurs)
    #
    # True (défaut) : chaque partageur reste en attente (is_confirmed=False)
    # après son inscription, jusqu'à validation manuelle par un admin — c'est
    # le comportement actuel, inchangé.
    #
    # False : le compte partageur est confirmé et connecté automatiquement à
    # l'inscription, sans passer par la file d'attente admin. Ne s'applique
    # qu'AUX NOUVELLES inscriptions à partir du basculement — les comptes déjà
    # en attente à ce moment-là restent en attente, à traiter manuellement.
    # Réservé au VRAI super-admin uniquement (jamais un sous-admin) — voir la
    # route de bascule dans app.py.
    # =========================================================================
    exiger_validation_partageur = db.Column(db.Boolean, default=True, nullable=False)

    # Classement du mois : nombre minimum de jours avec au moins un clic
    # validé pour pouvoir recevoir une récompense. Le classement affiche tout
    # le monde, ce seuil ne joue que sur l'attribution des récompenses.
    classement_jours_actifs_min = db.Column(db.Integer, nullable=False, default=10)
    # Lots par département : il faut ce nombre de participants remplissant les
    # conditions pour que le lot d'un département soit ouvert, et on n'ouvre
    # pas plus de lots que ce plafond (les départements les plus actifs).
    classement_participants_min = db.Column(db.Integer, nullable=False, default=5)
    classement_lots_departement_max = db.Column(db.Integer, nullable=False, default=5)

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @classmethod
    def get_config(cls):
        """Récupère la configuration actuelle ou en crée une par défaut si vide."""
        config = cls.query.first()
        if not config:
            config = cls(
                cost_per_click_video=3.0,
                cost_per_click_photo=1.0,
                cost_per_click_text=1.0,
                reward_per_click_video=1.0,
                reward_per_click_photo=0.4,
                reward_per_click_text=0.3,
                commission_rate=10.0,
                referral_reward_rate=3.0,
                referral_reward_partageur_fixe=200.0,
                minimum_withdrawal_amount=500.0,
                click_dedup_hours=24,
                max_paid_clicks_per_share_per_day=50,
                max_paid_clicks_per_ip_per_day=20,
                min_seconds_between_paid_clicks=20,
                exiger_preuve_partage=True,
                exiger_validation_partageur=True,
            )
            db.session.add(config)
            db.session.commit()
        return config


class WalletTransaction(db.Model):
    """
    Journal complet et immuable de tout mouvement sur le portefeuille d'un utilisateur.
    Sert de preuve en cas de litige (crédit non reçu, retrait contesté, etc.).
    """
    __tablename__ = "wallet_transactions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    amount = db.Column(db.Float, nullable=False)  # Positif = crédit, négatif = débit
    balance_after = db.Column(db.Float, nullable=False)  # Solde après l'opération, pour audit

    transaction_type = db.Column(db.String(30), nullable=False, index=True)
    # "click_reward", "referral_reward", "withdrawal"

    campaign_click_id = db.Column(db.Integer, db.ForeignKey("campaign_clicks.id"), nullable=True)
    description = db.Column(db.String(255), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship("User", backref=db.backref("wallet_transactions", lazy=True, cascade="all, delete-orphan"))

    def __repr__(self):
        return f"<WalletTransaction user_id={self.user_id} amount={self.amount}>"



class VideoGenerationConfig(db.Model):
    """
    Table de configuration pour l'Option A (Génération de vidéo à partir d'images).
    Permet à l'admin de basculer entre gratuité et abonnements payants.
    """
    __tablename__ = "video_generation_config"

    id = db.Column(db.Integer, primary_key=True)
    
    # Mode de tarification : "free" ou "subscription"
    pricing_mode = db.Column(db.String(20), default="free", nullable=False)
    
    # Tarifs d'abonnements (en XOF / FCFA)
    monthly_price = db.Column(db.Float, default=5000.0) # ex: 5 000 FCFA / mois
    yearly_price = db.Column(db.Float, default=45000.0) # ex: 45 000 FCFA / an
    
    # Système de promotion
    promo_active = db.Column(db.Boolean, default=False)
    promo_percentage = db.Column(db.Float, default=0.0) # Pourcentage de réduction (ex: 20 pour 20%)

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @classmethod
    def get_config(cls):
        """Récupère la configuration actuelle ou en crée une par défaut (gratuite)."""
        config = cls.query.first()
        if not config:
            config = cls(
                pricing_mode="free",
                monthly_price=5000.0,
                yearly_price=45000.0,
                promo_active=False,
                promo_percentage=0.0
            )
            db.session.add(config)
            db.session.commit()
        return config        


# =========================================================================
# 💳 MODÈLES DE PAIEMENT FADAPAY ET ABONNEMENTS
# =========================================================================




class UserSubscription(db.Model):
    """
    Gère le statut de l'abonnement actif d'un utilisateur 
    pour la fonctionnalité Option A (Génération vidéo).
    """
    __tablename__ = "user_subscriptions"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, unique=True)
    
    plan_type = db.Column(db.String(20), nullable=False) # "monthly" ou "yearly"
    is_active = db.Column(db.Boolean, default=True, index=True)
    
    start_date = db.Column(db.DateTime, default=datetime.utcnow)
    end_date = db.Column(db.DateTime, nullable=False)
    
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", backref=db.backref("subscription", uselist=False))


# =========================================================================
# 💸 MODÈLE DE DEMANDE DE RÉCLAMATION / REMBOURSEMENT
# =========================================================================

class RefundRequest(db.Model):
    """
    Stocke les demandes de réclamation soumises par les annonceurs 
    pour les campagnes refusées par l'administrateur.
    """
    __tablename__ = "refund_requests"

    id = db.Column(db.Integer, primary_key=True)
    campaign_id = db.Column(db.Integer, db.ForeignKey("campaigns.id"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)

    reason = db.Column(db.Text, nullable=False) # Explication/Justification de l'annonceur
    payment_method_details = db.Column(db.String(255), nullable=True) # Ex: Numéro Momo/Card pour le remboursement

    # Statut : "pending", "approved", "processed", "rejected"
    status = db.Column(db.String(20), default="pending", index=True)
    admin_notes = db.Column(db.Text, nullable=True) # Remarques de l'admin lors du traitement

    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user = db.relationship("User", backref=db.backref("refund_requests", lazy=True))

class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)

    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(20), default="info")  # info, success, warning, danger
    link = db.Column(db.String(255), nullable=True)
    is_read = db.Column(db.Boolean, default=False, index=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship(
        "User",
        backref=db.backref("notifications", lazy=True, cascade="all, delete-orphan")
    )

    def __repr__(self):
        return f"<Notification #{self.id} pour user_id={self.user_id}>"


class ZonePartageur(db.Model):
    """Zones supplémentaires d'un partageur (au plus ZONES_MAX - 1).

    La zone principale reste dans User.province / User.commune, remplies à
    l'inscription : rien ne change pour les comptes existants. Un partageur
    voit les campagnes qui ciblent l'une quelconque de ses zones (voir
    zones_du_partageur et campagne_cible_utilisateur dans main.py).
    """
    __tablename__ = "zones_partageur"

    ZONES_MAX = 3

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    province = db.Column(db.String(100), nullable=False)
    commune = db.Column(db.String(100), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship(
        "User",
        backref=db.backref("zones_supplementaires", lazy=True, cascade="all, delete-orphan",
                           order_by="ZonePartageur.id")
    )

    __table_args__ = (
        UniqueConstraint("user_id", "commune", name="uq_zone_partageur_commune"),
    )

    def __repr__(self):
        return f"<ZonePartageur user_id={self.user_id} {self.province}/{self.commune}>"



class SignalementPartageur(db.Model):
    """Un annonceur signale un partageur dont les clics ne lui amènent pas de
    vrais clients. L'admin vérifie, puis annule ses clics (non payés et
    rendus à l'objectif de l'annonceur) ou rejette le signalement."""
    __tablename__ = "signalements_partageur"

    id = db.Column(db.Integer, primary_key=True)
    campaign_share_id = db.Column(db.Integer, db.ForeignKey("campaign_shares.id"), nullable=False, index=True)
    annonceur_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    motif = db.Column(db.Text, nullable=False)

    # "en_attente" | "clics_annules" | "rejete"
    statut = db.Column(db.String(20), nullable=False, default="en_attente", index=True)
    note_admin = db.Column(db.Text, nullable=True)
    clics_annules = db.Column(db.Integer, nullable=False, default=0)
    montant_repris = db.Column(db.Float, nullable=False, default=0.0)
    traite_par_admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    traite_le = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    share = db.relationship(
        "CampaignShare",
        backref=db.backref("signalements", lazy=True, cascade="all, delete-orphan")
    )
    annonceur = db.relationship("User", foreign_keys=[annonceur_id])
    traite_par = db.relationship("User", foreign_keys=[traite_par_admin_id])

    def __repr__(self):
        return f"<SignalementPartageur share={self.campaign_share_id} statut={self.statut}>"


class Annonce(db.Model):
    """Message de l'équipe Pubwek aux utilisateurs : une information
    importante, ou une courte enquête de satisfaction. Affiché en bandeau
    flottant à chaque connexion tant que l'utilisateur ne l'a pas lu (ou n'a
    pas répondu), et envoyé aussi dans ses notifications."""
    __tablename__ = "annonces"

    TYPES = {"information": "Information importante", "enquete": "Enquête de satisfaction"}
    PUBLICS = {"tous": "Tous les utilisateurs", "annonceurs": "Annonceurs", "partageurs": "Partageurs"}
    NOTES = {
        1: ("sentiment_very_dissatisfied", "Pas du tout satisfait"),
        2: ("sentiment_dissatisfied", "Peu satisfait"),
        3: ("sentiment_neutral", "Moyennement satisfait"),
        4: ("sentiment_satisfied", "Satisfait"),
        5: ("sentiment_very_satisfied", "Très satisfait"),
    }

    id = db.Column(db.Integer, primary_key=True)
    type = db.Column(db.String(20), nullable=False, default="information")
    public = db.Column(db.String(20), nullable=False, default="tous")
    titre = db.Column(db.String(120), nullable=False)
    accroche = db.Column(db.String(160), nullable=False)  # une ligne, dans le bandeau
    contenu = db.Column(db.Text, nullable=False)          # {nom} devient le nom de chacun
    question = db.Column(db.String(200), nullable=True)   # enquête uniquement
    active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    nb_destinataires = db.Column(db.Integer, nullable=False, default=0)
    created_by_admin_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    cloturee_le = db.Column(db.DateTime, nullable=True)

    @property
    def est_enquete(self):
        return self.type == "enquete"

    def __repr__(self):
        return f"<Annonce #{self.id} {self.type} {self.public}>"


class ReponseAnnonce(db.Model):
    """Ce qu'un utilisateur a fait d'une annonce : vue, lue, notée."""
    __tablename__ = "reponses_annonce"

    id = db.Column(db.Integer, primary_key=True)
    annonce_id = db.Column(db.Integer, db.ForeignKey("annonces.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    vue_le = db.Column(db.DateTime, default=datetime.utcnow)
    lue_le = db.Column(db.DateTime, nullable=True)        # information : « J'ai compris »
    note = db.Column(db.Integer, nullable=True)           # enquête : 1 à 5
    commentaire = db.Column(db.Text, nullable=True)
    repondu_le = db.Column(db.DateTime, nullable=True)

    annonce = db.relationship(
        "Annonce", backref=db.backref("reponses", lazy=True, cascade="all, delete-orphan")
    )
    user = db.relationship(
        "User", backref=db.backref("reponses_annonce", lazy=True, cascade="all, delete-orphan")
    )

    __table_args__ = (
        UniqueConstraint("annonce_id", "user_id", name="uq_reponse_annonce_user"),
    )

    @property
    def terminee(self):
        return bool(self.lue_le or self.repondu_le)


class SaisonClassement(db.Model):
    """Récompenses d'un mois de classement, saisies par l'admin.

    Les récompenses changent d'un mois à l'autre : ce sont des textes libres
    (« Un forfait internet de 10 Go », « 5 000 clics offerts »...). Un champ
    vide n'est simplement pas affiché sur la page publique.
    """
    __tablename__ = "saisons_classement"

    id = db.Column(db.Integer, primary_key=True)
    mois = db.Column(db.String(7), unique=True, nullable=False, index=True)  # "2026-11"
    recompense_premier = db.Column(db.String(160), nullable=True)
    recompense_podium = db.Column(db.String(160), nullable=True)       # 2e et 3e places
    recompense_departement = db.Column(db.String(160), nullable=True)  # départements qualifiés
    recompense_revelation = db.Column(db.String(160), nullable=True)
    recompense_commerces = db.Column(db.String(160), nullable=True)    # commerces à l'honneur
    resultats_publies_le = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def recompenses(self):
        """Liste (rang, libellé, récompense) des récompenses renseignées."""
        lignes = (
            ("premier", "1re place", self.recompense_premier),
            ("podium", "2e et 3e places", self.recompense_podium),
            ("departement", "Lot par département", self.recompense_departement),
            ("revelation", "Révélation du mois", self.recompense_revelation),
        )
        return [(cle, libelle, texte) for cle, libelle, texte in lignes if texte and texte.strip()]

class ExclusionClassement(db.Model):
    """Compte écarté par l'admin du classement d'un mois, avec son motif."""
    __tablename__ = "exclusions_classement"

    id = db.Column(db.Integer, primary_key=True)
    mois = db.Column(db.String(7), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    motif = db.Column(db.String(300), nullable=False)
    admin_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (UniqueConstraint("mois", "user_id", name="uq_exclusion_classement"),)


class ResultatClassement(db.Model):
    """Place officielle, figée à la publication des résultats d'un mois.

    Un clic annulé ou un compte modifié après coup n'y change plus rien.
    L'affichage public revérifie seulement que la personne accepte toujours
    d'apparaître. `nom` sert de trace à l'admin si le compte disparaît.
    """
    __tablename__ = "resultats_classement"

    id = db.Column(db.Integer, primary_key=True)
    mois = db.Column(db.String(7), nullable=False, index=True)
    categorie = db.Column(db.String(12), nullable=False)   # benin | departement | revelation | commerce
    departement = db.Column(db.String(100), nullable=False, default="")
    rang = db.Column(db.Integer, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    nom = db.Column(db.String(150), nullable=False)
    commune_affichee = db.Column(db.String(100), nullable=False, default="")
    clics = db.Column(db.Integer, nullable=False, default=0)
    jours = db.Column(db.Integer, nullable=False, default=0)
    distinction = db.Column(db.String(20), nullable=True)   # commerces : contacte | fidele | nouveau
    detail = db.Column(db.String(80), nullable=True)
    recompense = db.Column(db.String(160), nullable=True)
    remise_le = db.Column(db.DateTime, nullable=True)
    remise_admin_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Cette unicité bloque aussi une double publication simultanée.
    __table_args__ = (
        UniqueConstraint("mois", "categorie", "departement", "rang", name="uq_resultat_classement"),
    )
