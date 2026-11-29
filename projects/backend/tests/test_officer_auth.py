"""Officer auth unit tests: session wire format, verification, header gate, limiter."""

from __future__ import annotations

import hashlib
import hmac
import time
from datetime import datetime, timezone

import pytest

from mekong_shared.config import Settings

from mekong_backend.officer_auth import (
    PasscodeRateLimiter,
    SignInUnavailable,
    authorized_for,
    effective_passcode,
    issue_session,
    passcode_matches,
    sign_in_configured,
    verify_session,
)

ADMIN = "tok-123"


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, environment="development", **overrides)


def _sign(key: str, exp: int) -> str:
    from mekong_backend.officer_auth import SESSION_KEY_CONTEXT

    subkey = hmac.new(key.encode("utf-8"), SESSION_KEY_CONTEXT, hashlib.sha256).digest()
    return hmac.new(subkey, f"v1.{exp}".encode("utf-8"), hashlib.sha256).hexdigest()


def test_session_token_pins_wire_format():
    settings = make_settings(admin_token=ADMIN, officer_session_ttl_hours=2)
    before = int(time.time())

    token, expires_at = issue_session(settings)

    version, exp_raw, signature = token.split(".")
    assert version == "v1"
    assert exp_raw.isdigit()
    assert signature == _sign(ADMIN, int(exp_raw))
    assert before + 2 * 3600 <= int(exp_raw) <= before + 2 * 3600 + 5
    assert expires_at == datetime.fromtimestamp(int(exp_raw), tz=timezone.utc)


def test_verify_session_accepts_fresh_token():
    settings = make_settings(admin_token=ADMIN)
    token, _ = issue_session(settings)
    assert verify_session(settings, token) is True


def test_verify_session_rejects_expired_token():
    settings = make_settings(admin_token=ADMIN)
    exp = int(time.time()) - 10
    assert verify_session(settings, f"v1.{exp}.{_sign(ADMIN, exp)}") is False


def test_verify_session_rejects_tampered_signature():
    settings = make_settings(admin_token=ADMIN)
    token, _ = issue_session(settings)
    head, exp, signature = token.split(".")
    flipped = ("0" if signature[0] != "0" else "1") + signature[1:]
    assert verify_session(settings, f"{head}.{exp}.{flipped}") is False
    # a session signed with another key must not verify
    assert verify_session(settings, f"{head}.{exp}.{_sign('other-key', int(exp))}") is False


@pytest.mark.parametrize(
    "token",
    [
        "",
        "session",
        "v2.123.deadbeef",
        "v1.not-a-number.deadbeef",
        "v1.123",
        "v1.123.deadbeef.extra",
        "v1.123.héllo",
    ],
)
def test_verify_session_rejects_wrong_format(token):
    assert verify_session(make_settings(admin_token=ADMIN), token) is False


def test_session_requires_admin_token_as_signing_key():
    settings = make_settings(officer_passcode="pass-9")
    assert verify_session(settings, "v1.123.deadbeef") is False
    with pytest.raises(SignInUnavailable):
        issue_session(settings)
    assert sign_in_configured(settings) is False


def test_passcode_falls_back_to_admin_token():
    assert effective_passcode(make_settings(officer_passcode="pass-9", admin_token=ADMIN)) == "pass-9"
    assert effective_passcode(make_settings(admin_token=ADMIN)) == ADMIN
    assert effective_passcode(make_settings()) is None

    settings = make_settings(admin_token=ADMIN)
    assert sign_in_configured(settings) is True
    assert passcode_matches(settings, ADMIN) is True
    assert passcode_matches(settings, "nope") is False
    assert passcode_matches(make_settings(), "anything") is False


def test_authorized_for_legacy_header():
    settings = make_settings(admin_token=ADMIN)
    assert authorized_for(settings, {"x-officer-token": ADMIN}) is True
    assert authorized_for(settings, {"X-Officer-Token": ADMIN}) is True
    assert authorized_for(settings, {"x-officer-token": "wrong"}) is False
    assert authorized_for(make_settings(), {"x-officer-token": ADMIN}) is False


def test_authorized_for_bearer_session():
    settings = make_settings(admin_token=ADMIN)
    token, _ = issue_session(settings)
    assert authorized_for(settings, {"authorization": f"Bearer {token}"}) is True
    assert authorized_for(settings, {"Authorization": f"bearer {token}"}) is True
    assert authorized_for(settings, {"authorization": f"Bearer {token}x"}) is False
    assert authorized_for(settings, {"authorization": token}) is False
    assert authorized_for(settings, {}) is False

    exp = int(time.time()) - 5
    stale = f"Bearer v1.{exp}.{_sign(ADMIN, exp)}"
    assert authorized_for(settings, {"authorization": stale}) is False


