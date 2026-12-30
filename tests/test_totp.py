import json
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from careeros.__main__ import main as cli_main
from careeros.db import Database
from careeros.mfa import (RECOVERY_ALPHABET, TwoFactor, decode_secret, hotp, match_step, new_recovery_codes,
                          normalise_recovery, time_step, totp)
from careeros.security import Auth, Vault

from test_core import PW, client  # noqa: F401

RFC_KEY = b"12345678901234567890"
T0 = 1_800_000_000.0  # a multiple of 30, so T0 is the start of a time step


def fresh(app):
    return TestClient(app, base_url="http://testserver")


def set_clock(client, at):
    client.app.state.two_factor.clock = lambda: at


def enrol(client, at=T0):
    set_clock(client, at)
    r = client.post("/api/me/2fa/enroll", json={"password": PW})
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = client.post("/api/me/2fa/confirm", json={"code": totp(decode_secret(secret), at)})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


def password_step(app, username="admin", password=PW):
    c = fresh(app)
    r = c.post("/api/login", json={"username": username, "password": password})
    return c, r


# ---- algorithm ----
def test_rfc4226_hotp_vectors():
    expected = ["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"]
    assert [hotp(RFC_KEY, i) for i in range(10)] == expected


def test_rfc6238_appendix_b_sha1_vectors():
    vectors = {59: "94287082", 1111111109: "07081804", 1111111111: "14050471", 1234567890: "89005924",
               2000000000: "69279037", 20000000000: "65353130"}
    for at, code in vectors.items():
        assert totp(RFC_KEY, at, digits=8) == code


def test_drift_window_and_replay_protection():
    now = time_step(T0)
    assert match_step(RFC_KEY, totp(RFC_KEY, T0), T0) == now
    assert match_step(RFC_KEY, totp(RFC_KEY, T0 - 30), T0) == now - 1
    assert match_step(RFC_KEY, totp(RFC_KEY, T0 + 30), T0) == now + 1
    assert match_step(RFC_KEY, totp(RFC_KEY, T0 - 60), T0) is None
    assert match_step(RFC_KEY, totp(RFC_KEY, T0), T0, last_step=now) is None
    assert match_step(RFC_KEY, "12345", T0) is None and match_step(RFC_KEY, "abcdef", T0) is None
    assert match_step(RFC_KEY, totp(RFC_KEY, T0)[:3] + " " + totp(RFC_KEY, T0)[3:], T0) == now


def test_recovery_code_format():
    codes = new_recovery_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(re.fullmatch(f"[{RECOVERY_ALPHABET}]{{5}}-[{RECOVERY_ALPHABET}]{{5}}", c) for c in codes)
    assert normalise_recovery(codes[0].lower().replace("-", " ")) == codes[0].replace("-", "")
    assert normalise_recovery("O0I1L-ABCDE") == ""


# ---- enrolment ----
def test_enrolment_requires_password_and_secret_is_encrypted_and_never_returned_again(client):
    assert client.get("/api/me/2fa").json() == {"enabled": False, "pending": False, "recovery_codes_remaining": 0}
    assert client.post("/api/me/2fa/enroll", json={"password": "wrong password value"}).status_code == 400
    assert client.post("/api/me/2fa/enroll", json={"password": PW}, headers={"X-CSRF-Token": "bad"}).status_code == 403
    set_clock(client, T0)
    r = client.post("/api/me/2fa/enroll", json={"password": PW}).json()
    secret = r["secret"]
    assert re.fullmatch("[A-Z2-7]{32}", secret)
    assert r["otpauth_uri"] == (f"otpauth://totp/CareerOS:admin?secret={secret}&issuer=CareerOS"
                                "&algorithm=SHA1&digits=6&period=30")
    assert client.get("/api/me/2fa").json()["pending"] is True
    assert client.post("/api/me/2fa/confirm", json={"code": "000000" if totp(decode_secret(secret), T0) != "000000" else "111111"}).status_code == 400
    codes = client.post("/api/me/2fa/confirm", json={"code": totp(decode_secret(secret), T0)}).json()["recovery_codes"]
    assert len(codes) == 10
    assert client.get("/api/me/2fa").json() == {"enabled": True, "pending": False, "recovery_codes_remaining": 10}
    assert client.post("/api/me/2fa/enroll", json={"password": PW}).status_code == 409

    db = client.app.state.db
    raw = db.one("SELECT totp_secret_enc FROM users WHERE username='admin'")["totp_secret_enc"]
    assert raw and secret.encode() not in raw and raw != secret
    hashes = " ".join(r["code_hash"] for r in db.query("SELECT code_hash FROM recovery_codes"))
    assert not any(c in hashes or c.replace("-", "") in hashes for c in codes)

    seen = "".join(client.get(p).text for p in ("/api/me", "/api/me/2fa", "/api/users", "/api/audit?limit=500",
                                                 "/api/data/tables", "/api/settings"))
    assert secret not in seen and not any(c in seen for c in codes)
    for table in ("recovery_codes", "mfa_challenges", "users"):
        assert client.post("/api/sql", json={"sql": f"SELECT * FROM {table}"}).status_code == 400
        assert client.get(f"/api/data/{table}").status_code == 404


