# MiniMax H3 experiments

This supplement covers the four local video conditions and their own standard-search control in RQ4. It includes the recorded programs, normalized prompts, per-scene outcomes, generation and display records, resource measurements and [the integration code](extension/README.md).

**The first-frame variant matched the local control at 31/60 on PullCubeTool.** The other three variants scored lower. Every condition scored 0/60 on PegInsertionSide.

## Verify the results offline

From the repository root, run the following commands in PowerShell or a POSIX shell with Python 3.10 or later. The verifier uses the standard library. It reads the records without executing robot programs, launching models, running the simulator or calling external services.

~~~text
python -B minimax/verify.py
python -B minimax/verify.py --json
~~~

The first command verifies [file hashes](SHA256SUMS), checks the search histories, recomputes the outcomes and prints the results. The second prints a machine-readable summary, including per-seed first-success and first-display steps. If `report/analysis/data/` is present, both commands compare the MiniMax rows with eight manuscript tables, field by field. Use `--report-data DIRECTORY` to select a different copy of those tables. The `minimax/` directory also works on its own.

## Held-out outcomes

The three seed columns show PullCubeTool successes out of 20 scenes. Δ is the change in percentage points relative to control A. The strict column counts official successes with at least one recorded tick of simultaneous tool grasp and tool–cube contact and no recorded direct robot–cube contact. Generations, displays and mean wall time cover both tasks. Time includes final evaluation.

| Condition | 3107 | 5197 | 7901 | Total | Δ (pp) | Strict | Clips | Displays | Min/search |
|:--|--:|--:|--:|--:|--:|--:|--:|--:|--:|
| A · Standard search | 11 | 7 | 13 | 31/60 | — | 28/60 | 0 | 0 | 29.40 |
| G · One video before mutation 1 | 3 | 16 | 9 | 28/60 | −5.00 | 20/60 | 6 | 6 | 33.85 |
| B · Edit a failed rollout | 6 | 11 | 13 | 30/60 | −1.67 | 30/60 | 12 | 27 | 46.58 |
| C · Start from the first frame of a failure | 9 | 10 | 12 | 31/60 | 0.00 | 30/60 | 13 | 30 | 40.06 |
| D · Revise the prompt and the program | 1 | 7 | 10 | 18/60 | −21.67 | 18/60 | 24 | 27 | 47.24 |

The experimental unit is a complete search. Each task and condition has three searches. The three finalists share the same 20 held-out scenes per task. The 60 outcomes therefore describe three programs on a common scene set. The Kling comparison used a separate control and a mandatory planning step. These data cannot isolate a generator effect or measure the effect of planning alone.

## Inspect a search

~~~text
python -B minimax/show.py minimax-edit-tool-5197
python -B minimax/show.py minimax-edit-tool-5197 --program main.py
python -B minimax/show.py minimax-edit-tool-5197 --step 2 --shown
python -B minimax/show.py minimax-startup-peg-3107 --step 0 --prompt
~~~

The first example shows how a single generation was used on attempts 2–6. The second prints the selected program. Specify `--step` to see another version. Step 0 identifies the common template. For condition G it also indexes the independent writer's prompt. `--shown` retrieves the text used to generate a displayed clip. Only D exposed that text to the coding agent alongside the generated frames. `--prompt` retrieves the normalized text submitted at the step, including proposals that were never displayed.

## What can be reproduced

- [Protocol](PROTOCOL.md) describes selection, timing, conditioning and limitations.
- [Data guide](data/README.md) links the evidence from individual simulator episodes to selected program hashes. It records how the release was derived.
- [Integration and environment](extension/README.md) explains how to assemble the study-specific source changes from a compatible GigaEvo-Robotics checkout. This is optional for the analysis.
- The two original startup images are available for [PullCubeTool](inputs/tool.png) and [PegInsertionSide](inputs/peg.png). Each image was shared by three G searches with different search seeds.

The numerical audit starts from recorded measurements. The package omits model weights, private infrastructure, account information, raw agent transcripts and full recordings. It can check recorded hashes and display relationships. It cannot establish that each omitted video decodes to those pixels or that a new model call would generate the same program.

GigaEvo-Robotics code and derived planner material retain the [upstream MIT notice](GigaEvo-Robotics-LICENSE.txt). Third-party software, model weights and the MiniMax reference guide retain their respective terms and are acquired separately.
