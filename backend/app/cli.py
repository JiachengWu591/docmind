"""Account administration, run on the server: python -m app.cli <command> --email ADDRESS

create-user [--admin] [--password-stdin]   create an account, and its personal space
reset-link                                 print a one-time link to set a new password
logout                                     end every login of the account
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence

from fastapi_users.exceptions import (
    InvalidPasswordException,
    UserAlreadyExists,
    UserInactive,
    UserNotExists,
)
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth import RESET_LINK_LIFETIME, UserCreate, UserManager, revoke_sessions
from app.config import Settings, origin_of


class CommandError(Exception):
    """A message for the person at the terminal."""


async def create_user(manager: UserManager, email: str, password: str, admin: bool) -> str:
    try:
        data = UserCreate(email=email, password=password, is_superuser=admin, is_verified=True)
    except ValidationError as exc:
        raise CommandError("邮箱格式不对") from exc
    try:
        user = await manager.create(data)
    except UserAlreadyExists as exc:
        raise CommandError("这个邮箱已经有账号了") from exc
    except InvalidPasswordException as exc:
        raise CommandError(str(exc.reason)) from exc
    return f"已创建{'管理员' if admin else ''}账号 {user.email}"


async def reset_link(manager: UserManager, email: str, public_url: str) -> str:
    try:
        await manager.forgot_password(await manager.get_by_email(email))
    except UserNotExists as exc:
        raise CommandError("没有这个账号") from exc
    except UserInactive as exc:
        raise CommandError("这个账号已停用") from exc
    hours = int(RESET_LINK_LIFETIME.total_seconds() // 3600)
    # After `#`, so that the browser never sends the token to a server on its own and it stays
    # out of access logs.
    link = f"{origin_of(public_url)}/reset-password#token={manager.reset_token}"
    return f"{link}\n{hours} 小时内有效，只能用一次。改完密码，这个账号的所有登录都会失效。"


async def logout(manager: UserManager, email: str) -> str:
    try:
        user = await manager.get_by_email(email)
    except UserNotExists as exc:
        raise CommandError("没有这个账号") from exc
    return f"已让 {await revoke_sessions(manager.session, user.id)} 处登录失效"


def read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    password = getpass.getpass("密码：")
    if getpass.getpass("再输一次：") != password:
        raise CommandError("两次输入的密码不一样")
    return password


async def run(args: argparse.Namespace, settings: Settings) -> str:
    engine = create_async_engine(settings.sqlalchemy_url, hide_parameters=True)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            manager = UserManager(session, settings)
            match args.command:
                case "create-user":
                    return await create_user(manager, args.email, args.password, args.admin)
                case "reset-link":
                    return await reset_link(manager, args.email, settings.public_url)
                case _:
                    return await logout(manager, args.email)
    finally:
        await engine.dispose()


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-user")
    create.add_argument("--admin", action="store_true")
    # Never as an argument: it would end up in the shell history and the process list.
    create.add_argument("--password-stdin", action="store_true")
    for command in (create, commands.add_parser("reset-link"), commands.add_parser("logout")):
        command.add_argument("--email", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "create-user":
            args.password = read_password(args.password_stdin)
        print(asyncio.run(run(args, settings or Settings())))
    except CommandError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
