"""Local OAuth for using the player's ChatGPT plan."""

import base64
import json
import os
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from time import monotonic, sleep, time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

import jwt
from pydantic import BaseModel, Field, ValidationError

from app.i18n import AppError


if os.name == "nt":
    from msvcrt import LK_LOCK, locking

    def lock_grant_file(descriptor: int) -> None:
        locking(descriptor, LK_LOCK, 1)
else:
    from fcntl import LOCK_EX, flock

    def lock_grant_file(descriptor: int) -> None:
        flock(descriptor, LOCK_EX)


ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
DISCOVERY = ISSUER + "/.well-known/openid-configuration"
JWKS = ISSUER + "/.well-known/jwks.json"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
REVOCATION = ISSUER + "/api/accounts/oauth/revoke"
CALLBACK_PATH = "/auth/callback"
REGISTER = "dynamic_agent_client"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
SIGN_IN_TIMEOUT = 300
NETWORK_TIMEOUT = 8
STORAGE_OPEN_FLAGS = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
EXPIRED_REFRESH_CODES = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
}


class TokenGrant(BaseModel):
    access_token: str = Field(min_length=1, repr=False)
    refresh_token: str = Field(min_length=1, repr=False)
    id_token: str | None = Field(default=None, repr=False)
    expires_at: float
    scopes: list[str]


class Registration(BaseModel):
    client_id: str
    subject: str | None = None
    account: str | None = None
    grant: TokenGrant | None = None
    consent_needed: bool = False


class LocalState(BaseModel):
    host_id: str = Field(default_factory=lambda: uuid4().urn)
    registration: Registration | None = None


@dataclass(frozen=True)
class Attempt:
    state: str
    nonce: str
    verifier: str
    redirect_uri: str
    registration_id: str | None


class OAuthError(AppError):
    status_code = 502

    def __init__(self, key: str = "auth_failed", *, status_code: int | None = None):
        super().__init__(f"error.chatgpt.{key}", status_code=status_code)


class RemoteOAuthError(OAuthError):
    def __init__(self, code: str | None, status: int):
        self.code = code
        self.retryable = status >= 500
        super().__init__()


class NoOAuthRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPEN_OAUTH = build_opener(NoOAuthRedirect())


def open_oauth(url: str, fields: dict[str, str] | None = None):
    headers = {"Accept": "application/json"}
    if fields is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    request = Request(url, data=None if fields is None else urlencode(fields).encode(), headers=headers)
    try:
        return OPEN_OAUTH.open(request, timeout=NETWORK_TIMEOUT)
    except HTTPError as error:
        code = None
        with error:
            try:
                payload = json.loads(error.read(65536))
                detail = payload.get("error") if isinstance(payload, dict) else None
                if isinstance(detail, dict):
                    detail = detail.get("code")
                if isinstance(detail, str):
                    code = detail
            except (HTTPException, OSError, ValueError):
                pass
        raise RemoteOAuthError(code, error.code) from None
    except (HTTPException, URLError, OSError) as error:
        raise OAuthError("auth_unreachable") from error


def oauth_json(url: str, fields: dict[str, str] | None = None) -> dict:
    with open_oauth(url, fields) as response:
        try:
            payload = json.load(response)
        except (HTTPException, OSError) as error:
            raise OAuthError("auth_unreachable") from error
        except ValueError as error:
            raise OAuthError() from error
    if not isinstance(payload, dict):
        raise OAuthError()
    return payload


def verify_identity(id_token: object, client_id: str, nonce: str) -> dict:
    if not isinstance(id_token, str) or not id_token:
        raise OAuthError()
    try:
        keys = jwt.PyJWKClient(JWKS, timeout=NETWORK_TIMEOUT)
        key = keys.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token, key.key, algorithms=["RS256"], issuer=ISSUER, audience=client_id,
            options={"require": ["iss", "aud", "exp", "sub", "nonce"]},
        )
    except jwt.exceptions.PyJWKClientConnectionError as error:
        raise OAuthError("auth_unreachable") from error
    except (jwt.PyJWTError, HTTPException, TypeError, ValueError) as error:
        raise OAuthError() from error
    if claims["nonce"] != nonce or not claims["sub"]:
        raise OAuthError()
    multiple_audiences = isinstance(claims["aud"], list) and len(claims["aud"]) > 1
    if (multiple_audiences or "azp" in claims) and claims.get("azp") != client_id:
        raise OAuthError()
    return claims


def read_grant(payload: dict, previous: TokenGrant | None = None) -> TokenGrant:
    scope = payload.get("scope")
    scopes = scope.split() if isinstance(scope, str) else []
    if scope is None and previous is not None:
        scopes = previous.scopes
    if PLAN_SCOPE not in scopes or "resource.invoke" not in scopes:
        raise OAuthError("auth_scope", status_code=403)
    lifetime = payload.get("expires_in")
    token_type = payload.get("token_type")
    if type(lifetime) is not int or lifetime <= 0 or not isinstance(token_type, str) or token_type.lower() != "bearer":
        raise OAuthError()
    try:
        return TokenGrant(
            access_token=payload.get("access_token"),
            refresh_token=payload.get("refresh_token"),
            id_token=previous.id_token if previous else payload.get("id_token"),
            expires_at=time() + lifetime,
            scopes=scopes,
        )
    except ValidationError:
        raise OAuthError() from None