def test_rate_limiter_blocks_after_five_failures_and_resets():
    limiter = PasscodeRateLimiter()
    for _ in range(4):
        limiter.record_failure("1.2.3.4")
    assert limiter.blocked("1.2.3.4") is False
    limiter.record_failure("1.2.3.4")
    assert limiter.blocked("1.2.3.4") is True
    assert limiter.blocked("5.6.7.8") is False  # per-IP

    limiter.reset("1.2.3.4")
    assert limiter.blocked("1.2.3.4") is False


async def test_passcode_rate_limiter_backed_by_state_store():
    from mekong_shared.cache import InMemoryStateStore

    store = InMemoryStateStore()
    limiter = PasscodeRateLimiter(max_failures=3, window_seconds=60.0, state_store=store)
    for _ in range(2):
        await limiter.arecord_failure("10.0.0.1")
    assert await limiter.ablocked("10.0.0.1") is False
    await limiter.arecord_failure("10.0.0.1")
    assert await limiter.ablocked("10.0.0.1") is True
    await limiter.areset("10.0.0.1")
    assert await limiter.ablocked("10.0.0.1") is False


def test_named_session_token_preserves_officer_identity():
    from mekong_backend.officer_auth import verify_session_identity

    settings = make_settings(admin_token=ADMIN)
    token, _ = issue_session(settings, officer_id="chief@mowram.gov.kh")
    identity = verify_session_identity(settings, token)
    assert identity is not None
    assert identity.subject == "chief@mowram.gov.kh"
    assert identity.email == "chief@mowram.gov.kh"
    assert identity.label == "chief@mowram.gov.kh"
    assert verify_session(settings, token) is True


async def test_verify_firebase_and_oidc_tokens_with_injectable_verifiers():
    from mekong_backend.officer_auth import (
        OfficerIdentity,
        verify_firebase_id_token,
        verify_oidc_token,
    )

    settings = make_settings(
        firebase_project_id="demo-proj",
        oidc_audience="https://api.example",
        scheduler_service_account_email="sched@demo.iam.gserviceaccount.com",
    )

    fb = await verify_firebase_id_token(
        settings,
        "good-fb",
        verifier=lambda tok, proj: {
            "sub": "u1",
            "email": "officer@example.org",
            "officer": True,
            "aud": proj,
            "iss": f"https://securetoken.google.com/{proj}",
            "exp": int(time.time()) + 300,
        },
    )
    assert fb == OfficerIdentity(subject="u1", email="officer@example.org", auth_method="firebase")

    bad_fb = await verify_firebase_id_token(
        settings,
        "wrong-aud",
        verifier=lambda tok, proj: {"sub": "u1", "aud": "other-proj"},
    )
    assert bad_fb is None

    oidc = await verify_oidc_token(
        settings,
        "good-oidc",
        verifier=lambda tok, aud: {
            "aud": aud,
            "email": "sched@demo.iam.gserviceaccount.com",
            "email_verified": True,
            "exp": int(time.time()) + 300,
        },
    )
    assert oidc is not None and oidc["email"] == "sched@demo.iam.gserviceaccount.com"

    bad_oidc = await verify_oidc_token(
        settings,
        "wrong-sa",
        verifier=lambda tok, aud: {
            "aud": aud,
            "email": "attacker@evil.com",
            "email_verified": True,
        },
    )
    assert bad_oidc is None


def test_client_ip_for_prefers_cf_connecting_ip_and_rightmost_xff():
    from types import SimpleNamespace

    from mekong_backend.deps import client_ip_for

    def fake_request(headers: dict[str, str], host: str | None = "127.0.0.1"):
        lowered = {k.lower(): v for k, v in headers.items()}
        client = SimpleNamespace(host=host) if host is not None else None
        return SimpleNamespace(headers=lowered, client=client)

    assert (
        client_ip_for(
            fake_request(
                {
                    "CF-Connecting-IP": "203.0.113.5",
                    "X-Forwarded-For": "1.2.3.4, 198.51.100.10",
                }
            )
        )
        == "203.0.113.5"
    )
    assert (
        client_ip_for(fake_request({"X-Forwarded-For": "1.2.3.4, 198.51.100.10"}))
        == "198.51.100.10"
    )
    assert (
        client_ip_for(fake_request({"X-Forwarded-For": "1.2.3.4, 198.51.100.10,   "}))
        == "198.51.100.10"
    )
    assert client_ip_for(fake_request({}, host="10.0.0.2")) == "10.0.0.2"
    assert client_ip_for(fake_request({}, host=None)) == "unknown"


