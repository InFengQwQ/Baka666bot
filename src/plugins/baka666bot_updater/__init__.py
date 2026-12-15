"""Check and apply published Baka666Bot updates before adapters connect."""

from __future__ import annotations

import asyncio
import base64
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.request import Request, urlopen
import urllib.error
import urllib.request

from PIL import Image

from nonebot import get_driver, logger, on_request
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Bot, GroupRequestEvent
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule


__plugin_meta__ = PluginMetadata(
    name="Baka666Bot 自动更新",
    description="启动时按配置的仓库更新 Baka666Bot、同步 QQ 账号资料并检查总群状态。",
    usage="Bot 启动时从 BAKA666BOT_UPDATE_REPO 指定的仓库检查更新并同步主账号资料。",
)

DEFAULT_REPOSITORY = "InFengQwQ/Baka666bot"
DEFAULT_BRANCH = "baka666bot"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
UPDATE_MODE_ENV = "BAKA666BOT_UPDATE_MODE"
UPDATE_REPO_ENV = "BAKA666BOT_UPDATE_REPO"
UPDATE_BRANCH_ENV = "BAKA666BOT_UPDATE_BRANCH"
MAIN_ACCOUNT_QQ = 1469429
MAIN_GROUP_ID = 451586654
QQ_AVATAR_URL = "https://q1.qlogo.cn/g?b=qq&nk={qq}&s=640"
MAX_AVATAR_BYTES = 5 * 1024 * 1024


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


def _config_value(name: str, default: str) -> str:
    return _local_env_value(name) or default


def _normalize_repository(value: str) -> str:
    repository = value.strip().rstrip("/")
    if repository.lower().endswith(".git"):
        repository = repository[:-4]
    for prefix in (
        "https://github.com/",
        "http://github.com/",
        "git@github.com:",
        "github.com/",
    ):
        if repository.lower().startswith(prefix):
            repository = repository[len(prefix):]
            break
    return repository


def _repository() -> str:
    return _normalize_repository(
        _config_value(UPDATE_REPO_ENV, DEFAULT_REPOSITORY)
    ) or DEFAULT_REPOSITORY


def _branch() -> str:
    return _config_value(UPDATE_BRANCH_ENV, DEFAULT_BRANCH)


def _github_commit_api(repository: str, branch: str) -> str:
    return f"https://api.github.com/repos/{repository}/commits/{branch}"


def _is_update_disabled() -> bool:
    return _local_env_value(UPDATE_MODE_ENV).lower() in {
        "dev",
        "development",
        "off",
        "disabled",
        "false",
        "0",
        "no",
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


def _latest_remote_commit(repository: str, branch: str) -> str:
    request = urllib.request.Request(
        _github_commit_api(repository, branch),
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
    return bool(_run_git("status", "--porcelain", "--untracked-files=all"))


def _is_ancestor(ancestor: str, descendant: str) -> bool:
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ancestor, descendant],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git merge-base failed: {result.stderr.strip()}")
    return result.returncode == 0


def _restore_previous_commit(previous_commit: str) -> None:
    _run_git("reset", "--hard", previous_commit)
    _run_git("submodule", "update", "--init", "--recursive", "--force", timeout=900)


def _apply_update(target_commit: str, previous_commit: str, branch: str) -> None:
    try:
        # The working tree is checked before this point, so this only clears
        # files that appeared between the check and the update.
        _run_git("clean", "-fd", timeout=300)
        _run_git("reset", "--hard", target_commit)
        _run_git("submodule", "sync", "--recursive", timeout=300)
        _run_git("submodule", "update", "--init", "--recursive", "--force", timeout=900)
        _run_git("lfs", "pull", "origin", branch, timeout=1800)
    except Exception:
        logger.exception("Baka666Bot update failed during file synchronization; restoring the previous version")
        _restore_previous_commit(previous_commit)
        raise


def _check_and_update() -> str | None:
    if _is_update_disabled():
        logger.info(
            "Baka666Bot auto-update is disabled by {}. Set it to auto to enable it.",
            UPDATE_MODE_ENV,
        )
        return None

    repository = _repository()
    branch = _branch()
    origin = _run_git("remote", "get-url", "origin")
    if repository.lower() not in origin.lower():
        logger.warning(
            "Baka666Bot auto-update skipped because origin {} is not {}",
            origin,
            repository,
        )
        return None

    current_branch = _run_git("rev-parse", "--abbrev-ref", "HEAD")
    if current_branch != branch:
        logger.warning(
            "Baka666Bot auto-update skipped because the current branch {} is not {}.",
            current_branch,
            branch,
        )
        return None

    local_commit = _run_git("rev-parse", "HEAD")
    remote_commit = _latest_remote_commit(repository, branch)
    has_local_changes = _working_tree_has_changes()
    if local_commit == remote_commit:
        if has_local_changes:
            logger.warning(
                "Baka666Bot has local changes; skipping auto-update. Commit or stash them first."
            )
        else:
            logger.info("Baka666Bot is already up to date ({})", local_commit[:7])
        return None

    _run_git("fetch", "--prune", "origin", branch, timeout=900)
    fetched_commit = _run_git("rev-parse", "FETCH_HEAD")
    if fetched_commit != remote_commit:
        raise RuntimeError("Fetched commit does not match the configured GitHub branch")

    if has_local_changes:
        logger.warning(
            "Baka666Bot has local changes; skipping auto-update to avoid overwriting them."
        )
        return None

    if not _is_ancestor(local_commit, remote_commit):
        if _is_ancestor(remote_commit, local_commit):
            logger.warning(
                "Baka666Bot local branch has commits not on {}/{}; push them before auto-update.",
                repository,
                branch,
            )
        else:
            logger.warning(
                "Baka666Bot local branch and {}/{} have diverged; rebase or merge manually.",
                repository,
                branch,
            )
        return None

    logger.info(
        "Baka666Bot update found. Local {}, GitHub {}/{} {}",
        local_commit[:7],
        repository,
        branch,
        remote_commit[:7],
    )
    _apply_update(remote_commit, local_commit, branch)
    return remote_commit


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
