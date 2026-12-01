"""Plaid webhook handling (PRD 6.3 'provider updates', EC-21, SEC-07).

Plaid signs every webhook with a JWT in the Plaid-Verification header (ES256). We verify the signature with
Plaid's published key, reject tokens older than 5 minutes, and check the body's SHA-256 matches the claim.
The webhook body is never trusted for data: it only tells us *which* connection to re-sync, and the sync
itself pulls from Plaid with our own credentials. Duplicate or out-of-order webhooks are harmless because
syncing is idempotent.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

_key_cache: dict[str, dict] = {}


class WebhookRejected(Exception):
    pass


def _b64url(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def verify(body: bytes, jwt_token: str | None, fetch_key, now: float | None = None) -> None:
    """Raise WebhookRejected unless the JWT is a valid, fresh Plaid signature over exactly this body."""
    if not jwt_token:
        raise WebhookRejected("missing Plaid-Verification header")
    try:
        h64, p64, s64 = jwt_token.split(".")
        header, payload = json.loads(_b64url(h64)), json.loads(_b64url(p64))
        sig = _b64url(s64)
    except Exception:
        raise WebhookRejected("malformed token")
    if header.get("alg") != "ES256" or not header.get("kid"):
        raise WebhookRejected("unexpected algorithm")
    kid = header["kid"]
    key = _key_cache.get(kid)
    if key is None:
        key = fetch_key(kid)
        _key_cache[kid] = key
    if key.get("expired_at"):
        raise WebhookRejected("expired key")
    if key.get("kty") != "EC" or key.get("crv") != "P-256":
        raise WebhookRejected("unexpected key type")
    pub = ec.EllipticCurvePublicNumbers(int.from_bytes(_b64url(key["x"]), "big"), int.from_bytes(_b64url(key["y"]), "big"),
                                        ec.SECP256R1()).public_key()
    if len(sig) != 64:
        raise WebhookRejected("bad signature length")
    der = encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big"))
    try:
        pub.verify(der, f"{h64}.{p64}".encode(), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise WebhookRejected("bad signature")
    if abs((now or time.time()) - float(payload.get("iat", 0))) > 300:
        raise WebhookRejected("stale token")
    expected = hashlib.sha256(body).hexdigest()
    if not hmac.compare_digest(expected, str(payload.get("request_body_sha256", ""))):
        raise WebhookRejected("body hash mismatch")
