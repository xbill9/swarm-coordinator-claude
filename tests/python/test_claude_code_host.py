# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Added in the Claude Code port (swarm-coordinator-claude).

"""The Claude Code host: Claude-only model catalog, reviewer briefs, board follow mode."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _support import COORD_CLI_PATH, load_cli, make_repo, run_cli, write_config  # noqa: E402


class ClaudeCodeHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = make_repo(self.root / "repo")
        write_config(self.repo, backlog_source="local", delivery_mode="local_branch")
        self.env = mock.patch.dict(os.environ, {"COORDINATOR_HOST": "claude-code"})
        self.env.start()
        self.cli = load_cli()
        from coord_lib import claude_host

        self.host = claude_host

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def _models(self, *extra: str) -> dict:
        code, out, err = run_cli(
            self.cli, ["--repo-dir", str(self.repo), "models", *extra, "--json"]
        )
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_the_catalog_is_the_agent_tool_claude_models_only(self) -> None:
        decision = self._models("--dev-model", "sonnet")
        ids = [m["catalog_id"] for m in decision["models"]]
        self.assertEqual(sorted(ids), ["fable", "haiku", "opus", "sonnet"])
        self.assertTrue(all(m["vendor_family"] == "Claude" for m in decision["models"]))
        self.assertTrue(all(m["runner"] == "claude-code-agent" for m in decision["models"]))
        self.assertEqual(decision["host"], "claude-code")

    def test_nothing_outside_claude_code_is_run_for_the_catalog(self) -> None:
        from coord_lib import models

        with mock.patch.object(models.subprocess, "run") as run:
            catalog = models.discover_available_models()
        run.assert_not_called()
        self.assertEqual(len(catalog), 4)

    def test_a_reviewer_runs_on_opus_in_a_fresh_context(self) -> None:
        for dev in ("sonnet", "opus", "haiku"):
            decision = self._models("--dev-model", dev, "--role", "adv-rev")
            self.assertEqual(decision["recommended"]["catalog_id"], "opus", dev)
            self.assertFalse(decision["cross_family_available"])
            self.assertIn("fresh-context", decision["reason"])
            self.assertIn("Agent tool", decision["how_to_run"])

    def _spawn(self, *extra: str) -> tuple[int, str, str]:
        brief = self.root / "brief.md"
        brief.write_text("[#7] Review the change.\n")
        return run_cli(
            self.cli,
            [
                "--repo-dir", str(self.repo), "spawn-reviewer", "--issue", "7",
                "--role", "adv-rev", "--dev-model", "sonnet",
                "--prompt-file", str(brief), *extra, "--json",
            ],
        )  # fmt: skip

    def test_spawn_reviewer_writes_the_brief_for_an_agent_tool_reviewer(self) -> None:
        code, out, err = self._spawn()
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertFalse(result["dispatched"])
        self.assertEqual(result["fallback"], "agent_tool")
        self.assertEqual(result["subagent_model"], "opus")
        prompt = Path(result["prompt_file"]).read_text()
        self.assertTrue(prompt.startswith("[#7] Review the change."))
        self.assertIn("Mandatory Reviewer Completion Callback (adv-rev-7)", prompt)
        self.assertIn("--event <ADV_REVIEW_CLEAN or ADV_CHANGES_NEEDED>", prompt)
        self.assertIn("--model opus --role adv-rev --state waiting", prompt)
        self.assertNotIn("agentapi", prompt)

    def test_spawn_reviewer_takes_an_agent_tool_model(self) -> None:
        code, out, err = self._spawn("--model", "sonnet")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["subagent_model"], "sonnet")

    def test_spawn_reviewer_refuses_a_model_the_agent_tool_cannot_run(self) -> None:
        code, out, err = self._spawn("--model", "gemini-pro")
        self.assertNotEqual(code, 0)
        self.assertIn("Agent tool model", err)
        reviewers = self.repo / ".agents/coordinator/runtime/reviewers"
        self.assertFalse(reviewers.exists() and any(reviewers.iterdir()))

    def test_spawn_reviewer_never_mentions_agentapi_under_claude_code(self) -> None:
        with mock.patch.dict(os.environ, {"ANTIGRAVITY_CONVERSATION_ID": "conv-1"}):
            code, out, err = self._spawn()
        self.assertEqual(code, 0, err)
        self.assertNotIn("agentapi", Path(json.loads(out)["prompt_file"]).read_text())

    def test_the_host_can_be_forced_either_way(self) -> None:
        with mock.patch.dict(os.environ, {"COORDINATOR_HOST": "antigravity"}):
            self.assertFalse(self.host.is_claude_code_host())
        with mock.patch.dict(os.environ, {"COORDINATOR_HOST": "", "CLAUDECODE": "1"}):
            os.environ.pop("COORDINATOR_HOST")
            self.assertTrue(self.host.is_claude_code_host())


class BoardFollowTests(unittest.TestCase):
    """`board read --follow` prints each new message once, keyed by seq."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = make_repo(Path(self.tmp.name) / "repo")
        write_config(self.repo, backlog_source="local", delivery_mode="local_branch")
        self.board = self.repo / ".agents/coordinator/runtime/board.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _post(self, text: str) -> None:
        subprocess.run(
            [sys.executable, str(COORD_CLI_PATH), "--repo-dir", str(self.repo), "board", "post",
             "--author", "operator-ui", "--message", text],
            check=True, capture_output=True,
        )  # fmt: skip

    def test_follow_prints_new_rows_once_and_survives_a_rewrite(self) -> None:
        self._post("@coordinator old request")
        proc = subprocess.Popen(
            [sys.executable, str(COORD_CLI_PATH), "--repo-dir", str(self.repo), "board", "read",
             "--follow", "--new-only", "--mentions", "coordinator", "--json",
             "--interval", "0.2"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        try:
            time.sleep(1.0)
            self._post("@coordinator first new request")
            self._post("a message for someone else")
            time.sleep(1.0)
            # Compaction rewrites the file in place with the rows it keeps.
            self.board.write_text(self.board.read_text(encoding="utf-8"), encoding="utf-8")
            time.sleep(1.0)
            self._post("@coordinator second new request")
            time.sleep(1.0)
        finally:
            proc.terminate()
            out, _ = proc.communicate(timeout=10)
        texts = [json.loads(line)["text"] for line in out.splitlines() if line.strip()]
        self.assertEqual(
            texts, ["@coordinator first new request", "@coordinator second new request"]
        )

    def test_follow_is_off_by_default(self) -> None:
        self._post("@coordinator one")
        cli = load_cli()
        code, out, err = run_cli(
            cli,
            ["--repo-dir", str(self.repo), "board", "read", "--mentions", "coordinator", "--json"],
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)), 1)


if __name__ == "__main__":
    unittest.main()
