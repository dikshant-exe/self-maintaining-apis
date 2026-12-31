from __future__ import annotations

import pytest

from api_steward.auth_security import (
    hash_password,
    password_hash_needs_upgrade,
    verify_password,
)


def test_password_hash_is_salted_versioned_and_never_plaintext():
    password = "correct horse battery staple"
    first = hash_password(password)
    second = hash_password(password)

    assert first.startswith("pbkdf2_sha256$310000$")
    assert first != second
    assert password not in first
    assert verify_password(password, first)
    assert verify_password(password, second)


def test_password_verification_rejects_wrong_password_and_malformed_hash():
    encoded = hash_password("correct horse battery staple")

    assert not verify_password("incorrect horse battery staple", encoded)
    assert not verify_password("anything", "not-a-password-hash")
    assert not verify_password("anything", "pbkdf2_sha256$1$bad$bad")
    assert not verify_password("anything", None)  # type: ignore[arg-type]


@pytest.mark.parametrize("password", ["", "short", "x" * 1025])
def test_password_hash_rejects_weak_or_oversized_passwords(password):
    with pytest.raises(ValueError, match="between 12 and 1024"):
        hash_password(password)


def test_password_hash_upgrade_detection_handles_older_and_malformed_hashes():
    current = hash_password("correct horse battery staple")

    assert not password_hash_needs_upgrade(current)
    assert password_hash_needs_upgrade("pbkdf2_sha256$100000$c2FsdA$ZGlnZXN0")
    assert password_hash_needs_upgrade("malformed")
