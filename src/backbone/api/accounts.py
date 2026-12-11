"""Console sessions and accounts.

- GET /session tells the sign-in page what this server offers (accounts, sign-ups, policy links).
- POST /session signs in with the admin token or, on a server with accounts, email and password.
- POST /accounts signs up (BACKBONE_SIGNUPS=open, or invite with a code).
- /account is the signed-in account's own settings: name, password, provider keys, sign out
  everywhere, delete.
- /admin/accounts and /admin/invites are for the server owner (the admin token): list, disable, invite.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from backbone.auth import SESSION_COOKIE, SessionSigner, principal_of
from backbone.db.models import User
from backbone.hub import Hub
from backbone.services import accounts as accounts_svc
from backbone.services.agents import tokens_equal
from backbone.services.errors import Forbidden, Invalid, TooMany

router = APIRouter(prefix="/api/v1")


def _hub(request: Request) -> Hub:
    return request.app.state.hub


def _signer(hub: Hub) -> SessionSigner:
    return SessionSigner(hub.settings.effective_secret_key, hub.settings.effective_admin_token)


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_cookie(response: Response, hub: Hub, value: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        value,
        max_age=hub.settings.session_days * 86400,
        httponly=True,
        samesite="strict",
        secure=hub.settings.secure_cookies,
        path="/",
    )


def _account_cookie(response: Response, hub: Hub, user: User) -> None:
    hub.account_cache.pop(user.id, None)
    _set_cookie(response, hub, _signer(hub).issue_account(user.id, user.session_epoch, hub.settings.session_days))


async def _accounts_on(hub: Hub) -> bool:
    """Show email sign-in: sign-ups are on, or someone already has an account."""
    if hub.settings.signups != "closed":
        return True
    async with hub.db.session() as s:
        return await accounts_svc.count_users(s) > 0


# ---- sessions -------------------------------------------------------------------------------------


class LoginIn(BaseModel):
    token: str | None = Field(default=None, max_length=512)
    email: str | None = Field(default=None, max_length=254)
    password: str | None = Field(default=None, max_length=accounts_svc.PASSWORD_MAX)


@router.get("/session")
async def session_info(request: Request) -> dict[str, Any]:
    hub = _hub(request)
    st = hub.settings
    return {
        "accounts": await _accounts_on(hub),
        "signups": st.signups,
        "privacy_url": st.privacy_url,
        "terms_url": st.terms_url,
        "support_url": st.support_url,
    }


@router.post("/session", status_code=204)
async def login(body: LoginIn, request: Request, response: Response) -> None:
    hub = _hub(request)
    if body.token:
        if not tokens_equal(body.token.strip(), hub.settings.effective_admin_token):
            raise Forbidden("That isn't the admin token.")
        _set_cookie(response, hub, _signer(hub).issue(hub.settings.session_days))
        return
    if not body.email or not body.password:
        raise Invalid("Give your email and password.")
    ip, email = _client(request), body.email.strip().lower()
    if hub.sign_in_per_email.blocked(email) or not hub.sign_in_per_ip.allow(ip):
        raise TooMany("Too many sign-in attempts. Wait a few minutes and try again.")
    async with hub.db.session() as s:
        user = await accounts_svc.authenticate(s, email, body.password)
        if user is None:
            hub.sign_in_per_email.allow(email)
            raise Forbidden("That email and password don't match an account.")
        hub.sign_in_per_email.reset(email)
        _account_cookie(response, hub, user)


@router.delete("/session", status_code=204)
async def logout(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


# ---- sign-up --------------------------------------------------------------------------------------


class SignUpIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=accounts_svc.PASSWORD_MAX)
    name: str = Field(default="", max_length=128)
    invite: str | None = Field(default=None, max_length=128)


@router.post("/accounts", status_code=201)
async def sign_up(body: SignUpIn, request: Request, response: Response) -> dict[str, Any]:
    hub = _hub(request)
    policy = hub.settings.signups
    if policy == "closed":
        raise Forbidden("Sign-ups are closed on this server. Ask whoever runs it for an account.")
    if policy == "invite" and not (body.invite or "").strip():
        raise Forbidden("Sign-ups on this server need an invite code.")
    if not hub.sign_up_per_ip.allow(_client(request)):
        raise TooMany("Too many sign-ups from here. Try again later.")
    async with hub.db.session() as s:
        user = await accounts_svc.create_user(
            s, body.email, body.password, body.name, invite=body.invite.strip() if policy == "invite" else None
        )
        modes = await accounts_svc.modes_of(s, user.id)
        _account_cookie(response, hub, user)
        out = {"id": user.id, "email": user.email, "name": user.name, "mode": modes[0]}
    await hub.refresh_workspaces()
    return out


# ---- the signed-in account --------------------------------------------------------------------------


def _account_id(request: Request) -> str:
    actor = getattr(request.state, "actor", None)
    principal = principal_of(request.scope.get("state", {}))
    if actor is None or not actor.is_admin or principal.user_id is None:
        raise Forbidden("Sign in with an account for this. The admin token has no account settings.")
    return principal.user_id


def account_out(hub: Hub, user: User, modes: int) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "created_at": user.created_at,
        "last_sign_in_at": user.last_sign_in_at,
        "disabled": user.disabled_at is not None,
        "modes": modes,
        "keys": accounts_svc.key_status(hub.settings, user),
    }


@router.get("/account")
async def get_account(request: Request) -> dict[str, Any]:
    hub, user_id = _hub(request), _account_id(request)
    async with hub.db.session() as s:
        user = await accounts_svc.get_user(s, user_id)
        out = account_out(hub, user, len(await accounts_svc.modes_of(s, user_id)))
    out["limits"] = {"modes": hub.settings.account_modes, "agents": hub.settings.account_agents}
    return out


class AccountPatch(BaseModel):
    name: str = Field(max_length=128)


@router.patch("/account", status_code=204)
async def update_account(body: AccountPatch, request: Request) -> None:
    hub, user_id = _hub(request), _account_id(request)
    async with hub.db.session() as s:
        user = await accounts_svc.get_user(s, user_id)
        user.name = " ".join(body.name.split())[:128] or user.name


class PasswordIn(BaseModel):
    current: str = Field(max_length=accounts_svc.PASSWORD_MAX)
    new: str = Field(max_length=accounts_svc.PASSWORD_MAX)


@router.post("/account/password", status_code=204)
async def change_password(body: PasswordIn, request: Request, response: Response) -> None:
    """Change the password. Every other console session signs out; this one gets a fresh cookie."""
    hub, user_id = _hub(request), _account_id(request)
    async with hub.db.session() as s:
        user = await accounts_svc.get_user(s, user_id)
        await accounts_svc.change_password(s, user, body.current, body.new)
        _account_cookie(response, hub, user)


@router.post("/account/sign-out-everywhere", status_code=204)
async def sign_out_everywhere(request: Request, response: Response) -> None:
    hub, user_id = _hub(request), _account_id(request)
    async with hub.db.session() as s:
        user = await accounts_svc.get_user(s, user_id)
        await accounts_svc.sign_out_everywhere(s, user)
        _account_cookie(response, hub, user)


class KeysIn(BaseModel):
    anthropic: str | None = Field(default=None, max_length=512)
    openai: str | None = Field(default=None, max_length=512)
    xai: str | None = Field(default=None, max_length=512)


@router.put("/account/keys")
async def set_keys(body: KeysIn, request: Request) -> dict[str, bool]:
    """Set (a value) or clear ("") provider keys. Fields left out keep their key. Keys never come back out."""
    hub, user_id = _hub(request), _account_id(request)
    async with hub.db.session() as s:
        user = await accounts_svc.get_user(s, user_id)
        await accounts_svc.set_keys(s, hub.settings, user, body.model_dump(exclude_unset=True))
        return accounts_svc.key_status(hub.settings, user)


class DeleteIn(BaseModel):
    password: str = Field(max_length=accounts_svc.PASSWORD_MAX)


@router.post("/account/delete", status_code=204)
async def delete_account(body: DeleteIn, request: Request, response: Response) -> None:
    """Delete the account and everything in its modes, for good."""
    hub, user_id = _hub(request), _account_id(request)
    async with hub.db.session() as s:
        user = await accounts_svc.get_user(s, user_id)
        if not await accounts_svc.password_ok(user, body.password):
            raise Invalid("That password isn't right.")
        await accounts_svc.delete_user(s, user_id)
    hub.account_cache.pop(user_id, None)
    hub.token_cache.clear()
    await hub.refresh_workspaces()
    response.delete_cookie(SESSION_COOKIE, path="/")


# ---- the server owner: accounts and invites ------------------------------------------------------------


def _server_owner(request: Request) -> Hub:
    actor = getattr(request.state, "actor", None)
    if actor is None or not actor.is_admin or principal_of(request.scope.get("state", {})).user_id is not None:
        raise Forbidden("Only whoever runs this server (the admin token) can do this.")
    return _hub(request)


@router.get("/admin/accounts")
async def list_accounts(request: Request) -> dict[str, Any]:
    hub = _server_owner(request)
    async with hub.db.session() as s:
        rows = await accounts_svc.list_users(s)
        accounts = [account_out(hub, u, n) | {"keys": None} for u, n in rows]
    return {"accounts": accounts, "signups": hub.settings.signups}


class AccountAdminPatch(BaseModel):
    disabled: bool


@router.patch("/admin/accounts/{user_id}", status_code=204)
async def disable_account(user_id: str, body: AccountAdminPatch, request: Request) -> None:
    hub = _server_owner(request)
    async with hub.db.session() as s:
        await accounts_svc.set_disabled(s, user_id, body.disabled)
    hub.account_cache.pop(user_id, None)
    hub.token_cache.clear()
    await hub.refresh_workspaces()


class InviteIn(BaseModel):
    email: str | None = Field(default=None, max_length=254)
    days: int = Field(default=7, ge=1, le=90)


@router.post("/admin/invites", status_code=201)
async def create_invite(body: InviteIn, request: Request) -> dict[str, str]:
    hub = _server_owner(request)
    async with hub.db.session() as s:
        code = await accounts_svc.create_invite(s, body.email or None, body.days)
    return {"code": code, "link": f"{hub.settings.base_url}/#join/{code}"}
