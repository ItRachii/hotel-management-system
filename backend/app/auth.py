"""Staff logins, tokens and role checks."""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import settings

ROLES = ("manager", "front_desk")
TOKEN_LIFETIME = timedelta(hours=12)

# A JWT_SECRET set to nothing would let anyone sign a token.
_FALLBACK_SECRET = secrets.token_hex(32)
# Checked for unknown users, so that they take as long to refuse as known ones.
_NO_SUCH_USER = "scrypt$16384$8$1$" + "00" * 16 + "$" + "00" * 32

_bearer = HTTPBearer(auto_error=False)


def authenticate(username: str, password: str) -> str | None:
    """The user's role, or None if the name or the password is wrong."""
    user = next((u for u in settings.HOTEL_USERS if u.username == username), None)
    matches = _verify(password, user.password_scrypt if user else _NO_SUCH_USER)
    return user.role if user and matches else None


def issue_token(username: str, role: str) -> str:
    claims = {"sub": username, "role": role, "exp": datetime.now(UTC) + TOKEN_LIFETIME}
    return jwt.encode(claims, _secret(), algorithm="HS256")


def role_of(token: str) -> str | None:
    """The role a good token carries; None for any other string."""
    try:
        claims = jwt.decode(token, _secret(), algorithms=["HS256"],
                            options={"require": ["sub", "role", "exp"]})
    except (jwt.InvalidTokenError, UnicodeError):  # a lone surrogate
        return None
    return claims["role"] if claims["role"] in ROLES else None


def require_login(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> str:
    """Dependency: the role of the logged-in caller, whichever it is."""
    role = role_of(credentials.credentials) if credentials else None
    if role is None:
        raise HTTPException(401, "not logged in", headers={"WWW-Authenticate": "Bearer"})
    return role


def require_manager(role: str = Depends(require_login)) -> str:
    if role != "manager":
        raise HTTPException(403, "managers only")
    return role


def _secret() -> str:
    return settings.JWT_SECRET or _FALLBACK_SECRET


def _verify(password: str, stored: str) -> bool:
    """Check against scrypt$<n>$<r>$<p>$<salt_hex>$<hash_hex> (see .env.example)."""
    try:
        _, n, r, p, salt, expected = stored.split("$")
        digest = hashlib.scrypt(password.encode("utf-8", "surrogatepass"),
                                salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                                dklen=32)
        return hmac.compare_digest(digest, bytes.fromhex(expected))
    except (ValueError, OverflowError, MemoryError):
        return False  # settings are checked at startup; never a 500 if one slips by
