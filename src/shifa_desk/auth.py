"""Phone OTP + signed session tokens (stdlib only).

Flow: request_otp -> check_otp (proves the person owns the phone) -> session token.
Tokens are HMAC-signed JSON with an expiry; no server-side session table needed.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import OtpChallenge
from .notify import Notifier
from .settings import settings

_SECRET = (settings.secret_key or secrets.token_hex(32)).encode()


class AuthError(Exception):
    """Safe-to-show error message."""


# ---------- tokens ----------
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(payload: dict, ttl_seconds: int) -> str:
    body = _b64(json.dumps({**payload, "exp": int(time.time()) + ttl_seconds}).encode())
    return f"{body}.{_b64(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())}"


def verify(token: str | None, kind: str) -> dict | None:
    try:
        body, sig = (token or "").split(".")
        good = _b64(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(body))
        return data if data.get("t") == kind and data["exp"] > time.time() else None
    except Exception:
        return None


# ---------- phone ----------
def normalize_phone(raw: str) -> str:
    """'0300 1234567' -> '+923001234567'. Raises AuthError if it can't be a phone number."""
    s = re.sub(r"[\s\-()]", "", raw or "")
    if s.startswith("00"):
        s = "+" + s[2:]
    if s.startswith("+"):
        digits = s[1:]
    elif s.startswith("0"):
        digits = settings.default_country_code.lstrip("+") + s[1:]
    else:
        digits = s
    if not digits.isdigit() or not 10 <= len(digits) <= 15:
        raise AuthError("Please enter a valid mobile number, e.g. 0300 1234567.")
    return "+" + digits


# ---------- OTP ----------
def _hash(phone: str, code: str) -> str:
    return hmac.new(_SECRET, f"{phone}:{code}".encode(), hashlib.sha256).hexdigest()


def request_otp(s: Session, phone: str, notifier: Notifier) -> str:
    """Create + send a 6-digit code. Returns the code (callers must NOT expose it outside dev mode)."""
    recent = s.scalar(
        select(func.count()).select_from(OtpChallenge)
        .where(OtpChallenge.phone == phone, OtpChallenge.created_at > datetime.now() - timedelta(minutes=10))
    )
    if recent >= settings.otp_max_sends_per_10min:
        raise AuthError("Too many codes requested. Please wait a few minutes and try again.")
    code = f"{secrets.randbelow(10**6):06d}"
    s.add(OtpChallenge(phone=phone, code_hash=_hash(phone, code),
                       expires_at=datetime.now() + timedelta(seconds=settings.otp_ttl_seconds)))
    s.commit()
    notifier.send(phone, f"Your {settings.app_name} verification code is {code}. It expires in "
                         f"{settings.otp_ttl_seconds // 60} minutes. Do not share it with anyone.")
    return code


def check_otp(s: Session, phone: str, code: str) -> None:
    ch = s.scalar(select(OtpChallenge).where(OtpChallenge.phone == phone, OtpChallenge.used.is_(False))
                  .order_by(OtpChallenge.id.desc()).limit(1))
    if not ch or ch.expires_at < datetime.now():
        raise AuthError("That code has expired. Please request a new one.")
    if ch.attempts >= settings.otp_max_attempts:
        raise AuthError("Too many wrong attempts. Please request a new code.")
    ch.attempts += 1
    if not hmac.compare_digest(ch.code_hash, _hash(phone, (code or "").strip())):
        s.commit()
        raise AuthError("Incorrect code. Please try again.")
    ch.used = True
    s.commit()
