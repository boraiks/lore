"""The context reminder: Stop notes that the context passed a limit, and the next user message
(Antigravity: the same Stop) carries it to the agent once."""

import json
import unittest
from unittest import mock

from lorelib import config, hook, seal, transcript, vault
from tests.fixtures import antigravity_transcript, claude_transcript, claude_usage
from tests.helpers import VaultCase
from tests.test_hook import HookCase


class ContextCase(HookCase):
    def setUp(self):
        super().setUp()
        vault.seed(self.notes)

    def stop(self, tokens, **kw):
        claude_transcript(self.t, ["soru"], ["cevap"], extra=[claude_usage(tokens)])
        return self.run_hook(self.payload(**kw))

    def ask(self, **kw):
        """The context added to the user's next message, empty when none."""
        text = self.run_hook(self.payload(hook_event_name="UserPromptSubmit", prompt="devam", **kw))
        if not text:
            return ""
        out = json.loads(text)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "UserPromptSubmit")
        return out["additionalContext"]

    def told(self, tokens, **kw):
        self.assertEqual(self.stop(tokens, **kw), "")    # Stop itself never costs a request
        return bool(self.ask())


class ClaudeContextTest(ContextCase):
    def test_told_once_per_limit(self):
        seen = [self.told(n) for n in (149_000, 151_000, 160_000, 249_000, 251_000, 300_000,
                                       620_000, 640_000, 655_000)]
        self.assertEqual(seen, [False, True, False, False, True, False, True, False, True])

    def test_text(self):
        self.stop(163_400)
        text = self.ask()
        for part in (transcript.REMINDER_TAG, "163,000", "seal --client claude --session abc-1",
                     "new session", "no reason to stop"):
            self.assertIn(part, text)
        self.assertLess(len(text), 900)
        self.assertEqual(self.ask(), "")

    def test_waiting_number_stays_current(self):
        self.stop(155_000)
        self.stop(190_000)                       # no hand-over in between
        self.assertIn("190,000", self.ask())

    def test_compaction_starts_again_and_a_dip_does_not(self):
        self.assertTrue(self.told(260_000))
        self.assertFalse(self.told(245_000))     # trimmed tool output, not a compaction
        self.assertFalse(self.told(262_000))
        self.assertFalse(self.told(30_000))
        self.assertTrue(self.told(152_000))

    def test_compaction_drops_a_waiting_reminder(self):
        self.stop(260_000)
        self.run_hook(self.payload(hook_event_name="SessionStart", source="compact",
                                   cwd=str(self.notes)))
        self.assertEqual(self.ask(), "")

    def test_settings(self):
        self.cfg.update(context_remind_tokens=0)
        self.assertFalse(self.told(900_000))
        self.cfg.update(context_remind_tokens=50_000, context_repeat_tokens=10_000)
        self.assertEqual([self.told(n) for n in (49_000, 51_000, 59_000, 60_000)],
                         [False, True, False, True])

    def test_private_and_out_of_scope_get_nothing(self):
        self.stop(200_000)
        seal.mark_private(self.state, "abc-1")   # said after the Stop had noted it
        self.assertEqual(self.ask(), "")
        self.cfg["private_dirs"] = ["/x"]
        self.assertFalse(self.told(200_000, session_id="abc-2"))
        self.cfg.update(private_dirs=[], allowed_roots=[str(self.root / "baska")])
        self.assertFalse(self.told(200_000, session_id="abc-3"))
        self.assertFalse((self.state / "context" / "claude-abc-3.json").exists())

    def test_prompt_hook_reads_no_transcript_and_no_note(self):
        self.stop(200_000)
        with mock.patch.object(transcript, "read", side_effect=AssertionError), \
                mock.patch.object(transcript, "context_tokens", side_effect=AssertionError), \
                mock.patch.object(hook.sessions, "find", side_effect=AssertionError):
            self.assertTrue(self.ask(transcript_path=""))

    def test_broken_state_and_odd_ids_are_harmless(self):
        path = self.state / "context" / "claude-abc-1.json"
        path.parent.mkdir(parents=True)
        path.write_text("[1]", encoding="utf-8")
        self.assertEqual(self.ask(), "")
        self.assertTrue(self.told(200_000))
        self.assertEqual(self.ask(session_id="../../etc"), "")

    def test_session_nobody_typed_into_gets_nothing(self):
        claude_transcript(self.t, [], [], extra=[claude_usage(400_000)] * 12)
        self.assertEqual(self.run_hook(self.payload()), "")
        self.assertEqual(self.ask(), "")
        self.assertEqual(self.records(), {})


class AntigravityContextTest(ContextCase):
    def stop(self, tokens, prompts=("soru",), tools=0, **kw):
        antigravity_transcript(self.t, list(prompts), ["cevap"] * len(prompts), tools=tools, extra=[
            {"type": "PLANNER_RESPONSE", "step_index": 99, "input_tokens": 2_000,
             "cache_read_tokens": tokens - 2_000, "content": "bitti", "tool_calls": []}] * 2)
        data = {"conversationId": "conv-1", "transcriptPath": str(self.t), "workspacePaths": ["/x"],
                "fullyIdle": True, "terminationReason": "model_stop", "error": ""}
        text = self.run_hook(dict(data, **kw), client="antigravity")
        return json.loads(text) if text else None

    def test_comes_with_the_stop_once(self):
        self.assertIsNone(self.stop(149_000))
        out = self.stop(160_000)
        self.assertEqual(out["decision"], "continue")
        self.assertIn("160,000", out["reason"])
        self.assertIsNone(self.stop(162_000))

    def test_waits_for_a_clean_stop(self):
        self.assertIsNone(self.stop(160_000, fullyIdle=False))
        self.assertIsNone(self.stop(161_000, terminationReason="max_steps"))
        self.assertIn("162,000", self.stop(162_000)["reason"])

    def test_joins_the_outcome_reminder(self):
        reason = self.stop(160_000, tools=9)["reason"]
        self.assertIn("no outcome record", reason)
        self.assertIn("160,000", reason)

    def test_subagent_conversation_is_not_logged_or_reminded(self):
        self.assertIsNone(self.stop(400_000, prompts=()))
        self.cfg["remind_min_messages"] = 1
        self.assertIsNone(self.stop(400_000, prompts=()))
        self.assertEqual(self.records(), {})


class SettingsTest(VaultCase):
    def load(self, **values):
        path = self.notes.parent / "c.json"
        path.write_text(json.dumps(values), encoding="utf-8")
        cfg = config.load(path)
        return cfg["context_remind_tokens"], cfg["context_repeat_tokens"]

    def test_defaults_and_validation(self):
        self.assertEqual(self.load(), (150_000, 100_000))
        self.assertEqual(self.load(context_remind_tokens=0, context_repeat_tokens=1), (0, 1))
        for bad in (-1, True, "5", 1.5, None):
            self.assertEqual(self.load(context_remind_tokens=bad, context_repeat_tokens=bad),
                             (150_000, 100_000), bad)
        self.assertEqual(self.load(context_repeat_tokens=0)[1], 100_000)


if __name__ == "__main__":
    unittest.main()
