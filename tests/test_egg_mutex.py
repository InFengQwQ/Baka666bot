import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from src.egg_mutex import (
    MessageClaimUnavailable,
    claim_egg_message,
    message_claim_payload,
)


def make_event(*, text="/test", user_id="10001", message_id=901, real_seq=731):
    return SimpleNamespace(
        group_id="20001",
        user_id=user_id,
        message_id=message_id,
        time=1700000000,
        real_seq=real_seq,
        original_message=text,
        get_plaintext=lambda: text,
        get_message=lambda: text,
    )


class MessageClaimPayloadTests(unittest.TestCase):
    def test_same_message_has_same_key_when_bot_accounts_report_different_identifiers(self):
        first_event = make_event(message_id=901, real_seq=731)
        second_event = make_event(message_id=901, real_seq=732)
        first = message_claim_payload("30001", first_event)
        second = message_claim_payload("30002", second_event)

        self.assertEqual(first["message_key"], second["message_key"])
        self.assertEqual(first["identity_kind"], "sequence")
        self.assertEqual(first["bot_id"], "30001")
        self.assertEqual(second["bot_id"], "30002")
        self.assertIn(
            first["message_key"],
            [candidate["key"] for candidate in first["message_keys"]],
        )

    def test_shared_message_candidates_overlap_when_accounts_have_different_identifiers(self):
        first = message_claim_payload(
            "30001", make_event(message_id=901, real_seq=731)
        )
        second = message_claim_payload(
            "30002", make_event(message_id=None, real_seq=731)
        )

        self.assertIn(
            second["message_key"],
            [candidate["key"] for candidate in first["message_keys"]],
        )

    def test_fingerprint_candidate_bridges_different_message_ids_and_sequences(self):
        first = message_claim_payload(
            "30001", make_event(message_id=901, real_seq=731)
        )
        second = message_claim_payload(
            "30002", make_event(message_id=902, real_seq=732)
        )

        first_fingerprint = next(
            candidate["key"]
            for candidate in first["message_keys"]
            if candidate["identity_kind"] == "fingerprint"
        )
        second_fingerprint = next(
            candidate["key"]
            for candidate in second["message_keys"]
            if candidate["identity_kind"] == "fingerprint"
        )
        self.assertEqual(first_fingerprint, second_fingerprint)

    def test_distinct_messages_keep_identical_commands_separate(self):
        first = message_claim_payload("30001", make_event(message_id=901))
        second = message_claim_payload(
            "30001", make_event(message_id=902, real_seq=732)
        )

        self.assertNotEqual(first["message_key"], second["message_key"])

    def test_same_second_identical_messages_use_their_message_ids(self):
        first = message_claim_payload(
            "30001", make_event(message_id=901, real_seq=731)
        )
        second = message_claim_payload(
            "30001", make_event(message_id=902, real_seq=732)
        )

        self.assertNotEqual(first["message_key"], second["message_key"])
        self.assertEqual(first["identity_kind"], "sequence")
        self.assertEqual(second["identity_kind"], "sequence")

    def test_sequence_is_the_stable_fallback_without_a_message_id(self):
        first = message_claim_payload(
            "30001", make_event(message_id=None, real_seq=731)
        )
        second = message_claim_payload(
            "30002", make_event(message_id=None, real_seq=731)
        )

        self.assertEqual(first["message_key"], second["message_key"])
        self.assertEqual(first["identity_kind"], "sequence")

    def test_message_ids_separate_same_second_messages_without_a_sequence(self):
        first = message_claim_payload(
            "30001", make_event(message_id=901, real_seq=None)
        )
        second = message_claim_payload(
            "30001", make_event(message_id=902, real_seq=None)
        )

        self.assertNotEqual(first["message_key"], second["message_key"])

    def test_missing_message_ids_and_sequences_use_short_lived_fingerprint(self):
        payload = message_claim_payload(
            "30001", make_event(message_id=None, real_seq=None)
        )

        self.assertEqual(payload["identity_kind"], "fingerprint")

    def test_update_commands_include_a_shared_scope_and_action(self):
        check = message_claim_payload("30001", make_event(text="/检查更新"))
        apply = message_claim_payload("30002", make_event(text="/手动更新"))

        self.assertEqual(check["update_action"], "check")
        self.assertEqual(apply["update_action"], "apply")
        self.assertEqual(check["update_scope"], apply["update_scope"])

    def test_other_commands_do_not_request_an_update_scope(self):
        payload = message_claim_payload("30001", make_event(text="/rework"))

        self.assertNotIn("update_scope", payload)
        self.assertNotIn("update_action", payload)


class SharedMessageClaimTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_one_bot_claims_the_same_message_with_different_sequences(self):
        claimed_keys = set()

        async def remote_claim(payload):
            if payload["message_key"] in claimed_keys:
                return {"success": True, "data": {"claimed": False}}
            claimed_keys.add(payload["message_key"])
            return {"success": True, "data": {"claimed": True}}

        first_event = make_event(message_id=901, real_seq=731)
        second_event = make_event(message_id=901, real_seq=732)
        results = await asyncio.gather(
            claim_egg_message("30001", first_event, request=remote_claim),
            claim_egg_message("30002", second_event, request=remote_claim),
        )

        self.assertEqual(sum(results), 1)

    async def test_only_one_bot_claims_overlapping_candidate_identifiers(self):
        claimed_keys = set()

        async def remote_claim(payload):
            keys = [
                candidate["key"]
                for candidate in payload.get(
                    "message_keys",
                    [{"key": payload["message_key"]}],
                )
            ]
            if any(key in claimed_keys for key in keys):
                return {"success": True, "data": {"claimed": False}}
            claimed_keys.update(keys)
            return {"success": True, "data": {"claimed": True}}

        first_event = make_event(message_id=901, real_seq=731)
        second_event = make_event(message_id=902, real_seq=731)
        results = await asyncio.gather(
            claim_egg_message("30001", first_event, request=remote_claim),
            claim_egg_message("30002", second_event, request=remote_claim),
        )

        self.assertEqual(sum(results), 1)

    async def test_only_one_bot_claims_shared_fingerprint_when_stable_ids_differ(self):
        claimed_keys = set()

        async def remote_claim(payload):
            keys = [candidate["key"] for candidate in payload["message_keys"]]
            if any(key in claimed_keys for key in keys):
                return {"success": True, "data": {"claimed": False}}
            claimed_keys.update(keys)
            return {"success": True, "data": {"claimed": True}}

        results = await asyncio.gather(
            claim_egg_message(
                "30001", make_event(message_id=901, real_seq=731), request=remote_claim
            ),
            claim_egg_message(
                "30002", make_event(message_id=902, real_seq=732), request=remote_claim
            ),
        )

        self.assertEqual(sum(results), 1)

    async def test_coordination_failure_never_claims_locally(self):
        async def unavailable(_payload):
            raise OSError("offline")

        with self.assertRaises(MessageClaimUnavailable):
            await claim_egg_message("30001", make_event(), request=unavailable)


class FreeEggHandlerTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        import nonebot

        try:
            nonebot.get_driver()
        except ValueError:
            nonebot.init()
        from src.plugins.free_egg import handle_group_message

        cls.handle_group_message = staticmethod(handle_group_message)

    async def test_only_the_bot_with_a_remote_claim_adds_the_egg(self):
        api_calls = []

        async def call_api(api, **kwargs):
            api_calls.append(api)
            if api == "get_emoji_likes":
                return {"emoji_like_list": []}
            if api == "set_msg_emoji_like":
                return True
            raise AssertionError(api)

        event = SimpleNamespace(
            user_id=10001,
            group_id=20001,
            message_id=731,
            time=1700000000,
            real_seq=731,
            original_message="/test",
            get_plaintext=lambda: "/test",
            get_message=lambda: "/test",
        )
        bots = [
            SimpleNamespace(self_id=30001, call_api=call_api),
            SimpleNamespace(self_id=30002, call_api=call_api),
        ]

        class FakeMatcher:
            def __init__(self):
                self.stopped = False

            def stop_propagation(self):
                self.stopped = True

        matchers = [FakeMatcher(), FakeMatcher()]
        claims = AsyncMock(side_effect=[True, False])
        with patch("src.plugins.free_egg.claim_egg_message", claims):
            await asyncio.gather(*(
                self.handle_group_message(bot, event, matcher)
                for bot, matcher in zip(bots, matchers)
            ))

        self.assertEqual(api_calls.count("set_msg_emoji_like"), 1)
        self.assertEqual(sum(matcher.stopped for matcher in matchers), 1)

    async def test_remote_claim_outage_skips_the_command_without_reaction(self):
        api_calls = []

        async def call_api(api, **kwargs):
            api_calls.append(api)
            return {"emoji_like_list": []}

        class FakeMatcher:
            stopped = False

            def stop_propagation(self):
                self.stopped = True

        bot = SimpleNamespace(self_id=30001, call_api=call_api)
        event = SimpleNamespace(
            user_id=10001,
            group_id=20001,
            message_id=732,
            time=1700000000,
            real_seq=732,
            original_message="/test",
            get_plaintext=lambda: "/test",
            get_message=lambda: "/test",
        )
        matcher = FakeMatcher()
        failed_claim = AsyncMock(side_effect=MessageClaimUnavailable())
        with patch("src.plugins.free_egg.claim_egg_message", failed_claim):
            await self.handle_group_message(bot, event, matcher)

        self.assertTrue(matcher.stopped)
        self.assertNotIn("set_msg_emoji_like", api_calls)

    async def test_self_message_does_not_claim_another_bot_message(self):
        call_api = AsyncMock(return_value={"emoji_like_list": []})
        bot = SimpleNamespace(self_id=10001, call_api=call_api)

        class FakeMatcher:
            stopped = False

            def stop_propagation(self):
                self.stopped = True

        matcher = FakeMatcher()
        claims = AsyncMock(return_value=True)
        with patch("src.plugins.free_egg.claim_egg_message", claims):
            await self.handle_group_message(bot, make_event(user_id="10001"), matcher)

        self.assertTrue(matcher.stopped)
        claims.assert_not_awaited()
