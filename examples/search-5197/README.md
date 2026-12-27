# From the initial controller to a successful pull

The two searches use seed **5197** on PullCubeTool. The five-second Kling 4.5 clip starts from development scene **8100**. Every execution linked in the table starts from a different shared development scene, **8101**. The first proposed programs in both searches used the hook. Their placement and the results differed.

[Frame before motion](../tool02K/frame.png) · [Prompt](../tool02K/prompt.txt) · [Generated example](../tool02K/clip.mp4) · [Agent's plan](../tool02K/strategy.txt)

| Search and version | Recorded episode on 8101 | Final cube distance | Successes over ten development scenes | Python package |
|---|---|---:|---:|---|
| Shared initial program | [5.00 s](initial.mp4) | 0.849 m | 0 | [Initial](../../programs/history/tool02K/00/) |
| Standard, edit 1 | [5.00 s](standard-edit-1.mp4) | 0.847 m | 0 | [Edit 1](../../programs/history/tool02A/01/) |
| With the module, edit 1 | [5.00 s](module-edit-1.mp4) | 0.855 m | 3 | [Edit 1](../../programs/history/tool02K/01/) |
| With the module, edit 2 | [5.00 s](module-edit-2.mp4) | 0.872 m | 5 | [Edit 2](../../programs/history/tool02K/02/) |
| With the module, selected edit 3 | [2.05 s](module-edit-3.mp4) | **0.575 m** | **9** | [Selected](../../programs/tool02K/) |
| Standard, selected edit 5 | [5.00 s](standard-edit-5.mp4) | 0.849 m | 5 | [Selected](../../programs/tool02A/) |

Times are simulated durations. A video can be slightly longer because of the sampling interval at the last frame. Success requires a final horizontal distance below 0.60 m. We selected this trace for inspection after observing the test results.

## What changed in edit three?

In [edit two](../../programs/history/tool02K/02/main.py), the controller estimated the crossbar using red points within 25 mm of the far edge. The [selected program](../../programs/tool02K/main.py) widened that strip to 60 mm and moved the lateral target by −40 mm. The edits were evaluated together. From the repository root, compare the code with the following command. An exit status of 1 indicates that the files differ.

~~~bash
git diff --no-index -- programs/history/tool02K/02/main.py programs/tool02K/main.py
~~~

The third edit added four successes. Three other scenes regressed on intermediate scores. The novelty archive retained this version. All subsequent proposals started from edit two. The [mutation log](../../data/public/attempts.csv) and [program scores](../../data/public/programs.csv) show these decisions. The [development outcomes](../../report/analysis/data/development.csv) include success, contact and final distance for every submitted version.

## Did the selected programs transfer?

On the 20 original test scenes, the standard program solved 11 and the program found with the module solved 13. On 100 new scenes they solved 51 and 75, respectively. Compare both outcomes below.

| Scene | Standard search | With the module |
|---|---|---|
| 255906055 | [Failure](../../transfer/examples/scene-255906055-tool02A.mp4) | [Success](../../transfer/examples/scene-255906055-tool02K.mp4) |
| 1189687567 | [Success](../../transfer/examples/scene-1189687567-tool02A.mp4) | [Failure](../../transfer/examples/scene-1189687567-tool02K.mp4) |

The other two pairs contributed −5 and +16 successes. The [full sample](../../transfer/data/pairs.csv) is the basis for the reported comparison.
