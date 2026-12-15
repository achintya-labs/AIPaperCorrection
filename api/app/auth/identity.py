"""Who is making this request? Ask Tinyauth, with the visitor's own session cookie.

The API never trusts identity headers from the request. It forwards the browser's Cookie header to Tinyauth
(GET /api/context/user) and believes only Tinyauth's answer. A forged or expired cookie comes back "not authenticated".
Anything else on the private network that sends a made-up header gets nothing from this.

Each domain has its own Tinyauth instance (its own cookie), so the instance is picked from the forwarded host.
"""

import hashlib
import logging
import time
from dataclasses import dataclass

import httpx
from fastapi import HTTPException, Request, status

from app.config import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Identity:
    email: str
    name: str
    # How they signed in at Tinyauth: `provider` is "ldap", "google", "local", ...; `username` is, for "ldap", the LDAP uid they typed. An LDAP
    # person is recognised by that uid, never by their mail (which an LDAP user may be able to edit); everyone else by Tinyauth's email.
    username: str = ""
    provider: str = ""


_cache: dict[str, tuple[float, Identity | None]] = {}
_CACHE_MAX = 2000


def _instance_for(host: str) -> str:
    s = get_settings()
    host = host.split(",")[0].strip().lower()
    for pair in filter(None, (p.strip() for p in s.tinyauth_instances.split(","))):
        h, _, url = pair.partition("=")
        if h.strip().lower() == host and url.strip():
            return url.strip().rstrip("/")
    return s.tinyauth_url.rstrip("/")


def _csrf_retry(base: str, cookie: str) -> httpx.Response:
    """Newer Tinyauth (nightly after 5.2.0) refuses GET /api/context/user without its CSRF double-submit: the CSRF cookie plus an
    `x-csrf-token` header. Both come from GET /api/context/app (cookie in Set-Cookie when the visitor has none yet, token in app.csrf)."""
    app = httpx.get(f"{base}/api/context/app", headers={"Cookie": cookie}, timeout=5.0)
    app.raise_for_status()
    token = str(((app.json().get("app") or {}).get("csrf")) or "")
    extra = "; ".join(f"{k}={v}" for k, v in app.cookies.items())
    headers = {"Cookie": f"{cookie}; {extra}" if extra else cookie}
    if token:
        headers["x-csrf-token"] = token
    return httpx.get(f"{base}/api/context/user", headers=headers, timeout=5.0)


def _ask_tinyauth(base: str, cookie: str) -> Identity | None:
    try:
        r = httpx.get(f"{base}/api/context/user", headers={"Cookie": cookie}, timeout=5.0)
        if r.status_code == 403:
            r = _csrf_retry(base, cookie)
        r.raise_for_status()
        auth = r.json().get("auth") or {}
    except (httpx.HTTPError, ValueError) as e:
        log.warning("sign-in service %s: asking who the visitor is failed: %r", base, e)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The sign-in service is unavailable") from e
    email = str(auth.get("email") or "").strip()
    if not auth.get("authenticated") or not email:
        return None
    return Identity(
        email=email,
        name=str(auth.get("name") or "").strip(),
        username=str(auth.get("username") or "").strip(),
        provider=str(auth.get("providerId") or "").strip().lower(),
    )


def _host_of(request: Request) -> str:
    return request.headers.get("x-forwarded-host") or request.headers.get("host") or ""


def logout(request: Request) -> list[str]:
    """End the visitor's Tinyauth session (POST /api/user/logout with their cookie). Returns Tinyauth's Set-Cookie headers, which clear the
    cookie in the browser, for the caller to pass on. Nobody is signed in afterwards, here or at Tinyauth."""
    cookie = request.headers.get("cookie", "")
    if not cookie:
        return []
    base = _instance_for(_host_of(request))
    try:
        r = httpx.post(f"{base}/api/user/logout", headers={"Cookie": cookie}, timeout=5.0)
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The sign-in service is unavailable") from e
    _cache.pop(hashlib.sha256(f"{base}\0{cookie}".encode()).hexdigest(), None)
    return r.headers.get_list("set-cookie")


def get_identity(request: Request) -> Identity:
    """FastAPI dependency (tests override it). 401 when not signed in, 503 when Tinyauth can't be reached."""
    cookie = request.headers.get("cookie", "")
    if not cookie:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    base = _instance_for(_host_of(request))
    key = hashlib.sha256(f"{base}\0{cookie}".encode()).hexdigest()
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        who = hit[1]
    else:
        who = _ask_tinyauth(base, cookie)
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        # Short on purpose: signing out or being removed takes effect within a few seconds.
        _cache[key] = (now + get_settings().tinyauth_cache_seconds, who)
    if who is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return who