# ---- sign-in ----
def test_users_without_2fa_sign_in_exactly_as_before(client):
    c, r = password_step(client.app)
    assert r.status_code == 200 and set(r.json()) == {"user", "csrf"}
    assert "careeros_session" in c.cookies and "careeros_mfa" not in c.cookies
    assert c.get("/api/me").status_code == 200


def test_login_requires_code_rejects_wrong_and_replayed_codes(client):
    secret, _ = enrol(client)
    key = decode_secret(secret)
    set_clock(client, T0 + 30)
    c, r = password_step(client.app)
    assert r.status_code == 200 and r.json() == {"mfa_required": True}
    assert "careeros_session" not in c.cookies
    assert c.get("/api/me").status_code == 401
    assert c.get("/api/me/2fa").status_code == 401
    wrong = "000000" if totp(key, T0 + 30) != "000000" else "111111"
    r = c.post("/api/login/totp", json={"code": wrong})
    assert r.status_code == 401 and r.json()["detail"] == "invalid code"
    r = c.post("/api/login/totp", json={"code": totp(key, T0 + 30)})
    assert r.status_code == 200 and set(r.json()) == {"user", "csrf"}
    assert c.get("/api/me").json()["user"]["username"] == "admin"
    assert c.post("/api/login/totp", json={"code": totp(key, T0 + 30)}).status_code == 401  # challenge is single use

    c2, _ = password_step(client.app)
    assert c2.post("/api/login/totp", json={"code": totp(key, T0 + 30)}).status_code == 401  # replayed code
    assert c2.post("/api/login/totp", json={"code": totp(key, T0)}).status_code == 401  # older step also rejected
    set_clock(client, T0 + 60)
    assert c2.post("/api/login/totp", json={"code": totp(key, T0 + 60)}).status_code == 200
    events = [e["action"] for e in client.get("/api/audit?limit=200").json()]
    assert "login.2fa_required" in events and "login.2fa_failed" in events
    assert c2.get("/api/me").status_code == 200


def test_recovery_code_signs_in_once(client):
    _, codes = enrol(client)
    c, _ = password_step(client.app)
    assert c.post("/api/login/totp", json={"code": codes[0].lower().replace("-", "")}).status_code == 200
    c2, _ = password_step(client.app)
    assert c2.post("/api/login/totp", json={"code": codes[0]}).status_code == 401
    assert c2.post("/api/login/totp", json={"code": codes[1]}).status_code == 200
    assert client.get("/api/me/2fa").json()["recovery_codes_remaining"] == 8


def test_bad_codes_lock_the_challenge_and_the_account(client):
    secret, _ = enrol(client)
    set_clock(client, T0 + 30)
    c, _ = password_step(client.app)
    wrong = "000000" if totp(decode_secret(secret), T0 + 30) != "000000" else "111111"
    for _ in range(5):
        assert c.post("/api/login/totp", json={"code": wrong}).status_code == 401
    r = c.post("/api/login/totp", json={"code": totp(decode_secret(secret), T0 + 30)})
    assert r.status_code == 401 and "expired" in r.json()["detail"]
    _, r = password_step(client.app)
    assert r.status_code == 401  # account locked even with the right password


