# Paste the block under your name into your IDE agent

For a new session on existing work use the [resume prompt](STATUS.md). On later days replace the Day 1 task with your line from WEEK.md and give the current day.

## Lead

```text
I am Pranay on FreezeFrame, Day 1. Read AGENTS.md on the code branch. Use its worktree setup. In the team-workspace worktree read STATUS.md, handoffs/Pranay.md and relevant teammate updates before editing. Before stopping, add a dated entry in the team-workspace worktree to handoffs/Pranay.md using the template, even if blocked. Preserve previous entries and show me the path. In the code checkout read README.md, docs/PRD.md, docs/SRS.md and both contracts examples. In team-workspace read TEAM_ROLES.md, WEEK.md, DECISIONS.md and relevant sections of TECHNICAL.md. Explain our investigator's goal, my input, my output and who depends on it in four lines. Name the relevant SRS test ID. Inspect existing files first. Verify any existing deliverable before adding missing work.
Work in api/app, api/storage, api/replay, contracts. Serve contracts/case.json through GET /api/v1/runs/demo/cases/case-01 with the matching as_of and method. Reject an unsupported snapshot clearly. Test the response and send Vedant a working request.
Keep it small enough for two hours. Build and run the smallest useful check. Flag shared changes before making them. Do not push. Finish with files changed, how I can verify the result, what failed or remains, and a short message to the next teammate. Ask me one question to check I understand the result.
```

## Vedant

```text
I am Vedant on FreezeFrame, Day 1. Read AGENTS.md on the code branch. Use its worktree setup. In the team-workspace worktree read STATUS.md, handoffs/Vedant.md and relevant teammate updates before editing. Before stopping, add a dated entry in the team-workspace worktree to handoffs/Vedant.md using the template, even if blocked. Preserve previous entries and show me the path. In the code checkout read README.md, docs/PRD.md, docs/SRS.md and both contracts examples. In team-workspace read TEAM_ROLES.md, WEEK.md, DECISIONS.md and relevant sections of TECHNICAL.md. Explain our investigator's goal, my input, my output and who depends on it in four lines. Name the relevant SRS test ID. Inspect existing files first. Verify any existing deliverable before adding missing work.
Work in web/app, web/components, web/lib. Render contracts/case.json in Next.js with Cytoscape.js. Clicking T06 should show B to C, INR 6,000 and 09:08 UTC. Keep sample mode visible. Connect the matching API when ready. Give Anuja exact click steps.
Keep it small enough for two hours. Build and run the smallest useful check. Flag shared changes before making them. Do not push. Finish with files changed, how I can verify the result, what failed or remains, and a short message to the next teammate. Ask me one question to check I understand the result.
```

## Jayesh

```text
I am Jayesh on FreezeFrame, Day 1. Read AGENTS.md on the code branch. Use its worktree setup. In the team-workspace worktree read STATUS.md, handoffs/Jayesh.md and relevant teammate updates before editing. Before stopping, add a dated entry in the team-workspace worktree to handoffs/Jayesh.md using the template, even if blocked. Preserve previous entries and show me the path. In the code checkout read README.md, docs/PRD.md, docs/SRS.md and both contracts examples. In team-workspace read TEAM_ROLES.md, WEEK.md, DECISIONS.md and relevant sections of TECHNICAL.md. Explain our investigator's goal, my input, my output and who depends on it in four lines. Name the relevant SRS test ID. Inspect existing files first. Verify any existing deliverable before adding missing work.
Work in api/detection, api/model. Read contracts/transfers.csv. Implement a small ordered path check using both timestamps. Test no B-to-C relay at 09:04, relay at 09:08 and loop only at 09:10. Give the lead IDs and reasons. Explain one innocent lookalike.
Keep it small enough for two hours. Build and run the smallest useful check. Flag shared changes before making them. Do not push. Finish with files changed, how I can verify the result, what failed or remains, and a short message to the next teammate. Ask me one question to check I understand the result.
```

## Charu

```text
I am Charu on FreezeFrame, Day 1. Read AGENTS.md on the code branch. Use its worktree setup. In the team-workspace worktree read STATUS.md, handoffs/Charu.md and relevant teammate updates before editing. Before stopping, add a dated entry in the team-workspace worktree to handoffs/Charu.md using the template, even if blocked. Preserve previous entries and show me the path. In the code checkout read README.md, docs/PRD.md, docs/SRS.md and both contracts examples. In team-workspace read TEAM_ROLES.md, WEEK.md, DECISIONS.md and relevant sections of TECHNICAL.md. Explain our investigator's goal, my input, my output and who depends on it in four lines. Name the relevant SRS test ID. Inspect existing files first. Verify any existing deliverable before adding missing work.
Work in data_tools. Create a reproducible legitimate merchant CSV beside a separate relay example in data_tools. Validate both and give the lead and Jayesh the inputs. Check IBM HI-Small availability and document verified header details or an access blocker. Keep answers separate.
Keep it small enough for two hours. Build and run the smallest useful check. Flag shared changes before making them. Do not push. Finish with files changed, how I can verify the result, what failed or remains, and a short message to the next teammate. Ask me one question to check I understand the result.
```

## Anuja

```text
I am Anuja on FreezeFrame, Day 1. Read AGENTS.md on the code branch. Use its worktree setup. In the team-workspace worktree read STATUS.md, handoffs/Anuja.md and relevant teammate updates before editing. Before stopping, add a dated entry in the team-workspace worktree to handoffs/Anuja.md using the template, even if blocked. Preserve previous entries and show me the path. In the code checkout read README.md, docs/PRD.md, docs/SRS.md and both contracts examples. In team-workspace read TEAM_ROLES.md, WEEK.md, DECISIONS.md and relevant sections of TECHNICAL.md. Explain our investigator's goal, my input, my output and who depends on it in four lines. Name the relevant SRS test ID. Inspect existing files first. Verify any existing deliverable before adding missing work.
Work in evaluation, tests, docs/demo. Use the CSV and opening balances to calculate B balances at 09:05 and 09:09 independently. Write timeline checks and T06 click expectations before opening the UI. Send them to the lead and Vedant. Mark unavailable checks pending.
Keep it small enough for two hours. Build and run the smallest useful check. Flag shared changes before making them. Do not push. Finish with files changed, how I can verify the result, what failed or remains, and a short message to the next teammate. Ask me one question to check I understand the result.
```
