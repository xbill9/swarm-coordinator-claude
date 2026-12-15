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
# Modified for Claude Code: this module is new in the Claude Code port.

"""Claude Code host support: model catalog and headless cross-family reviewer runners.

Under Antigravity the model catalog and quota come from the host's Language Server, and
reviewers on another model family are started with `agentapi`. Claude Code has neither.
Here the catalog is:

* the Claude tiers the Agent tool accepts (`opus`, `sonnet`, `haiku`, `fable`), run as
  Claude Code subagents by the Coordinator, and
* models of other families reached through a headless CLI on PATH: the Gemini family
  through `agy` or `gemini` (`--print`), the OpenAI family through `codex exec`.

No CLI reports quota, so every entry has `pct: None`; reviewer selection already treats an
unknown quota as healthy when no model in the pool has a reading.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

CLAUDE_AGENT_RUNNER = "claude-code-agent"
GEMINI_RUNNER = "gemini-cli"
CODEX_RUNNER = "codex-cli"

# Agent tool model aliases, strongest first. cost_rank breaks quota ties: lower is cheaper.
CLAUDE_AGENT_MODELS: list[dict[str, Any]] = [
    {"catalog_id": "opus", "label": "Claude Opus (Agent tool)", "tier": "frontier", "cost_rank": 1},
    {
        "catalog_id": "fable",
        "label": "Claude Fable (Agent tool)",
        "tier": "frontier",
        "cost_rank": 2,
    },
    {
        "catalog_id": "sonnet",
        "label": "Claude Sonnet (Agent tool)",
        "tier": "frontier",
        "cost_rank": 0,
    },
    {"catalog_id": "haiku", "label": "Claude Haiku (Agent tool)", "tier": "lite", "cost_rank": 0},
]

MODEL_LIST_TTL_SECONDS = 6 * 3600
MODEL_LIST_TIMEOUT_SECONDS = 60

_configured: dict[str, Any] = {}


def configure(cfg: dict[str, Any] | None) -> None:
    """Take the `reviewer_clis` setting from the merged project config.

    discover_available_models() keeps its no-argument signature (tests replace it), so the
    project setting is handed over here before the catalog is read.
    """
    global _configured
    raw = (cfg or {}).get("reviewer_clis")
    _configured = raw if isinstance(raw, dict) else {}


def is_antigravity_host() -> bool:
    return bool(
        (os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
        and (os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    )


def is_claude_code_host() -> bool:
    forced = (os.environ.get("COORDINATOR_HOST") or "").strip().lower()
    if forced:
        return forced in {"claude", "claude-code", "claude_code"}
    return (os.environ.get("CLAUDECODE") or "").strip() == "1" and not is_antigravity_host()


def _cache_dir() -> Path:
    base = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    root = Path(base) if base else Path.home() / ".cache"
    return root / "swarm-coordinator"


def _family_settings(family: str) -> dict[str, Any]:
    entry = _configured.get(family)
    if entry is False:
        return {"disabled": True}
    return entry if isinstance(entry, dict) else {}


def _resolve_command(family: str, defaults: list[str]) -> str | None:
    settings = _family_settings(family)
    if settings.get("disabled") or settings.get("enabled") is False:
        return None
    explicit = str(settings.get("command") or "").strip()
    for name in [explicit] if explicit else defaults:
        found = shutil.which(name)
        if found:
            return found
    return None


def _list_gemini_models(command: str) -> list[tuple[str, str]]:
    """Return (model id, label) pairs from `<command> models`, cached for six hours."""
    cache_file = _cache_dir() / "gemini-models.json"
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        if (
            cached.get("command") == command
            and time.time() - float(cached.get("at", 0)) < MODEL_LIST_TTL_SECONDS
        ):
            return [(str(m[0]), str(m[1])) for m in cached.get("models", [])]
    except (OSError, ValueError, TypeError, IndexError, AttributeError):
        pass
    try:
        proc = subprocess.run(
            [command, "models"],
            capture_output=True,
            text=True,
            timeout=MODEL_LIST_TIMEOUT_SECONDS,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    models: list[tuple[str, str]] = []
    for line in proc.stdout.splitlines():
        parts = [p.strip() for p in line.split("\t") if p.strip()]
        if not parts or " " in parts[0] or parts[0].endswith(":") or parts[0].endswith("..."):
            continue
        models.append((parts[0], parts[1] if len(parts) > 1 else parts[0]))
    if models:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps({"command": command, "at": time.time(), "models": models}),
                encoding="utf-8",
            )
        except OSError:
            pass
    return models


def _entry(
    catalog_id: str,
    label: str,
    vendor: str,
    tier: str,
    cost_rank: int,
    runner: str,
    command: str = "",
    cli_model: str = "",
) -> dict[str, Any]:
    return {
        "catalog_id": catalog_id,
        "label": label,
        "vendor_family": vendor,
        "tier": tier,
        "cost_rank": cost_rank,
        "pct": None,
        "reset_time": None,
        "quota_windows": [],
        "quota_pool": "",
        "quota_source": "unknown",
        "runner": runner,
        "command": command,
        "cli_model": cli_model,
    }


def discover_models(classify: Any) -> list[dict[str, Any]]:
    """Build the Claude Code catalog. `classify` is models._classify_vendor_and_tier."""
    results = [
        _entry(
            m["catalog_id"], m["label"], "Claude", m["tier"], m["cost_rank"], CLAUDE_AGENT_RUNNER
        )
        for m in CLAUDE_AGENT_MODELS
    ]

    gemini_cmd = _resolve_command("gemini", ["agy", "gemini"])
    if gemini_cmd:
        wanted = [
            str(m) for m in (_family_settings("gemini").get("models") or []) if str(m).strip()
        ]
        listed = _list_gemini_models(gemini_cmd)
        if wanted:
            labels = dict(listed)
            listed = [(m, labels.get(m, m)) for m in wanted]
        for model_id, label in listed:
            _, tier, cost_rank = classify(f"gemini {model_id} {label}")
            results.append(
                _entry(
                    model_id, label, "Gemini", tier, cost_rank, GEMINI_RUNNER, gemini_cmd, model_id
                )
            )

    codex_cmd = _resolve_command("codex", ["codex"])
    if codex_cmd:
        wanted = [str(m) for m in (_family_settings("codex").get("models") or []) if str(m).strip()]
        if wanted:
            for model_id in wanted:
                _, tier, cost_rank = classify(f"openai {model_id}")
                results.append(
                    _entry(
                        f"codex:{model_id}",
                        f"Codex ({model_id})",
                        "OpenAI",
                        tier,
                        cost_rank,
                        CODEX_RUNNER,
                        codex_cmd,
                        model_id,
                    )
                )
        else:
            results.append(
                _entry(
                    "codex",
                    "Codex (default model)",
                    "OpenAI",
                    "frontier",
                    0,
                    CODEX_RUNNER,
                    codex_cmd,
                )
            )
    return results


def runner_argv(model: dict[str, Any], prompt: str, workspace: Path) -> list[str]:
    """The headless command line that runs one reviewer turn in `workspace`."""
    runner = model.get("runner")
    command = str(model.get("command") or "")
    cli_model = str(model.get("cli_model") or "")
    family = "gemini" if runner == GEMINI_RUNNER else "codex"
    extra = [str(a) for a in (_family_settings(family).get("args") or [])]
    if runner == GEMINI_RUNNER:
        argv = [command, "--print", "--output-format", "text"]
        if cli_model:
            argv += ["--model", cli_model]
        argv += extra or ["--dangerously-skip-permissions"]
        return argv + [prompt]
    if runner == CODEX_RUNNER:
        argv = [command, "exec", "--skip-git-repo-check", "-C", str(workspace)]
        if cli_model:
            argv += ["-m", cli_model]
        argv += extra or ["--dangerously-bypass-approvals-and-sandbox"]
        return argv + [prompt]
    raise ValueError(f"model {model.get('catalog_id')!r} has no headless runner")


def run_reviewer(
    model: dict[str, Any],
    prompt: str,
    workspace: Path,
    log_path: Path,
    timeout_seconds: int,
) -> int:
    """Run a reviewer to completion, writing its output to `log_path`. Returns the exit code."""
    argv = runner_argv(model, prompt, workspace)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # The reviewer is a separate agent: it must not believe it runs inside this Claude Code
    # session, and it must not inherit this session's nesting guard.
    env.pop("CLAUDECODE", None)
    with log_path.open("w", encoding="utf-8") as log:
        log.write(f"$ {' '.join(argv[:-1])} <prompt: {len(prompt)} chars>\n\n")
        log.flush()
        try:
            proc = subprocess.run(
                argv,
                cwd=str(workspace),
                stdout=log,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
                timeout=timeout_seconds,
            )
            return int(proc.returncode)
        except subprocess.TimeoutExpired:
            log.write(f"\n[spawn-reviewer] timed out after {timeout_seconds}s\n")
            return 124