def revoke_grant(client_id: str, grant: TokenGrant) -> None:
    for attempt in range(2):
        try:
            if oauth_json(DISCOVERY).get("revocation_endpoint") != REVOCATION:
                raise OAuthError()
            with open_oauth(REVOCATION, {
                "token": grant.refresh_token,
                "token_type_hint": "refresh_token",
                "client_id": client_id,
            }) as response:
                if response.status == 200:
                    return
                raise OAuthError()
        except OAuthError as error:
            retryable = error.key == "error.chatgpt.auth_unreachable" or (
                isinstance(error, RemoteOAuthError) and error.retryable
            )
            if attempt or not retryable:
                raise OAuthError("auth_revocation") from error
            sleep(0.5)


class CallbackHandler(BaseHTTPRequestHandler):
    """The loopback callback carries an OAuth code, so suppress request logging."""

    def setup(self) -> None:
        self.request.settimeout(3)
        super().setup()

    def log_message(self, _format: str, *args) -> None:
        pass

    def reply(self, status: int, message: str) -> None:
        body = message.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)


class ChatGPTAuth:
    def __init__(self, project_root: Path):
        self.directory = project_root / ".local" / "chatgpt"
        self.path = self.directory / "auth.json"
        self._lock = Lock()
        self._pending: Attempt | None = None
        self._error: str | None = None

    @contextmanager
    def _storage(self) -> Iterator[LocalState]:
        """Serialize rotating grants across threads and processes using this checkout."""
        try:
            # Windows 3.13+ uses this mode to create a directory with a private ACL.
            self.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            if self.directory.is_symlink() or (os.name == "nt" and self.directory.is_junction()):
                raise OAuthError("auth_storage", status_code=500)
            if os.name != "nt":
                self.directory.chmod(0o700)
            lock_flags = os.O_CREAT | os.O_RDWR | STORAGE_OPEN_FLAGS
            lock_descriptor = os.open(self.directory / "auth.lock", lock_flags, 0o600)
            with os.fdopen(lock_descriptor, "rb+"):
                lock_grant_file(lock_descriptor)
                try:
                    descriptor = os.open(self.path, os.O_RDONLY | STORAGE_OPEN_FLAGS)
                except FileNotFoundError:
                    state = LocalState()
                    self._save(state)
                else:
                    with os.fdopen(descriptor, "rb") as file:
                        if os.name != "nt":
                            os.fchmod(file.fileno(), 0o600)
                        state = LocalState.model_validate_json(file.read())
                yield state
        except (OSError, ValidationError):
            raise OAuthError("auth_storage", status_code=500) from None

    def _save(self, state: LocalState) -> None:
        file = NamedTemporaryFile(dir=self.directory, delete=False)  # noqa: SIM115
        path = Path(file.name)
        try:
            with file:
                file.write(state.model_dump_json().encode())
                file.flush()
                os.fsync(file.fileno())
            path.replace(self.path)
        finally:
            path.unlink(missing_ok=True)

    def status(self) -> dict:
        with self._lock, self._storage() as state:
            registration = state.registration
            connected = registration is not None and registration.grant is not None
            return {
                "connected": connected,
                "pending": self._pending is not None,
                "account": registration.account if connected else None,
                "error": self._error,
            }

    def connect(self) -> str:
        with self._lock, self._storage() as state:
            attempt: Attempt

            class Handler(CallbackHandler):
                def do_GET(handler) -> None:
                    try:
                        parsed = urlsplit(handler.path)
                        if parsed.path != CALLBACK_PATH or parsed.netloc:
                            handler.reply(404, "Not found.")
                            return
                        query = parse_qs(parsed.query, max_num_fields=16, keep_blank_values=True)
                    except ValueError:
                        handler.reply(400, "Invalid authorization response.")
                        return
                    if not self._complete(attempt, query):
                        handler.reply(400, "Invalid or expired authorization response.")
                        return
                    handler.reply(200, "Torna a RPG LLM per l'esito. / Return to RPG LLM for the result.")

            try:
                server = HTTPServer(("127.0.0.1", 0), Handler)
            except OSError as error:
                raise OAuthError() from error
            registration = state.registration
            attempt = Attempt(
                state=secrets.token_urlsafe(32),
                nonce=secrets.token_urlsafe(32),
                verifier=secrets.token_urlsafe(48),
                redirect_uri=f"http://127.0.0.1:{server.server_port}{CALLBACK_PATH}",
                registration_id=registration.client_id if registration else None,
            )
            challenge = base64.urlsafe_b64encode(sha256(attempt.verifier.encode()).digest()).decode().rstrip("=")
            params = {
                "client_id": attempt.registration_id or REGISTER,
                "ext_agent_host_id": state.host_id,
                "response_type": "code",
                "redirect_uri": attempt.redirect_uri,
                "scope": SCOPES,
                "resource": RESOURCE,
                "state": attempt.state,
                "nonce": attempt.nonce,
                "code_challenge_method": "S256",
                "code_challenge": challenge,
            }
            if not registration:
                params["agent_name_hint"] = "RPG LLM"
            elif registration.consent_needed:
                params["prompt"] = "consent"
            self._pending = attempt
            self._error = None
            Thread(target=self._wait_for_callback, args=(server, attempt), daemon=True).start()
            return f"{AUTHORIZE}?{urlencode(params)}"

    def _wait_for_callback(self, server: HTTPServer, attempt: Attempt) -> None:
        deadline = monotonic() + SIGN_IN_TIMEOUT
        with server:
            server.timeout = 0.25
            while self._pending is attempt and monotonic() < deadline:
                server.handle_request()
        with self._lock:
            if self._pending is attempt:
                self._pending = None
                self._error = "error.chatgpt.auth_timeout"

    def _complete(self, attempt: Attempt, query: dict[str, list[str]]) -> bool:
        states = query.get("state", [])
        if len(states) != 1 or not secrets.compare_digest(states[0].encode(), attempt.state.encode()):
            return False
        with self._lock:
            if self._pending is not attempt:
                return False
            try:
                self._exchange(attempt, query)
            except OAuthError as error:
                self._error = error.key
            finally:
                self._pending = None
        return True

    def _exchange(self, attempt: Attempt, query: dict[str, list[str]]) -> None:
        with self._storage() as state:
            registration = state.registration
            if attempt.registration_id != (registration.client_id if registration else None):
                raise OAuthError()
            if "error" in query:
                if query["error"] != ["access_denied"]:
                    raise OAuthError()
                if registration and registration.grant is None:
                    registration.consent_needed = True
                    self._save(state)
                raise OAuthError("auth_declined")
            codes = query.get("code", [])
            clients = query.get("client_id", [])
            if len(codes) != 1 or not codes[0] or len(clients) > 1:
                raise OAuthError()
            client_id = clients[0] if clients else attempt.registration_id
            if not client_id or client_id == REGISTER or (attempt.registration_id and client_id != attempt.registration_id):
                raise OAuthError()
            # Retain the issued ID even if the one-time code has expired.
            if registration is None:
                registration = state.registration = Registration(client_id=client_id)
                self._save(state)
            payload = oauth_json(TOKEN, {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": codes[0],
                "code_verifier": attempt.verifier,
                "redirect_uri": attempt.redirect_uri,
                "resource": RESOURCE,
            })
            claims = verify_identity(payload.get("id_token"), client_id, attempt.nonce)
            if registration.subject and registration.subject != claims["sub"]:
                raise OAuthError()
            registration.subject = claims["sub"]
            account = claims.get("email") or claims.get("name")
            registration.account = account if isinstance(account, str) else None
            try:
                registration.grant = read_grant(payload)
            except OAuthError as error:
                if error.key == "error.chatgpt.auth_scope" and registration.grant is None:
                    registration.consent_needed = True
                    self._save(state)
                raise
            registration.consent_needed = False
            self._save(state)

    def access_token(self) -> str:
        with self._lock, self._storage() as state:
            registration = state.registration
            if registration is None or registration.grant is None:
                raise OAuthError("auth_required", status_code=401)
            grant = registration.grant
            if grant.expires_at > time() + 30:
                return grant.access_token
            try:
                payload = oauth_json(TOKEN, {
                    "grant_type": "refresh_token",
                    "client_id": registration.client_id,
                    "refresh_token": grant.refresh_token,
                    "resource": RESOURCE,
                })
            except RemoteOAuthError as error:
                if error.code not in EXPIRED_REFRESH_CODES:
                    raise
                registration.grant = None
                self._save(state)
                raise OAuthError("auth_required", status_code=401) from error
            try:
                registration.grant = read_grant(payload, previous=grant)
            except OAuthError as error:
                if error.key == "error.chatgpt.auth_scope":
                    registration.grant = None
                    registration.consent_needed = True
                    self._save(state)
                raise
            self._save(state)
            return registration.grant.access_token

    def invalidate(self, access_token: str) -> None:
        with self._lock, self._storage() as state:
            registration = state.registration
            if registration and registration.grant and registration.grant.access_token == access_token:
                registration.grant = None
                self._save(state)

    def disconnect(self) -> None:
        with self._lock, self._storage() as state:
            self._pending = None
            self._error = None
            registration = state.registration
            if registration is None or registration.grant is None:
                return
            try:
                revoke_grant(registration.client_id, registration.grant)
            except OAuthError as error:
                self._error = error.key
            finally:
                registration.grant = None
                self._save(state)
