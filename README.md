# Can One Generated Video Guide Evolutionary Robot Programming?

**Nikita Protopopov**

[Paper (PDF)](report/GigaEvo-Video-Guidance.pdf) · [Download PDF](https://raw.githubusercontent.com/booblblood-dev/GigaEvo-Video-Guidance/main/report/GigaEvo-Video-Guidance.pdf) · [LaTeX](report/latex/main.tex) · [Evidence by research question](report/README.md)

We compare standard [GigaEvo-Robotics](https://arxiv.org/abs/2612.02290v2) with the same search given **one generated demonstration before the first mutation**. The initial controller stops above the table. A five-second Kling 4.5 clip shows a possible interaction before the robot has performed one. The coding agent inspects the clip, records a preliminary plan, then opens the code and simulator feedback in the same session. Only ManiSkill executions determine success.

![One demonstration before the first edit and the shared search loop](report/pipeline.png)

## Main comparison

| PullCubeTool | Standard search | With the module | Change |
|---|---:|---:|---:|
| First edit, development | 0/30 | 10/30 | +33.33 pp |
| Best by 108 simulator episodes, development | 13/30 | 17/30 | +13.33 pp |
| Selected programs, original test | 21/60 (35.00%) | 28/60 (46.67%) | **+11.67 pp** |
| Same programs, 100 new scenes | 122/300 (40.67%) | 157/300 (52.33%) | **+11.67 pp** |
| New scenes, strict tool use | 114/300 | 145/300 | +10.33 pp |

Each of three pairs of searches produced one selected program per condition. Three programs ran on the same 20 test scenes and then on the same 100 new scenes. The latter evaluation covers **600 episodes with six fixed programs**. The differences by search seed were −5, +24 and +16 points on the new scenes. The paired 95% bootstrap interval of +5.67 to +18.00 points measures uncertainty over scenes for those programs.

On **PegInsertionSide**, each condition scored 0/60. The prespecified average across the two tasks rose from 17.50% to 23.33% (+5.83 points). Across five uninterrupted pairs, mean elapsed time including final evaluation rose from 29.89 to 33.56 minutes with equal task weights. Generating the video cost $0.33 per search, excluding the coding agent and compute.

The ablation removes the whole module. It changes access to the demonstration, the preliminary plan and the timing of access to the code. A planning-only condition would be needed to isolate the contribution of the frames.

## Inspect the evidence

- [Seed 5197](examples/search-5197/README.md) follows the initial program through the first three edits with the module and compares the two selected programs. The [input](examples/tool02K/frame.png), [prompt](examples/tool02K/prompt.txt), [video](examples/tool02K/clip.mp4) and [plan](examples/tool02K/strategy.txt) are separate files.
- [Original test recordings](docs/Rollouts.html) and [new-scene recordings](transfer/Rollouts.html) pair successes and failures. Open the HTML files locally after extracting the complete repository. The [overview](docs/Results.html) and [generated clips](docs/Kling.html) work offline.
- [Search configuration](configs/plan.json), [registration](data/preregistration.json), [search logs](data/public/README.md), [programs and history](programs/), [follow-up protocol](transfer/protocol.json) and [all 600 new outcomes](transfer/data/episodes.csv) document the main comparison.
- [Supplementary local generation study](minimax/README.md) answers RQ4. None of the four variants improved on its own control under the official criterion. Differences in the planning procedure and controls preclude a direct ranking of generators.

## Verify the archived results

Run from the root of the extracted repository with Python 3.11 or newer. The main verification command uses the standard library and requires no network, credentials, GPU or simulator. Leave Python assertions enabled. Use `python3` on Ubuntu.

~~~bash
python -B report/verify.py
~~~

The verifier checks the selected programs and records, links the paper inputs to the episode logs, recomputes the statistics, regenerates the seven numerical tables and two plots in a temporary directory, and compares them with the paper. It also checks the supplementary study and the hashes of all 39 paper images. To retain a separate numerical build, supply a new directory to `python -B report/analysis/reproduce.py --out reproduced`.

### Additional tests

These seven tests need only Python. The broker tests use synthetic requests.

~~~bash
python -B checks/test_broker.py
python -B transfer/test_transfer.py
~~~

The seven statistical tests also import Pillow through the original data exporter. Use the project's Python after setup, or run `python -B checks/test_statistics.py` in an environment with Pillow. The pinned project version is `pillow==13.0.0`.

~~~bash
"$HOME/projects/GigaEvo-Robotics/maniskill/bin/python" -B checks/test_statistics.py
~~~

## Search settings

| Task | Development | Validation | Held out |
|---|---|---|---|
| PullCubeTool-v1 | 8100–8109 | 8200–8209 | 8300–8319 |
| PegInsertionSide-v1 | 7100–7109 | 7200–7209 | 7300–7319 |

The suffixes `01`, `02` and `03` denote seeds 3107, 5197 and 7901. `A` denotes standard search and `K` denotes the search with the module. Each run has six mutation attempts, with GPT-6.1 Sol at medium reasoning effort, 1,200 seconds per editing session and up to four trial calls of one to three scenes per session. The [protocol](PROTOCOL.md) reserved a separate range for trials. All 266 trial evaluations in the [executed ledger](data/public/evaluations.csv) used development scenes. No trials used validation or test scenes.

A [quota interruption](docs/RECOVERY.md) split the fifth attempt in `tool03K` across two sessions, each with four calls. The selected program came from edit four. Both runs in that pair enter the main success comparison and are omitted from the uninterrupted time comparison.

## Replay the selected programs

For a fresh Linux installation, use Ubuntu 24.04 x86-64 or WSL2 as a non-root user. Follow the [system prerequisites and pinned environment instructions](setup/INSTALL.md) first. Setup downloads the upstream code and packages. It expects a fresh `$HOME/projects/GigaEvo-Robotics/repo` path. For an existing installation, use the verification commands in the installation guide.

~~~bash
bash setup/checkout.sh
bash setup/install-tools.sh
bash setup/install-env.sh
bash setup/install-env.sh --check
~~~

Replay the two selected programs from seed 5197 on development scene 8101. The last command checks all 12 selected programs on their first development scene.

~~~bash
MS="$HOME/projects/GigaEvo-Robotics/maniskill/bin/python"
RESULT="$(mktemp -d)"
"$MS" -B analysis/replay.py --run tool02A --scene 8101 --out "$RESULT/standard"
"$MS" -B analysis/replay.py --run tool02K --scene 8101 --out "$RESULT/module"
"$MS" -B analysis/check_replays.py --out "$RESULT/all"
~~~

The replay commands use fresh output directories. They require no language model or video generator. [Prior replay checks](data/verification/replays_clean.json) and [instructions for the 100 additional scenes](transfer/README.md) are included.

## Repeating the search

A new model-assisted search requires external services and may incur charges. Follow the [replication guide](setup/REPLICATION.md) in a separate workspace. New generations and edits can differ. This repository contains the study code and pins the [upstream source](https://github.com/CognitiveAISystems/GigaEvo-Robotics) through [checkout.sh](setup/checkout.sh). The [distribution record](data/verification/distribution.json) documents the two portability changes to the registered files. No credentials or model weights are included. Shared upstream code retains the [GigaEvo-Robotics license](setup/GigaEvo-Robotics-LICENSE.txt).
