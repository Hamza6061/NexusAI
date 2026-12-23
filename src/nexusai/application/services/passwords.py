"""Bounded password hashing for private NexusAI accounts."""

import re
from hashlib import scrypt
from hmac import compare_digest
from secrets import token_bytes
from typing import Final

MIN_PASSWORD_LENGTH: Final = 15
MAX_PASSWORD_LENGTH: Final = 128
_SALT_BYTES: Final = 16
_KEY_BYTES: Final = 32
_VERSION: Final = "scrypt-v1"


def validate_password(password: str) -> None:
    """Preserve the exact password; never truncate or silently normalise it."""
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError("Password must contain 15 to 128 characters.")
    try:
        password.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Password contains invalid characters.") from None


def _derive(password: str, salt: bytes) -> bytes:
    # OWASP scrypt option: 128 MiB, N=2**17, r=8, p=1.
    # OpenSSL's default memory ceiling is lower; explicitly bound it.
    return scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**17,
        r=8,
        p=1,
        maxmem=256 * 1024 * 1024,
        dklen=_KEY_BYTES,
    )


def hash_password(password: str) -> str:
    validate_password(password)
    salt = token_bytes(_SALT_BYTES)
    key = _derive(password, salt)
    return f"{_VERSION}${salt.hex()}${key.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    """Accept only the supported fixed-cost format, with safe comparisons."""
    try:
        validate_password(password)
    except ValueError:
        return False
    if not re.fullmatch(r"scrypt-v1\$[0-9a-f]{32}\$[0-9a-f]{64}", encoded):
        return False
    _, salt, expected = encoded.split("$")
    return compare_digest(
        _derive(password, bytes.fromhex(salt)), bytes.fromhex(expected)
    )


def verify_unknown_password(password: str) -> None:
    """Perform equivalent work for an unknown account."""
    verify_password(
        password, "scrypt-v1$" + "00" * _SALT_BYTES + "$" + "00" * _KEY_BYTES
    )
