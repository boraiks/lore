import io
import json
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from lorelib import cli, digest, usage, vault
from tests.helpers import VaultCase

NOW = datetime(2026, 10, 17, 10, 30, tzinfo=timezone.utc)
A = "aaaaaaaa-1111-4111-8111-111111111111"
B = "bbbbbbbb-2222-4222-8222-222222222222"


def answer(mid, ts, tokens=(1, 2, 3, 4), model="model-a", tools=(), **row):
    names = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
             "output_tokens")
    content = [{"type": "tool_use", "id": i, "name": name, "input": args}
               for i, name, args in tools]
    return {"type": "assistant", "timestamp": ts, **row,
            "message": {"id": mid, "model": model, "usage": dict(zip(names, tokens)),
                        "content": content}}


def result(tool_id, content, ts="2026-10-16T08:00:05Z", error=False):
    return {"type": "user", "timestamp": ts, "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": content, "is_error": error}]}}


def codex(kind, payload, ts="2026-10-16T08:00:00Z"):
    return {"type": kind, "timestamp": ts, "payload": payload}


class UsageCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self._tmp.name)
        self.where = {c: [self.root / c] for c in ("claude", "codex", "antigravity")}
        self.store = self.root / "state" / "usage.json"

    def write(self, rel, rows, mtime=None):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n"
                                for r in rows), encoding="utf-8")
        stamp = (mtime or NOW).timestamp()
        os.utime(path, (stamp, stamp))
        return path

    def session(self, sid, rows, **kw):
        return self.write(f"claude/proj/{sid}.jsonl", rows, **kw)

    def collect(self, days=30, commands=("recall", "know"), now=NOW, **kw):
        return usage.collect(days, commands, self.where, self.store, now, **kw)


class ClaudeTest(UsageCase):
    def test_id_on_several_rows_and_files_counts_once_with_its_largest_usage(self):
        rows = [answer("m1", "2026-10-16T08:00:00Z", (10, 20, 30, 1)),
                answer("m1", "2026-10-16T08:00:02Z", (10, 20, 30, 40))]
        self.session(A, rows)
        self.session(B, rows + [answer("m2", "2026-10-17T08:00:00Z", (1, 1, 1, 1))])
        report = self.collect()
        total = report["clients"]["claude"]
        self.assertEqual([total[k] for k in usage.FIELDS], [2, 11, 21, 31, 41])
        self.assertEqual(total["total"], 104)
        # the copied request stays with the session it was copied from
        self.assertEqual({s["session"]: s["tokens"] for s in report["heaviest"]},
                         {"aaaaaaaa": 100, "bbbbbbbb": 4})

    def test_subagents_are_a_chain_of_their_own_inside_the_session(self):
        self.session(A, [answer("m1", "2026-10-16T08:00:00Z", (0, 0, 100, 1)),
                         answer("m2", "2026-10-16T08:01:00Z", (0, 0, 300, 1)),
                         answer("m3", "2026-10-16T08:02:00Z", (0, 0, 50, 1), isSidechain=True)])
        self.write(f"claude/proj/{A}/subagents/agent-1.jsonl",
                   [answer("s1", "2026-10-16T08:03:00Z", (0, 0, 70, 1))])
        report = self.collect()
        self.assertEqual(report["clients"]["claude"]["sessions"], 1)
        self.assertEqual(report["chains"]["main"]["context"], 200)
        self.assertEqual(report["chains"]["subagents"]["context"], 60)
        self.assertEqual(report["heaviest"][0]["largest_context"], 300)

    def test_range_uses_row_time_and_a_request_belongs_to_the_day_it_started(self):
        self.session(A, [answer("old", "2026-10-15T08:00:00Z"),
                         answer("night", "2026-10-15T23:59:59Z"),
                         answer("night", "2026-10-16T00:00:01Z"),
                         answer("new", "2026-10-16T00:00:02Z")])
        self.assertEqual(self.collect(2)["clients"]["claude"]["requests"], 1)
        self.assertEqual(self.collect(3)["clients"]["claude"]["requests"], 3)

    def test_files_last_written_before_the_range_are_not_opened(self):
        self.session(A, [answer("m1", "2026-10-01T08:00:00Z")],
                     mtime=datetime(2026, 10, 1, 9, tzinfo=timezone.utc))
        self.assertEqual(usage.find_files(self.where, "2026-10-02"), [])
        self.assertEqual(len(usage.find_files(self.where, "2026-10-01")), 1)
        self.assertEqual(len(usage.find_files(self.where, "")), 1)

    def test_tools_count_once_and_images_are_not_text(self):
        call = answer("m1", "2026-10-16T08:00:00Z", tools=[("t1", "Read", {}), ("t2", "Bash", {})])
        rows = [call, result("t1", [{"type": "text", "text": "abc"},
                                    {"type": "image", "source": {"data": "x" * 999}}]),
                result("t2", "x" * 9, error=True)]
        self.session(A, rows)
        self.session(B, rows)
        tools = {t["name"]: t for t in self.collect()["tools"]}
        self.assertEqual(tools["Read"], {"name": "Read", "calls": 1, "text_share": 25.0,
                                         "errors": 0})
        self.assertEqual((tools["Bash"]["calls"], tools["Bash"]["errors"]), (1, 1))

    def test_broken_rows_and_messages_without_tokens_are_left_out(self):
        self.session(A, ['{"type":"assistant", broken', '["assistant"]',
                         {"type": "assistant", "message": "assistant"},
                         {"type": "assistant", "message": {"id": "x", "usage": None}},
                         answer("zero", "2026-10-16T08:00:00Z", (0, 0, 0, 0), "<synthetic>"),
                         answer("m1", "2026-10-16T08:00:00Z")])
        report = self.collect()
        self.assertEqual(report["clients"]["claude"]["requests"], 1)
        self.assertEqual(list(report["models"]), ["model-a"])