def test_password_success_does_not_reset_the_second_factor_failure_counter(client):
    secret, _ = enrol(client)
    set_clock(client, T0 + 30)
    wrong = "000000" if totp(decode_secret(secret), T0 + 30) != "000000" else "111111"
    for _ in range(4):
        c, _ = password_step(client.app)
        assert c.post("/api/login/totp", json={"code": wrong}).status_code == 401
    c, _ = password_step(client.app)
    assert c.post("/api/login/totp", json={"code": wrong}).status_code == 401
    assert password_step(client.app)[1].status_code == 401


def test_expired_challenge_is_refused(client):
    secret, _ = enrol(client)
    c, _ = password_step(client.app)
    client.app.state.db.execute("UPDATE mfa_challenges SET expires_at='2000-01-01T00:00:00Z'")
    set_clock(client, T0 + 30)
    assert c.post("/api/login/totp", json={"code": totp(decode_secret(secret), T0 + 30)}).status_code == 401
    assert client.app.state.db.one("SELECT COUNT(*) n FROM mfa_challenges")["n"] == 0


def test_ip_throttle_on_code_endpoint(client):
    c = fresh(client.app)
    for _ in range(20):
        assert c.post("/api/login/totp", json={"code": "123456"}).status_code == 401
    assert c.post("/api/login/totp", json={"code": "123456"}).status_code == 429


# ---- management ----
def test_disable_requires_password_and_code(client):
    secret, codes = enrol(client)
    set_clock(client, T0 + 30)
    code = totp(decode_secret(secret), T0 + 30)
    assert client.post("/api/me/2fa/disable", json={"password": PW, "code": ""}).status_code == 400
    assert client.post("/api/me/2fa/disable", json={"password": "wrong password value", "code": code}).status_code == 400
    assert client.post("/api/me/2fa/disable", json={"password": PW, "code": codes[0]}).status_code == 200
    assert client.get("/api/me/2fa").json() == {"enabled": False, "pending": False, "recovery_codes_remaining": 0}
    db = client.app.state.db
    assert db.one("SELECT totp_secret_enc FROM users WHERE username='admin'")["totp_secret_enc"] is None
    assert db.one("SELECT COUNT(*) n FROM recovery_codes")["n"] == 0
    assert set(password_step(client.app)[1].json()) == {"user", "csrf"}


def test_regenerate_requires_totp_and_invalidates_old_codes(client):
    secret, old = enrol(client)
    key = decode_secret(secret)
    assert client.post("/api/me/2fa/recovery-codes", json={"code": old[0]}).status_code == 400
    set_clock(client, T0 + 30)
    new = client.post("/api/me/2fa/recovery-codes", json={"code": totp(key, T0 + 30)}).json()["recovery_codes"]
    assert len(new) == 10 and not set(new) & set(old)
    c, _ = password_step(client.app)
    assert c.post("/api/login/totp", json={"code": old[1]}).status_code == 401
    assert c.post("/api/login/totp", json={"code": new[0]}).status_code == 200


def test_management_endpoints_lock_after_repeated_bad_codes(client):
    secret, _ = enrol(client)
    set_clock(client, T0 + 30)
    wrong = "000000" if totp(decode_secret(secret), T0 + 30) != "000000" else "111111"
    for _ in range(5):
        assert client.post("/api/me/2fa/recovery-codes", json={"code": wrong}).status_code == 400
    r = client.post("/api/me/2fa/recovery-codes", json={"code": totp(decode_secret(secret), T0 + 30)})
    assert r.status_code == 429


