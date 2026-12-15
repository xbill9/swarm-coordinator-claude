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

"""Claude Code host: the model catalog and reviewer choice.

Under Antigravity the model catalog and quota come from the host's Language Server, and a
reviewer on another model family is started with `agentapi`. Under Claude Code every worker
and reviewer is a Claude subagent started with the Agent tool, so the catalog is the Agent
tool's model aliases and nothing outside Claude Code is run.

Claude Code reports no quota, so every entry has `pct: None`.
"""

from __future__ import annotations

import os
from typing import Any

AGENT_RUNNER = "claude-code-agent"

# Agent tool model aliases, in the order a reviewer is preferred.
AGENT_MODELS: list[dict[str, Any]] = [
    {"catalog_id": "opus", "label": "Claude Opus", "tier": "frontier", "cost_rank": 1},
    {"catalog_id": "sonnet", "label": "Claude Sonnet", "tier": "frontier", "cost_rank": 0},
    {"catalog_id": "fable", "label": "Claude Fable", "tier": "frontier", "cost_rank": 2},
    {"catalog_id": "haiku", "label": "Claude Haiku", "tier": "lite", "cost_rank": 0},
]
AGENT_MODEL_IDS = {m["catalog_id"] for m in AGENT_MODELS}
DEFAULT_REVIEWER_MODEL = "opus"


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


def discover_models() -> list[dict[str, Any]]:
    """The Agent tool's Claude models, in catalog form."""
    return [
        {
            "catalog_id": m["catalog_id"],
            "label": m["label"],
            "vendor_family": "Claude",
            "tier": m["tier"],
            "cost_rank": m["cost_rank"],
            "pct": None,
            "reset_time": None,
            "quota_windows": [],
            "quota_pool": "",
            "quota_source": "unknown",
            "runner": AGENT_RUNNER,
        }
        for m in AGENT_MODELS
    ]


def select_reviewer(
    models: list[dict[str, Any]],
    *,
    dev_model: str = "",
    role: str = "adv-rev",
    cross_family_review: bool = True,
    min_quota_pct: int = 15,
    explicit_model: str = "",
) -> dict[str, Any]:
    """Pick the reviewer's Agent tool model.

    Only one model family exists here, so a reviewer is never cross-family. Independence
    comes from a fresh-context subagent that never saw the author's conversation. The
    reviewer runs on `opus` (the strongest alias), never on a lighter tier than the
    developer; `--model` overrides this with any Agent tool alias.
    """
    by_id = {str(m.get("catalog_id")): m for m in models}
    dev = (dev_model or "").strip().lower()
    if explicit_model:
        chosen_id = explicit_model.strip().lower()
        reason = f"Operator chose {chosen_id}."
    elif role == "dev":
        chosen_id = dev if dev in AGENT_MODEL_IDS else DEFAULT_REVIEWER_MODEL
        reason = f"Developer runs on {chosen_id}."
    else:
        chosen_id = DEFAULT_REVIEWER_MODEL
        same = " (the developer's model, in a fresh context)" if dev == chosen_id else ""
        reason = (
            f"Claude Code has one model family: reviewer runs as a fresh-context "
            f"{chosen_id} subagent{same}."
        )
    chosen = by_id.get(chosen_id)
    return {
        "cross_family_review": cross_family_review,
        "cross_family_available": False,
        "override_active": not cross_family_review,
        "quota_fallback": False,
        "dev_model": dev_model,
        "dev_family": "Claude" if dev in AGENT_MODEL_IDS else "Unknown",
        "min_cross_family_quota_pct": min_quota_pct,
        "recommended": chosen,
        "reason": reason,
        "cross_family_status": {
            "state": "single_family",
            "families_below_floor": [],
            "min_cross_family_quota_pct": min_quota_pct,
        },
        "models": models,
    }
