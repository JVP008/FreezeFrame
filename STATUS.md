# Team handoffs

Open your name at the start of a session. Read the latest entry from anyone whose work you need. **Each owner writes only their own file.** This page is an index for the shared team-workspace branch. Each code branch stays separate.

| Owner | Scope | Read updates from | Pass results to |
|---|---|---|---|
| [Pranay](handoffs/Pranay.md) | Backend, replay and integration | Charu and Jayesh | Vedant and Anuja |
| [Vedant](handoffs/Vedant.md) | Investigation dashboard | Pranay and Jayesh | Anuja |
| [Jayesh](handoffs/Jayesh.md) | Detection and ranking | Charu | Pranay and Anuja |
| [Charu](handoffs/Charu.md) | Data and simulation | Pranay for input fields | Jayesh and Anuja |
| [Anuja](handoffs/Anuja.md) | Independent evaluation and testing | Pranay, Vedant, Jayesh and Charu | The owner of each failed check |

Use the [worktree setup](README.md) before editing. Never merge team-workspace into a code branch.

## How to leave work for the next session

1. Identify the owner by name. Lead means Pranay. Read the latest entry in the team-workspace worktree and compare it with the current code and Git status. If another branch contains a needed change, record its link or commit. Local notes become visible to teammates only after pushing team-workspace.
2. Before stopping, switching agents, or handing off a blocker, add a dated entry at the top of your file under **Session log**. Preserve earlier entries. Keep the log on team-workspace. Include the code branch and tested SHA so reviewers can locate the change. Update the current entry if your results change before committing.
3. Give the receiver a specific action. They confirm it in their own log with the commit or branch tested. Only mark a handoff accepted after that confirmation. Keep shared contract decisions in [DECISIONS.md](DECISIONS.md).
4. If the task is read-only, give the owner a paste-ready entry in chat. Keep secrets, machine-specific paths, private messages, answer keys and raw datasets out of handoffs.

## Copy this entry

```md
### YYYY-MM-DD HH:MM UTC · Day N · In progress / Blocked / Ready for review / Accepted

- **Branch and starting commit** — branch, short SHA, any uncommitted work
- **Goal** — requirement or acceptance test ID and the intended result
- **Changed** — files, behavior and decisions the next person needs
- **Checked** — exact command or steps, actual result, failures and untested scope
- **Blocked** — what is missing and who can help, or none
- **Next action** — first concrete step, expected result and named receiver
```

Use [SRS acceptance tests](https://github.com/JVP008/FreezeFrame/blob/main/docs/SRS.md) as references. A partial check can support a test without completing it. Record failed attempts when they help the next person avoid repeating them.

## Resume with any coding assistant

```text
I am [name] on FreezeFrame, Day [number]. Read AGENTS.md on the code branch, then STATUS.md in the team-workspace worktree,
my latest handoff and relevant teammate updates. Compare them with git status,
the current branch and the code. Tell me what is verified, what remains and
the first step. Work on my assigned task. Before stopping, update only my
handoff log with the result, checks, blockers and next action. Show me the
file path. Do not push or merge without my approval.
```
