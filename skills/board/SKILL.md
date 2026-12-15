---
name: board
description: >-
  Start or reopen the Swarm Coordinator board (Kanban of the 6 gates, review
  queue, workers, Scorecard, Settings) as a local web page for the current
  repository. Use when the user asks to show, open or start the board, the
  Scorecard, or demo mode.
argument-hint: "[port] [demo]"
---

# Swarm Coordinator Board

The board is a small Node.js web server that reads the repository's `.agents/coordinator/` files. It uses no model tokens.

1. Check whether a board is already running for this repository:

   ```bash
   curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:4870/ || true
   ```

   If it answers `200`, reuse it: ask the user to open the URL they were given before, or start a new board on another port so a fresh URL with its token is printed.
2. Start it with the Bash tool and `run_in_background: true` (default port 4870; use the port from `$ARGUMENTS` when one is given):

   ```bash
   "${CLAUDE_PLUGIN_ROOT}/bin/swarm-board" --repo-dir "$(git rev-parse --show-toplevel)" --port 4870
   ```

3. Read the first lines of the background command's output. Give the user the `Swarm Coordinator board: http://127.0.0.1:…/?token=…` URL exactly as printed. The token in it is what lets the page's buttons write; anyone with the URL can use them.
4. For demo mode (`$ARGUMENTS` contains `demo`), give the same URL with `&demo=1` added. Demo mode shows a sample project and changes nothing.

The board's buttons write requests for the Coordinator to `.agents/coordinator/runtime/board.jsonl`. A Coordinator session watches that file as described in the coordinator skill's `references/claude-code-host.md`. The board stops when the session that started it ends, or when you stop the background command.

Under Claude Code the board has no quota readings and no worker transcripts: worker rows come from `coord_cli.py register-worker` records, so the model, role and state show, while step counts and token use stay empty.