class LoreCostTest(UsageCase):
    def test_commands_in_piped_text_do_not_count(self):
        bash = ("cat <<'EOF' | python /x/lore.py know a/b\nrun lore.py recall first\nEOF\n"
                'python "/x/lore.py" me')
        self.assertEqual(usage.lore_commands(bash), ("know", "me"))
        shell = "@'\nlore.py recall\n'@ | python C:/x/lore.py jot --title x"
        self.assertEqual(usage.lore_commands(shell), ("jot",))
        self.assertEqual(usage.lore_commands(None), ())

    def test_requests_that_did_nothing_else(self):
        run = {"command": "python /x/lore.py recall kahve"}
        self.session(A, [
            answer("m1", "2026-10-16T08:00:00Z", (0, 0, 100, 1), tools=[("t1", "Bash", run)]),
            # one message, two rows: the second call makes it more than lore
            answer("m2", "2026-10-16T08:01:00Z", tools=[("t2", "Bash", run)]),
            answer("m2", "2026-10-16T08:01:00Z", tools=[("t3", "Read", {})]),
            answer("m3", "2026-10-16T08:02:00Z",
                   tools=[("t4", "Bash", {"command": "python lore.py privateword"})])])
        lore = self.collect()["lore"]
        self.assertEqual(lore, {"commands": {"recall": 2}, "only_requests": 1,
                                "only_tokens": 101})


