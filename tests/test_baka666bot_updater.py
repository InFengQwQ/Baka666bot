from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import nonebot


class Baka666BotUpdaterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            nonebot.get_driver()
        except ValueError:
            nonebot.init()
        from src.plugins import baka666bot_updater

        cls.updater = baka666bot_updater

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

    def make_coordinator(self):
        return self.updater.ManualUpdateCoordinator(
            Path(self.temp_dir.name) / "update-state.sqlite3"
        )

    def make_status(
        self,
        local_commit="a" * 40,
        remote_commit="b" * 40,
        behind_count=3,
        ahead_count=0,
        has_local_changes=False,
    ):
        return self.updater.UpdateCheck(
            local_commit=local_commit,
            remote_commit=remote_commit,
            behind_count=behind_count,
            ahead_count=ahead_count,
            has_local_changes=has_local_changes,
        )

    def test_status_reports_exact_remote_commit_distance(self):
        local_commit = "a" * 40
        remote_commit = "b" * 40

        def run_git(*arguments, **kwargs):
            if arguments == ("branch", "--show-current"):
                return "main"
            if arguments == ("remote", "get-url", "origin"):
                return "https://github.com/MCPsDE/Baka666bot.git"
            if arguments == ("rev-parse", "HEAD"):
                return local_commit
            if arguments == ("rev-parse", "FETCH_HEAD"):
                return remote_commit
            if arguments[:2] == ("rev-list", "--count"):
                if arguments[2] == f"{local_commit}..{remote_commit}":
                    return "3"
                if arguments[2] == f"{remote_commit}..{local_commit}":
                    return "0"
            if arguments[0] == "diff":
                return ""
            if arguments[0] == "fetch":
                return ""
            raise AssertionError(arguments)

        with (
            patch.object(self.updater, "_run_git", side_effect=run_git),
            patch.object(self.updater, "_latest_remote_commit", return_value=remote_commit),
            patch.object(self.updater, "_working_tree_has_changes", return_value=False),
        ):
            status = self.updater._inspect_update_status()

        self.assertEqual(status.behind_count, 3)
        self.assertEqual(status.ahead_count, 0)
        self.assertEqual(status.local_commit, local_commit)
        self.assertEqual(status.remote_commit, remote_commit)

    def test_update_check_requires_the_main_branch(self):
        with patch.object(
            self.updater,
            "_run_git",
            return_value="codex/feature",
        ) as run_git:
            with self.assertRaises(self.updater.WrongBranch):
                self.updater._inspect_update_status()

        run_git.assert_called_once_with("branch", "--show-current")

    def test_manual_update_requires_a_successful_check(self):
        coordinator = self.make_coordinator()

        with self.assertRaises(self.updater.UpdateCheckRequired):
            coordinator.apply()

    def test_check_only_reports_updates_without_applying_them(self):
        coordinator = self.make_coordinator()
        status = self.make_status()

        with (
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            self.assertEqual(coordinator.check(), status)

        apply_update.assert_not_called()

    def test_update_check_holds_the_shared_lock_during_git_inspection(self):
        first_coordinator = self.make_coordinator()
        second_coordinator = self.updater.ManualUpdateCoordinator(
            first_coordinator._database_path
        )
        inspection_started = Event()
        release_inspection = Event()
        second_inspection = Event()
        calls = 0
        status = self.make_status()

        def inspect():
            nonlocal calls
            calls += 1
            if calls == 1:
                inspection_started.set()
                release_inspection.wait(timeout=2)
            else:
                second_inspection.set()
            return status

        with ThreadPoolExecutor(max_workers=2) as executor:
            with patch.object(self.updater, "_inspect_update_status", side_effect=inspect):
                first_check = executor.submit(first_coordinator.check)
                self.assertTrue(inspection_started.wait(timeout=2))
                second_check = executor.submit(second_coordinator.check)
                self.assertFalse(second_inspection.wait(timeout=0.1))
                release_inspection.set()
                self.assertEqual(first_check.result(timeout=2), status)
                self.assertEqual(second_check.result(timeout=2), status)

        self.assertTrue(second_inspection.is_set())

    def test_startup_update_does_not_discard_local_changes(self):
        status = self.make_status(has_local_changes=True)

        with (
            patch.object(self.updater, "_is_development_mode", return_value=False),
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            self.assertIsNone(self.updater._check_and_update())

        apply_update.assert_not_called()

    def test_startup_update_does_not_reset_ahead_or_diverged_local_commits(self):
        status = self.make_status(behind_count=1, ahead_count=2)

        with (
            patch.object(self.updater, "_is_development_mode", return_value=False),
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            self.assertIsNone(self.updater._check_and_update())

        apply_update.assert_not_called()

    def test_startup_update_applies_a_clean_remote_lead(self):
        status = self.make_status()

        with (
            patch.object(self.updater, "_is_development_mode", return_value=False),
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            self.assertEqual(self.updater._check_and_update(), status.remote_commit)

        apply_update.assert_called_once_with(status.remote_commit, status.local_commit)

    def test_working_tree_check_ignores_only_generated_command_catalog(self):
        with patch.object(self.updater, "_run_git", return_value="") as run_git:
            self.assertFalse(self.updater._working_tree_has_changes())

        self.assertIn(":(exclude)COMMANDS.md", run_git.call_args.args)

        with patch.object(
            self.updater,
            "_run_git",
            return_value=" M src/plugins/example.py",
        ):
            self.assertTrue(self.updater._working_tree_has_changes())

    def test_update_refuses_to_replace_an_existing_untracked_target(self):
        project_root = Path(self.temp_dir.name)
        (project_root / "new-plugin.py").write_text("local data", encoding="utf-8")

        with (
            patch.object(self.updater, "PROJECT_ROOT", project_root),
            patch.object(
                self.updater,
                "_run_git",
                return_value="new-plugin.py\0",
            ),
        ):
            self.assertTrue(
                self.updater._update_conflicts_with_untracked_files("a" * 40, "b" * 40)
            )

    def test_update_does_not_clean_untracked_user_files(self):
        calls = []

        def run_git(*arguments, **kwargs):
            calls.append(arguments)
            return ""

        with patch.object(self.updater, "_run_git", side_effect=run_git):
            self.updater._apply_update("b" * 40, "a" * 40)

        self.assertNotIn("clean", [arguments[0] for arguments in calls])


class UpdateCommandHandlerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        Baka666BotUpdaterTests.setUpClass()
        cls.updater = Baka666BotUpdaterTests.updater

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

    def make_coordinator(self):
        return self.updater.ManualUpdateCoordinator(
            Path(self.temp_dir.name) / "update-state.sqlite3"
        )

    def make_status(
        self,
        local_commit="a" * 40,
        remote_commit="b" * 40,
        behind_count=3,
        ahead_count=0,
        has_local_changes=False,
    ):
        return self.updater.UpdateCheck(
            local_commit=local_commit,
            remote_commit=remote_commit,
            behind_count=behind_count,
            ahead_count=ahead_count,
            has_local_changes=has_local_changes,
        )

    async def test_check_command_sends_the_remote_commit_count(self):
        status = self.updater.UpdateCheck("a" * 40, "b" * 40, 5, 0, False)

        class Finished(Exception):
            pass

        class FakeMatcher:
            async def finish(self, message):
                raise Finished(message)

        with (
            patch.object(self.updater, "_is_development_mode", return_value=False),
            patch.object(self.updater.manual_update_coordinator, "check", return_value=status),
        ):
            with self.assertRaises(Finished) as error:
                await self.updater._handle_check_update(FakeMatcher())

        self.assertIn("5 个提交", error.exception.args[0])
        self.assertIn("/手动更新", error.exception.args[0])

    async def test_manual_update_sends_notice_before_restart(self):
        commit = "b" * 40
        order = []

        class Restarted(Exception):
            pass

        class FakeMatcher:
            async def send(self, message):
                order.append(("send", message))

        def restart(*arguments):
            order.append(("restart", arguments))
            raise Restarted

        with (
            patch.object(self.updater, "_is_development_mode", return_value=False),
            patch.object(self.updater.manual_update_coordinator, "apply", return_value=commit),
            patch.object(self.updater.os, "chdir"),
            patch.object(self.updater.os, "execv", side_effect=restart),
        ):
            with self.assertRaises(Restarted):
                await self.updater._handle_manual_update(FakeMatcher())

        self.assertEqual(
            order[0],
            ("send", self.updater.MESSAGES["restarting"].format(commit=commit[:7])),
        )
        self.assertEqual(order[1][0], "restart")

    async def test_manual_update_restarts_when_notice_fails(self):
        class FakeMatcher:
            async def send(self, message):
                raise RuntimeError("QQ send failed")

        with (
            patch.object(self.updater, "_is_development_mode", return_value=False),
            patch.object(
                self.updater.manual_update_coordinator,
                "apply",
                return_value="b" * 40,
            ),
            patch.object(self.updater.os, "chdir") as change_directory,
            patch.object(self.updater.os, "execv") as restart,
        ):
            await self.updater._handle_manual_update(FakeMatcher())

        change_directory.assert_called_once_with(self.updater.PROJECT_ROOT)
        restart.assert_called_once_with(
            self.updater.sys.executable,
            [self.updater.sys.executable, *self.updater.sys.argv],
        )

    def test_manual_update_refuses_a_check_that_found_no_update(self):
        coordinator = self.make_coordinator()
        status = self.make_status(remote_commit="a" * 40, behind_count=0)

        with patch.object(self.updater, "_inspect_update_status", return_value=status):
            coordinator.check()
            with self.assertRaises(self.updater.NoUpdateAvailable):
                coordinator.apply()

    def test_manual_update_applies_only_the_still_checked_remote_commit(self):
        coordinator = self.make_coordinator()
        status = self.make_status()

        with (
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            coordinator.check()
            self.assertEqual(coordinator.apply(), status.remote_commit)

        apply_update.assert_called_once_with(status.remote_commit, status.local_commit)

    def test_successful_check_is_available_to_another_bot_process(self):
        checked_coordinator = self.make_coordinator()
        update_coordinator = self.updater.ManualUpdateCoordinator(
            checked_coordinator._database_path
        )
        status = self.make_status()

        with (
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            checked_coordinator.check()
            self.assertEqual(update_coordinator.apply(), status.remote_commit)

        apply_update.assert_called_once_with(status.remote_commit, status.local_commit)

    def test_manual_update_accepts_a_newer_fast_forward_remote_commit(self):
        coordinator = self.make_coordinator()
        checked = self.make_status()
        changed = self.make_status(remote_commit="c" * 40, behind_count=4)

        with (
            patch.object(
                self.updater,
                "_inspect_update_status",
                side_effect=(checked, changed),
            ),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            coordinator.check()
            self.assertEqual(coordinator.apply(), changed.remote_commit)

        apply_update.assert_called_once_with(changed.remote_commit, changed.local_commit)

    def test_manual_update_refuses_to_overwrite_local_changes(self):
        coordinator = self.make_coordinator()
        status = self.make_status(has_local_changes=True)

        with (
            patch.object(self.updater, "_inspect_update_status", return_value=status),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            coordinator.check()
            with self.assertRaises(self.updater.UnsafeUpdate):
                coordinator.apply()

        apply_update.assert_not_called()

    def test_failed_update_check_invalidates_the_previous_check(self):
        coordinator = self.make_coordinator()
        status = self.make_status()

        with patch.object(self.updater, "_inspect_update_status", return_value=status):
            coordinator.check()

        with patch.object(
            self.updater,
            "_inspect_update_status",
            side_effect=RuntimeError("GitHub unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "GitHub unavailable"):
                coordinator.check()

        with self.assertRaises(self.updater.UpdateCheckRequired):
            coordinator.apply()

    def test_failed_update_attempt_commits_check_invalidation(self):
        coordinator = self.make_coordinator()
        status = self.make_status()

        with patch.object(self.updater, "_inspect_update_status", return_value=status):
            coordinator.check()

        with patch.object(
            self.updater,
            "_inspect_update_status",
            side_effect=RuntimeError("GitHub unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "GitHub unavailable"):
                coordinator.apply()

        with self.assertRaises(self.updater.UpdateCheckRequired):
            coordinator.apply()

    def test_changed_local_head_commits_check_invalidation(self):
        coordinator = self.make_coordinator()
        checked = self.make_status()
        changed_local = self.make_status(local_commit="c" * 40, remote_commit="d" * 40)

        with (
            patch.object(
                self.updater,
                "_inspect_update_status",
                side_effect=(checked, changed_local),
            ),
            patch.object(self.updater, "_apply_update") as apply_update,
        ):
            coordinator.check()
            with self.assertRaises(self.updater.UpdateCheckChanged):
                coordinator.apply()

        apply_update.assert_not_called()
        with self.assertRaises(self.updater.UpdateCheckRequired):
            coordinator.apply()


class OutboundUpdateReplyTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        from src.outbound_filter import is_non_constructive_text
        from src.plugins.baka666bot_updater.messages import MESSAGES

        cls.is_non_constructive_text = staticmethod(is_non_constructive_text)
        cls.messages = MESSAGES

    def test_every_generated_update_reply_passes_the_qq_filter(self):
        values = {
            "ahead": 2,
            "behind": 3,
            "local": "0123456",
            "remote": "abcdef0",
            "commit": "abcdef0",
        }
        for key, template in self.messages.items():
            with self.subTest(key=key):
                message = template.format(**values)
                self.assertFalse(self.is_non_constructive_text(message), message)

    async def test_other_generic_error_replies_remain_filtered(self):
        from nonebot.exception import MockApiException
        from src.outbound_filter import _filter_calling_api

        class FakeBot:
            type = "OneBot V11"

        with self.assertRaises(MockApiException):
            await _filter_calling_api(
                FakeBot(),
                "send_group_msg",
                {"message": "下载失败，请稍后重试。"},
            )
