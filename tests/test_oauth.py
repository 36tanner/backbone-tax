"""OAuth sign-in: the MCP SDK's own client goes through discovery, registration, consent and token exchange."""

from __future__ import annotations

import base64
import hashlib
import secrets
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

from .conftest import Server, structured

REDIRECT = "http://localhost:47123/callback"


class MemoryStorage:
    def __init__(self) -> None:
        self.tokens: OAuthToken | None = None
        self.client: OAuthClientInformationFull | None = None

    async def get_tokens(self) -> OAuthToken | None:
        return self.tokens

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self.tokens = tokens

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        return self.client

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self.client = client_info


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def ticket_from(location: str) -> str:
    assert location.startswith("/#/connect/"), location
    return location.removeprefix("/#/connect/")


async def consent(server: Server, authorize_url: str, approve: dict[str, Any]) -> dict[str, list[str]]:
    """Play the owner's browser: follow /authorize to the console, then approve there."""
    async with httpx2.AsyncClient() as browser:
        r = await browser.get(authorize_url)
        assert r.status_code == 302, r.text
        ticket = ticket_from(r.headers["location"])
    async with server.client() as owner:
        r = await owner.post("/api/v1/oauth/approve", json={"ticket": ticket, **approve})
        assert r.status_code == 200, r.text
        return parse_qs(urlsplit(r.json()["redirect_to"]).query)


async def test_mcp_sdk_client_signs_in_end_to_end(server: Server) -> None:
    storage = MemoryStorage()
    callback: dict[str, list[str]] = {}

    async def redirect_handler(url: str) -> None:
        callback.update(await consent(server, url, {"agent_id": "claude", "create": True, "name": "Claude"}))

    async def callback_handler() -> AuthorizationCodeResult:
        return AuthorizationCodeResult(code=callback["code"][0], state=callback.get("state", [None])[0])

    auth = OAuthClientProvider(
        server_url=f"{server.url}/mcp",
        client_metadata=OAuthClientMetadata(
            client_name="Claude", redirect_uris=[REDIRECT], grant_types=["authorization_code", "refresh_token"]
        ),
        storage=storage,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )
    async with (
        httpx2.AsyncClient(auth=auth, timeout=30) as hc,
        Client(streamable_http_client(f"{server.url}/mcp", http_client=hc)) as c,
    ):
        agents = structured(await c.call_tool("list_agents", {}))
        assert agents["you"] == "claude"

    assert storage.tokens and storage.tokens.access_token.startswith("bbo_")
    async with server.client() as owner:
        conns = (await owner.get("/api/v1/oauth/connections")).json()["connections"]
        assert [(x["agent"], x["app"]) for x in conns] == [("claude", "Claude")]
        me = (await owner.get("/api/v1/agents", params={"include_inactive": True})).json()["agents"]
        assert any(a["id"] == "claude" for a in me)

        # The owner can cut the app off; its token stops working at once.
        assert (await owner.delete(f"/api/v1/oauth/connections/{conns[0]['id']}")).status_code == 204
    async with server.client(storage.tokens.access_token) as app:
        assert (await app.get("/api/v1/me")).status_code == 401


