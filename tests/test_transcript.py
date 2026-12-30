import json
import unittest
from unittest import mock

from lorelib import transcript
from tests.fixtures import (antigravity_transcript, claude_transcript, claude_usage,
                            codex_transcript)
from tests.helpers import VaultCase


class ClaudeTest(VaultCase):
    def test_user_and_assistant_text_only(self):
        path = claude_transcript(self.notes.parent / "t.jsonl", ["Merhaba", "İkinci soru"],
                                 ["Selam", "Cevap iki"])
        conv = transcript.read(path)
        self.assertEqual(conv.prompts, ["Merhaba", "İkinci soru"])
        self.assertEqual(conv.last_answer, "Cevap iki")
        self.assertEqual(conv.answers, 2)
        self.assertEqual(conv.session_id, "abc")
        self.assertEqual(conv.started, "2026-10-17T08:00:00.000Z")

    def test_skips_injected_and_meta(self):
        extra = [
            {"type": "user", "isMeta": True, "message": {"role": "user", "content": "meta"}},
            {"type": "user", "message": {"role": "user", "content": "<command-name>/clear</command-name>"}},
            {"type": "user", "isSidechain": True, "message": {"role": "user", "content": "alt ajan"}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "content": "araç çıktısı"}]}},
            {"type": "user", "message": {"role": "user",
                                         "content": "<system-reminder>gizli</system-reminder>Gerçek soru"}},
            "bozuk satır",
        ]
        path = claude_transcript(self.notes.parent / "t.jsonl", ["Bir"], ["İki"], title="Başlık",
                                 extra=extra)
        conv = transcript.read(path)
        self.assertEqual(conv.prompts, ["Bir", "Gerçek soru"])
        self.assertEqual(conv.title, "Başlık")

    def test_tool_results_are_skipped_but_not_a_prompt_next_to_one(self):
        result = {"type": "tool_result", "content": "çıktı"}
        rows = [{"type": "user", "message": {"role": "user", "content": blocks}} for blocks in (
            [result], [result, {"type": "text", "text": "Soru"}],
            [{"type": "text", "text": 'Bu ne: {"type":"tool_result"}'}])]
        path = self.notes.parent / "t.jsonl"
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":"))
                                  for r in rows), encoding="utf-8")
        self.assertEqual(len(list(transcript.rows(path))), 2)
        self.assertEqual(transcript.read(path).prompts, ["Soru", 'Bu ne: {"type":"tool_result"}'])


class CodexTest(VaultCase):
    def test_codex_rollout(self):
        path = codex_transcript(self.notes.parent / "r.jsonl", ["Kodu düzelt"], ["Düzelttim"])
        conv = transcript.read(path)
        self.assertEqual(conv.prompts, ["Kodu düzelt"])
        self.assertEqual(conv.last_answer, "Düzelttim")
        self.assertEqual(conv.session_id, "019a-codex")

    def test_missing_file(self):
        with self.assertRaises(OSError):
            transcript.read(self.notes.parent / "yok.jsonl")


