"""Profile, password change, passkeys (Face ID / Touch ID), account deletion."""
import hashlib
import json
import os

import cbor2
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from app import db

from conftest import make_client

ORIGIN = "http://localhost:3000"


def b64(b: bytes) -> str:
    return bytes_to_base64url(b)


class SoftAuthenticator:
    """Minimal platform authenticator (ES256, 'none' attestation) standing in for Face ID in tests."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = os.urandom(16)
        self.count = 0

    def _auth_data(self, flags: int, attested: bytes = b"") -> bytes:
        self.count += 1
        return hashlib.sha256(b"localhost").digest() + bytes([flags]) + self.count.to_bytes(4, "big") + attested

    def create(self, options: dict, origin=ORIGIN) -> dict:
        nums = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")})
        attested = bytes(16) + len(self.cred_id).to_bytes(2, "big") + self.cred_id + cose
        auth_data = self._auth_data(0x45, attested)            # UP | UV | AT
        client = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": origin}).encode()
        att = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {"id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64(client), "attestationObject": b64(att)}}

    def get(self, options: dict, uv=True) -> dict:
        auth_data = self._auth_data(0x05 if uv else 0x01)
        client = json.dumps({"type": "webauthn.get", "challenge": options["challenge"], "origin": ORIGIN}).encode()
        sig = self.key.sign(auth_data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.cred_id), "rawId": b64(self.cred_id), "type": "public-key",
                "response": {"clientDataJSON": b64(client), "authenticatorData": b64(auth_data),
                             "signature": b64(sig), "userHandle": None}}


def enroll(client, dev: SoftAuthenticator):
    o = client.post("/api/passkeys/register/options").json()
    assert o["options"]["authenticatorSelection"]["authenticatorAttachment"] == "platform"
    r = client.post("/api/passkeys/register/verify",
                    json={"challenge_id": o["challenge_id"], "credential": dev.create(o["options"]), "label": "MacBook"})
    assert r.status_code == 200, r.text


# --------------------------------------------------------------------------- profile
def test_profile_name_phone_email(client, fake):
    r = client.put("/api/me/profile", json={"name": " Alex Kim ", "phone": "(203) 555-0123"})
    assert r.status_code == 200 and r.json()["name"] == "Alex Kim" and r.json()["phone"] == "+12035550123"
    me = client.get("/api/me").json()
    assert me["name"] == "Alex Kim" and me["phone"] == "+12035550123"
    assert client.put("/api/me/profile", json={"phone": "12345"}).status_code == 422
    assert client.put("/api/me/profile", json={"phone": "+44 20 7946 0958"}).json()["phone"] == "+442079460958"
    assert client.put("/api/me/profile", json={"phone": ""}).json()["phone"] is None


def test_email_change_needs_password_and_must_be_unique(client, fake):
    other = make_client()
    other.post("/api/auth/register", json={"email": "taken@example.com", "password": "password123"})
    assert client.put("/api/me/profile", json={"email": "new@example.com"}).status_code == 400
    assert client.put("/api/me/profile", json={"email": "new@example.com", "current_password": "nope"}).status_code == 400
    r = client.put("/api/me/profile", json={"email": "Taken@example.com", "current_password": "password123"})
    assert r.status_code == 409
    r = client.put("/api/me/profile", json={"email": "New@Example.com", "current_password": "password123"})
    assert r.status_code == 200 and r.json()["email"] == "new@example.com"
    fresh = make_client()
    assert fresh.post("/api/auth/login", json={"email": "new@example.com", "password": "password123"}).status_code == 200


# --------------------------------------------------------------------------- password
def test_change_password_signs_out_other_devices(client, fake):
    phone = make_client()
    phone.post("/api/auth/login", json={"email": "u1@example.com", "password": "password123"})
    assert client.post("/api/auth/change-password",
                       json={"current_password": "wrong", "new_password": "newpass456"}).status_code == 400
    assert client.post("/api/auth/change-password",
                       json={"current_password": "password123", "new_password": "short"}).status_code == 422
    r = client.post("/api/auth/change-password", json={"current_password": "password123", "new_password": "newpass456"})
    assert r.status_code == 200 and r.json()["signed_out_sessions"] == 1
    assert client.get("/api/me").status_code == 200          # this device stays signed in
    assert phone.get("/api/me").status_code == 401           # the other one is signed out
    fresh = make_client()
    assert fresh.post("/api/auth/login", json={"email": "u1@example.com", "password": "password123"}).status_code == 401
    assert fresh.post("/api/auth/login", json={"email": "u1@example.com", "password": "newpass456"}).status_code == 200


# --------------------------------------------------------------------------- passkeys
def test_face_id_enroll_then_sign_in(client, fake):
    dev = SoftAuthenticator()
    enroll(client, dev)
    assert client.get("/api/me").json()["passkeys"] == 1
    [pk] = client.get("/api/passkeys").json()
    assert pk["label"] == "MacBook" and "public_key" not in pk

    browser = make_client()      # signed out
    o = browser.post("/api/auth/passkey/options").json()
    r = browser.post("/api/auth/passkey/verify", json={"challenge_id": o["challenge_id"], "credential": dev.get(o["options"])})
    assert r.status_code == 200 and r.json()["email"] == "u1@example.com"
    assert browser.get("/api/me").status_code == 200


def test_passkey_challenge_single_use_and_requires_user_verification(client, fake):
    dev = SoftAuthenticator()
    enroll(client, dev)
    b = make_client()
    o = b.post("/api/auth/passkey/options").json()
    cred = dev.get(o["options"])
    assert b.post("/api/auth/passkey/verify", json={"challenge_id": o["challenge_id"], "credential": cred}).status_code == 200
    # replaying the same signed response fails (challenge consumed)
    assert b.post("/api/auth/passkey/verify", json={"challenge_id": o["challenge_id"], "credential": cred}).status_code == 400
    # without Face ID/Touch ID verification (presence only) it is rejected
    o = b.post("/api/auth/passkey/options").json()
    c2 = make_client()
    assert c2.post("/api/auth/passkey/verify",
                   json={"challenge_id": o["challenge_id"], "credential": dev.get(o["options"], uv=False)}).status_code == 401


def test_passkey_wrong_origin_and_unknown_key_rejected(client, fake):
    dev = SoftAuthenticator()
    o = client.post("/api/passkeys/register/options").json()
    r = client.post("/api/passkeys/register/verify",
                    json={"challenge_id": o["challenge_id"], "credential": dev.create(o["options"], origin="https://evil.example")})
    assert r.status_code == 400
    stranger = SoftAuthenticator()
    b = make_client()
    o = b.post("/api/auth/passkey/options").json()
    assert b.post("/api/auth/passkey/verify",
                  json={"challenge_id": o["challenge_id"], "credential": stranger.get(o["options"])}).status_code == 401


def test_remove_passkey_and_other_users_cannot(client, fake):
    dev = SoftAuthenticator()
    enroll(client, dev)
    [pk] = client.get("/api/passkeys").json()
    other = make_client()
    other.post("/api/auth/register", json={"email": "x@example.com", "password": "password123"})
    assert other.delete(f"/api/passkeys/{pk['credential_id']}").status_code == 404
    assert client.delete(f"/api/passkeys/{pk['credential_id']}").status_code == 200
    b = make_client()
    o = b.post("/api/auth/passkey/options").json()
    assert b.post("/api/auth/passkey/verify",
                  json={"challenge_id": o["challenge_id"], "credential": dev.get(o["options"])}).status_code == 401


# --------------------------------------------------------------------------- delete account
def test_delete_account_requires_password_and_removes_passkeys(client, fake):
    enroll(client, SoftAuthenticator())
    assert client.post("/api/account/delete", json={"scope": "account", "confirm": "DELETE"}).status_code == 400
    assert client.post("/api/account/delete",
                       json={"scope": "account", "confirm": "DELETE", "password": "bad"}).status_code == 400
    r = client.post("/api/account/delete", json={"scope": "account", "confirm": "DELETE", "password": "password123"})
    assert r.status_code == 200
    assert db.row("SELECT COUNT(*) n FROM passkeys")["n"] == 0
    assert db.row("SELECT COUNT(*) n FROM users")["n"] == 0
    assert client.get("/api/me").status_code == 401


def test_existing_database_is_migrated(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE users (user_id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,"
                " time_zone TEXT NOT NULL DEFAULT 'America/New_York', account_status TEXT NOT NULL DEFAULT 'active',"
                " onboarded INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL)")
    old.commit()
    old.close()
    db.set_db_path(path)
    cols = {r["name"] for r in db.rows("PRAGMA table_info(users)")}
    assert {"name", "phone"} <= cols
