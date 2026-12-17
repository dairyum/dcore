import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from urllib.parse import parse_qsl

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding


def telegram_user(init_data, bot_token, now=None):
    if not bot_token or not init_data or len(init_data) > 16384:
        raise ValueError('Open this wallet from the Telegram bot.')
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    if len({key for key, _ in pairs}) != len(pairs):
        raise ValueError('Invalid Telegram session.')
    values = dict(pairs)
    supplied = values.pop('hash', '')
    check = '\n'.join(f'{key}={value}' for key, value in sorted(values.items()))
    secret = hmac.new(b'WebAppData', bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise ValueError('Invalid Telegram session.')
    age = (time.time() if now is None else now) - int(values.get('auth_date', 0))
    if age < -30 or age > 3600:
        raise ValueError('Session expired. Close and reopen the wallet.')
    user = json.loads(values.get('user', '{}'))
    if not isinstance(user.get('id'), int) or user['id'] <= 0:
        raise ValueError('Invalid Telegram user.')
    return user


def neynar_signature(raw, supplied, secret):
    if not secret or not supplied:
        return False
    expected = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, supplied)


def kick_signature(raw, headers, public_key, now=None):
    try:
        stamp = headers['Kick-Event-Message-Timestamp']
        sent = datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()
        if abs((time.time() if now is None else now) - sent) > 300:
            return False
        message_id = headers['Kick-Event-Message-Id']
        if not message_id or len(message_id) > 128:
            return False
        payload = message_id.encode() + b'.' + stamp.encode() + b'.' + raw
        key = serialization.load_pem_public_key(public_key.encode())
        key.verify(base64.b64decode(headers['Kick-Event-Signature'], validate=True),
                   payload, padding.PKCS1v15(), hashes.SHA256())
        return True
    except Exception:
        return False


def token_digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def utcnow():
    return datetime.now(timezone.utc)
