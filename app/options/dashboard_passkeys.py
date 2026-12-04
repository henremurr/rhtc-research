"""WebAuthn enrollment and sign-in for the production dashboard origin."""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    ResidentKeyRequirement,
    UserVerificationRequirement,
    PublicKeyCredentialDescriptor,
)

from app.options.security_state import charge_limit, security_store

ORIGIN = "https://dashboard.rhtc2025.com"
RP_ID = "dashboard.rhtc2025.com"
PASSKEY_BODY_LIMIT = 32_768


class PasskeyRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        operation = self.path.rsplit("/", 1)[-1]

        async def limited(request: Request):
            check_origin(request)
            client = request.client.host if request.client else "unknown"
            per_client = await asyncio.to_thread(charge_limit, f"passkey:{operation}:{client}", 1, 25, 300)
            if not per_client or not await asyncio.to_thread(
                charge_limit, f"passkey:{operation}:global", 1, 500, 300
            ):
                raise HTTPException(429, "Too many attempts. Wait five minutes and try again.",
                                    headers={"Retry-After": "300"})
            length = request.headers.get("content-length", "")
            if length.isdecimal() and (len(length) > 10 or int(length) > PASSKEY_BODY_LIMIT):
                raise HTTPException(413, "Passkey request is too large.")

            received = 0

            async def bounded_receive():
                nonlocal received
                message = await request.receive()
                received += len(message.get("body", b""))
                if received > PASSKEY_BODY_LIMIT:
                    raise HTTPException(413, "Passkey request is too large.")
                return message

            return await handler(Request(request.scope, receive=bounded_receive))

        return limited


router = APIRouter(route_class=PasskeyRoute)


def passkey_mode() -> str:
    mode = os.getenv("RHTC_PASSKEY_MODE", "legacy")
    if mode == "enroll":
        return mode
    if mode == "legacy" and not os.getenv("RAILWAY_ENVIRONMENT_ID"):
        return mode
    return "required"


def passkey_session_key() -> bytes:
    with security_store() as db:
        db.execute("CREATE TABLE IF NOT EXISTS passkey_session_key (id INTEGER PRIMARY KEY, key BLOB NOT NULL)")
        row = db.execute("SELECT key FROM passkey_session_key WHERE id = 1").fetchone()
        if row is None:
            db.execute("INSERT OR IGNORE INTO passkey_session_key VALUES (1, ?)", (secrets.token_bytes(32),))
            row = db.execute("SELECT key FROM passkey_session_key WHERE id = 1").fetchone()
        return row[0]


def check_origin(request: Request) -> None:
    if request.url.hostname != RP_ID or request.headers.get("origin") != ORIGIN:
        raise HTTPException(403, "Open the dashboard on its custom domain to use a passkey.")


def prepare_store(db):
    db.execute("""CREATE TABLE IF NOT EXISTS passkey_challenge (
        id TEXT PRIMARY KEY, purpose TEXT NOT NULL, challenge BLOB NOT NULL, expires INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS dashboard_passkey (
        id BLOB PRIMARY KEY, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL)""")


class BeginPasskey(BaseModel):
    publish_digest: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")
    enrollment_key: str = Field(default="", max_length=256)


class FinishPasskey(BaseModel):
    publish_digest: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")
    challenge_id: str = Field(min_length=20, max_length=80)
    credential: dict
    enrollment_key: str = Field(default="", max_length=256)


def check_enrollment(key: str) -> None:
    configured = os.getenv("RHTC_PASSKEY_ENROLLMENT_KEY", "")
    if passkey_mode() != "enroll" or len(configured) < 32:
        raise HTTPException(403, "Passkey enrollment is closed.")
    if not hmac.compare_digest(hashlib.sha256(key.encode()).digest(), hashlib.sha256(configured.encode()).digest()):
        raise HTTPException(403, "The enrollment key did not match.")


def publish_binding(request: Request, digest: str) -> str:
    from app.options.api import DASHBOARD_SESSION_COOKIE

    session = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    if not session or not digest:
        raise HTTPException(403, "Sign in and review the publishing details.")
    return hashlib.sha256(f"{session}:{digest}".encode()).hexdigest()


def consume_publish_approval(request: Request, digest: str, approval: str) -> None:
    check_origin(request)
    binding = publish_binding(request, digest)
    with security_store() as db:
        prepare_store(db)
        approved = db.execute(
            "DELETE FROM passkey_challenge WHERE id=? AND purpose=? AND expires>? RETURNING id",
            (approval, f"approved:{binding}", int(time.time())),
        ).fetchone()
    if not approved:
        raise HTTPException(403, "Approve these publishing details with your passkey.")


