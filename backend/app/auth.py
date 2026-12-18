"""Login with fastapi-users: e-mail and password, a cookie, sessions in the database (D-008).

The library does the cryptography and the session handling. Ours are only the choices around
it: which of its routes exist, how long things last, and logging out after a password reset.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi_users import BaseUserManager, FastAPIUsers, UUIDIDMixin
from fastapi_users.authentication import AuthenticationBackend, CookieTransport
from fastapi_users.authentication.strategy.db import DatabaseStrategy
from fastapi_users.exceptions import (
    InvalidPasswordException,
    InvalidResetPasswordToken,
    UserInactive,
    UserNotExists,
)
from fastapi_users.schemas import BaseUserCreate
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyAccessTokenDatabase
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db import SessionDep
from app.models import Membership, Role, Space, User, UserSession

COOKIE_NAME = "docmind_session"
SESSION_LIFETIME = timedelta(days=14)
RESET_LINK_LIFETIME = timedelta(hours=24)
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128
PERSONAL_SPACE_NAME = "个人空间"


class UserDatabase(SQLAlchemyUserDatabase[User, uuid.UUID]):
    async def create(self, create_dict: dict[str, Any]) -> User:
        """Create the account and its personal space in one transaction (D-009)."""
        user = User(id=uuid.uuid4(), **create_dict)
        self.session.add(user)
        await self.session.flush()
        self.session.add(
            Space(
                name=PERSONAL_SPACE_NAME,
                personal_user_id=user.id,
                memberships=[Membership(user_id=user.id, role=Role.OWNER)],
            )
        )
        await self.session.commit()
        await self.session.refresh(user)
        return user


async def revoke_sessions(session: AsyncSession, user_id: uuid.UUID) -> int:
    """Log an account out everywhere. Returns how many sessions there were."""
    ended = await session.scalars(
        delete(UserSession).filter_by(user_id=user_id).returning(UserSession)
    )
    count = len(ended.all())
    await session.commit()
    return count


class UserManager(UUIDIDMixin, BaseUserManager[User, uuid.UUID]):
    reset_password_token_lifetime_seconds = int(RESET_LINK_LIFETIME.total_seconds())

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        super().__init__(UserDatabase(session, User))
        self.session = session
        self.reset_password_token_secret = settings.auth_secret
        # The last link made by forgot_password, for the command line to print.
        self.reset_token: str | None = None

    async def validate_password(self, password: str, user: BaseUserCreate | User) -> None:
        if not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH:
            raise InvalidPasswordException(
                f"密码要 {PASSWORD_MIN_LENGTH} 到 {PASSWORD_MAX_LENGTH} 个字符"
            )
        if password.casefold() == user.email.casefold():
            raise InvalidPasswordException("密码不能和邮箱一样")

    async def on_after_login(
        self, user: User, request: Request | None = None, response: Response | None = None
    ) -> None:
        # The library refuses expired sessions but never deletes them.
        oldest = datetime.now(UTC) - SESSION_LIFETIME
        await self.session.execute(
            delete(UserSession).where(UserSession.created_at < oldest)  # type: ignore[arg-type]
        )
        await self.session.commit()

    async def on_after_forgot_password(
        self, user: User, token: str, request: Request | None = None
    ) -> None:
        self.reset_token = token

    async def on_after_reset_password(self, user: User, request: Request | None = None) -> None:
        # Whoever knew the old password must not stay logged in.
        await revoke_sessions(self.session, user.id)


async def get_user_manager(request: Request, session: SessionDep) -> UserManager:
    return UserManager(session, request.app.state.settings)


def get_strategy(session: SessionDep) -> DatabaseStrategy[User, uuid.UUID, UserSession]:
    return DatabaseStrategy(
        SQLAlchemyAccessTokenDatabase(session, UserSession),
        lifetime_seconds=int(SESSION_LIFETIME.total_seconds()),
    )


_backend = AuthenticationBackend(
    name="session",
    transport=CookieTransport(
        cookie_name=COOKIE_NAME,
        cookie_max_age=int(SESSION_LIFETIME.total_seconds()),
        # Always on: browsers also keep Secure cookies from http://localhost, so development
        # works and there is no setting to forget on the server.
        cookie_secure=True,
        cookie_httponly=True,
        cookie_samesite="lax",
    ),
    get_strategy=get_strategy,
)
_fastapi_users = FastAPIUsers[User, uuid.UUID](get_user_manager, [_backend])

CurrentUser = Annotated[User, Depends(_fastapi_users.current_user(active=True))]

# Only login and logout come from the library. Its register, forgot-password and user
# administration routes are left out on purpose: accounts are not open to the public, no mail is
# sent, and the administrator works on the command line (app/cli.py).
router = APIRouter()
router.include_router(_fastapi_users.get_auth_router(_backend), prefix="/auth", tags=["auth"])


class ResetPassword(BaseModel):
    token: str = Field(max_length=2048)
    password: str


@router.post("/auth/reset-password", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
async def reset_password(
    body: ResetPassword, user_manager: Annotated[UserManager, Depends(get_user_manager)]
) -> None:
    """Set a new password with a one-time link. The link itself is the proof, so no login."""
    try:
        await user_manager.reset_password(body.token, body.password)
    except (InvalidResetPasswordToken, UserNotExists, UserInactive) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "RESET_PASSWORD_BAD_TOKEN") from exc
    except InvalidPasswordException as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            {"code": "RESET_PASSWORD_INVALID_PASSWORD", "reason": exc.reason},
        ) from exc


class Me(BaseModel):
    id: uuid.UUID
    email: str
    is_admin: bool
    # So that the web page can say so before it sends a file that is too large.
    max_upload_mb: int


@router.get("/me", tags=["auth"])
async def me(user: CurrentUser, request: Request) -> Me:
    settings: Settings = request.app.state.settings
    return Me(
        id=user.id,
        email=user.email,
        is_admin=user.is_superuser,
        max_upload_mb=settings.max_upload_mb,
    )


class UserCreate(BaseUserCreate):
    """Used by the command line only; there is no public registration."""
