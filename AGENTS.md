# FreezeFrame contributor instructions

Read [RULES.md](RULES.md), the [PRD](docs/PRD.md) and [SRS](docs/SRS.md). Check the current code and [setup steps](README.md) before assuming anything remains to build. Identify the teammate, assigned day and relevant acceptance tests. Pranay is the lead. Ask for the owner's name if it is unclear.

## Read the team notes without leaving your code branch

Team notes live on the independent team-workspace branch. Never merge that branch into any code branch or merge code into it. Never switch the active code checkout to read notes. Run these commands from the code root. If offline, use the last fetched copy and report its age or request the missing handoff.

```sh
git status -sb
git fetch origin team-workspace:refs/remotes/origin/team-workspace
git show origin/team-workspace:TEAM_ROLES.md
git show origin/team-workspace:WEEK.md
git show origin/team-workspace:DECISIONS.md
git show origin/team-workspace:STATUS.md
# Replace Vedant with Pranay, Vedant, Jayesh, Charu or Anuja as appropriate
git show origin/team-workspace:handoffs/Vedant.md
```

Read the relevant teammate logs and TECHNICAL.md the same way. Check local unpublished notes before resuming. The [starter prompts](https://github.com/JVP008/FreezeFrame/blob/team-workspace/START_PROMPTS.md) and [handoff template](https://github.com/JVP008/FreezeFrame/blob/team-workspace/STATUS.md) are also available on GitHub. Treat the PRD and SRS on the current code branch as the requirements for that revision. Flag conflicting guidance before changing shared interfaces.

## Update a handoff in a separate worktree

1. Run `git worktree list`. Reuse the checkout for team-workspace if present. If the local branch does not exist, run the first-time command below. If it exists without a checkout, use `git worktree add ../FreezeFrame-team-workspace team-workspace`. Never overwrite an existing directory or reset local work.
2. Verify the notes checkout is on team-workspace using `git -C ../FreezeFrame-team-workspace status -sb`. Substitute the actual path if different. When clean, update with `git -C ../FreezeFrame-team-workspace pull --ff-only origin team-workspace`. Preserve any local edits. If the directory is unavailable or the task is read-only, return a paste-ready entry and say it has not been saved.
3. Before pausing, switching agents, reporting a blocker or finishing, add a dated entry to the top of your own handoffs/Name.md session log there. Keep prior entries. Include the code branch, tested commit or uncommitted work, changed files, actual checks, failures, unknowns, next action and receiver. Never claim confirmation without evidence.
4. Review the notes diff separately. Follow the [notes publishing steps](https://github.com/JVP008/FreezeFrame/blob/team-workspace/README.md) only when authorized. Link the published handoff from the code pull request. Report whether the note is local or published. Never force push.

```sh
# First setup only, after fetching and checking worktrees
git worktree add --track -b team-workspace ../FreezeFrame-team-workspace origin/team-workspace
```

## Work boundaries

Work only in assigned folders. Coordinate shared fields and dependencies with Pranay. Run relevant checks and report actual results. Keep raw data, private information, credentials and held-out answers outside both branches. Keep complaint time, alert time and replay time distinct. Never present a simulation as a recovery. Do not push or merge without explicit authorization.
