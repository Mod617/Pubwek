import os
import re
import io
import qrcode
import base64
import hmac
import hashlib
import uuid
import uuid as uuidlib
import random
import html
import secrets
import logging
import urllib.parse
import threading
import time
import requests
import math
import subprocess
import json
import tempfile
import shutil
from datetime import datetime, UTC, timedelta
from xhtml2pdf import pisa
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor

from flask import (
    Flask, current_app, flash, jsonify, redirect, render_template, 
    request, url_for, abort, send_from_directory, session, make_response
)
from flask_bcrypt import Bcrypt
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from flask_talisman import Talisman
from flask_wtf import CSRFProtect
from markupsafe import Markup, escape
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from zoneinfo import ZoneInfo

from benin_communes import DEPARTEMENTS_COMMUNES, toutes_les_communes, commune_appartient_a
import classement as classement_mois

from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from config import Config
from forms import (
    LoginForm,
    RegisterForm,
    LONGUEUR_MIN_MOT_DE_PASSE,
    MESSAGE_NUMERO_INVALIDE,
    numero_whatsapp_valide,
)
from models import (
    AccountDeletionRequest,
    Annonce,
    ReponseAnnonce,
    Campaign,
    CampaignClick,
    CampaignShare,
    ContactMessage,          # 🆕
    ContactEchange,          # 🆕 fil de conversation du support
    Notification,
    RefundRequest,
    SystemConfig,
    Transaction,
    UploadedFile,
    CampaignShareProof,
    DocumentCertification,
    PushSubscription,
    User,
    masquer_pseudo,
    nouveau_code_public,
    UserSubscription,
    WalletTransaction,
    SignalementPartageur,
    SaisonClassement,
    ExclusionClassement,
    ResultatClassement,
    WithdrawalRequest,
    ZonePartageur,
    db,
)

from fedapay_client import creer_transaction, generer_lien_paiement, verifier_transaction

import bleach
from PIL import Image as PILImage
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy import func
from werkzeug.security import generate_password_hash, check_password_hash
from markupsafe import Markup, escape

# FIX: Protection contre les Decompression Bombs (images très compressées)
PILImage.MAX_IMAGE_PIXELS = 50_000_000

# =========================================================================
# 🔒 LOGGING SÉCURISÉ 
# =========================================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger(__name__)

# =========================================================================
# L'application Flask est construite par create_app() plus bas dans ce fichier.
#
# Une première instance était créée ici et recevait un @app.after_request ainsi
# qu'une route /render-assets, puis la variable `app` était réaffectée par
# create_app() : tout ce qui était enregistré ici était donc silencieusement
# perdu. Ne rien enregistrer sur `app` avant sa création effective.
# =========================================================================

# =========================================================================
# 🎬 Génération vidéo
# =========================================================================


# Verrou par utilisateur pour empêcher les générations simultanées
video_locks = {}
video_locks_mutex = threading.Lock()


# Bornes du nombre de clics achetables pour une campagne
MIN_CLICS_CAMPAGNE = 100
MAX_CLICS_CAMPAGNE = 1_000_000

# Taille maximale des images (pixels)
MAX_IMAGE_DIMENSION = 8000



# =========================================================================
# ⚙️ Configuration
# =========================================================================

bcrypt = Bcrypt()
csrf = CSRFProtect()
login_manager = LoginManager()

# Les compteurs vont dans Redis quand REDIS_URL est defini : en memoire, ils
# repartent a zero a chaque redemarrage et chaque worker a les siens, ce qui
# rend la limite inoperante des qu'il y a plus d'un processus.
limiter = Limiter(
    get_remote_address,
    default_limits=["10000 per day", "1000 per hour"],
    storage_uri=os.getenv("REDIS_URL", "memory://"),
    strategy="fixed-window",
    in_memory_fallback_enabled=True,
    swallow_errors=True,
)


# =========================================================================
# 🧹 Nettoyage automatique des fichiers temporaires
# =========================================================================

FICHIERS_MAX_AGE_SECONDES = 7 * 24 * 3600  # 7 jours


def fichiers_encore_utilises():
    """Noms de fichiers référencés par un profil ou une campagne.

    Doit être appelé dans un contexte d'application.
    """
    utilises = set()

    for utilisateur in User.query.all():
        for nom in (utilisateur.logo, utilisateur.cover_photo, utilisateur.profile_picture):
            if nom:
                utilises.add(os.path.basename(nom.strip()))

    for campagne in Campaign.query.all():
        for nom in (campagne.media_files or "").split(","):
            if nom.strip():
                utilises.add(os.path.basename(nom.strip()))
        if campagne.generated_video:
            utilises.add(os.path.basename(campagne.generated_video.strip()))

    return utilises


def nettoyer_fichiers_anciens(application, upload_folder, max_age_secondes=FICHIERS_MAX_AGE_SECONDES):
    """Supprime les fichiers anciens ET devenus inutiles.

    L'ancienne version supprimait tout fichier de plus de 7 jours, sans
    vérifier s'il servait encore : les visuels d'une campagne de 30 jours
    disparaissaient donc en pleine diffusion. On épargne désormais tout
    fichier référencé par un profil ou une campagne, quel que soit son âge.
    """
    now = time.time()
    supprimes = 0

    try:
        with application.app_context():
            proteges = fichiers_encore_utilises()

            for nom in os.listdir(upload_folder):
                chemin = os.path.join(upload_folder, nom)
                if not os.path.isfile(chemin):
                    continue
                if nom in proteges:
                    continue
                if now - os.path.getmtime(chemin) <= max_age_secondes:
                    continue

                os.remove(chemin)
                UploadedFile.query.filter_by(filename=nom).delete()
                supprimes += 1
                logger.info("Fichier temporaire supprimé : %s", nom)

            if supprimes:
                db.session.commit()
                logger.info("Nettoyage : %d fichier(s) supprimé(s).", supprimes)
    except Exception as e:
        logger.warning("Erreur nettoyage fichiers : %s", e)

    return supprimes


def lancer_nettoyage_periodique(application, upload_folder, intervalle_secondes=3600):
    """Lance un thread de nettoyage automatique toutes les intervalle_secondes."""
    def _boucle():
        while True:
            time.sleep(intervalle_secondes)
            nettoyer_fichiers_anciens(application, upload_folder)
    t = threading.Thread(target=_boucle, daemon=True)
    t.start()

# =========================================================================
# 🔒 Validation des fichiers uploadés
# =========================================================================

ALLOWED_IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.avif', '.bmp', '.tiff', '.gif', '.jfif'}
ALLOWED_IMAGE_MIMES = {'image/png', 'image/jpeg', 'image/webp', 'image/avif', 'image/bmp', 'image/tiff', 'image/gif'}

# Taille max globale des uploads : 50 Mo
MAX_UPLOAD_SIZE = 50 * 1024 * 1024


def valider_image(file_storage):
    """Vérifie extension, MIME et contenu réel du fichier image via PIL."""
    ext = os.path.splitext(file_storage.filename)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return False, "Extension non autorisée."
    mime = file_storage.mimetype or ""
    if mime and mime not in ALLOWED_IMAGE_MIMES:
        return False, "Type MIME non autorisé."
    # Vérification du contenu réel avec PIL
    try:
        file_storage.stream.seek(0)
        with PILImage.open(file_storage.stream) as img:
            img.verify()
        file_storage.stream.seek(0)
    except Exception:
        return False, "Contenu du fichier invalide (non image)."
    return True, None




# =========================================================================
# 🔒 Validation stricte des vidéos uploadées directement par l'annonceur
# =========================================================================

ALLOWED_VIDEO_EXTENSIONS = {'.mp4', '.mov', '.webm'}
ALLOWED_VIDEO_MIMES = {'video/mp4', 'video/quicktime', 'video/webm'}
MAX_VIDEO_DURATION_SECONDES = 30
MAX_VIDEO_SIZE_MO = 40


def valider_video(file_storage, max_duration=MAX_VIDEO_DURATION_SECONDES, max_size_mo=MAX_VIDEO_SIZE_MO):
    """
    Vérifie une vidéo uploadée en profondeur, PAS seulement par son extension :
      1. Extension et type MIME déclarés (première barrière, facilement falsifiable seule)
      2. Taille du fichier
      3. Analyse RÉELLE du contenu binaire via ffprobe (ffmpeg) : si le fichier n'est
         pas un vrai conteneur vidéo décodable, ffprobe échoue — peu importe son nom
         ou son extension. C'est ce qui bloque un fichier malveillant renommé en .mp4.
      4. Durée réelle du flux vidéo (pas la durée déclarée par le client) ≤ max_duration

    Retourne (ok: bool, message_erreur: str|None, chemin_temporaire: str|None).
    Si ok=True, chemin_temporaire pointe vers un fichier temporaire déjà validé,
    à déplacer par l'appelant vers son emplacement final (ou à supprimer si annulé).
    """
    ext = os.path.splitext(file_storage.filename)[1].lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        return False, "Extension vidéo non autorisée (formats acceptés : mp4, mov, webm).", None

    mime = file_storage.mimetype or ""
    if mime and mime not in ALLOWED_VIDEO_MIMES:
        return False, "Type de fichier non reconnu comme vidéo valide.", None

    file_storage.stream.seek(0, 2)
    taille = file_storage.stream.tell()
    file_storage.stream.seek(0)
    max_bytes = max_size_mo * 1024 * 1024

    if taille == 0:
        return False, "Fichier vide.", None
    if taille > max_bytes:
        return False, f"Vidéo trop volumineuse (max {max_size_mo} Mo).", None

    # Écriture dans un fichier temporaire pour analyse réelle du contenu par ffprobe
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(tmp_fd, "wb") as tmp_file:
            tmp_file.write(file_storage.stream.read())
        file_storage.stream.seek(0)

        try:
            result = subprocess.run(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "stream=codec_type",
                    "-show_entries", "format=duration",
                    "-of", "json",
                    tmp_path,
                ],
                capture_output=True, text=True, timeout=15,
            )
        except FileNotFoundError:
            os.remove(tmp_path)
            return False, "Analyse vidéo indisponible sur le serveur (ffprobe introuvable).", None
        except subprocess.TimeoutExpired:
            os.remove(tmp_path)
            return False, "Analyse du fichier trop longue, fichier suspect rejeté.", None

        if result.returncode != 0:
            os.remove(tmp_path)
            return False, "Contenu invalide : ce fichier n'est pas une vidéo exploitable.", None

        try:
            info = json.loads(result.stdout)
        except Exception:
            os.remove(tmp_path)
            return False, "Impossible d'analyser le contenu du fichier.", None

        streams = info.get("streams", [])
        if not any(s.get("codec_type") == "video" for s in streams):
            os.remove(tmp_path)
            return False, "Aucun flux vidéo valide détecté dans ce fichier.", None

        duration_str = info.get("format", {}).get("duration")
        try:
            duration_reelle = float(duration_str)
        except (TypeError, ValueError):
            os.remove(tmp_path)
            return False, "Durée de la vidéo introuvable ou fichier corrompu.", None

        if duration_reelle > max_duration + 0.5:  # petite tolérance d'encodage
            os.remove(tmp_path)
            return False, (
                f"La vidéo dépasse {max_duration} secondes "
                f"(durée détectée : {duration_reelle:.1f}s). Raccourcissez-la avant de réessayer."
            ), None

        return True, None, tmp_path

    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise



def generer_nom_unique(filename):
    """Génère un nom de fichier unique basé sur UUID pour éviter les collisions."""
    ext = os.path.splitext(secure_filename(filename))[1].lower()
    return f"{uuid.uuid4().hex}{ext}"


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # FIX: Limite globale de taille des uploads (50 Mo)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_SIZE

    # Les drapeaux SESSION_COOKIE_SECURE / REMEMBER_COOKIE_SECURE sont définis
    # dans Config et suivent ENV : actifs en production, inactifs en local.

    # L'application tourne derrière un tunnel (Cloudflare / ngrok) ou un reverse
    # proxy. Sans ProxyFix, request.remote_addr renvoie l'adresse du proxy —
    # identique pour tous les visiteurs — ce qui rend la limitation de débit
    # globale (5 échecs bloquent tout le monde) et les IP journalisées inutiles.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    # 🆕 Configuration Gmail SMTP pour l'envoi d'emails (mot de passe oublié, etc.)
    app.config.update(
        MAIL_SERVER="smtp.gmail.com",
        MAIL_PORT=587,
        MAIL_USE_TLS=True,
        MAIL_USERNAME=os.environ.get("MAIL_USERNAME"),
        MAIL_PASSWORD=os.environ.get("MAIL_PASSWORD"),
        MAIL_DEFAULT_SENDER=os.environ.get("MAIL_DEFAULT_SENDER"),
    )

    db.init_app(app)
    bcrypt.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)

    login_manager.init_app(app)
    login_manager.login_view = "login"

    # =========================================================================
    # 🔒 En-têtes de sécurité HTTP
    #
    # Le niveau suit ENV plutôt qu'un bloc à décommenter à la main : un bloc
    # commenté finit toujours par être oublié le jour du déploiement.
    # =========================================================================
    # Plus aucun domaine externe : Tailwind est compile en local et les
    # polices sont auto-hebergees depuis la refonte (static/fonts/).
    csp = {
        "default-src": ["'self'"],
        "style-src":   ["'self'", "'unsafe-inline'"],
        "script-src":  ["'self'", "'unsafe-inline'"],
        "img-src":     ["'self'", "data:", "blob:"],
        "media-src":   ["'self'", "blob:", "data:"],
        "font-src":    ["'self'", "data:"],
    }

    Talisman(
        app,
        content_security_policy=csp,
        # Nonce désactivé : la CSP ci-dessus s'appuie sur 'unsafe-inline', que
        # l'ajout d'un nonce annulerait.
        content_security_policy_nonce_in=[],
        force_https=Config.IS_PRODUCTION,
        strict_transport_security=Config.IS_PRODUCTION,
        strict_transport_security_max_age=31536000,
    )

    # FIX: Dossier d'upload hors de static/ pour éviter l'accès public direct
    UPLOAD_FOLDER = os.path.join(os.getcwd(), "uploads_secure")
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

    @login_manager.user_loader
    def load_user(identifiant):
        """Recharge l'utilisateur d'une session.

        L'identifiant de session vaut "<id>|<empreinte du mot de passe>" (voir
        User.get_id). Si l'empreinte ne correspond plus, c'est que le mot de
        passe a changé depuis l'ouverture de la session : on refuse, ce qui
        déconnecte partout après une réinitialisation.

        Les sessions au format ancien (identifiant numérique seul) sont
        également refusées : elles ne portent aucune empreinte.
        """
        if not identifiant or "|" not in str(identifiant):
            return None

        brut_id, _, empreinte = str(identifiant).partition("|")
        try:
            user = db.session.get(User, int(brut_id))
        except (TypeError, ValueError):
            return None

        if user is None or empreinte != user.empreinte_session():
            return None

        # 🆕 Un compte désactivé (suite à une demande de suppression approuvée)
        # ne doit plus donner accès à l'application, même si une session était
        # déjà ouverte au moment de la désactivation — vérifié à CHAQUE requête,
        # donc coupe l'accès immédiatement, sans attendre l'expiration du cookie.
        if user.is_disabled:
            return None

        return user

    return app

app = create_app()


@app.before_request
def memoriser_ip_partageur():
    """Mémorise l'adresse IP de session des partageurs.

    Sert uniquement à repérer le partageur qui clique sur son propre lien de
    tracking (voir evaluer_clic). Limité à ce rôle pour éviter une écriture
    inutile à chaque requête des autres utilisateurs, et l'écriture n'a lieu
    que si l'adresse a réellement changé.
    """
    if not current_user.is_authenticated or not current_user.a_le_profil("partageur"):
        return

    ip = ip_client()
    if ip and current_user.last_seen_ip != ip:
        current_user.last_seen_ip = ip
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()


# 🆕 Serializer pour signer/vérifier les tokens de réinitialisation de mot de passe
from itsdangerous import URLSafeTimedSerializer
reset_serializer = URLSafeTimedSerializer(app.config["SECRET_KEY"])

# Durée de validité d'un lien de réinitialisation
DUREE_LIEN_RESET_SECONDES = 3600


def empreinte_mot_de_passe(user):
    """Empreinte du mot de passe actuel (implémentée sur le modèle User)."""
    return user.empreinte_session()


def creer_jeton_reset(user):
    return reset_serializer.dumps(
        {"email": user.email, "e": empreinte_mot_de_passe(user)},
        salt="reset-password-salt",
    )


def lire_jeton_reset(token):
    """Retourne l'utilisateur visé par le jeton, ou None s'il n'est plus valable."""
    try:
        donnees = reset_serializer.loads(
            token, salt="reset-password-salt", max_age=DUREE_LIEN_RESET_SECONDES
        )
    except Exception:
        return None

    # Ancien format (simple chaîne e-mail) : refusé, il ne portait pas
    # d'empreinte et restait donc utilisable après changement du mot de passe.
    if not isinstance(donnees, dict):
        return None

    user = User.query.filter_by(email=donnees.get("email")).first()
    if not user:
        return None

    if donnees.get("e") != empreinte_mot_de_passe(user):
        # Le mot de passe a changé depuis l'émission : le lien est périmé.
        return None

    return user

# URL publique de l'application (tunnel en développement, domaine réel en
# production). Sert à construire les liens de tracking absolus insérés par les
# partageurs dans leur statut WhatsApp.
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://127.0.0.1:5000")

with app.app_context():
    try:
        db.create_all()
    except (IntegrityError, ProgrammingError):
        # Deux processus démarrent ensemble sur PostgreSQL : l'autre vient de
        # créer la même table. Un second passage ne crée que ce qui manque.
        logger.warning("Création des tables : second passage.")
        db.create_all()

# 🆕 Migration légère : ajoute les colonnes manquantes sur une table déjà
# existante. db.create_all() ne modifie jamais une table qui existe déjà,
# il ne crée que les tables absentes — sans ce bloc, verified_at/raw_response
# resteraient absentes de la base malgré leur présence dans le modèle Python,
# et l'AttributeError reviendrait exactement à l'identique.
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS verified_at TIMESTAMP"
        ))
        db.session.execute(text(
            "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS raw_response JSON"
        ))
        db.session.commit()
        logger.info("Migration transactions.verified_at / raw_response vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonnes transactions : %s", e)

# 🆕 Migration légère : colonnes de désactivation de compte sur `users`.
# account_deletion_requests, elle, est une TABLE entièrement nouvelle —
# db.create_all() ci-dessus l'a déjà créée tout seul, aucune migration
# n'est nécessaire pour elle. Seules les colonnes ajoutées à `users`
# (table déjà existante) ont besoin de ce traitement manuel.
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_disabled BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        db.session.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS disabled_at TIMESTAMP"
        ))
        db.session.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS disabled_by_admin_id INTEGER REFERENCES users(id)"
        ))
        db.session.commit()
        logger.info("Migration users.is_disabled / disabled_at / disabled_by_admin_id vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonnes users (désactivation compte) : %s", e)

# 🆕 Migration légère : colonnes de réponse admin sur `contact_messages`.
# La table existait déjà (créée par une version antérieure du modèle
# ContactMessage) avant l'ajout de admin_reply/replied_at/replied_by_admin_id :
# db.create_all() ne modifie jamais une table déjà existante, il ne crée que
# les tables absentes — d'où le besoin de cette migration manuelle, comme
# pour transactions et users ci-dessus.
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS admin_reply TEXT"
        ))
        db.session.execute(text(
            "ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS replied_at TIMESTAMP"
        ))
        db.session.execute(text(
            "ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS replied_by_admin_id INTEGER REFERENCES users(id)"
        ))
        # 🆕 Messagerie support (emails reçus sur support@pubwek.com)
        db.session.execute(text(
            "ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS origine VARCHAR(20) DEFAULT 'formulaire'"
        ))
        db.session.execute(text(
            "ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS resend_email_id VARCHAR(100)"
        ))
        db.session.execute(text(
            "ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS message_id_email VARCHAR(255)"
        ))
        db.session.commit()
        logger.info("Migration contact_messages.admin_reply / replied_at / replied_by_admin_id vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonnes contact_messages : %s", e)

# 🆕 Migration légère : colonnes de configuration ajoutées sur `system_config`
# après la création initiale de la table (exiger_preuve_partage,
# exiger_validation_partageur, referral_reward_partageur_fixe) — même raison
# que pour transactions/users/contact_messages ci-dessus : db.create_all() ne
# modifie jamais une table déjà existante.
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS exiger_preuve_partage BOOLEAN NOT NULL DEFAULT TRUE"
        ))
        db.session.execute(text(
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS exiger_validation_partageur BOOLEAN NOT NULL DEFAULT TRUE"
        ))
        # 🆕 Montant fixe du parrainage partageur → partageur (voir models.py)
        db.session.execute(text(
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS referral_reward_partageur_fixe FLOAT NOT NULL DEFAULT 200"
        ))
        db.session.commit()
        logger.info("Migration system_config.exiger_preuve_partage / exiger_validation_partageur / referral_reward_partageur_fixe vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonnes system_config : %s", e)

# Réglages du classement. À faire ici et pas plus bas : le figement rétroactif
# de reward_per_click_locked lit SystemConfig, donc toutes ses colonnes.
with app.app_context():
    from sqlalchemy import text
    try:
        for instruction in (
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS classement_jours_actifs_min INTEGER NOT NULL DEFAULT 10",
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS classement_participants_min INTEGER NOT NULL DEFAULT 5",
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS classement_lots_departement_max INTEGER NOT NULL DEFAULT 5",
        ):
            db.session.execute(text(instruction))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration réglages du classement : %s", e)


# Migration legere : colonne ajoutee sur `campaigns` apres la creation de la
# table (whatsapp_garder_01, voir models.py). Elle est declaree NOT NULL cote
# modele, donc sans ce bloc la moindre lecture de Campaign echouerait sur une
# base deja en place : la redirection de clic /t/<token>/whatsapp lit
# camp.whatsapp_garder_01 a chaque visite. DEFAULT FALSE reproduit exactement
# l'ancien comportement (le 01 est retire du numero) pour toutes les
# campagnes existantes, comme prevu par le modele.
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaigns ADD COLUMN IF NOT EXISTS whatsapp_garder_01 BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        db.session.commit()
        logger.info("Migration campaigns.whatsapp_garder_01 verifiee.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonnes campaigns : %s", e)



# Migration legere : colonne du delai de grace sur le quota journalier.
# quota_atteint_le memorise l'instant ou le quota du jour d'une campagne a ete
# atteint : il sert a calculer la fenetre pendant laquelle les clics restent
# payes (voir Campaign.grace_quota_disponible). NULL = quota pas atteint
# aujourd'hui, donc aucun effet sur les campagnes existantes.
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaigns ADD COLUMN IF NOT EXISTS quota_atteint_le TIMESTAMP"
        ))
        db.session.commit()
        logger.info("Migration campaigns.quota_atteint_le verifiee.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaigns.quota_atteint_le : %s", e)

with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaigns ADD COLUMN IF NOT EXISTS quota_prealerte_envoyee BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        db.session.commit()
        logger.info("Migration campaigns.quota_prealerte_envoyee verifiee.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaigns.quota_prealerte_envoyee : %s", e)


# =========================================================================
# 🆕 MIGRATION : récompense par clic du partageur VERROUILLÉE au paiement
#
# 1. Ajoute la colonne reward_per_click_locked (absente tant qu'une
#    campagne n'est pas payée — voir models.py).
# 2. FIGEMENT RÉTROACTIF : les campagnes déjà payées ET actives à l'instant
#    de ce déploiement n'ont jamais eu ce champ rempli (il vient d'être
#    créé). Sans ce rattrapage, elles resteraient indéfiniment sensibles
#    aux futurs changements de tarifs admin, jusqu'à leur fin naturelle —
#    exactement le bug qu'on corrige. On leur fige donc IMMÉDIATEMENT la
#    récompense par clic, calculée avec les tarifs de SystemConfig tels
#    qu'ils sont EN CE MOMENT PRÉCIS (dernière valeur connue avant que
#    l'admin ne puisse la changer à nouveau).
#    Ne s'exécute qu'UNE SEULE FOIS par campagne : dès que
#    reward_per_click_locked est rempli, cette migration l'ignore aux
#    prochains redémarrages du serveur.
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaigns ADD COLUMN IF NOT EXISTS reward_per_click_locked FLOAT"
        ))
        db.session.commit()
        logger.info("Migration campaigns.reward_per_click_locked verifiee.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaigns.reward_per_click_locked : %s", e)


# =========================================================================
# 🆕 MIGRATION : colonne wallet_partiel_utilise sur `campaigns`
#
# Sert de verrou : dès qu'un paiement PARTIEL via le portefeuille a eu lieu
# sur une campagne, total_cost ne doit plus jamais être recalculé pour elle
# (voir payer_campagne dans app.py). DEFAULT FALSE reproduit exactement le
# comportement actuel pour toutes les campagnes existantes (aucune n'a ce
# verrou activé au départ) — aucun figement rétroactif nécessaire ici.
#
# 🐞 FIX ORDRE : ce bloc DOIT s'exécuter AVANT le figement rétroactif
# ci-dessous, car ce dernier charge des objets Campaign via SQLAlchemy, qui
# lit TOUTES les colonnes connues du modèle (donc y compris
# wallet_partiel_utilise, déjà présente dans models.py) — si la colonne
# n'existe pas encore en base à ce moment-là, la requête échoue avec
# UndefinedColumn.
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaigns ADD COLUMN IF NOT EXISTS wallet_partiel_utilise BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        db.session.commit()
        logger.info("Migration campaigns.wallet_partiel_utilise verifiee.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaigns.wallet_partiel_utilise : %s", e)


with app.app_context():
    try:
        config_actuelle = SystemConfig.get_config()
        campagnes_a_figer = Campaign.query.filter(
            Campaign.paid.is_(True),
            Campaign.reward_per_click_locked.is_(None),
        ).all()

        nb_figees = 0
        for camp in campagnes_a_figer:
            if camp.media_type == "video":
                valeur = config_actuelle.reward_per_click_video or 0.0
            elif camp.media_type == "photo":
                nombre_photos = len(camp.media_files.split(",")) if camp.media_files else 1
                valeur = (config_actuelle.reward_per_click_photo or 0.0) * nombre_photos
            else:
                valeur = config_actuelle.reward_per_click_text or 0.0

            camp.reward_per_click_locked = valeur
            nb_figees += 1

        if nb_figees:
            db.session.commit()
            logger.warning(
                "[MIGRATION] Récompense par clic figée rétroactivement pour %d campagne(s) déjà payée(s).",
                nb_figees
            )
        else:
            logger.info("Migration reward_per_click_locked : aucune campagne à figer.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur figement rétroactif reward_per_click_locked : %s", e)


with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaigns ADD COLUMN IF NOT EXISTS prolongation_notifiee BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        db.session.commit()
        logger.info("Migration campaigns.prolongation_notifiee verifiee.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaigns.prolongation_notifiee : %s", e)



# =========================================================================
# 🆕 MIGRATION : suivi de la republication quotidienne du statut WhatsApp
#
# dernier_jour_republication / derniere_republication_le sont absentes tant
# qu'un partageur n'a jamais confirmé une republication — voir models.py.
# NULL par défaut = comportement inchangé pour tous les CampaignShare
# existants (aucun figement rétroactif nécessaire, ce n'est qu'un compteur
# qui démarre à partir de maintenant).
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS dernier_jour_republication INTEGER"
        ))
        db.session.execute(text(
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS derniere_republication_le TIMESTAMP"
        ))
        db.session.commit()
        logger.info("Migration campaign_shares.dernier_jour_republication / derniere_republication_le vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonnes campaign_shares (republication) : %s", e)


# =========================================================================
# 🆕 MIGRATION : date du dernier rappel proactif de republication envoyé
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS dernier_rappel_republication_le DATE"
        ))
        db.session.commit()
        logger.info("Migration campaign_shares.dernier_rappel_republication_le vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaign_shares (rappel republication) : %s", e)


with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text(
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS dernier_rappel_expiration_le TIMESTAMP"
        ))
        db.session.commit()
        logger.info("Migration campaign_shares.dernier_rappel_expiration_le vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration colonne campaign_shares (rappel expiration) : %s", e)


# =========================================================================
# MIGRATION : qualité des clics (plafond par partageur, notes, exclusions)
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        for instruction in (
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS part_max_objectif_par_partageur INTEGER NOT NULL DEFAULT 25",
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS plancher_clics_par_partageur INTEGER NOT NULL DEFAULT 30",
            "ALTER TABLE system_config ADD COLUMN IF NOT EXISTS delai_campagnes_partageur_en_retrait INTEGER NOT NULL DEFAULT 24",
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS exclu BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS exclu_le TIMESTAMP",
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS note_annonceur VARCHAR(20)",
            "ALTER TABLE campaign_shares ADD COLUMN IF NOT EXISTS note_annonceur_le TIMESTAMP",
        ):
            db.session.execute(text(instruction))
        db.session.commit()
        logger.info("Migration qualité des clics vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration qualité des clics : %s", e)


# =========================================================================
# MIGRATION : deux profils sur un même compte
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS profils TEXT"))
        db.session.execute(text(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS profil_partageur_en_attente BOOLEAN NOT NULL DEFAULT FALSE"
        ))
        db.session.commit()
        logger.info("Migration users.profils vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration users.profils : %s", e)


# =========================================================================
# MIGRATION : code public des comptes
#
# Le pseudo, tiré de l'adresse e-mail, n'est plus montré aux autres. Chaque
# compte existant reçoit un code aléatoire. Le pseudo n'est ni modifié ni
# supprimé : les anciens liens de parrainage continuent de fonctionner.
# L'écriture est conditionnelle (code encore vide) : plusieurs processus
# peuvent démarrer ensemble sans se gêner.
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        for instruction in (
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS code_public VARCHAR(12)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS code_public_le TIMESTAMP",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_code_public ON users (code_public)",
        ):
            db.session.execute(text(instruction))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration users.code_public : %s", e)


def attribuer_codes_publics():
    """Donne un code aux comptes qui n'en ont pas. Renvoie leur nombre."""
    ids = [uid for (uid,) in db.session.query(User.id).filter(User.code_public.is_(None))]
    if not ids:
        return 0
    pris = {code for (code,) in db.session.query(User.code_public).filter(User.code_public.isnot(None))}
    maintenant, lot = datetime.utcnow(), []
    for uid in ids:
        code = nouveau_code_public()
        while code in pris:
            code = nouveau_code_public()
        pris.add(code)
        lot.append({"uid": uid, "code": code, "le": maintenant})
    db.session.execute(text(
        "UPDATE users SET code_public = :code, code_public_le = :le WHERE id = :uid AND code_public IS NULL"), lot)
    db.session.commit()
    return len(lot)


# =========================================================================
# MIGRATION : classement public du mois
# La table des saisons est créée par db.create_all() ; les colonnes ajoutées
# à des tables existantes ont besoin de leur ALTER TABLE.
# =========================================================================
with app.app_context():
    from sqlalchemy import text
    try:
        for instruction in (
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS classement_visible BOOLEAN NOT NULL DEFAULT FALSE",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS classement_visible_le TIMESTAMP",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS nom_classement VARCHAR(20)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS nom_classement_cle VARCHAR(40)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_nom_classement_cle ON users (nom_classement_cle)",
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS commerce_visible BOOLEAN NOT NULL DEFAULT FALSE",
        ):
            db.session.execute(text(instruction))
        db.session.commit()
        logger.info("Migration classement vérifiée.")
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration classement : %s", e)

# Après la dernière migration de la table users : le modèle doit être complet
# pour pouvoir être interrogé.
with app.app_context():
    try:
        nb_codes = attribuer_codes_publics()
        if nb_codes:
            logger.info("Code public attribué à %d compte(s).", nb_codes)
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur attribution des codes publics : %s", e)


with app.app_context():
    from sqlalchemy import text
    try:
        db.session.execute(text("ALTER TABLE contact_messages ADD COLUMN IF NOT EXISTS archive_le TIMESTAMP"))
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error("Erreur migration contact_messages.archive_le : %s", e)





with app.app_context():
    # FIX: Les deux variables sont obligatoires — aucune valeur par défaut codée en dur
    admin_email = os.environ.get("ADMIN_EMAIL")
    admin_password = os.environ.get("ADMIN_PASSWORD")

    if not admin_email or not admin_password:
        logger.critical("ADMIN_EMAIL et ADMIN_PASSWORD doivent être définis en variables d'environnement.")
        raise RuntimeError("ADMIN_EMAIL and ADMIN_PASSWORD must be set as environment variables.")

    admin = User.query.filter_by(email=admin_email).first()
    if not admin:
        admin = User(
            email=admin_email,
            password_hash=bcrypt.generate_password_hash(admin_password).decode("utf-8"),
            role="admin",
            is_confirmed=True,
            province="Admin"
        )
        db.session.add(admin)
        db.session.commit()
        logger.info("Administrateur créé.")
    else:
        logger.info("Administrateur déjà existant.")

# L'envoi d'e-mails conditionne la réinitialisation de mot de passe : sans clé
# Resend, un utilisateur qui perd son mot de passe ne peut plus rien faire seul.
if not app.config.get("RESEND_API_KEY"):
    logger.warning(
        "RESEND_API_KEY absente : la réinitialisation de mot de passe est "
        "désactivée. Les mots de passe devront être changés à la main avec "
        "changer_mot_de_passe.py."
    )



@app.route('/sw.js')
def service_worker():
    return send_from_directory('.', 'sw.js', mimetype='application/javascript')
    
@app.route('/manifest.json')
def manifest():
    return send_from_directory('.', 'manifest.json', mimetype='application/manifest+json')


# =============================================================================
# Tutoriels video pour les partageurs
#
# Un tutoriel par type de campagne (Campaign.display_option). Ils s'ouvrent
# dans YouTube plutot que dans la page : rien a charger pour qui ne les
# regarde pas, et la CSP reste sans domaine externe. Pour changer une video,
# il suffit de remplacer son lien ici.
# =============================================================================
TUTORIELS_PARTAGE = {
    "A": {"nom": "Vidéo", "sujet": "une campagne vidéo",
          "url": "https://youtube.com/shorts/CZUU-eqjMio"},
    "B": {"nom": "Multi-statut", "sujet": "une campagne multi-statut",
          "url": "https://youtube.com/shorts/Ff6R6mV9Mls"},
    "C": {"nom": "Texte seul", "sujet": "une campagne texte seul",
          "url": "https://youtube.com/shorts/C5PHtpJf7sI"},
}
CHAINE_YOUTUBE = "https://www.youtube.com/@pubwek1"

# Videos de presentation des pages publiques : l'accueil, la page annonceurs
# et la page partageurs (haut de page, sous les boutons).
VIDEOS_PRESENTATION = {
    "introduction": "https://youtube.com/shorts/6YW2gn3WWLw",
    "annonceur": "https://youtube.com/shorts/BP9maIT-pgg",
    "partageur": "https://youtube.com/shorts/JmFQyydJrto",
}

app.jinja_env.globals.update(TUTORIELS_PARTAGE=TUTORIELS_PARTAGE, CHAINE_YOUTUBE=CHAINE_YOUTUBE,
                             VIDEOS_PRESENTATION=VIDEOS_PRESENTATION)


# =============================================================================
# Moteurs de recherche : robots.txt et plan du site
#
# Les espaces connectes sont exclus de l'indexation. Les liens de suivi /t/,
# les fichiers /uploads/ et les pages /verifier/ restent volontairement
# ouverts : les robots d'apercu de WhatsApp et de Facebook doivent continuer
# a les lire exactement comme avant.
# =============================================================================
ZONES_NON_INDEXEES = (
    "/admin/", "/dashboard/", "/annonceur/", "/partageur/", "/mes-campagnes",
    "/campagnes/", "/notifications/", "/annonces/", "/compte/", "/profil/",
    "/push/", "/webhooks/", "/reinitialiser-mot-de-passe/",
)

PAGES_DU_PLAN_DU_SITE = (
    ("index", {}), ("page_annonceurs", {}), ("page_partageurs", {}),
    ("register", {"role": "annonceur"}), ("register", {"role": "partageur"}),
    ("a_propos", {}), ("contact", {}), ("cgu", {}), ("confidentialite", {}),
)


@app.route("/robots.txt")
def robots_txt():
    lignes = ["User-agent: *"]
    lignes += [f"Disallow: {zone}" for zone in ZONES_NON_INDEXEES]
    lignes += ["", f"Sitemap: {url_for('sitemap_xml', _external=True)}", ""]
    reponse = make_response("\n".join(lignes))
    reponse.mimetype = "text/plain"
    return reponse


@app.route("/sitemap.xml")
def sitemap_xml():
    adresses = "".join(
        f"<url><loc>{escape(url_for(endpoint, _external=True, **valeurs))}</loc></url>"
        for endpoint, valeurs in PAGES_DU_PLAN_DU_SITE
    )
    reponse = make_response(
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{adresses}</urlset>'
    )
    reponse.mimetype = "application/xml"
    return reponse


# =============================================================================
# Mise en cache des fichiers statiques
#
# Chaque url_for('static', ...) recoit une empreinte du contenu (?v=...). Une
# adresse versionnee ne change jamais de contenu : le telephone la garde un an
# sans redemander. Quand le fichier change (CSS recompile, image remplacee),
# l'empreinte change et l'ancienne copie n'est plus jamais demandee.
#
# Les polices ne sont pas versionnees : fonts.css les appelle par une adresse
# relative sans empreinte, et le prechargement de base_v2.html doit demander
# exactement la meme adresse, sinon la police est telechargee deux fois.
# Elles, comme tout fichier appele sans empreinte, sont gardees une heure :
# une icone ajoutee au sous-ensemble Material Symbols apparait donc au plus
# une heure apres le deploiement.
# =============================================================================
_empreintes_statiques = {}


def empreinte_statique(filename):
    """Empreinte courte du contenu d'un fichier de static/, recalculee
    seulement quand sa date ou sa taille change."""
    chemin = os.path.join(app.static_folder, filename)
    try:
        etat = os.stat(chemin)
    except OSError:
        return None
    cle = (etat.st_mtime_ns, etat.st_size)
    connue = _empreintes_statiques.get(filename)
    if connue and connue[0] == cle:
        return connue[1]
    with open(chemin, "rb") as fichier:
        empreinte = hashlib.md5(fichier.read(), usedforsecurity=False).hexdigest()[:10]
    _empreintes_statiques[filename] = (cle, empreinte)
    return empreinte


@app.url_defaults
def versionner_fichiers_statiques(endpoint, values):
    if endpoint != "static" or "v" in values:
        return
    filename = values.get("filename")
    if not filename or filename.startswith("fonts/"):
        return
    empreinte = empreinte_statique(filename)
    if empreinte:
        values["v"] = empreinte


@app.after_request
def cache_fichiers_statiques(response):
    if request.endpoint != "static" or response.status_code not in (200, 304):
        return response
    if request.args.get("v"):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "public, max-age=3600"
    return response


@app.route("/generer-description-auto", methods=["POST"])
@login_required  # Sécurité : Seul un utilisateur connecté peut appeler cette route
def generer_description_auto():
    data = request.get_json() or {}

    # Nettoyage des entrées avec bleach (que tu as importé en haut de ton fichier)
    promo_type = bleach.clean(
        data.get("promotion_type", "produit")
    ).lower()  # ex: vêtement, restaurant
    promo_detail = bleach.clean(
        data.get("promotion_detail", "")
    ).strip()  # ex: Chaussures de sport
    slogan = bleach.clean(data.get("slogan_video", "")).strip()

    # 🆕 Option choisie par l'annonceur (A, B ou C) — pour adapter longueur et ton
    display_option = bleach.clean(data.get("display_option", "A")).strip().upper()

    if not promo_detail:
        return (
            jsonify(
                {
                    "success": False,
                    "message": "Le nom du produit ou service est requis.",
                }
            ),
            400,
        )

    # 1. Banques de mots magiques (utilisées pour A/B ET comme base pour C)
    accroches = [
        "Alerte pépite !",
        "Craquez pour notre",
        "Ne manquez pas",
        "Le meilleur",
        "Qualité premium :",
        "Envie de nouveauté ?",
        "Offre exclusive :",
        "Du nouveau chez nous :",
    ]

    appels_action = [
        "Contactez-nous vite !",
        "Infos & Commandes en DM !",
        "Commandez le vôtre ici !",
        "Dispo dès maintenant !",
        "Cliquez pour commander !",
        "Faites vite votre choix !",
    ]

    qualificatifs = [
        "au top",
        "incontournable",
        "100% validé",
        "au meilleur prix",
        "sur-mesure",
        "qui fait la différence",
    ]

    # 2. Génération de suggestions de mots/tags contextuels
    mots_suggeres = ["#innovation", "#qualite", "#disponible"]

    texte_complet = f"{promo_type} {promo_detail} {slogan}".lower()

    if any(
        m in texte_complet
        for m in ["chaussure", "habit", "vetement", "mode", "sac", "robe"]
    ):
        mots_suggeres = ["#StyleDuJour", "#Mode", "#Tendance", "#Shopping"]
    elif any(
        m in texte_complet
        for m in ["manger", "plat", "resto", "cuisine", "gourmand", "burger"]
    ):
        mots_suggeres = ["#Gourmandise", "#Foodie", "#BonAppetit", "#Resto"]
    elif any(
        m in texte_complet
        for m in ["phone", "tel", "tech", "ordi", "pc", "ecouteur", "montre"]
    ):
        mots_suggeres = ["#HighTech", "#Innovation", "#Gadget", "#Indispensable"]
    elif any(
        m in texte_complet
        for m in ["promo", "solde", "reduction", "offert", "gratuit"]
    ):
        mots_suggeres = ["#BonPlan", "#Promo", "#OffreSpeciale", "#Affaire"]

    # =====================================================================
    # ✍️ OPTION C : texte long et persuasif, ton local béninois (≤ 500 car.)
    # =====================================================================
    if display_option == "C":
        accroches_longues = [
            "Chers clients, on a une pépite pour vous aujourd'hui !",
            "Attention, ceci va vous plaire !",
            "Grande nouvelle pour vous à Cotonou et partout au Bénin !",
            "On ne présente plus ça, venez découvrir !",
            "Du sérieux, rien que du sérieux, pour vous aujourd'hui !",
        ]

        arguments = [
            f"Notre {promo_type} *{promo_detail}* est fait pour vous simplifier la vie et vous faire gagner en qualité.",
            f"Que vous soyez à Cotonou, Porto-Novo, Parakou ou ailleurs, *{promo_detail}* est disponible pour vous, {random.choice(qualificatifs)}.",
            f"Beaucoup de nos clients sont déjà satisfaits de *{promo_detail}*, c'est du solide, du vrai, pas de blabla.",
            f"Ici, pas de mauvaise surprise : *{promo_detail}* c'est la qualité qu'on vous promet, {random.choice(qualificatifs)}.",
        ]

        phrases_locales = [
            "N'hésitez surtout pas, c'est du sérieux et vous ne serez pas déçu(e) !",
            "Un problème, une question ? On est là pour vous, appelez sans hésiter !",
            "Faites vite, ça part très vite chez nous !",
            "On vous attend avec le sourire, venez comme vous êtes !",
        ]

        appels_action_longs = [
            "Appelez-nous dès maintenant, on répond directement sur WhatsApp !",
            "Un clic, un appel, et c'est réglé, contactez-nous tout de suite !",
            "N'attendez plus, appelez-nous et on s'occupe du reste !",
            "Faites-nous confiance, appelez-nous dès à présent !",
        ]

        if slogan:
            texte_genere = (
                f"{random.choice(accroches_longues)}\n\n"
                f"{random.choice(arguments)} « {slogan} »\n\n"
                f"{random.choice(phrases_locales)}\n"
                f"{random.choice(appels_action_longs)}"
            )
        else:
            texte_genere = (
                f"{random.choice(accroches_longues)}\n\n"
                f"{random.choice(arguments)}\n\n"
                f"{random.choice(phrases_locales)}\n"
                f"{random.choice(appels_action_longs)}"
            )

        # Sécurité absolue sur la longueur (500 caractères max pour l'option C)
        if len(texte_genere) > 500:
            texte_genere = texte_genere[:497] + "..."

        return jsonify(
            {
                "success": True,
                "description": texte_genere,
                "suggestions": mots_suggeres,
            }
        )

    # =====================================================================
    # 🎬🖼️ OPTIONS A / B : texte court de statut (comportement inchangé)
    # =====================================================================

    # 3. Structures de messages variées
    structures = []

    # Structure 1 : Classique avec slogan
    if slogan:
        structures.append(
            f"{random.choice(accroches)} *{promo_detail}* !\n« {slogan} »\n{random.choice(appels_action)}"
        )

    # Structure 2 : Focus sur le produit/service + qualificatif
    structures.append(
        f"{random.choice(accroches)} {promo_type} *{promo_detail}* ({random.choice(qualificatifs)}). {random.choice(appels_action)}"
    )

    # Structure 3 : Direct et punchy
    structures.append(
        f"Besoin d'un {promo_type} ? Découvrez *{promo_detail}* ! {random.choice(qualificatifs)}. {random.choice(appels_action)}"
    )

    # Structure 4 : Style Recommandation
    structures.append(
        f"Testé et approuvé ! Découvrez notre {promo_type} *{promo_detail}*. {random.choice(appels_action)}"
    )

    # Choix aléatoire de la structure
    texte_genere = random.choice(structures)

    # 4. Sécurité absolue sur la longueur (150 caractères max pour WhatsApp)
    if len(texte_genere) > 150:
        texte_genere = texte_genere[:147] + "..."

    # On renvoie la description ET les suggestions de mots à l'interface
    return jsonify(
        {
            "success": True,
            "description": texte_genere,
            "suggestions": mots_suggeres,  # Python envoie les suggestions ici !
        }
    )



# =========================================================================
# 🔒 Propriété des fichiers téléversés et route de distribution
# =========================================================================

def campagne_en_prolongation(camp):
    """La campagne dure-t-elle plus longtemps que prévu, faute d'avoir
    atteint son objectif de clics avant sa date de fin ?

    Ne s'applique qu'aux campagnes en diffusion réelle (payées, validées,
    actives) : une campagne non payée ou déjà terminée n'est jamais
    "en prolongation".
    """
    if not (camp.paid and camp.validated and camp.is_active):
        return False
    if not camp.end_date:
        return False
    if datetime.utcnow() <= camp.end_date:
        return False
    if camp.target_whatsapp_views and camp.whatsapp_views >= camp.target_whatsapp_views:
        return False  # objectif déjà atteint : la campagne serait déjà terminée
    return True



def campagne_cible_utilisateur(camp, user):
    """La campagne cible-t-elle la zone géographique de ce partageur ?

    Source unique de vérité pour le ciblage : utilisée à l'affichage du tableau
    de bord, à la confirmation de partage et au contrôle d'accès aux médias.
    Une commune précise l'emporte sur le département ; sans l'un ni l'autre, la
    campagne est ouverte à tous.
    """
    communes_ciblees = [c.strip() for c in camp.communes.split(",") if c.strip()] if camp.communes else []
    provinces_ciblees = (
        [p.strip() for p in camp.provinces.split(",") if p.strip()]
        if camp.provinces and camp.provinces != "Toutes" else []
    )

    # Un partageur peut avoir jusqu'à trois zones : il suffit que l'une
    # d'elles soit ciblée.
    zones = zones_du_partageur(user)
    if communes_ciblees:
        return any(commune in communes_ciblees for _, commune in zones)
    if provinces_ciblees:
        return any(province in provinces_ciblees for province, _ in zones)
    return True


# Fenêtre pendant laquelle des clics annulés après signalement pèsent sur la
# réputation d'un partageur.
JOURS_MEMOIRE_SIGNALEMENT = 60


# Nombre d'identifiants par requête pour les lectures groupées.
TAILLE_LOT_LECTURE = 1000


def par_lots(identifiants, taille=TAILLE_LOT_LECTURE):
    """Découpe une liste d'identifiants en lots, pour les clauses IN."""
    identifiants = list(identifiants)
    for debut in range(0, len(identifiants), taille):
        yield identifiants[debut:debut + taille]


def partageurs_en_retrait(user_ids):
    """Parmi ces partageurs, ceux qui sont mal notés par les annonceurs : ils
    ne voient les nouvelles campagnes qu'après un délai (SystemConfig).

    Deux cas : au moins deux annonceurs différents l'ont noté « aucun
    contact » et ses notes négatives l'emportent sur les positives ; ou des
    clics lui ont été annulés après un signalement récent.
    """
    notes = {}
    for sharer_id, note, annonceur_id in (
        db.session.query(CampaignShare.sharer_id, CampaignShare.note_annonceur, Campaign.user_id)
        .join(Campaign, Campaign.id == CampaignShare.campaign_id)
        .filter(CampaignShare.sharer_id.in_(user_ids), CampaignShare.note_annonceur.isnot(None))
        .all()
    ):
        notes.setdefault(sharer_id, []).append((note, annonceur_id))

    en_retrait = set()
    for sharer_id, recues in notes.items():
        negatives = [annonceur for note, annonceur in recues if note == "aucun_contact"]
        positives = sum(1 for note, _ in recues if note == "bons_contacts")
        if len(set(negatives)) >= 2 and len(negatives) > positives:
            en_retrait.add(sharer_id)

    limite = datetime.utcnow() - timedelta(days=JOURS_MEMOIRE_SIGNALEMENT)
    signales = (
        db.session.query(CampaignShare.sharer_id)
        .join(SignalementPartageur, SignalementPartageur.campaign_share_id == CampaignShare.id)
        .filter(
            CampaignShare.sharer_id.in_(user_ids),
            SignalementPartageur.statut == "clics_annules",
            SignalementPartageur.traite_le >= limite,
        )
        .distinct()
        .all()
    )
    en_retrait.update(sharer_id for (sharer_id,) in signales)
    return en_retrait


def partageur_en_retrait(user_id):
    """Même question pour un seul partageur."""
    return user_id in partageurs_en_retrait([user_id])


def annonceurs_qui_excluent(user_ids):
    """Pour chacun de ces partageurs, les annonceurs dont il ne voit plus les
    nouvelles campagnes : ils l'ont noté « aucun contact », ou l'admin l'a
    exclu de l'une de leurs campagnes après un signalement."""
    lignes = (
        db.session.query(CampaignShare.sharer_id, Campaign.user_id)
        .join(Campaign, CampaignShare.campaign_id == Campaign.id)
        .filter(
            CampaignShare.sharer_id.in_(user_ids),
            db.or_(CampaignShare.note_annonceur == "aucun_contact", CampaignShare.exclu.is_(True)),
        )
        .distinct()
        .all()
    )
    exclusions = {}
    for sharer_id, annonceur_id in lignes:
        exclusions.setdefault(sharer_id, set()).add(annonceur_id)
    return exclusions


def contextes_visibilite(user_ids):
    """Contexte de visibilité de chaque partageur, lu en quelques requêtes
    quel que soit leur nombre : {id du partageur: contexte}."""
    delai = SystemConfig.get_config().delai_campagnes_partageur_en_retrait or 0
    contextes = {}
    for lot in par_lots(user_ids):
        en_retrait = partageurs_en_retrait(lot)
        exclusions = annonceurs_qui_excluent(lot)
        visible_apres = datetime.utcnow() - timedelta(hours=delai)
        for user_id in lot:
            contextes[user_id] = {
                "annonceurs_exclus": exclusions.get(user_id, set()),
                # Délai réglé à 0 : aucune attente, donc prévenu comme les autres.
                "visible_apres": visible_apres if delai and user_id in en_retrait else None,
            }
    return contextes


def contexte_visibilite(user):
    """Ce qu'il faut savoir une fois par requête pour filtrer les campagnes
    proposées à un partageur (voir campagne_indisponible_pour)."""
    return contextes_visibilite([user.id])[user.id]


def campagne_indisponible_pour(camp, user, contexte):
    """Raison pour laquelle ce partageur ne peut pas prendre cette nouvelle
    campagne, ou None. Ne concerne que les campagnes pas encore partagées."""
    if not campagne_cible_utilisateur(camp, user):
        return "Cette campagne ne cible pas vos zones."
    if camp.user_id == user.id:
        return "Vous ne pouvez pas partager votre propre campagne."
    if camp.user_id in contexte["annonceurs_exclus"]:
        return "Cet annonceur ne travaille plus avec vous."
    visible_apres = contexte["visible_apres"]
    # shared_at est vide pendant la notification de mise à disposition.
    if visible_apres and (camp.shared_at or datetime.utcnow()) > visible_apres:
        return "Cette campagne n'est pas encore ouverte à votre compte."
    return None


def zones_du_partageur(user):
    """Zones d'un partageur, sous forme de couples (département, commune) :
    la zone principale de l'inscription, puis ses zones supplémentaires."""
    zones = []
    if user.commune:
        zones.append((user.province, user.commune))
    elif user.province and user.province not in ("Non spécifiée", "Admin"):
        zones.append((user.province, None))
    zones.extend((z.province, z.commune) for z in user.zones_supplementaires)
    return zones


def zones_en_texte(user):
    """« Cotonou (Littoral), Ouidah (Atlantique) » pour l'affichage admin."""
    morceaux = [f"{c} ({p})" if c else p for p, c in zones_du_partageur(user)]
    return ", ".join(morceaux) or user.province or "Non spécifié"


app.jinja_env.globals["zones_en_texte"] = zones_en_texte


def filtrer_partageurs_par_zone(query, provinces_ciblees, communes_ciblees):
    """Restreint une requête sur User aux partageurs dont l'une des zones
    est ciblée. Même règle que campagne_cible_utilisateur."""
    if communes_ciblees:
        return query.filter(db.or_(
            User.commune.in_(communes_ciblees),
            User.zones_supplementaires.any(ZonePartageur.commune.in_(communes_ciblees)),
        ))
    if provinces_ciblees:
        return query.filter(db.or_(
            User.province.in_(provinces_ciblees),
            User.zones_supplementaires.any(ZonePartageur.province.in_(provinces_ciblees)),
        ))
    return query


def enregistrer_upload(filename, owner_id, kind=None):
    """Déclare un fichier comme appartenant à un utilisateur.

    À appeler systématiquement après chaque écriture dans UPLOAD_FOLDER :
    sans cet enregistrement, serve_upload() refusera l'accès au fichier.
    Le commit est laissé à l'appelant, pour rester dans sa transaction.
    """
    return UploadedFile.enregistrer(filename, owner_id, kind=kind)


def _campagnes_utilisant(safe_filename):
    """Campagnes dont le fichier fait partie des médias (recherche large puis exacte)."""
    candidates = Campaign.query.filter(
        db.or_(
            Campaign.media_files.contains(safe_filename),
            Campaign.generated_video == safe_filename,
        )
    ).all()

    resultat = []
    for camp in candidates:
        noms = [n.strip() for n in (camp.media_files or "").split(",") if n.strip()]
        if safe_filename in noms or camp.generated_video == safe_filename:
            resultat.append(camp)
    return resultat


def peut_acceder_au_fichier(user, safe_filename):
    """Détermine si `user` a le droit de télécharger `safe_filename`.

    Règles, de la plus large à la plus restrictive :
      1. L'administrateur (super-admin) accède à tout.
      2. Un sous-admin actif ayant une permission de modération liée aux
         fichiers (campagnes, utilisateurs, preuves de partage) accède à tout
         également — sans cela, il ne peut pas voir les médias qu'il doit
         justement valider ou rejeter.
      3. Le propriétaire déclaré du fichier y accède.
      4. Un partageur accède aux médias d'une campagne qu'il a acceptée de
         diffuser, ou d'une campagne active qui cible sa zone.
      5. Tout le reste est refusé.
    """
    if user.role == "admin":
        return True

    # 🆕 Sous-admin actif avec une permission de modération : accès aux
    # fichiers nécessaires à l'exercice de cette permission (campagnes à
    # valider/suivre, inscriptions à vérifier, preuves de partage à juger).
    if user.role == "sous_admin" and user.is_active_admin:
        permissions_donnant_acces_fichiers = (
            "valider_campagnes",
            "suivre_campagnes",
            "valider_utilisateurs",
            "valider_preuves_partage",
        )
        if any(user.has_permission(p) for p in permissions_donnant_acces_fichiers):
            return True

    enreg = UploadedFile.query.filter_by(filename=safe_filename).first()
    if enreg and enreg.owner_id == user.id:
        return True

    if user.role == "partageur":
        for camp in _campagnes_utilisant(safe_filename):
            partage = CampaignShare.query.filter_by(
                campaign_id=camp.id, sharer_id=user.id
            ).first()
            if partage:
                return True
            if camp.validated and camp.shared_to_partageurs and camp.is_active:
                if campagne_cible_utilisateur(camp, user):
                    return True

    return False

import qrcode
import base64

def generer_qr_code_base64(url):
    """Génère un QR code pointant vers l'URL donnée, encodé en base64 PNG.

    xhtml2pdf ne sait pas charger d'images externes de façon fiable (pas de
    navigateur, pas de JS) : on injecte donc directement les octets de
    l'image dans le HTML via data:image/png;base64,... — aucune requête
    réseau nécessaire au moment du rendu du PDF.
    """
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#0F6B4C", back_color="white")

    buffer = BytesIO()
    img.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


@app.route("/uploads/<path:filename>")
@login_required
@limiter.exempt
def serve_upload(filename):
    """Sert un fichier téléversé, après vérification du droit d'accès.
    Auparavant, tout utilisateur connecté pouvait télécharger n'importe quel
    fichier du dossier : il suffisait d'en connaître le nom. La propriété est
    désormais tracée par le modèle UploadedFile.
    """
    safe_filename = os.path.basename(filename)
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    filepath = os.path.join(upload_folder, safe_filename)
    if not os.path.exists(filepath):
        abort(404)
    if not peut_acceder_au_fichier(current_user, safe_filename):
        logger.warning(
            "[SECURITE] Accès refusé au fichier %s pour l'utilisateur id=%s (role=%s)",
            safe_filename, current_user.id, current_user.role
        )
        # 404 plutôt que 403 : ne pas confirmer l'existence du fichier.
        abort(404)
    return send_from_directory(upload_folder, safe_filename)



# 🛣️ ROUTES

























# ==========================================
# ROUTE : NOUVELLE CAMPAGNE (CRÉATION)
# ==========================================
@app.route("/dashboard/annonceur/nouvelle_campagne", methods=["GET", "POST"])
@login_required
@limiter.limit("20 per hour")
def nouvelle_campagne():
    if current_user.role != "annonceur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    from models import SystemConfig  # Importation de la configuration administrative
    config = SystemConfig.get_config()

    if request.method == "POST":
        display_option = request.form.get("display_option", "A")
        promotion_type = request.form.get("promotion_type")
        promotion_detail = request.form.get("promotion_detail", "")
        description = request.form.get("description", "")

        if description and len(description) > 500:
            flash("La description ne peut pas dépasser 500 caractères", "warning")
            return redirect(url_for("dashboard_annonceur"))

        # Nettoyage XSS des champs texte libres
        description = bleach.clean(description)
        promotion_detail = bleach.clean(promotion_detail)

        provinces_list = request.form.getlist("provinces[]")

        # 1️⃣ VALIDATION DES CHAMPS NUMÉRIQUES
        # Un int() nu sur une saisie libre lève ValueError (erreur 500) sur toute
        # valeur non numérique, et accepte les nombres négatifs — ce qui produit
        # un coût négatif, refusé plus tard au paiement : la campagne devenait
        # définitivement impayable.
        try:
            target_views = int(request.form.get("whatsapp_views", 0))
            duration_days = int(request.form.get("duration_days", 7))
        except (TypeError, ValueError):
            flash("Le nombre de clics et la durée doivent être des nombres entiers.", "danger")
            return redirect(url_for("dashboard_annonceur"))

        if target_views < MIN_CLICS_CAMPAGNE or target_views > MAX_CLICS_CAMPAGNE:
            flash(
                f"Le nombre de clics doit être compris entre {MIN_CLICS_CAMPAGNE} "
                f"et {MAX_CLICS_CAMPAGNE:,}.".replace(",", " "),
                "danger"
            )
            return redirect(url_for("dashboard_annonceur"))

        if duration_days < 1 or duration_days > 30:
            flash("La durée de diffusion doit être comprise entre 1 et 30 jours maximum.", "danger")
            return redirect(url_for("dashboard_annonceur"))

        # =========================================================================
        # 📞 === RECONSTRUCTION DU NUMÉRO WHATSAPP COMPLET ===
        # Le champ whatsapp_number du formulaire de campagne ne contient plus que
        # les 8 chiffres saisis par l'annonceur (le préfixe +22901 n'est plus
        # tapé). On reconstruit ici le numéro complet avant toute validation.
        # =========================================================================
        whatsapp_number = request.form.get("whatsapp_number")
        if whatsapp_number:
            whatsapp_number = "+22901" + whatsapp_number.strip()

        # Même règle que le formulaire d'inscription (forms.NUMERO_WHATSAPP_REGEX)
        if whatsapp_number and not numero_whatsapp_valide(whatsapp_number):
            flash(MESSAGE_NUMERO_INVALIDE, "danger")
            return redirect(url_for("dashboard_annonceur"))

        # 🆕 Format wa.me confirmé par l'annonceur via le test à deux boutons
        # (voir dashboard_annonceur.html). Défense en profondeur : même si le
        # JS est contourné, on refuse la campagne sans confirmation explicite.
        whatsapp_garder_01_raw = request.form.get("whatsapp_garder_01", "").strip()
        if whatsapp_number and whatsapp_garder_01_raw not in ("0", "1"):
            flash(
                "Merci de tester les deux liens WhatsApp et de confirmer le bon format avant de valider votre campagne. ⚠️",
                "danger"
            )
            return redirect(url_for("dashboard_annonceur"))
        whatsapp_garder_01 = whatsapp_garder_01_raw == "1"

        # --- Champ optionnel : site web / application web de la structure ---
        website_url = request.form.get("website_url", "").strip()
        if website_url:
            if not re.match(r"^https?://[^\s]+\.[^\s]{2,}$", website_url):
                flash("Le lien du site web semble invalide. Utilisez un format complet (ex: https://monsite.com).", "danger")
                return redirect(url_for("dashboard_annonceur"))
            website_url = bleach.clean(website_url)
            if est_lien_whatsapp(website_url):
                # Le numéro WhatsApp de la campagne suffit : pas de doublon
                website_url = None
                flash("Le champ « Site web » contenait un lien WhatsApp : nous l'avons retiré, "
                      "votre numéro WhatsApp est déjà dans l'annonce.", "info")

        # =====================================================================
        # 🆕 VALIDATION DES COMMUNES (raffinement optionnel du ciblage)
        # =====================================================================
        # Sécurité : on n'accepte une commune QUE si son département a été coché.
        # Sans ça, quelqu'un pourrait manipuler le HTML et injecter une commune
        # d'un département non sélectionné.
        communes_recues = request.form.getlist("communes[]")
        communes_valides = []
        for commune in communes_recues:
            commune = bleach.clean(commune.strip())
            departement_trouve = None
            for dept, liste_communes in DEPARTEMENTS_COMMUNES.items():
                if commune in liste_communes:
                    departement_trouve = dept
                    break
            if departement_trouve and departement_trouve in provinces_list:
                communes_valides.append(commune)
            else:
                logger.warning(
                    "Commune rejetée (user %s) : '%s' invalide ou département non sélectionné",
                    current_user.id, commune
                )

        video_generee_nom = request.form.get("generated_video_name")
        cached_media = request.form.get("cached_media_files")

        # Sécurisation des fichiers déjà enregistrés en cache/serveur
        noms_fichiers = [os.path.basename(f.strip()) for f in cached_media.split(",") if f.strip()] if cached_media else []

        medias_pour_db = ""

        # =====================================================================
        # 🎬 OPTION A : Upload direct d'une vidéo déjà montée par l'annonceur
        # =====================================================================
        if display_option == "A":
            media_type = "video"

            video_file = request.files.get("video_file")
            if not video_file or not video_file.filename:
                flash("Veuillez téléverser une vidéo pour l'option A (durée maximale : 30 secondes).", "danger")
                return redirect(url_for("dashboard_annonceur"))

            ok, err, tmp_path = valider_video(video_file)
            if not ok:
                logger.warning("Upload vidéo rejeté (user %s) : %s", current_user.id, err)
                flash(f"Vidéo refusée : {err}", "danger")
                return redirect(url_for("dashboard_annonceur"))

            video_generee_nom = f"video_{current_user.id}_{uuid.uuid4().hex}.mp4"
            output_path = os.path.join(current_app.config["UPLOAD_FOLDER"], video_generee_nom)
            shutil.move(tmp_path, output_path)
            enregistrer_upload(video_generee_nom, current_user.id, kind="video")

            medias_pour_db = video_generee_nom
            cout_par_clic_base = config.cost_per_click_video

        # =====================================================================
        # ✍️ OPTION C : Texte seul, aucun fichier requis
        # =====================================================================
        elif display_option == "C":
            media_type = "texte"

            if not description or not description.strip():
                flash("Veuillez rédiger le texte de votre publicité pour l'option C.", "danger")
                return redirect(url_for("dashboard_annonceur"))

            medias_pour_db = ""
            cout_par_clic_base = config.cost_per_click_text

        # =====================================================================
        # 🖼️ OPTION B : Plusieurs photos (comportement inchangé)
        # =====================================================================
        elif display_option == "B":
            media_type = "photo"
            fichiers_recus = [f for f in request.files.getlist("media_files") if f and f.filename]

            if not noms_fichiers and fichiers_recus:
                if len(fichiers_recus) > 25:
                    flash("Trop de fichiers. Maximum autorisé : 25.", "danger")
                    return redirect(url_for("dashboard_annonceur"))

                for fichier in fichiers_recus:
                    ok, err = valider_image(fichier)
                    if not ok:
                        logger.warning("Upload image rejeté (user %s) : %s", current_user.id, err)
                        continue
                    filename = generer_nom_unique(fichier.filename)
                    path = os.path.join(current_app.config["UPLOAD_FOLDER"], filename)
                    fichier.save(path)
                    enregistrer_upload(filename, current_user.id, kind="image")
                    if filename not in noms_fichiers:
                        noms_fichiers.append(filename)

            if len(noms_fichiers) > 25:
                flash("Trop de fichiers. Maximum autorisé : 25.", "danger")
                return redirect(url_for("dashboard_annonceur"))

            if not noms_fichiers:
                flash("Veuillez téléverser au moins une photo pour l'option B.", "danger")
                return redirect(url_for("dashboard_annonceur"))

            medias_pour_db = ",".join(noms_fichiers)
            nombre_fichiers = len(noms_fichiers)
            cout_par_clic_base = config.cost_per_click_photo * nombre_fichiers

        # =====================================================================
        # ⚠️ Sécurité : toute autre valeur est rejetée explicitement
        # =====================================================================
        else:
            flash("Option de diffusion invalide.", "danger")
            return redirect(url_for("dashboard_annonceur"))

        # 2️⃣ CALCULS DES COÛTS ET DES TARIFS
        base_clicks_cost = target_views * cout_par_clic_base
        commission_percentage = config.commission_rate / 100.0
        total_commission = base_clicks_cost * commission_percentage
        total_cost = round(base_clicks_cost + total_commission, 2)

        views_per_day = int(target_views / duration_days) if duration_days > 0 else target_views

        calculated_end_date = datetime.utcnow() + timedelta(days=duration_days)

        # 3️⃣ ENREGISTREMENT EN BASE DE DONNÉES
        new_campaign = Campaign(
            user_id=current_user.id,
            promotion_type=promotion_type or "Non spécifié",
            promotion_detail=promotion_detail or "",
            description=description,
            display_option=display_option,
            media_type=media_type,
            media_files=medias_pour_db,
            generated_video=video_generee_nom if display_option == "A" else None,
            website_url=website_url or None,
            provinces=",".join(provinces_list) if provinces_list else "Toutes",
            communes=",".join(communes_valides) if communes_valides else None,
            target_whatsapp_views=target_views,
            duration_days=duration_days,
            end_date=calculated_end_date,
            whatsapp_views=0,
            views_per_day=views_per_day,
            total_cost=total_cost,
            whatsapp_number=whatsapp_number or "",
            whatsapp_garder_01=whatsapp_garder_01,

            # --- MISES À JOUR DU WORKFLOW ET DES STATUTS ---
            status="non_payee",
            payment_status="unpaid",
            admin_status="pending_review",
            can_claim_refund=False,
            validated=False,
            paid=False,
            is_active=False
        )

        db.session.add(new_campaign)
        db.session.commit()

        session.pop('preview_video_url', None)

        # 🆕 Pas de flash ici : le client est redirigé tout de suite vers
        # FedaPay (site externe) sans qu'aucune page locale ne s'affiche
        # entre-temps (sauf s'il a un solde portefeuille, auquel cas la page
        # confirmer_paiement_wallet.html affiche déjà le coût). Le message
        # restait donc "en attente" en session et ressurgissait mélangé avec
        # celui du paiement une fois de retour sur mes_campagnes — deux
        # messages contradictoires empilés d'un coup.
        return redirect(url_for("payer_campagne", campaign_id=new_campaign.id))

    return redirect(url_for("dashboard_annonceur"))


# =========================================================================
# 🕐 FUSEAU HORAIRE LOCAL (BÉNIN) — AFFICHAGE UNIQUEMENT
#
# Toutes les dates sont stockées en UTC (datetime.utcnow()) : c'est la bonne
# pratique pour les calculs internes (délais, quotas, fenêtres de rattrapage)
# qui ne doivent JAMAIS dépendre d'un fuseau horaire. Ce filtre Jinja convertit
# uniquement à l'AFFICHAGE, sans toucher aux valeurs stockées en base.
#
# Le Bénin est en UTC+1 toute l'année (pas de changement d'heure saisonnier),
# donc Africa/Porto-Novo convient à tout moment.
# =========================================================================
FUSEAU_BENIN = ZoneInfo("Africa/Porto-Novo")


def heure_locale(dt, fmt="%d/%m/%Y %H:%M"):
    """Convertit un datetime UTC (naïf, stocké tel quel en base) vers l'heure
    locale du Bénin et le formate. À utiliser dans les templates via le
    filtre `| heure_locale` à la place de `.strftime(...)` directement.
    """
    if dt is None:
        return ""
    if dt.tzinfo is None:
        # Les datetime stockés par datetime.utcnow() sont "naïfs" (sans fuseau
        # explicite) mais TOUJOURS en UTC : on le précise avant de convertir,
        # sinon astimezone() se tromperait de fuseau de départ.
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(FUSEAU_BENIN).strftime(fmt)


app.jinja_env.filters["heure_locale"] = heure_locale


JOURS_FR = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
MOIS_FR = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet",
           "août", "septembre", "octobre", "novembre", "décembre")


def _en_heure_benin(dt):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(FUSEAU_BENIN)


def _hm(local):
    return f"{local.hour}h{local.minute:02d}"


def heure_courte(dt):
    """20h12 ou 7h05, à l'heure du Bénin."""
    if dt is None:
        return ""
    return _hm(_en_heure_benin(dt))


def il_y_a(dt, maintenant=None):
    """Date relative à la manière d'une messagerie : « à l'instant »,
    « il y a 5 minutes », « il y a 3 heures », « hier à 20h12 »,
    « lundi à 9h05 », « 12 septembre à 20h12 ». Heure du Bénin."""
    if dt is None:
        return ""
    maintenant = maintenant or datetime.utcnow()
    secondes = (maintenant - dt).total_seconds()
    if secondes < 60:
        return "à l'instant"
    if secondes < 3600:
        minutes = int(secondes // 60)
        return f"il y a {minutes} minute{'s' if minutes > 1 else ''}"

    local = _en_heure_benin(dt)
    jours_ecart = (_en_heure_benin(maintenant).date() - local.date()).days
    heure = _hm(local)
    if jours_ecart == 0:
        heures = int(secondes // 3600)
        return f"il y a {heures} heure{'s' if heures > 1 else ''}"
    if jours_ecart == 1:
        return f"hier à {heure}"
    if jours_ecart < 7:
        return f"{JOURS_FR[local.weekday()]} à {heure}"
    date = f"{local.day} {MOIS_FR[local.month - 1]}"
    if local.year != _en_heure_benin(maintenant).year:
        date += f" {local.year}"
    return f"{date} à {heure}"


def jour_et_heure(dt, maintenant=None):
    """« aujourd'hui à 20h12 », « demain à 20h12 », « hier à 20h12 » ou
    « le 12/09 à 20h12 ». Sert pour les échéances (passées ou futures)."""
    if dt is None:
        return ""
    local = _en_heure_benin(dt)
    ecart = (local.date() - _en_heure_benin(maintenant or datetime.utcnow()).date()).days
    heure = _hm(local)
    libelle = {0: "aujourd'hui", 1: "demain", -1: "hier"}.get(ecart, local.strftime("le %d/%m"))
    return f"{libelle} à {heure}"


app.jinja_env.filters["il_y_a"] = il_y_a
app.jinja_env.filters["heure_courte"] = heure_courte
app.jinja_env.filters["jour_et_heure"] = jour_et_heure


def nombre(valeur):
    """1284 -> « 1 284 », avec l'espace fine insécable de la typographie française."""
    try:
        return f"{int(valeur):,}".replace(",", " ")
    except (TypeError, ValueError):
        return valeur


app.jinja_env.filters["nombre"] = nombre



# ==========================================
# ROUTE : MES CAMPAGNES (ESPACE ANNONCEUR)
# ==========================================
# ==========================================
# ROUTE : MES CAMPAGNES (ESPACE ANNONCEUR)
# ==========================================

# ==========================================
# 🆕 CATÉGORISATION DES CAMPAGNES — ESPACE ADMIN (onglets + pagination)
# ==========================================
def categorie_admin_campagne(c):
    """Onglet admin UNIQUE d'une campagne. Même principe que
    categorie_affichage_campagne() côté annonceur : conditions ordonnées par
    priorité, le premier cas qui correspond l'emporte — une campagne ne peut
    jamais apparaître dans deux onglets, ni dans aucun.
    """
    if c.is_resubmission and c.admin_status == "pending_review":
        return "resoumises"
    if c.admin_status == "rejected":
        return "rejetees"
    if c.status == "terminee":
        return "terminees"
    if not c.paid:
        return "non_payees"
    if c.validated and c.is_active:
        return "validees"
    if c.admin_status == "pending_review" and c.paid:
        return "a_valider"

    logger.warning(
        "[admin_validate] Campagne #%d dans un état inattendu "
        "(status=%s, admin_status=%s, paid=%s, validated=%s, is_active=%s)",
        c.id, c.status, c.admin_status, c.paid, c.validated, c.is_active
    )
    return "a_valider"


ONGLETS_CAMPAGNES = {
    "resoumises":  {"label": "Resoumises",        "champ_tri": lambda: Campaign.resubmitted_at.asc()},
    "a_valider":   {"label": "À valider",          "champ_tri": lambda: Campaign.created_at.asc()},
    "non_payees":  {"label": "Non payées",         "champ_tri": lambda: Campaign.created_at.desc()},
    "validees":    {"label": "Validées / actives", "champ_tri": lambda: Campaign.created_at.desc()},
    "terminees":   {"label": "Terminées",          "champ_tri": lambda: Campaign.created_at.desc()},
    "rejetees":    {"label": "Rejetées",           "champ_tri": lambda: Campaign.created_at.desc()},
}


def filtre_onglet_campagne(query, onglet):
    """Traduit un nom d'onglet en filtre SQL — reflète EXACTEMENT
    categorie_admin_campagne(), pour que ce que l'admin voit corresponde
    toujours à ce que la fonction de classement calculerait.
    """
    if onglet == "resoumises":
        return query.filter(Campaign.is_resubmission.is_(True), Campaign.admin_status == "pending_review")
    if onglet == "rejetees":
        return query.filter(
            Campaign.admin_status == "rejected",
            db.or_(Campaign.is_resubmission.is_(False), Campaign.admin_status != "pending_review"),
        )
    if onglet == "terminees":
        return query.filter(Campaign.status == "terminee", Campaign.admin_status != "rejected")
    if onglet == "non_payees":
        return query.filter(
            Campaign.paid.is_(False),
            Campaign.admin_status != "rejected",
            Campaign.status != "terminee",
        )
    if onglet == "validees":
        return query.filter(Campaign.validated.is_(True), Campaign.is_active.is_(True))
    # "a_valider" par défaut
    return query.filter(
        Campaign.paid.is_(True),
        Campaign.admin_status == "pending_review",
        Campaign.is_resubmission.is_(False),
        Campaign.status != "terminee",
    )


def categorie_affichage_campagne(c):
    """Catégorie d'affichage UNIQUE d'une campagne dans mes_campagnes.

    Les conditions sont volontairement ordonnées par priorité : le premier
    cas qui correspond l'emporte, ce qui garantit qu'une campagne n'apparaît
    jamais dans deux blocs à la fois — même si status/admin_status venaient à
    diverger (ex: une valeur de status héritée d'une ancienne version du code,
    que plus aucune route actuelle ne sait produire ni réinterpréter).

    Priorité donnée aux booléens dédiés (paid, validated, is_active) plutôt
    qu'au texte de status partout où c'est possible : ce sont eux que les
    routes de paiement/validation mettent à jour de façon systématique et
    fiable. Le texte de status n'est utilisé que pour les deux états qui
    n'ont pas de booléen équivalent : "rejete" et "terminee".
    """
    if c.status == "rejete" or c.admin_status == "rejected":
        return "refusees"
    if c.status == "terminee":
        return "terminees"
    if not c.paid:
        return "non_payees"
    if not c.validated:
        return "en_attente"
    if c.validated and c.is_active:
        return "en_cours"

    # Filet de sécurité : combinaison non prévue par les règles ci-dessus
    # (ex: validated=True mais is_active=False sans être "terminee"). Ne doit
    # normalement jamais se produire avec le code actuel, mais on préfère
    # ranger une campagne "orpheline" quelque part plutôt que la faire
    # disparaître silencieusement de l'espace annonceur — et être alerté
    # dans les logs plutôt que de le découvrir via un utilisateur.
    logger.warning(
        "[mes_campagnes] Campagne #%d dans un état inattendu "
        "(status=%s, admin_status=%s, paid=%s, validated=%s, is_active=%s)",
        c.id, c.status, c.admin_status, c.paid, c.validated, c.is_active
    )
    return "en_attente"


# ==========================================
# ROUTE : MES CAMPAGNES (ESPACE ANNONCEUR)
# ==========================================
@app.route("/mes-campagnes")
@login_required
def mes_campagnes():
    if current_user.role != "annonceur":
        flash("Accès réservé aux annonceurs.", "danger")
        return redirect(url_for("index"))

    # 🆕 Configuration des tarifs, nécessaire pour l'estimation en temps réel
    # du coût dans la modal de correction (uniquement pour les campagnes non payées)
    config = SystemConfig.get_config()

    # Récupération de toutes les campagnes de l'utilisateur connecté
    user_campaigns = Campaign.query.filter_by(user_id=current_user.id).order_by(Campaign.created_at.desc()).all()

    # 🆕 Classement en une seule passe, catégorie exclusive garantie par
    # categorie_affichage_campagne() : impossible qu'une même campagne
    # atterrisse dans deux buckets à la fois (voir sa docstring).
    buckets = {"refusees": [], "non_payees": [], "en_attente": [], "en_cours": [], "terminees": []}
    for c in user_campaigns:
        buckets[categorie_affichage_campagne(c)].append(c)

    return render_template(
        "mes_campagnes.html",
        refusees=buckets["refusees"],
        non_payees=buckets["non_payees"],
        en_attente=buckets["en_attente"],
        en_cours=buckets["en_cours"],
        terminees=buckets["terminees"],
        departements_communes=DEPARTEMENTS_COMMUNES,
        config=config
    )


# ==========================================
# ROUTE : PARTAGEURS D'UNE CAMPAGNE (ESPACE ANNONCEUR)
# ==========================================
@app.route("/mes-campagnes/<int:campaign_id>/partageurs")
@login_required
def campagne_partageurs(campaign_id):
    if current_user.role != "annonceur":
        flash("Accès réservé aux annonceurs.", "danger")
        return redirect(url_for("index"))

    camp = db.session.get(Campaign, campaign_id)
    if not camp or camp.user_id != current_user.id:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("mes_campagnes"))

    # Sécurité supplémentaire : on ne montre les partageurs
    # que sur une campagne payée et validée par l'admin
    if not camp.paid or not camp.validated:
        flash("Les statistiques de partage ne sont disponibles qu'une fois la campagne validée.", "warning")
        return redirect(url_for("mes_campagnes"))

    # 🆕 La campagne dure-t-elle plus longtemps que prévu, faute d'avoir
    # atteint son objectif de clics ? Affiché en bandeau d'information.
    en_prolongation = campagne_en_prolongation(camp)

    # 1️⃣ Liste des partageurs de cette campagne (pseudo + date + id du CampaignShare)
    shares = (
        db.session.query(
            CampaignShare.id,
            CampaignShare.sharer_id,
            CampaignShare.created_at,
            CampaignShare.note_annonceur,
            CampaignShare.exclu,
            User.pseudo,
            User.code_public,
            User.code_public_le,
        )
        .join(User, User.id == CampaignShare.sharer_id)
        .filter(CampaignShare.campaign_id == campaign_id)
        .all()
    )

    if not shares:
        return render_template(
            "campagne_partageurs.html",
            campaign=camp,
            partageurs=[],
            total_clics=0,
            total_clics_whatsapp=0,
            total_clics_site=0,
            total_clics_frauduleux=0,
            en_prolongation=en_prolongation
        )

    share_ids = [s.id for s in shares]

    # 2️⃣ Comptage des clics VALIDES uniquement, par CampaignShare et par type
    # de lien. Les clics frauduleux ne sont plus mélangés à ces totaux — ils
    # sont comptés séparément ci-dessous, pour rester transparent sans pour
    # autant les facturer à l'annonceur.
    clics_bruts = (
        db.session.query(
            CampaignClick.campaign_share_id,
            CampaignClick.link_type,
            func.count(CampaignClick.id)
        )
        .filter(
            CampaignClick.campaign_share_id.in_(share_ids),
            CampaignClick.is_paid.is_(True),
        )
        .group_by(CampaignClick.campaign_share_id, CampaignClick.link_type)
        .all()
    )

    clics_par_share = {}
    for share_id, link_type, nb in clics_bruts:
        clics_par_share.setdefault(share_id, {"whatsapp": 0, "website": 0})
        clics_par_share[share_id][link_type] = nb

    # Signalements encore en attente de l'admin, par partage
    signales = {
        share_id for (share_id,) in db.session.query(SignalementPartageur.campaign_share_id).filter(
            SignalementPartageur.campaign_share_id.in_(share_ids),
            SignalementPartageur.statut == "en_attente",
        ).all()
    }

    # 3️⃣ Construction de la liste exploitable par le gabarit
    partageurs = []
    for s in shares:
        clics = clics_par_share.get(s.id, {"whatsapp": 0, "website": 0})
        total = clics["whatsapp"] + clics["website"]
        partageurs.append({
            "share_id": s.id,
            "pseudo": s.code_public or f"Partageur n° {s.sharer_id}",
            # Partage antérieur au code : les messages déjà reçus portaient le
            # pseudo, on en montre juste assez pour les reconnaître.
            "ancien": masquer_pseudo(s.pseudo) if (s.code_public_le and s.created_at
                                                   and s.created_at < s.code_public_le) else None,
            "clics_whatsapp": clics["whatsapp"],
            "clics_site": clics["website"],
            "total_clics": total,
            "part_objectif": round(total * 100 / camp.target_whatsapp_views) if camp.target_whatsapp_views else 0,
            "partage_le": heure_locale(s.created_at) if s.created_at else None,
            "note": s.note_annonceur,
            "exclu": s.exclu,
            "signale": s.id in signales,
        })

    # Les partageurs les plus efficaces d'abord
    partageurs.sort(key=lambda p: p["total_clics"], reverse=True)

    total_clics_whatsapp = sum(p["clics_whatsapp"] for p in partageurs)
    total_clics_site = sum(p["clics_site"] for p in partageurs)

    # 4️⃣ Total des clics frauduleux détectés sur cette campagne, tous
    # partageurs confondus — affiché pour la transparence, jamais facturé.
    total_clics_frauduleux = (
        db.session.query(func.count(CampaignClick.id))
        .filter(
            CampaignClick.campaign_share_id.in_(share_ids),
            CampaignClick.is_paid.is_(False),
        )
        .scalar()
    ) or 0

    return render_template(
        "campagne_partageurs.html",
        campaign=camp,
        partageurs=partageurs,
        total_clics=total_clics_whatsapp + total_clics_site,
        total_clics_whatsapp=total_clics_whatsapp,
        total_clics_site=total_clics_site,
        total_clics_frauduleux=total_clics_frauduleux,
        en_prolongation=en_prolongation,
        notes_annonceur=CampaignShare.NOTES_ANNONCEUR,
    )


def _partage_de_mon_annonce(share_id):
    """Partage d'une campagne de l'annonceur connecté, sinon 404."""
    if current_user.role != "annonceur":
        abort(403)
    share = db.session.get(CampaignShare, share_id)
    if not share or share.campaign.user_id != current_user.id or not share.campaign.validated:
        abort(404)
    return share


# ==========================================
# ROUTE : L'ANNONCEUR NOTE LES CONTACTS REÇUS VIA UN PARTAGEUR
# « Aucun contact » : ce partageur ne verra plus ses prochaines campagnes.
# ==========================================
@app.route("/mes-campagnes/partage/<int:share_id>/noter", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def noter_partageur(share_id):
    share = _partage_de_mon_annonce(share_id)
    note = request.form.get("note")
    if note not in CampaignShare.NOTES_ANNONCEUR:
        flash("Note inconnue.", "warning")
    else:
        share.note_annonceur = note
        share.note_annonceur_le = datetime.utcnow()
        db.session.commit()
        pseudo = share.sharer.nom_pour_les_autres() if share.sharer else "ce partageur"
        if note == "aucun_contact":
            flash(f"Noté. {pseudo} ne verra plus vos prochaines campagnes.", "success")
        else:
            flash(f"Merci, votre avis sur {pseudo} est enregistré.", "success")
    return redirect(url_for("campagne_partageurs", campaign_id=share.campaign_id))


# ==========================================
# ROUTE : L'ANNONCEUR SIGNALE UN PARTAGEUR À L'ADMINISTRATION
# ==========================================
@app.route("/mes-campagnes/partage/<int:share_id>/signaler", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def signaler_partageur(share_id):
    share = _partage_de_mon_annonce(share_id)
    motif = bleach.clean((request.form.get("motif") or "").strip())[:2000]
    retour = redirect(url_for("campagne_partageurs", campaign_id=share.campaign_id))

    if len(motif) < 10:
        flash("Expliquez en quelques mots ce que vous avez constaté.", "warning")
        return retour
    if SignalementPartageur.query.filter_by(campaign_share_id=share.id, statut="en_attente").first():
        flash("Ce partageur est déjà signalé, l'administration examine la situation.", "info")
        return retour

    db.session.add(SignalementPartageur(campaign_share_id=share.id, annonceur_id=current_user.id, motif=motif))
    db.session.commit()

    pseudo = f"{share.sharer.nom_pour_les_autres()} ({share.sharer.pseudo})" if share.sharer else f"#{share.sharer_id}"
    notifier_admins_avec_permission(
        "gerer_signalements",
        "Partageur signalé",
        f"{current_user.company_name or current_user.email} signale {pseudo} sur la campagne #{share.campaign_id}.",
        category="warning",
        link=url_for("admin_signalements"),
    )
    db.session.commit()
    flash("Signalement envoyé. Si les clics de ce partageur sont annulés, ils seront rendus à votre objectif.", "success")
    return retour



# ==========================================
# ROUTE : CAMPAGNES EN ATTENTE DE VALIDATION
# ==========================================
@app.route("/campagnes/en-attente")
@login_required
def campagne_en_attente():
    if current_user.role != "annonceur":
        flash("Accès réservé aux annonceurs.", "danger")
        return redirect(url_for("index"))

    # Récupère les campagnes payées mais non encore validées par l'admin
    campagnes = Campaign.query.filter_by(user_id=current_user.id).filter(
        (Campaign.status == "en_attente") | (Campaign.validated == False)
    ).order_by(Campaign.created_at.desc()).all()

    return render_template("campagne_en_attente.html", campagnes=campagnes)




# ==========================================
# ROUTE : PAYER / RELANCER PAIEMENT CAMPAGNE
# ==========================================
def libelle_paiement_portefeuille(campaign_id):
    """Libellé du mouvement de portefeuille qui règle une campagne. C'est lui
    qui permet de retrouver ce qui a déjà été réglé : ne pas le modifier."""
    return f"Utilisation du portefeuille pour le paiement de la campagne #{campaign_id}"


def regle_par_portefeuille(camp):
    """Ce que l'annonceur a déjà réglé de cette campagne avec son portefeuille."""
    total = db.session.query(func.sum(WalletTransaction.amount)).filter(
        WalletTransaction.user_id == camp.user_id,
        WalletTransaction.transaction_type == "campaign_payment",
        WalletTransaction.description == libelle_paiement_portefeuille(camp.id),
    ).scalar()
    return round(max(0.0, -float(total or 0.0)), 2)


def reste_a_regler(camp):
    """Prix de la campagne moins ce que le portefeuille a déjà réglé."""
    return round(max(0.0, (camp.total_cost or 0.0) - regle_par_portefeuille(camp)), 2)


app.jinja_env.globals["reste_a_regler"] = reste_a_regler


def part_portefeuille(solde, reste):
    """Part du reste prise sur le portefeuille. Si elle ne couvre pas tout, le
    complément est un nombre entier de FCFA : FedaPay n'accepte pas les
    centimes, qui seraient sinon perdus ou bloqueraient le paiement."""
    solde = max(0.0, solde or 0.0)
    if solde >= reste:
        return round(reste, 2)
    return round(max(0.0, reste - math.ceil(round(reste - solde, 2))), 2)


def crediter_trop_percu(camp, montant):
    """Rend sur le portefeuille ce qui a été payé au-delà du prix d'une
    campagne. Ne fait pas de commit ; moins d'un franc n'est pas rendu."""
    montant = round(montant, 2)
    if montant < 1:
        return 0.0
    annonceur = verrouiller_compte(camp.user_id)
    if not annonceur:
        return 0.0
    annonceur.wallet_balance = round((annonceur.wallet_balance or 0.0) + montant, 2)
    db.session.add(WalletTransaction(
        user_id=annonceur.id,
        amount=montant,
        balance_after=annonceur.wallet_balance,
        transaction_type="refund_credit",
        description=f"Trop-perçu rendu pour la campagne #{camp.id}",
    ))
    montant_affiche = f"{montant:,.0f}".replace(",", " ")
    envoyer_notification(
        annonceur,
        "Trop-perçu rendu",
        f"Vous aviez payé {montant_affiche} FCFA de trop pour votre campagne #{camp.id}. "
        f"Cette somme est revenue sur votre portefeuille.",
        category="success",
        link=url_for("mes_campagnes"),
        push_async=True,
    )
    logger.warning("[PAIEMENT] Trop-perçu de %.2f FCFA rendu (campagne #%d, user_id=%d)", montant, camp.id, annonceur.id)
    return montant


def _lancer_paiement_fedapay(camp, montant):
    """Crée (ou réutilise) une transaction FedaPay pour le montant donné et
    redirige vers le lien de paiement. Factorisé pour être appelé aussi bien
    pour un paiement intégral que pour le complément après utilisation
    partielle du portefeuille.
    """
    existing = (
        Transaction.query.filter_by(
            campaign_id=camp.id,
            transaction_type="campaign_payment",
            status="pending"
        )
        .order_by(Transaction.created_at.desc())
        .first()
    )

    # 🆕 Une transaction pending n'est réutilisée QUE si son montant correspond
    # exactement à ce qu'il reste à payer maintenant — sinon le montant est
    # obsolète (ex : une partie vient d'être couverte par le portefeuille).
    if existing and existing.fedapay_transaction_id and existing.amount == montant:
        try:
            lien = generer_lien_paiement(existing.fedapay_transaction_id)
            if lien:
                return redirect(lien)
        except Exception as e:
            logger.warning("Réutilisation transaction impossible, création d'une nouvelle : %s", e)

    reference = f"CAMP-{camp.id}-{uuid.uuid4().hex[:10]}"

    try:
        fedapay_tx = creer_transaction(
            montant=montant,
            description=f"Paiement campagne #{camp.id} - {camp.promotion_detail or camp.promotion_type}",
            metadata={
                "type": "campaign_payment",
                "campaign_id": str(camp.id),
                "user_id": str(current_user.id),
                "reference": reference,
            },
            customer_email=current_user.email,
            customer_phone=current_user.whatsapp_number,
            # 🆕 Sans ceci, FedaPay utilise l'URL de callback par défaut du
            # compte marchand, qui ne pointe pas forcément vers notre route
            # de vérification. _external=True génère une URL absolue
            # (https://...), obligatoire car FedaPay est hors de notre site.
            callback_url=url_for("paiement_callback", _external=True),
        )

        if isinstance(fedapay_tx, dict):
            tx_id = fedapay_tx.get("id")
        elif hasattr(fedapay_tx, "id"):
            tx_id = fedapay_tx.id
        else:
            tx_id = fedapay_tx

        if not tx_id:
            raise ValueError("ID de transaction FedaPay introuvable dans la réponse.")

        lien_paiement = generer_lien_paiement(tx_id)
        if not lien_paiement:
            raise ValueError("Impossible de générer le lien de paiement.")

    except Exception as e:
        logger.error("Erreur création paiement FedaPay (campagne %d) : %s", camp.id, e)
        flash("Impossible de générer le paiement pour le moment. Réessayez.", "danger")
        return redirect(url_for("mes_campagnes"))

    transaction = Transaction(
        user_id=current_user.id,
        campaign_id=camp.id,
        reference=reference,
        fedapay_transaction_id=str(tx_id),
        amount=montant,
        currency="XOF",
        transaction_type="campaign_payment",
        status="pending",
    )
    db.session.add(transaction)
    db.session.commit()

    return redirect(lien_paiement)


# ==========================================
# ROUTE : PAYER / RELANCER PAIEMENT CAMPAGNE
# ==========================================
@app.route("/dashboard/annonceur/campagne/<int:campaign_id>/payer", methods=["GET"])
@login_required
def payer_campagne(campaign_id):
    if current_user.role != "annonceur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    camp = db.session.get(Campaign, campaign_id)
    if not camp or camp.user_id != current_user.id:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("mes_campagnes"))

    # Vérification du statut de paiement
    if camp.paid or camp.payment_status == "paid" or camp.status == "active":
        flash("Cette campagne est déjà payée et traitée.", "info")
        return redirect(url_for("mes_campagnes"))

    # =====================================================================
    # 🆕 RECALCUL DU PRIX AVEC LES TARIFS ACTUELS (option A validée avec
    # l'utilisateur) : tant que la campagne n'est pas payée ET qu'aucun
    # paiement PARTIEL via le portefeuille n'a encore été effectué dessus
    # (camp.wallet_partiel_utilise), total_cost doit refléter les tarifs
    # ACTUELS de SystemConfig, pas ceux du jour de création — une campagne
    # non payée doit suivre les changements de tarifs de l'admin jusqu'au
    # moment précis de son paiement.
    #
    # Dès qu'un bout du portefeuille a déjà été déduit sur cette campagne
    # (wallet_partiel_utilise=True), on NE recalcule PLUS JAMAIS : le
    # montant déjà débité ne doit jamais se désynchroniser d'un nouveau
    # total recalculé avec des tarifs différents (voir confirmer_paiement_wallet).
    #
    # Même formule exacte que nouvelle_campagne() / resoumettre_campagne().
    # =====================================================================
    if not camp.paid and not camp.wallet_partiel_utilise and not regle_par_portefeuille(camp):
        config_actuelle = SystemConfig.get_config()

        if camp.display_option == "A":
            cout_par_clic_base = config_actuelle.cost_per_click_video
        elif camp.display_option == "B":
            nombre_fichiers = len(camp.media_files.split(",")) if camp.media_files else 1
            cout_par_clic_base = config_actuelle.cost_per_click_photo * nombre_fichiers
        else:  # Option C : texte seul
            cout_par_clic_base = config_actuelle.cost_per_click_text

        base_clicks_cost = (camp.target_whatsapp_views or 0) * cout_par_clic_base
        commission_percentage = config_actuelle.commission_rate / 100.0
        total_commission = base_clicks_cost * commission_percentage
        camp.total_cost = round(base_clicks_cost + total_commission, 2)
        db.session.commit()

    # Vérification du montant avant d'initier la transaction FedaPay
    if not camp.total_cost or camp.total_cost <= 0:
        flash("Montant de la campagne invalide.", "danger")
        return redirect(url_for("mes_campagnes"))

    # =====================================================================
    # 🆕 Portefeuille : si un solde existe, on propose à l'annonceur de
    # l'utiliser — jamais automatiquement, il choisit sur une page dédiée.
    # =====================================================================
    # Un premier passage a pu régler une partie avec le portefeuille, sans que
    # le complément FedaPay soit payé : on ne demande que ce qui manque.
    solde_wallet = current_user.wallet_balance or 0.0
    reste = reste_a_regler(camp)
    montant_utilisable = part_portefeuille(solde_wallet, reste)
    if montant_utilisable > 0 or reste <= 0:
        return render_template(
            "confirmer_paiement_wallet.html",
            campaign=camp,
            solde_wallet=solde_wallet,
            deja_regle=round(camp.total_cost - reste, 2),
            reste=reste,
            montant_utilisable=montant_utilisable,
            reste_a_payer=round(reste - montant_utilisable, 2),
        )

    # Pas de solde disponible : tout ce qui manque passe par FedaPay
    return _lancer_paiement_fedapay(camp, reste)


# ==========================================
# 🆕 ROUTE : CONFIRMATION D'UTILISATION DU PORTEFEUILLE POUR PAYER
# ==========================================
@app.route("/dashboard/annonceur/campagne/<int:campaign_id>/payer/confirmer", methods=["POST"])
@login_required
def confirmer_paiement_wallet(campaign_id):
    if current_user.role != "annonceur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    camp = verrouiller_campagne(campaign_id)
    if not camp or camp.user_id != current_user.id:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("mes_campagnes"))

    if camp.paid or camp.payment_status == "paid" or camp.status == "active":
        flash("Cette campagne est déjà payée et traitée.", "info")
        return redirect(url_for("mes_campagnes"))

    utiliser_wallet = request.form.get("utiliser_wallet") == "on"
    reste = reste_a_regler(camp)

    if not utiliser_wallet and reste > 0:
        # L'annonceur a décliné : tout ce qui manque passe par FedaPay.
        return _lancer_paiement_fedapay(camp, reste)

    # =====================================================================
    # 🆕 Verrou sur la ligne utilisateur pour débiter le portefeuille en
    # toute sécurité (même principe que demander_retrait).
    # =====================================================================
    utilisateur = verrouiller_compte(current_user.id)
    if utilisateur is None:
        flash("Compte introuvable.", "danger")
        return redirect(url_for("mes_campagnes"))

    solde_actuel = utilisateur.wallet_balance or 0.0
    montant_wallet = part_portefeuille(solde_actuel, reste)

    if montant_wallet <= 0 and reste > 0:
        flash("Votre solde est insuffisant pour être appliqué. Redirection vers le paiement classique.", "warning")
        return _lancer_paiement_fedapay(camp, reste)

    if montant_wallet > 0:
        utilisateur.wallet_balance = round(solde_actuel - montant_wallet, 2)
        db.session.add(WalletTransaction(
            user_id=utilisateur.id,
            amount=-montant_wallet,
            balance_after=utilisateur.wallet_balance,
            transaction_type="campaign_payment",
            description=libelle_paiement_portefeuille(camp.id)
        ))

    # Aucun commit ici : le débit et l'état de la campagne sont enregistrés
    # ensemble, pour qu'une coupure ne débite jamais sans payer.
    reste_a_payer = round(reste - montant_wallet, 2)

    if reste_a_payer <= 0:
        # Tout ce que le portefeuille a réglé, en une ou plusieurs fois. Le
        # prix a pu baisser entre-temps (campagne corrigée) : on rend l'écart.
        total_portefeuille = regle_par_portefeuille(camp)
        crediter_trop_percu(camp, total_portefeuille - camp.total_cost)
        # =================================================================
        # 🆕 Le portefeuille couvre l'intégralité du coût : la campagne est
        # marquée payée immédiatement, sans passer par FedaPay.
        # =================================================================
        camp.paid = True
        camp.payment_status = "paid"
        verrouiller_recompense_partageur(camp, SystemConfig.get_config())  # 🆕
        if camp.admin_status == "approved" or camp.validated:
            camp.is_active = True
            camp.status = "active"
        else:
            camp.is_active = False
            camp.status = "en_attente"

        reference = f"CAMP-{camp.id}-WALLET-{uuid.uuid4().hex[:10]}"
        db.session.add(Transaction(
            user_id=current_user.id,
            campaign_id=camp.id,
            reference=reference,
            fedapay_transaction_id=None,
            amount=min(total_portefeuille, camp.total_cost),
            currency="XOF",
            transaction_type="campaign_payment",
            status="approved",
        ))
        db.session.commit()

        logger.info(
            "[PAIEMENT] Campagne #%d payée intégralement via le portefeuille (user_id=%d, montant=%.2f)",
            camp.id, current_user.id, montant_wallet
        )
        flash(
            (f"Paiement effectué avec {montant_wallet:,.0f} XOF de votre portefeuille ! " if montant_wallet > 0
             else "Votre campagne était déjà entièrement réglée. ")
            + "Votre campagne a été transmise pour validation.",
            "success"
        )
        return redirect(url_for("mes_campagnes"))

    # =========================================================================
    # 🆕 Le portefeuille couvre une partie seulement : le reste passe par
    # FedaPay. On verrouille le prix : total_cost ne doit plus jamais être
    # recalculé pour cette campagne (voir payer_campagne), pour ne jamais
    # désynchroniser le montant déjà déduit du portefeuille avec un nouveau
    # total qui serait recalculé plus tard avec des tarifs différents.
    # =========================================================================
    camp.wallet_partiel_utilise = True
    db.session.commit()

    flash(
        f"{montant_wallet:,.0f} XOF déduits de votre portefeuille. "
        f"Complétez le paiement des {reste_a_payer:,.0f} XOF restants.",
        "info"
    )
    return _lancer_paiement_fedapay(camp, reste_a_payer)


@app.route("/annonceur/campaign/<int:campaign_id>/resoumettre", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def resoumettre_campagne(campaign_id):
    if current_user.role != "annonceur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    camp = db.session.get(Campaign, campaign_id)
    if not camp or camp.user_id != current_user.id:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("mes_campagnes"))

    if camp.admin_status != "rejected" and camp.status != "rejete":
        flash("Seule une campagne rejetée peut être corrigée et resoumise.", "warning")
        return redirect(url_for("mes_campagnes"))

    # Une fois le remboursement activé, le montant est revenu sur le
    # portefeuille : la campagne ne peut plus repartir sans être repayée.
    if camp.refund_status:
        flash("Le remboursement de cette campagne a été activé : elle ne peut plus être corrigée.", "warning")
        return redirect(url_for("mes_campagnes"))

    from models import SystemConfig
    config = SystemConfig.get_config()

    # 1️⃣ Champs texte de base
    promotion_detail = request.form.get("promotion_detail", "").strip()
    description = request.form.get("description", "").strip()

    if not promotion_detail or not description:
        flash("Veuillez remplir tous les champs obligatoires.", "warning")
        return redirect(url_for("mes_campagnes"))

    max_len = 500 if camp.display_option == "C" else 150
    if len(description) > max_len:
        flash(f"La description ne peut pas dépasser {max_len} caractères pour cette option.", "warning")
        return redirect(url_for("mes_campagnes"))

    camp.promotion_detail = bleach.clean(promotion_detail)
    camp.description = bleach.clean(description)

    # 2️⃣ Zones de diffusion
    provinces_list = request.form.getlist("provinces[]")
    communes_list = request.form.getlist("communes[]")
    if provinces_list:
        camp.provinces = ",".join(provinces_list)
    camp.communes = ",".join(communes_list) if communes_list else None

    # =====================================================================
    # 🆕 3️⃣ Objectif de clics / durée — modifiables UNIQUEMENT si la
    # campagne n'a pas encore été payée. Une fois payée, ces valeurs sont
    # verrouillées : les modifier changerait le prix réel sans jamais
    # redemander de paiement complémentaire à l'annonceur.
    # =====================================================================
    if not camp.paid:
        target_views_raw = request.form.get("whatsapp_views")
        duration_days_raw = request.form.get("duration_days")

        if target_views_raw:
            try:
                camp.target_whatsapp_views = int(target_views_raw)
            except ValueError:
                flash("Objectif de clics invalide.", "danger")
                return redirect(url_for("mes_campagnes"))

        if duration_days_raw:
            try:
                duration_days = int(duration_days_raw)
            except ValueError:
                flash("Durée invalide.", "danger")
                return redirect(url_for("mes_campagnes"))
            if duration_days < 1 or duration_days > 30:
                flash("La durée de diffusion doit être comprise entre 1 et 30 jours maximum.", "danger")
                return redirect(url_for("mes_campagnes"))
            camp.duration_days = duration_days

    # 4️⃣ Numéro WhatsApp / site web
    whatsapp_number = request.form.get("whatsapp_number", "").strip()
    if whatsapp_number:
        if not re.match(r"^\+?[0-9]{7,15}$", whatsapp_number):
            flash("Numéro WhatsApp invalide. Utilisez un format international (ex: +22960000000).", "danger")
            return redirect(url_for("mes_campagnes"))
        camp.whatsapp_number = whatsapp_number

    website_url = request.form.get("website_url", "").strip()
    if website_url:
        if not re.match(r"^https?://[^\s]+\.[^\s]{2,}$", website_url):
            flash("Le lien du site web semble invalide. Utilisez un format complet (ex: https://monsite.com).", "danger")
            return redirect(url_for("mes_campagnes"))
        camp.website_url = None if est_lien_whatsapp(website_url) else bleach.clean(website_url)
    elif website_url == "":
        camp.website_url = None

    # 5️⃣ Médias — remplacement optionnel, l'option A/B/C reste figée (celle d'origine de la campagne)
    if camp.display_option == "A":
        video_file = request.files.get("video_file")
        if video_file and video_file.filename:
            ok, err, tmp_path = valider_video(video_file)
            if not ok:
                logger.warning("Upload vidéo rejeté (user %s) : %s", current_user.id, err)
                flash(f"Vidéo refusée : {err}", "danger")
                return redirect(url_for("mes_campagnes"))
            video_generee_nom = f"video_{current_user.id}_{uuid.uuid4().hex}.mp4"
            output_path = os.path.join(current_app.config["UPLOAD_FOLDER"], video_generee_nom)
            shutil.move(tmp_path, output_path)
            camp.media_files = video_generee_nom
            camp.generated_video = video_generee_nom
        cout_par_clic_base = config.cost_per_click_video

    elif camp.display_option == "B":
        # 🆕 Nombre de photos AVANT tout remplacement — sert de plafond si la
        # campagne est déjà payée (voir plus bas).
        nombre_photos_originales = len(camp.media_files.split(",")) if camp.media_files else 0

        fichiers_recus = [f for f in request.files.getlist("media_files") if f and f.filename]
        if fichiers_recus:
            if len(fichiers_recus) > 25:
                flash("Trop de fichiers. Maximum autorisé : 25.", "danger")
                return redirect(url_for("mes_campagnes"))

            # 🆕 Campagne déjà payée : le coût par clic dépend du nombre de
            # photos pour cette option — impossible d'en ajouter davantage
            # sans re-facturer, donc on plafonne au nombre payé initialement.
            if camp.paid and len(fichiers_recus) > nombre_photos_originales:
                flash(
                    f"Cette campagne est déjà payée : vous ne pouvez pas mettre plus de "
                    f"{nombre_photos_originales} photo(s), le nombre payé initialement. "
                    f"Vous pouvez en mettre autant ou moins.",
                    "danger"
                )
                return redirect(url_for("mes_campagnes"))

            noms_fichiers = []
            for fichier in fichiers_recus:
                ok, err = valider_image(fichier)
                if not ok:
                    logger.warning("Upload image rejeté (user %s) : %s", current_user.id, err)
                    continue
                filename = generer_nom_unique(fichier.filename)
                path = os.path.join(current_app.config["UPLOAD_FOLDER"], filename)
                fichier.save(path)
                noms_fichiers.append(filename)
            if not noms_fichiers:
                flash("Aucune photo valide n'a pu être enregistrée.", "danger")
                return redirect(url_for("mes_campagnes"))
            camp.media_files = ",".join(noms_fichiers)
            nombre_fichiers = len(noms_fichiers)
        else:
            nombre_fichiers = nombre_photos_originales or 1
        cout_par_clic_base = config.cost_per_click_photo * nombre_fichiers

    else:  # Option C : texte seul, aucun média
        cout_par_clic_base = config.cost_per_click_text

    # =====================================================================
    # 🆕 6️⃣ Recalcul du coût total — UNIQUEMENT si la campagne n'est pas
    # encore payée. Une fois payée, l'objectif de clics et la durée sont
    # verrouillés (section 3), et le nombre de photos ne peut que rester
    # identique ou diminuer (section 5) : le prix ne peut donc plus changer,
    # on ne le recalcule pas pour éviter tout écart avec ce qui a été payé.
    # =====================================================================
    if not camp.paid:
        base_clicks_cost = camp.target_whatsapp_views * cout_par_clic_base
        commission_percentage = config.commission_rate / 100.0
        total_commission = base_clicks_cost * commission_percentage
        camp.total_cost = round(base_clicks_cost + total_commission, 2)

    camp.views_per_day = int(camp.target_whatsapp_views / camp.duration_days) if camp.duration_days > 0 else camp.target_whatsapp_views
    camp.end_date = datetime.utcnow() + timedelta(days=camp.duration_days)

    # 🆕 6bis️⃣ Réinitialisation complète du quota journalier
    camp.views_today = 0
    camp.current_day_number = 0
    camp.last_quota_date = None
    camp.daily_quota_paused = False
    camp.daily_quota_alert_sent = False
    camp.quota_atteint_le = None  # 🆕 [GRÂCE] efface aussi le délai de grâce
    camp.quota_prealerte_envoyee = False

    # 7️⃣ Réharmonisation des statuts
    camp.rejection_reason = None
    camp.can_claim_refund = False
    camp.is_active = False
    camp.admin_status = "pending_review"

    # 🆕 Marquage de la resoumission — permet à l'admin de distinguer cette
    # campagne des nouvelles jamais encore soumises, et de la trier par ordre
    # d'envoi dans un tableau dédié.
    camp.is_resubmission = True
    camp.resubmitted_at = datetime.utcnow()

    # 🐞 FIX : le paiement réel (camp.paid) décide seul du prochain statut — jamais une supposition
    if camp.paid:
        # Déjà payée avant son rejet (refusée pour un motif de contenu) : repart direct en file d'attente admin
        camp.status = "en_attente"
        db.session.commit()

        notifier_admins_avec_permission(
            "valider_campagnes",
            "Campagne corrigée",
            f"L'annonceur a soumis les corrections pour la campagne #{camp.id}.",
            category="warning",
            link=url_for("admin_validate"),
        )
        db.session.commit()

        flash("Vos corrections ont été enregistrées. La campagne a été renvoyée à l'administration pour validation.", "success")
        redirect_target = url_for("mes_campagnes")
    else:
        # Jamais payée : doit repasser par le paiement AVANT de revenir dans la file d'attente admin
        camp.status = "non_payee"
        camp.payment_status = "unpaid"

        # =================================================================
        # 🆕 🐞 FIX CRITIQUE : le montant a pu changer (objectif de clics ou
        # durée modifiés ci-dessus). Une transaction FedaPay a son montant
        # figé dès sa création : si une ancienne transaction "pending" pour
        # cette campagne existe encore, payer_campagne() la réutiliserait
        # telle quelle — l'annonceur paierait alors l'ANCIEN montant, pas le
        # nouveau. On invalide donc toute transaction pending existante pour
        # forcer la création d'une transaction fraîche, au bon montant.
        # =================================================================
        anciennes_transactions_pending = Transaction.query.filter_by(
            campaign_id=camp.id,
            transaction_type="campaign_payment",
            status="pending"
        ).all()
        for tx in anciennes_transactions_pending:
            tx.status = "canceled"

        db.session.commit()

        flash("Vos corrections ont été enregistrées. Veuillez maintenant procéder au paiement pour envoyer votre campagne à l'administration.", "info")
        redirect_target = url_for("payer_campagne", campaign_id=camp.id)

    logger.info(
        "[ACTION ANNONCEUR] Campagne #%d corrigée et resoumise par l'utilisateur id=%d (déjà payée=%s)",
        campaign_id, current_user.id, camp.paid
    )

    return redirect(redirect_target)

# ==========================================
# 🆕 ROUTE ADMIN : VUE GLOBALE DES TRANSACTIONS (paiements + retraits)
# ==========================================
@app.route("/admin/transactions")
@login_required
def admin_transactions_globales():
    verifier_droits_admin("voir_transactions")

    from models import WithdrawalRequest

    # =========================================================================
    # 1️⃣ FILTRES — PAIEMENTS DES ANNONCEURS
    # =========================================================================
    filtre_statut_paiement = request.args.get("statut_paiement", "").strip()
    recherche_paiement = request.args.get("recherche_paiement", "").strip()

    query_transactions = Transaction.query

    if filtre_statut_paiement:
        query_transactions = query_transactions.filter(Transaction.status == filtre_statut_paiement)

    if recherche_paiement:
        terme = f"%{recherche_paiement}%"
        query_transactions = query_transactions.join(User, User.id == Transaction.user_id).filter(
            db.or_(
                Transaction.reference.ilike(terme),
                Transaction.fedapay_transaction_id.ilike(terme),
                User.email.ilike(terme)
            )
        )

    transactions = query_transactions.order_by(Transaction.created_at.desc()).limit(200).all()

    # Association manuelle de l'utilisateur pour l'affichage
    for t in transactions:
        t.demandeur = db.session.get(User, t.user_id)

    total_paiements_approuves = (
        db.session.query(func.coalesce(func.sum(Transaction.amount), 0.0))
        .filter(Transaction.status == "approved")
        .scalar()
    )

    # =========================================================================
    # 2️⃣ FILTRES — RETRAITS DES PARTAGEURS
    # =========================================================================
    filtre_statut_retrait = request.args.get("statut_retrait", "").strip()
    recherche_retrait = request.args.get("recherche_retrait", "").strip()

    query_retraits = WithdrawalRequest.query

    if filtre_statut_retrait:
        query_retraits = query_retraits.filter(WithdrawalRequest.status == filtre_statut_retrait)

    if recherche_retrait:
        terme = f"%{recherche_retrait}%"
        query_retraits = query_retraits.join(User, User.id == WithdrawalRequest.user_id).filter(
            db.or_(
                WithdrawalRequest.payout_phone.ilike(terme),
                User.email.ilike(terme),
                User.pseudo.ilike(terme),
                User.code_public.ilike(terme)
            )
        )

    retraits = query_retraits.order_by(WithdrawalRequest.requested_at.desc()).limit(200).all()

    for d in retraits:
        d.demandeur = db.session.get(User, d.user_id)

    total_retraits_payes = (
        db.session.query(func.coalesce(func.sum(WithdrawalRequest.amount), 0.0))
        .filter(WithdrawalRequest.status == "paid")
        .scalar()
    )

    return render_template(
        "admin_transactions_globales.html",
        transactions=transactions,
        retraits=retraits,
        total_paiements_approuves=total_paiements_approuves,
        total_retraits_payes=total_retraits_payes,
        filtre_statut_paiement=filtre_statut_paiement,
        recherche_paiement=recherche_paiement,
        filtre_statut_retrait=filtre_statut_retrait,
        recherche_retrait=recherche_retrait
    )

# ==========================================
# 🆕 ROUTE : MES TRANSACTIONS (ESPACE ANNONCEUR)
# ==========================================
@app.route("/annonceur/mes-transactions")
@login_required
def mes_transactions():
    if current_user.role != "annonceur":
        flash("Accès réservé aux annonceurs.", "danger")
        return redirect(url_for("index"))

    transactions = (
        Transaction.query
        .filter_by(user_id=current_user.id)
        .order_by(Transaction.created_at.desc())
        .all()
    )

    total_paye = sum(t.amount for t in transactions if t.status == "approved")

    return render_template(
        "mes_transactions.html",
        transactions=transactions,
        total_paye=total_paye
    )   


# ==========================================
# 🆕 UTILITAIRE : GÉNÉRATION PDF À PARTIR D'UN TEMPLATE HTML
# ==========================================


def generer_pdf_depuis_template(template_name, contexte, nom_fichier, certification_info=None):
    """
    Génère un PDF à partir d'un template Jinja2 et le retourne en téléchargement.

    Si certification_info est fourni (dict avec doc_type, user, montant_reference,
    nb_lignes), une ligne DocumentCertification est créée AVANT le rendu, et son
    UUID + son URL de vérification + son QR code sont injectés dans le contexte
    du template sous doc_uuid / doc_verification_url / doc_qr_code — pour que le
    cachet visuel puisse s'en servir.
    """
    if certification_info:
        certification = creer_certification(
            doc_type=certification_info["doc_type"],
            user=certification_info["user"],
            montant_reference=certification_info["montant_reference"],
            nb_lignes=certification_info["nb_lignes"],
        )
        verification_url = url_for(
            "verifier_document", doc_uuid=certification.doc_uuid, _external=True
        )
        contexte = dict(contexte)  # copie pour ne pas muter l'appelant
        contexte["doc_uuid"] = certification.doc_uuid
        contexte["doc_verification_url"] = verification_url
        contexte["doc_qr_code"] = generer_qr_code_base64(verification_url)

    html_rendu = render_template(template_name, **contexte)

    buffer = BytesIO()
    resultat = pisa.CreatePDF(html_rendu, dest=buffer, encoding="utf-8")

    if resultat.err:
        logger.error("Erreur génération PDF (%s) : %d erreur(s)", nom_fichier, resultat.err)
        raise ValueError("Erreur lors de la génération du PDF.")

    buffer.seek(0)
    response = make_response(buffer.read())
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = f"attachment; filename={nom_fichier}"
    return response




DOCUMENT_SIGNING_SECRET = os.environ.get("DOCUMENT_SIGNING_SECRET")

def _signer_certification(doc_type, user_id, montant_reference, nb_lignes, created_at_iso):
    """HMAC-SHA256 sur les champs figés — détecte toute altération de la ligne."""
    if not DOCUMENT_SIGNING_SECRET:
        raise RuntimeError("DOCUMENT_SIGNING_SECRET doit être défini en variable d'environnement.")
    message = f"{doc_type}|{user_id}|{montant_reference:.2f}|{nb_lignes}|{created_at_iso}"
    return hmac.new(
        DOCUMENT_SIGNING_SECRET.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def creer_certification(doc_type, user, montant_reference, nb_lignes):
    """Crée et enregistre la certification d'un document généré. Retourne l'objet."""
    created_at = datetime.utcnow()
    signature = _signer_certification(doc_type, user.id, montant_reference, nb_lignes, created_at.isoformat())

    certification = DocumentCertification(
        doc_type=doc_type,
        user_id=user.id,
        montant_reference=montant_reference,
        nb_lignes=nb_lignes,
        signature=signature,
        created_at=created_at,
    )
    db.session.add(certification)
    db.session.commit()
    return certification


# ==========================================
# 🆕 ROUTE : EXPORT PDF — MES RETRAITS (PARTAGEUR)
# ==========================================
@app.route("/partageur/mes-retraits/pdf")
@login_required
def mes_retraits_pdf():
    # 🆕 Ouvert aux partageurs ET aux annonceurs, même raison que mes_retraits() :
    # les deux partagent le même portefeuille (wallet_balance) et le même
    # circuit de retrait (WithdrawalRequest / WalletTransaction).
    if current_user.role not in ("partageur", "annonceur"):
        flash("Accès réservé aux partageurs et annonceurs.", "danger")
        return redirect(url_for("index"))

    from models import WithdrawalRequest, WalletTransaction

    demandes = (
        WithdrawalRequest.query
        .filter_by(user_id=current_user.id)
        .order_by(WithdrawalRequest.requested_at.desc())
        .all()
    )
    mouvements = (
        WalletTransaction.query
        .filter_by(user_id=current_user.id)
        .order_by(WalletTransaction.created_at.desc())
        .all()
    )

    try:
        return generer_pdf_depuis_template(
            "mes_retraits_pdf.html",
            {
                "user": current_user,
                "demandes": demandes,
                "mouvements": mouvements,
                "solde_actuel": current_user.wallet_balance or 0.0,
                "date_generation": heure_locale(datetime.utcnow(), "%d/%m/%Y à %H:%M"),
            },
            f"pubwek_retraits_{current_user.id}.pdf",
            certification_info={
                "doc_type": "retraits",
                "user": current_user,
                "montant_reference": current_user.wallet_balance or 0.0,
                "nb_lignes": len(demandes) + len(mouvements),
            },
        )
    except ValueError:
        flash("Impossible de générer le PDF pour le moment. Réessayez.", "danger")
        return redirect(url_for("mes_retraits"))



# ==========================================
# 🆕 ROUTE : EXPORT PDF — MES TRANSACTIONS (ANNONCEUR)
# ==========================================
@app.route("/annonceur/mes-transactions/pdf")
@login_required
def mes_transactions_pdf():
    if current_user.role != "annonceur":
        flash("Accès réservé aux annonceurs.", "danger")
        return redirect(url_for("index"))

    transactions = (
        Transaction.query
        .filter_by(user_id=current_user.id)
        .order_by(Transaction.created_at.desc())
        .all()
    )
    total_paye = sum(t.amount for t in transactions if t.status == "approved")

    try:
        return generer_pdf_depuis_template(
            "mes_transactions_pdf.html",
            {
                "user": current_user,
                "transactions": transactions,
                "total_paye": total_paye,
                "date_generation": heure_locale(datetime.utcnow(), "%d/%m/%Y à %H:%M"),
            },
            f"pubwek_transactions_{current_user.id}.pdf",
            certification_info={
                "doc_type": "transactions",
                "user": current_user,
                "montant_reference": total_paye,
                "nb_lignes": len(transactions),
            },
        )
    except ValueError:
        flash("Impossible de générer le PDF pour le moment. Réessayez.", "danger")
        return redirect(url_for("mes_transactions"))


@app.route('/accepter-cgu', methods=['POST'])
@login_required
def accepter_cgu():
    current_user.has_accepted_terms = True
    db.session.commit()
    return jsonify({'success': True})    


# =========================================================================
# 💳 APPLICATION D'UN PAIEMENT FEDAPAY
#
# Deux chemins mènent ici : le retour navigateur (paiement_callback) et le
# webhook FedaPay. Les deux appellent la même fonction, qui est idempotente :
# le premier arrivé applique les effets, le second ne fait rien.
# =========================================================================


def _statut_fedapay(details):
    """Extrait le statut quelle que soit la forme de la réponse FedaPay."""
    if isinstance(details, dict):
        return details.get("status")
    return getattr(details, "status", None)


def verrouiller_recompense_partageur(camp, config):
    """Calcule et verrouille sur la campagne (reward_per_click_locked) la
    récompense par clic du partageur, avec les tarifs de SystemConfig
    ACTUELS. À appeler UNE SEULE FOIS, exactement au moment où le paiement
    de la campagne est confirmé (camp.paid passe à True) — voir
    appliquer_paiement_confirme() et confirmer_paiement_wallet().

    Protection contre un double appel : ne fait rien si déjà verrouillée.
    """
    if camp.reward_per_click_locked is not None:
        return
    if camp.media_type == "video":
        valeur = config.reward_per_click_video or 0.0
    elif camp.media_type == "photo":
        nombre_photos = len(camp.media_files.split(",")) if camp.media_files else 1
        valeur = (config.reward_per_click_photo or 0.0) * nombre_photos
    else:
        valeur = config.reward_per_click_text or 0.0
    camp.reward_per_click_locked = valeur


def appliquer_paiement_confirme(transaction, details=None):
    """Applique les effets métier d'un paiement approuvé. Idempotent.

    Retourne l'un de : "deja_traite", "campagne", "abonnement", "autre".
    Ne fait aucun commit : l'appelant décide du moment.
    """
    # Le retour du navigateur et le webhook arrivent souvent ensemble.
    if transaction.id:
        transaction = verrouiller(Transaction, transaction.id) or transaction
    if transaction.status == "approved" and transaction.verified_at:
        return "deja_traite"

    premiere_fois = transaction.status != "approved"
    transaction.status = "approved"
    transaction.verified_at = datetime.utcnow()
    if isinstance(details, dict):
        transaction.raw_response = details

    if transaction.campaign_id:
        camp = verrouiller_campagne(transaction.campaign_id)
        if camp:
            # Payé en trop : campagne déjà payée par un autre moyen, ou ancien
            # lien FedaPay au prix entier alors que le portefeuille en a réglé
            # une partie. L'écart revient sur le portefeuille.
            if premiere_fois:
                trop = transaction.amount if camp.paid else (
                    regle_par_portefeuille(camp) + transaction.amount - (camp.total_cost or 0.0))
                crediter_trop_percu(camp, trop)
            camp.paid = True
            camp.payment_status = "paid"
            verrouiller_recompense_partageur(camp, SystemConfig.get_config())  # 🆕

            # Si l'admin avait déjà validé la campagne avant paiement
            if camp.admin_status == "approved" or camp.validated:
                camp.is_active = True
                camp.status = "active"
            else:
                camp.is_active = False
                camp.status = "en_attente"  # Passe en attente de modération admin

            # =================================================================
            # 🆕 Notification systématique à l'annonceur — indépendante du
            # chemin emprunté (webhook OU retour navigateur). Sans ceci, un
            # paiement confirmé uniquement via webhook (cas fréquent en mobile
            # money, quand le client ferme l'onglet après le SMS de
            # confirmation) ne générait AUCUNE trace visible côté annonceur :
            # ni cloche, ni push, ni message. Il ne savait le découvrir qu'en
            # retournant consulter sa liste de campagnes de lui-même.
            # =================================================================
            annonceur = db.session.get(User, camp.user_id)
            if annonceur:
                nom_campagne = camp.promotion_detail or camp.promotion_type or f"#{camp.id}"
                if camp.is_active:
                    titre = "Paiement confirmé : campagne active"
                    message = (
                        f"Votre paiement de {transaction.amount:,.0f} FCFA pour la campagne "
                        f"« {nom_campagne} » a été confirmé. Elle est déjà validée et diffusée."
                    )
                else:
                    titre = "Paiement confirmé"
                    message = (
                        f"Votre paiement de {transaction.amount:,.0f} FCFA pour la campagne "
                        f"« {nom_campagne} » a été confirmé. Elle est maintenant transmise à "
                        f"l'administration pour validation."
                    )
                envoyer_notification(
                    annonceur,
                    titre,
                    message,
                    category="success",
                    link=url_for("mes_campagnes"),
                    push_async=True,
                )
        return "campagne"

    # Les abonnements vidéo ont été retirés du produit. Une transaction de ce
    # type ne peut plus être créée ; si une ancienne remontait encore, elle est
    # simplement marquée payée sans effet métier.
    return "autre"


def appliquer_paiement_echoue(transaction, statut):
    """Répercute une annulation ou un refus. Ne fait aucun commit."""
    transaction.status = statut
    if transaction.campaign_id:
        camp = db.session.get(Campaign, transaction.campaign_id)
        if camp and not camp.paid:
            camp.payment_status = "unpaid"
            camp.paid = False
            camp.is_active = False
            camp.status = "non_payee"


# ==========================================
# ROUTE : CALLBACK DE PAIEMENT FEDAPAY
# ==========================================
@app.route("/dashboard/annonceur/paiement/callback", methods=["GET"])
@login_required
def paiement_callback():
    """
    Route de retour après le parcours de paiement FedaPay.
    Vérifie le statut de la transaction directement auprès de FedaPay.

    Ce retour reste un confort d'affichage : la source de vérité est le webhook
    (/webhooks/fedapay), qui fonctionne même si le client ferme son navigateur.
    """
    # FedaPay passe l'ID sous le paramètre 'id' dans l'URL après redirection
    fedapay_id = request.args.get("id") or request.args.get("transaction_id")

    if not fedapay_id:
        flash("Aucun identifiant de transaction n'a été fourni.", "warning")
        return redirect(url_for("mes_campagnes"))

    # 1. Recherche de la transaction locale correspondante
    transaction = Transaction.query.filter_by(
        fedapay_transaction_id=str(fedapay_id),
        user_id=current_user.id
    ).first()

    if not transaction:
        flash("Transaction introuvable dans notre système.", "danger")
        return redirect(url_for("mes_campagnes"))

    # Si la transaction a déjà été traitée (webhook plus rapide, ou rechargement)
    if transaction.status == "approved" and transaction.verified_at:
        # 🆕 Même lien direct que ci-dessous, pour le cas où le webhook a
        # déjà tout traité avant que l'annonceur ne revienne sur cette page.
        if transaction.campaign_id:
            flash(
                Markup(
                    'Votre paiement a déjà été validé avec succès ! '
                    '<a href="{link}" class="btn btn-sm btn-success ms-2">Voir ma campagne</a>'
                ).format(link=url_for("mes_campagnes", _anchor=f"campagne-{transaction.campaign_id}")),
                "success"
            )
        else:
            flash("Votre paiement a déjà été validé avec succès !", "success")
        return redirect(url_for("mes_campagnes"))

    # 2. Vérification côté serveur via verifier_transaction()
    try:
        details = verifier_transaction(transaction.fedapay_transaction_id)
        status_fedapay = _statut_fedapay(details)

        if status_fedapay in ["approved", "transferred"]:
            resultat = appliquer_paiement_confirme(transaction, details)
            db.session.commit()

            if resultat == "campagne":
                camp = db.session.get(Campaign, transaction.campaign_id) if transaction.campaign_id else None
                if camp:
                    # 🆕 Message enrichi : montant, référence campagne, lien
                    # direct vers elle (ancre) plutôt qu'un renvoi générique
                    # vers toute la liste — l'annonceur n'a plus à la chercher.
                    nom_campagne = camp.promotion_detail or camp.promotion_type or f"#{camp.id}"
                    suite = (
                        "Elle est déjà validée et diffusée." if camp.is_active
                        else "Elle est maintenant transmise à l'administration pour validation."
                    )
                    flash(
                        Markup(
                            'Paiement de {montant} FCFA confirmé pour « {nom} » {suite} '
                            '<a href="{link}" class="btn btn-sm btn-success ms-2">Voir ma campagne</a>'
                        ).format(
                            montant=f"{transaction.amount:,.0f}",
                            nom=escape(nom_campagne),
                            suite=suite,
                            link=url_for("mes_campagnes", _anchor=f"campagne-{camp.id}"),
                        ),
                        "success"
                    )
                else:
                    flash("Paiement effectué avec succès ! Votre campagne a été transmise pour validation.", "success")
            elif resultat == "abonnement":
                flash("Félicitations ! Votre abonnement de génération vidéo est actif.", "success")
            else:
                flash("Paiement validé avec succès !", "success")

        elif status_fedapay in ["canceled", "declined"]:
            appliquer_paiement_echoue(transaction, status_fedapay)
            db.session.commit()

            # 🆕 Message enrichi : lien direct vers la campagne concernée
            # (section "Paiement en attente" de mes_campagnes.html, qui
            # contient déjà le bouton "Finaliser le Paiement Maintenant")
            # plutôt qu'un avertissement générique sans action concrète.
            camp = db.session.get(Campaign, transaction.campaign_id) if transaction.campaign_id else None
            if camp:
                nom_campagne = camp.promotion_detail or camp.promotion_type or f"#{camp.id}"
                motif = "refusé par votre opérateur ou votre banque" if status_fedapay == "declined" else "annulé"
                flash(
                    Markup(
                        'Le paiement pour « {nom} » a été {motif}. Aucune somme n\'a été débitée. '
                        '<a href="{link}" class="btn btn-sm btn-warning ms-2">Relancer le paiement</a>'
                    ).format(
                        nom=escape(nom_campagne),
                        motif=motif,
                        link=url_for("mes_campagnes", _anchor=f"campagne-{camp.id}"),
                    ),
                    "warning"
                )
            else:
                flash("Le paiement a été annulé ou a échoué. Vous pouvez réessayer.", "warning")

        else:  # Statut encore 'pending'
            flash("Le paiement est toujours en cours de traitement. Un moment svp... ⏳", "info")

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur vérification paiement FedaPay (TX: %s) : %s", fedapay_id, e)
        flash("Erreur lors de la vérification de votre paiement. Réessayez plus tard.", "danger")

    return redirect(url_for("mes_campagnes"))


# ==========================================
# ROUTE : WEBHOOK FEDAPAY
# ==========================================
@app.route("/webhooks/fedapay", methods=["POST"])
@csrf.exempt
@limiter.exempt
def webhook_fedapay():
    """
    Notification serveur-à-serveur envoyée par FedaPay à chaque changement de
    statut d'une transaction.

    Sans cette route, une campagne n'était marquée payée que si le client
    revenait sur le site après le paiement. En mobile money, beaucoup ferment
    l'onglet dès la confirmation par SMS : l'argent était débité et la campagne
    restait bloquée en « non payée ».
    """
    secret = current_app.config.get("FEDAPAY_WEBHOOK_SECRET") or ""
    if not secret:
        logger.error("[SECURITE] Webhook FedaPay reçu mais FEDAPAY_WEBHOOK_SECRET n'est pas configuré.")
        abort(503)

    # FedaPay signe le corps de la requête (en-tête x-fedapay-signature,
    # format « t=<horodatage>,s=<signature> »).
    entete = request.headers.get("x-fedapay-signature", "")
    corps_brut = request.get_data()

    signature_fournie = None
    horodatage = None
    for partie in entete.split(","):
        cle, _, valeur = partie.strip().partition("=")
        if cle == "s":
            signature_fournie = valeur
        elif cle == "t":
            horodatage = valeur

    if not signature_fournie or not horodatage:
        logger.warning("[SECURITE] Webhook FedaPay sans signature exploitable.")
        abort(400)

    attendu = hmac.new(
        secret.encode("utf-8"),
        f"{horodatage}.".encode("utf-8") + corps_brut,
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(signature_fournie, attendu):
        logger.warning("[SECURITE] Webhook FedaPay rejeté : signature invalide.")
        abort(400)

    data = request.get_json(silent=True) or {}
    entite = data.get("entity") or data.get("data") or {}
    fedapay_id = entite.get("id") or data.get("id")

    if not fedapay_id:
        logger.warning("Webhook FedaPay sans identifiant de transaction.")
        return jsonify({"ok": True}), 200

    transaction = Transaction.query.filter_by(
        fedapay_transaction_id=str(fedapay_id)
    ).first()

    if not transaction:
        logger.warning("Webhook FedaPay pour une transaction inconnue (id=%s).", fedapay_id)
        return jsonify({"ok": True}), 200

    # On ne fait jamais confiance au statut annoncé dans le webhook : on
    # réinterroge FedaPay, comme pour le retour navigateur.
    try:
        details = verifier_transaction(transaction.fedapay_transaction_id)
        statut = _statut_fedapay(details)

        if statut in ["approved", "transferred"]:
            resultat = appliquer_paiement_confirme(transaction, details)
            db.session.commit()
            logger.info(
                "[PAIEMENT] Webhook FedaPay appliqué (tx=%s, type=%s, resultat=%s)",
                fedapay_id, transaction.transaction_type, resultat
            )
        elif statut in ["canceled", "declined"]:
            appliquer_paiement_echoue(transaction, statut)
            db.session.commit()
            logger.info("[PAIEMENT] Webhook FedaPay : transaction %s %s", fedapay_id, statut)

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur traitement webhook FedaPay (tx=%s) : %s", fedapay_id, e)
        # 500 : FedaPay réessaiera l'envoi.
        return jsonify({"ok": False}), 500

    return jsonify({"ok": True}), 200












def trouver_parrain(ref):
    """Compte désigné par un lien de parrainage : code public, sinon pseudo ou
    numéro de compte (liens partagés avant le code public)."""
    ref = (ref or "").strip()[:60]
    parrain = User.query.filter(User.code_public == ref.upper()).first() or User.query.filter(User.pseudo == ref).order_by(User.id).first()
    if not parrain and ref.isascii() and ref.isdigit() and len(ref) <= 9:
        parrain = db.session.get(User, int(ref))
    return parrain


@app.route("/")
def index():
    # Capture du parrain des l'accueil, pour que le meme lien de parrainage
    # fonctionne peu importe le role choisi ensuite (annonceur ou partageur).
    # register() capture aussi le ref directement de son cote : les anciens
    # liens deja partages (vers /register/annonceur?ref=...) continuent donc
    # de fonctionner sans rien changer. La capture passe avant la redirection
    # ci-dessous : un visiteur deja connecte n'est pas concerne, mais l'ordre
    # garde le comportement d'origine intact pour tous les autres.
    ref_param = request.args.get("ref")
    if ref_param:
        referrer = trouver_parrain(ref_param)

        if referrer:
            session["referrer_id"] = referrer.id
            logger.info("Parrain détecté et stocké en session (accueil) : %s (ID: %s)", referrer.pseudo, referrer.id)

    # Un visiteur connecte n'a plus rien a faire sur la page de presentation :
    # on l'envoie directement la ou il travaille. La page d'accueil reste
    # accessible aux visiteurs non connectes et apres une deconnexion.
    if current_user.is_authenticated:
        if current_user.role in ("admin", "sous_admin"):
            return redirect(url_for("admin_validate"))
        if current_user.role == "annonceur":
            return redirect(url_for("dashboard_annonceur"))
        if current_user.role == "partageur":
            return redirect(url_for("dashboard_partageur"))
    # Le simulateur doit annoncer les tarifs reellement appliques, pas des
    # valeurs figees dans le gabarit.
    return render_template("index.html", config=SystemConfig.get_config(), classement=_classement_accueil())


def _classement_accueil():
    """Podium du mois pour la page d'accueil. Rien tant qu'il n'y a pas trois
    participants, et jamais d'erreur : l'accueil passe avant le classement."""
    try:
        courant = classement_mois.mois_courant()
        donnees = classement_mois.classement_partageurs(*courant, taille=3)
        if len(donnees["lignes"]) < 3:
            return None
        return {"lignes": donnees["lignes"], "total": donnees["total"],
                "de_mois": classement_mois.de_mois(*courant),
                "saison": classement_mois.saison(*courant)}
    except Exception as e:
        db.session.rollback()
        logger.error("Classement indisponible sur l'accueil : %s", e)
        return None


@app.route("/a-propos")
def a_propos():
    return render_template("a_propos.html")


# Les deux documents legaux ont chacun leur adresse : on doit pouvoir les
# envoyer a un prestataire de paiement, a l'APDP ou a un annonceur qui
# conteste, les mettre en favori et les imprimer. La fenetre d'acceptation
# a la premiere connexion reste en place, elle pointe desormais ici.
@app.route("/cgu")
def cgu():
    return render_template("cgu.html", config=SystemConfig.get_config())


@app.route("/confidentialite")
def confidentialite():
    return render_template("confidentialite.html")


# Deux pages de profil : un commerce et un partageur ne cherchent pas la
# meme chose, chacun a desormais son argumentaire, son simulateur et sa FAQ.
# Le simulateur lit les tarifs configures, il ne les invente pas.
@app.route("/pour-les-annonceurs")
def page_annonceurs():
    return render_template("annonceurs.html", config=SystemConfig.get_config())


@app.route("/pour-les-partageurs")
def page_partageurs():
    return render_template("partageurs.html", config=SystemConfig.get_config())


# =========================================================================
# CLASSEMENT PUBLIC DU MOIS
# Les calculs sont dans classement.py. La page se rafraîchit seule toutes les
# cinq minutes : le script de la page redemande /classement?fragment=1 et ne
# remplace que le bloc du classement.
# =========================================================================
VUES_CLASSEMENT = ("benin", "departement", "revelation")


@app.route("/classement")
def page_classement():
    courant = classement_mois.mois_courant()
    demande = classement_mois.lire_cle_mois(request.args.get("mois"))
    annee, mois = demande if (demande and demande <= courant) else courant
    en_cours = (annee, mois) == courant
    etat = classement_mois.etat_saison(annee, mois)

    vue = request.args.get("vue", "benin")
    if vue not in VUES_CLASSEMENT:
        vue = "benin"
    departements, par_defaut = classement_mois.departements_participants(annee, mois)
    departement = ""
    if vue == "departement":
        departement = request.args.get("departement") or ""
        if departement not in departements:
            # Un partageur connecté tombe sur son propre département.
            propre = classement_mois.departement_de(current_user.commune, current_user.province) \
                if current_user.is_authenticated else ""
            departement = propre if propre in departements else par_defaut

    if vue == "departement" and not departement:
        donnees = {"lignes": [], "total": 0}
    else:
        donnees = classement_mois.classement_partageurs(
            annee, mois, departement=departement or None, revelation=(vue == "revelation"))

    # Situation du lot de ce département, tant que le mois n'est pas publié.
    lot_departement = None
    saison = classement_mois.saison(annee, mois)
    if departement and etat != "officiel" and saison and (saison.recompense_departement or "").strip():
        etats, _ = classement_mois.etat_lots_departement(classement_mois.lignes_du_mois(annee, mois))
        lot_departement = dict(etats[departement], texte=saison.recompense_departement.strip())

    contexte = dict(
        annee=annee, mois=mois, en_cours=en_cours, etat=etat,
        cle_mois=classement_mois.cle_mois(annee, mois),
        nom_mois=classement_mois.nom_du_mois(annee, mois),
        de_mois=classement_mois.de_mois(annee, mois),
        vue=vue, departement=departement, departements=departements, donnees=donnees,
        lot_departement=lot_departement, dans_departement=classement_mois.DANS.get(departement, ""),
        mis_a_jour=classement_mois.maintenant_benin(),
    )
    if request.args.get("fragment") == "1":
        return render_template("_blocs/classement_direct.html", **contexte)

    palmares = None
    if en_cours:
        precedent = classement_mois.mois_precedent(*courant)
        top = classement_mois.classement_partageurs(*precedent, taille=3)["lignes"]
        if top:
            nouveaux = classement_mois.classement_partageurs(*precedent, revelation=True, taille=1)["lignes"]
            palmares = {
                "de_mois": classement_mois.de_mois(*precedent),
                "cle_mois": classement_mois.cle_mois(*precedent),
                "podium": top,
                "revelation": nouveaux[0] if nouveaux else None,
                "officiel": classement_mois.est_publie(*precedent),
            }

    participe = None
    if current_user.is_authenticated and current_user.a_le_profil("partageur"):
        participe = bool(current_user.classement_visible)

    # Compte à rebours rendu côté serveur : la page est juste même sans script.
    fin_saison = classement_mois.fin_de_saison_locale(annee, mois)
    debut_saison = classement_mois.debut_de_saison_locale(annee, mois)
    maintenant = classement_mois.maintenant_benin()
    reste = max(0, int((fin_saison - maintenant).total_seconds()))
    rebours = (
        ("jours", "jours", reste // 86400),
        ("heures", "heures", reste % 86400 // 3600),
        ("minutes", "min", reste % 3600 // 60),
        ("secondes", "s", reste % 60),
    )
    duree = (fin_saison - debut_saison).total_seconds()
    avancement = min(100, max(0, round((maintenant - debut_saison).total_seconds() / duree * 100)))
    dernier_jour = fin_saison - timedelta(days=1)

    return render_template(
        "classement.html",
        **contexte,
        rebours=rebours,
        avancement=avancement,
        fin_saison=fin_saison,
        fin_saison_jour=f"{dernier_jour.day} {classement_mois.nom_du_mois(annee, mois)}",
        date_resultats=f"3 {classement_mois.nom_du_mois(fin_saison.year, fin_saison.month)}",
        palmares=palmares,
        commerces=classement_mois.commerces_a_l_honneur(annee, mois),
        saison=saison,
        participe=participe,
        config=SystemConfig.get_config(),
    )


@app.route("/classement/logo/<int:user_id>")
def logo_commerce_classement(user_id):
    """Logo d'un commerce affiché sur la page publique du classement.

    /uploads exige une connexion et un droit sur le fichier. Ici, seul le logo
    d'un commerce qui a accepté d'être montré, et qui est à l'honneur ce mois-ci
    ou sur un mois publié, peut être lu sans compte."""
    u = db.session.get(User, user_id)
    if not u or not u.commerce_visible or u.is_disabled or not u.logo:
        abort(404)
    a_l_honneur = any(c["id"] == u.id for c in classement_mois.commerces_a_l_honneur(*classement_mois.mois_courant()))
    if not a_l_honneur:
        precedent = classement_mois.mois_precedent(*classement_mois.mois_courant())
        a_l_honneur = any(c["id"] == u.id for c in classement_mois.commerces_a_l_honneur(*precedent)) or (
            ResultatClassement.query.filter_by(user_id=u.id, categorie="commerce").first() is not None)
    nom_fichier = os.path.basename(u.logo)
    dossier = current_app.config["UPLOAD_FOLDER"]
    if not a_l_honneur or not os.path.exists(os.path.join(dossier, nom_fichier)):
        abort(404)
    return send_from_directory(dossier, nom_fichier, max_age=300)


@app.route("/classement/participation", methods=["POST"])
@login_required
@limiter.limit("20 per hour", methods=["POST"])
def participation_classement():
    """Entrer dans le classement des partageurs sous un nom choisi, changer ce
    nom, ou se retirer."""
    if not current_user.a_le_profil("partageur"):
        abort(403)
    destination = url_for("dashboard_partageur") + "#classement-du-mois"

    if request.form.get("participer") != "1":
        current_user.classement_visible = False
        db.session.commit()
        flash("Vous n'apparaissez plus dans le classement. Vous pouvez revenir quand vous voulez.", "info")
        return redirect(destination)

    nom, erreur = classement_mois.verifier_nom_public(request.form.get("nom_classement"), current_user)
    if erreur:
        flash(erreur, "warning")
        return redirect(destination)
    deja_present = current_user.classement_visible
    current_user.nom_classement = nom
    current_user.nom_classement_cle = classement_mois.cle_nom(nom)
    current_user.classement_visible = True
    if not deja_present:
        current_user.classement_visible_le = datetime.utcnow()
    try:
        db.session.commit()
    except IntegrityError:
        # Deux personnes ont choisi le même nom au même instant.
        db.session.rollback()
        flash("Ce nom vient d'être pris par un autre partageur, choisissez-en un autre.", "warning")
        return redirect(destination)
    classement_mois.vider_cache()
    flash(f"Vous apparaissez dans le classement sous le nom « {nom} », avec votre commune principale, votre rang et vos clics validés.", "success")
    return redirect(destination)


@app.route("/classement/commerce", methods=["POST"])
@login_required
@limiter.limit("20 per hour", methods=["POST"])
def participation_commerce():
    """Un annonceur accepte, ou non, de figurer parmi les commerces à l'honneur."""
    if not current_user.a_le_profil("annonceur"):
        abort(403)
    participer = request.form.get("participer") == "1"
    if participer and not classement_mois.nom_commerce(current_user):
        flash("Indiquez d'abord le nom de votre entreprise : c'est lui qui s'affiche.", "warning")
        return redirect(url_for("dashboard_annonceur"))
    current_user.commerce_visible = participer
    db.session.commit()
    if participer:
        flash("Votre commerce peut maintenant être mis à l'honneur sur la page du classement.", "success")
    else:
        flash("Votre commerce n'apparaît plus sur la page du classement.", "info")
    return redirect(url_for("dashboard_annonceur"))


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("5 per minute", methods=["POST"])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(email=form.email.data).first()
        if user and bcrypt.check_password_hash(user.password_hash, form.password.data):
            # 🆕 Compte désactivé suite à une demande de suppression approuvée
            # par l'admin : bloqué explicitement, avec un message qui explique
            # la situation plutôt qu'un refus générique qui laisserait croire
            # à un mot de passe erroné.
            if user.is_disabled:
                flash(
                    "Ce compte a été désactivé suite à une demande de suppression. "
                    "Si vous pensez qu'il s'agit d'une erreur, contactez l'administration.",
                    "danger"
                )
                logger.warning("Tentative de connexion sur compte désactivé : %s", form.email.data)
                return redirect(url_for("login"))

            if not user.is_confirmed and user.role not in ("admin", "sous_admin"):
                flash("Votre compte doit être confirmé avant connexion", "danger")
                logger.warning("Tentative de connexion sur compte non confirmé : %s", form.email.data)
                return redirect(url_for("login"))

            # 🆕 Un sous-admin désactivé ne peut plus se connecter du tout
            if user.role == "sous_admin" and not user.is_active_admin:
                flash("Votre compte administrateur a été désactivé. Contactez l'administration.", "danger")
                logger.warning("Tentative de connexion sur compte sous-admin désactivé : %s", form.email.data)
                return redirect(url_for("login"))

            login_user(user, remember=form.remember.data)
            flash("Connexion réussie", "success")
            logger.info("Connexion réussie pour l'utilisateur (role: %s)", user.role)

            # 🆕 admin ET sous_admin sont tous deux redirigés vers le panneau d'administration
            if user.role in ("admin", "sous_admin"):
                return redirect(url_for("admin_validate"))
            return redirect(url_for(f"dashboard_{user.role}"))
        flash("Email ou mot de passe invalide", "danger")
        logger.warning("[AUTH] Échec de connexion depuis IP=%s", request.remote_addr)
    return render_template("login.html", form=form)



# ==========================================
# ROUTE : RÉCLAMER UN REMBOURSEMENT
# ==========================================
@app.route("/annonceur/campaign/<int:campaign_id>/reclamer_remboursement", methods=["POST"])
@login_required
def reclamer_remboursement(campaign_id):
    if current_user.role != "annonceur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    camp = verrouiller_campagne(campaign_id)
    if not camp or camp.user_id != current_user.id:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("mes_campagnes"))

    # 🐞 FIX : double vérification serveur — impossible de rembourser une campagne jamais payée,
    # même si can_claim_refund avait été forcé à True par erreur ailleurs, ou l'URL appelée directement.
    if not camp.paid:
        flash("Aucun remboursement n'est possible : cette campagne n'a jamais été payée.", "warning")
        return redirect(url_for("mes_campagnes"))

    # 🆕 Vérification de l'autorisation de remboursement : soit c'est une
    # première demande (l'admin vient d'autoriser), soit c'est un renvoi
    # après le refus d'une demande précédente — dans les deux cas, l'annonceur
    # peut soumettre. Toute autre valeur (None, "requested", "processed") bloque.
    if camp.refund_status not in ("available", "rejected"):
        flash("L'option de remboursement n'est pas (ou plus) disponible pour cette campagne.", "warning")
        return redirect(url_for("mes_campagnes"))

    phone_number = request.form.get("refund_phone", "").strip()
    payment_method = request.form.get("refund_method", "").strip()

    if not phone_number or not payment_method:
        flash("Veuillez renseigner le moyen et le numéro de téléphone pour le remboursement.", "warning")
        return redirect(url_for("mes_campagnes"))

    # Sauvegarde et nettoyage XSS des détails
    clean_phone = bleach.clean(phone_number)
    clean_method = bleach.clean(payment_method)
    payment_info = f"Moyen : {clean_method} | Numéro : {clean_phone}"

    # Le montant crédité à l'activation quitte le portefeuille : il est
    # réservé pour le virement. Il y revient si l'admin refuse la demande.
    # (Campagnes activées avant ce parcours : rien n'avait été crédité, donc
    # rien n'est retiré.)
    annonceur = verrouiller_compte(current_user.id)
    montant = round(camp.total_cost or 0.0, 2)
    mvts = mouvements_remboursement(annonceur.id, camp.id)
    if mvts["refund_credit"] > 0:
        a_retirer = round(montant - montant_reserve_pour_demande(annonceur.id, camp.id), 2)
        if a_retirer > 0:
            solde = round(annonceur.wallet_balance or 0.0, 2)
            if solde < a_retirer:
                flash(
                    f"Votre portefeuille ne contient plus que {solde:,.0f} FCFA : le montant de ce remboursement "
                    f"a déjà été utilisé ou retiré.".replace(",", " "),
                    "warning",
                )
                return redirect(url_for("mes_campagnes"))
            annonceur.wallet_balance = round(solde - a_retirer, 2)
            db.session.add(WalletTransaction(
                user_id=annonceur.id,
                amount=-a_retirer,
                balance_after=annonceur.wallet_balance,
                transaction_type="refund_request",
                description=_desc_demande_remboursement(camp.id),
            ))

    refund_req = RefundRequest(
        campaign_id=camp.id,
        user_id=current_user.id,
        reason=f"Demande suite au rejet de la campagne #{camp.id}",
        payment_method_details=payment_info,
        status="pending"
    )
    db.session.add(refund_req)

    # Notification aux administrateurs habilités : sans elle, personne n'est
    # prévenu qu'un virement est à effectuer.
    notifier_admins_avec_permission(
        "gerer_remboursements",
        "Remboursement à traiter",
        f"L'annonceur de la campagne #{camp.id} a transmis ses coordonnées de remboursement.",
        category="warning",
        link=url_for("admin_validate"),
    )

    # --- MISE À JOUR DU PARCOURS REMBOURSEMENT (dédié, distinct de camp.status) ---
    camp.refund_status = "requested"        # 🆕 remplace l'ancien camp.status = "remboursement_demande"
    camp.payment_status = "refund_requested"
    camp.can_claim_refund = False           # Désactive le bouton pour éviter les demandes multiples
    camp.refund_rejection_reason = None     # 🆕 nettoie un éventuel ancien motif de refus affiché

    db.session.commit()

    logger.info(
        "[REMBOURSEMENT] Demande enregistrée pour la campagne #%d (User %d)", 
        camp.id, current_user.id
    )

    flash("Votre demande de remboursement a bien été transmise. Le virement sera effectué sous 48 heures au maximum. ⏳", "success")
    return redirect(url_for("mes_campagnes"))



@app.route("/register/<role>", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def register(role):
    if role not in ["annonceur", "partageur"]:
        flash("Rôle invalide", "danger")
        return redirect(url_for("index"))

    # =========================================================================
    # 🔗 === PARRAINAGE : CAPTURE DU PARRAIN DEPUIS L'URL ===
    # Ex: /register/annonceur?ref=pseudo_du_parrain ou /register/annonceur?ref=ID
    # =========================================================================
    ref_param = request.args.get("ref")
    if ref_param:
        referrer = trouver_parrain(ref_param)

        if referrer:
            session["referrer_id"] = referrer.id
            logger.info("Parrain détecté et stocké en session : %s (ID: %s)", referrer.pseudo, referrer.id)

    form = RegisterForm()

    if form.validate_on_submit():
        existing_user = User.query.filter_by(email=form.email.data).first()

        whatsapp_number = form.whatsapp_number.data
        if whatsapp_number:
            whatsapp_number = "+22901" + whatsapp_number.strip()

        email_ou_whatsapp_pris = False

        if existing_user:
            email_ou_whatsapp_pris = True

        if whatsapp_number and not email_ou_whatsapp_pris:
            if not numero_whatsapp_valide(whatsapp_number):
                flash(MESSAGE_NUMERO_INVALIDE, "danger")
                return render_template("register.html", form=form, role=role, departements_communes=DEPARTEMENTS_COMMUNES)
            if User.query.filter_by(whatsapp_number=whatsapp_number).first():
                email_ou_whatsapp_pris = True

        if email_ou_whatsapp_pris:
            flash("Un compte avec ces informations existe déjà. Vérifiez vos données ou connectez-vous.", "danger")
            return render_template("register.html", form=form, role=role, departements_communes=DEPARTEMENTS_COMMUNES)

        hashed_pw = bcrypt.generate_password_hash(form.password.data).decode("utf-8")

        # =====================================================================
        # 🆕 Un annonceur est toujours confirmé d'office. Un partageur est
        # confirmé d'office UNIQUEMENT si l'exigence de validation admin a été
        # désactivée par le super-admin (SystemConfig.exiger_validation_partageur).
        # =====================================================================
        config = SystemConfig.get_config()
        validation_partageur_desactivee = role == "partageur" and not config.exiger_validation_partageur
        is_confirmed = (role == "annonceur") or validation_partageur_desactivee

        pseudo_base = form.email.data.split("@")[0]
        pseudo = f"{pseudo_base}{random.randint(100, 999)}"

        logo_filename = None
        if role == "annonceur" and "logo_file" in request.files:
            logo_file = request.files["logo_file"]
            if logo_file and logo_file.filename:
                ok, err = valider_image(logo_file)
                if not ok:
                    flash(f"Logo invalide : {err}", "danger")
                    return render_template("register.html", form=form, role=role, departements_communes=DEPARTEMENTS_COMMUNES)
                logo_filename = generer_nom_unique(logo_file.filename)
                logo_file.save(os.path.join(current_app.config["UPLOAD_FOLDER"], logo_filename))

        referrer_id_to_save = session.get("referrer_id")

        new_user = User(
            email=form.email.data,
            password_hash=hashed_pw,
            role=role,
            company_name=form.company_name.data if role == "annonceur" else None,
            province=form.province.data or "Non spécifiée",
            commune=form.commune.data if role == "partageur" else None,
            whatsapp_number=whatsapp_number,
            pseudo=pseudo,
            is_confirmed=is_confirmed,
            logo=logo_filename,
            referrer_id=referrer_id_to_save,
            has_launched_first_campaign=False
        )
        if role == "partageur":
            for province, commune in ((form.province_2.data, form.commune_2.data),
                                      (form.province_3.data, form.commune_3.data)):
                if province and commune:
                    new_user.zones_supplementaires.append(ZonePartageur(province=province, commune=commune))

        try:
            db.session.add(new_user)
            db.session.commit()

            if logo_filename:
                enregistrer_upload(logo_filename, new_user.id, kind="logo")
                db.session.commit()

            # 🆕 Parrainage partageur → partageur : crédit fixe immédiat du
            # parrain, uniquement si le PARRAIN est lui aussi un partageur
            # (le parrainage annonceur, en %, reste géré ailleurs par
            # validate_campaign()). S'applique que le filleul soit
            # auto-confirmé ou en attente de validation admin.
            if role == "partageur" and referrer_id_to_save:
                parrain = db.session.get(User, referrer_id_to_save)
                if parrain and parrain.a_le_profil("partageur"):
                    crediter_parrainage_partageur(parrain, new_user, ip_client())
                    db.session.commit()

            session.pop("referrer_id", None)

            logger.info("Nouvel utilisateur inscrit (role: %s, parrainé_par: %s).", role, referrer_id_to_save)

            if role == "partageur":
                if validation_partageur_desactivee:
                    # =============================================================
                    # 🆕 Validation admin désactivée : connexion automatique,
                    # même traitement que l'annonceur ci-dessous.
                    # =============================================================
                    login_user(new_user)
                    envoyer_notification(
                        new_user,
                        "Bienvenue sur Pubwek",
                        (
                            "Votre compte partageur est actif. Voici comment ça marche :\n\n"
                            "• Vous n'avez jamais rien à payer. C'est l'annonceur qui paie sa campagne.\n"
                            "• Vous publiez le statut WhatsApp fourni par Pubwek sur votre propre compte : "
                            "ce sont vos contacts qui le voient et cliquent, vous n'avez pas besoin d'audience particulière.\n"
                            f"• Chaque clic vous rapporte de l'argent : {config.reward_per_click_video:.0f} FCFA par clic pour une vidéo, "
                            f"{config.reward_per_click_photo:.0f} FCFA par photo chargée par l'annonceur (donc {config.reward_per_click_photo * 25:.0f} FCFA "
                            f"par clic si l'annonceur a mis 25 photos, par exemple), "
                            f"et {config.reward_per_click_text:.0f} FCFA par clic pour un texte seul.\n"
                            f"• Vos gains s'accumulent dans votre portefeuille Pubwek, retirable dès {config.minimum_withdrawal_amount:.0f} FCFA "
                            "(Mobile Money, Moov Money, Celtiis Cash ou Wave)."
                        ),
                        category="info",
                        link=url_for("dashboard_partageur"),
                    )
                    db.session.commit()

                    flash(f"Bienvenue {pseudo} ! Votre compte partageur est actif.", "success")
                    return redirect(url_for("dashboard_partageur"))
                else:
                    # =============================================================
                    # 🆕 Notification de bienvenue explicative — répond à l'avance
                    # aux questions les plus fréquentes des partageurs, pour réduire
                    # les allers-retours manuels une fois le compte confirmé.
                    # =============================================================
                    envoyer_notification(
                        new_user,
                        "Bienvenue sur Pubwek",
                        (
                            "Votre inscription est enregistrée et en attente de validation par l'administration. "
                            "Une fois votre compte confirmé, voici comment ça marche :\n\n"
                            "• Vous n'avez jamais rien à payer. C'est l'annonceur qui paie sa campagne.\n"
                            "• Vous publiez le statut WhatsApp fourni par Pubwek sur votre propre compte : "
                            "ce sont vos contacts qui le voient et cliquent, vous n'avez pas besoin d'audience particulière.\n"
                            f"• Chaque clic vous rapporte de l'argent : {config.reward_per_click_video:.0f} FCFA par clic pour une vidéo, "
                            f"{config.reward_per_click_photo:.0f} FCFA par photo chargée par l'annonceur (donc {config.reward_per_click_photo * 25:.0f} FCFA "
                            f"par clic si l'annonceur a mis 25 photos, par exemple), "
                            f"et {config.reward_per_click_text:.0f} FCFA par clic pour un texte seul.\n"
                            f"• Vos gains s'accumulent dans votre portefeuille Pubwek, retirable dès {config.minimum_withdrawal_amount:.0f} FCFA "
                            "(Mobile Money, Moov Money, Celtiis Cash ou Wave)."
                        ),
                        category="info",
                        link=url_for("login"),
                    )
                    db.session.commit()

                    flash(f"Merci {pseudo}. Votre demande est enregistrée et en attente de validation.", "info")
                    return redirect(url_for("index"))
            else:
                # =============================================================
                # 🆕 Connexion automatique de l'annonceur juste après son
                # inscription.
                # =============================================================
                login_user(new_user)

                envoyer_notification(
                    new_user,
                    "Bienvenue sur Pubwek",
                    (
                        "Votre compte annonceur est créé et actif. Voici comment lancer votre première campagne :\n\n"
                        "• Choisissez votre format : vidéo (30 secondes max), plusieurs photos, ou texte seul.\n"
                        "• Définissez votre zone de diffusion (département ou commune précise) et votre objectif de clics.\n"
                        f"• Le coût par clic dépend du format choisi : {config.cost_per_click_video:.0f} FCFA pour une vidéo, "
                        f"{config.cost_per_click_photo:.0f} FCFA par photo chargée (multiplié par le nombre de photos), "
                        f"et {config.cost_per_click_text:.0f} FCFA pour un texte seul, avec une commission de {config.commission_rate:.0f}% en plus.\n"
                        "• Une fois votre campagne créée, procédez au paiement : elle sera ensuite transmise à "
                        "l'administration pour validation avant d'être diffusée par nos partageurs.\n"
                        "• Vous pouvez suivre vos statistiques de clics et de partageurs à tout moment depuis "
                        "\"Mes campagnes\"."
                    ),
                    category="info",
                    link=url_for("dashboard_annonceur"),
                )
                db.session.commit()

                flash(f"Bienvenue {pseudo} ! Votre compte annonceur a été créé avec succès.", "success")
                return redirect(url_for("dashboard_annonceur"))
        except Exception as e:
            db.session.rollback()
            flash("Une erreur est survenue lors de l'enregistrement.", "danger")
            logger.error("Erreur DB inscription : %s", e)

    return render_template("register.html", form=form, role=role, departements_communes=DEPARTEMENTS_COMMUNES)


def crediter_parrainage_partageur(parrain, filleul, ip_filleul):
    """Crédite le parrain d'un montant FIXE (SystemConfig.referral_reward_partageur_fixe)
    quand son filleul, lui aussi partageur, vient de s'inscrire.

    Anti-abus : si l'IP du filleul correspond à la dernière IP connue du
    parrain (même appareil/réseau), on soupçonne un auto-parrainage via un
    second compte — le lien de parrainage reste enregistré (referrer_id),
    mais AUCUN crédit n'est versé, et l'incident est journalisé pour audit.

    ⚠️ Pas encore appelée nulle part dans le code (étape 3/5 du déploiement
    du parrainage partageur→partageur) — voir register() pour le branchement.
    """
    if parrain.last_seen_ip and ip_filleul and parrain.last_seen_ip == ip_filleul:
        logger.warning(
            "[ANTI-FRAUDE] Parrainage partageur suspect : filleul id=%d et parrain id=%d "
            "partagent la même IP (%s). Crédit bloqué.",
            filleul.id, parrain.id, ip_filleul
        )
        return False

    config = SystemConfig.get_config()
    montant = config.referral_reward_partageur_fixe or 0.0
    if montant <= 0:
        return False

    parrain = verrouiller_compte(parrain.id) or parrain
    parrain.wallet_balance = (parrain.wallet_balance or 0.0) + montant
    db.session.add(WalletTransaction(
        user_id=parrain.id,
        amount=montant,
        balance_after=parrain.wallet_balance,
        transaction_type="referral_reward",
        description=(
            f"Parrainage partageur : inscription de {filleul.nom_pour_les_autres()}"
        )
    ))
    envoyer_notification(
        parrain,
        "Gain de parrainage crédité 🎁",
        (
            f"Vous avez gagné {montant:.0f} FCFA suite à l'inscription de votre filleul "
            f"{filleul.nom_pour_les_autres()} sur Pubwek ! Ce montant a été ajouté à "
            f"votre portefeuille."
        ),
        category="success",
        link=url_for("mes_retraits"),
        push_async=True,
    )
    logger.info(
        "[PARRAINAGE PARTAGEUR] %s gagne %.2f FCFA grâce à l'inscription de %s.",
        parrain.pseudo or parrain.email, montant, filleul.pseudo or filleul.email
    )
    return True



@app.route("/dashboard/annonceur")
@login_required
def dashboard_annonceur():
    if current_user.role != "annonceur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))
        
    # Configuration globale (tarifs, commissions, garde-fous anti-fraude)
    config = SystemConfig.get_config()

    # L'annonceur voit uniquement ses campagnes
    campaigns = Campaign.query.filter_by(user_id=current_user.id).order_by(Campaign.created_at.desc()).all()

    # 🆕 Portefeuille : une demande de retrait est-elle déjà en cours de
    # traitement ? Sert à désactiver le bouton de demande côté template,
    # même logique que dashboard_partageur.
    demande_retrait_en_cours = WithdrawalRequest.query.filter_by(
        user_id=current_user.id, status="pending"
    ).first() is not None

    # =========================================================================
    # 🆕 NOTIFICATIONS DE L'ANNONCEUR — même principe que dashboard_partageur.
    # =========================================================================
    notifications = (
        Notification.query
        .filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(20)
        .all()
    )
    notifications_non_lues = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()

    # Un incident de calcul du classement ne doit pas bloquer le tableau de bord.
    distinction = None
    if current_user.commerce_visible:
        try:
            distinction = next((c["titre"] for c in classement_mois.commerces_a_l_honneur(*classement_mois.mois_courant())
                                if c["id"] == current_user.id), None)
        except Exception as e:
            db.session.rollback()
            logger.error("Commerces à l'honneur indisponibles : %s", e)

    return render_template(
        "dashboard_annonceur.html",
        distinction=distinction,
        campaigns=campaigns,
        config=config,
        departements_communes=DEPARTEMENTS_COMMUNES,
        demande_retrait_en_cours=demande_retrait_en_cours,  # 🆕
        notifications=notifications,
        notifications_non_lues=notifications_non_lues,
    )


@app.route("/dashboard/partageur")
@login_required
def dashboard_partageur():
    if current_user.role != "partageur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))
        
    # =========================================================================
    # 📈 CALCULATEUR DE PARRAINAGE EXCLUSIF POUR LE PARTAGEUR
    # =========================================================================
    from models import SystemConfig, User, Campaign, Notification, WalletTransaction
    config = SystemConfig.get_config()
    
    # Récupération des filleuls (les annonceurs ET partageurs parrainés par ce partageur)
    filleuls = User.query.filter_by(referrer_id=current_user.id).all()
    total_filleuls = len(filleuls)

    # 🆕 Gains de parrainage déjà crédités (vraie donnée du portefeuille, plus de calcul dupliqué)
    # Couvre à la fois le parrainage annonceur (%) et le parrainage partageur (montant fixe),
    # puisque les deux utilisent le même transaction_type="referral_reward".
    gains_valides = (
        db.session.query(func.coalesce(func.sum(WalletTransaction.amount), 0.0))
        .filter(
            WalletTransaction.user_id == current_user.id,
            WalletTransaction.transaction_type == "referral_reward"
        )
        .scalar()
    )

    # Gains encore EN ATTENTE : filleuls ANNONCEURS dont la première campagne
    # n'est pas encore payée+validée. Ne concerne pas les filleuls partageurs :
    # leur crédit (montant fixe) est immédiat à l'inscription, jamais "en attente".
    gains_en_attente = 0.0
    for filleul in filleuls:
        if filleul.role != "annonceur":
            continue  # 🆕 Le parrainage partageur est crédité immédiatement, rien à calculer ici
        if filleul.has_launched_first_campaign:
            continue  # Déjà validée (et donc déjà créditée ci-dessus) — on ne recompte pas

        premiere_campagne = Campaign.query.filter_by(user_id=filleul.id).order_by(Campaign.created_at.asc()).first()
        if premiere_campagne and not (premiere_campagne.paid and premiere_campagne.validated):
            taux_commission = config.commission_rate / 100.0
            cout_base = premiere_campagne.total_cost / (1 + taux_commission)
            gain_parrain = round(cout_base * (config.referral_reward_rate / 100.0), 2)
            gains_en_attente += gain_parrain

    # =========================================================================
    # 🆕 CLICS VALIDES EN ATTENTE DE VALIDATION ADMIN (preuve de fin de journée
    # pas encore validée) — distinct des gains_en_attente ci-dessus, qui eux
    # concernent le parrainage. Ce montant n'est pas encore dans le portefeuille
    # retirable (wallet_balance) : il le rejoindra une fois la preuve validée.
    # =========================================================================
    clics_en_attente_validation = montant_en_attente_validation(current_user)

    # 🆕 Lien d'affiliation unique du partageur : pointe désormais vers
    # l'accueil (et non plus directement /register/annonceur), capté dès
    # l'arrivée sur le site — fonctionne donc pour parrainer indifféremment
    # un annonceur OU un partageur. Les anciens liens déjà partagés
    # (vers /register/annonceur?ref=...) continuent de fonctionner
    # normalement, register() captant aussi le ref de son côté.
    affiliate_link = url_for("index", ref=current_user.code_public or current_user.id, _external=True)

    # =========================================================================
    # 🆕 NOTIFICATIONS DU PARTAGEUR
    # =========================================================================
    notifications = (
        Notification.query
        .filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(20)
        .all()
    )
    notifications_non_lues = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()

    # =========================================================================
    # 🆕 CAMPAGNES DISPONIBLES : validées, partagées, actives, ciblant la zone du partageur
    # =========================================================================
    campagnes_query = Campaign.query.filter_by(validated=True, shared_to_partageurs=True, is_active=True)

    # Recuperation en une fois de tous les CampaignShare de ce partageur
    # (evite une requete par campagne)
    mes_shares = {
        s.campaign_id: s
        for s in CampaignShare.query.filter_by(sharer_id=current_user.id).all()
    }

    # =========================================================================
    # 🆕 [CLICS PERSO] Clics valides PERSONNELS du partageur, par partage
    # (une seule requête pour toutes les campagnes).
    #   - nb_valides  : clics payables (is_paid=True) de CE partageur
    #   - nb_credites : parmi eux, ceux déjà crédités au portefeuille
    #                   (rewarded_at renseigné = preuve du jour validée).
    # func.count(colonne) ne compte que les valeurs non NULL.
    # =========================================================================
    ids_shares = [s.id for s in mes_shares.values()]
    clics_par_share = {}
    if ids_shares:
        lignes_clics = (
            db.session.query(
                CampaignClick.campaign_share_id,
                func.count(CampaignClick.id),
                func.count(CampaignClick.rewarded_at),
            )
            .filter(
                CampaignClick.campaign_share_id.in_(ids_shares),
                CampaignClick.is_paid.is_(True),
            )
            .group_by(CampaignClick.campaign_share_id)
            .all()
        )
        for share_id, nb_valides, nb_credites in lignes_clics:
            clics_par_share[share_id] = (nb_valides, nb_credites)

    # Notes des annonceurs : exclusions et délai d'accès aux nouvelles campagnes
    visibilite = contexte_visibilite(current_user)

    campagnes_disponibles = []
    for camp in campagnes_query.order_by(Campaign.shared_at.desc()).all():
        # Ciblage geographique : meme regle qu'a la confirmation de partage et
        # qu'au controle d'acces aux medias (campagne_cible_utilisateur).
        deja_partagee = camp.id in mes_shares
        if not deja_partagee and campagne_indisponible_pour(camp, current_user, visibilite):
            continue

        # 🆕 [CLICS PERSO] Compteurs personnels de ce partageur sur cette campagne
        mon_share = mes_shares.get(camp.id)
        mes_valides, mes_credites = (
            clics_par_share.get(mon_share.id, (0, 0)) if mon_share else (0, 0)
        )

        # =====================================================================
        # 🆕 [JAUGE EXACTE] Les compteurs journaliers (views_today,
        # daily_quota_paused) ne sont remis à zéro que lorsqu'un clic arrive
        # (voir enregistrer_clic). Tant qu'aucun clic n'a eu lieu depuis
        # minuit, ils contiennent donc encore les valeurs de la veille : on
        # les ignore ici (lecture seule, aucune écriture pendant un GET).
        # =====================================================================
        jour_reel = camp.jour_diffusion_campagne()
        compteurs_a_jour = camp.compteurs_du_jour_a_jour()
        vues_aujourdhui = (camp.views_today or 0) if compteurs_a_jour else 0
        quota_atteint = bool(deja_partagee and compteurs_a_jour and camp.daily_quota_paused)

        # Le dernier statut publié est-il encore visible ? Un statut WhatsApp
        # disparaît 24 heures après sa publication (voir CampaignShare).
        statut_en_ligne = bool(mon_share and mon_share.statut_en_ligne())

        campagnes_disponibles.append({
            "campaign": camp,
            "deja_partagee": deja_partagee,
            # Statut du quota journalier, utile seulement si deja partagee
            "quota_atteint_aujourdhui": quota_atteint,
            "jour_actuel": jour_reel,
            "duree_totale": camp.duration_days,
            "vues_aujourdhui": vues_aujourdhui,
            "quota_du_jour": camp.quota_effectif_du_jour(),  # 🆕 vrai quota (plus views_per_day)
            "recompense_par_clic": recompense_pour(camp, config),  # 🆕 gain affiché au partageur
            # 🆕 [CLICS PERSO] Contribution personnelle du partageur (≠ jauge globale)
            "mes_clics_valides": mes_valides,
            "mes_clics_credites": mes_credites,
            "mes_clics_en_attente": mes_valides - mes_credites,
            "statut_en_ligne": statut_en_ligne,
            "exclu": bool(mon_share and mon_share.exclu),
            "statut_expire_le": mon_share.statut_expire_le() if mon_share else None,
        })

    # Position dans le classement du mois. Un incident de calcul ne doit
    # jamais empêcher le tableau de bord de s'afficher.
    try:
        annee_c, mois_c = classement_mois.mois_courant()
        position_classement = classement_mois.position_partageur(current_user, annee_c, mois_c)
        position_classement["de_mois"] = classement_mois.de_mois(annee_c, mois_c)
        position_classement["au"] = classement_mois.maintenant_benin().strftime("%d/%m/%Y")
        position_classement["participe"] = bool(current_user.classement_visible)
    except Exception as e:
        db.session.rollback()
        logger.error("Classement indisponible sur le tableau de bord : %s", e)
        position_classement = None

    return render_template(
        "dashboard_partageur.html",
        total_filleuls=total_filleuls,
        gains_valides=round(gains_valides, 2),
        gains_en_attente=round(gains_en_attente, 2),
        clics_en_attente_validation=round(clics_en_attente_validation, 2),
        solde_portefeuille=current_user.wallet_balance or 0.0,
        affiliate_link=affiliate_link,
        recompense_parrainage_partageur=config.referral_reward_partageur_fixe,  # 🆕
        taux_parrainage_annonceur=config.referral_reward_rate,  # 🆕
        notifications=notifications,
        notifications_non_lues=notifications_non_lues,
        campagnes_disponibles=campagnes_disponibles,
        zones_supplementaires=current_user.zones_supplementaires,
        zones_max=ZonePartageur.ZONES_MAX,
        departements_communes=DEPARTEMENTS_COMMUNES,
        classement=position_classement,
    )


# ==========================================
# DEUX PROFILS SUR UN MÊME COMPTE (annonceur et partageur)
#
# User.role est le profil actif ; basculer ne fait que le changer. Les pages
# propres à un profil restent protégées par leur test habituel sur
# current_user.role : bascule_automatique_de_profil() passe au bon profil
# avant, quand le compte possède les deux (lien de notification, favori...).
# ==========================================
PAGES_ANNONCEUR = {
    "dashboard_annonceur", "nouvelle_campagne", "mes_campagnes", "campagne_partageurs",
    "noter_partageur", "signaler_partageur", "campagne_en_attente", "payer_campagne",
    "confirmer_paiement_wallet", "resoumettre_campagne", "mes_transactions",
    "mes_transactions_pdf", "reclamer_remboursement",
    "update_name_ajax", "delete_logo_ajax", "delete_cover_ajax", "update_logo_ajax",
    "update_cover_ajax", "update_bio_ajax", "update_slogan_ajax",
    "update_cover_position_ajax", "update_logo_position_ajax", "participation_commerce",
}
PAGES_PARTAGEUR = {
    "dashboard_partageur", "ajouter_zone_partageur", "retirer_zone_partageur",
    "partager_campagne_partageur", "confirmer_republication", "instructions_partage",
    "envoyer_preuve_partage", "participation_classement",
}


def filtre_profil(profil):
    """Condition SQL : le compte possède ce profil (actif ou non en ce
    moment). Un profil partageur encore en attente de validation ne compte pas."""
    condition = db.or_(User.role == profil, User.profils.like(f"%{profil}%"))
    if profil == "partageur":
        condition = db.and_(condition, User.profil_partageur_en_attente.is_(False))
    return condition


@app.before_request
def bascule_automatique_de_profil():
    if not current_user.is_authenticated or not current_user.peut_basculer():
        return
    cible = None
    if request.endpoint in PAGES_ANNONCEUR and current_user.role == "partageur":
        cible = "annonceur"
    elif request.endpoint in PAGES_PARTAGEUR and current_user.role == "annonceur":
        cible = "partageur"
    if cible:
        current_user.role = cible
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()


@app.route("/profil/basculer", methods=["POST"])
@login_required
def basculer_profil():
    cible = current_user.autre_profil()
    if not cible or not current_user.a_le_profil(cible):
        flash("Ce profil n'est pas encore disponible sur votre compte.", "warning")
        return redirect(url_for("index"))
    current_user.role = cible
    db.session.commit()
    return redirect(url_for(f"dashboard_{cible}"))


@app.route("/profil/ajouter", methods=["GET", "POST"])
@login_required
@limiter.limit("20 per hour", methods=["POST"])
def ajouter_profil():
    cible = current_user.autre_profil()
    if not cible:
        abort(403)
    if current_user.a_le_profil(cible, y_compris_en_attente=True):
        if current_user.a_le_profil(cible):
            flash("Votre compte a déjà ce profil.", "info")
        else:
            flash("Votre profil partageur attend la validation de l'équipe Pubwek.", "info")
        return redirect(url_for(f"dashboard_{current_user.role}"))

    config = SystemConfig.get_config()
    erreurs = {}
    valeurs = request.form

    if request.method == "POST":
        if cible == "annonceur":
            entreprise = bleach.clean((valeurs.get("company_name") or "").strip())[:150]
            if not entreprise:
                erreurs["company_name"] = "Indiquez le nom de votre entreprise ou de votre activité."
        else:
            province = (valeurs.get("province") or "").strip()
            commune = (valeurs.get("commune") or "").strip()
            if not province or not commune or not commune_appartient_a(commune, province):
                erreurs["commune"] = "Choisissez votre province puis une commune de cette province."
            numero = None
            if not current_user.whatsapp_number:
                chiffres = re.sub(r"\D", "", valeurs.get("whatsapp_number") or "")
                numero = "+22901" + chiffres
                if len(chiffres) != 8 or not numero_whatsapp_valide(numero):
                    erreurs["whatsapp_number"] = MESSAGE_NUMERO_INVALIDE
                elif User.query.filter(User.whatsapp_number == numero, User.id != current_user.id).first():
                    erreurs["whatsapp_number"] = "Ce numéro est déjà utilisé par un autre compte."

        if not erreurs:
            current_user.profils = "annonceur,partageur"
            if cible == "annonceur":
                current_user.company_name = entreprise
                current_user.role = "annonceur"
                db.session.commit()
                flash("Votre profil annonceur est prêt. Vous passez de l'un à l'autre depuis l'en-tête.", "success")
                return redirect(url_for("dashboard_annonceur"))

            current_user.province = province
            current_user.commune = commune
            if numero:
                current_user.whatsapp_number = numero
            if config.exiger_validation_partageur:
                current_user.profil_partageur_en_attente = True
                db.session.commit()
                notifier_admins_avec_permission(
                    "valider_utilisateurs",
                    "Profil partageur à valider",
                    f"{current_user.company_name or current_user.email}, déjà annonceur, demande à devenir partageur.",
                    category="info",
                    link=url_for("admin_validate"),
                )
                db.session.commit()
                flash("Demande envoyée. L'équipe Pubwek va vérifier votre profil partageur, "
                      "comme pour toute inscription. Vous serez prévenu dès qu'il est validé.", "success")
                return redirect(url_for("dashboard_annonceur"))
            current_user.role = "partageur"
            db.session.commit()
            flash("Votre profil partageur est prêt. Vous passez de l'un à l'autre depuis l'en-tête.", "success")
            return redirect(url_for("dashboard_partageur"))

    return render_template(
        "ajouter_profil.html",
        cible=cible,
        erreurs=erreurs,
        valeurs=valeurs,
        departements_communes=DEPARTEMENTS_COMMUNES,
        validation_requise=config.exiger_validation_partageur,
    )


# ==========================================
# ROUTES : ZONES SUPPLÉMENTAIRES DU PARTAGEUR (trois zones au plus)
# ==========================================
@app.route("/partageur/zones/ajouter", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def ajouter_zone_partageur():
    if current_user.role != "partageur":
        abort(403)
    province = (request.form.get("province") or "").strip()
    commune = (request.form.get("commune") or "").strip()

    if not province or not commune or not commune_appartient_a(commune, province):
        flash("Choisissez une province puis une commune de cette province.", "warning")
    elif len(zones_du_partageur(current_user)) >= ZonePartageur.ZONES_MAX:
        flash(f"Vous avez déjà {ZonePartageur.ZONES_MAX} zones. Retirez-en une pour en ajouter une autre.", "warning")
    elif commune in [c for _, c in zones_du_partageur(current_user)]:
        flash(f"{commune} fait déjà partie de vos zones.", "info")
    else:
        db.session.add(ZonePartageur(user_id=current_user.id, province=province, commune=commune))
        db.session.commit()
        flash(f"Zone ajoutée : {commune}. Vous verrez aussi les campagnes qui la ciblent.", "success")
    return redirect(url_for("dashboard_partageur"))


@app.route("/partageur/zones/<int:zone_id>/retirer", methods=["POST"])
@login_required
def retirer_zone_partageur(zone_id):
    zone = ZonePartageur.query.filter_by(id=zone_id, user_id=current_user.id).first_or_404()
    db.session.delete(zone)
    db.session.commit()
    flash(f"Zone retirée : {zone.commune}.", "success")
    return redirect(url_for("dashboard_partageur"))



# 🛡️ ZONE ADMIN SECURISEE


def verifier_droits_admin(permission_requise=None):
    """
    Vérifie que l'utilisateur a le droit d'accéder à une section admin.
    - Le super-admin (role == "admin") passe toujours, quelle que soit la permission demandée.
    - Un sous-admin (role == "sous_admin") doit avoir explicitement la permission demandée
      ET être actif (is_active_admin), sinon il est bloqué avec un 403.
    - Si permission_requise est None, on vérifie simplement que l'utilisateur est admin OU sous-admin actif
      (utile pour des pages communes, s'il en existe).
    """
    if current_user.role not in ("admin", "sous_admin"):
        logger.warning(
            "Accès admin refusé pour l'utilisateur id=%s (role=%s).",
            current_user.id, current_user.role
        )
        abort(403)

    if current_user.role == "admin":
        return  # Le super-admin a toujours accès à tout

    # À partir d'ici, on sait que role == "sous_admin"
    if not current_user.is_active_admin:
        logger.warning("Accès refusé : sous-admin id=%s désactivé.", current_user.id)
        abort(403)

    if permission_requise and not current_user.has_permission(permission_requise):
        logger.warning(
            "Accès refusé : sous-admin id=%s n'a pas la permission '%s'.",
            current_user.id, permission_requise
        )
        abort(403)



# ==========================================
# 🆕 ROUTE ADMIN : SUIVI COMPLET D'UNE CAMPAGNE VALIDÉE



# ==========================================
# 🆕 ROUTE ADMIN : SUIVI COMPLET D'UNE CAMPAGNE VALIDÉE
# ==========================================
@app.route("/admin/campagne/<int:campaign_id>/suivi")
@login_required
def admin_suivi_campagne(campaign_id):
    verifier_droits_admin("suivre_campagnes")

    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    if not camp.paid or not camp.validated:
        flash("Le suivi détaillé n'est disponible que pour les campagnes payées et validées.", "warning")
        return redirect(url_for("admin_validate"))

    # 1️⃣ Liste des partageurs de cette campagne (pseudo + email + date + id du CampaignShare)
    shares = (
        db.session.query(
            CampaignShare.id,
            CampaignShare.sharer_id,
            CampaignShare.created_at,
            User.pseudo,
            User.code_public,
            User.email
        )
        .join(User, User.id == CampaignShare.sharer_id)
        .filter(CampaignShare.campaign_id == campaign_id)
        .all()
    )

    partageurs = []
    total_clics_valides = 0
    total_clics_frauduleux = 0
    clics_detail = []

    if shares:
        share_ids = [s.id for s in shares]
        shares_par_id = {s.id: s for s in shares}

        # 2️⃣ Comptage des clics par partage, type de lien ET validité —
        # les clics frauduleux ne sont plus mélangés aux clics valides.
        clics_bruts = (
            db.session.query(
                CampaignClick.campaign_share_id,
                CampaignClick.link_type,
                CampaignClick.is_paid,
                func.count(CampaignClick.id)
            )
            .filter(CampaignClick.campaign_share_id.in_(share_ids))
            .group_by(CampaignClick.campaign_share_id, CampaignClick.link_type, CampaignClick.is_paid)
            .all()
        )

        clics_par_share = {}
        for share_id, link_type, is_paid, nb in clics_bruts:
            entry = clics_par_share.setdefault(share_id, {
                "whatsapp_valides": 0, "whatsapp_faux": 0,
                "site_valides": 0, "site_faux": 0,
            })
            suffixe_type = "whatsapp" if link_type == "whatsapp" else "site"
            suffixe_validite = "valides" if is_paid else "faux"
            entry[f"{suffixe_type}_{suffixe_validite}"] = nb

        for s in shares:
            c = clics_par_share.get(s.id, {"whatsapp_valides": 0, "whatsapp_faux": 0, "site_valides": 0, "site_faux": 0})
            total_valides = c["whatsapp_valides"] + c["site_valides"]
            total_faux = c["whatsapp_faux"] + c["site_faux"]
            partageurs.append({
                "pseudo": s.pseudo or "Partageur anonyme",
                "code": s.code_public,
                "email": s.email,
                "clics_whatsapp_valides": c["whatsapp_valides"],
                "clics_site_valides": c["site_valides"],
                "clics_frauduleux": total_faux,
                "total_clics_valides": total_valides,
                "partage_le": heure_locale(s.created_at) if s.created_at else None,
            })

        partageurs.sort(key=lambda p: p["total_clics_valides"], reverse=True)
        total_clics_valides = sum(p["total_clics_valides"] for p in partageurs)
        total_clics_frauduleux = sum(p["clics_frauduleux"] for p in partageurs)

        # 3️⃣ Détail clic par clic (les 300 plus récents) pour audit fin :
        # partageur, heure, type de lien, vrai/faux, motif précis du rejet.
        # Les totaux ci-dessus restent exacts sur l'ensemble des clics, cette
        # liste ne sert qu'à l'inspection détaillée.
        clics_bruts_detail = (
            CampaignClick.query
            .filter(CampaignClick.campaign_share_id.in_(share_ids))
            .order_by(CampaignClick.clicked_at.desc())
            .limit(300)
            .all()
        )
        for c in clics_bruts_detail:
            s = shares_par_id.get(c.campaign_share_id)
            clics_detail.append({
                "pseudo": (s.pseudo or "Partageur anonyme") if s else "Inconnu",
                "code": s.code_public if s else None,
                "heure": heure_locale(c.clicked_at, "%d/%m/%Y %H:%M:%S") if c.clicked_at else "-",
                "link_type": c.link_type,
                "is_paid": c.is_paid,
                "motif": MOTIFS_REJET_LIBELLES.get(c.rejection_reason, c.rejection_reason) if not c.is_paid else None,
                "ip": c.ip,
                "navigateur": c.user_agent,
            })

    return render_template(
        "admin_suivi_campagne.html",
        campaign=camp,
        partageurs=partageurs,
        total_clics_valides=total_clics_valides,
        total_clics_frauduleux=total_clics_frauduleux,
        clics_detail=clics_detail,
    )


# ==========================================
# 🔒 ROUTE PUBLIQUE : VÉRIFICATION D'UN DOCUMENT CERTIFIÉ
# ==========================================
# ==========================================
# 🔒 ROUTE PUBLIQUE : VÉRIFICATION D'UN DOCUMENT CERTIFIÉ
# ==========================================
@app.route("/verifier/<doc_uuid>")
def verifier_document(doc_uuid):
    """Page publique de vérification d'authenticité d'un PDF Pubwek.

    Accessible sans connexion : c'est le principe même du cachet électronique,
    quiconque possède le PDF (donc l'UUID imprimé dessus) doit pouvoir vérifier
    que le document n'a pas été altéré, sans avoir de compte Pubwek.

    On ne réaffiche jamais l'email ou le téléphone complet du titulaire : la
    vérification confirme l'authenticité, elle n'a pas vocation à exposer les
    données personnelles de l'utilisateur à qui que ce soit tombant sur le PDF.
    """
    certification = DocumentCertification.query.filter_by(doc_uuid=doc_uuid).first()

    if not certification:
        return render_template("verifier_document.html", trouve=False), 404

    # Recalcul de la signature à partir des données stockées : si quelqu'un a
    # modifié directement la ligne en base (accès DB compromis), la signature
    # recalculée ne correspondra plus à celle enregistrée.
    signature_attendue = _signer_certification(
        certification.doc_type,
        certification.user_id,
        certification.montant_reference,
        certification.nb_lignes,
        certification.created_at.isoformat(),
    )
    integre = hmac.compare_digest(signature_attendue, certification.signature)

    titulaire = certification.user
    if not titulaire:
        nom_affiche = "Utilisateur introuvable"
    elif titulaire.company_name:
        nom_affiche = html.unescape(titulaire.company_name)
    else:
        # Page publique : le reçu porte le pseudo complet, on n'en montre que
        # de quoi vérifier que c'est bien le même.
        nom_affiche = f"{titulaire.nom_pour_les_autres()} (pseudo {masquer_pseudo(titulaire.pseudo)})"

    libelles_type = {
        "retraits": "Fiche de retraits & mouvements de portefeuille",
        "transactions": "Fiche de transactions & paiements de campagnes",
    }

    return render_template(
        "verifier_document.html",
        trouve=True,
        integre=integre,
        doc_uuid=certification.doc_uuid,
        type_libelle=libelles_type.get(certification.doc_type, certification.doc_type),
        nom_affiche=nom_affiche,
        montant_reference=certification.montant_reference,
        nb_lignes=certification.nb_lignes,
        date_generation=heure_locale(certification.created_at, "%d/%m/%Y à %H:%M"),
    )


@app.route("/admin/settings", methods=["GET", "POST"])
@login_required
def admin_settings():
    verifier_droits_admin("configurer_tarifs")

    from models import SystemConfig
    config = SystemConfig.get_config()

    if request.method == "POST":
        try:
            # Récupération et conversion des nouvelles valeurs du formulaire
            cost_video = float(request.form.get("cost_per_click_video", 3.0))   # Option A: Vidéo
            cost_photo = float(request.form.get("cost_per_click_photo", 1.0))   # Option B: Image
            cost_text = float(request.form.get("cost_per_click_text", 1.0))     # Option C: Texte statut pro

            reward_video = float(request.form.get("reward_per_click_video", 1.0))
            reward_photo = float(request.form.get("reward_per_click_photo", 0.4))
            reward_text = float(request.form.get("reward_per_click_text", 0.3))

            comm_rate = float(request.form.get("commission_rate", 10.0))
            ref_rate = float(request.form.get("referral_reward_rate", 3.0))
            ref_partageur_fixe = float(request.form.get("referral_reward_partageur_fixe", 200.0))  # 🆕
            min_withdrawal = float(request.form.get("minimum_withdrawal_amount", 500.0))
            part_max = int(float(request.form.get("part_max_objectif_par_partageur", 25)))
            plancher = int(float(request.form.get("plancher_clics_par_partageur", 30)))
            delai_retrait = int(float(request.form.get("delai_campagnes_partageur_en_retrait", 24)))

            # Validations de sécurité de base
            valeurs_a_verifier = [cost_video, cost_photo, cost_text, reward_video, reward_photo, reward_text, comm_rate, ref_rate, ref_partageur_fixe, min_withdrawal,
                                  part_max, plancher, delai_retrait]
            if any(v < 0 for v in valeurs_a_verifier):
                flash("Les valeurs ne peuvent pas être négatives", "danger")
                return redirect(url_for("admin_settings"))

            if comm_rate > 100 or ref_rate > 100 or part_max > 100:
                flash("Les pourcentages ne peuvent pas dépasser 100 %.", "danger")
                return redirect(url_for("admin_settings"))

            # 🆕 Sécurité métier : la récompense du partageur ne doit jamais dépasser
            # le prix facturé à l'annonceur pour le même type de contenu (marge négative sinon)
            if reward_video > cost_video or reward_photo > cost_photo or reward_text > cost_text:
                flash("La récompense par clic d'un partageur ne peut pas dépasser le prix facturé à l'annonceur pour le même type de contenu", "danger")
                return redirect(url_for("admin_settings"))

            # Mise à jour de la configuration globale
            config.cost_per_click_video = cost_video
            config.cost_per_click_photo = cost_photo
            config.cost_per_click_text = cost_text
            config.reward_per_click_video = reward_video
            config.reward_per_click_photo = reward_photo
            config.reward_per_click_text = reward_text
            config.commission_rate = comm_rate
            config.referral_reward_rate = ref_rate
            config.referral_reward_partageur_fixe = ref_partageur_fixe  # 🆕
            config.minimum_withdrawal_amount = min_withdrawal
            config.part_max_objectif_par_partageur = part_max
            config.plancher_clics_par_partageur = plancher
            config.delai_campagnes_partageur_en_retrait = delai_retrait

            db.session.commit()
            flash("Configurations mises à jour avec succès !", "success")
            return redirect(url_for("admin_settings"))

        except ValueError:
            flash("Veuillez entrer des nombres valides.", "danger")
        except Exception as e:
            db.session.rollback()
            logger.error("Erreur lors de la mise à jour des paramètres admin : %s", e)
            flash("Une erreur système est survenue.", "danger")

    return render_template("admin_settings.html", config=config)

# ==========================================
# 🆕 ROUTE : BASCULE DE L'EXIGENCE DE PREUVE DE PARTAGE
# Réservée au VRAI super-admin uniquement (jamais un sous-admin, quelles que
# soient ses permissions) — voir verifier_super_admin_strict().
# ==========================================
@app.route("/admin/toggle-preuve-partage", methods=["POST"])
@login_required
def toggle_preuve_partage():
    verifier_super_admin_strict()

    config = SystemConfig.get_config()
    etait_active = config.exiger_preuve_partage
    config.exiger_preuve_partage = not etait_active
    db.session.commit()

    if etait_active and not config.exiger_preuve_partage:
        # ON -> OFF : on débloque immédiatement tout ce qui était en attente
        nb, montant = crediter_tous_les_clics_en_attente()
        db.session.commit()
        logger.warning(
            "[ACTION SUPER-ADMIN] Exigence de preuve de partage DÉSACTIVÉE par admin id=%d — "
            "%d clic(s) en attente crédités pour %.2f FCFA.",
            current_user.id, nb, montant
        )
        flash(
            f"Exigence de preuve désactivée. {nb} clic(s) en attente ont été crédités "
            f"immédiatement pour un total de {montant:,.0f} FCFA.",
            "success"
        )
    else:
        logger.warning(
            "[ACTION SUPER-ADMIN] Exigence de preuve de partage RÉACTIVÉE par admin id=%d.",
            current_user.id
        )
        flash("Exigence de preuve de partage réactivée. Les nouveaux clics attendront à nouveau une preuve validée.", "success")

    return redirect(url_for("admin_validate"))

# ==========================================
# 🆕 ROUTE : BASCULE DE L'EXIGENCE DE VALIDATION ADMIN (INSCRIPTION PARTAGEUR)
# Réservée au VRAI super-admin uniquement — voir verifier_super_admin_strict().
# Ne s'applique qu'aux NOUVELLES inscriptions à partir du basculement : les
# partageurs déjà en attente restent en attente, aucun rattrapage rétroactif.
# ==========================================
@app.route("/admin/toggle-validation-partageur", methods=["POST"])
@login_required
def toggle_validation_partageur():
    verifier_super_admin_strict()

    config = SystemConfig.get_config()
    config.exiger_validation_partageur = not config.exiger_validation_partageur
    db.session.commit()

    if config.exiger_validation_partageur:
        logger.warning(
            "[ACTION SUPER-ADMIN] Validation admin à l'inscription partageur RÉACTIVÉE par admin id=%d.",
            current_user.id
        )
        flash("Validation admin réactivée. Les nouvelles inscriptions partageur repassent en file d'attente. ✅", "success")
    else:
        logger.warning(
            "[ACTION SUPER-ADMIN] Validation admin à l'inscription partageur DÉSACTIVÉE par admin id=%d.",
            current_user.id
        )
        flash(
            "Validation admin désactivée. Les nouveaux partageurs seront désormais confirmés et connectés "
            "automatiquement à l'inscription. Les demandes déjà en attente restent inchangées. ✅",
            "success"
        )

    return redirect(url_for("admin_validate"))



@app.route("/admin/validate")
@login_required
def admin_validate():
    # 🆕 Accès à la page si l'utilisateur a AU MOINS UNE des deux permissions liées à cette page.
    # Le filtrage fin de ce qu'il voit réellement se fait juste après.
    if current_user.role == "admin":
        peut_voir_utilisateurs = True
        peut_voir_campagnes = True
    elif current_user.role == "sous_admin" and current_user.is_active_admin:
        peut_voir_utilisateurs = current_user.has_permission("valider_utilisateurs")
        peut_voir_campagnes = current_user.has_permission("valider_campagnes")
    else:
        peut_voir_utilisateurs = False
        peut_voir_campagnes = False

    if not peut_voir_utilisateurs and not peut_voir_campagnes:
        logger.warning(
            "Accès refusé à /admin/validate pour l'utilisateur id=%s (role=%s) : aucune permission liée.",
            current_user.id, current_user.role
        )
        abort(403)

    # 🆕 On ne charge et n'envoie au template QUE ce que l'utilisateur a le droit de voir
    users = []
    if peut_voir_utilisateurs:
        # 🆕 Filtre : uniquement les comptes NON confirmés — file d'attente d'action.
        # Les comptes déjà validés se consultent désormais sur /admin/utilisateurs.
        # Inscriptions en attente, et annonceurs qui ont ajouté un profil partageur
        users = User.query.filter(
            db.or_(User.is_confirmed.is_(False), User.profil_partageur_en_attente.is_(True))
        ).order_by(User.created_at.desc()).all()
        for u in users:
            if u.whatsapp_number:
                u.whatsapp_message = urllib.parse.quote(
                    f"Bonjour,\n\nNous vous remercions pour votre inscription sur Pubwek. "
                    f"Votre dossier est en cours de vérification.\n\n"
                    f"Merci de confirmer votre lieu de résidence.\n\nL'équipe Pubwek"
                )
            else:
                u.whatsapp_message = ""

    campaigns_page = None
    compteurs = {}
    onglet_actif = request.args.get("tab", "a_valider")
    if onglet_actif not in ONGLETS_CAMPAGNES:
        onglet_actif = "a_valider"
    page = request.args.get("page", 1, type=int)
    recherche = request.args.get("q", "").strip()

    if peut_voir_campagnes:
        # Compteurs de chaque onglet : uniquement des COUNT indexés, jamais un .all()
        for nom_onglet in ONGLETS_CAMPAGNES:
            compteurs[nom_onglet] = filtre_onglet_campagne(Campaign.query, nom_onglet).count()

        query = filtre_onglet_campagne(Campaign.query, onglet_actif)

        if recherche:
            if recherche.isdigit():
                query = query.filter(Campaign.id == int(recherche))
            else:
                terme = f"%{recherche}%"
                query = query.join(User, User.id == Campaign.user_id).filter(User.email.ilike(terme))

        query = query.order_by(ONGLETS_CAMPAGNES[onglet_actif]["champ_tri"]())
        campaigns_page = query.paginate(page=page, per_page=25, error_out=False)

        for camp in campaigns_page.items:
            camp.annonceur = db.session.get(User, camp.user_id)

    # =========================================================================
    # 🆕 NOTIFICATIONS DE L'ADMIN/SOUS-ADMIN — même principe que dashboard_partageur
    # et dashboard_annonceur.
    # =========================================================================
    notifications = (
        Notification.query
        .filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc())
        .limit(20)
        .all()
    )
    notifications_non_lues = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()

    return render_template(
        "admin_validate.html",
        users=users,
        campaigns_page=campaigns_page,
        onglets_campagnes=ONGLETS_CAMPAGNES,
        onglet_actif=onglet_actif,
        compteurs=compteurs,
        recherche=recherche,
        peut_voir_utilisateurs=peut_voir_utilisateurs,
        peut_voir_campagnes=peut_voir_campagnes,
        config_systeme=SystemConfig.get_config(),
        notifications=notifications,
        notifications_non_lues=notifications_non_lues,
    )


# ==========================================
# 🆕 ROUTE ADMIN : CONSULTATION DES UTILISATEURS VALIDÉS (onglets + pagination)
# ==========================================
ONGLETS_UTILISATEURS = {
    "annonceurs": {"label": "Annonceurs", "role": "annonceur"},
    "partageurs": {"label": "Partageurs", "role": "partageur"},
}


@app.route("/admin/utilisateurs")
@login_required
def admin_utilisateurs():
    # Même logique de permission que /admin/validate : le super-admin voit
    # tout, un sous-admin doit avoir la permission "valider_utilisateurs".
    if current_user.role == "admin":
        pass
    elif current_user.role == "sous_admin" and current_user.is_active_admin:
        if not current_user.has_permission("valider_utilisateurs"):
            abort(403)
    else:
        abort(403)

    onglet_actif = request.args.get("tab", "annonceurs")
    if onglet_actif not in ONGLETS_UTILISATEURS:
        onglet_actif = "annonceurs"
    page = request.args.get("page", 1, type=int)
    recherche = request.args.get("q", "").strip()

    role_cible = ONGLETS_UTILISATEURS[onglet_actif]["role"]

    # Compteurs de chaque onglet — uniquement des COUNT, jamais un .all()
    compteurs = {}
    for nom_onglet, info in ONGLETS_UTILISATEURS.items():
        compteurs[nom_onglet] = User.query.filter(
            filtre_profil(info["role"]), User.is_confirmed.is_(True)
        ).count()

    # Un compte à deux profils apparaît dans les deux onglets.
    query = User.query.filter(filtre_profil(role_cible), User.is_confirmed.is_(True))

    if recherche:
        terme = f"%{recherche}%"
        query = query.filter(
            db.or_(
                User.email.ilike(terme),
                User.pseudo.ilike(terme),
                User.code_public.ilike(terme),
                User.company_name.ilike(terme),
            )
        )

    query = query.order_by(User.created_at.desc())
    users_page = query.paginate(page=page, per_page=25, error_out=False)

    return render_template(
        "admin_utilisateurs.html",
        users_page=users_page,
        onglets_utilisateurs=ONGLETS_UTILISATEURS,
        onglet_actif=onglet_actif,
        compteurs=compteurs,
        recherche=recherche,
    )



# ==========================================
# 🆕 ROUTE : LE PARTAGEUR CONFIRME LE PARTAGE D'UNE CAMPAGNE
# ==========================================
@app.route("/partageur/partager_campagne/<int:campaign_id>", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def partager_campagne_partageur(campaign_id):
    if current_user.role != "partageur":
        flash("Accès réservé aux partageurs.", "danger")
        return redirect(url_for("index"))

    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("dashboard_partageur"))

    if not camp.validated or not camp.shared_to_partageurs or not camp.is_active:
        flash("Cette campagne n'est plus disponible au partage.", "warning")
        return redirect(url_for("dashboard_partageur"))

    # Vérifie si déjà partagée par ce partageur (une seule fois autorisée)
    existing_share = CampaignShare.query.filter_by(campaign_id=camp.id, sharer_id=current_user.id).first()
    if existing_share:
        return redirect(url_for("instructions_partage", campaign_id=camp.id))

    # Zones, exclusions, délai des partageurs mal notés : empêche de forcer
    # l'URL d'une campagne qui n'est pas proposée à ce partageur.
    raison = campagne_indisponible_pour(camp, current_user, contexte_visibilite(current_user))
    if raison:
        flash(raison, "danger")
        return redirect(url_for("dashboard_partageur"))

    new_share = CampaignShare(campaign_id=camp.id, sharer_id=current_user.id)
    try:
        db.session.add(new_share)
        db.session.commit()
        logger.info(
            "[PARTAGE] Campagne #%d partagée par partageur id=%d", camp.id, current_user.id
        )
    except IntegrityError:
        # Sécurité contre un double-clic rapide simultané (contrainte d'unicité en base)
        db.session.rollback()

    return redirect(url_for("instructions_partage", campaign_id=camp.id))


# ==========================================
# 🆕 ROUTE : LE PARTAGEUR CONFIRME AVOIR REPUBLIÉ SON STATUT AUJOURD'HUI
# ==========================================
@app.route("/partageur/confirmer_republication/<int:share_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def confirmer_republication(share_id):
    if current_user.role != "partageur":
        flash("Accès réservé aux partageurs.", "danger")
        return redirect(url_for("index"))

    share = CampaignShare.query.filter_by(id=share_id, sharer_id=current_user.id).first()
    if not share:
        abort(404)

    camp = share.campaign
    if not (camp.is_active and camp.paid and camp.validated):
        flash("Cette campagne n'est plus active.", "warning")
        return redirect(url_for("dashboard_partageur"))

    jour_actuel = camp.jour_diffusion_campagne()

    share.dernier_jour_republication = jour_actuel
    share.derniere_republication_le = datetime.utcnow()
    db.session.commit()

    logger.info(
        "[REPUBLICATION] Partageur id=%d confirme la republication du jour %d — campagne #%d",
        current_user.id, jour_actuel, camp.id
    )

    flash(
        f"Merci, c'est noté. Votre statut restera visible jusqu'à "
        f"{jour_et_heure(share.statut_expire_le())} : nous vous préviendrons à ce moment-là.",
        "success",
    )
    return redirect(url_for("instructions_partage", campaign_id=camp.id))


# ==========================================
# 🆕 ROUTE : PAGE D'INSTRUCTIONS POUR PUBLIER LE STATUT
# ==========================================
def etats_preuves_partage(share, camp):
    """Construit, pour l'affichage, l'état de la preuve de fin de journée
    pour chaque jour de diffusion déjà entamé (du jour 1 au jour courant).

    Un jour reste actionnable (formulaire d'envoi affiché) tant qu'il n'a pas
    de preuve validée ET qu'il est encore dans la fenêtre de rattrapage de
    Campaign.FENETRE_RATTRAPAGE_HEURES. Passé ce délai sans validation, le
    jour est marqué "perdue" : les clics de ce jour ne seront plus jamais
    crédités.

    Retourne une liste de dicts (un par jour), du plus ancien au plus récent :
    {"jour", "preuve", "statut", "reclamable", "deadline", "heures_restantes"}
    """
    jour_actuel = camp.jour_diffusion_campagne()
    preuves = {
        p.day_number: p
        for p in CampaignShareProof.query.filter_by(campaign_share_id=share.id).all()
    }

    maintenant = datetime.utcnow()
    jours = []

    for jour in range(1, jour_actuel + 1):
        preuve = preuves.get(jour)
        reclamable = camp.jour_encore_reclamable(jour, maintenant)
        deadline = camp.date_limite_preuve(jour)
        validee = bool(preuve and preuve.status == "validee")

        if validee:
            statut = "validee"
        elif not reclamable:
            statut = "perdue"
        elif preuve and preuve.status == "en_attente":
            statut = "en_attente"
        elif preuve and preuve.status == "rejetee":
            statut = "rejetee"
        else:
            statut = "a_envoyer"

        heures_restantes = max(0, int((deadline - maintenant).total_seconds() // 3600)) if reclamable else 0

        jours.append({
            "jour": jour,
            "preuve": preuve,
            "statut": statut,
            "reclamable": reclamable,
            "deadline": deadline,
            "heures_restantes": heures_restantes,
        })

    return jours


@app.route("/partageur/instructions_partage/<int:campaign_id>")
@login_required
def instructions_partage(campaign_id):
    if current_user.role != "partageur":
        flash("Accès réservé aux partageurs.", "danger")
        return redirect(url_for("index"))
    camp = db.session.get(Campaign, campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("dashboard_partageur"))
    share = CampaignShare.query.filter_by(campaign_id=camp.id, sharer_id=current_user.id).first()
    if not share:
        flash('Veuillez d\'abord cliquer sur "Partager cette campagne" depuis votre tableau de bord.', "warning")
        return redirect(url_for("dashboard_partageur"))
    media_urls = []
    if camp.media_files:
        for f in camp.media_files.split(","):
            media_urls.append(url_for("serve_upload", filename=f))
    # 🆕 Liens de tracking à insérer dans le statut (whatsapp + site web si disponibles)
    lien_whatsapp_tracking = url_for("tracking_redirect_whatsapp", token=share.tracking_token, _external=True) if camp.whatsapp_number else None
    # Un lien WhatsApp saisi comme « site web » ferait doublon avec le lien WhatsApp
    lien_site_tracking = url_for("tracking_redirect_site", token=share.tracking_token, _external=True) if site_web_reel(camp) else None

    # 🆕 Si l'exigence de preuve est désactivée globalement, on ne calcule
    # même pas les états de preuve : la section ne doit plus apparaître.
    config = SystemConfig.get_config()

    jour_actuel = camp.jour_diffusion_campagne()
    jours_preuves = etats_preuves_partage(share, camp) if config.exiger_preuve_partage else []

    # Le dernier statut publié est-il encore visible (moins de 24 heures) ?
    statut_en_ligne = share.statut_en_ligne()

    return render_template(
        "instructions_partage.html",
        camp=camp,
        share=share,
        media_urls=media_urls,
        lien_whatsapp_tracking=lien_whatsapp_tracking,
        lien_site_tracking=lien_site_tracking,
        jour_actuel=jour_actuel,
        jours_preuves=jours_preuves,
        exiger_preuve_partage=config.exiger_preuve_partage,  # 🆕
        recompense_par_clic=recompense_pour(camp, config),  # 🆕 gain rappelé au partageur
        statut_en_ligne=statut_en_ligne,
        statut_expire_le=share.statut_expire_le(),
        derniere_publication=share.derniere_publication(),
    )

# ==========================================
# ROUTE : REFUS D'UNE CAMPAGNE (ADMIN)
# ==========================================
@app.route("/admin/refuse_campaign/<int:campaign_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def refuse_campaign(campaign_id):
    verifier_droits_admin("valider_campagnes")
    camp = verrouiller_campagne(campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("admin_validate"))
    if camp.validated or camp.status == "valide":
        flash("Impossible de refuser une campagne déjà validée.", "danger")
        return redirect(url_for("admin_validate"))
    # Récupération et nettoyage de la raison
    reason = request.form.get("rejection_reason")
    if reason:
        reason = bleach.clean(reason.strip())
    if not reason:
        flash("Veuillez obligatoirement fournir un motif de refus.", "warning")
        return redirect(url_for("admin_validate"))
    annonceur = db.session.get(User, camp.user_id)
    # 1. Mise à jour des statuts de la campagne
    camp.validated = False
    camp.is_active = False
    camp.admin_status = "rejected"
    camp.status = "rejete"            # Statut principal harmonisé pour mes_campagnes
    camp.rejection_reason = reason
    # 🆕 🐞 FIX : le remboursement n'est JAMAIS débloqué automatiquement au
    # refus, même si la campagne est payée. C'est une action distincte et
    # volontaire de l'admin (voir autoriser_remboursement_admin) — avant
    # cette action, l'annonceur ne doit voir aucun bouton de remboursement.
    camp.can_claim_refund = False
    # 2. Création de la notification interne pour l'annonceur
    nom_campagne = camp.promotion_detail or f"#{camp.id}"
    notif_msg = f"Votre campagne '{nom_campagne}' a été refusée pour le motif suivant : {reason}."
    if annonceur:
        envoyer_notification(
            annonceur,
            "Campagne refusée",
            notif_msg,
            category="danger",
            link=url_for("mes_campagnes"),
        )
    db.session.commit()
    logger.warning(
        "[ACTION ADMIN] Campagne #%d refusée (Motif: %s) par admin id=%d", 
        campaign_id, reason, current_user.id
    )
    # 3. Notification WhatsApp facultative avec lien direct
    if annonceur and annonceur.whatsapp_number:
        wa_message = (
            f"Bonjour, votre campagne #{camp.id} a été REFUSÉE .\n"
            f"Motif : {reason}\n"
            f"Connectez-vous à votre espace pour corriger et relancer votre campagne ou demander un remboursement."
        )
        encoded = urllib.parse.quote(wa_message)
        wa_link = f"https://wa.me/{numero_pour_wa_me(annonceur.whatsapp_number)}?text={encoded}"

        flash(
            Markup(
                f'Campagne #{escape(camp.id)} refusée et enregistrée avec motif . '
                f'<a href="{escape(wa_link)}" target="_blank" rel="noopener" '
                f'class="btn btn-sm btn-outline-danger ms-2"> Notification WhatsApp</a>'
            ),
            "warning"
        )
    else:
        flash(f"Campagne #{camp.id} refusée avec succès. Motif transmis à l'annonceur", "warning")
    return redirect(url_for("admin_validate"))


@app.route("/admin/validate_campaign/<int:campaign_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def validate_campaign(campaign_id):
    verifier_droits_admin("valider_campagnes")

    camp = verrouiller_campagne(campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    # 🔒 Blocage : impossible de valider une campagne dont le paiement n'a pas été confirmé par FedaPay
    if not camp.paid:
        flash("Impossible de valider une campagne dont le paiement n'a pas été confirmé. Le client doit d'abord payer.", "danger")
        return redirect(url_for("admin_validate"))

    # Vérification si déjà validée
    if camp.validated or camp.admin_status == "approved" or camp.status == "valide":
        flash(f"La campagne #{camp.id} est déjà validée.", "warning")
        return redirect(url_for("admin_validate"))

    # 1️⃣ Validation et mise à jour des statuts
    # ⚠️ payment_status / paid ne sont plus forcés ici : ils sont déjà "paid"/True (vérifié ci-dessus).
    # L'admin ne fait que valider le contenu, jamais le paiement.
    camp.validated = True
    camp.admin_status = "approved"
    camp.status = "valide"           # Statut principal harmonisé pour mes_campagnes
    camp.is_active = True            # Rend la campagne visible au public
    camp.rejection_reason = None     # Efface d'éventuels anciens motifs de rejet

    logger.warning(
        "[ACTION ADMIN] Campagne #%d validée par admin id=%d", campaign_id, current_user.id
    )

    # 2️⃣ Gestion de la commission de parrainage (uniquement premier achat)
    # Comptes réservés avant de lire has_launched_first_campaign : deux
    # premières campagnes validées ensemble ne paient le parrain qu'une fois.
    annonceur = db.session.get(User, camp.user_id)
    if annonceur:
        verrouiller_comptes([annonceur.id, annonceur.referrer_id])
    parrain_notifie_str = ""

    if annonceur:
        # Si l'annonceur a un parrain et n'a pas encore validé sa première campagne
        if annonceur.referrer_id and not annonceur.has_launched_first_campaign:
            from models import SystemConfig, WalletTransaction
            config = SystemConfig.get_config()

            # Calcul de la récompense sur le coût de base (HT commission)
            taux_commission = (config.commission_rate or 0) / 100.0
            cout_base = camp.total_cost / (1 + taux_commission) if taux_commission > 0 else camp.total_cost
            gain_parrain = round(cout_base * ((config.referral_reward_rate or 0) / 100.0), 2)

            # Marquage du premier achat
            annonceur.has_launched_first_campaign = True

            # Recherche du parrain pour créditer son portefeuille
            parrain = db.session.get(User, annonceur.referrer_id)
            if parrain and gain_parrain > 0:
                # Le parrain voit le nom du commerce, jamais le pseudo ni l'e-mail.
                filleul_affiche = html.unescape(annonceur.company_name or "").strip() or annonceur.nom_pour_les_autres()
                # 🆕 Crédit réel du portefeuille du parrain
                parrain.wallet_balance = (parrain.wallet_balance or 0.0) + gain_parrain
                db.session.add(WalletTransaction(
                    user_id=parrain.id,
                    amount=gain_parrain,
                    balance_after=parrain.wallet_balance,
                    transaction_type="referral_reward",
                    description=f"Parrainage : première campagne validée de {filleul_affiche} (campagne #{camp.id})"
                ))

                # 🆕 Notification au parrain
                envoyer_notification(
                    parrain,
                    "Gain de parrainage crédité",
                    (
                        f"Vous avez gagné {gain_parrain:.0f} FCFA suite au lancement de la première "
                        f"campagne de votre filleul {filleul_affiche} ! "
                        f"Ce montant a été ajouté à votre portefeuille."
                    ),
                    category="success",
                    link=url_for("mes_retraits"),
                    push_async=True,
                )

                parrain_notifie_str = f" (Parrain {parrain.pseudo or parrain.email} récompensé de {gain_parrain:.0f} FCFA)"
                logger.info(
                    "[PARRAINAGE] %s gagne %s FCFA grâce au premier achat de %s.",
                    parrain.pseudo, gain_parrain, annonceur.pseudo or annonceur.email
                )
        else:
            # S'il n'a pas de parrain mais que c'est sa première campagne, on valide son statut
            if not annonceur.has_launched_first_campaign:
                annonceur.has_launched_first_campaign = True

        # 🆕 Notification interne pour l'annonceur
        envoyer_notification(
            annonceur,
            "Campagne validée",
            f"Votre campagne « {camp.promotion_detail or f'#{camp.id}'} » a été validée et est maintenant active !",
            category="success",
            link=url_for("mes_campagnes"),
            push_async=True,
        )

    db.session.commit()

    # 3️⃣ Notification WhatsApp facultative
    if annonceur and annonceur.whatsapp_number:
        message = f"Bonjour, votre campagne #{camp.id} a été VALIDÉE ."
        encoded = urllib.parse.quote(message)
        wa_link = f"https://wa.me/{numero_pour_wa_me(annonceur.whatsapp_number)}?text={encoded}"
        # Markup() : ce message contient du HTML construit par nous. Le gabarit
        # échappe tout le reste par défaut.
        flash(
            Markup(
                f'Campagne #{escape(camp.id)} validée avec succès !{escape(parrain_notifie_str)} '
                f'<a href="{escape(wa_link)}" target="_blank" rel="noopener" '
                f'class="btn btn-sm btn-success ms-2"> Message WhatsApp</a>'
            ),
            "success"
        )
    else:
        flash(f"Campagne #{camp.id} validée{parrain_notifie_str}", "success")

    return redirect(url_for("admin_validate"))


# ==========================================
# 🆕 ROUTE : PARTAGE MANUEL D'UNE CAMPAGNE VALIDÉE AUX PARTAGEURS CIBLÉS
# ==========================================
@app.route("/admin/partager_campagne/<int:campaign_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def partager_campagne_admin(campaign_id):
    verifier_droits_admin("valider_campagnes")

    # Ligne verrouillée : un second clic, ou un autre admin au même instant,
    # attend la fin du partage et trouve la campagne déjà partagée.
    camp = verrouiller_campagne(campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    if not camp.validated or camp.admin_status != "approved":
        flash("Seule une campagne validée peut être partagée aux partageurs.", "danger")
        return redirect(url_for("admin_validate"))

    if camp.shared_to_partageurs:
        flash(f"La campagne #{camp.id} a déjà été partagée aux partageurs.", "warning")
        return redirect(url_for("admin_validate"))

    # 1️⃣ Détermination des zones ciblées par la campagne
    provinces_ciblees = (
        [p.strip() for p in camp.provinces.split(",") if p.strip()]
        if camp.provinces and camp.provinces != "Toutes" else []
    )
    communes_ciblees = (
        [c.strip() for c in camp.communes.split(",") if c.strip()]
        if camp.communes else []
    )

    # 2️⃣ Recherche des partageurs confirmés dans ces zones
    # Les comptes à deux profils sont prévenus même s'ils sont en ce moment
    # sur leur profil annonceur.
    query = User.query.filter(
        filtre_profil("partageur"), User.is_confirmed.is_(True), User.is_disabled.is_(False)
    )

    # Sinon : provinces == "Toutes" et aucune commune précisée -> tous les partageurs confirmés
    query = filtrer_partageurs_par_zone(query, provinces_ciblees, communes_ciblees)

    # Les partageurs à qui la campagne n'est pas (encore) ouverte ne sont pas
    # prévenus : exclus par cet annonceur, ou mal notés (ils la verront plus tard).
    # Zones, notes et exclusions sont lues en une fois pour tout le monde : une
    # requête par personne approchait le délai maximal du serveur (30 s).
    candidats = query.options(db.selectinload(User.zones_supplementaires)).all()
    contextes = contextes_visibilite(p.id for p in candidats)
    ids_cibles = [
        p.id for p in candidats
        if not campagne_indisponible_pour(camp, p, contextes[p.id])
    ]

    if not ids_cibles:
        flash(f"Aucun partageur trouvé dans les zones ciblées pour la campagne #{camp.id}.", "warning")
        return redirect(url_for("admin_validate"))

    # 3️⃣ Création d'une notification pour chaque partageur ciblé
    titre_notif = "Nouvelle campagne disponible !"
    message_notif = (
        f"Une nouvelle campagne « {camp.promotion_detail or 'Sans nom'} » est disponible dans votre zone. "
        f"Faites vite, d'autres partageurs de votre région peuvent en profiter avant vous !"
    )

    lien_notif = url_for("dashboard_partageur")
    creer_notifications(ids_cibles, titre_notif, message_notif, category="success", link=lien_notif)

    # 4️⃣ Marquage de la campagne comme partagée (empêche les doublons)
    camp.shared_to_partageurs = True
    camp.shared_at = datetime.utcnow()
    db.session.commit()

    # 5️⃣ Les push partent en arrière-plan, une fois le partage enregistré
    envoyer_push_groupe(ids_cibles, titre_notif, message_notif, link=lien_notif)

    logger.warning(
        "[ACTION ADMIN] Campagne #%d partagée à %d partageur(s) par admin id=%d",
        campaign_id, len(ids_cibles), current_user.id
    )

    flash(f"Campagne #{camp.id} partagée avec succès à {len(ids_cibles)} partageur(s) !", "success")
    return redirect(url_for("admin_validate"))  




# ==========================================
# ROUTE : AUTORISER LE REMBURSEMENT (ADMIN)
# ==========================================
@app.route("/admin/campaign/<int:campaign_id>/autoriser_remboursement", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def autoriser_remboursement_admin(campaign_id):
    verifier_droits_admin("gerer_remboursements")

    camp = verrouiller_campagne(campaign_id)
    if not camp:
        flash("Campagne introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    # 🆕 🐞 FIX : impossible d'autoriser un remboursement sur une campagne
    # jamais payée. Sans ce contrôle, l'admin pouvait activer can_claim_refund
    # sur une campagne non payée, et reclamer_remboursement() la bloquait
    # certes déjà côté annonceur — mais le bouton ne devait jamais être
    # activable côté admin pour commencer.
    if not camp.paid:
        flash("Impossible d'autoriser un remboursement : cette campagne n'a jamais été payée.", "warning")
        return redirect(url_for("admin_validate"))

    if camp.admin_status != "rejected" and camp.status != "rejete":
        flash("Seule une campagne rejetée peut faire l'objet d'une autorisation de remboursement.", "warning")
        return redirect(url_for("admin_validate"))

    # Un double-clic ou deux admins en même temps ne créditent qu'une fois :
    # la campagne est verrouillée ci-dessus et son parcours déjà démarré bloque.
    if camp.refund_status:
        flash("Le remboursement de cette campagne a déjà été activé.", "info")
        return redirect(url_for("admin_validate"))

    annonceur = verrouiller_compte(camp.user_id)
    if not annonceur:
        flash("Compte de l'annonceur introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    # Le montant payé revient sur le portefeuille de l'annonceur dès
    # l'activation (une seule fois par campagne).
    montant = round(camp.total_cost or 0.0, 2)
    montant_affiche = f"{montant:,.0f}".replace(",", " ")
    if mouvements_remboursement(annonceur.id, camp.id)["refund_credit"] <= 0 and montant > 0:
        annonceur.wallet_balance = round((annonceur.wallet_balance or 0.0) + montant, 2)
        db.session.add(WalletTransaction(
            user_id=annonceur.id,
            amount=montant,
            balance_after=annonceur.wallet_balance,
            transaction_type="refund_credit",
            description=_desc_credit_remboursement(camp.id),
        ))

    camp.can_claim_refund = True
    camp.refund_status = "available"

    envoyer_notification(
        annonceur,
        "Remboursement disponible",
        f"Les {montant_affiche} FCFA de votre campagne #{camp.id} ont été remis sur votre portefeuille Pubwek. "
        f"Vous pouvez demander leur virement vers votre Mobile Money.",
        category="info",
        link=url_for("mes_campagnes"),
    )

    db.session.commit()

    logger.info(
        "[ACTION ADMIN] Bouton de remboursement activé pour la campagne #%d par admin id=%d", 
        campaign_id, current_user.id
    )

    flash(f"Remboursement activé : {montant_affiche} FCFA crédités sur le portefeuille de l'annonceur (campagne #{camp.id}).", "success")
    return redirect(url_for("admin_validate"))



# =====================================================================
# PARCOURS DU REMBOURSEMENT D'UNE CAMPAGNE REJETÉE, SUR LE PORTEFEUILLE
#   1. l'admin active le remboursement  -> + montant (refund_credit)
#   2. l'annonceur demande le virement  -> - montant (refund_request)
#   3a. l'admin valide (virement fait)  -> rien ne bouge
#   3b. l'admin refuse la demande       -> + montant (refund_request_returned)
# Chaque mouvement porte une description exacte propre à la campagne : c'est
# ce qui permet de retrouver, pour une campagne, ce qui a été crédité,
# réservé ou rendu (pas de confusion entre #12 et #120).
# =====================================================================
def _desc_credit_remboursement(campaign_id):
    return f"Remboursement de la campagne #{campaign_id} crédité sur le portefeuille"


def _desc_demande_remboursement(campaign_id):
    return f"Demande de remboursement de la campagne #{campaign_id} vers Mobile Money"


def _desc_demande_rendue(campaign_id):
    return f"Demande de remboursement de la campagne #{campaign_id} refusée : montant rendu"


def _desc_annulation_remboursement(campaign_id):
    return f"Annulation du crédit de remboursement de la campagne #{campaign_id} (déjà remboursée par virement)"


def mouvements_remboursement(user_id, campaign_id):
    """Total des mouvements de portefeuille liés au remboursement de cette
    campagne, par type."""
    descriptions = {
        "refund_credit": _desc_credit_remboursement(campaign_id),
        "refund_request": _desc_demande_remboursement(campaign_id),
        "refund_request_returned": _desc_demande_rendue(campaign_id),
        "refund_credit_cancelled": _desc_annulation_remboursement(campaign_id),
    }
    totaux = {}
    for type_, desc in descriptions.items():
        totaux[type_] = round(sum(
            t.amount for t in WalletTransaction.query.filter_by(
                user_id=user_id, transaction_type=type_, description=desc)
        ), 2)
    return totaux


def montant_reserve_pour_demande(user_id, campaign_id):
    """Somme retirée du portefeuille par les demandes et pas encore rendue."""
    m = mouvements_remboursement(user_id, campaign_id)
    return round(max(0.0, -m["refund_request"] - m["refund_request_returned"]), 2)


def credit_remboursement_actif(demande):
    """Pour une demande déjà payée par virement : ce qui reste en trop sur le
    portefeuille (ancien double remboursement). 0 si tout est en ordre."""
    if not demande.campaign_id:
        return 0.0
    return round(max(0.0, sum(mouvements_remboursement(demande.user_id, demande.campaign_id).values())), 2)


# ==========================================
# 🆕 ROUTE ADMIN : LISTE DES DEMANDES DE REMBOURSEMENT (CAMPAGNES)
# ==========================================
@app.route("/admin/remboursements")
@login_required
def admin_remboursements():
    verifier_droits_admin("gerer_remboursements")

    demandes = RefundRequest.query.order_by(RefundRequest.created_at.desc()).all()

    # Association manuelle campagne + annonceur pour l'affichage
    for d in demandes:
        d.demandeur = db.session.get(User, d.user_id)
        # camp déjà disponible via d.campaign (relation définie sur le modèle)

    en_attente = [d for d in demandes if d.status == "pending"]
    traitees = [d for d in demandes if d.status != "pending"]
    for d in traitees:
        # Montant crédité sur le portefeuille pour ce remboursement et pas
        # encore annulé : permet de rattraper les remboursements payés deux
        # fois (virement manuel + crédit automatique de l'ancienne version).
        d.credit_portefeuille = credit_remboursement_actif(d) if d.status == "processed" else 0.0

    return render_template(
        "admin_remboursements.html",
        en_attente=en_attente,
        traitees=traitees
    )


# ==========================================
# 🆕 ROUTE ADMIN : MARQUER UN REMBOURSEMENT COMME TRAITÉ (virement effectué)
# ==========================================
@app.route("/admin/remboursements/<int:refund_id>/traiter", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def traiter_remboursement(refund_id):
    verifier_droits_admin("gerer_remboursements")

    demande = verrouiller(RefundRequest, refund_id)
    if not demande:
        flash("Demande de remboursement introuvable.", "danger")
        return redirect(url_for("admin_remboursements"))

    if demande.status != "pending":
        flash("Cette demande a déjà été traitée.", "warning")
        return redirect(url_for("admin_remboursements"))

    camp = verrouiller_campagne(demande.campaign_id)
    if not camp:
        flash("Campagne associée introuvable.", "danger")
        return redirect(url_for("admin_remboursements"))

    montant_rembourse = camp.total_cost
    montant_affiche = f"{montant_rembourse:,.0f}".replace(",", " ")

    # 🐞 FIX : valider = « le virement est fait ». Le portefeuille ne bouge
    # PAS : le montant en est déjà sorti au moment de la demande. Avant, il
    # était crédité ici, ce qui remboursait l'annonceur deux fois.
    annonceur = db.session.get(User, demande.user_id)
    if not annonceur:
        flash("Compte de l'annonceur introuvable.", "danger")
        return redirect(url_for("admin_remboursements"))

    note = request.form.get("admin_note", "").strip()
    note = bleach.clean(note) if note else ""
    note_defaut = (
        f"{montant_affiche} FCFA envoyés par virement vers "
        f"{demande.payment_method_details or 'les coordonnées fournies'}."
    )
    message_annonceur = (
        f"Le remboursement de {montant_affiche} FCFA pour votre campagne #{camp.id} "
        f"vous a été envoyé par virement vers {demande.payment_method_details or 'vos coordonnées'}."
    )

    demande.status = "processed"
    demande.admin_notes = f"{note_defaut} {note}".strip() if note else note_defaut
    demande.updated_at = datetime.utcnow()

    # Répercussion sur la campagne : message affiché en vert sur mes_campagnes.html
    camp.refund_status = "processed"
    camp.refund_processed_note = demande.admin_notes
    camp.can_claim_refund = False

    envoyer_notification(
        annonceur,
        "Remboursement effectué",
        message_annonceur,
        category="success",
        link=url_for("mes_campagnes"),
        push_async=True,
    )
    db.session.commit()

    logger.info(
        "[REMBOURSEMENT] Demande #%d payée par virement pour l'annonceur id=%d (montant=%.2f) par admin id=%d",
        refund_id, annonceur.id, montant_rembourse, current_user.id
    )
    flash(f"Remboursement #{demande.id} : {note_defaut}", "success")
    return redirect(url_for("admin_remboursements"))


# ==========================================
# 🐞 ROUTE ADMIN : ANNULER LE CRÉDIT PORTEFEUILLE D'UN REMBOURSEMENT
# DÉJÀ PAYÉ PAR VIREMENT (rattrapage des doubles remboursements)
# ==========================================
@app.route("/admin/remboursements/<int:refund_id>/annuler_credit", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def annuler_credit_remboursement(refund_id):
    verifier_droits_admin("gerer_remboursements")

    demande = verrouiller(RefundRequest, refund_id)
    if not demande or demande.status != "processed":
        flash("Seul un remboursement déjà traité peut être corrigé.", "warning")
        return redirect(url_for("admin_remboursements"))

    annonceur = verrouiller_compte(demande.user_id)
    if not annonceur:
        flash("Compte de l'annonceur introuvable.", "danger")
        return redirect(url_for("admin_remboursements"))

    montant = credit_remboursement_actif(demande)
    if montant <= 0:
        flash("Aucun crédit de portefeuille à annuler pour ce remboursement.", "info")
        return redirect(url_for("admin_remboursements"))

    solde = round(annonceur.wallet_balance or 0.0, 2)
    if solde < montant:
        montant_affiche = f"{montant:,.0f}".replace(",", " ")
        solde_affiche = f"{solde:,.0f}".replace(",", " ")
        flash(
            f"Impossible d'annuler : {montant_affiche} FCFA à retirer mais le portefeuille "
            f"ne contient que {solde_affiche} FCFA (somme déjà dépensée ou retirée).",
            "danger",
        )
        return redirect(url_for("admin_remboursements"))

    annonceur.wallet_balance = round(solde - montant, 2)
    db.session.add(WalletTransaction(
        user_id=annonceur.id,
        amount=-montant,
        balance_after=annonceur.wallet_balance,
        transaction_type="refund_credit_cancelled",
        description=_desc_annulation_remboursement(demande.campaign_id),
    ))
    montant_affiche = f"{montant:,.0f}".replace(",", " ")
    note = f"{montant_affiche} FCFA envoyés par virement (crédit portefeuille en double annulé)."
    demande.admin_notes = note
    demande.updated_at = datetime.utcnow()
    camp = db.session.get(Campaign, demande.campaign_id)
    if camp:
        camp.refund_processed_note = note
    db.session.commit()

    logger.warning(
        "[REMBOURSEMENT] Crédit en double annulé : demande #%d, user_id=%d, montant=%.2f, admin id=%d",
        refund_id, annonceur.id, montant, current_user.id,
    )
    flash(f"{montant_affiche} FCFA retirés du portefeuille de {annonceur.email} : le remboursement n'est plus compté deux fois.", "success")
    return redirect(url_for("admin_remboursements"))


# ==========================================
# 🆕 ROUTE ADMIN : REFUSER UNE DEMANDE DE REMBOURSEMENT
# ==========================================
# ==========================================
# 🆕 ROUTE ADMIN : REFUSER UNE DEMANDE DE REMBOURSEMENT
# ==========================================
@app.route("/admin/remboursements/<int:refund_id>/refuser", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def refuser_remboursement(refund_id):
    verifier_droits_admin("gerer_remboursements")

    demande = verrouiller(RefundRequest, refund_id)
    if not demande:
        flash("Demande de remboursement introuvable.", "danger")
        return redirect(url_for("admin_remboursements"))

    if demande.status != "pending":
        flash("Cette demande a déjà été traitée.", "warning")
        return redirect(url_for("admin_remboursements"))

    motif = request.form.get("admin_note", "").strip()
    if not motif:
        flash("Veuillez indiquer un motif de refus.", "warning")
        return redirect(url_for("admin_remboursements"))

    demande.status = "rejected"
    demande.admin_notes = bleach.clean(motif)
    demande.updated_at = datetime.utcnow()

    # 🆕 L'annonceur peut renvoyer directement une demande corrigée, sans
    # qu'un admin doive recliquer sur "Autoriser le remboursement" — sinon
    # ça double le travail de l'admin pour une simple faute de saisie
    # (mauvais numéro, mauvais moyen de paiement). can_claim_refund repasse
    # donc à True immédiatement, et refund_status="rejected" affiche le motif
    # + le bouton "Corriger et renvoyer la demande" (voir mes_campagnes.html).
    # camp.status (contenu de la campagne) n'est PLUS touché ici : le parcours
    # remboursement est désormais entièrement indépendant.
    camp = db.session.get(Campaign, demande.campaign_id)
    if camp:
        camp.can_claim_refund = True
        camp.refund_status = "rejected"
        camp.refund_rejection_reason = bleach.clean(motif)

    # L'argent retiré du portefeuille au moment de la demande y revient.
    annonceur = verrouiller_compte(demande.user_id)
    rendu = montant_reserve_pour_demande(demande.user_id, demande.campaign_id) if annonceur else 0.0
    if rendu > 0:
        annonceur.wallet_balance = round((annonceur.wallet_balance or 0.0) + rendu, 2)
        db.session.add(WalletTransaction(
            user_id=annonceur.id,
            amount=rendu,
            balance_after=annonceur.wallet_balance,
            transaction_type="refund_request_returned",
            description=_desc_demande_rendue(demande.campaign_id),
        ))
    if annonceur:
        envoyer_notification(
            annonceur,
            "Demande de remboursement refusée",
            (
                f"Votre demande de remboursement pour la campagne #{demande.campaign_id} a été refusée. "
                f"Motif : {motif}. "
                + (f"Les {rendu:,.0f} FCFA sont revenus sur votre portefeuille. ".replace(",", " ") if rendu > 0 else "")
                + "Corrigez vos coordonnées et renvoyez votre demande."
            ),
            category="warning",
            link=url_for("mes_campagnes"),
        )
    db.session.commit()

    logger.info(
        "[REMBOURSEMENT] Demande #%d refusée par admin id=%d (motif: %s)",
        refund_id, current_user.id, motif
    )
    flash("Demande de remboursement refusée. L'annonceur a été notifié et peut renvoyer une demande corrigée.", "success")
    return redirect(url_for("admin_remboursements"))




@app.route("/admin/confirm_user/<int:user_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def confirm_user(user_id):
    verifier_droits_admin("valider_utilisateurs")
    user = db.session.get(User, user_id)
    if not user:
        flash("Utilisateur introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    # 🆕 Seul celui qui a envoyé le message de vérification peut confirmer (le vrai admin passe toujours)
    if current_user.role != "admin" and user.contacted_by_id and user.contacted_by_id != current_user.id:
        flash("Ce dossier est pris en charge par un autre administrateur. Vous ne pouvez pas le traiter.", "danger")
        return redirect(url_for("admin_validate"))

    if user.profil_partageur_en_attente:
        # Annonceur qui a ajouté le profil partageur : seul ce profil est validé
        user.profil_partageur_en_attente = False
        envoyer_notification(
            user,
            "Profil partageur validé",
            "Votre profil partageur est validé. Passez-y depuis l'en-tête pour voir les campagnes de vos zones.",
            category="success",
            link=url_for("dashboard_partageur"),
        )
    user.is_confirmed = True
    db.session.commit()
    logger.warning(
        "[ACTION ADMIN] Utilisateur id=%d (%s) confirmé par admin id=%d",
        user_id, user.email, current_user.id
    )

    pseudo_or_name = user.pseudo or user.email.split("@")[0]
    message = f"Bonjour {pseudo_or_name}, votre compte Pubwek a été VALIDÉ ."

    if user.whatsapp_number:
        numero_propre = numero_pour_wa_me(user.whatsapp_number)
        if numero_propre:
            encoded = urllib.parse.quote(message)
            wa_link = f"https://wa.me/{numero_propre}?text={encoded}"
            flash(
                Markup(
                    'Utilisateur {email} confirmé . '
                    '<a href="{link}" target="_blank" rel="noopener noreferrer" '
                    'class="btn btn-sm btn-success ms-2"> Message de confirmation</a>'
                ).format(email=escape(user.email), link=wa_link),
                "success"
            )
        else:
            flash(f"Utilisateur {escape(user.email)} confirmé (numéro WhatsApp invalide).", "success")
    else:
        flash(f"Utilisateur {escape(user.email)} confirmé", "success")

    return redirect(url_for("admin_validate"))


@app.route("/admin/refuse_user/<int:user_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def refuse_user(user_id):
    verifier_droits_admin("valider_utilisateurs")
    user = db.session.get(User, user_id)
    if not user:
        flash("Utilisateur introuvable.", "danger")
        return redirect(url_for("admin_validate"))

    # 🆕 Seul celui qui a envoyé le message de vérification peut refuser (le vrai admin passe toujours)
    if current_user.role != "admin" and user.contacted_by_id and user.contacted_by_id != current_user.id:
        flash("Ce dossier est pris en charge par un autre administrateur. Vous ne pouvez pas le traiter.", "danger")
        return redirect(url_for("admin_validate"))

    if user.profil_partageur_en_attente:
        # Profil partageur ajouté par un annonceur : on retire ce profil
        # seulement, le compte annonceur reste intact.
        user.profils = None
        user.profil_partageur_en_attente = False
        user.contacted_by_id = None
        user.contacted_at = None
        if user.role == "partageur":
            user.role = "annonceur"
        envoyer_notification(
            user,
            "Profil partageur refusé",
            "Votre demande de profil partageur n'a pas été acceptée. Votre compte annonceur reste actif.",
            category="warning",
            link=url_for("dashboard_annonceur"),
        )
        db.session.commit()
        logger.warning("[ACTION ADMIN] Profil partageur refusé pour id=%d par admin id=%d", user_id, current_user.id)
        flash(f"Profil partageur de {escape(user.email)} refusé. Son compte annonceur reste actif.", "warning")
        return redirect(url_for("admin_validate"))

    whatsapp = user.whatsapp_number
    email_log = user.email
    db.session.delete(user)
    db.session.commit()
    logger.warning(
        "[ACTION ADMIN] Utilisateur supprimé : email=%s id=%d par admin id=%d",
        email_log, user_id, current_user.id
    )

    if whatsapp:
        numero_propre = numero_pour_wa_me(whatsapp)
        if numero_propre:
            message = "Bonjour, votre demande d'inscription Pubwek a été REFUSÉE."
            encoded = urllib.parse.quote(message)
            wa_link = f"https://wa.me/{numero_propre}?text={encoded}"
            flash(
                Markup(
                    'Utilisateur {email} supprimé . '
                    '<a href="{link}" target="_blank" rel="noopener noreferrer" '
                    'class="btn btn-sm btn-outline-danger ms-2"> Notification WhatsApp</a>'
                ).format(email=escape(email_log), link=wa_link),
                "warning"
            )
        else:
            flash(f"Utilisateur {escape(email_log)} supprimé (numéro WhatsApp invalide).", "warning")
    else:
        flash("Utilisateur supprimé", "warning")

    return redirect(url_for("admin_validate"))




@app.route("/admin/contacter_partageur/<int:user_id>", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def contacter_partageur_verification(user_id):
    verifier_droits_admin("valider_utilisateurs")
    user = db.session.get(User, user_id)
    if not user:
        flash("Utilisateur introuvable.", "danger")
        return redirect(url_for("admin_validate"))
    if user.is_confirmed and not user.profil_partageur_en_attente:
        flash("Cet utilisateur est déjà confirmé.", "warning")
        return redirect(url_for("admin_validate"))

    # 🆕 Verrouillage : si un autre admin/sous-admin a déjà pris ce dossier, on bloque
    if user.contacted_by_id and user.contacted_by_id != current_user.id:
        contacteur = db.session.get(User, user.contacted_by_id)
        nom_contacteur = contacteur.pseudo or contacteur.email if contacteur else "un autre administrateur"
        flash(f"Ce dossier est déjà pris en charge par {escape(nom_contacteur)}.", "warning")
        return redirect(url_for("admin_validate"))

    # 🆕 Verrouillage du dossier sur l'admin/sous-admin qui envoie le message
    user.contacted_by_id = current_user.id
    user.contacted_at = datetime.utcnow()
    db.session.commit()
    logger.info(
        "[VÉRIFICATION] Partageur id=%d contacté par admin/sous-admin id=%d",
        user_id, current_user.id
    )

    pseudo_or_name = user.pseudo or user.email.split("@")[0]
    message = (
        f"Bonjour {pseudo_or_name}, ceci est un message automatique de vérification Pubwek. "
        f"Afin de confirmer votre inscription, merci de nous répondre en précisant que vous résidez "
        f"bien en République du Bénin, ainsi que votre ville/commune de résidence. Merci."
    )

    if user.whatsapp_number:
        # 🔒 Sécurité : le numéro WhatsApp est nettoyé pour ne garder que les chiffres,
        # et débarrassé du "01" pour rester compatible avec l'indexation WhatsApp
        # (voir numero_pour_wa_me). Il est inséré directement dans le chemin de
        # l'URL (pas dans la query string), donc s'il contenait des caractères
        # imprévus (espaces, "/", "?", balises...), cela pourrait casser ou
        # détourner le lien. On élimine ce risque à la source.
        numero_propre = numero_pour_wa_me(user.whatsapp_number)

        if not numero_propre:
            flash(
                f"Dossier de {escape(user.email)} verrouillé, mais le numéro WhatsApp "
                f"enregistré est invalide.",
                "warning"
            )
            return redirect(url_for("admin_validate"))

        encoded_message = urllib.parse.quote(message)
        wa_link = f"https://wa.me/{numero_propre}?text={encoded_message}"

        # 🔒 Sécurité : on construit le HTML nous-mêmes avec des valeurs contrôlées
        # (wa_link est fait de chiffres + texte encodé en URL, donc sûr), et on
        # échappe explicitement le seul champ "libre" injecté dans le HTML : l'email.
        # Markup() dit ensuite à Jinja2 "ce texte est déjà sûr, n'échappe pas le HTML".
        flash(
            Markup(
                'Dossier de {email} verrouillé sur votre compte. '
                '<a href="{link}" target="_blank" rel="noopener noreferrer" '
                'class="btn btn-sm btn-primary ms-2"> Envoyer le message de vérification</a>'
            ).format(email=escape(user.email), link=wa_link),
            "info"
        )
    else:
        flash(f"Dossier de {escape(user.email)} verrouillé, mais aucun numéro WhatsApp disponible.", "warning")

    return redirect(url_for("admin_validate"))    




@app.route("/logout", methods=["GET", "POST"])
@login_required
def logout():
    logout_user()
    flash("Déconnexion réussie", "info")
    return redirect(url_for("index"))


@app.route("/dashboard/annonceur/update_name_ajax", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def update_name_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if 'company_name' in request.form:
        new_name = request.form.get("company_name", "").strip()
    elif request.is_json:
        data = request.get_json() or {}
        new_name = data.get("company_name", "").strip()
    else:
        return jsonify({"success": False, "error": "Format de requête non supporté."}), 415

    if not new_name:
        return jsonify({"success": False, "error": "Le nom ne peut pas être vide."}), 400

    if len(new_name) > 100:
        return jsonify({"success": False, "error": "Nom trop long (100 caractères max)."}), 400

    # FIX: Nettoyage XSS avec bleach
    new_name = bleach.clean(new_name)
    current_user.company_name = new_name
    db.session.commit()

    return jsonify({"success": True, "message": "Nom de l'entreprise mis à jour !", "company_name": new_name})


@app.route("/dashboard/annonceur/delete_logo_ajax", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def delete_logo_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if not current_user.logo:
        return jsonify({"success": False, "error": "Aucune image à supprimer."}), 400

    # Supprime le fichier physique s'il existe
    filepath = os.path.join(current_app.config["UPLOAD_FOLDER"], current_user.logo)
    if os.path.exists(filepath):
        try:
            os.remove(filepath)
        except OSError as e:
            logger.warning("Échec suppression fichier logo (user %s) : %s", current_user.id, e)

    current_user.logo = None
    db.session.commit()

    return jsonify({"success": True, "message": "Photo de profil supprimée."})


@app.route("/dashboard/annonceur/delete_cover_ajax", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def delete_cover_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if not current_user.cover_photo:
        return jsonify({"success": False, "error": "Aucune image à supprimer."}), 400

    filepath = os.path.join(current_app.config["UPLOAD_FOLDER"], current_user.cover_photo)
    if os.path.exists(filepath):
        try:
            os.remove(filepath)
        except OSError as e:
            logger.warning("Échec suppression fichier couverture (user %s) : %s", current_user.id, e)

    current_user.cover_photo = None
    db.session.commit()

    return jsonify({"success": True, "message": "Image de couverture supprimée."})

@app.route("/dashboard/annonceur/update_logo_ajax", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def update_logo_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if "logo_file" not in request.files:
        return jsonify({"success": False, "error": "Aucun fichier détecté."}), 400

    file = request.files["logo_file"]
    if file and file.filename:
        ok, err = valider_image(file)
        if not ok:
            logger.warning("Logo rejeté (user %s) : %s", current_user.id, err)
            return jsonify({"success": False, "error": f"Fichier invalide : {err}"}), 400

        filename = generer_nom_unique(file.filename)
        file.save(os.path.join(current_app.config["UPLOAD_FOLDER"], filename))
        enregistrer_upload(filename, current_user.id, kind="logo")
        current_user.logo = filename
        db.session.commit()
        return jsonify({"success": True, "logo_url": url_for("serve_upload", filename=filename)})

    return jsonify({"success": False, "error": "Fichier invalide."}), 400



# 🔄 ROUTES AJAX (Couverture, Bio, Slogan)


@app.route("/dashboard/annonceur/update_cover_ajax", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def update_cover_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if "cover_file" not in request.files:
        return jsonify({"success": False, "error": "Aucun fichier détecté."}), 400

    file = request.files["cover_file"]
    if file and file.filename:
        ok, err = valider_image(file)
        if not ok:
            logger.warning("Couverture rejetée (user %s) : %s", current_user.id, err)
            return jsonify({"success": False, "error": f"Fichier invalide : {err}"}), 400

        filename = generer_nom_unique(file.filename)
        file.save(os.path.join(current_app.config["UPLOAD_FOLDER"], filename))
        enregistrer_upload(filename, current_user.id, kind="cover")
        current_user.cover_photo = filename
        db.session.commit()

        return jsonify({
            "success": True,
            "message": "Image de couverture mise à jour !",
            "cover_url": url_for("serve_upload", filename=filename)
        })

    return jsonify({"success": False, "error": "Fichier invalide."}), 400


@app.route("/dashboard/annonceur/update_bio_ajax", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def update_bio_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if 'bio' in request.form:
        new_bio = request.form.get("bio", "").strip()
    elif request.is_json:
        data = request.get_json() or {}
        new_bio = data.get("bio", "").strip()
    else:
        return jsonify({"success": False, "error": "Format de requête non supporté."}), 415

    if len(new_bio) > 500:
        return jsonify({"success": False, "error": "La présentation ne peut pas dépasser 500 caractères."}), 400

    # FIX: Nettoyage XSS avec bleach
    new_bio = bleach.clean(new_bio)
    current_user.bio = new_bio
    db.session.commit()

    return jsonify({
        "success": True,
        "message": "Présentation mise à jour avec succès !",
        "bio": new_bio
    })


@app.route("/dashboard/annonceur/update_slogan_ajax", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def update_slogan_ajax():
    if current_user.role != "annonceur":
        return jsonify({"error": "Accès refusé"}), 403

    if 'slogan' in request.form:
        new_slogan = request.form.get("slogan", "").strip()
    elif request.is_json:
        data = request.get_json() or {}
        new_slogan = data.get("slogan", "").strip()
    else:
        return jsonify({"success": False, "error": "Format de requête non supporté."}), 415

    if len(new_slogan) > 255:
        return jsonify({"success": False, "error": "Le slogan est trop long (maximum 255 caractères)."}), 400

    # FIX: Nettoyage XSS avec bleach
    new_slogan = bleach.clean(new_slogan)
    current_user.profile_slogan = new_slogan
    db.session.commit()

    return jsonify({
        "success": True,
        "message": "Slogan par défaut mis à jour !",
        "slogan": new_slogan
    })

# 🔄 ROUTES AJAX : Repositionnement (Couverture & Logo style YouTube)

@app.route("/dashboard/annonceur/update_cover_position_ajax", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def update_cover_position_ajax():
    """Mise à jour AJAX des coordonnées CSS object-position pour la couverture."""
    if current_user.role != "annonceur":
        return jsonify({"success": False, "error": "Accès refusé"}), 403

    # Récupération des données (support Form Data et JSON)
    pos_x = request.form.get("position_x")
    pos_y = request.form.get("position_y")

    if request.is_json:
        data = request.get_json() or {}
        pos_x = pos_x or data.get("position_x")
        pos_y = pos_y or data.get("position_y")

    if pos_x is None or pos_y is None:
        return jsonify({"success": False, "error": "Coordonnées manquantes."}), 400

    try:
        # CORRECTION : Utilisation des fonctions natives min() et max() de Python
        current_user.cover_position_x = min(100.0, max(0.0, float(pos_x)))
        current_user.cover_position_y = min(100.0, max(0.0, float(pos_y)))
        
        # Enregistrement en base de données
        db.session.commit()
        
        return jsonify({
            "success": True, 
            "message": "Position de la couverture enregistrée.",
            "x": current_user.cover_position_x,
            "y": current_user.cover_position_y
        })
    except ValueError:
        return jsonify({"success": False, "error": "Format de coordonnées invalide."}), 400
    except Exception as e:
        logger.error("Erreur save position couverture user %s: %s", current_user.id, e)
        db.session.rollback()
        return jsonify({"success": False, "error": "Erreur serveur lors de l'enregistrement."}), 500


@app.route("/dashboard/annonceur/update_logo_position_ajax", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def update_logo_position_ajax():
    """Mise à jour AJAX des coordonnées CSS object-position pour le logo."""
    if current_user.role != "annonceur":
        return jsonify({"success": False, "error": "Accès refusé"}), 403

    pos_x = request.form.get("position_x")
    pos_y = request.form.get("position_y")

    if request.is_json:
        data = request.get_json() or {}
        pos_x = pos_x or data.get("position_x")
        pos_y = pos_y or data.get("position_y")

    if pos_x is None or pos_y is None:
        return jsonify({"success": False, "error": "Coordonnées manquantes."}), 400

    try:
        # CORRECTION : Utilisation des fonctions natives min() et max() de Python
        current_user.logo_position_x = min(100.0, max(0.0, float(pos_x)))
        current_user.logo_position_y = min(100.0, max(0.0, float(pos_y)))
        
        db.session.commit()
        
        return jsonify({
            "success": True, 
            "message": "Position du profil enregistrée.",
            "x": current_user.logo_position_x,
            "y": current_user.logo_position_y
        })
    except ValueError:
        return jsonify({"success": False, "error": "Format de coordonnées invalide."}), 400
    except Exception as e:
        logger.error("Erreur save position logo user %s: %s", current_user.id, e)
        db.session.rollback()
        return jsonify({"success": False, "error": "Erreur serveur."}), 500  


# ==========================================
# 🆕 ROUTES : REDIRECTION AVEC TRACKING (liens dans les statuts des partageurs)
# ==========================================
# ==========================================
# 🆕 ROUTES : REDIRECTION AVEC TRACKING (liens dans les statuts des partageurs)
# ==========================================
# =========================================================================
# 🛡️ SUIVI DES CLICS ET GARDE-FOUS ANTI-FRAUDE
# Principe retenu : TOUS les clics sont enregistrés, mais seuls ceux qui
# passent l'évaluation sont payés. Le motif de refus est conservé sur la ligne,
# ce qui permet de justifier un solde auprès d'un partageur qui le conteste.
# =========================================================================
# Motifs de refus, stockés tels quels dans CampaignClick.rejection_reason
MOTIF_CAMPAGNE_INACTIVE = "campagne_inactive"
MOTIF_ROBOT            = "robot"
MOTIF_SANS_IP          = "sans_ip"
MOTIF_AUTO_CLIC        = "auto_clic"
MOTIF_QUOTA_JOUR       = "quota_jour"
MOTIF_DOUBLON_IP       = "doublon_ip"
MOTIF_RAFALE           = "rafale"
MOTIF_PLAFOND_PARTAGE  = "plafond_partage"
MOTIF_PLAFOND_IP       = "plafond_ip"
MOTIF_EXCLU            = "partageur_exclu"
MOTIF_PLAFOND_OBJECTIF = "plafond_objectif"
MOTIF_ANNULE           = "annule_signalement"

# =========================================================================
# 🆕 LIBELLÉS LISIBLES DES MOTIFS DE REJET ANTI-FRAUDE
#
# Traduit les codes techniques stockés dans CampaignClick.rejection_reason
# en phrases compréhensibles pour l'admin, sans dupliquer la logique.
# =========================================================================
MOTIFS_REJET_LIBELLES = {
    MOTIF_CAMPAGNE_INACTIVE: "Campagne inactive au moment du clic",
    MOTIF_ROBOT: "Agent automatique détecté (robot, aperçu de lien WhatsApp...)",
    MOTIF_SANS_IP: "Adresse IP manquante",
    MOTIF_AUTO_CLIC: "Le partageur a cliqué sur son propre lien",
    MOTIF_QUOTA_JOUR: "Quota journalier de la campagne déjà atteint",
    MOTIF_DOUBLON_IP: "Cet appareil a déjà été payé sur ce partage",
    MOTIF_RAFALE: "Délai anti-rafale non respecté (clics trop rapprochés)",
    MOTIF_PLAFOND_PARTAGE: "Plafond quotidien de ce partage atteint",
    MOTIF_PLAFOND_IP: "Plafond quotidien de cette adresse IP atteint",
    MOTIF_PLAFOND_OBJECTIF: "Part maximale de l'objectif atteinte par ce partageur",
    MOTIF_EXCLU: "Partageur écarté de cette campagne après un signalement",
    MOTIF_ANNULE: "Clic annulé après un signalement de l'annonceur",
}

# Signatures d'agents automatiques. Le premier cas est le plus important :
# quand un partageur publie son statut, WhatsApp visite lui-même le lien pour
# fabriquer l'aperçu. Sans ce filtre, chaque publication générerait un clic
# payé qui n'a jamais été vu par un humain.
SIGNATURES_ROBOTS = (
    "whatsapp", "facebookexternalhit", "facebot", "telegrambot", "twitterbot",
    "slackbot", "discordbot", "linkedinbot", "skypeuripreview", "pinterest",
    "googlebot", "bingbot", "yandexbot", "duckduckbot", "applebot",
    "bot", "crawler", "spider", "preview", "scraper", "fetch",
    "curl", "wget", "python-requests", "httpx", "axios", "okhttp",
    "headlesschrome", "phantomjs", "puppeteer", "playwright",
)


def ip_client():
    """Adresse IP réelle du visiteur.

    ProxyFix (voir create_app) a déjà résolu X-Forwarded-For en amont, donc
    request.remote_addr est fiable. Lire l'en-tête soi-même serait une faille :
    il est envoyé par le client, qui pourrait le remplir au hasard à chaque
    requête et faire sauter toute déduplication par IP.
    """
    return (request.remote_addr or "").strip()[:45]


def est_robot(user_agent):
    """L'agent ressemble-t-il à un automate plutôt qu'à un navigateur ?"""
    if not user_agent or len(user_agent.strip()) < 10:
        return True  # un vrai navigateur envoie toujours un agent détaillé
    ua = user_agent.lower()
    return any(signature in ua for signature in SIGNATURES_ROBOTS)


def plafond_clics_partageur(camp, config):
    """Nombre maximal de clics payés qu'un seul partageur peut obtenir sur
    cette campagne, ou None s'il n'y a pas de limite."""
    pourcentage = config.part_max_objectif_par_partageur or 0
    objectif = camp.target_whatsapp_views or 0
    if pourcentage <= 0 or not objectif:
        return None
    part = math.ceil(objectif * pourcentage / 100)
    # Avec peu de partageurs, la limite s'élargit pour que l'objectif reste
    # atteignable : chacun peut toujours prendre sa part égale de l'objectif.
    nb_partageurs = CampaignShare.query.filter_by(campaign_id=camp.id, exclu=False).count()
    part_egale = math.ceil(objectif / nb_partageurs) if nb_partageurs else objectif
    return max(part, part_egale, config.plancher_clics_par_partageur or 0)


def evaluer_clic(share, camp, ip, user_agent, config, maintenant=None):
    """Ce clic doit-il être rémunéré ? Retourne (payable, motif_de_refus).

    Les contrôles vont du moins coûteux au plus coûteux : on ne consulte la
    base que si les vérifications immédiates sont passées.
    """
    maintenant = maintenant or datetime.utcnow()

    # 1. La campagne doit être en cours de diffusion
    if not (camp.is_active and camp.paid and camp.validated):
        return False, MOTIF_CAMPAGNE_INACTIVE

    # 1 bis. Partageur écarté de cette campagne après un signalement
    if share.exclu:
        return False, MOTIF_EXCLU

    # 2. Écarter les automates (aperçus de lien, robots d'indexation, scripts)
    if est_robot(user_agent):
        return False, MOTIF_ROBOT

    # 3. Sans adresse IP, aucune déduplication n'est possible : on ne paie pas
    if not ip:
        return False, MOTIF_SANS_IP

    # 4. Le partageur qui clique sur son propre lien
    sharer = db.session.get(User, share.sharer_id)
    if sharer and sharer.last_seen_ip and sharer.last_seen_ip == ip:
        return False, MOTIF_AUTO_CLIC

    # 5. Quota journalier de la campagne. Une fois atteint, un clic reste
    #    payable pendant le court délai de grâce qui suit (voir
    #    Campaign.grace_quota_disponible) : les partageurs sont prévenus avec
    #    un peu de retard et leur statut WhatsApp reste en ligne entre-temps.
    #    La grâce ne raccourcit jamais la durée choisie par l'annonceur.
    if camp.quota_du_jour_atteint() and not camp.grace_quota_disponible(maintenant):
        return False, MOTIF_QUOTA_JOUR

    debut_journee = maintenant.replace(hour=0, minute=0, second=0, microsecond=0)

    # 6. Cet appareil (IP + navigateur) a-t-il déjà été payé sur ce partage,
    #    depuis le début de la campagne ? Pas de fenêtre de temps : un même
    #    appareil ne rapporte qu'une seule fois pour toute la durée de la
    #    diffusion de la campagne. Un clic annulé après un signalement compte
    #    comme déjà payé : sinon le même appareil redeviendrait payable.
    deja_paye = (
        CampaignClick.query
        .filter(
            CampaignClick.campaign_share_id == share.id,
            CampaignClick.ip == ip,
            CampaignClick.user_agent == user_agent,
            db.or_(CampaignClick.is_paid.is_(True), CampaignClick.rejection_reason == MOTIF_ANNULE),
        )
        .first()
    )
    if deja_paye:
        return False, MOTIF_DOUBLON_IP

    # 7. Deux clics payés trop rapprochés sur le même partage
    delai = config.min_seconds_between_paid_clicks or 0
    if delai > 0:
        recent = (
            CampaignClick.query
            .filter(
                CampaignClick.campaign_share_id == share.id,
                CampaignClick.is_paid.is_(True),
                CampaignClick.clicked_at >= maintenant - timedelta(seconds=delai),
            )
            .first()
        )
        if recent:
            return False, MOTIF_RAFALE

    # 8. Plafond de clics payés pour ce partage aujourd'hui : borne le gain
    #    d'un partageur sur une campagne, même s'il change d'adresse IP.
    plafond_partage = config.max_paid_clicks_per_share_per_day or 0
    if plafond_partage > 0:
        payes_partage = (
            CampaignClick.query
            .filter(
                CampaignClick.campaign_share_id == share.id,
                CampaignClick.is_paid.is_(True),
                CampaignClick.clicked_at >= debut_journee,
            )
            .count()
        )
        if payes_partage >= plafond_partage:
            return False, MOTIF_PLAFOND_PARTAGE

    # 8 bis. Part maximale de l'objectif pour un seul partageur : au-delà,
    #    les clics reviennent aux autres partageurs de la campagne.
    plafond_objectif = plafond_clics_partageur(camp, config)
    if plafond_objectif:
        payes_total = (
            CampaignClick.query
            .filter(
                CampaignClick.campaign_share_id == share.id,
                CampaignClick.is_paid.is_(True),
            )
            .count()
        )
        if payes_total >= plafond_objectif:
            return False, MOTIF_PLAFOND_OBJECTIF

    # 9. Plafond par adresse IP, toutes campagnes confondues : borne une
    #    machine qui ferait le tour de toutes les campagnes disponibles.
    plafond_ip = config.max_paid_clicks_per_ip_per_day or 0
    if plafond_ip > 0:
        payes_ip = (
            CampaignClick.query
            .filter(
                CampaignClick.ip == ip,
                CampaignClick.is_paid.is_(True),
                CampaignClick.clicked_at >= debut_journee,
            )
            .count()
        )
        if payes_ip >= plafond_ip:
            return False, MOTIF_PLAFOND_IP

    return True, None


# =========================================================================
# VERROUS : SOLDES ET COMPTEURS
#
# Un solde ou un compteur se lit, se calcule puis s'écrit. Si deux requêtes
# le font au même instant, la seconde écrase la première : un gain disparaît,
# un retrait n'est pas déduit, un remboursement part deux fois. On réserve
# donc la ligne AVANT de la lire, jusqu'au commit.
#
# Règles pour ne jamais se bloquer mutuellement :
#   1. toujours dans cet ordre : demande (retrait, preuve, signalement,
#      remboursement, paiement), puis campagne, puis compte ;
#   2. plusieurs campagnes ou comptes : par identifiant croissant ;
#   3. lire ce qui décide (déjà payé, déjà traité, solde) APRÈS le verrou.
#
# populate_existing() est indispensable : sans lui, un objet déjà chargé
# (current_user par exemple) garde son ancien solde malgré le verrou.
# Tant qu'une ligne est réservée, les push partent avec push_async=True : un
# serveur de push lent ne doit pas faire attendre les autres.
# key_share=True laisse passer les insertions qui ne font que référencer la
# ligne (une notification pour ce compte, un clic sur cette campagne).
# =========================================================================
def verrouiller(modele, identifiant):
    """Réserve une ligne et la relit. Retourne l'objet, ou None."""
    return (
        db.session.query(modele)
        .filter(modele.id == identifiant)
        .populate_existing()
        .with_for_update(key_share=True)
        .first()
    )


def verrouiller_campagne(campaign_id):
    return verrouiller(Campaign, campaign_id)


def verrouiller_compte(user_id):
    return verrouiller(User, user_id)


def verrouiller_comptes(user_ids):
    """Réserve plusieurs comptes, par identifiant croissant."""
    return {i: verrouiller_compte(i) for i in sorted({i for i in user_ids if i is not None})}


def recompense_pour(camp, config):
    """Montant reversé au partageur pour un clic, selon le type de contenu.

    🆕 Si la campagne a déjà une récompense VERROUILLÉE (camp.reward_per_click_locked,
    remplie au moment du paiement — voir appliquer_paiement_confirme et
    confirmer_paiement_wallet), on l'utilise TOUJOURS en priorité : une
    campagne déjà payée ne doit plus jamais être affectée par un changement
    de tarifs admin après coup.

    Si la campagne n'est pas encore payée (valeur encore None), on retombe
    sur le calcul en direct à partir de SystemConfig — comportement normal
    pour une campagne qui n'a pas encore démarré.

    Option B (multi-statuts) : le partageur doit publier TOUTES les photos
    de la campagne comme des statuts séparés pour respecter son engagement —
    il est donc rémunéré proportionnellement au nombre de photos qu'il doit
    publier, jamais d'un montant fixe déconnecté du nombre réel de statuts.
    reward_per_click_photo représente un montant PAR PHOTO (base),
    automatiquement multiplié par le nombre de photos de cette campagne
    précise — exactement le même principe que cost_per_click_photo côté
    annonceur (voir nouvelle_campagne / resoumettre_campagne).
    """
    if camp.reward_per_click_locked is not None:
        return camp.reward_per_click_locked

    if camp.media_type == "video":
        return config.reward_per_click_video or 0.0
    if camp.media_type == "photo":
        nombre_photos = len(camp.media_files.split(",")) if camp.media_files else 1
        return (config.reward_per_click_photo or 0.0) * nombre_photos
    return config.reward_per_click_text or 0.0

def montant_en_attente_validation(user):
    """Montant total des clics valides déjà obtenus par ce partageur, mais
    pas encore crédités à son portefeuille retirable, car la preuve de fin
    de journée du jour concerné n'a pas encore été validée par un admin.

    Additionne, pour tous les partages de l'utilisateur, les clics payables
    non encore rémunérés (rewarded_at IS NULL), valorisés avec
    recompense_pour() : exactement le même calcul que celui utilisé au
    moment du crédit réel (vidéo / photo × nombre de photos / texte). Le
    montant affiché correspond donc à ce que le partageur recevra vraiment.
    """
    config = SystemConfig.get_config()

    # 1. Nombre de clics en attente, par campagne
    lignes = (
        db.session.query(
            CampaignShare.campaign_id,
            func.count(CampaignClick.id)
        )
        .join(CampaignShare, CampaignShare.id == CampaignClick.campaign_share_id)
        .filter(
            CampaignShare.sharer_id == user.id,
            CampaignClick.is_paid.is_(True),
            CampaignClick.rewarded_at.is_(None),
        )
        .group_by(CampaignShare.campaign_id)
        .all()
    )
    if not lignes:
        return 0.0

    # 2. Chargement des campagnes concernées (une seule requête) pour que
    # recompense_pour() connaisse le type de média et le nombre de photos.
    clics_par_campagne = {campaign_id: nb for campaign_id, nb in lignes}
    campagnes = Campaign.query.filter(Campaign.id.in_(list(clics_par_campagne))).all()

    total = 0.0
    for camp in campagnes:
        total += recompense_pour(camp, config) * clics_par_campagne.get(camp.id, 0)

    return total





def preuve_jour_validee(campaign_share_id, day_number):
    """Les deux preuves (début + fin) de ce jour sont-elles validées ?"""
    validees = (
        CampaignShareProof.query
        .filter(
            CampaignShareProof.campaign_share_id == campaign_share_id,
            CampaignShareProof.day_number == day_number,
            CampaignShareProof.status == "validee",
        )
        .count()
    )
    return validees >= 2




def enregistrer_clic(share, camp, link_type):
    """Enregistre un clic. Le clic est marqué payable ou non selon les
    garde-fous anti-fraude, mais l'argent n'est versé qu'après validation,
    par un admin, des preuves (captures d'écran) du jour de diffusion
    concerné — voir crediter_clics_du_jour(). Sauf si l'exigence de preuve
    est désactivée globalement (SystemConfig.exiger_preuve_partage), auquel
    cas le crédit est immédiat.
    Ne lève jamais : le visiteur doit être redirigé quoi qu'il arrive, un
    incident de journalisation ne doit pas casser le parcours du client final.
    """
    try:
        # Un visiteur ne doit jamais rester bloqué derrière un verrou : passé
        # ce délai, le clic est abandonné et il est redirigé normalement.
        if db.engine.dialect.name == "postgresql":
            db.session.execute(db.text("SET LOCAL lock_timeout = '8s'"))
        # Les clics d'une même campagne passent un par un : compteurs, quota,
        # plafonds et doublons sont lus une fois la campagne réservée.
        camp = verrouiller_campagne(camp.id)
        db.session.refresh(share)
        config = db.session.query(SystemConfig).populate_existing().first() or SystemConfig.get_config()
        # Le quota du jour doit être recalculé avant toute décision
        if camp.is_active and camp.paid and camp.validated:
            camp.verifier_et_reset_quota_journalier()

        # 🆕 [GRÂCE] Le quota était-il déjà atteint AVANT ce clic ? Si oui et
        # que le clic est tout de même payable, c'est un clic du délai de grâce.
        quota_deja_atteint = camp.quota_du_jour_atteint()

        ip = ip_client()
        user_agent = (request.headers.get("User-Agent") or "")[:255]
        payable, motif = evaluer_clic(share, camp, ip, user_agent, config)
        jour = camp.jour_diffusion_campagne()
        click = CampaignClick(
            campaign_share_id=share.id,
            link_type=link_type,
            ip=ip or None,
            user_agent=user_agent,
            is_paid=payable,
            rejection_reason=motif,
            day_number=jour,
        )
        db.session.add(click)
        db.session.flush()  # pour disposer de click.id
        if payable:
            camp.whatsapp_views = (camp.whatsapp_views or 0) + 1
            camp.views_today = (camp.views_today or 0) + 1

            # 🆕 [GRÂCE] Trace des clics payés après l'atteinte du quota (audit/litiges)
            if quota_deja_atteint:
                logger.info(
                    "[GRACE QUOTA] Clic payé après quota — campagne=%d partage=%d (%d/%d aujourd'hui)",
                    camp.id, share.id, camp.views_today, camp.quota_effectif_du_jour()
                )

            # 🆕 Crédit immédiat si l'exigence de preuve est désactivée
            # globalement, OU si la preuve du jour est déjà validée (clic
            # tardif après validation admin).
            if not config.exiger_preuve_partage or preuve_jour_validee(share.id, jour):
                sharer = verrouiller_compte(share.sharer_id)
                recompense = recompense_pour(camp, config)
                if sharer and recompense > 0:
                    sharer.wallet_balance = (sharer.wallet_balance or 0.0) + recompense
                    db.session.add(WalletTransaction(
                        user_id=sharer.id,
                        amount=recompense,
                        balance_after=sharer.wallet_balance,
                        transaction_type="click_reward",
                        campaign_click_id=click.id,
                        description=(
                            f"Clic généré sur la campagne #{camp.id} (jour {jour}) "
                            f"({camp.promotion_detail or camp.promotion_type})"
                        ),
                    ))
                    click.rewarded_at = datetime.utcnow()

            # Le quota du jour vient peut-être d'être atteint avec ce clic
            if camp.quota_du_jour_atteint():
                camp.daily_quota_paused = True
                # 🆕 [GRÂCE] Départ du délai de grâce (sans effet s'il est déjà lancé)
                camp.marquer_quota_atteint()
                # 🆕 [GRÂCE] Alerte envoyée UNE SEULE FOIS par jour : les clics de
                # la période de grâce repassent ici et ne doivent pas la relancer.
                if not camp.daily_quota_alert_sent:
                    _notifier_partageurs_quota_atteint(camp)
            elif camp.prealerte_quota_due():
                # 🆕 [PRÉ-ALERTE] Seuil de ~80 % franchi, quota pas encore atteint.
                # Envoyée une seule fois par jour (drapeau quota_prealerte_envoyee).
                _notifier_partageurs_prealerte_quota(camp)

            # Objectif global de la campagne atteint → diffusion terminée
            if camp.target_whatsapp_views and camp.whatsapp_views >= camp.target_whatsapp_views:
                camp.is_active = False
                camp.status = "terminee"
        elif motif == MOTIF_QUOTA_JOUR:
            camp.daily_quota_paused = True
            if not camp.daily_quota_alert_sent:
                _notifier_partageurs_quota_atteint(camp)
        elif motif in (MOTIF_AUTO_CLIC, MOTIF_PLAFOND_PARTAGE, MOTIF_PLAFOND_IP,
                       MOTIF_PLAFOND_OBJECTIF, MOTIF_EXCLU):
            # Motifs qui traduisent un comportement anormal, pas un simple
            # doublon : on les journalise pour pouvoir enquêter.
            logger.warning(
                "[ANTI-FRAUDE] Clic non rémunéré (%s) — partage=%d campagne=%d ip=%s",
                motif, share.id, camp.id, ip or "inconnue"
            )

        # 🆕 [PROLONGATION] Si la campagne vient d'entrer en dépassement de
        # durée sans avoir atteint son objectif, on informe l'annonceur —
        # une seule fois par campagne (jamais réinitialisé, contrairement
        # aux drapeaux journaliers du quota).
        if not camp.prolongation_notifiee and campagne_en_prolongation(camp):
            camp.prolongation_notifiee = True
            annonceur = db.session.get(User, camp.user_id)
            if annonceur:
                nom_campagne = html.unescape(camp.promotion_detail or camp.promotion_type or f"#{camp.id}")
                objectif = f"{camp.target_whatsapp_views:,.0f}".replace(",", " ")
                envoyer_notification(
                    annonceur,
                    "Diffusion prolongée automatiquement",
                    (
                        f"La durée prévue de {camp.duration_days} jour(s) pour votre campagne "
                        f"« {nom_campagne} » est dépassée, mais l'objectif de "
                        f"{objectif} clics n'est pas encore atteint "
                        f"({camp.whatsapp_views} pour l'instant). Pour vous garantir le nombre de "
                        f"clics que vous avez payé, la diffusion continue automatiquement, sans "
                        f"frais supplémentaire de notre part."
                    ),
                    category="info",
                    link=url_for("campagne_partageurs", campaign_id=camp.id),
                    push_async=True,
                )

        db.session.commit()
    except Exception as e:
        logger.error(
            "Erreur enregistrement clic %s (partage %s) : %s",
            link_type, getattr(share, "id", "?"), e
        )
        db.session.rollback()


def preuve_jour_validee(campaign_share_id, day_number):
    """La preuve de fin de journée de ce jour est-elle validée ?

    Une seule preuve est désormais exigée par jour (la capture de fin de
    journée) : sa validation par un admin suffit à autoriser le crédit des
    clics de ce jour au portefeuille retirable du partageur.
    """
    validee = (
        CampaignShareProof.query
        .filter(
            CampaignShareProof.campaign_share_id == campaign_share_id,
            CampaignShareProof.day_number == day_number,
            CampaignShareProof.status == "validee",
        )
        .first()
    )
    return validee is not None


@app.route("/partageur/preuve/<int:share_id>/<int:day_number>", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def envoyer_preuve_partage(share_id, day_number):
    """Envoi de la capture de fin de journée, pour un jour de diffusion précis.

    Une seule preuve est désormais exigée par jour (fin de journée). Le
    partageur peut encore régulariser un jour passé tant qu'il reste dans la
    fenêtre de rattrapage (Campaign.FENETRE_RATTRAPAGE_HEURES après la fin de
    ce jour) ; passé ce délai, les clics de ce jour sont définitivement perdus
    et l'envoi est refusé.
    """
    if current_user.role != "partageur":
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    share = CampaignShare.query.filter_by(id=share_id, sharer_id=current_user.id).first()
    if not share:
        abort(404)

    camp = share.campaign
    if not (camp.is_active and camp.paid and camp.validated):
        flash("Cette campagne n'est plus active.", "warning")
        return redirect(url_for("dashboard_partageur"))

    jour_courant = camp.jour_diffusion_campagne()

    # Le jour visé doit être un jour déjà entamé de cette campagne (jamais un
    # jour futur), et encore dans sa fenêtre de rattrapage.
    if day_number < 1 or day_number > jour_courant:
        flash("Jour de diffusion invalide.", "danger")
        return redirect(url_for("dashboard_partageur"))

    if not camp.jour_encore_reclamable(day_number):
        flash(
            f"Le délai pour envoyer la preuve du jour {day_number} est dépassé "
            f"({camp.FENETRE_RATTRAPAGE_HEURES}h après la fin de ce jour). "
            f"Les clics de ce jour sont malheureusement perdus.",
            "danger"
        )
        return redirect(url_for("dashboard_partageur"))

    fichier = request.files.get("preuve")
    if not fichier or not fichier.filename:
        flash("Veuillez sélectionner une capture d'écran.", "danger")
        return redirect(url_for("dashboard_partageur"))

    ok, err = valider_image(fichier)
    if not ok:
        flash(f"Image refusée : {err}", "danger")
        return redirect(url_for("dashboard_partageur"))

    filename = generer_nom_unique(fichier.filename)
    path = os.path.join(current_app.config["UPLOAD_FOLDER"], filename)
    fichier.save(path)
    enregistrer_upload(filename, current_user.id, kind="preuve_partage")

    preuve = CampaignShareProof.query.filter_by(
        campaign_share_id=share.id, day_number=day_number, proof_type="fin"
    ).first()

    if preuve and preuve.status == "validee":
        flash("Cette preuve a déjà été validée, impossible de la remplacer.", "warning")
        return redirect(url_for("dashboard_partageur"))

    if preuve:
        # Renvoi après rejet : on écrase l'ancien fichier et on repasse en attente
        preuve.filename = filename
        preuve.status = "en_attente"
        preuve.submitted_at = datetime.utcnow()
        preuve.reviewed_at = None
        preuve.reviewed_by_id = None
        preuve.rejection_reason = None
    else:
        preuve = CampaignShareProof(
            campaign_share_id=share.id,
            day_number=day_number,
            proof_type="fin",
            filename=filename,
        )
        db.session.add(preuve)

    db.session.commit()
    flash(f"Preuve du jour {day_number} envoyée, en attente de validation.", "success")
    return redirect(url_for("dashboard_partageur"))


def crediter_clics_du_jour(share, day_number):
    """Verse la récompense de tous les clics payables et non encore
    rémunérés de ce partage, pour ce jour de diffusion. Appelée uniquement
    quand la preuve de fin de journée de ce jour vient d'être validée.
    Retourne (nombre_de_clics_credites, montant_total_verse).
    """
    # Campagne puis compte réservés avant de lire les clics : un clic en train
    # d'arriver est soit déjà enregistré, soit verra la preuve validée.
    camp = verrouiller_campagne(share.campaign_id)
    sharer = verrouiller_compte(share.sharer_id)
    config = SystemConfig.get_config()
    clics = (
        CampaignClick.query
        .filter(
            CampaignClick.campaign_share_id == share.id,
            CampaignClick.day_number == day_number,
            CampaignClick.is_paid.is_(True),
            CampaignClick.rewarded_at.is_(None),
        )
        .all()
    )
    if not clics:
        return 0, 0.0

    maintenant = datetime.utcnow()
    total = 0.0

    for click in clics:
        recompense = recompense_pour(camp, config)
        if sharer and recompense > 0:
            sharer.wallet_balance = (sharer.wallet_balance or 0.0) + recompense
            db.session.add(WalletTransaction(
                user_id=sharer.id,
                amount=recompense,
                balance_after=sharer.wallet_balance,
                transaction_type="click_reward",
                campaign_click_id=click.id,
                description=(
                    f"Clic généré sur la campagne #{camp.id} (jour {day_number}) "
                    f"({camp.promotion_detail or camp.promotion_type})"
                ),
            ))
            total += recompense
        click.rewarded_at = maintenant

    return len(clics), total

def crediter_tous_les_clics_en_attente():
    """Crédite immédiatement TOUS les clics payables encore en attente de
    preuve (rewarded_at IS NULL), toutes campagnes et tous partages confondus.

    Appelée uniquement lors du basculement de l'exigence de preuve de ON vers
    OFF : ces clics étaient bloqués en attendant une preuve qui n'est
    désormais plus requise — ils ne doivent jamais rester bloqués
    indéfiniment (voir toggle_preuve_partage()).

    Retourne (nombre_de_clics_credites, montant_total_verse).
    """
    config = SystemConfig.get_config()
    en_attente = db.session.query(CampaignClick).filter(
        CampaignClick.is_paid.is_(True),
        CampaignClick.rewarded_at.is_(None),
    )
    # Attend la fin des clics en cours (chacun réserve sa campagne), puis
    # réserve les comptes concernés.
    db.session.query(Campaign.id).filter(Campaign.paid.is_(True)).order_by(Campaign.id).with_for_update(key_share=True).all()
    clics = en_attente.order_by(CampaignClick.id).all()
    if not clics:
        return 0, 0.0
    verrouiller_comptes(
        sharer_id for (sharer_id,) in db.session.query(CampaignShare.sharer_id).distinct().filter(
            CampaignShare.id.in_(en_attente.with_entities(CampaignClick.campaign_share_id)))
    )

    maintenant = datetime.utcnow()
    total = 0.0
    nb = 0
    shares_cache = {}

    for click in clics:
        share = shares_cache.get(click.campaign_share_id)
        if share is None:
            share = db.session.get(CampaignShare, click.campaign_share_id)
            shares_cache[click.campaign_share_id] = share
        if not share:
            click.rewarded_at = maintenant  # évite de re-scanner ce clic orphelin indéfiniment
            continue

        camp = share.campaign
        sharer = db.session.get(User, share.sharer_id)
        recompense = recompense_pour(camp, config)
        if sharer and recompense > 0:
            sharer.wallet_balance = (sharer.wallet_balance or 0.0) + recompense
            db.session.add(WalletTransaction(
                user_id=sharer.id,
                amount=recompense,
                balance_after=sharer.wallet_balance,
                transaction_type="click_reward",
                campaign_click_id=click.id,
                description=(
                    f"Clic généré sur la campagne #{camp.id} (jour {click.day_number}) "
                    f"Crédité automatiquement suite à la désactivation de l'exigence de preuve"
                ),
            ))
            total += recompense
            nb += 1
        click.rewarded_at = maintenant

    return nb, total


@app.route("/admin/preuve/<int:proof_id>/<decision>", methods=["POST"])
@login_required
def valider_preuve_partage(proof_id, decision):
    verifier_droits_admin("valider_preuves_partage")

    if decision not in ("valider", "rejeter"):
        abort(404)

    preuve = verrouiller(CampaignShareProof, proof_id) or abort(404)

    if preuve.status != "en_attente":
        flash("Cette preuve a déjà été traitée.", "warning")
        return redirect(url_for("admin_preuves_partage"))

    preuve.reviewed_at = datetime.utcnow()
    preuve.reviewed_by_id = current_user.id

    share = db.session.get(CampaignShare, preuve.campaign_share_id)
    camp = share.campaign if share else None

    if decision == "valider":
        # Réservée avant d'écrire le statut : voir crediter_clics_du_jour.
        if share:
            verrouiller_campagne(share.campaign_id)
        preuve.status = "validee"

        # Une seule preuve est désormais exigée par jour : sa validation
        # déclenche systématiquement le crédit des clics de ce jour.
        nb, montant = crediter_clics_du_jour(share, preuve.day_number)
        db.session.commit()

        # 🆕 Notification verte au partageur : ses clics de ce jour précis
        # viennent d'être ajoutés à son portefeuille disponible au retrait.
        if share:
            nom_campagne = camp.promotion_detail or camp.promotion_type if camp else "campagne"
            partageur = db.session.get(User, share.sharer_id)
            if partageur:
                envoyer_notification(
                    partageur,
                    f"Clics du jour {preuve.day_number} validés",
                    (
                        f"Votre preuve du jour {preuve.day_number} pour la campagne "
                        f"« {nom_campagne} » a été validée. {nb} clic(s) pour {montant:.0f} FCFA "
                        f"ont été ajoutés à votre portefeuille disponible."
                    ),
                    category="success",
                    link=url_for("mes_retraits"),
                )
            db.session.commit()

        flash(f"Preuve validée. {nb} clic(s) crédité(s) pour {montant:.0f} FCFA.", "success")
    else:
        motif = request.form.get("motif", "").strip()
        preuve.status = "rejetee"
        preuve.rejection_reason = bleach.clean(motif) if motif else "Non conforme"
        db.session.commit()

        # 🆕 Le partageur doit être averti du rejet pour pouvoir renvoyer une
        # preuve avant l'expiration de la fenêtre de rattrapage, sans quoi il
        # perdrait ses clics du jour sans même en être informé.
        if share:
            delai = camp.FENETRE_RATTRAPAGE_HEURES if camp else 48
            partageur = db.session.get(User, share.sharer_id)
            if partageur:
                envoyer_notification(
                    partageur,
                    f"Preuve du jour {preuve.day_number} rejetée",
                    (
                        f"Votre preuve du jour {preuve.day_number} a été rejetée. "
                        f"Motif : {preuve.rejection_reason}. Veuillez en renvoyer une nouvelle "
                        f"avant l'expiration du délai de {delai}h après la fin de ce jour, "
                        f"sinon les clics de cette journée seront définitivement perdus."
                    ),
                    category="warning",
                    link=url_for("dashboard_partageur"),
                )
            db.session.commit()

        flash("Preuve rejetée. Le partageur devra en renvoyer une nouvelle.", "warning")

    return redirect(url_for("admin_preuves_partage"))


@app.route("/admin/preuves_partage")
@login_required
def admin_preuves_partage():
    verifier_droits_admin("valider_preuves_partage")

    campaign_id = request.args.get("campaign_id", type=int)

    query = CampaignShareProof.query.filter_by(status="en_attente")
    if campaign_id:
        query = query.join(CampaignShare).filter(CampaignShare.campaign_id == campaign_id)

    preuves = query.order_by(CampaignShareProof.submitted_at.asc()).all()

    camp_filtree = db.session.get(Campaign, campaign_id) if campaign_id else None

    # =====================================================================
    # 🆕 Nombre de clics payables du jour, pour chaque preuve — affiché
    # directement à côté de la capture d'écran, pour que l'admin puisse
    # comparer en un coup d'œil "nombre de vues déclarées sur le statut" vs
    # "nombre de clics obtenus" sans naviguer vers une autre page.
    # =====================================================================
    for preuve in preuves:
        preuve.nb_clics_payables_jour = (
            CampaignClick.query
            .filter(
                CampaignClick.campaign_share_id == preuve.campaign_share_id,
                CampaignClick.day_number == preuve.day_number,
                CampaignClick.is_paid.is_(True),
            )
            .count()
        )

    return render_template("preuves_partage.html", preuves=preuves, camp_filtree=camp_filtree)




# =========================================================================
# 🆕 CONVERSION DU NUMÉRO POUR LES LIENS wa.me
#
# De nombreux comptes WhatsApp vérifiés avant la réforme de numérotation du
# Bénin (30 novembre 2024) restent indexés par WhatsApp sous l'ANCIEN format
# (sans le "01" inséré après l'indicatif +229). Un lien wa.me construit avec
# le nouveau format complet (+22901XXXXXXXX) échoue alors avec "Ce numéro
# n'est pas sur WhatsApp", même si le compte existe bel et bien.
#
# Cette fonction ne modifie JAMAIS ce qui est stocké en base (qui reste au
# nouveau format officiel, seul valide pour les SMS/appels réseau) — elle ne
# sert qu'à construire le numéro tel que wa.me doit le recevoir.
# =========================================================================
# Domaines qui mènent à WhatsApp : un tel lien dans le champ « Site web »
# ferait apparaître deux liens identiques dans le statut du partageur.
DOMAINES_WHATSAPP = ("wa.me", "whatsapp.com", "whatsapp.net", "wa.link")


def est_lien_whatsapp(url):
    hote = (urllib.parse.urlparse(url or "").hostname or "").lower()
    return any(hote == d or hote.endswith("." + d) for d in DOMAINES_WHATSAPP)


def site_web_reel(camp):
    """Le site web de la campagne, s'il en est vraiment un (pas un lien WhatsApp)."""
    return camp.website_url if camp.website_url and not est_lien_whatsapp(camp.website_url) else None


def lien_whatsapp(numero, message=""):
    """Lien wa.me vers un numéro stocké en base, message pré-rempli facultatif.
    Même conversion que partout ailleurs (numero_pour_wa_me)."""
    chiffres = numero_pour_wa_me(numero)
    if not chiffres:
        return None
    lien = f"https://wa.me/{chiffres}"
    return lien + "?text=" + urllib.parse.quote(message) if message else lien


app.jinja_env.globals["lien_whatsapp"] = lien_whatsapp


def nom_affiche(user):
    """Nom utilisé pour saluer quelqu'un : l'entreprise d'un annonceur, le
    pseudo d'un partageur."""
    if user.role == "annonceur" and user.company_name:
        return user.company_name
    return user.pseudo or (user.email or "").split("@")[0]


def salutation_whatsapp(user):
    return f"Bonjour {nom_affiche(user)},\n\n"


app.jinja_env.globals["nom_affiche"] = nom_affiche
app.jinja_env.globals["salutation_whatsapp"] = salutation_whatsapp


def numero_pour_wa_me(numero, garder_01=False):
    """Retire le "01" du numéro stocké (+22901XXXXXXXX -> 229XXXXXXXX),
    pour contourner le décalage entre la réforme de numérotation béninoise
    et l'indexation interne des comptes WhatsApp créés avant celle-ci.

    garder_01=True : ne retire rien, pour les comptes dont WhatsApp a
    indexé le numéro AVEC le "01" (nouveau format) — voir
    Campaign.whatsapp_garder_01.
    """
    chiffres = re.sub(r"[^0-9]", "", numero or "")
    if not garder_01 and chiffres.startswith("22901"):
        chiffres = "229" + chiffres[5:]
    return chiffres


@app.route("/t/<token>/whatsapp")
def tracking_redirect_whatsapp(token):
    """Redirige le visiteur vers la conversation WhatsApp de l'annonceur."""
    share = CampaignShare.query.filter_by(tracking_token=token).first()
    if not share:
        abort(404)
    camp = share.campaign
    if not camp or not camp.whatsapp_number:
        abort(404)

    numero = numero_pour_wa_me(camp.whatsapp_number, garder_01=camp.whatsapp_garder_01)

    # bleach a transformé & en &amp; à la création : on remet le vrai texte
    nom_offre = html.unescape(camp.promotion_detail or camp.promotion_type or "votre offre")
    pseudo_partageur = share.sharer.nom_pour_les_autres() if share.sharer else "inconnu"

    message = (
        "Bonjour,\n"
        "Je vous contacte suite à votre publicité vue sur Pubwek.\n\n"
        f"Campagne : n°{camp.id}\n"
        f"Produit / service : {nom_offre}\n"
        f"Partageur : {pseudo_partageur}\n\n"
        "Je suis intéressé(e), pouvez-vous me donner plus d'informations ?"
    )
    lien_final = f"https://wa.me/{numero}?text={urllib.parse.quote(message)}"

    enregistrer_clic(share, camp, "whatsapp")
    return redirect(lien_final)


# =========================================================================
# 🆕 ALERTES PROGRESSIVES — RAPPEL DE PREUVE AVANT EXPIRATION
#
# Nombre d'heures avant l'expiration du délai de rattrapage (48h, voir
# Campaign.FENETRE_RATTRAPAGE_HEURES) à partir duquel un rappel urgent est
# envoyé au partageur, s'il n'a pas encore soumis (ou vu validée) sa preuve
# de fin de journée pour ce jour précis.
# =========================================================================
URGENCE_SEUIL_HEURES = 24


def relancer_rappels_preuves():
    """Parcourt toutes les campagnes actives et alerte les partageurs dont la
    deadline de preuve approche (moins de URGENCE_SEUIL_HEURES restantes),
    sans preuve envoyée ou validée pour le jour concerné. Chaque rappel n'est
    envoyé qu'une seule fois par jour, grâce à
    CampaignShare.jours_rappel_urgent_envoyes.

    Doit être appelée dans un contexte d'application. Utilise un chemin
    relatif codé en dur plutôt que url_for() : cette fonction tourne hors
    contexte de requête HTTP (tâche de fond), où url_for() n'est pas fiable.
    """
    config = SystemConfig.get_config()
    if not config.exiger_preuve_partage:
        return  # 🆕 La preuve n'est plus exigée : rien à rappeler

    campagnes_actives = Campaign.query.filter_by(is_active=True, paid=True, validated=True).all()
    total_alertes = 0

    for camp in campagnes_actives:
        shares = CampaignShare.query.filter_by(campaign_id=camp.id).all()
        for share in shares:
            jours = etats_preuves_partage(share, camp)
            for item in jours:
                if item["statut"] not in ("a_envoyer", "rejetee"):
                    continue
                if not item["reclamable"]:
                    continue
                if item["heures_restantes"] > URGENCE_SEUIL_HEURES:
                    continue
                if share.rappel_urgent_deja_envoye(item["jour"]):
                    continue

                partageur = db.session.get(User, share.sharer_id)
                if partageur:
                    envoyer_notification(
                        partageur,
                        f"⏰ Dernière chance pour le jour {item['jour']} !",
                        (
                            f"Il vous reste environ {item['heures_restantes']}h pour envoyer votre "
                            f"capture de fin de journée du jour {item['jour']} sur la campagne "
                            f"« {camp.promotion_detail or camp.promotion_type} ». Passé ce délai, "
                            f"les clics de cette journée seront définitivement perdus."
                        ),
                        category="danger",
                        link=f"/partageur/instructions_partage/{camp.id}",
                    )
                    share.marquer_rappel_urgent_envoye(item["jour"])
                    total_alertes += 1

    if total_alertes:
        try:
            db.session.commit()
            logger.info("[RAPPEL PREUVE] %d alerte(s) urgente(s) envoyée(s).", total_alertes)
        except Exception as e:
            db.session.rollback()
            logger.error("Erreur envoi rappels preuves : %s", e)



# Heures (heure du Bénin) pendant lesquelles aucun rappel de republication
# n'est envoyé : un statut qui expire à 2h du matin est signalé à 7h.
HEURE_DEBUT_RAPPELS = 7
HEURE_FIN_RAPPELS = 22


def relancer_rappels_republication(maintenant=None):
    """Prévient chaque partageur au moment où son statut WhatsApp expire,
    24 heures après sa dernière publication connue (partage initial ou
    dernière republication confirmée), pour qu'il le republie.

    Un seul rappel par expiration (dernier_rappel_expiration_le), jamais la
    nuit, et jamais le jour où le quota de la campagne est atteint : ce
    jour-là, on vient justement de demander au partageur de retirer son statut.

    Doit être appelée dans un contexte d'application.
    """
    maintenant = maintenant or datetime.utcnow()
    heure_benin = _en_heure_benin(maintenant).hour
    if not (HEURE_DEBUT_RAPPELS <= heure_benin < HEURE_FIN_RAPPELS):
        return 0

    campagnes_actives = Campaign.query.filter_by(
        is_active=True, paid=True, validated=True, shared_to_partageurs=True
    ).all()
    total_rappels = 0

    for camp in campagnes_actives:
        if camp.target_whatsapp_views and (camp.whatsapp_views or 0) >= camp.target_whatsapp_views:
            continue
        if camp.quota_en_pause():
            continue

        nom_campagne = html.unescape(camp.promotion_detail or camp.promotion_type or f"#{camp.id}")
        for share in CampaignShare.query.filter_by(campaign_id=camp.id, exclu=False).all():
            expire_le = share.statut_expire_le()
            if not expire_le or maintenant < expire_le:
                continue
            if share.dernier_rappel_expiration_le and share.dernier_rappel_expiration_le >= expire_le:
                continue

            partageur = db.session.get(User, share.sharer_id)
            if not partageur or partageur.is_disabled:
                continue

            envoyer_notification(
                partageur,
                "Votre statut WhatsApp a expiré",
                (
                    f"Votre statut pour la campagne « {nom_campagne} », publié "
                    f"{jour_et_heure(share.derniere_publication(), maintenant)}, n'est plus visible "
                    f"(un statut dure 24 heures). Republiez-le pour continuer à recevoir des clics, "
                    f"puis confirmez-le sur la page de la campagne."
                ),
                category="warning",
                # Chemin écrit en dur : url_for() échoue hors requête HTTP.
                link=f"/partageur/instructions_partage/{camp.id}",
                push_async=True,
            )
            share.dernier_rappel_expiration_le = maintenant
            total_rappels += 1

    if total_rappels:
        try:
            db.session.commit()
            logger.info("[RAPPEL REPUBLICATION] %d rappel(s) envoyé(s).", total_rappels)
        except Exception as e:
            db.session.rollback()
            logger.error("Erreur envoi rappels republication : %s", e)
    return total_rappels


def lancer_rappels_republication_periodique(application, intervalle_secondes=600):
    """Lance un thread qui vérifie, toutes les intervalle_secondes, si des
    partageurs doivent recevoir un rappel de republication quotidienne.
    """
    def _boucle():
        while True:
            time.sleep(intervalle_secondes)
            try:
                with application.app_context():
                    relancer_rappels_republication()
            except Exception as e:
                logger.error("Erreur boucle rappels republication : %s", e)
    t = threading.Thread(target=_boucle, daemon=True)
    t.start()



def lancer_rappels_preuves_periodique(application, intervalle_secondes=3600):
    """Lance un thread qui vérifie, toutes les intervalle_secondes, si des
    partageurs doivent recevoir un rappel urgent pour l'envoi de leur preuve
    de fin de journée avant l'expiration du délai de rattrapage.
    """
    def _boucle():
        while True:
            time.sleep(intervalle_secondes)
            try:
                with application.app_context():
                    relancer_rappels_preuves()
            except Exception as e:
                logger.error("Erreur boucle rappels preuves : %s", e)
    t = threading.Thread(target=_boucle, daemon=True)
    t.start()


# =========================================================================
# 🆕 (MISE À JOUR) NOTIFICATION QUOTA ATTEINT — mentionne désormais l'envoi
# de la preuve, ce que l'ancien message omettait complètement.
# =========================================================================
def _notifier_partageurs_quota_atteint(camp):
    """
    Notifie tous les partageurs actifs d'une campagne que le quota de clics du jour
    est atteint, afin qu'ils puissent retirer leur statut WhatsApp.
    Le message annonce le délai de grâce (Campaign.GRACE_QUOTA_MINUTES) pendant
    lequel les clics déjà en route restent rémunérés, dans la limite d'une marge
    partagée entre tous les partageurs de la campagne.
    Le rappel d'envoi de la preuve de fin de journée n'est ajouté que si l'exigence
    de preuve est actuellement activée (SystemConfig.exiger_preuve_partage).
    Les push partent en arrière-plan : le visiteur n'attend pas, et les
    partageurs sont prévenus en parallèle plutôt qu'à la queue leu leu.
    """
    try:
        config = SystemConfig.get_config()
        marge = camp.depassement_max_grace()
        minutes = Campaign.GRACE_QUOTA_MINUTES
        shares = CampaignShare.query.filter_by(campaign_id=camp.id).all()
        lien = url_for("instructions_partage", campaign_id=camp.id)
        for s in shares:
            partageur = db.session.get(User, s.sharer_id)
            if partageur:
                rappel_preuve = (
                    "N'oubliez surtout pas d'envoyer votre capture de fin de journée : "
                    "c'est elle qui permet de faire valider et créditer vos clics du jour. "
                ) if config.exiger_preuve_partage else ""
                envoyer_notification(
                    partageur,
                    "Quota du jour atteint",
                    (
                        f"Les clics prévus aujourd'hui pour la campagne "
                        f"« {camp.promotion_detail or camp.promotion_type} » sont atteints. "
                        f"Retirez votre statut WhatsApp dès que possible. "
                        f"Pendant {minutes} minutes, les clics déjà en route restent rémunérés, "
                        f"dans la limite de {marge} clic(s) au total pour l'ensemble des partageurs "
                        f"de cette campagne ; au-delà, ils ne le sont plus. "
                        f"{rappel_preuve}"
                        f"Demain, pensez à republier votre statut WhatsApp pour continuer à générer des clics sur cette campagne."
                    ),
                    category="warning",
                    link=lien,
                    push_async=True,
                )
        camp.daily_quota_alert_sent = True
        logger.info("[QUOTA] Alerte quota mise en file d'envoi pour %d partageur(s) — campagne #%d", len(shares), camp.id)
    except Exception as e:
        logger.error("Erreur notification quota atteint (campagne %d) : %s", camp.id, e)


def _notifier_partageurs_prealerte_quota(camp):
    """Prévient les partageurs que le quota du jour est presque atteint, pour
    qu'ils se préparent à retirer leur statut WhatsApp. Une seule fois par jour
    (drapeau Campaign.quota_prealerte_envoyee). Push en arrière-plan."""
    try:
        # Drapeau posé d'abord : même si l'envoi échoue en cours de route, on ne
        # relance pas la pré-alerte à chaque clic suivant.
        camp.quota_prealerte_envoyee = True

        quota = camp.quota_effectif_du_jour()
        restants = max(0, quota - (camp.views_today or 0))
        nom = camp.promotion_detail or camp.promotion_type
        lien = url_for("instructions_partage", campaign_id=camp.id)
        shares = CampaignShare.query.filter_by(campaign_id=camp.id).all()

        for s in shares:
            partageur = db.session.get(User, s.sharer_id)
            if partageur:
                envoyer_notification(
                    partageur,
                    "Quota du jour bientôt atteint",
                    (
                        f"Les clics prévus aujourd'hui pour la campagne « {nom} » sont presque "
                        f"atteints (il en reste environ {restants}). Préparez-vous à retirer votre "
                        f"statut WhatsApp : vous serez prévenu dès que le quota sera atteint."
                    ),
                    category="warning",
                    link=lien,
                    push_async=True,
                )
        logger.info(
            "[QUOTA] Pré-alerte mise en file d'envoi pour %d partageur(s) — campagne #%d (%d/%d)",
            len(shares), camp.id, camp.views_today or 0, quota
        )
    except Exception as e:
        logger.error("Erreur pré-alerte quota (campagne %d) : %s", camp.id, e)



@app.route("/t/<token>/site")
def tracking_redirect_site(token):
    """Redirige le visiteur vers le site web de l'annonceur."""
    share = CampaignShare.query.filter_by(tracking_token=token).first()
    if not share:
        abort(404)

    camp = share.campaign
    if not camp or not camp.website_url:
        abort(404)

    # Un clic vers le site vaut un clic WhatsApp : même quota, même rémunération
    enregistrer_clic(share, camp, "website")
    return redirect(camp.website_url)

# ==========================================
# 🆕 ROUTE : DEMANDE DE RETRAIT (PARTAGEUR)
# ==========================================
@app.route("/partageur/retrait/demander", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def demander_retrait():
    # 🆕 Ouvert aux partageurs (gains de clics/parrainage) ET aux annonceurs
    # (crédits de remboursement) : les deux partagent le même portefeuille
    # (User.wallet_balance) et le même circuit de retrait manuel.
    if current_user.role not in ("partageur", "annonceur"):
        flash("Accès réservé aux partageurs et annonceurs.", "danger")
        return redirect(url_for("index"))

    # 🆕 Redirection vers le bon tableau de bord selon le rôle, à chaque
    # retour de cette fonction (succès ou erreur).
    dashboard_retour = "dashboard_partageur" if current_user.role == "partageur" else "dashboard_annonceur"

    from models import SystemConfig, WithdrawalRequest, WalletTransaction
    config = SystemConfig.get_config()

    montant_raw = request.form.get("amount")
    payout_channel = request.form.get("payout_channel", "").strip()
    payout_phone = request.form.get("payout_phone", "").strip()

    # 1️⃣ Validation du montant
    try:
        montant = float(montant_raw)
    except (ValueError, TypeError):
        flash("Montant invalide.", "danger")
        return redirect(url_for(dashboard_retour))

    if montant <= 0:
        flash("Le montant du retrait doit être positif.", "danger")
        return redirect(url_for(dashboard_retour))

    if montant < config.minimum_withdrawal_amount:
        flash(f"Le montant minimum de retrait est de {config.minimum_withdrawal_amount:.0f} FCFA.", "warning")
        return redirect(url_for(dashboard_retour))

    # 2️⃣ Validation des coordonnées de réception
    if payout_channel not in ["MTN Mobile Money", "Moov Money", "Celtiis Cash", "Wave"]:
        flash("Moyen de réception invalide.", "danger")
        return redirect(url_for(dashboard_retour))

    if not re.match(r"^\+?[0-9]{7,15}$", payout_phone):
        flash("Numéro de téléphone invalide. Utilisez un format international (ex: +22960000000).", "danger")
        return redirect(url_for(dashboard_retour))

    # 3️⃣ Verrouillage de la ligne utilisateur pour toute la durée de l'opération.
    utilisateur = verrouiller_compte(current_user.id)
    if utilisateur is None:
        flash("Compte introuvable.", "danger")
        return redirect(url_for(dashboard_retour))

    current_balance = utilisateur.wallet_balance or 0.0
    if montant > current_balance:
        flash(f"Solde insuffisant. Votre solde disponible est de {current_balance:.0f} FCFA.", "danger")
        return redirect(url_for(dashboard_retour))

    # 4️⃣ Vérification qu'il n'y a pas déjà une demande en cours (évite le double retrait du même argent)
    demande_en_cours = WithdrawalRequest.query.filter_by(
        user_id=current_user.id, status="pending"
    ).first()
    if demande_en_cours:
        flash("Vous avez déjà une demande de retrait en attente de traitement. Veuillez patienter. ⏳", "warning")
        return redirect(url_for(dashboard_retour))

    try:
        # 5️⃣ Débit immédiat du portefeuille (le montant est "réservé" pour ce retrait)
        utilisateur.wallet_balance = current_balance - montant

        db.session.add(WalletTransaction(
            user_id=current_user.id,
            amount=-montant,
            balance_after=utilisateur.wallet_balance,
            transaction_type="withdrawal",
            description=f"Demande de retrait vers {payout_channel} ({payout_phone})"
        ))

        # 6️⃣ Création de la demande de retrait
        demande = WithdrawalRequest(
            user_id=current_user.id,
            amount=montant,
            status="pending",
            payout_channel=payout_channel,
            payout_phone=payout_phone,
        )
        db.session.add(demande)
        db.session.commit()

        # 7️⃣ Notification aux admins habilités
        notifier_admins_avec_permission(
            "gerer_retraits",
            "Nouvelle demande de retrait",
            f"{current_user.pseudo or current_user.email} demande un retrait de {montant:.0f} FCFA.",
            category="info",
            link=url_for("admin_retraits"),
        )
        db.session.commit()

        logger.info(
            "[RETRAIT] Demande créée par user_id=%d (role=%s), montant=%.2f, id_demande=%d",
            current_user.id, current_user.role, montant, demande.id
        )

        flash(f"Votre demande de retrait de {montant:.0f} FCFA a été envoyée. Elle sera traitée sous peu.", "success")

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur lors de la demande de retrait (user %d) : %s", current_user.id, e)
        flash("Une erreur est survenue lors de votre demande. Réessayez.", "danger")

    return redirect(url_for(dashboard_retour))

# ==========================================
# 🆕 ROUTE ADMIN : LISTE DES DEMANDES DE RETRAIT
# ==========================================
@app.route("/admin/retraits")
@login_required
def admin_retraits():
    verifier_droits_admin("gerer_retraits")

    from models import WithdrawalRequest

    demandes = WithdrawalRequest.query.order_by(WithdrawalRequest.requested_at.desc()).all()

    # On associe manuellement l'utilisateur à chaque demande pour l'affichage
    for d in demandes:
        d.demandeur = db.session.get(User, d.user_id)

    en_attente = [d for d in demandes if d.status == "pending"]
    traitees = [d for d in demandes if d.status != "pending"]
    for d in traitees:
        # Montant crédité sur le portefeuille pour ce remboursement et pas
        # encore annulé : permet de rattraper les remboursements payés deux
        # fois (virement manuel + crédit automatique de l'ancienne version).
        d.credit_portefeuille = credit_remboursement_actif(d) if d.status == "processed" else 0.0

    return render_template(
        "admin_retraits.html",
        en_attente=en_attente,
        traitees=traitees
    )

# ==========================================
# 🆕 ROUTE ADMIN : CONFIRMER UN RETRAIT PAYÉ MANUELLEMENT
# ==========================================
@app.route("/admin/retraits/<int:withdrawal_id>/payer-manuel", methods=["POST"])
@login_required
def confirmer_retrait_manuel(withdrawal_id):
    verifier_droits_admin("gerer_retraits")

    from models import WithdrawalRequest

    # Verrou sur la demande : deux clics rapprochés de l'admin (ou deux workers)
    # pourraient sinon la traiter deux fois — donc rembourser ou payer en double.
    demande = verrouiller(WithdrawalRequest, withdrawal_id)
    if not demande:
        flash("Demande introuvable.", "danger")
        return redirect(url_for("admin_retraits"))

    if demande.status != "pending":
        flash("Cette demande a déjà été traitée.", "warning")
        return redirect(url_for("admin_retraits"))

    # 🆕 Preuve de paiement OBLIGATOIRE — capture d'écran du virement effectué
    proof_file = request.files.get("proof_file")
    if not proof_file or not proof_file.filename:
        flash("Une preuve de paiement (capture d'écran) est obligatoire pour confirmer un retrait manuel.", "danger")
        return redirect(url_for("admin_retraits"))

    ok, err = valider_image(proof_file)
    if not ok:
        flash(f"Preuve refusée : {err}", "danger")
        return redirect(url_for("admin_retraits"))

    try:
        filename = generer_nom_unique(proof_file.filename)
        path = os.path.join(current_app.config["UPLOAD_FOLDER"], filename)
        proof_file.save(path)

        demande.status = "paid"
        demande.payment_method = "manual"
        demande.proof_file = filename
        demande.processed_by = current_user.id
        demande.processed_at = datetime.utcnow()

        db.session.commit()

        # Notification au partageur
        beneficiaire = db.session.get(User, demande.user_id)
        if beneficiaire:
            envoyer_notification(
                beneficiaire,
                "Retrait effectué",
                (
                    f"Votre retrait de {demande.amount:.0f} FCFA a été crédité sur votre "
                    f"{demande.payout_channel} ({demande.payout_phone}). Merci pour vos efforts sur Pubwek !"
                ),
                category="success",
                link=url_for("mes_retraits"),
            )
        db.session.commit()

        logger.info(
            "[RETRAIT] Demande #%d payée manuellement par admin id=%d",
            demande.id, current_user.id
        )
        flash("Retrait confirmé et preuve enregistrée. Le partageur a été notifié.", "success")

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur confirmation retrait manuel #%d : %s", withdrawal_id, e)
        flash("Une erreur est survenue. Réessayez.", "danger")

    return redirect(url_for("admin_retraits"))




# ==========================================
# 🆕 ROUTE ADMIN : REFUSER UNE DEMANDE DE RETRAIT
# ==========================================
@app.route("/admin/retraits/<int:withdrawal_id>/refuser", methods=["POST"])
@login_required
def refuser_retrait(withdrawal_id):
    verifier_droits_admin("gerer_retraits")

    from models import WithdrawalRequest, WalletTransaction

    # Verrou sur la demande : deux clics rapprochés de l'admin (ou deux workers)
    # pourraient sinon la traiter deux fois — donc rembourser ou payer en double.
    demande = verrouiller(WithdrawalRequest, withdrawal_id)
    if not demande:
        flash("Demande introuvable.", "danger")
        return redirect(url_for("admin_retraits"))

    if demande.status != "pending":
        flash("Cette demande a déjà été traitée.", "warning")
        return redirect(url_for("admin_retraits"))

    motif = request.form.get("admin_note", "").strip()
    if not motif:
        flash("Veuillez indiquer un motif de refus.", "warning")
        return redirect(url_for("admin_retraits"))

    try:
        # 🆕 Recrédit intégral du portefeuille du partageur
        partageur = verrouiller_compte(demande.user_id)
        if partageur:
            partageur.wallet_balance = (partageur.wallet_balance or 0.0) + demande.amount
            db.session.add(WalletTransaction(
                user_id=partageur.id,
                amount=demande.amount,
                balance_after=partageur.wallet_balance,
                transaction_type="withdrawal_refund",
                description=f"Remboursement suite au refus de la demande de retrait #{demande.id}"
            ))

        demande.status = "rejected"
        demande.admin_note = bleach.clean(motif)
        demande.processed_by = current_user.id
        demande.processed_at = datetime.utcnow()

        db.session.commit()

        if partageur:
            envoyer_notification(
                partageur,
                "Demande de retrait refusée",
                f"Votre demande de retrait de {demande.amount:.0f} FCFA a été refusée. Motif : {motif}. Le montant a été recrédité sur votre portefeuille.",
                category="warning",
                link=url_for("mes_retraits"),
            )
        db.session.commit()

        logger.info("[RETRAIT] Demande #%d refusée par admin id=%d", demande.id, current_user.id)
        flash("Demande refusée. Le montant a été recrédité au partageur.", "success")

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur refus retrait #%d : %s", withdrawal_id, e)
        flash("Une erreur est survenue. Réessayez.", "danger")

    return redirect(url_for("admin_retraits"))             
          

# ==========================================
# 🆕 ROUTE : MES RETRAITS (ESPACE PARTAGEUR)
# ==========================================
# ==========================================
# 🆕 ROUTE : MES RETRAITS (PARTAGEUR OU ANNONCEUR)
# ==========================================
@app.route("/partageur/mes-retraits")
@login_required
def mes_retraits():
    # 🆕 Ouvert aux partageurs (gains de clics/parrainage) ET aux annonceurs
    # (crédits de remboursement) : les deux partagent le même portefeuille
    # (User.wallet_balance) et le même circuit de retrait — voir demander_retrait().
    # Avant ce correctif, un annonceur cliquant sur la notification "Retrait
    # effectué" (qui pointe vers cette route) se heurtait à un refus d'accès.
    if current_user.role not in ("partageur", "annonceur"):
        flash("Accès réservé aux partageurs et annonceurs.", "danger")
        return redirect(url_for("index"))

    from models import WithdrawalRequest, WalletTransaction, SystemConfig
    config = SystemConfig.get_config()

    demandes = (
        WithdrawalRequest.query
        .filter_by(user_id=current_user.id)
        .order_by(WithdrawalRequest.requested_at.desc())
        .all()
    )

    # Historique complet des mouvements du portefeuille (crédits clics/parrainage + débits retraits)
    mouvements = (
        WalletTransaction.query
        .filter_by(user_id=current_user.id)
        .order_by(WalletTransaction.created_at.desc())
        .limit(100)
        .all()
    )

    # Total déjà retiré (uniquement les retraits effectivement payés)
    total_retire = sum(d.amount for d in demandes if d.status == "paid")

    return render_template(
        "mes_retraits.html",
        demandes=demandes,
        mouvements=mouvements,
        total_retire=total_retire,
        solde_actuel=current_user.wallet_balance or 0.0,
        minimum_retrait=config.minimum_withdrawal_amount
    ) 


# ==========================================
# MESSAGES DE L'ÉQUIPE ET ENQUÊTES DE SATISFACTION
#
# L'admin publie une information importante ou une courte enquête. Chaque
# utilisateur concerné la reçoit dans ses notifications ET la voit en bandeau
# flottant sur toutes ses pages, tant qu'il ne l'a pas lue ou n'a pas répondu.
# « Plus tard » la masque jusqu'à sa prochaine connexion (session).
# ==========================================
SESSION_ANNONCES_REPORTEES = "annonces_plus_tard"


def annonce_concerne(annonce, user):
    if user.role not in ("annonceur", "partageur"):
        return False
    if annonce.public == "annonceurs":
        return user.a_le_profil("annonceur")
    if annonce.public == "partageurs":
        return user.a_le_profil("partageur")
    return True


def texte_personnalise(texte, user):
    """{nom} devient le nom de la personne ; espace insécable avant la
    ponctuation double, pour qu'un « ? » ne se retrouve jamais seul à la ligne."""
    texte = (texte or "").replace("{nom}", nom_affiche(user))
    return re.sub(r" ([?!:;»])", "\u00a0\\1", texte).replace("« ", "«\u00a0")


app.jinja_env.globals["texte_personnalise"] = texte_personnalise


def annonce_a_afficher(user):
    """Plus ancienne annonce active que cet utilisateur n'a ni lue, ni
    remplie, ni reportée pendant cette session."""
    reportees = set(session.get(SESSION_ANNONCES_REPORTEES, []))
    terminees = {
        r.annonce_id for r in ReponseAnnonce.query.filter(
            ReponseAnnonce.user_id == user.id,
            db.or_(ReponseAnnonce.lue_le.isnot(None), ReponseAnnonce.repondu_le.isnot(None)),
        ).all()
    }
    for annonce in Annonce.query.filter_by(active=True).order_by(Annonce.created_at).all():
        if annonce.id in terminees or annonce.id in reportees:
            continue
        if annonce_concerne(annonce, user):
            return annonce
    return None


def reponse_de(annonce, user, creer=True):
    reponse = ReponseAnnonce.query.filter_by(annonce_id=annonce.id, user_id=user.id).first()
    if not reponse and creer:
        reponse = ReponseAnnonce(annonce_id=annonce.id, user_id=user.id)
        db.session.add(reponse)
    return reponse


@app.context_processor
def injecter_annonce_en_cours():
    """Annonce à montrer en bandeau sur la page en cours, le cas échéant."""
    if (not current_user.is_authenticated
            or current_user.role not in ("annonceur", "partageur")
            or not current_user.has_accepted_terms
            or request.endpoint in ("voir_annonce", "static")):
        return {}
    try:
        annonce = annonce_a_afficher(current_user)
    except Exception as e:
        logger.error("Annonce en cours introuvable : %s", e)
        return {}
    if not annonce:
        return {}
    if not ReponseAnnonce.query.filter_by(annonce_id=annonce.id, user_id=current_user.id).first():
        reponse_de(annonce, current_user)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
    return {
        "annonce_en_cours": annonce,
        "annonce_contenu": texte_personnalise(annonce.contenu, current_user),
        "annonce_notes": Annonce.NOTES,
    }


def _annonce_pour_utilisateur(annonce_id):
    annonce = db.session.get(Annonce, annonce_id)
    if not annonce or not annonce_concerne(annonce, current_user):
        abort(404)
    return annonce


@app.route("/annonces/<int:annonce_id>")
@login_required
def voir_annonce(annonce_id):
    annonce = _annonce_pour_utilisateur(annonce_id)
    reponse = reponse_de(annonce, current_user)
    db.session.commit()
    return render_template(
        "annonce.html",
        annonce=annonce,
        reponse=reponse,
        contenu=texte_personnalise(annonce.contenu, current_user),
        notes=Annonce.NOTES,
    )


@app.route("/annonces/<int:annonce_id>/lue", methods=["POST"])
@login_required
def annonce_lue(annonce_id):
    annonce = _annonce_pour_utilisateur(annonce_id)
    reponse = reponse_de(annonce, current_user)
    reponse.lue_le = reponse.lue_le or datetime.utcnow()
    db.session.commit()
    if request.accept_mimetypes.best == "application/json" or request.is_json:
        return jsonify({"success": True})
    return redirect(request.referrer or url_for("index"))


@app.route("/annonces/<int:annonce_id>/plus-tard", methods=["POST"])
@login_required
def annonce_plus_tard(annonce_id):
    reportees = set(session.get(SESSION_ANNONCES_REPORTEES, []))
    reportees.add(annonce_id)
    session[SESSION_ANNONCES_REPORTEES] = sorted(reportees)
    return jsonify({"success": True})


@app.route("/annonces/<int:annonce_id>/repondre", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def repondre_annonce(annonce_id):
    annonce = _annonce_pour_utilisateur(annonce_id)
    retour = request.form.get("retour") or request.referrer or url_for("index")
    if not retour.startswith("/") or retour.startswith("//"):
        retour = url_for("index")
    if not annonce.est_enquete or not annonce.active:
        flash("Cette enquête est terminée. Merci quand même de votre attention.", "info")
        return redirect(retour)

    try:
        note = int(request.form.get("note", ""))
    except ValueError:
        note = None
    if note not in Annonce.NOTES:
        flash("Choisissez le visage qui correspond le mieux à votre ressenti.", "warning")
        return redirect(retour)

    reponse = reponse_de(annonce, current_user)
    deja = reponse.repondu_le is not None
    reponse.note = note
    reponse.commentaire = bleach.clean((request.form.get("commentaire") or "").strip())[:2000] or None
    reponse.repondu_le = datetime.utcnow()

    # Un avis déçu mérite une réaction rapide de l'équipe
    if note <= 2 and not deja:
        notifier_admins_avec_permission(
            "gerer_annonces",
            "Avis déçu reçu",
            f"{nom_affiche(current_user)} ({current_user.role}) a répondu « {Annonce.NOTES[note][1]} » "
            f"à « {annonce.titre} ».",
            category="warning",
            link=url_for("admin_annonce_resultats", annonce_id=annonce.id),
        )
    db.session.commit()

    merci = f"Merci {nom_affiche(current_user)}, votre avis est bien reçu et notre équipe le lit avec attention."
    if note <= 2:
        merci += " Nous sommes désolés que votre expérience ne soit pas à la hauteur : nous allons tout faire pour l'améliorer."
    flash(merci, "success")
    return redirect(retour)


# ---------------------------------------------------------------- admin
TEXTES_PAR_DEFAUT_ENQUETE = {
    "titre": "Votre avis nous aide à mieux vous servir",
    "accroche": "Une minute pour nous dire comment se passe votre expérience sur Pubwek ?",
    "contenu": (
        "Bonjour {nom},\n\n"
        "Votre satisfaction est notre priorité. Nous voulons que Pubwek vous soit vraiment utile, "
        "et personne ne sait mieux que vous ce qui fonctionne bien et ce qui peut être amélioré.\n\n"
        "Dites-nous simplement ce que vous ressentez. Chaque réponse est lue par notre équipe, "
        "et si vous nous signalez un souci, nous faisons le nécessaire."
    ),
    "question": "Dans l'ensemble, êtes-vous satisfait de Pubwek ?",
}


def destinataires_annonce(public):
    query = User.query.filter(User.is_confirmed.is_(True), User.is_disabled.is_(False))
    if public == "annonceurs":
        return query.filter(filtre_profil("annonceur")).all()
    if public == "partageurs":
        return query.filter(filtre_profil("partageur")).all()
    return query.filter(db.or_(filtre_profil("annonceur"), filtre_profil("partageur"))).all()


@app.route("/admin/annonces", methods=["GET", "POST"])
@login_required
def admin_annonces():
    verifier_droits_admin("gerer_annonces")

    if request.method == "POST":
        type_ = request.form.get("type")
        public = request.form.get("public")
        titre = bleach.clean((request.form.get("titre") or "").strip())[:120]
        accroche = bleach.clean((request.form.get("accroche") or "").strip())[:160]
        contenu = bleach.clean((request.form.get("contenu") or "").strip())[:5000]
        question = bleach.clean((request.form.get("question") or "").strip())[:200]

        if type_ not in Annonce.TYPES or public not in Annonce.PUBLICS:
            flash("Choisissez le type de message et les destinataires.", "warning")
        elif not titre or not accroche or not contenu:
            flash("Le titre, la phrase d'accroche et le message sont obligatoires.", "warning")
        elif type_ == "enquete" and not question:
            flash("Une enquête a besoin d'une question.", "warning")
        else:
            annonce = Annonce(type=type_, public=public, titre=titre, accroche=accroche, contenu=contenu,
                              question=question if type_ == "enquete" else None,
                              created_by_admin_id=current_user.id)
            db.session.add(annonce)
            db.session.flush()
            destinataires = destinataires_annonce(public)
            annonce.nb_destinataires = len(destinataires)
            lien = url_for("voir_annonce", annonce_id=annonce.id)
            for u in destinataires:
                envoyer_notification(u, titre, texte_personnalise(accroche, u),
                                     category="info", link=lien, push_async=True)
            db.session.commit()
            logger.info("[ANNONCE] #%d (%s) publiée pour %d utilisateur(s) par admin id=%d",
                        annonce.id, type_, len(destinataires), current_user.id)
            flash(f"Message publié : {len(destinataires)} utilisateur(s) le verront à leur prochaine visite.", "success")
            return redirect(url_for("admin_annonces"))

    annonces = Annonce.query.order_by(Annonce.created_at.desc()).all()
    stats = {}
    for a in annonces:
        lignes = ReponseAnnonce.query.filter_by(annonce_id=a.id)
        notes = [r.note for r in lignes.filter(ReponseAnnonce.note.isnot(None)).all()]
        stats[a.id] = {
            "vues": lignes.count(),
            "terminees": lignes.filter(db.or_(ReponseAnnonce.lue_le.isnot(None),
                                              ReponseAnnonce.repondu_le.isnot(None))).count(),
            "moyenne": round(sum(notes) / len(notes), 1) if notes else None,
        }
    return render_template(
        "admin_annonces.html",
        annonces=annonces,
        stats=stats,
        types=Annonce.TYPES,
        publics=Annonce.PUBLICS,
        defaut=TEXTES_PAR_DEFAUT_ENQUETE,
        notes=Annonce.NOTES,
        valeurs=request.form,
    )


@app.route("/admin/annonces/<int:annonce_id>")
@login_required
def admin_annonce_resultats(annonce_id):
    verifier_droits_admin("gerer_annonces")
    annonce = db.session.get(Annonce, annonce_id)
    if not annonce:
        abort(404)
    reponses = (
        ReponseAnnonce.query.filter(ReponseAnnonce.annonce_id == annonce.id,
                                    ReponseAnnonce.repondu_le.isnot(None))
        .order_by(ReponseAnnonce.repondu_le.desc()).all()
    )
    repartition = {n: 0 for n in Annonce.NOTES}
    for r in reponses:
        if r.note in repartition:
            repartition[r.note] += 1
    return render_template(
        "admin_annonce_resultats.html",
        annonce=annonce,
        reponses=reponses,
        repartition=repartition,
        notes=Annonce.NOTES,
        vues=ReponseAnnonce.query.filter_by(annonce_id=annonce.id).count(),
    )


@app.route("/admin/annonces/<int:annonce_id>/basculer", methods=["POST"])
@login_required
def basculer_annonce(annonce_id):
    verifier_droits_admin("gerer_annonces")
    annonce = db.session.get(Annonce, annonce_id)
    if not annonce:
        abort(404)
    annonce.active = not annonce.active
    annonce.cloturee_le = None if annonce.active else datetime.utcnow()
    db.session.commit()
    flash("Message remis en ligne." if annonce.active else "Message retiré : il ne s'affiche plus.", "success")
    return redirect(url_for("admin_annonces"))


# ==========================================
# CLASSEMENT DU MOIS : récompenses, mises à l'écart, résultats officiels
#
# Tant qu'un mois n'est pas publié, son classement est recalculé sur les
# clics. La publication fige les places dans resultats_classement : les
# récompenses et les mises à l'écart de ce mois ne se modifient plus.
# ==========================================
CHAMPS_RECOMPENSES = (
    ("recompense_premier", "1re place au Bénin"),
    ("recompense_podium", "2e et 3e places"),
    ("recompense_departement", "Chaque département qualifié"),
    ("recompense_revelation", "Révélation du mois"),
    ("recompense_commerces", "Commerces à l'honneur"),
)


def _mois_admin(texte):
    """Mois demandé par l'admin : du passé jusqu'au mois prochain, dont les
    récompenses peuvent être préparées à l'avance."""
    courant = classement_mois.mois_courant()
    demande = classement_mois.lire_cle_mois(texte)
    return demande if demande and demande <= classement_mois.mois_suivant(*courant) else courant


def _retour_admin_classement(annee, mois):
    return redirect(url_for("admin_classement", mois=classement_mois.cle_mois(annee, mois)))


def _saison_modifiable(annee, mois):
    """La saison du mois, créée au besoin, ou None si elle est déjà publiée."""
    s = classement_mois.saison(annee, mois)
    if s and s.resultats_publies_le:
        flash("Les résultats de ce mois sont publiés : ils ne se modifient plus.", "warning")
        return None
    if not s:
        s = SaisonClassement(mois=classement_mois.cle_mois(annee, mois))
        db.session.add(s)
        db.session.flush()
    return s


@app.route("/admin/classement")
@login_required
def admin_classement():
    verifier_droits_admin("gerer_classement")
    annee, mois = _mois_admin(request.args.get("mois"))
    cle = classement_mois.cle_mois(annee, mois)
    courant = classement_mois.mois_courant()
    a_venir = (annee, mois) > courant

    liste, m = [], classement_mois.mois_suivant(*courant)
    for _ in range(8):
        liste.append((classement_mois.cle_mois(*m), classement_mois.nom_du_mois(*m, avec_annee=True)))
        m = classement_mois.mois_precedent(*m)
    if cle not in dict(liste):
        liste.append((cle, classement_mois.nom_du_mois(annee, mois, avec_annee=True)))

    publie = classement_mois.est_publie(annee, mois)
    lignes, places, resultats, etats_lots = [], [], [], {}
    if publie:
        resultats = ResultatClassement.query.filter_by(mois=cle).order_by(ResultatClassement.id).all()
    elif not a_venir:
        toutes = classement_mois.lignes_du_mois(annee, mois, frais=True)
        lignes = toutes[:50]
        etats_lots, _ = classement_mois.etat_lots_departement(toutes)
        etats_lots = {d: e for d, e in etats_lots.items() if e["nombre"]}
        places = classement_mois.preparer_resultats(annee, mois)

    exclusions = ExclusionClassement.query.filter_by(mois=cle).order_by(ExclusionClassement.created_at.desc()).all()
    ids = {l["id"] for l in lignes} | {e.user_id for e in exclusions} | {p["user_id"] for p in places} \
        | {r.user_id for r in resultats if r.user_id}
    comptes = {u.id: u for u in User.query.filter(User.id.in_(ids))} if ids else {}

    # Signaux utiles avant d'écarter quelqu'un ou de publier.
    signalements = {}
    if lignes:
        signalements = dict(
            db.session.query(CampaignShare.sharer_id, db.func.count(SignalementPartageur.id))
            .join(SignalementPartageur, SignalementPartageur.campaign_share_id == CampaignShare.id)
            .filter(CampaignShare.sharer_id.in_([l["id"] for l in lignes]),
                    SignalementPartageur.statut == "en_attente")
            .group_by(CampaignShare.sharer_id).all())

    return render_template(
        "admin_classement.html",
        annee=annee, mois=mois, cle=cle, mois_liste=liste, a_venir=a_venir, publie=publie,
        termine=classement_mois.mois_termine(annee, mois),
        etat=None if a_venir else classement_mois.etat_saison(annee, mois),
        nom_mois=classement_mois.nom_du_mois(annee, mois, avec_annee=True),
        de_mois=classement_mois.de_mois(annee, mois),
        saison=classement_mois.saison(annee, mois),
        champs=CHAMPS_RECOMPENSES,
        lignes=lignes, places=places, exclusions=exclusions, comptes=comptes, signalements=signalements,
        gagnants=[p for p in places if p["recompense"]],
        resultats=resultats,
        recompenses=[r for r in resultats if r.recompense],
        libelle_place=classement_mois.libelle_place,
        etats_lots=etats_lots,
        lots_max=classement_mois.maximum_de_lots(classement_mois.saison(annee, mois)),
        nom_commerce=classement_mois.nom_commerce,
        config=SystemConfig.get_config(),
    )


@app.route("/admin/classement/recompenses", methods=["POST"])
@login_required
def admin_classement_recompenses():
    verifier_droits_admin("gerer_classement")
    annee, mois = _mois_admin(request.form.get("mois"))
    s = _saison_modifiable(annee, mois)
    if s:
        for champ, _libelle in CHAMPS_RECOMPENSES:
            setattr(s, champ, " ".join((request.form.get(champ) or "").split())[:160] or None)
        db.session.commit()
        logger.info("[CLASSEMENT] Récompenses de %s modifiées par admin id=%d", s.mois, current_user.id)
        flash("Récompenses enregistrées. Un champ vide n'est pas affiché sur la page.", "success")
    return _retour_admin_classement(annee, mois)


@app.route("/admin/classement/reglages", methods=["POST"])
@login_required
def admin_classement_reglages():
    verifier_droits_admin("gerer_classement")
    annee, mois = _mois_admin(request.form.get("mois"))
    valeurs = {}
    for champ, colonne, mini, maxi in (("jours_min", "classement_jours_actifs_min", 0, 28),
                                       ("participants_min", "classement_participants_min", 1, 100),
                                       ("lots_max", "classement_lots_departement_max", 0, 12)):
        valeur = request.form.get(champ, type=int)
        if valeur is None or not mini <= valeur <= maxi:
            flash("Réglage refusé : 0 à 28 jours actifs, 1 à 100 participants, 0 à 12 lots de département.", "danger")
            return _retour_admin_classement(annee, mois)
        valeurs[colonne] = valeur
    config = SystemConfig.get_config()
    for colonne, valeur in valeurs.items():
        setattr(config, colonne, valeur)
    db.session.commit()
    logger.info("[CLASSEMENT] Réglages %s par admin id=%d", valeurs, current_user.id)
    flash("Réglages enregistrés.", "success")
    return _retour_admin_classement(annee, mois)


@app.route("/admin/classement/ecarter", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def admin_classement_ecarter():
    verifier_droits_admin("gerer_classement")
    annee, mois = _mois_admin(request.form.get("mois"))
    u = db.session.get(User, request.form.get("user_id", type=int) or 0)
    motif = " ".join((request.form.get("motif") or "").split())[:300]
    if not u or u.role not in ("annonceur", "partageur"):
        abort(404)
    if not motif:
        flash("Indiquez le motif : il est communiqué à la personne.", "warning")
    elif _saison_modifiable(annee, mois):
        db.session.add(ExclusionClassement(mois=classement_mois.cle_mois(annee, mois), user_id=u.id,
                                           motif=motif, admin_id=current_user.id))
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            flash("Cette personne est déjà écartée de ce mois.", "info")
            return _retour_admin_classement(annee, mois)
        envoyer_notification(
            u, f"Classement {classement_mois.de_mois(annee, mois)}",
            f"Vous ne figurez plus dans le classement de ce mois. Motif : {motif}",
            category="warning", link=url_for("page_classement"), push_async=True)
        db.session.commit()
        logger.warning("[CLASSEMENT] Compte id=%d écarté de %04d-%02d par admin id=%d : %s",
                       u.id, annee, mois, current_user.id, motif)
        flash("Personne écartée du classement de ce mois. Elle en est prévenue.", "success")
    return _retour_admin_classement(annee, mois)


@app.route("/admin/classement/reintegrer/<int:exclusion_id>", methods=["POST"])
@login_required
def admin_classement_reintegrer(exclusion_id):
    verifier_droits_admin("gerer_classement")
    e = db.session.get(ExclusionClassement, exclusion_id)
    if not e:
        abort(404)
    annee, mois = classement_mois.lire_cle_mois(e.mois)
    if _saison_modifiable(annee, mois):
        u = db.session.get(User, e.user_id)
        if u:
            envoyer_notification(
                u, f"Classement {classement_mois.de_mois(annee, mois)}",
                "Après vérification, vous figurez de nouveau dans le classement de ce mois.",
                category="success", link=url_for("page_classement"), push_async=True)
        db.session.delete(e)
        db.session.commit()
        logger.info("[CLASSEMENT] Compte id=%d réintégré dans %s par admin id=%d",
                    e.user_id, e.mois, current_user.id)
        flash("Personne réintégrée dans le classement.", "success")
    return _retour_admin_classement(annee, mois)


@app.route("/admin/classement/publier", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def admin_classement_publier():
    """Fige les places du mois et prévient les gagnants."""
    verifier_droits_admin("gerer_classement")
    annee, mois = _mois_admin(request.form.get("mois"))
    if not classement_mois.mois_termine(annee, mois):
        flash("Le mois n'est pas terminé : les résultats ne peuvent pas encore être publiés.", "warning")
        return _retour_admin_classement(annee, mois)
    s = _saison_modifiable(annee, mois)
    if not s:
        return _retour_admin_classement(annee, mois)

    places = classement_mois.preparer_resultats(annee, mois)
    if not places:
        db.session.rollback()
        flash("Aucun participant ne remplit les conditions ce mois-ci : il n'y a rien à publier.", "warning")
        return _retour_admin_classement(annee, mois)
    s.resultats_publies_le = datetime.utcnow()
    gagnes = {}
    for p in places:
        db.session.add(ResultatClassement(mois=s.mois, **p))
        if p["recompense"]:   # un seul lot par personne : voir preparer_resultats
            gagnes[p["user_id"]] = f"{classement_mois.libelle_place(p)} : {p['recompense']}"
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        flash("Ces résultats viennent d'être publiés par un autre administrateur.", "info")
        return _retour_admin_classement(annee, mois)
    for uid, lot in gagnes.items():
        gagnant = db.session.get(User, uid)
        if gagnant:
            envoyer_notification(
                gagnant, f"Classement {classement_mois.de_mois(annee, mois)} : bravo",
                f"Résultats officiels. {lot}. Notre équipe vous contacte pour la remise.",
                category="success",
                link=url_for("page_classement", mois=s.mois), push_async=True)
    db.session.commit()
    logger.info("[CLASSEMENT] Résultats de %s publiés par admin id=%d (%d places, %d gagnants)",
                s.mois, current_user.id, len(places), len(gagnes))
    flash(f"Résultats publiés. {len(gagnes)} gagnant(s) prévenu(s) par notification.", "success")
    return _retour_admin_classement(annee, mois)


@app.route("/admin/classement/depublier", methods=["POST"])
@login_required
def admin_classement_depublier():
    """Corriger une erreur de publication. Réservé au super-admin, et impossible
    dès qu'une récompense a été remise."""
    verifier_super_admin_strict()
    annee, mois = _mois_admin(request.form.get("mois"))
    cle = classement_mois.cle_mois(annee, mois)
    s = classement_mois.saison(annee, mois)
    if not s or not s.resultats_publies_le:
        return _retour_admin_classement(annee, mois)
    if ResultatClassement.query.filter(ResultatClassement.mois == cle,
                                       ResultatClassement.remise_le.isnot(None)).first():
        flash("Une récompense a déjà été remise : ces résultats ne peuvent plus être retirés.", "danger")
        return _retour_admin_classement(annee, mois)
    ResultatClassement.query.filter_by(mois=cle).delete()
    s.resultats_publies_le = None
    db.session.commit()
    logger.warning("[CLASSEMENT] Résultats de %s retirés par admin id=%d", cle, current_user.id)
    flash("Résultats retirés. Les gagnants déjà prévenus ne reçoivent pas de nouveau message : pensez à les avertir.", "warning")
    return _retour_admin_classement(annee, mois)


@app.route("/admin/classement/remise/<int:resultat_id>", methods=["POST"])
@login_required
def admin_classement_remise(resultat_id):
    """Note qu'une récompense a été remise (ou annule cette note). Ne déplace
    aucun argent : c'est un simple suivi."""
    verifier_droits_admin("gerer_classement")
    r = db.session.get(ResultatClassement, resultat_id)
    if not r or not r.recompense:
        abort(404)
    r.remise_le = None if r.remise_le else datetime.utcnow()
    r.remise_admin_id = current_user.id if r.remise_le else None
    db.session.commit()
    logger.info("[CLASSEMENT] Récompense %d %s par admin id=%d",
                r.id, "remise" if r.remise_le else "remise annulée", current_user.id)
    annee, mois = classement_mois.lire_cle_mois(r.mois)
    return _retour_admin_classement(annee, mois)


# ==========================================
# MESSAGES WHATSAPP AUX PARTAGEURS, UN PAR UN
#
# WhatsApp n'autorise pas l'envoi automatique en masse depuis un numéro
# ordinaire (il faut l'API WhatsApp Business, payante, avec des modèles de
# messages validés par Meta). Cette page prépare chaque message : l'admin
# l'écrit une fois, {nom} devient le pseudo de chacun, et un clic ouvre
# WhatsApp avec le texte prêt à envoyer.
# ==========================================
@app.route("/admin/whatsapp")
@login_required
def admin_whatsapp_partageurs():
    verifier_droits_admin("valider_utilisateurs")
    province = request.args.get("province", "").strip()
    recherche = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)

    query = User.query.filter(
        filtre_profil("partageur"),
        User.is_confirmed.is_(True),
        User.is_disabled.is_(False),
        User.whatsapp_number.isnot(None),
    )
    if province in DEPARTEMENTS_COMMUNES:
        query = filtrer_partageurs_par_zone(query, [province], [])
    if recherche:
        terme = f"%{recherche}%"
        query = query.filter(db.or_(User.pseudo.ilike(terme), User.code_public.ilike(terme), User.email.ilike(terme),
                                    User.whatsapp_number.ilike(terme)))
    partageurs = query.order_by(User.created_at.desc()).paginate(page=page, per_page=100, error_out=False)

    return render_template(
        "admin_whatsapp.html",
        partageurs=partageurs,
        province=province,
        recherche=recherche,
        provinces=list(DEPARTEMENTS_COMMUNES),
    )


# ==========================================
# 🆕 GESTION DES SOUS-ADMINS — RÉSERVÉ AU SUPER-ADMIN UNIQUEMENT
# ==========================================

PERMISSIONS_DISPONIBLES = {
    "valider_utilisateurs": "Valider / refuser les inscriptions",
    "valider_campagnes": "Valider / refuser les campagnes",
    "suivre_campagnes": "Suivre la progression des campagnes",
    "valider_preuves_partage": "Valider les preuves de fin de journée des partageurs",
    "gerer_remboursements": "Autoriser, valider et refuser les remboursements",
    "gerer_retraits": "Traiter les demandes de retrait",
    "voir_transactions": "Consulter le registre des transactions",
    "configurer_tarifs": "Configurer les tarifs et commissions",
    "gerer_suppressions_compte": "Traiter les demandes de suppression de compte",
    "gerer_contacts": "Consulter et traiter les messages de contact",  # 🆕
    "gerer_signalements": "Traiter les signalements de partageurs par les annonceurs",
    "gerer_annonces": "Publier des messages et des enquêtes de satisfaction",
    "gerer_classement": "Gérer le classement du mois : récompenses, mises à l'écart, résultats",
}


def verifier_super_admin_strict():
    """
    Vérifie que l'utilisateur est le VRAI admin (role == 'admin').
    Un sous-admin, même avec toutes les permissions, ne peut JAMAIS accéder
    à la gestion des sous-admins — sécurité contre l'auto-promotion.
    """
    if current_user.role != "admin":
        logger.warning(
            "Tentative d'accès à la gestion des sous-admins par un compte non autorisé id=%s (role=%s).",
            current_user.id, current_user.role
        )
        abort(403)


@app.route("/admin/sous-admins")
@login_required
def admin_gestion_sous_admins():
    verifier_super_admin_strict()

    sous_admins = User.query.filter_by(role="sous_admin").order_by(User.created_at.desc()).all()

    for s in sous_admins:
        s.permissions_liste = s.get_permissions_list()
        s.createur = db.session.get(User, s.created_by_admin_id) if s.created_by_admin_id else None

    return render_template(
        "admin_sous_admins.html",
        sous_admins=sous_admins,
        permissions_disponibles=PERMISSIONS_DISPONIBLES
    )

# ==========================================
# 🆕 ROUTE : DEMANDE DE SUPPRESSION DE COMPTE (ANNONCEUR / PARTAGEUR)
# ==========================================
@app.route("/compte/demander-suppression", methods=["POST"])
@login_required
@limiter.limit("5 per hour")
def demander_suppression_compte():
    if current_user.role not in ("annonceur", "partageur"):
        flash("Accès refusé", "danger")
        return redirect(url_for("index"))

    dashboard_retour = "dashboard_annonceur" if current_user.role == "annonceur" else "dashboard_partageur"

    # Une seule demande en attente à la fois — évite le spam de demandes
    # identiques pendant qu'une première est encore en cours de traitement.
    demande_existante = AccountDeletionRequest.query.filter_by(
        user_id=current_user.id, status="pending"
    ).first()
    if demande_existante:
        flash("Vous avez déjà une demande de suppression en attente de traitement par l'administration. ⏳", "warning")
        return redirect(url_for(dashboard_retour))

    motif = request.form.get("reason", "").strip()
    if not motif:
        flash("Veuillez indiquer le motif de votre demande de suppression.", "warning")
        return redirect(url_for(dashboard_retour))

    if len(motif) > 1000:
        flash("Le motif ne peut pas dépasser 1000 caractères.", "warning")
        return redirect(url_for(dashboard_retour))

    motif_propre = bleach.clean(motif)

    demande = AccountDeletionRequest(
        user_id=current_user.id,
        reason=motif_propre,
        status="pending",
    )
    db.session.add(demande)
    db.session.commit()

    # Notification aux admins habilités — sans elle, personne n'est prévenu
    # qu'une demande attend d'être examinée.
    notifier_admins_avec_permission(
        "gerer_suppressions_compte",
        "Demande de suppression de compte",
        f"{current_user.pseudo or current_user.email} ({current_user.role}) a demandé la suppression de son compte.",
        category="warning",
        link=url_for("admin_suppressions_compte"),
    )
    db.session.commit()

    logger.info(
        "[SUPPRESSION COMPTE] Demande créée par user_id=%d (role=%s), motif : %s",
        current_user.id, current_user.role, motif_propre[:100]
    )

    flash(
        "Votre demande de suppression a bien été transmise à l'administration. "
        "Elle sera examinée sous peu ; votre compte reste actif jusqu'à traitement de la demande. ⏳",
        "info"
    )
    return redirect(url_for(dashboard_retour))


@app.route("/admin/sous-admins/creer", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def creer_sous_admin():
    verifier_super_admin_strict()

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    pseudo = request.form.get("pseudo", "").strip()
    permissions_cochees = request.form.getlist("permissions[]")

    # Validation de base
    if not email or not password:
        flash("Email et mot de passe sont obligatoires.", "danger")
        return redirect(url_for("admin_gestion_sous_admins"))

    if len(password) < LONGUEUR_MIN_MOT_DE_PASSE:
        flash(
            f"Le mot de passe doit contenir au moins "
            f"{LONGUEUR_MIN_MOT_DE_PASSE} caractères.", "danger"
        )
        return redirect(url_for("admin_gestion_sous_admins"))

    if User.query.filter_by(email=email).first():
        flash("Un compte existe déjà avec cet email.", "danger")
        return redirect(url_for("admin_gestion_sous_admins"))

    # On ne garde que les permissions réellement valides (sécurité contre l'injection de valeurs arbitraires)
    permissions_valides = [p for p in permissions_cochees if p in PERMISSIONS_DISPONIBLES]

    if not permissions_valides:
        flash("Veuillez attribuer au moins une permission au sous-admin.", "warning")
        return redirect(url_for("admin_gestion_sous_admins"))

    try:
        nouveau_sous_admin = User(
            email=email,
            password_hash=bcrypt.generate_password_hash(password).decode("utf-8"),
            role="sous_admin",
            pseudo=pseudo or email.split("@")[0],
            is_confirmed=True,  # Un sous-admin créé par le super-admin est confirmé d'office
            has_accepted_terms=True,
            admin_permissions=",".join(permissions_valides),
            created_by_admin_id=current_user.id,
            is_active_admin=True,
        )
        db.session.add(nouveau_sous_admin)
        db.session.commit()

        logger.warning(
            "[ACTION SUPER-ADMIN] Sous-admin créé : %s (permissions: %s) par admin id=%d",
            email, ", ".join(permissions_valides), current_user.id
        )
        flash(f"Sous-admin {email} créé avec succès.", "success")

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur création sous-admin : %s", e)
        flash("Une erreur est survenue lors de la création.", "danger")

    return redirect(url_for("admin_gestion_sous_admins"))


@app.route("/admin/sous-admins/<int:sous_admin_id>/modifier-permissions", methods=["POST"])
@login_required
@limiter.limit("40 per hour")
def modifier_permissions_sous_admin(sous_admin_id):
    verifier_super_admin_strict()

    sous_admin = db.session.get(User, sous_admin_id)
    if not sous_admin or sous_admin.role != "sous_admin":
        flash("Sous-admin introuvable.", "danger")
        return redirect(url_for("admin_gestion_sous_admins"))

    permissions_cochees = request.form.getlist("permissions[]")
    permissions_valides = [p for p in permissions_cochees if p in PERMISSIONS_DISPONIBLES]

    sous_admin.admin_permissions = ",".join(permissions_valides) if permissions_valides else None
    db.session.commit()

    logger.warning(
        "[ACTION SUPER-ADMIN] Permissions du sous-admin id=%d modifiées (%s) par admin id=%d",
        sous_admin_id, ", ".join(permissions_valides) or "aucune", current_user.id
    )
    flash(f"Permissions de {sous_admin.email} mises à jour.", "success")

    return redirect(url_for("admin_gestion_sous_admins"))


@app.route("/admin/sous-admins/<int:sous_admin_id>/basculer-statut", methods=["POST"])
@login_required
@limiter.limit("40 per hour")
def basculer_statut_sous_admin(sous_admin_id):
    """Active ou désactive rapidement un sous-admin, sans le supprimer."""
    verifier_super_admin_strict()

    sous_admin = db.session.get(User, sous_admin_id)
    if not sous_admin or sous_admin.role != "sous_admin":
        flash("Sous-admin introuvable.", "danger")
        return redirect(url_for("admin_gestion_sous_admins"))

    sous_admin.is_active_admin = not sous_admin.is_active_admin
    db.session.commit()

    statut = "activé" if sous_admin.is_active_admin else "désactivé"
    logger.warning(
        "[ACTION SUPER-ADMIN] Sous-admin id=%d %s par admin id=%d",
        sous_admin_id, statut, current_user.id
    )
    flash(f"Sous-admin {sous_admin.email} {statut}.", "success")

    return redirect(url_for("admin_gestion_sous_admins"))


@app.route("/admin/sous-admins/<int:sous_admin_id>/supprimer", methods=["POST"])
@login_required
@limiter.limit("20 per hour")
def supprimer_sous_admin(sous_admin_id):
    """
    Suppression DÉFINITIVE d'un sous-admin. Action irréversible.
    Coupe immédiatement tout accès admin de cette personne.
    """
    verifier_super_admin_strict()

    sous_admin = db.session.get(User, sous_admin_id)
    if not sous_admin or sous_admin.role != "sous_admin":
        flash("Sous-admin introuvable.", "danger")
        return redirect(url_for("admin_gestion_sous_admins"))

    email_supprime = sous_admin.email

    try:
        db.session.delete(sous_admin)
        db.session.commit()

        logger.warning(
            "[ACTION SUPER-ADMIN] Sous-admin SUPPRIMÉ DÉFINITIVEMENT : %s (id=%d) par admin id=%d",
            email_supprime, sous_admin_id, current_user.id
        )
        flash(f"Le sous-admin {email_supprime} a été supprimé définitivement de l'application.", "warning")

    except Exception as e:
        db.session.rollback()
        logger.error("Erreur suppression sous-admin id=%d : %s", sous_admin_id, e)
        flash("Une erreur est survenue lors de la suppression.", "danger")

    return redirect(url_for("admin_gestion_sous_admins"))


# ==========================================
# 🔑 MOT DE PASSE OUBLIÉ — DEMANDE DE RÉINITIALISATION
# ==========================================


def envoyer_email_reset_async(app, destinataire, reset_url):
    """Envoie l'email de réinitialisation via l'API Resend (HTTPS), pour contourner
    le blocage du SMTP sortant sur Railway."""
    with app.app_context():
        try:
            response = requests.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {current_app.config['RESEND_API_KEY']}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": "Pubwek <noreply@pubwek.com>",
                    "to": [destinataire],
                    "subject": "Réinitialisation de votre mot de passe Pubwek",
                    "text": (
                        f"Bonjour,\n\n"
                        f"Vous avez demandé la réinitialisation de votre mot de passe.\n"
                        f"Cliquez sur ce lien pour en choisir un nouveau (valable 1 heure) :\n"
                        f"{reset_url}\n\n"
                        f"Si vous n'êtes pas à l'origine de cette demande, ignorez simplement cet email."
                    ),
                },
                timeout=10,
            )
            if response.status_code >= 400:
                logger.error("Échec envoi email de réinitialisation (Resend %s) : %s", response.status_code, response.text)
            else:
                logger.info("Email de réinitialisation envoyé à %s", destinataire)
        except Exception as e:
            logger.error("Échec envoi email de réinitialisation : %s", e)


# ==========================================
# 🔑 MOT DE PASSE OUBLIÉ — DEMANDE DE RÉINITIALISATION
# ==========================================
@app.route("/mot-de-passe-oublie", methods=["GET", "POST"])
@limiter.limit("5 per hour", methods=["POST"])
def forgot_password():
    if request.method == "POST":
        # Sans service d'envoi configuré, autant le dire : afficher « un lien
        # vient d'être envoyé » alors que rien ne part laisse l'utilisateur
        # attendre un e-mail qui n'arrivera jamais. Le message est le même pour
        # tout le monde, il ne révèle donc pas si le compte existe.
        if not current_app.config.get("RESEND_API_KEY"):
            flash(
                "L'envoi automatique est momentanément indisponible. "
                "Contactez le support pour réinitialiser votre mot de passe.",
                "warning"
            )
            return redirect(url_for("login"))

        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()

        if user:
            token = creer_jeton_reset(user)
            reset_url = url_for("reset_password", token=token, _external=True)

            # Envoi en arrière-plan : la page répond immédiatement, sans attendre Gmail
            thread = threading.Thread(
                target=envoyer_email_reset_async,
                args=(current_app._get_current_object(), user.email, reset_url)
            )
            thread.daemon = True
            thread.start()

        # ⚠️ Message identique que l'email existe ou non (anti-énumération, même logique que register)
        flash("Si un compte existe avec cet email, un lien de réinitialisation vient de vous être envoyé.", "info")
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


# ==========================================
# 🔑 MOT DE PASSE OUBLIÉ — DÉFINITION DU NOUVEAU MOT DE PASSE
# ==========================================
@app.route("/reinitialiser-mot-de-passe/<token>", methods=["GET", "POST"])
@limiter.limit("10 per hour")
def reset_password(token):
    # Le jeton porte l'empreinte du mot de passe en vigueur au moment de son
    # émission : une fois le mot de passe changé, il ne vaut plus rien, même
    # s'il reste dans l'historique du navigateur ou dans un mail transféré.
    user = lire_jeton_reset(token)
    if not user:
        flash(
            "Ce lien de réinitialisation est invalide, a expiré ou a déjà été "
            "utilisé. Veuillez en redemander un.", "danger"
        )
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if len(password) < LONGUEUR_MIN_MOT_DE_PASSE:
            flash(
                f"Le mot de passe doit contenir au moins "
                f"{LONGUEUR_MIN_MOT_DE_PASSE} caractères.", "danger"
            )
            return render_template("reset_password.html", token=token)

        if password != confirm_password:
            flash("Les mots de passe ne correspondent pas.", "danger")
            return render_template("reset_password.html", token=token)

        user.password_hash = bcrypt.generate_password_hash(password).decode("utf-8")
        db.session.commit()

        # Le changement de mot de passe modifie l'empreinte, donc toutes les
        # sessions ouvertes ailleurs cessent d'être valides (voir load_user).
        logger.info("Mot de passe réinitialisé pour l'utilisateur id=%s", user.id)
        flash(
            "Votre mot de passe a été réinitialisé. Toutes vos sessions ouvertes "
            "ont été fermées, vous pouvez vous reconnecter.", "success"
        )
        return redirect(url_for("login"))

    return render_template("reset_password.html", token=token)


# =========================================================================
# 🔔 NOTIFICATIONS PUSH (Web Push) — abonnement, désabonnement, envoi
# =========================================================================

from pywebpush import webpush, WebPushException

VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY")
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY")
VAPID_CLAIM_EMAIL = os.environ.get("VAPID_CLAIM_EMAIL")


@app.route("/push/vapid-public-key")
@login_required
def push_vapid_public_key():
    """Fournit la clé publique VAPID au front, pour PushManager.subscribe()."""
    if not VAPID_PUBLIC_KEY:
        return jsonify({"error": "Notifications push non configurées."}), 503
    return jsonify({"publicKey": VAPID_PUBLIC_KEY})


@app.route("/push/subscribe", methods=["POST"])
@login_required
def push_subscribe():
    """
    Enregistre (ou met à jour) l'abonnement push envoyé par le navigateur
    après acceptation de la permission de notification par l'utilisateur.
    """
    data = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint")
    keys = data.get("keys") or {}
    p256dh = keys.get("p256dh")
    auth = keys.get("auth")

    if not endpoint or not p256dh or not auth:
        return jsonify({"success": False, "error": "Abonnement incomplet."}), 400

    existant = PushSubscription.query.filter_by(endpoint=endpoint).first()
    if existant:
        # Un même endpoint réabonné (ex: après désinstall/réinstall) est
        # rattaché au compte actuellement connecté, et ses clés rafraîchies.
        existant.user_id = current_user.id
        existant.p256dh = p256dh
        existant.auth = auth
        existant.user_agent = (request.headers.get("User-Agent") or "")[:255]
    else:
        db.session.add(PushSubscription(
            user_id=current_user.id,
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            user_agent=(request.headers.get("User-Agent") or "")[:255],
        ))

    db.session.commit()
    return jsonify({"success": True})


@app.route("/push/unsubscribe", methods=["POST"])
@login_required
def push_unsubscribe():
    """Supprime l'abonnement d'un endpoint (l'utilisateur a désactivé les notifs)."""
    data = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint")

    if not endpoint:
        return jsonify({"success": False, "error": "Endpoint manquant."}), 400

    PushSubscription.query.filter_by(endpoint=endpoint, user_id=current_user.id).delete()
    db.session.commit()
    return jsonify({"success": True})

# ==========================================
# ROUTES : NOTIFICATIONS (cloche commune à tous les rôles, voir
# templates/_blocs/notifications.html). Chaque route ne touche qu'aux
# notifications de l'utilisateur connecté.
# ==========================================
def _non_lues():
    return Notification.query.filter_by(user_id=current_user.id, is_read=False).count()


@app.route("/notifications/marquer-lues", methods=["POST"])
@login_required
def marquer_notifications_lues():
    """Bouton « Tout marquer comme lu »."""
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update(
        {"is_read": True}
    )
    db.session.commit()
    return jsonify({"success": True, "non_lues": 0})


@app.route("/notifications/<int:notif_id>/ouvrir")
@login_required
def ouvrir_notification(notif_id):
    """Marque la notification comme lue, puis suit son lien."""
    notif = Notification.query.filter_by(id=notif_id, user_id=current_user.id).first_or_404()
    if not notif.is_read:
        notif.is_read = True
        db.session.commit()
    lien = notif.link or ""
    # Uniquement un chemin interne : jamais de redirection vers un autre site.
    if not lien.startswith("/") or lien.startswith("//") or "\\" in lien:
        return redirect(request.referrer or url_for("index"))
    return redirect(lien)


@app.route("/notifications/<int:notif_id>/supprimer", methods=["POST"])
@login_required
def supprimer_notification(notif_id):
    Notification.query.filter_by(id=notif_id, user_id=current_user.id).delete()
    db.session.commit()
    return jsonify({"success": True, "non_lues": _non_lues()})


@app.route("/notifications/supprimer-lues", methods=["POST"])
@login_required
def supprimer_notifications_lues():
    Notification.query.filter_by(user_id=current_user.id, is_read=True).delete()
    db.session.commit()
    return jsonify({"success": True, "non_lues": _non_lues()})


# ==========================================
# SIGNALEMENTS DE PARTAGEURS PAR LES ANNONCEURS
# ==========================================
def annuler_clics_partage(share, reprendre_gains, nombre=None):
    """Annule des clics payés d'un partage : ils ne sont plus payés et
    sont rendus à l'objectif de la campagne, qui reprend si elle s'était
    terminée grâce à eux. Par défaut tous ; avec nombre, seulement autant,
    en commençant par ceux pas encore versés, puis par les plus récents. Si reprendre_gains, les gains déjà versés au
    portefeuille du partageur sont repris (le solde peut devenir négatif ;
    il se comble avec ses gains suivants et bloque les retraits d'ici là).

    Ne fait pas de commit. Retourne (clics_annules, montant_repris).
    """
    camp = verrouiller_campagne(share.campaign_id)
    partageur = verrouiller_compte(share.sharer_id)
    clics = CampaignClick.query.populate_existing().filter_by(campaign_share_id=share.id, is_paid=True).all()
    if nombre is not None:
        clics.sort(key=lambda c: (c.rewarded_at is None, c.clicked_at or datetime.min, c.id), reverse=True)
        clics = clics[:nombre]
    if not clics:
        return 0, 0.0

    jour_compteur = camp.current_day_number
    credites = [c for c in clics if c.rewarded_at]
    for c in clics:
        c.is_paid = False
        c.rejection_reason = MOTIF_ANNULE

    camp.whatsapp_views = max(0, (camp.whatsapp_views or 0) - len(clics))
    du_jour = sum(1 for c in clics if c.day_number == jour_compteur)
    camp.views_today = max(0, (camp.views_today or 0) - du_jour)
    if camp.daily_quota_paused and not camp.quota_du_jour_atteint():
        camp.daily_quota_paused = False

    # Terminée grâce à ces clics : la diffusion reprend pour les clics rendus
    if (camp.status == "terminee" and camp.paid and camp.validated
            and camp.target_whatsapp_views and camp.whatsapp_views < camp.target_whatsapp_views):
        camp.is_active = True
        camp.status = "active"

    montant = 0.0
    if reprendre_gains and credites:
        montant = round(recompense_pour(camp, SystemConfig.get_config()) * len(credites), 2)
        if partageur and montant > 0:
            partageur.wallet_balance = round((partageur.wallet_balance or 0.0) - montant, 2)
            db.session.add(WalletTransaction(
                user_id=partageur.id,
                amount=-montant,
                balance_after=partageur.wallet_balance,
                transaction_type="click_reward_cancelled",
                description=f"{len(credites)} clic(s) annulé(s) sur la campagne #{camp.id} après signalement",
            ))
    return len(clics), montant


def _signalement_en_attente(signalement_id):
    signalement = verrouiller(SignalementPartageur, signalement_id)
    if not signalement:
        flash("Signalement introuvable.", "danger")
        return None
    if signalement.statut != "en_attente":
        flash("Ce signalement a déjà été traité.", "warning")
        return None
    return signalement


@app.route("/admin/signalements")
@login_required
def admin_signalements():
    verifier_droits_admin("gerer_signalements")
    config = SystemConfig.get_config()

    signalements = SignalementPartageur.query.order_by(SignalementPartageur.created_at.desc()).limit(200).all()
    en_attente = [s for s in signalements if s.statut == "en_attente"]
    traites = [s for s in signalements if s.statut != "en_attente"]

    # Chiffres utiles à la décision, pour chaque signalement en attente
    details = {}
    for sig in en_attente:
        share = sig.share
        payes = CampaignClick.query.filter_by(campaign_share_id=share.id, is_paid=True)
        nb_payes = payes.count()
        notes = (
            db.session.query(CampaignShare.note_annonceur, func.count(CampaignShare.id))
            .filter(CampaignShare.sharer_id == share.sharer_id, CampaignShare.note_annonceur.isnot(None))
            .group_by(CampaignShare.note_annonceur)
            .all()
        )
        details[sig.id] = {
            "clics_payes": nb_payes,
            "clics_credites": payes.filter(CampaignClick.rewarded_at.isnot(None)).count(),
            "part_objectif": round(nb_payes * 100 / share.campaign.target_whatsapp_views)
                             if share.campaign.target_whatsapp_views else 0,
            "gain_par_clic": recompense_pour(share.campaign, config),
            "notes": {CampaignShare.NOTES_ANNONCEUR.get(n, n): nb for n, nb in notes},
            "autres_signalements": SignalementPartageur.query.join(
                CampaignShare, CampaignShare.id == SignalementPartageur.campaign_share_id
            ).filter(
                CampaignShare.sharer_id == share.sharer_id, SignalementPartageur.id != sig.id
            ).count(),
            "en_retrait": partageur_en_retrait(share.sharer_id),
        }

    return render_template(
        "admin_signalements.html",
        en_attente=en_attente,
        traites=traites,
        details=details,
    )


@app.route("/admin/signalements/<int:signalement_id>/annuler", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def annuler_clics_signalement(signalement_id):
    verifier_droits_admin("gerer_signalements")
    signalement = _signalement_en_attente(signalement_id)
    if not signalement:
        return redirect(url_for("admin_signalements"))

    share = signalement.share
    camp = verrouiller_campagne(share.campaign_id)
    reprendre = request.form.get("reprendre_gains") == "1"
    exclure = request.form.get("exclure") == "1"
    note = bleach.clean((request.form.get("note_admin") or "").strip())[:2000]

    total_payes = CampaignClick.query.filter_by(campaign_share_id=share.id, is_paid=True).count()
    nombre = None
    if request.form.get("portee") == "partie":
        saisie = (request.form.get("nombre_clics") or "").strip()
        nombre = int(saisie) if saisie.isascii() and saisie.isdigit() and len(saisie) <= 9 else 0
        if not 1 <= nombre <= total_payes:
            flash(f"Indiquez le nombre de clics à annuler, entre 1 et {total_payes}. Rien n'a été modifié.", "warning")
            return redirect(url_for("admin_signalements"))

    nb, montant = annuler_clics_partage(share, reprendre, nombre)
    if exclure:
        share.exclu = True
        share.exclu_le = datetime.utcnow()

    signalement.statut = "clics_annules"
    signalement.clics_annules = nb
    signalement.montant_repris = montant
    signalement.note_admin = note or None
    signalement.traite_par_admin_id = current_user.id
    signalement.traite_le = datetime.utcnow()

    nom_campagne = html.unescape(camp.promotion_detail or camp.promotion_type or f"#{camp.id}")
    annonceur = db.session.get(User, camp.user_id)
    if annonceur:
        envoyer_notification(
            annonceur,
            "Signalement traité : clics annulés",
            f"{nb} clic(s) du partageur signalé sur « {nom_campagne} » ont été annulés. "
            f"Ils ne vous sont pas facturés et la diffusion continue jusqu'à votre objectif.",
            category="success",
            link=url_for("campagne_partageurs", campaign_id=camp.id),
            push_async=True,
        )
    partageur = db.session.get(User, share.sharer_id)
    if partageur:
        if nb < total_payes:
            message = (
                f"Après vérification d'un signalement de l'annonceur, {nb} de vos {total_payes} clics payés sur la "
                f"campagne « {nom_campagne} » ont été annulés : ils ne reflétaient pas de vrais clients intéressés. "
                f"Les autres restent comptés."
            )
        else:
            message = (
                f"Après vérification d'un signalement de l'annonceur, vos {nb} clic(s) sur la campagne "
                f"« {nom_campagne} » ont été annulés : ils ne reflétaient pas de vrais clients intéressés."
            )
        if montant:
            message += f" {montant:,.0f} FCFA déjà versés ont été repris sur votre solde.".replace(",", " ")
        if exclure:
            message += " Vous ne pouvez plus partager cette campagne."
        if note:
            message += f" Motif : {note}"
        envoyer_notification(partageur, "Clics annulés sur une campagne", message, category="danger",
                             link=url_for("dashboard_partageur"), push_async=True)

    db.session.commit()
    logger.warning(
        "[SIGNALEMENT] #%d : %d clic(s) annulé(s), %.0f FCFA repris, exclu=%s, partage=%d, admin=%d",
        signalement.id, nb, montant, exclure, share.id, current_user.id
    )
    flash(f"{nb} clic(s) annulé(s) et rendus à l'objectif de la campagne.", "success")
    return redirect(url_for("admin_signalements"))


@app.route("/admin/signalements/<int:signalement_id>/rejeter", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def rejeter_signalement(signalement_id):
    verifier_droits_admin("gerer_signalements")
    signalement = _signalement_en_attente(signalement_id)
    if not signalement:
        return redirect(url_for("admin_signalements"))

    note = bleach.clean((request.form.get("note_admin") or "").strip())[:2000]
    if not note:
        flash("Indiquez à l'annonceur pourquoi le signalement est rejeté.", "warning")
        return redirect(url_for("admin_signalements"))

    signalement.statut = "rejete"
    signalement.note_admin = note
    signalement.traite_par_admin_id = current_user.id
    signalement.traite_le = datetime.utcnow()

    annonceur = db.session.get(User, signalement.annonceur_id)
    if annonceur:
        envoyer_notification(
            annonceur,
            "Signalement examiné",
            f"Après vérification, les clics du partageur signalé sont maintenus. {note}",
            category="info",
            link=url_for("campagne_partageurs", campaign_id=signalement.share.campaign_id),
        )
    db.session.commit()
    flash("Signalement rejeté, l'annonceur est prévenu.", "success")
    return redirect(url_for("admin_signalements"))


# ==========================================
# SUPPRESSION D'UN COMPTE DÉSACTIVÉ
#
# Un compte désactivé bloque son email et son numéro WhatsApp : la personne
# ne peut ni se reconnecter ni se réinscrire. L'admin le supprime :
#   - compte sans aucune activité : suppression réelle ;
#   - sinon : l'email et le numéro sont libérés et le compte devient anonyme,
#     mais campagnes, paiements et mouvements de portefeuille restent en base
#     (comptabilité, litiges, FedaPay).
# ==========================================
DOMAINE_COMPTES_SUPPRIMES = "compte-supprime.pubwek.invalid"


def compte_supprime(user):
    return bool(user and user.email and user.email.endswith("@" + DOMAINE_COMPTES_SUPPRIMES))


app.jinja_env.globals["compte_supprime"] = compte_supprime


def activite_du_compte(user):
    """Ce qui empêche de supprimer réellement ce compte (liste vide : aucun)."""
    traces = []
    if Campaign.query.filter_by(user_id=user.id).first():
        traces.append("campagnes")
    if CampaignShare.query.filter_by(sharer_id=user.id).first():
        traces.append("partages")
    if (Transaction.query.filter_by(user_id=user.id).first()
            or WalletTransaction.query.filter_by(user_id=user.id).first()
            or WithdrawalRequest.query.filter_by(user_id=user.id).first()
            or RefundRequest.query.filter_by(user_id=user.id).first()):
        traces.append("mouvements d'argent")
    if abs(user.wallet_balance or 0.0) >= 0.01:
        traces.append("solde non nul")
    if DocumentCertification.query.filter_by(user_id=user.id).first():
        traces.append("documents certifiés")
    if User.query.filter_by(referrer_id=user.id).first():
        traces.append("filleuls")
    return traces


def anonymiser_compte(user):
    """Libère l'email et le numéro WhatsApp, empêche toute connexion.
    Les données liées restent en place. Ne fait pas de commit."""
    user.email = f"{user.id}-{secrets.token_hex(4)}@{DOMAINE_COMPTES_SUPPRIMES}"
    user.whatsapp_number = None
    user.password_hash = bcrypt.generate_password_hash(secrets.token_urlsafe(32)).decode("utf-8")
    user.is_disabled = True
    user.disabled_at = user.disabled_at or datetime.utcnow()
    user.classement_visible = user.commerce_visible = False
    user.nom_classement = user.nom_classement_cle = None
    PushSubscription.query.filter_by(user_id=user.id).delete()


def supprimer_compte_vide(user):
    """Suppression réelle d'un compte sans activité. Ne fait pas de commit."""
    ContactMessage.query.filter_by(user_id=user.id).update({"user_id": None})
    UploadedFile.query.filter_by(owner_id=user.id).delete()
    PushSubscription.query.filter_by(user_id=user.id).delete()
    UserSubscription.query.filter_by(user_id=user.id).delete()
    db.session.delete(user)


@app.route("/admin/comptes/<int:user_id>/supprimer", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def supprimer_compte_desactive(user_id):
    verifier_droits_admin("gerer_suppressions_compte")
    retour = redirect(request.referrer or url_for("admin_suppressions_compte"))

    utilisateur = db.session.get(User, user_id)
    if not utilisateur or compte_supprime(utilisateur):
        flash("Ce compte n'existe plus.", "warning")
        return retour
    if utilisateur.role not in ("annonceur", "partageur"):
        flash("Impossible de supprimer un compte administrateur.", "danger")
        return retour
    if not utilisateur.is_disabled:
        flash("Désactivez d'abord ce compte : seul un compte désactivé peut être supprimé.", "warning")
        return retour

    email = utilisateur.email
    traces = activite_du_compte(utilisateur)
    if not traces:
        try:
            with db.session.begin_nested():
                supprimer_compte_vide(utilisateur)
            db.session.commit()
            logger.warning("[ACTION ADMIN] Compte %s supprimé définitivement par admin id=%d", email, current_user.id)
            flash(f"Le compte {email} est supprimé. L'adresse et le numéro peuvent servir à une nouvelle inscription.", "success")
            return retour
        except Exception as e:
            db.session.rollback()
            logger.error("Suppression réelle du compte id=%d impossible, anonymisation : %s", user_id, e)
            utilisateur = db.session.get(User, user_id)
            traces = ["données liées"]

    anonymiser_compte(utilisateur)
    db.session.commit()
    logger.warning(
        "[ACTION ADMIN] Compte %s (id=%d) anonymisé par admin id=%d, conservé pour : %s",
        email, user_id, current_user.id, ", ".join(traces)
    )
    flash(
        f"L'email {email} et son numéro WhatsApp sont libérés : la personne peut se réinscrire. "
        f"Le compte est conservé sans identité ({', '.join(traces)}).",
        "success",
    )
    return retour


# ==========================================
# 🆕 ROUTE ADMIN : LISTE DES DEMANDES DE SUPPRESSION DE COMPTE
# ==========================================
@app.route("/admin/suppressions-compte")
@login_required
def admin_suppressions_compte():
    verifier_droits_admin("gerer_suppressions_compte")

    demandes = AccountDeletionRequest.query.order_by(AccountDeletionRequest.created_at.desc()).all()

    for d in demandes:
        d.demandeur = db.session.get(User, d.user_id)

    en_attente = [d for d in demandes if d.status == "pending"]
    traitees = [d for d in demandes if d.status != "pending"]
    for d in traitees:
        # Montant crédité sur le portefeuille pour ce remboursement et pas
        # encore annulé : permet de rattraper les remboursements payés deux
        # fois (virement manuel + crédit automatique de l'ancienne version).
        d.credit_portefeuille = credit_remboursement_actif(d) if d.status == "processed" else 0.0

    return render_template(
        "admin_suppressions_compte.html",
        en_attente=en_attente,
        traitees=traitees
    )


# ==========================================
# 🆕 ROUTE ADMIN : APPROUVER UNE DEMANDE — DÉSACTIVE LE COMPTE
# ==========================================
@app.route("/admin/suppressions-compte/<int:demande_id>/desactiver", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def desactiver_compte_suite_demande(demande_id):
    verifier_droits_admin("gerer_suppressions_compte")

    demande = (
        db.session.query(AccountDeletionRequest)
        .filter_by(id=demande_id)
        .with_for_update()
        .first()
    )
    if not demande:
        flash("Demande introuvable.", "danger")
        return redirect(url_for("admin_suppressions_compte"))

    if demande.status != "pending":
        flash("Cette demande a déjà été traitée.", "warning")
        return redirect(url_for("admin_suppressions_compte"))

    utilisateur = db.session.get(User, demande.user_id)
    if not utilisateur:
        flash("Le compte associé à cette demande est introuvable.", "danger")
        return redirect(url_for("admin_suppressions_compte"))

    # Jamais le super-admin ni un autre admin/sous-admin, même par accident
    # (ex: URL forgée) — cette action ne concerne que les comptes annonceur/partageur.
    if utilisateur.role not in ("annonceur", "partageur"):
        flash("Impossible de désactiver un compte administrateur via cette voie.", "danger")
        return redirect(url_for("admin_suppressions_compte"))

    note = request.form.get("admin_note", "").strip()

    utilisateur.is_disabled = True
    utilisateur.disabled_at = datetime.utcnow()
    utilisateur.disabled_by_admin_id = current_user.id

    demande.status = "approved"
    demande.admin_notes = bleach.clean(note) if note else "Compte désactivé suite à la demande de suppression."
    demande.processed_by_admin_id = current_user.id
    demande.processed_at = datetime.utcnow()

    db.session.commit()

    logger.warning(
        "[ACTION ADMIN] Compte id=%d (%s) désactivé suite à la demande #%d par admin id=%d",
        utilisateur.id, utilisateur.email, demande.id, current_user.id
    )

    flash(f"Le compte de {utilisateur.email} a été désactivé.", "success")
    return redirect(url_for("admin_suppressions_compte"))


# ==========================================
# 🆕 ROUTE ADMIN : REFUSER UNE DEMANDE DE SUPPRESSION — COMPTE INCHANGÉ
# ==========================================
@app.route("/admin/suppressions-compte/<int:demande_id>/refuser", methods=["POST"])
@login_required
@limiter.limit("60 per hour")
def refuser_suppression_compte(demande_id):
    verifier_droits_admin("gerer_suppressions_compte")

    demande = (
        db.session.query(AccountDeletionRequest)
        .filter_by(id=demande_id)
        .with_for_update()
        .first()
    )
    if not demande:
        flash("Demande introuvable.", "danger")
        return redirect(url_for("admin_suppressions_compte"))

    if demande.status != "pending":
        flash("Cette demande a déjà été traitée.", "warning")
        return redirect(url_for("admin_suppressions_compte"))

    motif = request.form.get("admin_note", "").strip()
    if not motif:
        flash("Veuillez indiquer un motif de refus.", "warning")
        return redirect(url_for("admin_suppressions_compte"))

    demande.status = "rejected"
    demande.admin_notes = bleach.clean(motif)
    demande.processed_by_admin_id = current_user.id
    demande.processed_at = datetime.utcnow()

    db.session.commit()

    logger.info(
        "[SUPPRESSION COMPTE] Demande #%d refusée par admin id=%d (motif: %s)",
        demande.id, current_user.id, motif
    )

    flash("Demande refusée. Le compte reste actif.", "success")
    return redirect(url_for("admin_suppressions_compte"))




# Secondes accordées à un serveur de push pour répondre, par appareil : sans
# limite, un serveur muet bloquerait la requête ou l'un des threads d'envoi.
DELAI_MAX_PUSH = 10
# Secondes pendant lesquelles le serveur de push garde le message pour un
# téléphone éteint ou hors ligne (0, valeur par défaut : message perdu).
DUREE_VIE_PUSH = 12 * 3600


def envoyer_push(user, title, message, link=None):
    """
    Envoie une notification push réelle à TOUS les abonnements actifs de
    cet utilisateur (plusieurs appareils possibles). Best-effort : une
    erreur d'envoi (abonnement expiré, navigateur ayant révoqué l'accès...)
    ne doit jamais casser le flux métier qui l'a déclenchée.

    Un abonnement qui répond 404/410 (expiré côté navigateur) est supprimé
    silencieusement : il ne sert plus à rien de réessayer dessus.
    """
    if not (VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and VAPID_CLAIM_EMAIL):
        return  # Notifications push non configurées, on ignore simplement

    abonnements = PushSubscription.query.filter_by(user_id=user.id).all()
    if not abonnements:
        return

    payload = json.dumps({
        "title": title,
        "body": message,
        "url": link or "/",
    })

    for abo in abonnements:
        try:
            webpush(
                subscription_info={
                    "endpoint": abo.endpoint,
                    "keys": {"p256dh": abo.p256dh, "auth": abo.auth},
                },
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_CLAIM_EMAIL},
                timeout=DELAI_MAX_PUSH,
                ttl=DUREE_VIE_PUSH,
            )
            abo.last_used_at = datetime.utcnow()
        except WebPushException as e:
            statut = getattr(e.response, "status_code", None)
            if statut in (404, 410):
                # Abonnement expiré ou révoqué côté navigateur : inutile de le garder
                db.session.delete(abo)
            else:
                logger.warning(
                    "[PUSH] Échec d'envoi (user_id=%d, statut=%s) : %s",
                    user.id, statut, e
                )
        except Exception as e:
            logger.warning("[PUSH] Erreur inattendue (user_id=%d) : %s", user.id, e)

    try:
        db.session.commit()
    except Exception as e:
        logger.error("[PUSH] Erreur commit après envoi : %s", e)
        db.session.rollback()


# =========================================================================
# 🆕 ENVOI PUSH EN ARRIÈRE-PLAN
#
# Un envoi push est un appel réseau (plusieurs centaines de ms). Fait dans la
# requête d'un clic, il retarde le visiteur ET les alertes suivantes. Ce petit
# groupe de threads (8 au maximum en parallèle) les envoie hors de la requête.
# =========================================================================
push_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="push")


def envoyer_push_async(user_id, title, message, link=None):
    """Envoie un push hors de la requête en cours. On ne transmet que l'id de
    l'utilisateur : un objet SQLAlchemy ne doit jamais passer d'un thread à un
    autre, le thread recharge donc l'utilisateur dans sa propre session."""
    def _travail():
        try:
            with app.app_context():
                user = db.session.get(User, user_id)
                if user:
                    envoyer_push(user, title, message, link=link)
        except Exception as e:
            logger.warning("[PUSH] Échec d'envoi en arrière-plan (user_id=%s) : %s", user_id, e)

    push_executor.submit(_travail)


def envoyer_notification(user, title, message, category="info", link=None, push_async=False):
    """
    Point d'entrée unique pour notifier un utilisateur : crée la Notification
    en base (visible dans l'app, comportement inchangé) ET envoie le push
    réel (visible même app fermée). À utiliser à la place de tout
    `db.session.add(Notification(...))` direct.
    Ne fait volontairement AUCUN commit : l'appelant garde le contrôle de
    sa transaction, exactement comme avant avec db.session.add().

    push_async=True : le push part en arrière-plan au lieu de bloquer la
    requête (à utiliser pour les envois en série à de nombreux utilisateurs).
    Par défaut False : comportement d'origine strictement inchangé.
    """
    notif = Notification(
        user_id=user.id,
        title=title,
        message=message,
        category=category,
        link=link,
        is_read=False
    )
    db.session.add(notif)
    if push_async:
        envoyer_push_async(user.id, title, message, link=link)
    else:
        envoyer_push(user, title, message, link=link)
    return notif


def creer_notifications(user_ids, title, message, category="info", link=None):
    """La même notification pour de nombreux utilisateurs, écrite en une fois.
    Comme envoyer_notification, ne fait aucun commit. Le push est à part :
    voir envoyer_push_groupe, à appeler après le commit."""
    db.session.add_all([
        Notification(user_id=user_id, title=title, message=message,
                     category=category, link=link, is_read=False)
        for user_id in user_ids
    ])


def envoyer_push_groupe(user_ids, title, message, link=None):
    """Push en arrière-plan à ceux de ces utilisateurs qui ont un appareil
    abonné. À appeler après le commit : un échec ici n'annule rien."""
    if not (VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY and VAPID_CLAIM_EMAIL):
        return
    try:
        for lot in par_lots(user_ids):
            abonnes = (
                db.session.query(PushSubscription.user_id)
                .filter(PushSubscription.user_id.in_(lot))
                .distinct()
                .all()
            )
            for (user_id,) in abonnes:
                envoyer_push_async(user_id, title, message, link=link)
    except Exception as e:
        logger.error("[PUSH] Échec de l'envoi groupé : %s", e)
        db.session.rollback()


def notifier_admins_avec_permission(permission, title, message, category="info", link=None):
    """
    Notifie le super-admin (toujours concerné, comme verifier_droits_admin)
    et chaque sous-admin actif ayant EXPLICITEMENT `permission` — jamais un
    sous-admin qui ne l'a pas, même s'il a accès à la page d'accueil admin.
    """
    destinataires = User.query.filter(
        db.or_(
            User.role == "admin",
            db.and_(User.role == "sous_admin", User.is_active_admin.is_(True))
        )
    ).all()
    for u in destinataires:
        if u.has_permission(permission):
            envoyer_notification(u, title, message, category=category, link=link)


def envoyer_email_contact_async(app, contact_msg_id):
    """Notifie l'équipe Pubwek par email (API Resend) qu'un nouveau message
    de contact vient d'arriver. Best-effort : si Resend échoue, le message
    reste de toute façon en base, consultable depuis /admin/contacts.
    """
    with app.app_context():
        contact_msg = db.session.get(ContactMessage, contact_msg_id)
        if not contact_msg:
            return
        try:
            response = requests.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {current_app.config['RESEND_API_KEY']}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": "Pubwek <noreply@pubwek.com>",
                    "to": ["pubwek1@gmail.com"],
                    "reply_to": contact_msg.email,
                    "subject": f"Nouveau message de contact : {contact_msg.subject or 'Sans objet'}",
                    "text": (
                        f"Nom : {contact_msg.name}\n"
                        f"Email : {contact_msg.email}\n"
                        f"Objet : {contact_msg.subject or '(non précisé)'}\n\n"
                        f"Message :\n{contact_msg.message}\n\n"
                        f"Voir dans l'admin : /admin/contacts"
                    ),
                },
                timeout=10,
            )
            if response.status_code >= 400:
                logger.error("Échec notification contact (Resend %s) : %s", response.status_code, response.text)
        except Exception as e:
            logger.error("Échec envoi notification contact : %s", e)



@app.route("/contact", methods=["GET", "POST"])
@limiter.limit("20 per hour", methods=["POST"])
def contact():
    if request.method == "POST":
        # 🆕 Piège à robots (champ invisible) : un robot le remplit, un humain
        # ne le voit pas. On fait comme si tout allait bien, sans rien enregistrer.
        if request.form.get("site_web", "").strip():
            logger.info("[CONTACT] Message de robot ignoré (piège rempli), ip=%s", ip_client())
            flash("Votre message a bien été envoyé ! Nous vous répondrons dans les plus brefs délais.", "success")
            return redirect(url_for("contact"))

        name = bleach.clean(request.form.get("name", "").strip())
        email = request.form.get("email", "").strip()
        subject = bleach.clean(request.form.get("subject", "").strip())
        message = bleach.clean(request.form.get("message", "").strip())

        if not name or not email or not message:
            flash("Veuillez remplir tous les champs obligatoires.", "danger")
            return render_template("contact.html", name=name, email=email, subject=subject, message=message)

        if len(message) > 3000:
            flash("Votre message est trop long (3000 caractères maximum).", "warning")
            return render_template("contact.html", name=name, email=email, subject=subject, message=message)

        # Validation basique de l'email
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            flash("Veuillez saisir une adresse email valide.", "danger")
            return render_template("contact.html", name=name, email=email, subject=subject, message=message)

        contact_msg = ContactMessage(
            name=name[:150],
            email=email[:120],
            subject=subject[:200] if subject else None,
            message=message,
            user_id=current_user.id if current_user.is_authenticated else None,
            ip=ip_client(),
        )
        db.session.add(contact_msg)
        db.session.commit()

        # Notification interne + push à tous les admins/sous-admins habilités
        # (permission "gerer_contacts") — même mécanisme que pour les
        # remboursements ou les retraits.
        notifier_admins_avec_permission(
            "gerer_contacts",
            "Nouveau message de contact",
            f"{contact_msg.name} ({contact_msg.email}) a envoyé un message : « {contact_msg.subject or contact_msg.message[:60]} »",
            category="info",
            link=url_for("admin_contacts"),
        )
        db.session.commit()

        flash("Votre message a bien été envoyé ! Nous vous répondrons dans les plus brefs délais.", "success")
        return redirect(url_for("contact"))

    return render_template("contact.html")


# ==========================================
# 🆕 ROUTE ADMIN : LISTE DES MESSAGES DE CONTACT (fils de conversation)
# ==========================================
def fil_conversation(m):
    """Liste chronologique des messages d'une conversation de support :
    message initial, ancienne réponse unique (avant les fils), puis échanges."""
    fil = [dict(sens="client", corps=m.message, date=m.created_at, auteur=m.name)]
    if m.admin_reply:  # réponse envoyée avant l'arrivée des fils de conversation
        fil.append(dict(sens="admin", corps=m.admin_reply, date=m.replied_at or m.created_at,
                        auteur=(m.replied_by.pseudo or m.replied_by.email) if m.replied_by else "Pubwek"))
    for e in m.echanges:
        auteur = m.name if e.sens == "client" else ((e.admin.pseudo or e.admin.email) if e.admin else "Pubwek")
        fil.append(dict(sens=e.sens, corps=e.corps, date=e.created_at, auteur=auteur))
    return fil


@app.route("/admin/contacts")
@login_required
def admin_contacts():
    verifier_droits_admin("gerer_contacts")

    try:
        reparer_contenus_manquants()
    except Exception as e:
        db.session.rollback()
        logger.exception("[SUPPORT] Réparation des contenus manquants impossible : %s", e)

    messages = ContactMessage.query.order_by(ContactMessage.created_at.desc()).all()

    for m in messages:
        m.demandeur = db.session.get(User, m.user_id) if m.user_id else None
        m.fil = fil_conversation(m)
        m.derniere_activite = max(x["date"] for x in m.fil if x["date"])

    nouveaux = sorted((m for m in messages if not m.archive_le and m.status == "nouveau"),
                      key=lambda m: m.derniere_activite, reverse=True)
    traites = sorted((m for m in messages if not m.archive_le and m.status != "nouveau"),
                     key=lambda m: m.derniere_activite, reverse=True)
    archives = sorted((m for m in messages if m.archive_le), key=lambda m: m.archive_le, reverse=True)

    return render_template(
        "admin_contacts.html",
        nouveaux=nouveaux,
        traites=traites,
        archives=archives,
        support_email=current_app.config.get("SUPPORT_EMAIL") or "support@pubwek.com",
    )


# ==========================================
# ROUTES ADMIN : RÉPONDU AILLEURS, SPAM, ARCHIVER, SORTIR DES ARCHIVES
# ==========================================
@app.route("/admin/contacts/<int:message_id>/<action>", methods=["POST"])
@login_required
@limiter.limit("120 per hour")
def classer_message_contact(message_id, action):
    verifier_droits_admin("gerer_contacts")
    msg = db.session.get(ContactMessage, message_id)
    if not msg or action not in ("repondu-ailleurs", "spam", "archiver", "desarchiver"):
        abort(404)

    if action == "repondu-ailleurs":
        # Réponse donnée par WhatsApp ou téléphone : le message passe dans
        # « Traités », sans email envoyé.
        msg.status = "traite"
        msg.replied_at = datetime.utcnow()
        msg.replied_by_admin_id = current_user.id
        flash(f"Message de {msg.name} marqué comme répondu.", "success")
    elif action == "spam":
        # 🆕 Spam : archivé sans réponse. Les emails suivants du même
        # expéditeur sur ce fil restent rangés, sans notifier les admins.
        msg.status = "spam"
        msg.archive_le = datetime.utcnow()
        flash(f"Message de {msg.name} classé comme spam.", "success")
    elif action == "archiver":
        msg.archive_le = datetime.utcnow()
        flash(f"Message de {msg.name} archivé.", "success")
    else:
        msg.archive_le = None
        if msg.status == "spam":
            msg.status = "nouveau"
        flash(f"Message de {msg.name} sorti des archives.", "success")
    db.session.commit()
    return redirect(url_for("admin_contacts"))


# ==========================================
# 🆕 ROUTE ADMIN : RÉPONDRE DANS UNE CONVERSATION DE SUPPORT
# ==========================================
@app.route("/admin/contacts/<int:message_id>/repondre", methods=["POST"])
@login_required
@limiter.limit("30 per hour")
def repondre_message_contact(message_id):
    verifier_droits_admin("gerer_contacts")

    msg = db.session.get(ContactMessage, message_id)
    if not msg:
        flash("Message introuvable.", "danger")
        return redirect(url_for("admin_contacts"))

    reply_text = request.form.get("reply_message", "").strip()
    if not reply_text:
        flash("Veuillez rédiger une réponse avant de l'envoyer.", "warning")
        return redirect(url_for("admin_contacts"))

    if len(reply_text) > 5000:
        flash("La réponse est trop longue (5000 caractères maximum).", "warning")
        return redirect(url_for("admin_contacts"))

    # Plusieurs réponses possibles : chaque réponse est un nouvel échange du fil.
    echange = ContactEchange(
        contact_message_id=msg.id,
        sens="admin",
        corps=bleach.clean(reply_text),
        admin_id=current_user.id,
    )
    db.session.add(echange)
    msg.replied_at = datetime.utcnow()
    msg.replied_by_admin_id = current_user.id
    msg.status = "traite"
    msg.archive_le = None
    db.session.commit()

    if current_app.config.get("RESEND_API_KEY"):
        thread = threading.Thread(
            target=envoyer_email_reponse_contact_async,
            args=(current_app._get_current_object(), echange.id)
        )
        thread.daemon = True
        thread.start()
        flash(f"Réponse envoyée à {msg.email}.", "success")
    else:
        flash(
            "Réponse enregistrée, mais l'envoi automatique d'email est indisponible "
            "pour le moment (RESEND_API_KEY manquante).",
            "warning"
        )

    logger.info(
        "[CONTACT] Réponse envoyée au message #%d par admin id=%d",
        msg.id, current_user.id
    )
    return redirect(url_for("admin_contacts"))


def sujet_reponse_support(msg):
    """Objet de nos réponses : « Re: <objet> [#12] ». Le repère [#12] permet de
    rattacher la réponse du client à la bonne conversation."""
    objet = (msg.subject or "Votre message à Pubwek").strip()
    objet = re.sub(r"^\s*((re|tr|fwd?)\s*:\s*)+", "", objet, flags=re.I)
    objet = re.sub(r"\s*\[#\d+\]\s*$", "", objet)
    return f"Re: {objet} [#{msg.id}]"


def construire_email_reponse_support(echange):
    """Construit l'email Resend d'une réponse admin (testable sans réseau)."""
    msg = echange.conversation
    support = current_app.config.get("SUPPORT_EMAIL") or "support@pubwek.com"

    # Dernier email reçu du client : notre réponse s'affiche dans le même fil
    # de sa boîte mail (en-têtes In-Reply-To / References).
    ids = [msg.message_id_email] + [e.message_id_email for e in msg.echanges if e.sens == "client"]
    ids = [i for i in ids if i]

    donnees = {
        "from": f"Support Pubwek <{support}>",
        "to": [msg.email],
        "reply_to": support,
        "subject": sujet_reponse_support(msg),
        "text": (
            f"Bonjour {msg.name},\n\n"
            f"{echange.corps}\n\n"
            f"L'équipe Pubwek\n"
            f"{support}\n\n"
            f"Pour nous répondre, répondez simplement à cet email."
        ),
    }
    if ids:
        donnees["headers"] = {"In-Reply-To": ids[-1], "References": " ".join(ids[-5:])}
    return donnees


def envoyer_email_reponse_contact_async(app, echange_id):
    """Envoie une réponse admin au client, via l'API Resend.
    Best-effort : la réponse reste de toute façon enregistrée dans le fil."""
    with app.app_context():
        echange = db.session.get(ContactEchange, echange_id)
        if not echange or echange.sens != "admin":
            return
        try:
            donnees = construire_email_reponse_support(echange)
            entetes = {
                "Authorization": f"Bearer {current_app.config['RESEND_API_KEY']}",
                "Content-Type": "application/json",
            }
            response = requests.post("https://api.resend.com/emails", headers=entetes, json=donnees, timeout=10)
            if response.status_code == 422 and "headers" in donnees:
                # En-têtes de fil refusés : on envoie quand même la réponse.
                donnees.pop("headers")
                response = requests.post("https://api.resend.com/emails", headers=entetes, json=donnees, timeout=10)
            if response.status_code >= 400:
                logger.error("Échec envoi réponse contact #%d (Resend %s) : %s",
                             echange.contact_message_id, response.status_code, response.text)
            else:
                logger.info("Réponse envoyée au message de contact #%d", echange.contact_message_id)
        except Exception as e:
            logger.error("Échec envoi réponse contact #%d : %s", echange.contact_message_id, e)


# ==========================================
# 🆕 WEBHOOK RESEND : EMAILS REÇUS SUR support@pubwek.com
#
# Resend → Domains → Receiving reçoit les emails du domaine et appelle ce
# webhook (événement email.received). Le webhook ne contient que l'en-tête
# de l'email : le corps est relu par l'API (GET /emails/receiving/<id>).
# Chaque email devient un échange « client » dans /admin/contacts.
# ==========================================
def verifier_signature_resend(secret, svix_id, svix_timestamp, svix_signature, corps_brut, maintenant=None):
    """Signature Svix utilisée par Resend : HMAC-SHA256 (clé = partie base64
    après « whsec_ ») de « <svix-id>.<svix-timestamp>.<corps> », en base64.
    L'en-tête svix-signature contient une ou plusieurs entrées « v1,<sig> »."""
    if not (secret and svix_id and svix_timestamp and svix_signature):
        return False
    try:
        horodatage = int(svix_timestamp)
    except ValueError:
        return False
    maintenant = maintenant if maintenant is not None else time.time()
    if abs(maintenant - horodatage) > 300:  # 5 minutes : bloque les rejeux
        return False
    try:
        cle = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    except Exception:
        return False
    signe = f"{svix_id}.{svix_timestamp}.".encode("utf-8") + corps_brut
    attendu = base64.b64encode(hmac.new(cle, signe, hashlib.sha256).digest()).decode()
    for entree in svix_signature.split():
        version, _, sig = entree.partition(",")
        if version == "v1" and hmac.compare_digest(sig, attendu):
            return True
    return False


def extraire_adresse_email(valeur):
    """« Awa K. <awa@x.com> » → ("Awa K.", "awa@x.com")."""
    if isinstance(valeur, dict):
        return (valeur.get("name") or "").strip(), (valeur.get("email") or valeur.get("address") or "").strip().lower()
    valeur = (valeur or "").strip()
    m = re.match(r'^\s*"?([^"<]*?)"?\s*<([^>]+)>\s*$', valeur)
    if m:
        return m.group(1).strip(), m.group(2).strip().lower()
    return "", valeur.lower()


def entete_email(entetes, nom):
    """Valeur d'un en-tête, quel que soit le format renvoyé (dict ou liste)."""
    if isinstance(entetes, dict):
        for cle, val in entetes.items():
            if cle.lower() == nom.lower():
                return val if isinstance(val, str) else (val[0] if val else "")
    elif isinstance(entetes, list):
        for h in entetes:
            if isinstance(h, dict) and (h.get("name") or "").lower() == nom.lower():
                return h.get("value") or ""
    return ""


_CITATION_EMAIL = re.compile(
    r"^\s*(le\s.+|on\s.+|-{2,}\s*(message d'origine|original message|forwarded message).*|de\s*:.+|from\s*:.+)$",
    re.I,
)


def nettoyer_corps_email(texte, html_brut=""):
    """Texte lisible de l'email du client, sans la citation de nos messages."""
    if not texte and html_brut:
        sans_balises = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", html_brut)
        texte = html.unescape(bleach.clean(sans_balises, tags=[], strip=True))
    texte = (texte or "").replace("\r\n", "\n").replace("\r", "\n")
    lignes = texte.split("\n")
    gardees = []
    for i, ligne in enumerate(lignes):
        suite = ligne + " " + (lignes[i + 1] if i + 1 < len(lignes) else "")
        if ligne.lstrip().startswith(">"):
            break
        if _CITATION_EMAIL.match(ligne) and (
            re.search(r"(écrit|wrote)\s*:", suite, re.I) or re.match(r"^\s*-{2,}", ligne)
            or re.match(r"^\s*(de|from)\s*:", ligne, re.I)
        ):
            break
        gardees.append(ligne)
    propre = "\n".join(gardees).strip()
    propre = re.sub(r"\n{3,}", "\n\n", propre)
    if not propre:
        propre = texte.strip()
    return bleach.clean(propre)[:20000]


def trouver_conversation_support(expediteur, objet):
    """Conversation à laquelle rattacher un email reçu : repère [#12] dans
    l'objet (si l'expéditeur est bien le bon), sinon la dernière conversation
    récente de cette adresse. None = nouvelle conversation."""
    m = re.search(r"\[#(\d+)\]", objet or "")
    if m:
        conv = db.session.get(ContactMessage, int(m.group(1)))
        if conv and conv.email.strip().lower() == expediteur:
            return conv
    limite = datetime.utcnow() - timedelta(days=60)
    return (ContactMessage.query
            .filter(func.lower(ContactMessage.email) == expediteur, ContactMessage.created_at >= limite)
            .order_by(ContactMessage.created_at.desc())
            .first())


def lire_email_recu_resend(email_id):
    """Contenu complet d'un email reçu (texte, HTML, en-têtes) via l'API Resend."""
    r = requests.get(
        f"https://api.resend.com/emails/receiving/{urllib.parse.quote(str(email_id), safe='')}",
        headers={"Authorization": f"Bearer {current_app.config['RESEND_API_KEY']}"},
        timeout=10,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Resend {r.status_code} : {r.text[:200]}")
    return r.json()


MARQUEUR_CONTENU_MANQUANT = "(Le contenu de cet email n'a pas pu être récupéré automatiquement. "


def reparer_contenus_manquants(limite=5):
    """Relit chez Resend les emails enregistrés sans leur contenu (ex. clé API
    limitée à l'envoi au moment de la réception) et remplace le texte de
    secours par le vrai message. Appelé à l'ouverture de /admin/contacts."""
    if not current_app.config.get("RESEND_API_KEY"):
        return
    motif = MARQUEUR_CONTENU_MANQUANT + "%"
    a_reparer = (
        ContactMessage.query.filter(ContactMessage.resend_email_id.isnot(None),
                                    ContactMessage.message.like(motif)).limit(limite).all()
        + ContactEchange.query.filter(ContactEchange.resend_email_id.isnot(None),
                                      ContactEchange.corps.like(motif)).limit(limite).all()
    )[:limite]
    for objet in a_reparer:
        try:
            contenu = lire_email_recu_resend(objet.resend_email_id)
        except Exception as e:
            logger.warning("[SUPPORT] Contenu de l'email %s toujours illisible : %s", objet.resend_email_id, e)
            continue
        corps = nettoyer_corps_email(contenu.get("text") or "", contenu.get("html") or "") or "(email vide)"
        if isinstance(objet, ContactMessage):
            objet.message = corps
            objet.subject = objet.subject or (bleach.clean((contenu.get("subject") or "").strip())[:200] or None)
        else:
            objet.corps = corps
    if a_reparer:
        db.session.commit()


def contenu_de_secours(meta, raison):
    """Si le contenu ne peut pas être relu chez Resend (clé API limitée à
    l'envoi, panne…), l'email arrive quand même dans Pubwek avec l'expéditeur
    et l'objet du webhook, et la raison s'affiche pour l'admin."""
    contenu = dict(meta)
    if not (meta.get("text") or meta.get("html")):
        contenu["text"] = (
            MARQUEUR_CONTENU_MANQUANT +
            "Lisez-le dans Resend → E-mails → Réception, puis répondez ici.)\n"
            f"Raison technique : {raison}"
        )
    return contenu


def enregistrer_email_recu(email_id, meta, contenu):
    """Range un email reçu dans /admin/contacts. Retourne la conversation, ou
    None si l'email est ignoré (doublon, envoi automatique, boucle)."""
    if ContactEchange.query.filter_by(resend_email_id=email_id).first() or \
            ContactMessage.query.filter_by(resend_email_id=email_id).first():
        return None  # Resend a renvoyé le même webhook

    entetes = contenu.get("headers") or {}
    auto = (entete_email(entetes, "Auto-Submitted") or "no").lower()
    if auto != "no":
        logger.info("[SUPPORT] Email automatique ignoré (%s).", auto)
        return None

    nom, expediteur = extraire_adresse_email(contenu.get("from") or meta.get("from"))
    support = (current_app.config.get("SUPPORT_EMAIL") or "support@pubwek.com").lower()
    domaine = support.split("@")[-1]
    if not expediteur or "@" not in expediteur or expediteur.endswith("@" + domaine):
        return None  # pas d'adresse, ou email de nos propres adresses (boucle)

    objet = bleach.clean((contenu.get("subject") or meta.get("subject") or "").strip())[:200]
    corps = nettoyer_corps_email(contenu.get("text") or "", contenu.get("html") or "")
    message_id = (contenu.get("message_id") or meta.get("message_id")
                  or entete_email(entetes, "Message-ID") or "")[:255] or None

    conv = trouver_conversation_support(expediteur, objet)
    if conv:
        db.session.add(ContactEchange(contact_message_id=conv.id, sens="client", corps=corps or "(email vide)",
                                      resend_email_id=email_id, message_id_email=message_id))
        if conv.status != "spam":
            conv.status = "nouveau"
            conv.archive_le = None
    else:
        utilisateur = User.query.filter(func.lower(User.email) == expediteur).first()
        conv = ContactMessage(
            name=bleach.clean(nom or expediteur.split("@")[0])[:150],
            email=expediteur[:120],
            subject=objet or None,
            message=corps or "(email vide)",
            user_id=utilisateur.id if utilisateur else None,
            origine="email",
            resend_email_id=email_id,
            message_id_email=message_id,
        )
        db.session.add(conv)
    db.session.flush()

    if conv.status != "spam":
        notifier_admins_avec_permission(
            "gerer_contacts",
            "Nouvel email au support",
            f"{conv.name} ({conv.email}) : « {(objet or corps)[:60]} »",
            category="info",
            link=url_for("admin_contacts"),
        )
    db.session.commit()
    return conv


@app.route("/webhooks/resend-inbound", methods=["POST"])
@csrf.exempt
@limiter.exempt
def webhook_resend_inbound():
    secret = current_app.config.get("RESEND_WEBHOOK_SECRET") or ""
    if not secret or not current_app.config.get("RESEND_API_KEY"):
        logger.error("[SECURITE] Webhook Resend reçu mais RESEND_WEBHOOK_SECRET ou RESEND_API_KEY manquant.")
        abort(503)

    corps_brut = request.get_data()
    if not verifier_signature_resend(secret, request.headers.get("svix-id", ""),
                                     request.headers.get("svix-timestamp", ""),
                                     request.headers.get("svix-signature", ""), corps_brut):
        logger.warning("[SECURITE] Webhook Resend rejeté : signature invalide.")
        abort(401)

    evenement = request.get_json(silent=True) or {}
    if evenement.get("type") != "email.received":
        return jsonify({"ok": True}), 200  # autres événements : rien à faire

    meta = evenement.get("data") or {}
    email_id = str(meta.get("email_id") or meta.get("id") or "")
    if not email_id:
        return jsonify({"ok": True}), 200

    try:
        try:
            contenu = lire_email_recu_resend(email_id)
        except Exception as e:
            logger.error("[SUPPORT] Lecture du contenu de l'email %s impossible : %s", email_id, e)
            contenu = contenu_de_secours(meta, str(e)[:300])
        conv = enregistrer_email_recu(email_id, meta, contenu)
        if conv:
            logger.info("[SUPPORT] Email %s rangé dans la conversation #%d.", email_id, conv.id)
    except Exception as e:
        db.session.rollback()
        logger.exception("Erreur traitement email reçu %s : %s", email_id, e)
        return jsonify({"ok": False}), 500  # Resend réessaiera

    return jsonify({"ok": True}), 200



# ==========================================
# 🆕 ROUTE : EXPORT PDF — MES RETRAITS (PARTAGEUR)
# ==========================================
           


# Lancement du nettoyage automatique des fichiers anciens
with app.app_context():
    lancer_nettoyage_periodique(app, app.config["UPLOAD_FOLDER"])

# 🆕 Lancement du rappel automatique des preuves de fin de journée en retard
with app.app_context():
    lancer_rappels_preuves_periodique(app)

# 🆕 Lancement du rappel automatique de republication quotidienne du statut
with app.app_context():
    lancer_rappels_republication_periodique(app)


# =========================================================================
# 🚀 Point d'entrée
# =========================================================================

@app.errorhandler(429)
def trop_de_requetes(e):
    """Limite de requêtes atteinte : une page lisible plutôt que le message
    technique par défaut, et du JSON pour les appels faits en JavaScript."""
    delai = "dans quelques minutes"
    try:
        fenetre = e.limit.limit.get_expiry()
        if fenetre <= 60:
            delai = "dans une minute"
        elif fenetre >= 3600:
            delai = "dans une heure"
    except Exception:
        pass
    message = f"Trop de tentatives en peu de temps. Réessayez {delai}."
    attend_du_json = (
        request.is_json
        or request.path.endswith("_ajax")
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or request.accept_mimetypes.best == "application/json"
    )
    if attend_du_json:
        return jsonify({"success": False, "error": message}), 429
    return render_template("trop_de_requetes.html", delai=delai), 429


if __name__ == "__main__":
    # FIX: debug=False en production. Pour dev local uniquement, passez DEBUG=true en variable d'env.
    debug_mode = os.environ.get("FLASK_DEBUG", "false").lower() == "true"
    app.run(debug=debug_mode, threaded=True)
