from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

_PASSWORD_SCHEME = "pbkdf2_sha256"  # nosec B105 - password-hash format identifier, not a credential
_PASSWORD_ITERATIONS = 310_000
_SALT_BYTES = 16


def hash_password(password: str) -> str:
    """Return a versioned PBKDF2-SHA256 password hash; never store plaintext."""
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise ValueError("password must contain between 12 and 1024 characters")
    salt = secrets.token_bytes(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, _PASSWORD_ITERATIONS
    )
    def encode(value: bytes) -> str:
        return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
    return f"{_PASSWORD_SCHEME}${_PASSWORD_ITERATIONS}${encode(salt)}${encode(digest)}"


def verify_password(password: str, encoded_hash: str) -> bool:
    """Verify a stored password hash without leaking malformed-hash details."""
    try:
        scheme, iterations_text, salt_text, digest_text = encoded_hash.split("$")
        iterations = int(iterations_text)
        if (
            scheme != _PASSWORD_SCHEME
            or not 100_000 <= iterations <= 2_000_000
            or not isinstance(password, str)
            or len(password) > 1024
        ):
            return False
        def decode(value: str) -> bytes:
            return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        salt = decode(salt_text)
        expected = decode(digest_text)
        if len(salt) != _SALT_BYTES or len(expected) != hashlib.sha256().digest_size:
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(actual, expected)
    except (AttributeError, TypeError, ValueError, UnicodeEncodeError):
        return False


def password_hash_needs_upgrade(encoded_hash: str) -> bool:
    """Tell callers when a valid older work factor should be upgraded at login."""
    try:
        scheme, iterations_text, _, _ = encoded_hash.split("$")
        return scheme != _PASSWORD_SCHEME or int(iterations_text) < _PASSWORD_ITERATIONS
    except (AttributeError, TypeError, ValueError):
        return True
