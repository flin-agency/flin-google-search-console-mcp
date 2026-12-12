from __future__ import annotations

from pathlib import Path
from typing import Any
import json
import os
import stat
import tempfile
from threading import RLock

from .config import Settings, load_settings, resolve_token_path


SEARCH_CONSOLE_SCOPES = (
    "https://www.googleapis.com/auth/webmasters.readonly",
)


_TOKEN_LOCK = RLock()

class AuthenticationError(RuntimeError):
    """Raised when credential loading or refresh fails."""


class AuthenticationRequiredError(AuthenticationError):
    """Raised when interactive OAuth is required to continue."""


def _load_token_info(token_path: Path) -> dict[str, Any]:
    try:
        _validate_token_dir(token_path.parent)
        if token_path.is_symlink():
            raise AuthenticationError("Refusing to read a symlinked token file.")
        # O_NONBLOCK also prevents a substituted FIFO from hanging the server.
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(token_path, flags)
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            file_stat = os.fstat(handle.fileno())
            if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1:
                raise AuthenticationError("Token storage must be a regular, unlinked file.")
            if os.name != "nt" and (
                file_stat.st_uid != os.getuid() or file_stat.st_mode & 0o077
            ):
                raise AuthenticationError("Token files must be owned by you with owner-only permissions (0600).")
            content = handle.read(65537)
            if len(content) > 65536:
                raise AuthenticationError("Token file exceeds the size limit.")
            info = json.loads(content)
            if not isinstance(info, dict):
                raise AuthenticationError("Token file must contain a JSON object.")
            return info
    except FileNotFoundError as exc:
        raise AuthenticationRequiredError("No token file found.") from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AuthenticationError("Token file is not valid JSON.") from exc


def _build_credentials_from_info(
    info: dict[str, Any], scopes: tuple[str, ...]
) -> Any:
    try:
        from google.oauth2.credentials import Credentials
    except ImportError as exc:
        raise AuthenticationError(
            "Google auth dependencies are not installed. Install project dependencies first."
        ) from exc

    try:
        return Credentials.from_authorized_user_info(info, scopes=scopes)
    except Exception as exc:
        raise AuthenticationError("Failed to load credentials from token data.") from exc


def _refresh_credentials(credentials: Any) -> None:
    try:
        from google.auth.transport.requests import Request
    except ImportError as exc:
        raise AuthenticationError(
            "Google auth transport dependency is not installed. Install project dependencies first."
        ) from exc

    credentials.refresh(Request())


def _validate_token_dir(token_dir: Path) -> None:
    if token_dir.is_symlink():
        raise AuthenticationError(
            "Refusing to store credentials in a symlinked directory."
        )

    directory_stat = token_dir.lstat()
    if not stat.S_ISDIR(directory_stat.st_mode):
        raise AuthenticationError("Token storage must be a regular directory.")
    if os.name != "nt":
        # Never chmod a caller-provided existing directory. It may be shared
        # with other applications; only newly created storage is private by default.
        if directory_stat.st_uid != os.getuid() or directory_stat.st_mode & 0o022:
            raise AuthenticationError(
                "Token storage must be owned by the current user and must not "
                "be writable by other users. Choose a dedicated private directory."
            )


def _ensure_private_token_dir(token_path: Path) -> None:
    try:
        token_path.parent.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        pass
    _validate_token_dir(token_path.parent)


def _write_credentials_atomically(token_json: str, token_path: Path) -> None:
    if token_path.is_symlink():
        raise AuthenticationError(
            "Refusing to write credentials through a symlinked token path."
        )

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{token_path.name}.",
        dir=token_path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        if os.name != "nt":
            os.fchmod(fd, 0o600)

        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token_json)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(tmp_path, token_path)
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass


def save_credentials(credentials: Any, token_path: Path) -> None:
    _ensure_private_token_dir(token_path)
    _write_credentials_atomically(credentials.to_json(), token_path)


def get_credentials(
    *,
    settings: Settings | None = None,
    account: str | None = None,
) -> Any:
    resolved_settings = settings or load_settings()
    token_path = resolve_token_path(settings=resolved_settings, account=account)

    with _TOKEN_LOCK:
        info = _load_token_info(token_path)

        credentials = _build_credentials_from_info(info, SEARCH_CONSOLE_SCOPES)

        if getattr(credentials, "valid", False):
            return credentials

        if getattr(credentials, "expired", False) and getattr(
            credentials, "refresh_token", None
        ):
            try:
                _refresh_credentials(credentials)
            except Exception as exc:
                raise AuthenticationRequiredError(
                    "Stored credentials could not be refreshed. Use start_google_login."
                ) from exc

            save_credentials(credentials, token_path)
            return credentials

        raise AuthenticationRequiredError(
            "Search Console requires Google sign-in. Use start_google_login."
        )


def describe_auth_state(
    *,
    settings: Settings | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    resolved_settings = settings or load_settings()
    token_path = resolve_token_path(settings=resolved_settings, account=account)

    try:
        info = _load_token_info(token_path)
        credentials = _build_credentials_from_info(info, SEARCH_CONSOLE_SCOPES)
    except AuthenticationRequiredError:
        return {"status": "oauth_required", "has_token_file": False}
    except AuthenticationError as exc:
        return {
            "status": "invalid_token_file",
            "has_token_file": True,
            "error": str(exc),
        }

    if getattr(credentials, "valid", False):
        status = "ready"
    elif getattr(credentials, "expired", False) and getattr(
        credentials, "refresh_token", None
    ):
        status = "refreshable"
    else:
        status = "oauth_required"

    return {
        "status": status,
        "has_token_file": True,
    }
