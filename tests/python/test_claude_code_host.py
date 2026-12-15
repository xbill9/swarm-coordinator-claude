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

"""The Claude Code host: model catalog, reviewer choice and headless reviewer runs.

Stand-in `agy` and `codex` scripts on a temporary PATH play the other model families, so
nothing here reaches a real model.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _support import COORD_CLI_PATH, load_cli, make_repo, run_cli, write_config  # noqa: E402

FAKE_AGY = """#!/bin/sh
if [ "$1" = "models" ]; then
  printf 'Fetching available models...\\n'
  printf 'gemini-test-pro-high\\tGemini Test Pro (High)\\n'
  printf 'gemini-test-flash\\tGemini Test Flash\\n'
  exit 0
fi
echo "agy called with: $*" | head -c 300
# The reviewer records its verdict the way the brief's completion steps say.
{python} {cli} --repo-dir "$REVIEW_REPO" transition --issue 7 --agent adv-rev-7 \\
  --event ADV_REVIEW_CLEAN --reason "stand-in review" --post >/dev/null
echo "LGTM from stand-in"
"""

FAKE_CODEX = "#!/bin/sh\necho codex stand-in\n"


class ClaudeCodeHostTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.repo = make_repo(self.root / "repo")
        write_config(self.repo, backlog_source="local", delivery_mode="local_branch")
        agy = self.bin / "agy"
        agy.write_text(FAKE_AGY.format(python=sys.executable, cli=COORD_CLI_PATH))
        agy.chmod(0o755)
        codex = self.bin / "codex"
        codex.write_text(FAKE_CODEX)
        codex.chmod(0o755)
        self.env = mock.patch.dict(
            os.environ,
            {
                "COORDINATOR_HOST": "claude-code",
                "PATH": f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin",
                "XDG_CACHE_HOME": str(self.root / "cache"),
                "REVIEW_REPO": str(self.repo),
            },
        )
        self.env.start()
        self.cli = load_cli()
        from coord_lib import claude_host

        self.host = claude_host
        claude_host.configure({})

    def tearDown(self) -> None:
        self.env.stop()
        self.tmp.cleanup()

    def test_fable_is_claude_and_codex_is_openai(self) -> None:
        from coord_lib.models import _classify_vendor_and_tier

        self.assertEqual(_classify_vendor_and_tier("fable")[0], "Claude")
        self.assertEqual(_classify_vendor_and_tier("codex")[0], "OpenAI")

    def test_catalog_lists_agent_tiers_and_the_clis_on_path(self) -> None:
        code, out, err = run_cli(
            self.cli, ["--repo-dir", str(self.repo), "models", "--dev-model", "opus", "--json"]
        )
        self.assertEqual(code, 0, err)
        decision = json.loads(out)
        by_id = {m["catalog_id"]: m for m in decision["models"]}
        for alias in ("opus", "sonnet", "haiku", "fable"):
            self.assertEqual(by_id[alias]["runner"], "claude-code-agent")
        self.assertEqual(by_id["gemini-test-pro-high"]["runner"], "gemini-cli")
        self.assertEqual(by_id["gemini-test-flash"]["tier"], "flash")
        self.assertEqual(by_id["codex"]["vendor_family"], "OpenAI")
        # An Opus developer gets a reviewer from another family, at frontier tier.
        self.assertNotEqual(decision["recommended"]["vendor_family"], "Claude")
        self.assertEqual(decision["recommended"]["tier"], "frontier")
        self.assertEqual(decision["host"], "claude-code")
        self.assertIn("spawn-reviewer", decision["how_to_run"])

    def test_a_gemini_developer_gets_a_claude_agent_reviewer(self) -> None:
        code, out, err = run_cli(
            self.cli,
            [
                "--repo-dir",
                str(self.repo),
                "models",
                "--dev-model",
                "gemini-test-pro-high",
                "--json",
            ],
        )
        self.assertEqual(code, 0, err)
        decision = json.loads(out)
        self.assertEqual(decision["recommended"]["vendor_family"], "Claude")
        self.assertIn("Agent tool", decision["how_to_run"])

    def test_reviewer_clis_setting_pins_models_and_turns_families_off(self) -> None:
        write_config(
            self.repo,
            backlog_source="local",
            reviewer_clis={"gemini": {"models": ["gemini-test-pro-high"]}, "codex": False},
        )
        code, out, err = run_cli(
            self.cli, ["--repo-dir", str(self.repo), "models", "--dev-model", "opus", "--json"]
        )
        self.assertEqual(code, 0, err)
        ids = [m["catalog_id"] for m in json.loads(out)["models"]]
        self.assertIn("gemini-test-pro-high", ids)
        self.assertNotIn("gemini-test-flash", ids)
        self.assertNotIn("codex", ids)

    def test_spawn_reviewer_runs_the_cli_and_reports_the_recorded_verdict(self) -> None:
        brief = self.root / "brief.md"
        brief.write_text("[#7] Review the change.\n")
        code, out, err = run_cli(
            self.cli,
            [
                "--repo-dir", str(self.repo), "spawn-reviewer", "--issue", "7",
                "--role", "adv-rev", "--dev-model", "opus",
                "--model", "gemini-test-pro-high", "--prompt-file", str(brief),
                "--workspace", str(self.repo), "--json",
            ],
        )  # fmt: skip
        self.assertEqual(code, 0, err + out)
        result = json.loads(out)
        self.assertTrue(result["finished"])
        self.assertEqual(result["runner"], "gemini-cli")
        self.assertEqual(result["verdict_event"], "ADV_REVIEW_CLEAN")
        self.assertIn("LGTM from stand-in", result["output_tail"])
        log = Path(result["log_file"]).read_text()
        self.assertIn("--model gemini-test-pro-high", log)
        prompt = Path(result["prompt_file"]).read_text()
        self.assertIn("Mandatory Reviewer Completion Callback (adv-rev-7)", prompt)
        self.assertNotIn("agentapi", prompt)
        members = json.loads((self.repo / ".agents/coordinator/runtime/members.json").read_text())
        entries = members.get("members", members)
        flat = json.dumps(entries)
        self.assertIn("adv-rev-7", flat)
        self.assertIn("waiting", flat)

    def test_spawn_reviewer_hands_claude_models_back_to_the_agent_tool(self) -> None:
        write_config(
            self.repo, backlog_source="local", reviewer_clis={"gemini": False, "codex": False}
        )
        brief = self.root / "brief.md"
        brief.write_text("[#7] Review the change.\n")
        code, out, err = run_cli(
            self.cli,
            [
                "--repo-dir", str(self.repo), "spawn-reviewer", "--issue", "7",
                "--role", "adv-rev", "--dev-model", "opus",
                "--prompt-file", str(brief), "--json",
            ],
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertFalse(result["dispatched"])
        self.assertEqual(result["fallback"], "agent_tool")
        self.assertIn(result["subagent_model"], {"opus", "sonnet", "haiku", "fable"})
        self.assertTrue(Path(result["prompt_file"]).is_file())

    def test_the_antigravity_host_is_unchanged_when_forced(self) -> None:
        with mock.patch.dict(os.environ, {"COORDINATOR_HOST": "antigravity"}):
            self.assertFalse(self.host.is_claude_code_host())
        with mock.patch.dict(os.environ, {"COORDINATOR_HOST": ""}):
            os.environ.pop("COORDINATOR_HOST")
            with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
                self.assertTrue(self.host.is_claude_code_host())

    def test_runner_argv_puts_the_prompt_last_and_honours_args(self) -> None:
        model = {"runner": "codex-cli", "command": "/x/codex", "cli_model": "m1"}
        argv = self.host.runner_argv(model, "PROMPT", Path("/w"))
        self.assertEqual(argv[:2], ["/x/codex", "exec"])
        self.assertIn("-m", argv)
        self.assertEqual(argv[-1], "PROMPT")
        self.host.configure({"reviewer_clis": {"codex": {"args": ["-s", "read-only"]}}})
        argv = self.host.runner_argv(model, "PROMPT", Path("/w"))
        self.assertIn("read-only", argv)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", argv)
        self.assertEqual(argv[-1], "PROMPT")


if __name__ == "__main__":
    unittest.main()