def test_admin_can_reset_another_users_2fa_and_others_cannot(client):
    client.post("/api/users", json={"username": "op", "password": PW, "role": "operator"})
    op, r = password_step(client.app, "op")
    op.headers["X-CSRF-Token"] = r.json()["csrf"]
    enrol(op)
    assert op.post("/api/users/1/2fa/reset").status_code == 403
    _, r = password_step(client.app, "op")
    assert r.json() == {"mfa_required": True}
    uid = next(u["id"] for u in client.get("/api/users").json() if u["username"] == "op")
    assert next(u for u in client.get("/api/users").json() if u["username"] == "op")["totp_enabled"] == 1
    assert client.post(f"/api/users/{uid}/2fa/reset").json() == {"ok": True}
    assert client.post("/api/users/999/2fa/reset").status_code == 404
    assert set(password_step(client.app, "op")[1].json()) == {"user", "csrf"}
    audit = client.get("/api/audit?q=2fa.admin_reset").json()
    assert audit and audit[0]["actor"] == "admin" and audit[0]["entity_id"] == str(uid)


def test_supabase_login_is_gated_by_2fa_and_reauth_uses_supabase_password(client):
    reg = client.app.state.cloud_registry
    reg.is_enabled = lambda name: True
    reg.supabase_login_check = lambda email, password: (email.strip().lower(), "") if password == "ok" else (None, "wrong password")
    sb = fresh(client.app)
    r = sb.post("/api/login/supabase", json={"email": "Pat@Example.com", "password": "ok"})
    assert r.status_code == 200 and set(r.json()) == {"user", "csrf"}
    sb.headers["X-CSRF-Token"] = r.json()["csrf"]
    assert sb.post("/api/me/2fa/enroll", json={"password": "bad"}).status_code == 400
    set_clock(client, T0)
    secret = sb.post("/api/me/2fa/enroll", json={"password": "ok"}).json()["secret"]
    key = decode_secret(secret)
    assert sb.post("/api/me/2fa/confirm", json={"code": totp(key, T0)}).status_code == 200

    c = fresh(client.app)
    assert c.post("/api/login/supabase", json={"email": "pat@example.com", "password": "bad"}).status_code == 401
    r = c.post("/api/login/supabase", json={"email": "pat@example.com", "password": "ok"})
    assert r.status_code == 200 and r.json() == {"mfa_required": True}
    assert c.get("/api/me").status_code == 401
    set_clock(client, T0 + 30)
    r = c.post("/api/login/totp", json={"code": totp(key, T0 + 30)})
    assert r.status_code == 200 and r.json()["user"]["username"] == "pat@example.com"
    login = client.get("/api/audit?q=login").json()
    assert any(e["action"] == "login" and json.loads(e["detail"]).get("via") == "supabase" for e in login)


# ---- CLI recovery ----
def test_cli_reset_2fa(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CAREEROS_HOME", str(tmp_path))
    db = Database(tmp_path / "careeros.db")
    auth = Auth(db)
    uid = auth.create_user("Boss", PW, "admin")
    two = TwoFactor(db, Vault(db, tmp_path / "secret.key"), auth, clock=lambda: T0)
    secret = two.begin(uid)["secret"]
    two.confirm(uid, totp(decode_secret(secret), T0))
    assert "mfa_token" in auth.login("Boss", PW)
    assert cli_main(["reset-2fa", "boss"]) == 0
    assert "turned off" in capsys.readouterr().out
    assert two.status(uid)["enabled"] is False
    assert "token" in auth.login("Boss", PW)
    assert cli_main(["reset-2fa", "nobody"]) == 1
    assert db.one("SELECT actor FROM audit_events WHERE action='2fa.cli_reset'")["actor"] == "cli"


def test_migration_adds_2fa_columns_to_existing_users(tmp_path):
    from careeros.db import MIGRATIONS, migrate
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    for script in MIGRATIONS[:-1]:
        conn.executescript(script)
    conn.execute(f"PRAGMA user_version={len(MIGRATIONS) - 1}")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('old','x','admin','now')")
    conn.commit()
    conn.close()
    assert migrate(path) == len(MIGRATIONS)
    row = Database(path).one("SELECT totp_enabled, totp_last_step, totp_secret_enc FROM users WHERE username='old'")
    assert row == {"totp_enabled": 0, "totp_last_step": 0, "totp_secret_enc": None}
