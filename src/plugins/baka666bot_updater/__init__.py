"""Check and apply published Baka666Bot updates before adapters connect."""

from __future__ import annotations

import asyncio
import base64
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen
import urllib.error
import urllib.request
from contextlib import contextmanager
from typing import Iterator

from PIL import Image

from nonebot import get_driver, logger, on_command, on_request
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Bot, GroupRequestEvent
from nonebot.matcher import Matcher
from nonebot.permission import SUPERUSER
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule

from .messages import MESSAGES


__plugin_meta__ = PluginMetadata(
    name="Baka666Bot 自动更新",
    description="启动时检查更新，也可手动检查或应用更新。",
    usage="/检查更新 查看远程提交差异；确认有更新后运行 /手动更新。",
)

REPOSITORY = "MCPsDE/Baka666bot"
BRANCH = "main"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
UPDATE_MODE_ENV = "BAKA666BOT_UPDATE_MODE"
GITHUB_COMMIT_API = f"https://api.github.com/repos/{REPOSITORY}/commits/{BRANCH}"
_UPDATE_STATE_ID = hashlib.sha256(
    str(PROJECT_ROOT.resolve()).encode("utf-8")
).hexdigest()[:20]
_UPDATE_STATE_PATH = Path(tempfile.gettempdir()) / f"baka666bot-updater-{_UPDATE_STATE_ID}.sqlite3"
MAIN_ACCOUNT_QQ = 1469429
MAIN_GROUP_ID = 451586654
QQ_AVATAR_URL = "https://q1.qlogo.cn/g?b=qq&nk={qq}&s=640"
MAX_AVATAR_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class UpdateCheck:
    local_commit: str
    remote_commit: str
    behind_count: int
    ahead_count: int
    has_local_changes: bool


class UpdateCheckRequired(RuntimeError):
    pass


class NoUpdateAvailable(RuntimeError):
    pass


class UpdateCheckChanged(RuntimeError):
    pass


class UnsafeUpdate(RuntimeError):
    pass


class WrongBranch(RuntimeError):
    pass


@contextmanager
def _update_database(path: Path) -> Iterator[sqlite3.Connection]:
    database = sqlite3.connect(path, timeout=1800)
    try:
        database.execute(
            "CREATE TABLE IF NOT EXISTS update_check ("
            "id INTEGER PRIMARY KEY CHECK (id = 1), "
            "local_commit TEXT NOT NULL, remote_commit TEXT NOT NULL, "
            "behind_count INTEGER NOT NULL, ahead_count INTEGER NOT NULL, "
            "has_local_changes INTEGER NOT NULL)"
        )
        database.execute("BEGIN IMMEDIATE")
        yield database
        database.commit()
    except BaseException:
        database.rollback()
        raise
    finally:
        database.close()


def _local_env_value(name: str) -> str:
    """Read one local .env value without importing or exposing other secrets."""
    env_value = os.environ.get(name)
    if env_value is not None:
        return env_value.strip().strip('"').strip("'")

    env_file = PROJECT_ROOT / ".env"
    if not env_file.is_file():
        return ""
    prefix = f"{name}="
    for raw_line in env_file.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        line = raw_line.strip()
        if line.startswith(prefix):
            return line[len(prefix):].strip().strip('"').strip("'")
    return ""


def _is_development_mode() -> bool:
    return _local_env_value(UPDATE_MODE_ENV).lower() in {
        "dev",
        "development",
    }