@router.post("/auth/passkey/{purpose}/begin")
def begin_passkey(purpose: str, data: BeginPasskey, request: Request):
    if passkey_mode() not in {"enroll", "required"} or purpose not in {"register", "authenticate", "publish"}:
        raise HTTPException(404)
    if purpose == "register":
        check_enrollment(data.enrollment_key)
    stored_purpose = f"publish:{publish_binding(request, data.publish_digest)}" if purpose == "publish" else purpose
    with security_store() as db:
        prepare_store(db)
        credentials = [PublicKeyCredentialDescriptor(id=row[0]) for row in db.execute("SELECT id FROM dashboard_passkey")]
        if purpose == "register":
            options = generate_registration_options(
                rp_id=RP_ID, rp_name="Three Peaks Research", user_name="RHTC owner",
                user_id=b"rhtc-dashboard-owner", exclude_credentials=credentials,
                authenticator_selection=AuthenticatorSelectionCriteria(
                    resident_key=ResidentKeyRequirement.REQUIRED,
                    user_verification=UserVerificationRequirement.REQUIRED,
                ),
            )
        else:
            if not credentials:
                raise HTTPException(409, "Enroll a passkey before signing in.")
            options = generate_authentication_options(
                rp_id=RP_ID, allow_credentials=credentials,
                user_verification=UserVerificationRequirement.REQUIRED,
            )
        challenge_id = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM passkey_challenge WHERE expires <= ?", (now,))
        db.execute("INSERT INTO passkey_challenge VALUES (?, ?, ?, ?)",
                   (challenge_id, stored_purpose, options.challenge, now + 120))
    return {"id": challenge_id, "options": json.loads(options_to_json(options))}


@router.post("/auth/passkey/{purpose}/finish")
def finish_passkey(purpose: str, data: FinishPasskey, request: Request):
    from app.options.api import dashboard_session_response

    if passkey_mode() not in {"enroll", "required"} or purpose not in {"register", "authenticate", "publish"}:
        raise HTTPException(404)
    if purpose == "register":
        check_enrollment(data.enrollment_key)
    binding = publish_binding(request, data.publish_digest) if purpose == "publish" else ""
    stored_purpose = f"publish:{binding}" if binding else purpose
    with security_store() as db:
        prepare_store(db)
        row = db.execute(
            "DELETE FROM passkey_challenge WHERE id = ? AND purpose = ? AND expires > ? RETURNING challenge",
            (data.challenge_id, stored_purpose, int(time.time())),
        ).fetchone()
    if not row:
        raise HTTPException(400, "This request expired. Start again.")
    challenge = row[0]
    try:
        if purpose == "register":
            verified = verify_registration_response(
                credential=data.credential, expected_challenge=challenge, expected_origin=ORIGIN,
                expected_rp_id=RP_ID, require_user_verification=True,
            )
            with security_store() as db:
                db.execute("INSERT OR IGNORE INTO dashboard_passkey VALUES (?, ?, ?)",
                           (verified.credential_id, verified.credential_public_key, verified.sign_count))
            return {"ok": True}
        from webauthn.helpers import base64url_to_bytes
        credential_id = base64url_to_bytes(data.credential["id"])
        with security_store() as db:
            db.execute("BEGIN IMMEDIATE")
            stored = db.execute("SELECT public_key, sign_count FROM dashboard_passkey WHERE id = ?",
                                (credential_id,)).fetchone()
            if not stored:
                raise HTTPException(401, "This passkey is not registered.")
            verified = verify_authentication_response(
                credential=data.credential, expected_challenge=challenge, expected_origin=ORIGIN,
                expected_rp_id=RP_ID, credential_public_key=stored[0], credential_current_sign_count=stored[1],
                require_user_verification=True,
            )
            db.execute("UPDATE dashboard_passkey SET sign_count = ? WHERE id = ?",
                       (verified.new_sign_count, credential_id))
    except (WebAuthnException, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(401, "Passkey verification failed. Start again.") from exc
    if binding:
        approval = secrets.token_urlsafe(32)
        with security_store() as db:
            db.execute("INSERT INTO passkey_challenge VALUES (?, ?, ?, ?)",
                       (approval, f"approved:{binding}", b"", int(time.time()) + 120))
        return {"approval": approval}
    return dashboard_session_response(passkey=True)


def render_passkey_login(base_path: str, enrollment: bool):
    template = Path(__file__).parent / "templates" / "passkey_login.html"
    nonce = secrets.token_urlsafe(24)
    html = (template.read_text()
            .replace("__BASE__", base_path)
            .replace("__ENROLLMENT__", "" if enrollment else "hidden")
            .replace("__CSP_NONCE__", nonce))
    policy = (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
        f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; img-src 'self'; connect-src 'self'"
    )
    return HTMLResponse(html, headers={
        "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": policy,
    })
