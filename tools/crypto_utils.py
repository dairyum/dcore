import os
import base64
import hashlib
import logging
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend

log = logging.getLogger("crypto_utils")

def get_encryption_key() -> bytes:
    """Get or auto-generate encryption key."""
    key_hex = os.getenv("MASTER_ENCRYPTION_KEY")
    if key_hex:
        return bytes.fromhex(key_hex)

    new_key = os.urandom(32).hex()
    os.environ["MASTER_ENCRYPTION_KEY"] = new_key
    log.critical("MASTER_ENCRYPTION_KEY not in .env! A temporary key was generated. ALL ENCRYPTED DATA WILL BE LOST ON RESTART. Set MASTER_ENCRYPTION_KEY in .env immediately.")
    return bytes.fromhex(new_key)


def encrypt_private_key(private_key: str) -> str:
    """
    Encrypt a private key using AES-256-GCM.
    
    Args:
        private_key: Plain text private key (WIF format)
    
    Returns:
        Base64 encoded string: nonce + tag + ciphertext
    """
    key = get_encryption_key()
    nonce = os.urandom(12)  # 96-bit nonce for GCM
    
    cipher = Cipher(
        algorithms.AES(key),
        modes.GCM(nonce),
        backend=default_backend()
    )
    encryptor = cipher.encryptor()
    
    private_key_bytes = private_key.encode('utf-8')
    ciphertext = encryptor.update(private_key_bytes) + encryptor.finalize()
    
    # Combine nonce + tag + ciphertext
    encrypted = nonce + encryptor.tag + ciphertext
    
    return base64.b64encode(encrypted).decode('utf-8')


def decrypt_private_key(encrypted_data: str) -> str:
    """
    Decrypt a private key using AES-256-GCM.
    
    Args:
        encrypted_data: Base64 encoded string: nonce + tag + ciphertext
    
    Returns:
        Plain text private key (WIF format)
    """
    key = get_encryption_key()
    
    # Decode base64
    encrypted = base64.b64decode(encrypted_data.encode('utf-8'))
    
    # Extract nonce (12 bytes) and tag (16 bytes)
    nonce = encrypted[:12]
    tag = encrypted[12:28]
    ciphertext = encrypted[28:]
    
    cipher = Cipher(
        algorithms.AES(key),
        modes.GCM(nonce, tag),
        backend=default_backend()
    )
    decryptor = cipher.decryptor()
    
    private_key_bytes = decryptor.update(ciphertext) + decryptor.finalize()
    
    return private_key_bytes.decode('utf-8')


def is_encrypted(value: str) -> bool:
    """
    Check if a value is already encrypted (base64 format).
    
    Simple heuristic: encrypted values are base64 strings.
    """
    if not value:
        return False
    
    try:
        # Try to decode as base64
        decoded = base64.b64decode(value.encode('utf-8'))
        # Encrypted format: nonce (12) + tag (16) + ciphertext (min 1) = at least 29 bytes
        return len(decoded) >= 29
    except Exception:
        return False


def encrypt_if_needed(private_key: str) -> str:
    """
    Encrypt only if not already encrypted.
    
    Useful for migration - handles both encrypted and unencrypted data.
    """
    if is_encrypted(private_key):
        return private_key
    return encrypt_private_key(private_key)


def decrypt_if_needed(encrypted_or_plain: str) -> str:
    """
    Decrypt if encrypted, return as-is if plain text.
    
    Useful for backwards compatibility during migration.
    """
    if is_encrypted(encrypted_or_plain):
        return decrypt_private_key(encrypted_or_plain)
    return encrypted_or_plain
