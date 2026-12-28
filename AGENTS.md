# FreezeFrame team instructions

## Session handoff

Before editing, identify the named teammate (Lead = Pranay). Read docs/STATUS.md, the latest entry in docs/handoffs/<Name>.md and relevant teammate updates. Check the branch, working tree and code against those notes. If ownership is unclear, ask before writing a personal log.

Before pausing, switching assistants, reporting a blocker or finishing a work session, update only that teammate's handoff file using the docs/STATUS.md template. This file is part of their assigned scope. Keep earlier entries. Record actual checks, remaining gaps and one next action with a receiver. Include the path in your final response. For read-only tasks, provide a draft instead. Never claim another teammate confirmed something without evidence.

## Development

Read docs/PRD.md for the product goal and docs/SRS.md for acceptance criteria. Identify the relevant requirement and test IDs before editing. Distinguish implemented behavior from targets. Preserve the difference between complaint time, alert time and replay time. Report which tests were actually run.

Run the existing app using docs/LOCAL_SETUP.md. Check the current implementation before repeating any Day 1 assignment. Read START_HERE.md, docs/TEAM_ROLES.md, docs/WEEK.md, contracts/README.md and the examples first. Check docs/DECISIONS.md for agreed changes. Read the relevant section of docs/TECHNICAL.md before coding. Each person should explain the whole investigation in plain language.

Work on the named owner's current day only. Respect the folder list in START_HERE.md. Coordinate shared dependencies and root config with the lead. Preserve unrelated edits. If a field must change, propose one example and name affected teammates before changing it. Keep test answers, raw datasets, credentials, local_data and artifacts out of Git and AI chats. Use fictional examples for prompts. Do not push or merge without explicit approval.

Test the result. Report exact commands, observed output, untested behavior, a limitation and the next handoff. Never present a sample as measured performance or a simulated hold as an actual recovery.
