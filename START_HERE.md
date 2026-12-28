# FreezeFrame | Team kickoff

Read the [PRD](docs/PRD.md) first. Explain why the 09:05 simulation can start before the 09:08 alert. Open the [SRS](docs/SRS.md) and find the acceptance test for your assignment.

Read [team responsibilities](docs/TEAM_ROLES.md). Then open docs/WEEK.md and copy your prompt from docs/START_PROMPTS.md. Follow [local setup](docs/LOCAL_SETUP.md) to run the existing sample first. Treat completed Day 1 tasks as checks. Build on the existing files.

## Resume or switch assistants

Open [the handoff index](docs/STATUS.md). Read your own log and the latest evidence from anyone you depend on. Copy the resume prompt there when changing tools.

## First 15 minutes

1. Lead shares one commit with the whole team. Everyone starts from that commit on their own branch. Use the same repository layout in separate local copies. Each AI session needs the files and your name and day.
2. Open contracts/transfers.csv together. Explain who paid whom. At 09:04 a complaint exists. At 09:08 B forwards money to C. Only at 09:10 can you show C paying A. Rewind and check the later transfer disappears.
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

Each owner adds a dated entry to their own file under docs/handoffs/ using the [template](docs/STATUS.md). Include one command, screenshot or result the next person can verify. Review the combined build for 15 minutes. Record agreed changes in docs/DECISIONS.md, update the affected example and tell everyone to pull. Chat is for quick discussion. The latest agreed files are the shared record.
