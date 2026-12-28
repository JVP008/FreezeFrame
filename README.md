# FreezeFrame | Team kickoff


**This branch holds team notes only. Never merge it into main or a feature branch.** It has the same visibility as the repository. Keep credentials, personal information, raw datasets and hidden evaluation answers out of it.

| I want to… | Open |
|---|---|
| Understand my role and today's work | [Roles](TEAM_ROLES.md) and [weekly tasks](WEEK.md) |
| Start with a coding assistant | [Starter prompts](START_PROMPTS.md) |
| Resume a session or pass work to someone else | [Handoff index and template](STATUS.md) |
| Understand a design or decision | [Technical guide](TECHNICAL.md) and [decisions](DECISIONS.md) |
| Run the app or check requirements | [Code repository](https://github.com/JVP008/FreezeFrame/tree/main) · [PRD](https://github.com/JVP008/FreezeFrame/blob/main/docs/PRD.md) · [SRS](https://github.com/JVP008/FreezeFrame/blob/main/docs/SRS.md) |

## Work on code and notes together

Run these from the root of your code checkout. The sibling folder is a separate Git worktree. Your code branch stays active. If you already have a worktree for team-workspace, use its existing path from `git worktree list`.

```sh
git fetch origin team-workspace:refs/remotes/origin/team-workspace
git worktree list
# First setup only, when the local team-workspace branch does not exist
git worktree add --track -b team-workspace ../FreezeFrame-team-workspace origin/team-workspace
```

If the local branch already exists without a worktree, use `git worktree add ../FreezeFrame-team-workspace team-workspace` instead. Before each session, check that the notes checkout is clean and run `git -C ../FreezeFrame-team-workspace pull --ff-only origin team-workspace`. Keep local changes if this fails. Compare the histories before continuing.

## Share an update

Edit only your file in handoffs/ using the [entry template](STATUS.md). Run the example below from the **notes** folder after reviewing the changes and obtaining permission to publish. Replace Vedant with your own name. The code has its own commit and pull request.

```sh
git branch --show-current
# Proceed only on team-workspace
git add -- handoffs/Vedant.md
git diff --cached
git commit -m "Record Vedant's dashboard checks and next action"
git pull --rebase origin team-workspace
git push origin HEAD:team-workspace
```

If a teammate pushes first, fetch and rebase your unpublished note on the latest team-workspace before retrying. Stop on conflicts and preserve both entries. Never force push. In a code pull request, link to the handoff at its published notes commit.

## First 15 minutes


1. Lead shares one commit with the whole team. Everyone starts from that commit on their own branch. Use the same repository layout in separate local copies. Each AI session needs the files and your name and day.
2. In the code checkout open contracts/transfers.csv together. Explain who paid whom. At 09:04 a complaint exists. At 09:08 B forwards money to C. Only at 09:10 can you show C paying A. Rewind and check the later transfer disappears.
3. Agree that T06 must show B to C, INR 6,000 at 09:08 UTC. Compare the sample JSON against the CSV. Each person explains how their part could get this wrong.
4. Work in parallel. Use the sample if a dependency is late. Label it clearly. The live demo must also work with a fresh file.

## Ownership

- **Lead** owns api/app, api/storage, api/replay, contracts.
- **Vedant** owns web/app, web/components, web/lib.
- **Jayesh** owns api/detection, api/model.
- **Charu** owns data_tools.
- **Anuja** owns evaluation, tests, docs/demo.

Charu supplies clean inputs to Jayesh and the lead. Jayesh returns ranked evidence to the lead. The lead serves it to Vedant. Anuja checks the full journey against independent answers and sends failures to the responsible owner. Each owner writes their own module tests. Anuja owns cross-module checks and final scoring. Charu verifies the counts.

## Daily close

Each owner adds a dated entry to their own file under handoffs/ using the [template](STATUS.md). Include one command, screenshot or result the next person can verify. Review the combined build for 15 minutes. Record agreed changes in DECISIONS.md, update the affected example and tell everyone to pull. Chat is for quick discussion. The latest agreed files are the shared record.
