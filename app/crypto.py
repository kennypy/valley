"""Symmetric encryption for secrets that must be recoverable (e.g., webhook signing keys)."""

import base64
import hashlib

from cryptography.fernet import Fernet

from app.config import settings


def _get_fernet() -> Fernet:
    """Derive a Fernet key from the dedicated WEBHOOK_ENCRYPTION_KEY (or SECRET_KEY fallback)."""
    source_key = settings.WEBHOOK_ENCRYPTION_KEY or settings.SECRET_KEY
    key = hashlib.sha256(source_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_secret(plaintext: str) -> str:
    """Encrypt a secret for storage. Returns a Fernet token string."""
    return _get_fernet().encrypt(plaintext.encode()).decode()


def decrypt_secret(ciphertext: str) -> str:
    """Decrypt a stored secret. Returns the original plaintext."""
    return _get_fernet().decrypt(ciphertext.encode()).decode()
