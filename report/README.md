# Evidence for the manuscript

[Read the paper](GigaEvo-Video-Guidance.pdf) · [Open the LaTeX entry point](latex/main.tex) · [Bibliography](latex/references.bib) · [Recorded results](analysis/results.json)

## Questions and evidence

| Question | Unit of comparison | Paper | Source records |
|---|---|---|---|
| RQ1. Can one demonstration and a plan improve early search? | First submitted program and best submitted program at 108 simulator episodes | 5.1, Figures 3–4, Tables 1 and 5 | [Progress](../data/public/progress.csv), [edits](../data/public/attempts.csv), [seed 5197](../examples/search-5197/README.md) |
| RQ2. Does the difference remain at six attempts? | Three pairs of searches per task, 20 test scenes per selected program | 5.2, Tables 1, 2, 8 and 9 | [Selection](../src/finalize.py), [final episodes](../data/public/final_episodes.csv), [prespecified comparison](../data/results/summary.json), [interruption](../docs/RECOVERY.md) |
| RQ3. How sensitive are the results to the configuration? | Six fixed programs on the same 100 additional PullCubeTool scenes | 5.3, Figures 5–7, Table 6 | [Scene order in Figure 5](analysis/scene_order.csv), [episodes](../transfer/data/episodes.csv), [paired records](../transfer/data/pairs.csv), [scene-level counts](../transfer/data/scenes.csv) |
| RQ4. Does the gain transfer to local video generation? | Four procedures with a separate control | 5.4 and 9.4 | [Supplement](../minimax/README.md), [recordings](../examples/minimax/README.md), [additional details](LOCAL.md) |

The comparison starts from the same upstream GigaEvo-Robotics tree. [Source setup](../setup/checkout.sh) pins the repositories. The [prompt writer](../src/startup.py), [generation request](../src/kling.py) and [first editing session](../src/stage.py) implement the intervention. The [initial program](../programs/history/tool02K/00/), task descriptions and [saved search plans](../configs/plan.json) provide its inputs. The search has access to frame samples of a generated example only at the first mutation in the main comparison.

## What the archive can verify

Run `python -B report/verify.py` from the repository root. This command checks the archived records without executing the robot programs. It compares all 840 primary development records, 360 primary validation and test records and 600 follow-up episodes with the corresponding paper rows. The [local verifier](../minimax/verify.py) checks the secondary study independently. [Failure checks](failures.py) cover contact, falls and peg entry.

[Reproduction code](analysis/reproduce.py) reads the [originally extracted CSV data](analysis/data/), reconstructs the budgets and recomputes 20,000 paired bootstrap resamples. Each resample carries all six outcomes on a scene together. It checks [the plotted values and numerical table rows](analysis/displays.py) against the typeset inputs. Tables 3 and 4 describe the experimental protocol and information access. A separate [transfer test](../transfer/test_transfer.py) checks the distribution by enumerating the possible sums with their integer multiplicities.

- [Main study](../data/public/README.md) contains the original public records, coding-session information and budget definitions. The `startup` token in the analysis is the machine-readable name of the one-video condition.
- [Figure index](frames.csv) matches each of the 39 embedded frames and initial images to a frame, a companion file and a SHA-256 digest. Frame indices start at zero. The initial PNG has no video index. Figure 4 and Figure 5 use the vector source files [curve.tex](latex/figures/curve.tex) and [scene-map.tex](latex/figures/scene-map.tex).
- [Original and released Kling hashes](../data/verification/kling.json) distinguish the raw response from the public silent MP4. Their video packets match. The [development record](analysis/data/frames.csv) preserves the raw recording hashes. [Local video manifest](../examples/minimax/sources.csv) distinguishes the original files from compressed viewing copies. The paper uses frames extracted from the originals. [Local frame hashes](../examples/minimax/paper-frames.csv) identify those exact images.
- [Technical pilots](analysis/data/pilot_searches.csv) and [stacking checks](analysis/data/warmup.csv) are outside the primary and secondary comparisons. The [extraction ledger](analysis/data/provenance.csv) records the source table digests. The original acquisition workspace is unnecessary for offline verification.

## Build the paper

The source includes all illustrations, table rows, bibliography and the ICML-style preprint files. Open [main.tex](latex/main.tex) in the `latex` directory. Tectonic with its TeX bundle is the tested build tool. It may download packages on its first run.

~~~bash
cd report/latex
tectonic main.tex
~~~

With the complete bundle already cached, run `tectonic -C main.tex`. The result is `main.pdf`. PDF metadata such as build time may vary. The manuscript, the offline verification and the replay tools work independently.
