# Protocol for the local series

## Design and scope

The control A and rollout-editing condition B came from the first acquisition phase. Conditions C, D and G came from the second. The [first plan](configs/ab-plan.json) allowed a conditional fourth seed. Both phases completed three seeds per task and condition, 3107, 5197 and 7901. The [second plan](configs/cdg-plan.json) specifies a rotating within-block order. The `phase` and `ordinal` columns in [searches.csv](data/searches.csv) preserve acquisition order. The presentation order follows RQ4.

Each of 30 independent searches began with the same template and an isolated archive. The coding model was GPT-6.1 Sol with medium effort. The [search profile](configs/base_giga.yaml) used strict feedback, frozen knowledge and serial mutation. Each search allowed six mutation attempts. Each attempt allowed up to four local trial requests of up to three development episodes and a 1,200-second coding timeout. H3 preparation occurred outside the coding timeout.

| Task | Development | Validation | Held out |
|:--|:--|:--|:--|
| PullCubeTool-v1 | 8100–8109 | 8200–8209 | 8300–8319 |
| PegInsertionSide-v1 | 7100–7109 | 7200–7209 | 7300–7319 |

A trial could reuse an earlier evaluation. The physical episode ledger counts only new simulator executions. No-change attempts and duplicate packages consumed an attempt. Four attempts ended without a new program. The 176 children and 30 template entries each received 10 development evaluations. The archive selected a single finalist before validation. The selected program can differ from the program with the highest observed development success. The frozen package then received 10 validation and 20 held-out evaluations.

The upstream registry normally flags a second admission on the same task and protocol. Within each phase, the first search per task was unflagged. The remaining 26 held-out records document independent searches under the shared protocol. Each search has one completed held-out evaluation. The [final checks](data/final_checks.csv) retain these flags, freeze times and package identities. One held-out episode in the control for PullCubeTool at seed 5197 ended in a planner exception. It remains in the denominator as a failure.

## What the coding agent saw

All five conditions retained access to simulator evidence. For a parent with failures, the integration picked the first unsuccessful episode in the registered development order. The selected execution supplied 24 frames in six chronological sheets of four rows. On a paired display the left column showed the simulation and the right column showed the generated alternative. Frame indices and simulator times are recorded in [sampling.csv](data/sampling.csv). The labels refer to physical time. A complete failed execution spans five simulated seconds. Its 124-frame video stream at 24 fps has a duration of 124/24 seconds.

| Condition | Generation rule |
|:--|:--|
| A | No generated video. The coding session retained access to the parent program, diagnostics, actual execution evidence and local trials. |
| G | An isolated writer received the public task, the first RGB frame of the first registered scene and the MiniMax guide. H3 generated one alternative before mutation 1. The coding agent saw the frames with its ordinary context, with no mandatory plan. Attempts 2–6 followed A. |
| B | The coding session submitted a separate video prompt after its final code edit. If that child later became an eligible parent, H3 received its first failed rollout, the first frame as a separate reference and the bound prompt. |
| C | The timing and prompt binding followed B. H3 received the first RGB frame and text. The full simulator execution remained visible to the coding agent. |
| D | C plus the shown prompt and a record of earlier displays for the same parent and scene. An eligible proposed revision could be tested on a subsequent visit, with the H3 seed held fixed within that family. |

The template has no bound prompt. In B, C and D, a missing or stale binding, or a parent with no failure, meant no generated display. Seven normalized prompts were dated before the last code edit. Five attempts selected a parent with such a stale prompt. Each search used its own cache. Reusing one generation on several attempts counted once as a clip and once per display. A display counts even if the attempt produced no child.

In D, the first complete eligible observation for a displayed text defined its score. The score was the child's development wins minus its parent's development wins. Ties kept the incumbent. Up to two tests of new text were allowed per search across families. [The original revision selector](extension/cdg/revisions.py) is also used by the offline verifier. Eleven tests changed the preferred prompt three times. No later display used a winning revision. These deltas combine changes in the code and the generated evidence.

## Outcomes and resource accounting

The official PullCubeTool criterion is a terminal horizontal cube-to-base distance below 0.60 m. PegInsertionSide requires the recorded insertion depth to reach the peg half-length minus 0.015 m and the head's transverse maximum absolute displacement to stay within the hole half-width. The verifier checks both criteria against the stored terminal geometry. The strict tool-use diagnostic in the [results table](README.md#held-out-outcomes) adds recorded contact conditions.

The reported search-episode budget counts development, trial and recheck executions. Calibration and final evaluation are separate. Minutes per search include the search and its final evaluation. GPU energy is a trapezoidal integral of adjacent board-power samples over intervals of up to 30 seconds with both readings present, divided by 3,600 to obtain Wh. The JSON report includes time coverage. This measure excludes the rest of the host and remote model inference.

Search identifiers were visible in the coding agent's own working-directory references in the second phase. A retrospective path review traced the flagged references to the corresponding mutation. The design therefore does not establish complete blinding. The small number of searches, shared scenes and sequential acquisition limit interpretation of differences between conditions.