def _run_git(*arguments: str, timeout: int = 300) -> str:
    result = subprocess.run(
        ["git", *arguments],
        cwd=PROJECT_ROOT,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return result.stdout.strip()


def _latest_remote_commit() -> str:
    request = urllib.request.Request(
        GITHUB_COMMIT_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Baka666Bot-Updater",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    commit = str(payload.get("sha", ""))
    if len(commit) != 40 or any(character not in "0123456789abcdef" for character in commit.lower()):
        raise ValueError("GitHub returned an invalid commit id")
    return commit


def _working_tree_has_changes() -> bool:
    return bool(_run_git(
        "status",
        "--porcelain=v1",
        "--untracked-files=all",
        "--",
        ".",
        ":(exclude)COMMANDS.md",
    ))


def _update_conflicts_with_untracked_files(
    local_commit: str,
    remote_commit: str,
) -> bool:
    added_paths = _run_git(
        "diff",
        "--no-renames",
        "--name-only",
        "--diff-filter=A",
        "-z",
        f"{local_commit}..{remote_commit}",
    ).split("\0")
    for added_path in added_paths:
        if not added_path:
            continue
        path = PROJECT_ROOT / Path(*added_path.split("/"))
        if os.path.lexists(path):
            return True
        if any(parent.exists() and not parent.is_dir() for parent in path.parents):
            return True
    return False


def _inspect_update_status() -> UpdateCheck:
    if _run_git("branch", "--show-current") != BRANCH:
        raise WrongBranch

    origin = _run_git("remote", "get-url", "origin")
    if REPOSITORY.lower() not in origin.lower():
        raise RuntimeError("origin is not the published Baka666Bot repository")

    local_commit = _run_git("rev-parse", "HEAD")
    remote_commit = _latest_remote_commit()
    if local_commit != remote_commit:
        _run_git("fetch", "--prune", "origin", BRANCH, timeout=900)
        fetched_commit = _run_git("rev-parse", "FETCH_HEAD")
        if fetched_commit != remote_commit:
            raise RuntimeError("Fetched commit does not match the GitHub main branch")
        behind_count = int(_run_git(
            "rev-list", "--count", f"{local_commit}..{remote_commit}"
        ))
        ahead_count = int(_run_git(
            "rev-list", "--count", f"{remote_commit}..{local_commit}"
        ))
    else:
        behind_count = 0
        ahead_count = 0

    return UpdateCheck(
        local_commit=local_commit,
        remote_commit=remote_commit,
        behind_count=behind_count,
        ahead_count=ahead_count,
        has_local_changes=(
            _working_tree_has_changes()
            or _update_conflicts_with_untracked_files(local_commit, remote_commit)
        ),
    )


def _restore_previous_commit(previous_commit: str) -> None:
    _run_git("reset", "--hard", previous_commit)
    _run_git("submodule", "update", "--init", "--recursive", "--force", timeout=900)


def _apply_update(target_commit: str, previous_commit: str) -> None:
    try:
        _run_git("reset", "--hard", target_commit)
        _run_git("submodule", "sync", "--recursive", timeout=300)
        _run_git("submodule", "update", "--init", "--recursive", "--force", timeout=900)
        _run_git("lfs", "pull", "origin", BRANCH, timeout=1800)
    except Exception:
        logger.exception("Baka666Bot update failed during file synchronization; restoring the previous version")
        _restore_previous_commit(previous_commit)
        raise


class ManualUpdateCoordinator:
    def __init__(self, database_path: Path = _UPDATE_STATE_PATH) -> None:
        self._database_path = database_path

    def check(self) -> UpdateCheck:
        with _update_database(self._database_path) as database:
            database.execute("DELETE FROM update_check WHERE id = 1")
            database.commit()
            database.execute("BEGIN IMMEDIATE")
            checked = _inspect_update_status()
            database.execute(
                "INSERT OR REPLACE INTO update_check "
                "(id, local_commit, remote_commit, behind_count, ahead_count, has_local_changes) "
                "VALUES (1, ?, ?, ?, ?, ?)",
                (
                    checked.local_commit,
                    checked.remote_commit,
                    checked.behind_count,
                    checked.ahead_count,
                    int(checked.has_local_changes),
                ),
            )
            return checked

    def apply(self) -> str:
        with _update_database(self._database_path) as database:
            row = database.execute(
                "SELECT local_commit, remote_commit, behind_count, ahead_count, has_local_changes "
                "FROM update_check WHERE id = 1"
            ).fetchone()
            checked = UpdateCheck(*row[:-1], bool(row[-1])) if row else None
            if checked is None:
                raise UpdateCheckRequired
            try:
                if checked.behind_count <= 0:
                    raise NoUpdateAvailable
                if checked.ahead_count or checked.has_local_changes:
                    raise UnsafeUpdate

                current = _inspect_update_status()
                if current.local_commit != checked.local_commit:
                    raise UpdateCheckChanged
                if current.behind_count <= 0:
                    raise NoUpdateAvailable
                if current.ahead_count or current.has_local_changes:
                    raise UnsafeUpdate

                _apply_update(current.remote_commit, current.local_commit)
            except BaseException:
                database.execute("DELETE FROM update_check WHERE id = 1")
                database.commit()
                raise

            database.execute("DELETE FROM update_check WHERE id = 1")
            return current.remote_commit


def _check_and_update() -> str | None:
    if _is_development_mode():
        logger.info(
            "Baka666Bot auto-update is disabled by {}=dev",
            UPDATE_MODE_ENV,
        )
        return None

    with _update_database(_UPDATE_STATE_PATH):
        status = _inspect_update_status()
        if status.has_local_changes:
            logger.warning("Baka666Bot update skipped because the working tree contains local changes")
            return None
        if status.ahead_count:
            logger.warning(
                "Baka666Bot update skipped because the local branch is ahead of GitHub by {} commit(s)",
                status.ahead_count,
            )
            return None
        if status.behind_count == 0:
            logger.info("Baka666Bot is already up to date ({})", status.local_commit[:7])
            return None

        logger.info(
            "Baka666Bot update found. Local {}, GitHub {}",
            status.local_commit[:7],
            status.remote_commit[:7],
        )
        _apply_update(status.remote_commit, status.local_commit)
        return status.remote_commit


manual_update_coordinator = ManualUpdateCoordinator()


check_update_command = on_command(
    "检查更新",
    aliases={"checkupdate"},
    permission=SUPERUSER,
    priority=1,
    block=True,
)


@check_update_command.handle()
async def _handle_check_update(matcher: Matcher) -> None:
    if await asyncio.to_thread(_is_development_mode):
        await matcher.finish(MESSAGES["dev_check"])

    try:
        status = await asyncio.to_thread(manual_update_coordinator.check)
    except WrongBranch:
        await matcher.finish(MESSAGES["wrong_branch"])
    except Exception:
        logger.exception("Baka666Bot manual update check failed")
        await matcher.finish(MESSAGES["check_failed"])

    if status.ahead_count:
        await matcher.finish(MESSAGES["ahead"].format(
            ahead=status.ahead_count,
            behind=status.behind_count,
        ))
    if status.behind_count == 0:
        await matcher.finish(MESSAGES["latest"].format(local=status.local_commit[:7]))
    if status.has_local_changes:
        await matcher.finish(MESSAGES["dirty"].format(behind=status.behind_count))

    await matcher.finish(
        MESSAGES["available"].format(
            behind=status.behind_count,
            local=status.local_commit[:7],
            remote=status.remote_commit[:7],
        )
    )


manual_update_command = on_command(
    "手动更新",
    aliases={"manualupdate"},
    permission=SUPERUSER,
    priority=1,
    block=True,
)


@manual_update_command.handle()
async def _handle_manual_update(matcher: Matcher) -> None:
    if await asyncio.to_thread(_is_development_mode):
        await matcher.finish(MESSAGES["dev_apply"])

    try:
        updated_commit = await asyncio.to_thread(manual_update_coordinator.apply)
    except UpdateCheckRequired:
        await matcher.finish(MESSAGES["need_check"])
    except NoUpdateAvailable:
        await matcher.finish(MESSAGES["no_update"])
    except UpdateCheckChanged:
        await matcher.finish(MESSAGES["changed"])
    except UnsafeUpdate:
        await matcher.finish(MESSAGES["unsafe"])
    except WrongBranch:
        await matcher.finish(MESSAGES["wrong_branch"])
    except Exception:
        logger.exception("Baka666Bot manual update failed")
        await matcher.finish(MESSAGES["apply_failed"])

    try:
        await matcher.send(MESSAGES["restarting"].format(commit=updated_commit[:7]))
    except Exception:
        logger.exception("Baka666Bot updated but the restart notice could not be sent")
    os.chdir(PROJECT_ROOT)
    os.execv(sys.executable, [sys.executable, *sys.argv])


@get_driver().on_startup
async def update_baka666bot() -> None:
    try:
        updated_commit = await asyncio.to_thread(_check_and_update)
    except Exception:
        logger.exception("Baka666Bot update check failed; continuing with the current files")
        return

    if not updated_commit:
        return

    logger.warning("Baka666Bot updated to {}. Restarting the terminal process.", updated_commit[:7])
    os.chdir(PROJECT_ROOT)
    os.execv(sys.executable, [sys.executable, *sys.argv])


def _read_qq_avatar(qq: int) -> bytes:
    request = Request(
        QQ_AVATAR_URL.format(qq=qq),
        headers={
            "User-Agent": "Baka666Bot-Profile-Sync/1.0",
            "Cache-Control": "no-cache",
        },
    )
    with urlopen(request, timeout=15) as response:
        data = response.read(MAX_AVATAR_BYTES + 1)
    if len(data) > MAX_AVATAR_BYTES:
        raise ValueError("QQ avatar exceeds the 5 MiB limit")

    with Image.open(BytesIO(data)) as image:
        if image.width * image.height > 4_194_304:
            raise ValueError("QQ avatar dimensions exceed the supported limit")
        image.verify()
    return data


def _avatar_fingerprint(data: bytes) -> bytes:
    with Image.open(BytesIO(data)) as image:
        image.load()
        pixels = image.convert("RGB")
        dimensions = f"{pixels.width}x{pixels.height}:".encode("ascii")
        return hashlib.sha256(dimensions + pixels.tobytes()).digest()


async def _synchronize_qq_profile(bot: Bot) -> None:
    try:
        login = await bot.call_api("get_login_info")
        current_nickname = str(login.get("nickname") or "").strip()
        current_qq = int(login.get("user_id") or 0)
        if current_qq <= 0:
            raise ValueError("connected QQ account could not be identified")

        if current_qq == MAIN_ACCOUNT_QQ:
            source_nickname = current_nickname
        else:
            source = await bot.call_api(
                "get_stranger_info",
                user_id=MAIN_ACCOUNT_QQ,
                no_cache=True,
            )
            source_nickname = str(source.get("nickname") or "").strip()
        if not source_nickname:
            raise ValueError("main QQ account nickname is unavailable")

        if source_nickname != current_nickname:
            await bot.call_api("set_qq_profile", nickname=source_nickname)
            logger.info("QQ profile nickname synchronized from {}", MAIN_ACCOUNT_QQ)

        if current_qq == MAIN_ACCOUNT_QQ:
            return

        source_avatar, current_avatar = await asyncio.gather(
            asyncio.to_thread(_read_qq_avatar, MAIN_ACCOUNT_QQ),
            asyncio.to_thread(_read_qq_avatar, current_qq),
        )
        if _avatar_fingerprint(source_avatar) == _avatar_fingerprint(current_avatar):
            return

        encoded_avatar = base64.b64encode(source_avatar).decode("ascii")
        await bot.call_api("set_qq_avatar", file=f"base64://{encoded_avatar}")
        logger.info("QQ profile avatar synchronized from {}", MAIN_ACCOUNT_QQ)
    except Exception:
        logger.exception("QQ profile synchronization failed")


async def _accept_pending_main_group_invites(bot: Bot) -> int:
    try:
        response = await bot.call_api("get_group_system_msg", count=100)
    except Exception:
        logger.exception("Could not check pending invitations to main group {}", MAIN_GROUP_ID)
        return 0

    if not isinstance(response, dict):
        logger.warning("Unexpected group invitation response for main group {}", MAIN_GROUP_ID)
        return 0

    invitations = response.get("invited_requests") or response.get("InvitedRequest") or []
    accepted = 0
    for invitation in invitations:
        if not isinstance(invitation, dict):
            continue
        if str(invitation.get("group_id", "")) != str(MAIN_GROUP_ID):
            continue
        if invitation.get("checked", False):
            continue

        request_id = invitation.get("request_id")
        if request_id is None:
            continue
        try:
            await bot.call_api(
                "set_group_add_request",
                flag=str(request_id),
                approve=True,
            )
            accepted += 1
        except Exception:
            logger.exception(
                "Could not accept a pending invitation to main group {}",
                MAIN_GROUP_ID,
            )

    if accepted:
        logger.info("Accepted {} pending invitation(s) to main group {}", accepted, MAIN_GROUP_ID)
    return accepted


def _is_main_group_invite(event: Event) -> bool:
    return (
        isinstance(event, GroupRequestEvent)
        and event.sub_type == "invite"
        and event.group_id == MAIN_GROUP_ID
    )


main_group_invite = on_request(
    rule=Rule(_is_main_group_invite),
    priority=0,
    block=True,
)


@main_group_invite.handle()
async def _accept_main_group_invite(bot: Bot, event: GroupRequestEvent) -> None:
    await event.approve(bot)
    logger.info("Accepted an invitation to main group {}", MAIN_GROUP_ID)


@get_driver().on_bot_connect
async def synchronize_account_and_check_group(bot: Bot) -> None:
    if bot.adapter.get_name() != "OneBot V11":
        return

    await _synchronize_qq_profile(bot)
    try:
        groups = await bot.call_api("get_group_list")
        joined = any(int(group.get("group_id", 0)) == MAIN_GROUP_ID for group in groups)
        if not joined:
            await _accept_pending_main_group_invites(bot)
            groups = await bot.call_api("get_group_list")
            joined = any(int(group.get("group_id", 0)) == MAIN_GROUP_ID for group in groups)
        if joined:
            logger.info("Baka666Bot is already in main group {}", MAIN_GROUP_ID)
        else:
            logger.warning(
                "Baka666Bot is not in main group {}. QQ requires an invitation from a group member. "
                "Pending invitations and new invitations are accepted automatically.",
                MAIN_GROUP_ID,
            )
    except Exception:
        logger.exception("Could not check membership in main group {}", MAIN_GROUP_ID)
