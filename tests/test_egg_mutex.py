import asyncio
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import nonebot

try:
    nonebot.get_driver()
except ValueError:
    nonebot.init()

from src.egg_mutex import (
    CLAIM_TTL_SECONDS,
    FINGERPRINT_TTL_SECONDS,
    _message_keys,
    claim_egg_message,
)
from src.plugins.free_egg import handle_group_message


def make_event(*, message_id=901, real_seq=731, text="/test", user_id=10001):
    return SimpleNamespace(
        group_id=20001,
        user_id=user_id,
        message_id=message_id,
        time=1700000000,
        real_seq=real_seq,
        original_message=text,
        get_plaintext=lambda: text,
        get_message=lambda: text,
    )


class FakeMatcher:
    def __init__(self):
        self.stopped = False

    def stop_propagation(self):
        self.stopped = True


class EggMessageClaimTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cache = tempfile.TemporaryDirectory()
        self.previous_cache_root = os.environ.get("BAKA666BOT_CACHE_ROOT")
        os.environ["BAKA666BOT_CACHE_ROOT"] = self.cache.name

    def tearDown(self):
        if self.previous_cache_root is None:
            os.environ.pop("BAKA666BOT_CACHE_ROOT", None)
        else:
            os.environ["BAKA666BOT_CACHE_ROOT"] = self.previous_cache_root
        self.cache.cleanup()

    async def test_same_group_sequence_is_shared_across_bot_message_ids(self):
        first = dict(_message_keys(make_event(message_id=901, real_seq=731)))
        second = dict(_message_keys(make_event(message_id=902, real_seq=731)))
        stable_overlap = {
            key for key, ttl in first.items() if ttl == CLAIM_TTL_SECONDS
        } & {
            key for key, ttl in second.items() if ttl == CLAIM_TTL_SECONDS
        }

        self.assertEqual(len(stable_overlap), 1)

    async def test_fingerprint_fallback_is_shared_and_short_lived(self):
        first = dict(_message_keys(make_event(message_id=901, real_seq=None)))
        second = dict(_message_keys(make_event(message_id=902, real_seq=None)))
        first_key = next(key for key, ttl in first.items() if ttl == FINGERPRINT_TTL_SECONDS)
        second_key = next(key for key, ttl in second.items() if ttl == FINGERPRINT_TTL_SECONDS)

        self.assertEqual(first_key, second_key)
        self.assertIn(FINGERPRINT_TTL_SECONDS, first.values())
        self.assertIn(FINGERPRINT_TTL_SECONDS, second.values())

    async def test_fingerprint_overlaps_when_accounts_report_different_sequences(self):
        first = dict(_message_keys(make_event(message_id=901, real_seq=731)))
        second = dict(_message_keys(make_event(message_id=902, real_seq=732)))
        first_fingerprint = next(
            key for key, ttl in first.items() if ttl == FINGERPRINT_TTL_SECONDS
        )
        second_fingerprint = next(
            key for key, ttl in second.items() if ttl == FINGERPRINT_TTL_SECONDS
        )

        self.assertEqual(first_fingerprint, second_fingerprint)

    async def test_only_one_concurrent_connection_claims_a_shared_message(self):
        results = await asyncio.gather(
            claim_egg_message(make_event(message_id=901, real_seq=731)),
            claim_egg_message(make_event(message_id=902, real_seq=731)),
        )

        self.assertEqual(sum(results), 1)

    async def test_fingerprint_claim_deduplicates_different_sequences(self):
        results = await asyncio.gather(
            claim_egg_message(make_event(message_id=901, real_seq=731)),
            claim_egg_message(make_event(message_id=902, real_seq=732)),
        )

        self.assertEqual(sum(results), 1)

    async def test_fingerprint_claim_expires_after_short_window(self):
        with patch("src.egg_mutex.time.time", side_effect=(100, 101, 104)):
            results = [
                await claim_egg_message(make_event(message_id=identifier, real_seq=None))
                for identifier in (901, 902, 903)
            ]

        self.assertEqual(results, [True, False, True])

    async def test_handler_adds_one_reaction_for_two_bot_connections(self):
        state = {"has_egg": False, "add_calls": 0}

        class Bot:
            def __init__(self, self_id):
                self.self_id = self_id

            async def call_api(self, api, **kwargs):
                if api == "get_emoji_likes":
                    await asyncio.sleep(0)
                    return {"emoji_like_list": ["188"] if state["has_egg"] else []}
                if api == "set_msg_emoji_like":
                    state["has_egg"] = True
                    state["add_calls"] += 1
                    return {}
                raise AssertionError(api)

        matchers = [FakeMatcher(), FakeMatcher()]
        await asyncio.gather(
            handle_group_message(Bot(30001), make_event(message_id=901), matchers[0]),
            handle_group_message(Bot(30002), make_event(message_id=902), matchers[1]),
        )

        self.assertEqual(state["add_calls"], 1)
        self.assertEqual(sum(matcher.stopped for matcher in matchers), 1)

    async def test_storage_failure_keeps_commands_available_with_reaction_lock(self):
        state = {"has_egg": False, "add_calls": 0}

        class Bot:
            def __init__(self, self_id):
                self.self_id = self_id

            async def call_api(self, api, **kwargs):
                if api == "get_emoji_likes":
                    await asyncio.sleep(0)
                    return {"emoji_like_list": ["188"] if state["has_egg"] else []}
                if api == "set_msg_emoji_like":
                    state["has_egg"] = True
                    state["add_calls"] += 1
                    return {}
                raise AssertionError(api)

        matchers = [FakeMatcher(), FakeMatcher()]
        with patch("src.plugins.free_egg.claim_egg_message", side_effect=OSError):
            await asyncio.gather(
                handle_group_message(Bot(30001), make_event(message_id=901), matchers[0]),
                handle_group_message(Bot(30002), make_event(message_id=902), matchers[1]),
            )

        self.assertEqual(state["add_calls"], 1)
        self.assertEqual(sum(matcher.stopped for matcher in matchers), 1)

    async def test_existing_egg_stops_only_the_current_matcher(self):
        api_calls = []

        class Bot:
            self_id = 30001

            async def call_api(self, api, **kwargs):
                api_calls.append(api)
                return {"emoji_like_list": ["188"]}

        matcher = FakeMatcher()
        await handle_group_message(Bot(), make_event(), matcher)

        self.assertTrue(matcher.stopped)
        self.assertEqual(api_calls, ["get_emoji_likes"])
