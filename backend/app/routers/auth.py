import hmac
import threading
import time
from collections import deque

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from backend.app.config import settings
from backend.app.services.auth_service import create_access_token, get_current_user

router = APIRouter(prefix="/api/auth", tags=["Authentication"])

_MAX_LOGIN_FAILURES = 5
_LOGIN_WINDOW_SECONDS = 300
_login_failures: dict[str, deque[float]] = {}
_login_lock = threading.Lock()

class LoginRequest(BaseModel):
    username: str
    password: str

class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    username: str

class UserProfile(BaseModel):
    username: str
    is_authenticated: bool


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_rate_limit(key: str) -> None:
    now = time.monotonic()
    with _login_lock:
        if len(_login_failures) > 1024:
            for k in list(_login_failures):
                q = _login_failures[k]
                if not q or now - q[-1] > _LOGIN_WINDOW_SECONDS:
                    del _login_failures[k]
        attempts = _login_failures.setdefault(key, deque())
        while attempts and now - attempts[0] > _LOGIN_WINDOW_SECONDS:
            attempts.popleft()
        if len(attempts) >= _MAX_LOGIN_FAILURES:
            retry_after = max(1, int(_LOGIN_WINDOW_SECONDS - (now - attempts[0])) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )


def _record_login_failure(key: str) -> None:
    with _login_lock:
        _login_failures.setdefault(key, deque()).append(time.monotonic())


def _clear_login_failures(key: str) -> None:
    with _login_lock:
        _login_failures.pop(key, None)


@router.post("/login", response_model=LoginResponse)
def login(payload: LoginRequest, request: Request):
    try:
        key = _client_key(request)
        _check_rate_limit(key)

        expected_user = settings.get_auth_username()
        expected_pass = settings.get_auth_password()

        provided_user = payload.username.strip().strip('"').strip("'")
        provided_pass = payload.password.strip().strip('"').strip("'")

        # Constant-time comparison; username stays case-insensitive.
        user_ok = hmac.compare_digest(
            provided_user.casefold().encode("utf-8"),
            expected_user.casefold().encode("utf-8"),
        )
        pass_ok = hmac.compare_digest(
            provided_pass.encode("utf-8"),
            expected_pass.encode("utf-8"),
        )
        if not (user_ok and pass_ok):
            _record_login_failure(key)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect username or password"
            )

        _clear_login_failures(key)
        token = create_access_token(username=expected_user)
        return LoginResponse(
            access_token=token,
            token_type="bearer",
            username=expected_user
        )
    except HTTPException:
        raise
    except Exception as e:
        print(f"[AUTH_LOGIN_ERROR] {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Authentication service error"
        )

@router.get("/me", response_model=UserProfile)
def get_current_user_profile(user: str = Depends(get_current_user)):
    return UserProfile(username=user, is_authenticated=True)
