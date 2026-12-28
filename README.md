# FreezeFrame | FT-04

MoneyMule investigation prototype. Follow money through a transaction network, inspect the evidence behind an alert and compare simulated hold times.

**[Start here](START_HERE.md)** to join the team. **[Run the sample app](docs/LOCAL_SETUP.md)** with Python 3.13 and Node.js 26. The Next.js graph reads a single synthetic case from FastAPI and DuckDB.

| Team guide | What to do |
| --- | --- |
| [Product requirements (PRD)](docs/PRD.md) | Understand the investigator, the four-minute comparison and what sets the demo apart. |
| [Software requirements (SRS)](docs/SRS.md) | Find the behavior, interfaces and acceptance tests for your task. |
| [Responsibilities](docs/TEAM_ROLES.md) | Find your folders, first handoff and completion criteria. |
| [Seven-day plan](docs/WEEK.md) | Pick today's task under your name. |
| [Starter prompts](docs/START_PROMPTS.md) | Copy your section into your coding assistant. |
| [Technical guide](docs/TECHNICAL.md) | Check how the graph, ranking, replay and evaluation fit together. |
| [Data and API contracts](contracts/README.md) | Compare the [CSV](contracts/transfers.csv) and [case response](contracts/case.json). |
| [Status](docs/STATUS.md) and [decisions](docs/DECISIONS.md) | Open individual handoffs and record shared decisions. |

## First shared check

Find T06 in both example files. The graph should show B paying C INR 6,000 at 09:08 UTC. The return payment at 09:10 must remain hidden at this point.

Follow the [collaboration rules](Rules!!!). Create your own branch from the agreed starting commit. Avoid simultaneous agent edits to the same file and use pull requests for main.
