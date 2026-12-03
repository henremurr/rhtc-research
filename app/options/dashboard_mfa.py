"""Authenticator-app verification for the dashboard (RFC 6238)."""
import base64
import binascii
import hashlib
import hmac
import os
import re
import struct
import time

from app.options.security_state import security_store


def configured_mfa_secret() -> bytes | None:
    value = os.getenv("RHTC_DASHBOARD_TOTP_SECRET")
    if value is None:
        if os.getenv("RHTC_DASHBOARD_REQUIRE_MFA") == "1":
            raise ValueError("Dashboard authenticator is required but unconfigured")
        return None
    normalized = value.strip().upper()
    if not re.fullmatch(r"[A-Z2-7]{32,128}", normalized):
        raise ValueError("Invalid dashboard authenticator configuration")
    try:
        return base64.b32decode(normalized + "=" * (-len(normalized) % 8))
    except binascii.Error as exc:
        raise ValueError("Invalid dashboard authenticator configuration") from exc


def verify_mfa_code(secret: bytes, code: str, now: int | None = None) -> bool:
    if not re.fullmatch(r"[0-9]{6}", code):
        return False
    current_step = (int(time.time()) if now is None else now) // 30
    for step in (current_step, current_step - 1, current_step + 1):
        digest = hmac.digest(secret, struct.pack(">Q", step), "sha1")
        offset = digest[-1] & 15
        number = struct.unpack_from(">I", digest, offset)[0] & 0x7FFFFFFF
        if hmac.compare_digest(f"{number % 1_000_000:06d}", code):
            secret_id = hashlib.sha256(secret).hexdigest()
            with security_store() as db:
                db.execute("CREATE TABLE IF NOT EXISTS mfa_step (secret_id TEXT PRIMARY KEY, step INTEGER NOT NULL)")
                return db.execute(
                    """INSERT INTO mfa_step VALUES (?, ?)
                       ON CONFLICT(secret_id) DO UPDATE SET step = excluded.step
                       WHERE excluded.step > mfa_step.step""",
                    (secret_id, step),
                ).rowcount == 1
    return False