async def test_verify_firebase_id_token_enforces_claim_or_allowlist():
    from mekong_backend.officer_auth import OfficerIdentity, verify_firebase_id_token

    base = make_settings(
        firebase_project_id="demo-proj",
        officer_allowed_emails="chief@mowram.gov.kh, deputy@mowram.gov.kh",
    )

    def _claims(email: str, **extra):
        return {
            "sub": "u-1",
            "email": email,
            "aud": "demo-proj",
            "iss": "https://securetoken.google.com/demo-proj",
            "exp": int(time.time()) + 300,
            **extra,
        }

    # Valid Firebase token whose email is not allowlisted and lacks officer/admin claim -> rejected
    denied = await verify_firebase_id_token(
        base,
        "tok",
        verifier=lambda tok, proj: _claims("random@gmail.com"),
    )
    assert denied is None

    # Non-boolean truthy claim must not bypass authorization
    denied_str = await verify_firebase_id_token(
        base,
        "tok",
        verifier=lambda tok, proj: _claims("random@gmail.com", officer="true"),
    )
    assert denied_str is None

    # Unverified allowlisted email -> rejected
    denied_unverified = await verify_firebase_id_token(
        base,
        "tok",
        verifier=lambda tok, proj: _claims("chief@mowram.gov.kh", email_verified=False),
    )
    assert denied_unverified is None

    # Allowlisted email (case-insensitive) -> accepted
    allowed_email = await verify_firebase_id_token(
        base,
        "tok",
        verifier=lambda tok, proj: _claims("CHIEF@mowram.gov.kh", email_verified=True),
    )
    assert allowed_email == OfficerIdentity(
        subject="u-1", email="CHIEF@mowram.gov.kh", auth_method="firebase"
    )

    # Custom claim officer=True -> accepted even when not in allowlist
    allowed_officer = await verify_firebase_id_token(
        make_settings(firebase_project_id="demo-proj"),
        "tok",
        verifier=lambda tok, proj: _claims("field@example.org", officer=True),
    )
    assert allowed_officer == OfficerIdentity(
        subject="u-1", email="field@example.org", auth_method="firebase"
    )

    # Custom claim admin=True -> accepted
    allowed_admin = await verify_firebase_id_token(
        make_settings(firebase_project_id="demo-proj"),
        "tok",
        verifier=lambda tok, proj: _claims("admin@example.org", admin=True),
    )
    assert allowed_admin == OfficerIdentity(
        subject="u-1", email="admin@example.org", auth_method="firebase"
    )


def test_session_signing_uses_domain_separated_subkey():
    settings = make_settings(admin_token=ADMIN)
    exp = int(time.time()) + 3600
    raw_sig = hmac.new(ADMIN.encode(), f"v1.{exp}".encode(), hashlib.sha256).hexdigest()
    # A signature computed directly with raw ADMIN_TOKEN must be rejected
    assert verify_session(settings, f"v1.{exp}.{raw_sig}") is False


async def test_passcode_rate_limiter_concurrent_failures_are_serialized():
    import asyncio

    from mekong_shared.cache import InMemoryStateStore

    class SlowStateStore(InMemoryStateStore):
        async def get_json(self, key: str):
            val = await super().get_json(key)
            await asyncio.sleep(0.01)
            return val

    limiter = PasscodeRateLimiter(max_failures=5, window_seconds=60.0, state_store=SlowStateStore())
    await asyncio.gather(*(limiter.arecord_failure("10.0.0.9") for _ in range(5)))
    assert await limiter.ablocked("10.0.0.9") is True


async def test_require_admin_fails_closed_in_production_and_open_in_dev(
    repo, settings, make_pipeline, make_app
):
    from support import running_client

    prod = settings.model_copy(
        update={
            "environment": "production",
            "admin_token": None,
            "oidc_audience": None,
            "scheduler_service_account_email": None,
        }
    )
    prod_app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=prod)
    async with running_client(prod_app) as client:
        resp = await client.post("/api/v1/telemetry/sync")
        assert resp.status_code in (401, 503)

    dev = settings.model_copy(
        update={
            "environment": "development",
            "admin_token": None,
            "oidc_audience": None,
            "scheduler_service_account_email": None,
        }
    )
    dev_app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=dev)
    async with running_client(dev_app) as client:
        resp = await client.post("/api/v1/telemetry/sync")
        assert resp.status_code == 200


async def test_officer_login_ignores_client_spoofed_identity(
    repo, settings, make_pipeline, make_app
):
    from mekong_backend.officer_auth import OfficerIdentity, verify_session_identity
    from support import running_client

    locked = settings.model_copy(update={"admin_token": ADMIN, "officer_passcode": "pass-9"})
    app = make_app(repository=repo, pipeline=make_pipeline(repo), settings_override=locked)
    async with running_client(app) as client:
        resp = await client.post(
            "/api/v1/officer/login",
            json={
                "passcode": "pass-9",
                "officer_id": "minister@mowram.gov.kh",
                "email": "spoof@mowram.gov.kh",
            },
        )
        assert resp.status_code == 200
        identity = verify_session_identity(locked, resp.json()["session"])
        assert identity == OfficerIdentity(subject="officer", email=None, auth_method="passcode")
