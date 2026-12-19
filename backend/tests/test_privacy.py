"""docs/PRIVACY.md says what is stored, for how long, and what is sent. This notices when the
program does something else. Whoever adds a table or changes a number has to change the text too."""

import re
from datetime import timedelta
from pathlib import Path

from answer import pipeline, whole
from app import allowance, auth, invitations, models, throttle
from app.budget import MONTHLY_LIMIT_CNY
from app.daily import FEWEST
from app.db import Base
from app.providers import SERVICES
from ingest import describe

TEXT = (Path(__file__).resolve().parents[2] / "docs" / "PRIVACY.md").read_text(encoding="utf-8")

# Every table, every column that says something about a person, and the line that tells of it.
TABLES = {
    "users": ("你的账号", "email hashed_password created_at is_active is_superuser is_verified"),
    "user_sessions": ("登录", "token created_at user_id"),
    "known_devices": ("登录过的浏览器", "token_hash user_id last_used_at"),
    "attempts": ("密码输错的次数", "key failures blocked_until updated_at"),
    "question_days": ("你每天问了几次", "user_id day questions"),
    "spaces": ("小组", "name personal_user_id created_at"),
    "memberships": ("小组", "space_id user_id role created_at"),
    "invitations": (
        "邀请链接",
        "space_id created_by token_hash created_at expires_at max_uses uses failures",
    ),
    "documents": (
        "你传的文件",
        "space_id uploaded_by filename kind size_bytes sha256 created_at status failure "
        "finished_at attempts lease_id lease_until",
    ),
    "document_pages": (
        "从文件里读出来的",
        "document_id page_no width height status ocr problems",
    ),
    "chunks": (
        "从文件里读出来的",
        "document_id space_id ordinal kind text description heading regions table",
    ),
    "chunk_embeddings": ("从文件里读出来的", "chunk_id dense sparse"),
    "feedback": (
        "你的反馈",
        "user_id answer_id space_id created_at updated_at useful reason question",
    ),
    "asked_questions": ("每个问题的数字", "day by_admin outcome seconds cost_cny"),
    "api_calls": (
        "每次调用 DeepSeek",
        "created_at purpose model input_tokens output_tokens cost_cny seconds",
    ),
}


def line(name: str) -> str:
    [found] = re.findall(rf"^\| {re.escape(name)} \|.*$", TEXT, re.M)
    return str(found)


def test_everything_that_is_stored_is_told() -> None:
    assert models  # the tables are known once this is imported
    assert set(Base.metadata.tables) == set(TABLES)
    for table, (name, columns) in TABLES.items():
        stored = {column.name for column in Base.metadata.tables[table].columns} - {"id"}
        assert stored == set(columns.split()), table
        assert re.search(rf"^\| {re.escape(name)} \|", TEXT, re.M), name


def test_for_as_long_as_it_says() -> None:
    def days(time: timedelta) -> str:
        return f"{time.days} 天"

    assert f"退出就删，最长 {days(auth.SESSION_LIFETIME)}" in TEXT
    assert days(auth.DEVICE_LIFETIME) in line("登录过的浏览器")
    assert f"{throttle.FORGOTTEN_AFTER // timedelta(hours=1)} 小时" in line("密码输错的次数")
    assert f"{allowance.KEPT_DAYS} 天" in line("你每天问了几次")
    assert days(invitations.KEPT) in line("邀请链接")


def test_what_is_sent_is_what_it_says() -> None:
    assert f"最多 {whole.MOST_NAMES} 个，每个最多 {whole.NAME_LENGTH} 个字" in TEXT
    assert f"最多 {pipeline.PASSAGES} 段" in TEXT
    assert f"最多约 {whole.MOST_UNITS} 个汉字" in TEXT
    assert f"超过一页的 {describe.MIN_PAGE_SHARE:.0%}" in TEXT
    assert f"不到 {FEWEST} 个" in TEXT
    # DeepSeek, and the one that is only used if somebody asks for it.
    assert set(SERVICES) == {"deepseek", "qwen"}
    assert "FIGURE_SERVICE=qwen" in TEXT


def test_the_limits_in_the_readme() -> None:
    for name in ("README.md", "README.zh.md", "CHANGELOG.md"):
        text = (Path(__file__).resolve().parents[2] / name).read_text(encoding="utf-8")
        assert re.search(rf"¥{MONTHLY_LIMIT_CNY} a month|一个月 {MONTHLY_LIMIT_CNY} 元", text), name
