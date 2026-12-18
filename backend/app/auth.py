"""Login with fastapi-users: e-mail and password, a cookie, sessions in the database (D-008).

The library does the cryptography and the session handling. Ours are only the choices around
it: which of its routes exist, how long things last, and logging out after a password reset.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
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
from sqlalchemy import delete, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.allowance import left
from app.config import Settings
from app.db import SessionDep
from app.models import KnownDevice, Membership, Role, Space, User, UserSession
from app.throttle import count_attempt, digest, forget_attempts

COOKIE_NAME = "docmind_session"
SESSION_LIFETIME = timedelta(days=14)
# Says that this browser has logged in before. It opens nothing: without the password it is
# worth no more than a few guesses of its own (app/throttle.py).
DEVICE_COOKIE = "docmind_device"
DEVICE_LIFETIME = timedelta(days=180)
RESET_LINK_LIFETIME = timedelta(hours=24)
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 128
PERSONAL_SPACE_NAME = "个人空间"


class UserDatabase(SQLAlchemyUserDatabase[User, uuid.UUID]):
    # A group that the new account is in from the start.
    group: uuid.UUID | None = None

    async def create(self, create_dict: dict[str, Any]) -> User:
        """Create the account and its personal space in one transaction (D-009)."""
        user = User(id=uuid.uuid4(), **create_dict)
        self.session.add(user)
        await self.session.flush()
        if self.group is not None:
            member = Membership(space_id=self.group, user_id=user.id, role=Role.MEMBER)
            self.session.add(member)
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
    """Log an account out everywhere, and forget its browsers. How many sessions there were."""
    await session.execute(delete(KnownDevice).filter_by(user_id=user_id))
    ended = await session.scalars(
        delete(UserSession).filter_by(user_id=user_id).returning(UserSession)
    )
    count = len(ended.all())
    await session.commit()
    return count


class UserManager(UUIDIDMixin, BaseUserManager[User, uuid.UUID]):
    reset_password_token_lifetime_seconds = int(RESET_LINK_LIFETIME.total_seconds())

    def __init__(
        self, session: AsyncSession, settings: Settings, request: Request | None = None
    ) -> None:
        self.accounts = UserDatabase(session, User)
        super().__init__(self.accounts)
        self.session = session
        self.request = request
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

    async def create_in_group(self, new: "UserCreate", space_id: uuid.UUID) -> User:
        """An account like any other, in this group as well. Whatever `new` says about being an
        administrator is ignored."""
        self.accounts.group = space_id
        return await self.create(new, safe=True)

    async def authenticate(self, credentials: OAuth2PasswordRequestForm) -> User | None:
        """Check a password, but not too many in a row (app/throttle.py)."""
        # In the small letters of the database, which finds the account: there are letters that
        # Python makes small in another way, and each would be a new set of guesses.
        email = await self.session.scalar(select(func.lower(credentials.username))) or ""
        device = await self._known_device(email)
        kind, what = ("device", f"{device}:{email}") if device else ("login", email)
        await count_attempt(self.session, kind, what)
        user = await super().authenticate(credentials)
        if user is not None and user.is_active:
            await forget_attempts(self.session, kind, what)
            await self.session.commit()
        return user

    def _device(self) -> str | None:
        """The hash of what this browser shows."""
        token = self.request.cookies.get(DEVICE_COOKIE) if self.request else None
        return digest(token) if token else None

    async def _known_device(self, email: str) -> str | None:
        if (device := self._device()) is None:
            return None
        known = exists().where(
            KnownDevice.token_hash == device,
            KnownDevice.user_id == User.__table__.c.id,
            func.lower(User.email) == email,
        )
        return device if await self.session.scalar(select(known)) else None

    async def remember_device(self, user: User, response: Response) -> None:
        """From now on this browser has attempts of its own for this account. Commits."""
        device = self._device()
        ours = select(KnownDevice.token_hash).filter_by(token_hash=device).limit(1)
        if device is None or await self.session.scalar(ours) is None:
            # Never a number that the browser brought along and nobody here gave out.
            token = secrets.token_urlsafe(32)
            device = digest(token)
            response.set_cookie(
                DEVICE_COOKIE,
                token,
                max_age=int(DEVICE_LIFETIME.total_seconds()),
                secure=True,
                httponly=True,
                samesite="lax",
            )
        used = insert(KnownDevice).values(token_hash=device, user_id=user.id)
        index = [KnownDevice.token_hash, KnownDevice.user_id]
        await self.session.execute(
            used.on_conflict_do_update(index_elements=index, set_={"last_used_at": func.now()})
        )
        await self.session.commit()
        # On its own, so that two of these never wait for each other.
        old = KnownDevice.last_used_at < func.now() - DEVICE_LIFETIME
        await self.session.execute(delete(KnownDevice).where(old))
        await self.session.commit()

    async def on_after_login(
        self, user: User, request: Request | None = None, response: Response | None = None
    ) -> None:
        # The library refuses expired sessions but never deletes them.
        oldest = datetime.now(UTC) - SESSION_LIFETIME
        await self.session.execute(
            delete(UserSession).where(UserSession.created_at < oldest)  # type: ignore[arg-type]
        )
        await self.session.commit()
        if response is not None:
            await self.remember_device(user, response)

    async def on_after_forgot_password(
        self, user: User, token: str, request: Request | None = None
    ) -> None:
        self.reset_token = token

    async def on_after_reset_password(self, user: User, request: Request | None = None) -> None:
        # Whoever knew the old password must not stay logged in.
        await revoke_sessions(self.session, user.id)


async def get_user_manager(request: Request, session: SessionDep) -> UserManager:
    return UserManager(session, request.app.state.settings, request)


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
# administration routes are left out on purpose: an account needs an invitation
# (app/invitations.py), no mail is sent, and the administrator works on the command line
# (app/cli.py).
router = APIRouter()
router.include_router(_fastapi_users.get_auth_router(_backend), prefix="/auth", tags=["auth"])


class ResetPassword(BaseModel):
    token: str = Field(max_length=2048)
    password: str


@router.post("/auth/reset-password", status_code=status.HTTP_204_NO_CONTENT, tags=["auth"])
async def reset_password(
    body: ResetPassword,
    response: Response,
    user_manager: Annotated[UserManager, Depends(get_user_manager)],
) -> None:
    """Set a new password with a one-time link. The link itself is the proof, so no login."""
    await count_attempt(user_manager.session, "reset", body.token)
    try:
        user = await user_manager.reset_password(body.token, body.password)
    except (InvalidResetPasswordToken, UserNotExists, UserInactive) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "RESET_PASSWORD_BAD_TOKEN") from exc
    except InvalidPasswordException as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            {"code": "RESET_PASSWORD_INVALID_PASSWORD", "reason": exc.reason},
        ) from exc

    # Whoever is locked out by the guesses of somebody else gets in again with such a link.
    await user_manager.remember_device(user, response)


class Me(BaseModel):
    id: uuid.UUID
    email: str
    is_admin: bool
    # So that the web page can say so before it sends a file that is too large.
    max_upload_mb: int
    questions_per_day: int
    questions_left: int


@router.get("/me", tags=["auth"])
async def me(user: CurrentUser, request: Request, session: SessionDep) -> Me:
    settings: Settings = request.app.state.settings
    return Me(
        id=user.id,
        email=user.email,
        is_admin=user.is_superuser,
        max_upload_mb=settings.max_upload_mb,
        questions_per_day=settings.questions_per_day,
        questions_left=await left(session, user.id, settings.questions_per_day),
    )


class UserCreate(BaseUserCreate):
    """For the command line and for invitations; there is no other way to get an account."""