async def _register(c: httpx2.AsyncClient, **extra: Any) -> dict[str, Any]:
    r = await c.post(
        "/register",
        json={
            "client_name": "ChatGPT",
            "redirect_uris": [REDIRECT],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
            **extra,
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


async def test_codes_refresh_and_pause(server: Server) -> None:
    await server.add_agent("chatgpt")
    async with httpx2.AsyncClient(base_url=server.url) as c:
        client = await _register(c)
        verifier, challenge = pkce()
        query = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "xyz",
            "resource": f"{server.url}/mcp",
        }
        url = f"{server.url}/authorize?" + httpx2.QueryParams(query).__str__()
        back = await consent(server, url, {"agent_id": "chatgpt"})
        assert back["state"] == ["xyz"]
        code = back["code"][0]

        form = {"grant_type": "authorization_code", "client_id": client["client_id"], "redirect_uri": REDIRECT}
        bad = await c.post("/token", data={**form, "code": code, "code_verifier": "not-the-verifier"})
        assert bad.status_code == 400 and bad.json()["error"] == "invalid_grant"

        ok = await c.post("/token", data={**form, "code": code, "code_verifier": verifier})
        assert ok.status_code == 200, ok.text
        tokens = ok.json()
        assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 24 * 3600

        again = await c.post("/token", data={**form, "code": code, "code_verifier": verifier})
        assert again.status_code == 400  # one use only

        me = await c.get("/api/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
        assert me.json()["id"] == "chatgpt" and me.json()["is_admin"] is False

        refresh = {"grant_type": "refresh_token", "client_id": client["client_id"]}
        r = await c.post("/token", data={**refresh, "refresh_token": tokens["refresh_token"]})
        assert r.status_code == 200, r.text
        new = r.json()
        assert new["refresh_token"] != tokens["refresh_token"]
        replay = await c.post("/token", data={**refresh, "refresh_token": tokens["refresh_token"]})
        assert replay.status_code == 400  # rotated: the old refresh token is spent
        assert (
            await c.get("/api/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
        ).status_code == 401

        # Pausing the agent refuses the app (403, so it doesn't try to sign in again) but keeps its sign-in:
        # refreshing still works, and resuming needs no new consent.
        async with server.client() as owner:
            await owner.patch("/api/v1/agents/chatgpt", json={"is_active": False})
        r = await c.get("/api/v1/me", headers={"Authorization": f"Bearer {new['access_token']}"})
        assert r.status_code == 403 and "paused" in r.json()["detail"]
        r = await c.post("/token", data={**refresh, "refresh_token": new["refresh_token"]})
        assert r.status_code == 200, r.text
        new = r.json()
        async with server.client() as owner:
            await owner.patch("/api/v1/agents/chatgpt", json={"is_active": True})
        auth = {"Authorization": f"Bearer {new['access_token']}"}
        assert (await c.get("/api/v1/me", headers=auth)).status_code == 200

        # Pausing just this app link: same effect, only for this app.
        async with server.client() as owner:
            conn = (await owner.get("/api/v1/oauth/connections")).json()["connections"][0]
            assert conn["paused"] is False
            r = await owner.patch(f"/api/v1/oauth/connections/{conn['id']}", json={"paused": True})
            assert r.status_code == 204
            assert (await owner.get("/api/v1/oauth/connections")).json()["connections"][0]["paused"] is True
        r = await c.get("/api/v1/me", headers=auth)
        assert r.status_code == 403 and "ChatGPT" in r.json()["detail"]
        r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=auth)
        assert r.status_code == 403 and "www-authenticate" not in r.headers
        async with server.client() as owner:
            await owner.patch(f"/api/v1/oauth/connections/{conn['id']}", json={"paused": False})
        assert (await c.get("/api/v1/me", headers=auth)).status_code == 200


async def test_registration_refuses_dangerous_redirects(server: Server) -> None:
    async with httpx2.AsyncClient(base_url=server.url) as c:
        for uri in ["javascript:alert(1)", "http://evil.example/cb", "data:text/html,hi"]:
            r = await c.post("/register", json={"client_name": "x", "redirect_uris": [uri]})
            assert r.status_code == 400, uri
        assert (await _register(c, redirect_uris=["cursor://anysphere.cursor-mcp/oauth/callback"]))["client_id"]
        assert (await _register(c, redirect_uris=["https://claude.ai/api/mcp/auth_callback"]))["client_id"]


async def test_discovery_documents_and_challenge(server: Server) -> None:
    async with httpx2.AsyncClient(base_url=server.url) as c:
        prm = (await c.get("/.well-known/oauth-protected-resource/mcp")).json()
        assert prm["resource"] == f"{server.url}/mcp" and prm["authorization_servers"] == [server.url]
        meta = (await c.get("/.well-known/oauth-authorization-server")).json()
        assert meta["issuer"] == server.url
        assert meta["code_challenge_methods_supported"] == ["S256"]
        assert meta["registration_endpoint"] == f"{server.url}/register"

        r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 401
        challenge = r.headers["www-authenticate"]
        assert f'resource_metadata="{server.url}/.well-known/oauth-protected-resource/mcp"' in challenge
        r = await c.post("/mcp", json={}, headers={"Authorization": "Bearer bbo_nope"})
        assert 'error="invalid_token"' in r.headers["www-authenticate"]

        # A token for some other server is refused before the owner is even asked.
        client = await _register(c)
        _, challenge_ = pkce()
        q = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT,
            "code_challenge": challenge_,
            "resource": "https://elsewhere.example/mcp",
        }
        r = await c.get("/authorize", params=q)
        assert r.status_code == 302 and "error=invalid_target" in r.headers["location"]


async def test_consent_is_owner_only_and_never_as_owner(server: Server) -> None:
    agent_token = await server.add_agent("grok")
    async with httpx2.AsyncClient(base_url=server.url) as c:
        client = await _register(c, client_name="Grok")
        _, challenge = pkce()
        q = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
        }
        ticket = ticket_from((await c.get("/authorize", params=q)).headers["location"])

    async with server.client(agent_token) as agent:
        assert (await agent.post("/api/v1/oauth/inspect", json={"ticket": ticket})).status_code == 403
    async with server.client() as owner:
        info = (await owner.post("/api/v1/oauth/inspect", json={"ticket": ticket})).json()
        assert info["app"] == "Grok" and info["suggested_id"] == "grok" and info["suggested_exists"] is True
        assert info["redirect_host"] == "localhost"
        r = await owner.post("/api/v1/oauth/approve", json={"ticket": ticket, "agent_id": "owner"})
        assert r.status_code == 422 and "never as you" in r.json()["detail"]
        r = await owner.post("/api/v1/oauth/approve", json={"ticket": ticket[:-2] + "xx", "agent_id": "grok"})
        assert r.status_code == 422 and "expired" in r.json()["detail"]
        denied = (await owner.post("/api/v1/oauth/deny", json={"ticket": ticket})).json()["redirect_to"]
        assert denied.startswith(REDIRECT) and "error=access_denied" in denied


async def test_lenient_scopes_and_loopback_ports(server: Server) -> None:
    """Desktop apps pick a free port at sign-in, and some ask for scopes like "openid"."""
    async with httpx2.AsyncClient(base_url=server.url) as c:
        client = await _register(c)
        _, challenge = pkce()
        base = {"response_type": "code", "client_id": client["client_id"], "code_challenge": challenge}
        r = await c.get(
            "/authorize", params={**base, "redirect_uri": "http://localhost:51999/callback", "scope": "openid"}
        )
        assert r.status_code == 302 and r.headers["location"].startswith("/#/connect/")
        r = await c.get("/authorize", params={**base, "redirect_uri": "http://localhost:51999/elsewhere"})
        assert r.status_code == 400  # a different path is still refused
