import asyncio
import logging
from dataclasses import dataclass
from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, Request

from . import db
from .config import settings

log = logging.getLogger(__name__)

ROLE_RANK = {"cashier": 1, "accountant": 2, "manager": 3, "owner": 4}

PERMISSIONS = {
    "view_dashboard": "cashier",
    "view_sales": "cashier",
    "view_finance": "accountant",
    "upload_data": "manager",
    "clean_data": "manager",
    "manage_inventory": "manager",
    "send_supplier_email": "manager",
    "manage_alerts": "manager",
    "manage_orders": "accountant",
    "delete_orders": "manager",
    "send_invoices": "cashier",
    "manage_integrations": "manager",
    "manage_team": "owner",
    "manage_billing": "owner",
    "manage_org": "owner",
    "view_audit": "manager",
}


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json", timeout=5)


_REQUIRED_CLAIMS = {"require": ["exp", "sub", "aud"]}


async def decode_token(token: str) -> dict:
    try:
        secret = settings.supabase_jwt_secret
        if secret:
            return jwt.decode(token, secret, algorithms=["HS256"],
                              audience="authenticated", options=_REQUIRED_CLAIMS)
        # In a thread: now and then this fetches the keys, and everyone else would wait for it.
        signing_key = await asyncio.to_thread(_jwks_client().get_signing_key_from_jwt, token)
        return jwt.decode(token, signing_key.key,
                          algorithms=[signing_key.algorithm_name or "ES256"],
                          audience="authenticated", options=_REQUIRED_CLAIMS)
    except jwt.PyJWTError as e:
        log.info("Session refused: %s", e)
        raise HTTPException(401, {"en": "Your session has ended. Sign in again.", "ar": "انتهت جلستك. سجّل دخولك مرة ثانية."}) from e


@dataclass
class User:
    id: str
    email: str
    full_name: str | None
    is_super_admin: bool
    proved_address: bool = False


_PROVES_ADDRESS = {"oauth", "otp", "magiclink", "recovery", "invite", "email/signup"}


def proved_address(claims: dict) -> bool:
    """Whether this session itself came from the mailbox (or Google). A password does not count: whoever
    registered the address first chose it, and Supabase keeps it when the real owner confirms later."""
    return any(isinstance(m, dict) and m.get("method") in _PROVES_ADDRESS for m in claims.get("amr") or [])


@dataclass
class Ctx:
    user: User
    org_id: str
    role: str
    test_shop: bool = False

    def can(self, perm: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[PERMISSIONS[perm]]


async def current_user(request: Request, authorization: str | None = Header(default=None)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Not signed in")
    claims = await decode_token(authorization.split(" ", 1)[1])
    uid = claims["sub"]
    email = claims.get("email", "")
    meta = claims.get("user_metadata") or {}
    prof = db.cache_get(("profile", uid), 60) or await db.fetchrow("select full_name, is_super_admin from profiles where id=$1", uid)
    if prof is not None:
        db.cache_set(("profile", uid), prof)
    if prof is None:
        await db.execute(
            "insert into profiles(id, full_name, locale) values($1,$2,$3) on conflict (id) do nothing",
            uid, meta.get("full_name") or email.split("@")[0], meta.get("locale") or "ar",
        )
        prof = {"full_name": meta.get("full_name"), "is_super_admin": False}
    user = User(uid, email, prof["full_name"], prof["is_super_admin"], proved_address(claims))
    request.state.user = user
    return user


# The public demo is retired: its two shops open for nobody, whoever still belongs to them.
# Drop this with its uses once their records are deleted.
RETIRED = ["al-nashama", "al-shifa"]


async def org_ctx(user: User = Depends(current_user), x_org_id: str | None = Header(default=None)) -> Ctx:
    if not x_org_id:
        raise HTTPException(400, "Missing X-Org-Id header")
    try:
        org_id = str(UUID(x_org_id))
    except ValueError:
        raise HTTPException(400, "Bad X-Org-Id")
    # Read on every request, never cached: a copy kept by another server would let a removed member stay in.
    m = await db.fetchrow("""select m.role, o.is_demo from memberships m join organizations o on o.id=m.org_id
                             where m.org_id=$1 and m.user_id=$2 and coalesce(o.slug,'')<>all($3::text[])""", org_id, user.id, RETIRED)
    if m is None:
        raise HTTPException(403, "You are not a member of this business")
    return Ctx(user, org_id, m["role"], m["is_demo"])


async def many_reads(_: Ctx = Depends(org_ctx)) -> None:
    """Marks the pages of a router, after the sign-in check so that check never queues."""
    db.many_reads()


# A made-up business kept for testing (organizations.is_demo): its team and settings stay as they are.
TEST_SHOP_LOCKED = {"manage_team", "manage_org"}


def require(perm: str):
    async def dep(ctx: Ctx = Depends(org_ctx)) -> Ctx:
        if not ctx.can(perm):
            raise HTTPException(403, f"Your role ({ctx.role}) cannot do this")
        if perm in TEST_SHOP_LOCKED and ctx.test_shop:
            raise HTTPException(403, {"en": "This is a test business. Its team and settings can't be changed.",
                                      "ar": "هاد مشروع للفحص. ما بتقدر تغيّر فريقه أو إعداداته."})
        return ctx
    return dep


def is_support(user: User) -> bool:
    return bool(user.is_super_admin) and not (user.email or "").strip().casefold().endswith(".example.com")


async def super_admin(user: User = Depends(current_user)) -> User:
    if not is_support(user):
        raise HTTPException(403, "Founder console only")
    return user
