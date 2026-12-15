# Running under Claude Code

Part of the Coordinator skill (`../SKILL.md`). `<SKILL_DIR>` is the folder that holds `SKILL.md`. Read this in full at the start of every Coordinator session in Claude Code. Where another reference names an Antigravity primitive (`swarm`, `swarm_wait`, `invoke_subagent`, `run_workflow`, `agentapi`, `workspace: "branch"`), this file says what to do instead. The gates, the caps, the transitions and every `coord_cli.py` command are unchanged.

Everything runs inside Claude Code. Every worker and every reviewer is a Claude Code subagent started with the `Agent` tool; nothing outside Claude Code is installed or started.

#### Primitive Map

| Antigravity | Claude Code |
| :--- | :--- |
| `swarm` spawn of a named worker | `Agent` tool, `subagent_type: "general-purpose"`, an explicit `model` (`opus`, `sonnet`, `haiku` or `fable`), and a `description` that starts with the worker name (`dev-129: …`). Record it with `coord_cli.py register-worker`. |
| Posting `@worker …` to a parked worker | `SendMessage` to the agent id the `Agent` call returned. Keep a table of worker name → agent id for the wave. |
| A worker posting `@coordinator <EVENT>` and parking on `swarm_wait` | The worker records the transition with `coord_cli.py transition … --post` and then **ends its turn with a final report whose first line is the event** (`RED_TESTS_READY …`, `DRAFT_PR_OPEN …`). The report arrives as a completion notification. |
| `swarm_wait` for the Coordinator | End your turn. Completion notifications (subagents, background Bash commands, Monitor lines) wake you. |
| `workspace: "branch"` | Never. Create the worktree yourself with `coord_cli.py worktrees --create <N> <slug>` and pass its path as `WORKSPACE_PATH`. Do not use the `Agent` tool's `isolation: "worktree"`: it makes its own branch name, and the gates need `feat/<N>-<slug>`. |
| `workspace: "inherit"` (reviewers) | Pass the developer's `WORKSPACE_PATH` in the brief. Reviewers read and run tests there and never commit. |
| `swarm{action: "models"}` | `python3 <SKILL_DIR>/scripts/coord_cli.py models --dev-model <dev_model> --role <role> --json`. Its `how_to_run` field names the Agent tool model. |
| `agentapi` / `spawn-reviewer` on another family | `coord_cli.py spawn-reviewer … --json` writes the full brief (with the reviewer's completion steps) to `prompt_file` and names `subagent_model`. Start the reviewer with the `Agent` tool on that model and tell it to read the file. |
| `invoke_subagent` | `Agent` tool. |
| `run_workflow` (Best-of-N planning, UI variants) | Three parallel read-only `Agent` calls in one message, as the fallback in `model-routing.md` describes. |
| Sidecar board panel | `bin/swarm-board` (the `/swarm-coordinator:board` skill starts it), opened in a browser. |
| Operator buttons sending to the Coordinator chat | They append a `directive` row to `.agents/coordinator/runtime/board.jsonl`. Watch it with the Monitor tool (below). |

#### Worker Lifecycle

A Claude Code subagent runs until it returns, then waits to be resumed. Map each gate stop onto one return:

1. **Gate 1.** Spawn `dev-<N>` with the developer brief. It writes the plan and returns `GATE_A_PLAN` (no transition) with `AC1..ACk` and `ASSIGNED_FILES`. You approve with `transition --event PLAN_APPROVED` and `SendMessage` `PLAN_APPROVED` (or send the plan back).
2. **Gate 2.** Resumed, `dev-<N>` writes red tests and returns `RED_TESTS_READY` with `WORKSPACE_PATH`, `TEST_FILES`, `TEST_CMD`. Start `test-rev-<N>`. Its final report is `TESTS_APPROVED` or `TESTS_CHANGES_NEEDED`. Relay findings to `dev-<N>` with `SendMessage`.
3. **Gate 3.** Resumed with `TESTS_APPROVED`, `dev-<N>` implements, runs `verify-gate`, opens the draft PR (or commits the branch) and returns `DRAFT_PR_OPEN …`.
4. **Gate 4.** Start `adv-rev-<N>` on the model `models` names. On `ADV_CHANGES_NEEDED`, `SendMessage` the findings to `dev-<N>`; it returns `BOUNCE_FIXED head=<SHA>` after `verify-gate` passes. Resume the same `adv-rev-<N>` with `SendMessage` for the delta review of the next round.
5. **Gate 5.** `pr-mgr` is one long-lived subagent. Resume it with `SendMessage` for each `TAKEOVER`, or do its steps yourself when only one or two PRs are open.

Rules for every worker brief:

- The first line names the ticket: `[#<N>]`, or every ticket of a bundle `[#300] [#301]`.
- Give absolute paths: `<SKILL_DIR>`, `MAIN_REPO_DIR`, `WORKSPACE_PATH`. Plugin variables are not set in a subagent's shell.
- Tell the worker: "Ending your turn sends your report to the Coordinator. Before you end it, record your transition with `coord_cli.py transition … --post`, and make the first line of your report the event name."
- Tell the worker: "Never end your turn while a command you started is still running. Run `verify-gate` and tests in the foreground with a 10-minute timeout. For anything longer, start it with `run_in_background: true` and wait for it with the Monitor tool before you report."
- Never use `swarm_wait`; it does not exist here.

After each return, mark the worker with `coord_cli.py register-worker --name <worker> --model <model> --role <role> --state waiting`. When a worker is finished for good (Gate 6, or a replaced reviewer), mark it `--state killed`. These records drive the board's worker lists and the Scorecard's model pairing.

#### Reviewer Independence

Claude Code has one model family, so a review is never cross-family, whatever `cross_family_review` says. Independence comes from a **fresh-context** subagent: it never sees the author's conversation, only the brief, the ticket, the diff and the workspace. For each review:

```bash
python3 <SKILL_DIR>/scripts/coord_cli.py spawn-reviewer --issue <N> [--pr <PR>] --role <test-rev|adv-rev> \
  --dev-model <dev_model> --prompt-file <brief.md> --json
```

The reviewer runs on `opus` by default (never a lighter tier than the developer); pass `--model <opus|sonnet|haiku|fable>` to choose. Any other model name is refused. Then register the reviewer and start it with the `Agent` tool on `subagent_model`, telling it to read `prompt_file`.

Claude Code reports no quota, so `pct` is empty and the 15% floor cannot be checked: watch your own usage.

#### Operator Buttons and the Board

Start the board once per session (`/swarm-coordinator:board`, or `bin/swarm-board --repo-dir <repo>`), and give the user the URL it prints. Then watch for operator requests with the Monitor tool, using `timeout_ms` of 30 minutes:

```bash
python3 <SKILL_DIR>/scripts/coord_cli.py --repo-dir <repo> board read --follow --new-only --mentions coordinator --json
```

Each line is one board message for `@coordinator`, as JSON with its `seq`. Messages are tracked by `seq`, so compaction of `board.jsonl` never replays them. When the Monitor ends, start it again with `--since <last seq you handled>` in place of `--new-only`, so nothing posted in between is missed. Act on a `"kind": "directive"` row as if the user had typed it, then answer on the board with `coord_cli.py board post --author coordinator`.

#### Waiting on GitHub

Unchanged: start `coord_cli.py watch --json` with `run_in_background: true` and end your turn. The finished command wakes you. Background Bash commands have no ten-minute limit.