class AskedTest(VaultCase):
    """Did a person ask for anything in this session?"""

    def setUp(self):
        super().setUp()
        self.t = self.notes.parent / "t.jsonl"

    def check(self, expected):
        self.assertEqual(transcript.read(self.t).asked, expected)
        self.assertEqual(transcript.asked(self.t), expected)

    def test_prompts_in_every_client(self):
        for build in (claude_transcript, codex_transcript, antigravity_transcript):
            build(self.t, ["soru"], ["cevap"])
            self.check(True)
            build(self.t, [], [])
            self.check(False)

    def test_antigravity_subagent(self):
        antigravity_transcript(self.t, [], [], extra=[
            {"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "step_index": 1, "content": "görev"},
            {"type": "PLANNER_RESPONSE", "source": "MODEL", "step_index": 2, "content": "bitti"}])
        self.check(False)

    def test_codex_subagent_thread(self):
        for meta in ({"thread_source": "subagent"}, {"source": {"subagent": {"thread_spawn": {}}}}):
            codex_transcript(self.t, ["ana ajanın görevi"], ["bitti"], **meta)
            self.check(False)
        codex_transcript(self.t, ["soru"], ["cevap"], thread_source="user", source="exec")
        self.check(True)

    def test_a_slash_command_is_the_user_asking(self):
        text = "<command-message>rapor</command-message>\n<command-name>/rapor</command-name>"
        claude_transcript(self.t, [text], ["hazır"])
        self.check(True)
        self.assertEqual(transcript.read(self.t).prompts, [])

    def test_stops_reading_at_the_first_prompt(self):
        claude_transcript(self.t, ["soru"] * 50, ["cevap"] * 50)
        with mock.patch.object(transcript.json, "loads", wraps=json.loads) as loads:
            self.assertTrue(transcript.asked(self.t))
        self.assertEqual(loads.call_count, 1)


class ForkTest(VaultCase):
    """A resumed or forked session's file starts with rows older than the file itself."""

    def read(self, created, prompts=3):
        path = claude_transcript(self.notes.parent / "t.jsonl", ["soru"] * prompts,
                                 ["cevap"] * prompts, tools=2)   # one prompt a minute, 4 messages
        with mock.patch.object(transcript, "_created", return_value=created):
            return transcript.read(path)

    def test_only_own_messages_count(self):
        conv = self.read("2026-10-17T08:02:00")
        self.assertEqual((conv.total, conv.inherited, conv.messages), (12, 8, 4))
        self.assertEqual(len(conv.prompts), 3)

    def test_unknown_or_restored_file_counts_everything(self):
        self.assertEqual(self.read("").messages, 12)
        self.assertEqual(self.read("2026-12-01T00:00:00").messages, 12)   # copied later

    def test_creation_time(self):
        path = self.notes.parent / "x"
        path.write_text("", encoding="utf-8")
        self.assertRegex(transcript._created(path), r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)?$")


class ContextTokensTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.t = self.notes.parent / "t.jsonl"

    def claude(self, *rows):
        claude_transcript(self.t, ["soru"], ["cevap"], extra=rows)
        return transcript.context_tokens(self.t)

    def test_last_main_request_counts(self):
        self.assertEqual(self.claude(claude_usage(90_000), claude_usage(160_000)), 160_000)
        self.assertEqual(self.claude(claude_usage(160_000), claude_usage(40_000)), 40_000)

    def test_sidechain_error_and_empty_rows_are_skipped(self):
        self.assertEqual(self.claude(claude_usage(160_000), claude_usage(9_000, isSidechain=True),
                                     claude_usage(8_000, isApiErrorMessage=True),
                                     claude_usage(0)), 160_000)

    def test_nothing_known(self):
        self.assertEqual(self.claude(), 0)
        self.assertEqual(self.claude(claude_usage(160_000),
                                     {"type": "system", "subtype": "compact_boundary"}), 0)
        self.t.write_text("", encoding="utf-8")
        self.assertEqual(transcript.context_tokens(self.t), 0)

    def test_looks_further_back_past_a_huge_row(self):
        big = {"type": "user", "message": {"role": "user", "content": "x" * 3_000_000}}
        self.assertEqual(self.claude(claude_usage(170_000), big), 170_000)
        with mock.patch.object(transcript, "TAIL_MAX", transcript.TAIL_BYTES):
            self.assertEqual(transcript.context_tokens(self.t), 0)      # gives up, no full read

    def test_codex(self):
        def count(n):
            return {"type": "event_msg", "payload": {"type": "token_count", "info": {
                "last_token_usage": {"input_tokens": n, "cached_input_tokens": n - 5},
                "total_token_usage": {"input_tokens": 10 * n}}}}
        empty = {"type": "event_msg", "payload": {"type": "token_count", "info": None}}
        codex_transcript(self.t, ["a"], ["b"], extra=[count(150_000), count(155_000), empty])
        self.assertEqual(transcript.context_tokens(self.t), 155_000)
        codex_transcript(self.t, ["a"], ["b"], extra=[count(155_000),
                                                      {"type": "compacted", "payload": {}}])
        self.assertEqual(transcript.context_tokens(self.t), 0)

    def test_antigravity_adds_the_cached_part(self):
        antigravity_transcript(self.t, ["a"], ["b"], extra=[
            {"type": "PLANNER_RESPONSE", "step_index": 9, "input_tokens": 3_000,
             "cache_read_tokens": 157_000, "output_tokens": 10},
            {"type": "CHECKPOINT", "step_index": 10, "input_tokens": 5, "cache_read_tokens": 0}])
        self.assertEqual(transcript.context_tokens(self.t), 160_000)


if __name__ == "__main__":
    unittest.main()
