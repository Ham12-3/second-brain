"""Google OAuth for the Gmail and Calendar MCP servers (user-delegated, refresh token in .env).

`brainos connect google` runs the one-time browser consent (loopback redirect + PKCE) and writes
GOOGLE_REFRESH_TOKEN to .env. At runtime GoogleTokenProvider swaps it for short-lived access
tokens, refreshed a minute before they expire.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import secrets
import socketserver
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx2

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (an endpoint, not a secret)
# Least privilege for Phase 4: read calendars and events; compose (drafts) in Gmail.
SCOPES = [
    "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    "https://www.googleapis.com/auth/calendar.events.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]


class GoogleAuthError(RuntimeError):
    pass


@dataclass
class GoogleTokenProvider:
    client_id: str
    client_secret: str
    refresh_token: str
    _access_token: str | None = None
    _expires_at: float = 0.0
    _lock: asyncio.Lock | None = None

    async def __call__(self) -> str:
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            if self._access_token and time.monotonic() < self._expires_at - 60:
                return self._access_token
            async with httpx2.AsyncClient(timeout=20) as http:
                response = await http.post(
                    TOKEN_URL,
                    data={
                        "grant_type": "refresh_token",
                        "refresh_token": self.refresh_token,
                        "client_id": self.client_id,
                        "client_secret": self.client_secret,
                    },
                )
            if response.status_code != 200:
                # Don't echo the body: it can contain token material on some errors.
                raise GoogleAuthError(
                    f"Google token refresh failed ({response.status_code}). "
                    "Run `uv run brainos connect google` again."
                )
            data = response.json()
            self._access_token = str(data["access_token"])
            self._expires_at = time.monotonic() + float(data.get("expires_in", 3600))
            return self._access_token


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    return verifier, challenge.decode().rstrip("=")


def authorisation_url(client_id: str, redirect_uri: str, state: str, challenge: str) -> str:
    query = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{AUTH_URL}?{urllib.parse.urlencode(query)}"


def run_consent_flow(
    client_id: str,
    client_secret: str,
    *,
    show_url: Callable[[str], object],
    timeout: float = 300,
) -> str:
    """One-time browser consent on a loopback port. Returns the refresh token."""
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(24)
    result: dict[str, str] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            params = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            ok = params.get("state", [""])[0] == state and "code" in params
            if ok:
                result["code"] = params["code"][0]
            else:
                result["error"] = params.get("error", ["state mismatch"])[0]
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            message = (
                "BrainOS is connected to Google. You can close this tab."
                if ok
                else "Google sign-in failed. Go back to the terminal."
            )
            self.wfile.write(message.encode())

        def log_message(self, *args: object) -> None:
            return None

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = timeout
        redirect_uri = f"http://127.0.0.1:{server.server_address[1]}/callback"
        show_url(authorisation_url(client_id, redirect_uri, state, challenge))
        server.handle_request()  # one request, or give up after `timeout`
    if "code" not in result:
        raise GoogleAuthError(
            f"Google sign-in did not complete ({result.get('error', 'timed out')})."
        )
    return exchange_code(client_id, client_secret, result["code"], redirect_uri, verifier)


def exchange_code(
    client_id: str, client_secret: str, code: str, redirect_uri: str, verifier: str
) -> str:
    with httpx2.Client(timeout=20) as http:
        response = http.post(
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "code_verifier": verifier,
            },
        )
    if response.status_code != 200:
        raise GoogleAuthError(f"Google rejected the sign-in ({response.status_code}).")
    token = response.json().get("refresh_token")
    if not token:
        raise GoogleAuthError("Google didn't return a refresh token. Revoke access and try again.")
    return str(token)


def set_env_value(env_path: Path, key: str, value: str) -> None:
    """Set KEY=value in .env, replacing an existing line, keeping everything else."""
    lines = env_path.read_text("utf-8").splitlines() if env_path.exists() else []
    out, done = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == key:
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out) + "\n", "utf-8")
