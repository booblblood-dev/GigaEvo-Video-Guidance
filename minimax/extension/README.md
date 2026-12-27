# Study-specific search integration

[Prepare a source overlay](../prepare.py) to inspect how these changes fit into GigaEvo-Robotics. The numerical audit in [verify.py](../verify.py) requires only the released files.

## Assemble an overlay without running models

Use Python 3.10 or later. Supply an existing copy of [GigaEvo-Robotics at a17e222](https://github.com/CognitiveAISystems/GigaEvo-Robotics/tree/a17e222944011e20b37cdd7582ddb680a3fd27e1) in the directory `GigaEvo-Robotics` or substitute the appropriate path. The original research checkout included the [pinned GigaEvo Core](https://github.com/FusionBrainLab/gigaevo-core/tree/2fccecc62481b4b9c5d4be9b2f1a6d2cf84769e4) and had tree ID `a4892570d89c844f0f46d1aff04f50b15b3f08a0`. Overlay assembly uses only the files named in [upstream.json](../configs/upstream.json).

~~~text
python -B minimax/prepare.py --source GigaEvo-Robotics --run minimax-edit-tool-5197 --out overlay-B
python -B minimax/prepare.py --source GigaEvo-Robotics --run minimax-joint-peg-3107 --out overlay-D
~~~

Choose any full run key from [searches.csv](../data/searches.csv) and a new destination outside the source checkout. The script reads the input checkout, validates the relevant source hashes, copies the required files into the new directory and applies the task, rendering, mutation and serial-coordinator changes there. It compiles Python source without executing the upstream implementation. The destination contains `settings.json`, the changed files under `repo/` and a SHA-256 list in `overlay.json`. This partial source tree is intended for inspection and integration into a separate prepared clone.

Condition G additionally requires the external [MiniMax Ref2VA English guide](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/skills/h3-prompt-writing/references/ref-en.txt). The link may change over time. The writer checks SHA-256 `1e574f356716ad55612247ffb7bbccbcdb484ad96599d63c7dca1af186b1fab7` over the original bytes. The guide is excluded from this distribution. Given the matching file, use the following command.

~~~text
python -B minimax/prepare.py --source GigaEvo-Robotics --run minimax-startup-tool-3107 --guide ref-en.txt --out overlay-G
~~~

## Code map

| Component | Files |
|:--|:--|
| Real execution sheets, parent eligibility, cache, prompt binding | [A/B](ab/imagination.py) and [C/D/G](cdg/imagination.py) |
| Mutation hooks, sidecar exclusion and attempt accounting | [A/B](ab/attach.py) and [C/D/G](cdg/attach.py) |
| Prompt format and normalization | [Video plus image](ab/h3_prompt.py) and [image only](cdg/h3_prompt.py) |
| Local H3 driver | [B](ab/h3_generate.py) and [C/D/G](cdg/h3_generate.py) |
| Independent writer and revision policy | [G writer](cdg/startup.py) and [D revision selector](cdg/revisions.py) |
| Shared search settings, synchronized rendering and task registration | [Profile](profile_giga.py), [rendering](render_sync.py), [PullCubeTool](task_setup.py) |

The [historical Git blob prefixes](../configs/overlays.json) come from each recorded patch. Assembly checks the expected file set and compares the regenerated files with those prefixes, with two deliberate exceptions. The released H3 drivers require an explicit `--runtime` directory. The render installer guards a disposable destination via the environment variable `L`. Both changes remove machine-specific path defaults. The profile loads PyYAML only for operations that need it. C/D/G hook installation copies the external guide only for G, the only condition that read it. The shared replacement helper omits machine-specific transport, account and clock adaptations.

The archived drivers used [ComfyUI v0.49.0](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.49.0) and [MiniMax H3 Base Ref2VA weights](https://huggingface.co/Comfy-Org/MiniMax-H3). Their [hash list](../configs/h3_weights.sha256) gives paths relative to the runtime root, which also held the H3 Python environment in `videoenv/`. The integration reads that root from `IMAG_H3_RUNTIME`. Each generation used 960 × 544 pixels, 124 output frames, 24 fps, 12 sampling steps, `res_multistep`, a simple scheduler, denoise 1.0, native reference weight 0.999 and no LoRA. The driver validates conditioning at the diffusion-model boundary. The recorded generator seeds may exceed JavaScript's exact integer range. Read them as strings or Python integers.

## Scope of replication

The [first](../configs/ab-environment.json) and [second](../configs/cdg-environment.json) environment records identify the original host, software and package inventories. A fresh search would additionally require the complete Linux runtime with the pinned core, ManiSkill assets, isolated worker and coordinator, model access, the compatible H3 runtime and independent evaluation registry. The profile builder controls the resolved settings and the mutation hook requires a matching runtime admission. This supplement does not provision or launch those services. The included records support offline numerical reproduction, inspection of the generated code and reconstruction of the study-specific source changes.
