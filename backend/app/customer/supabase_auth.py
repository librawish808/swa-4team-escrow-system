"""Supabase Auth JWT verification via JWKS with in-memory key caching."""
from __future__ import annotations

import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import jwt

try:
    import certifi
except ImportError:  # pragma: no cover - fallback when certifi is absent
    certifi = None


class SupabaseAuthError(Exception):
    """Raised when a Supabase JWT cannot be fetched, verified, or parsed."""


@dataclass(frozen=True)
class SupabaseIdentity:
    subject: str
    email: str
    name: str
    email_verified: bool


def _ssl_context() -> ssl.SSLContext:
    if certifi is not None:
        return ssl.create_default_context(cafile=certifi.where())
    return ssl.create_default_context()


class SupabaseAuthVerifier:
    """Verify Supabase Auth access tokens against JWKS using ES256 or RS256."""

    def __init__(
        self,
        *,
        supabase_url: str | None = None,
        anon_key: str | None = None,
        jwks_url: str | None = None,
        issuer: str | None = None,
        audience: str = "authenticated",
        oauth_providers: tuple[str, ...] | list[str] = ("google", "github"),
        jwks_loader: Callable[[], dict[str, Any]] | None = None,
        cache_ttl_seconds: float = 300.0,
        refresh_cooldown_seconds: float = 10.0,
    ):
        self.supabase_url = (supabase_url or "").strip().rstrip("/") or None
        self.anon_key = (anon_key or "").strip() or None
        self.jwks_url = (jwks_url or "").strip() or (
            f"{self.supabase_url}/auth/v1/.well-known/jwks.json"
            if self.supabase_url
            else None
        )
        self.issuer = (issuer or "").strip() or (
            f"{self.supabase_url}/auth/v1" if self.supabase_url else None
        )
        self.audience = (audience or "").strip() or "authenticated"
        self.oauth_providers = [
            provider.strip()
            for provider in oauth_providers
            if provider and provider.strip()
        ]
        self._jwks_loader = jwks_loader
        self._cache_ttl_seconds = float(cache_ttl_seconds)
        self._refresh_cooldown_seconds = float(refresh_cooldown_seconds)
        self._lock = threading.Lock()
        self._keys: dict[str, Any] = {}
        self._all_keys: list[Any] = []
        self._fetched_at: float | None = None
        self._last_refresh_attempt: float | None = None

    @classmethod
    def from_env(cls) -> SupabaseAuthVerifier:
        supabase_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/") or None
        anon_key = os.environ.get("SUPABASE_ANON_KEY", "").strip() or None
        jwks_url = os.environ.get("SUPABASE_JWKS_URL", "").strip() or None
        issuer = os.environ.get("SUPABASE_JWT_ISSUER", "").strip() or None
        audience = (
            os.environ.get("SUPABASE_JWT_AUDIENCE", "").strip() or "authenticated"
        )
        raw_providers = os.environ.get("SUPABASE_OAUTH_PROVIDERS")
        if raw_providers is None:
            providers = ["google", "github"]
        else:
            providers = [
                item.strip() for item in raw_providers.split(",") if item.strip()
            ]
        return cls(
            supabase_url=supabase_url,
            anon_key=anon_key,
            jwks_url=jwks_url,
            issuer=issuer,
            audience=audience,
            oauth_providers=providers,
        )

    @property
    def enabled(self) -> bool:
        return bool(
            self.issuer
            and (self.jwks_url or self.supabase_url or self._jwks_loader is not None)
        )

    def public_config(self) -> dict[str, Any]:
        return {
            "supabase_enabled": bool(
                self.enabled and self.supabase_url and self.anon_key
            ),
            "supabase_url": (
                self.supabase_url if (self.enabled and self.anon_key) else None
            ),
            "supabase_anon_key": (
                self.anon_key if (self.enabled and self.supabase_url) else None
            ),
            "oauth_providers": (
                self.oauth_providers
                if (self.enabled and self.supabase_url and self.anon_key)
                else []
            ),
        }

    def _fetch_jwks(self) -> dict[str, Any]:
        if self._jwks_loader is not None:
            data = self._jwks_loader()
        else:
            if not self.jwks_url:
                raise SupabaseAuthError("JWKS URL is not configured")
            request = urllib.request.Request(
                self.jwks_url,
                headers={"Accept": "application/json"},
            )
            try:
                with urllib.request.urlopen(
                    request, timeout=5, context=_ssl_context()
                ) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                raise SupabaseAuthError(f"Failed to fetch JWKS: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            raise SupabaseAuthError("Invalid JWKS payload")
        return data

    def _refresh_keys_locked(self) -> None:
        self._last_refresh_attempt = time.monotonic()
        data = self._fetch_jwks()
        keys_by_kid: dict[str, Any] = {}
        all_keys: list[Any] = []
        for entry in data["keys"]:
            if not isinstance(entry, dict):
                continue
            try:
                jwk = jwt.PyJWK.from_dict(entry)
            except jwt.PyJWTError:
                continue
            all_keys.append(jwk.key)
            if jwk.key_id:
                keys_by_kid[jwk.key_id] = jwk.key
        if not all_keys:
            raise SupabaseAuthError("JWKS contains no usable signing keys")
        self._keys = keys_by_kid
        self._all_keys = all_keys
        self._fetched_at = time.monotonic()

    def _signing_key(self, kid: str | None) -> Any:
        with self._lock:
            now = time.monotonic()
            expired = (
                self._fetched_at is None
                or (now - self._fetched_at) >= self._cache_ttl_seconds
            )
            cooldown_elapsed = (
                self._last_refresh_attempt is None
                or (now - self._last_refresh_attempt)
                >= self._refresh_cooldown_seconds
            )
            if expired:
                if not cooldown_elapsed:
                    raise SupabaseAuthError("JWKS refresh is in cooldown")
                self._refresh_keys_locked()
            elif kid and kid not in self._keys:
                if cooldown_elapsed:
                    self._refresh_keys_locked()

            if kid:
                key = self._keys.get(kid)
                if key is None:
                    raise SupabaseAuthError("Signing key not found for token kid")
                return key
            if len(self._all_keys) == 1:
                return self._all_keys[0]
            raise SupabaseAuthError("Token header missing kid")

    def verify_token(self, token: str) -> SupabaseIdentity:
        if not self.enabled:
            raise SupabaseAuthError("Supabase auth verifier is not configured")
        if not token or not isinstance(token, str):
            raise SupabaseAuthError("Missing bearer token")

        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise SupabaseAuthError(f"Invalid JWT header: {exc}") from exc

        kid = header.get("kid")
        if kid is not None and not isinstance(kid, str):
            raise SupabaseAuthError("Invalid JWT kid header")

        signing_key = self._signing_key(kid)

        decode_kwargs: dict[str, Any] = {
            "algorithms": ["ES256", "RS256"],
            "audience": self.audience,
            "issuer": self.issuer,
            "options": {"require": ["exp", "sub", "iss"]},
        }

        try:
            claims = jwt.decode(token, signing_key, **decode_kwargs)
        except jwt.PyJWTError as exc:
            raise SupabaseAuthError(f"JWT verification failed: {exc}") from exc

        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise SupabaseAuthError("JWT missing valid sub claim")
        subject = subject.strip()

        raw_email = claims.get("email")
        if not isinstance(raw_email, str):
            raise SupabaseAuthError("JWT missing email claim")
        email = raw_email.strip().casefold()
        if not email:
            raise SupabaseAuthError("JWT missing email claim")

        user_metadata = claims.get("user_metadata")
        if not isinstance(user_metadata, dict):
            user_metadata = {}

        raw_name = ""
        for candidate in (
            user_metadata.get("name"),
            user_metadata.get("full_name"),
            user_metadata.get("preferred_username"),
            email.split("@")[0],
        ):
            if isinstance(candidate, str) and candidate.strip():
                raw_name = candidate.strip()
                break

        name = raw_name[:40].strip()
        if len(name) < 2:
            name = "회원"

        raw_verified = user_metadata.get("email_verified")
        if raw_verified is None:
            raw_verified = claims.get("email_verified")
        email_verified = raw_verified is True

        return SupabaseIdentity(
            subject=subject,
            email=email,
            name=name,
            email_verified=email_verified,
        )