class OtherClientsTest(UsageCase):
    def test_codex_cached_tokens_are_part_of_input(self):
        use = {"input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 5}
        count = codex("event_msg", {"type": "token_count", "info": {
            "total_token_usage": use, "last_token_usage": use}})
        self.write("codex/2026/10/rollout-1.jsonl", [
            codex("session_meta", {"id": A}), codex("turn_context", {"model": "gpt-x"}),
            count, count,  # reported twice, one response
            codex("response_item", {"type": "function_call", "name": "shell"})])
        report = self.collect()
        total = report["clients"]["codex"]
        self.assertEqual([total[k] for k in usage.FIELDS], [1, 20, 0, 80, 5])
        self.assertEqual((total["sessions"], total["tool_calls"]), (1, 1))
        self.assertEqual(list(report["models"]), ["gpt-x"])

    def test_codex_response_records_replace_the_running_totals(self):
        use = {"input_tokens": 100, "cached_input_tokens": 0, "output_tokens": 5}
        rows = [codex("token_usage_record", {"response_id": "r1", "usage": use}),
                codex("event_msg", {"type": "token_count", "info": {
                    "total_token_usage": use, "last_token_usage": use}})]
        self.write("codex/rollout-1.jsonl", rows)
        self.write("codex/rollout-2.jsonl", rows)
        self.assertEqual(self.collect()["clients"]["codex"]["total"], 105)

    def test_antigravity_says_how_many_answers_have_no_numbers(self):
        step = {"type": "PLANNER_RESPONSE", "created_at": "2026-10-16T08:00:00Z"}
        told = {**step, "input_tokens": 10, "cache_read_tokens": 90, "output_tokens": 3}
        self.write("antigravity/brain/c1/.system_generated/logs/transcript.jsonl", [
            {**step, "step_index": 1, "tool_calls": [{"name": "view_file"}]},
            {**told, "step_index": 2, "model": "gemini-x"},
            {**told, "step_index": 2, "created_at": "2026-10-16T09:00:00Z"}])  # asked again
        report = self.collect()
        total = report["clients"]["antigravity"]
        self.assertEqual([total[k] for k in usage.FIELDS], [2, 20, 0, 180, 6])
        self.assertEqual((total["sessions"], total["tool_calls"],
                          total["answers_without_tokens"]), (1, 1, 1))
        self.assertIn("1 Antigravity answers without token numbers", usage.format_report(report))


class HistoryTest(UsageCase):
    def requests(self, **kw):
        return self.collect(**kw)["clients"].get("claude", {}).get("requests", 0)

    def test_reading_again_changes_nothing(self):
        self.session(A, [answer("m1", "2026-10-16T08:00:00Z")])
        first = self.collect()
        saved = self.store.read_text(encoding="utf-8")
        self.assertEqual(self.collect(), first)
        self.assertEqual(self.store.read_text(encoding="utf-8"), saved)

    def test_deleted_transcripts_stay_counted_and_new_ones_do_not_add_twice(self):
        a = self.session(A, [answer("m1", "2026-10-15T08:00:00Z"),
                             answer("m2", "2026-10-16T08:00:00Z")])
        self.session(B, [answer("m3", "2026-10-16T09:00:00Z")])
        self.assertEqual(self.requests(), 3)
        a.unlink()
        report = self.collect()
        self.assertEqual(report["clients"]["claude"]["requests"], 3)
        self.assertEqual(report["days_from_history"], 2)
        self.assertEqual(report["chains"]["main"]["requests"], 1)
        # copied into a resumed session: the same ids again
        self.session(B, [answer("m2", "2026-10-16T08:00:00Z"),
                         answer("m3", "2026-10-16T09:00:00Z")])
        self.assertEqual(self.requests(), 3)

    def test_a_short_range_neither_shrinks_nor_reports_older_days(self):
        self.session(A, [answer("m1", "2026-10-10T08:00:00Z"),
                         answer("m2", "2026-10-17T08:00:00Z")])
        self.assertEqual(self.requests(days=0), 2)
        self.assertEqual(self.requests(days=1), 1)
        self.assertEqual(self.requests(days=0), 2)

    def test_the_store_holds_only_numbers_per_day_client_and_model(self):
        self.session(A, [answer("m1", "2026-10-16T08:00:00Z", model="my secret name!",
                                tools=[("t", "Bash", {"command": "python lore.py recall x"})])])
        self.collect()
        self.assertEqual(json.loads(self.store.read_text(encoding="utf-8")), {
            "version": 1, "days": {"2026-10-16": {"claude": {"other": [1, 1, 2, 3, 4]}}}})

    def test_a_store_that_is_not_understood_is_never_overwritten(self):
        self.session(A, [answer("m1", "2026-10-16T08:00:00Z")])
        self.store.parent.mkdir()
        for text in ("{broken", '{"version": 2, "days": {}}', "[]",
                     '{"version": 1, "days": {"2026-10-16": {"claude": {"m": [1, 2]}}}}'):
            self.store.write_text(text, encoding="utf-8")
            report = self.collect()
            self.assertEqual(report["clients"]["claude"]["requests"], 1)
            self.assertEqual(self.store.read_text(encoding="utf-8"), text)
            self.assertIn("WARNING", usage.format_report(report))


class ReadAllTest(UsageCase):
    def test_falls_back_to_this_process_when_a_pool_cannot_start(self):
        self.session(A, [answer("m1", "2026-10-16T08:00:00Z")])
        with mock.patch.object(usage, "ProcessPoolExecutor", side_effect=OSError):
            self.assertEqual(self.collect(workers=2)["clients"]["claude"]["requests"], 1)

    def test_a_pool_that_breaks_half_way_loses_and_repeats_nothing(self):
        class Done:
            def __init__(self, value):
                self.value = value

            def result(self):
                if self.value is None:
                    raise usage.BrokenProcessPool()
                return self.value

        class Pool:
            def __init__(self, workers):
                self.calls = 0

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def submit(self, fn, job):
                self.calls += 1
                return Done(fn(job) if self.calls == 1 else None)

        for sid in (A, B):
            self.session(sid, [answer(sid, "2026-10-16T08:00:00Z")])
        files = usage.find_files(self.where, "")
        with mock.patch.object(usage, "ProcessPoolExecutor", Pool), \
                mock.patch.object(usage, "as_completed", list):
            read = [data["session"] for _, data in usage.read_all(files, 2)]
        self.assertEqual(sorted(read), [A, B])

    def test_process_count(self):
        big = [("claude", "x", usage.POOL_MIN_BYTES)] * 50
        for cores, wanted in ((1, 1), (4, 2), (64, usage.MAX_PROCESSES), (None, 1)):
            with mock.patch.object(usage.os, "cpu_count", return_value=cores):
                self.assertEqual(usage.processes(big), wanted)
        self.assertEqual(usage.processes([("claude", "x", 10)] * 50), 1)


class ReportTest(UsageCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.object(digest, "roots", return_value=self.where), redirect_stdout(out):
            code = cli.main(["usage", *argv], notes_dir=self.notes)
        return code, out.getvalue()

    def test_text_is_short_and_private(self):
        rows = []
        for i in range(400):
            ts = f"2026-{1 + i % 9:02}-{1 + i % 28:02}T08:00:00Z"
            tools = [(f"t{i}", f"Tool{i % 30}", {"command": "python lore.py gizli"})]
            rows.append(answer(f"m{i}", ts, (1, 1000, 200_000, 9), f"model-{i % 12}", tools))
            rows.append(result(f"t{i}", "PRIVATE TEXT", ts))
        for n in range(8):
            self.session(f"{n}" * 8 + "-1", rows[n * 100:(n + 1) * 100])
        self.session("my diary", [answer("d", "2026-10-16T08:00:00Z", (0, 0, 10**9, 0))])
        text = usage.format_report(self.collect(0))
        self.assertLessEqual(len(text.splitlines()), 40)
        for private in ("PRIVATE", "gizli", "diary", str(self.root), "proj", "$"):
            self.assertNotIn(private, text)
        self.assertLessEqual(text.count("NOTE:"), 2)
        self.assertIn("a new session after finished work saves most", text)

    def test_cli_text_json_and_bad_days(self):
        self.session(A, [answer("m1", "2026-10-16T08:00:00Z", tools=[
            ("t1", "Bash", {"command": "python lore.py recall x"}),
            ("t2", "mcp__docs__find__all", {})])])
        code, out = self.run_cli("--days", "0")
        self.assertEqual(code, 0)
        self.assertIn("Claude Code: 1 sessions, 1 requests", out)
        self.assertIn("lore commands: recall 1", out)
        self.assertIn("docs/find__all 1 0.0% 0", out)
        code, out = self.run_cli("--days", "0", "--json")
        self.assertEqual(json.loads(out)["clients"]["claude"]["total"], 10)
        self.assertTrue((vault.STATE_DIR / "usage.json").is_file())
        self.assertEqual(self.run_cli("--days", "-1")[0], 5)

    def test_nothing_to_read(self):
        self.assertEqual(usage.format_report(self.collect()), "No transcripts in this range.")


if __name__ == "__main__":
    unittest.main()
