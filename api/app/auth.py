from dataclasses import dataclass
from functools import lru_cache

import jwt
from fastapi import Depends, Header, HTTPException, Request

from . import db
from .config import settings

ROLE_RANK = {"cashier": 1, "accountant": 2, "manager": 3, "owner": 4}

# A cashier reads the dashboard, sales, products and stock, and customers, and in
# those only what services/cashier.py lists. Everything that tells what the
# business pays, earns or plans is "view_finance".
PERMISSIONS = {
    "view_dashboard": "cashier",
    "view_sales": "cashier",
    "view_finance": "accountant",
    "upload_data": "manager",
    "clean_data": "manager",
    "manage_inventory": "manager",
    "send_supplier_email": "manager",
    "manage_alerts": "manager",
    "manage_integrations": "manager",
    "manage_team": "owner",
    "manage_billing": "owner",
    "manage_org": "owner",
    "view_audit": "manager",
}


@lru_cache
def _jwks_client() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{settings.supabase_url}/auth/v1/.well-known/jwks.json")


# claims مطلوبة في كل رمز. PyJWT الافتراضي يفحص exp فقط إذا كان موجوداً،
# ولا يتطلّب أي claim. بدون هذا، رمز بلا exp لا ينتهي أبداً.
_REQUIRED_CLAIMS = {"require": ["exp", "sub", "aud"]}


def decode_token(token: str) -> dict:
    try:
        secret = settings.supabase_jwt_secret
        if secret:
            # الخوارزمية مثبّتة من الخادم، لا من ترويسة الرمز. بدون هذا كان
            # المهاجم يختار الفرع بترويسة "alg": "HS256"، فإن كان السرّ
            # مكشوفاً بأي طريقة يستطيع تزوير أي رمز.
            return jwt.decode(token, secret, algorithms=["HS256"],
                              audience="authenticated", options=_REQUIRED_CLAIMS)
        # لا سرّ HMAC مضبوط → JWKS/ES256 حصراً. خوارزمية المفتاح نفسه
        # هي المرجع، لا أي قيمة في الترويسة.
        signing_key = _jwks_client().get_signing_key_from_jwt(token)
        return jwt.decode(token, signing_key.key,
                          algorithms=[signing_key.algorithm_name or "ES256"],
                          audience="authenticated", options=_REQUIRED_CLAIMS)
    except jwt.PyJWTError as e:
        raise HTTPException(401, f"Invalid session: {e}") from e


@dataclass
class User:
    id: str
    email: str
    full_name: str | None
    is_super_admin: bool


@dataclass
class Ctx:
    user: User
    org_id: str
    role: str

    def can(self, perm: str) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK[PERMISSIONS[perm]]


async def current_user(request: Request, authorization: str | None = Header(default=None)) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Not signed in")
    claims = decode_token(authorization.split(" ", 1)[1])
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
    user = User(uid, email, prof["full_name"], prof["is_super_admin"])
    request.state.user = user
    return user


async def org_ctx(user: User = Depends(current_user), x_org_id: str | None = Header(default=None)) -> Ctx:
    if not x_org_id:
        raise HTTPException(400, "Missing X-Org-Id header")
    import re as _re
    if not _re.fullmatch(r"[0-9a-fA-F-]{36}", x_org_id):
        raise HTTPException(400, "Bad X-Org-Id")
    m = db.cache_get(("member", user.id, x_org_id), 30) or await db.fetchrow("select role from memberships where org_id=$1 and user_id=$2", x_org_id, user.id)
    if m is not None:
        db.cache_set(("member", user.id, x_org_id), m)
    if m is None:
        raise HTTPException(403, "You are not a member of this business")
    return Ctx(user, x_org_id, m["role"])


def require(perm: str):
    async def dep(ctx: Ctx = Depends(org_ctx)) -> Ctx:
        if not ctx.can(perm):
            raise HTTPException(403, f"Your role ({ctx.role}) cannot do this")
        return ctx
    return dep


def is_support(user: User) -> bool:
    """IDRAK's own staff, by the flag on their profile and nothing a browser sends.

    Being support opens tools; it does not open businesses. Every connection
    route still goes through org_ctx, so support works only inside a business
    that has made them a member of it.
    """
    # دفاع ثانٍ: حسابات العرض التجريبي تُنشأ بكلمة مرور مشتركة تصل إلى
    # المتصفّح، فلا يجوز أن تفتح وحدة التحكّم العابرة للمستأجرين مهما كان
    # العلم في قاعدة البيانات. هذا يُبطل أي بذر قديم أو مستقبلي يمنحها الصلاحية.
    return bool(user.is_super_admin) and not (user.email or "").strip().casefold().endswith(".example.com")


async def super_admin(user: User = Depends(current_user)) -> User:
    if not is_support(user):
        raise HTTPException(403, "Founder console only")
    return user
