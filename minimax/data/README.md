# Released records and provenance

The join key is `run`. For example, `minimax-edit-tool-5197` is local condition B, PullCubeTool, seed 5197. A historical short ID such as `tool02A` is meaningful only within its own series. Use the full key when combining data with the Kling experiments. In the [per-search settings](../configs/searches.json) each full key maps to its historical ID, acquisition phase, configuration and scene splits.

## Following the evidence

| File | Unit and keys | Contents |
|:--|:--|:--|
| [searches.csv](searches.csv) | 30 searches, `run` | Task, seed, phase order, selected step, scores, program digest and wall seconds |
| [mutations.csv](mutations.csv) | 180 attempts, `run, step` | Parent step, status, acceptance gate, gained and lost scenes, trials and prompt binding |
| [programs.csv](programs.csv) | 206 programs, `run, step` | Template at step 0, child packages, admission, archive membership and selection |
| [packages.jsonl](packages.jsonl) | 177 unique packages, `sha256` | Original UTF-8 package contents, including one shared template, stored as data |
| [episodes.csv](episodes.csv) | 4,911 physical executions, `run, request, scene` | Stage, candidate digest, success, terminal geometry, contact counts, initial RGB and rollout hashes |
| [trials.csv](trials.csv) | 710 trial requests | Requested indices, actual new episode count, status and package digest. One refused request has no call number. |
| [final_checks.csv](final_checks.csv) | 60 evaluations, `run, split` | Frozen manifest, selected package, evaluation time, result digest and shared-task admission flag |
| [prompts.jsonl](prompts.jsonl) | 111 normalized texts, `run, step` | Binding state, source role, normalized text and digest. Writer prompts use step 0. |
| [writers.csv](writers.csv) | 6 startup calls | Prompt, task description, reference, input image and request digests |
| [exposures.csv](exposures.csv) | 180 attempts, `run, step` | First failure, source recording, input picture, displayed generation and reuse status |
| [clips.csv](clips.csv) | 55 generations, `run, key` | First display, use count, conditioning inputs, seed, model settings, original output and driver digests |
| [revisions.csv](revisions.csv) | 27 D displays, `run, step` | Prompt family, scores, proposals, pending text and incumbent before and after the observed outcome |
| [pages.csv](pages.csv) | 1,056 sheets, `run, step, page` | Original sheet and left-panel digests. Paired sheets also contain a clip key. |
| [sampling.csv](sampling.csv) | 24 frame positions | Common sheet layout, frame indices, stream timestamps and physical times |
| [power.csv](power.csv) | 5,920 readings, `run, sample` | Elapsed seconds and GPU board power in watts |

A program package hash is SHA-256 over UTF-8 JSON containing `{"schema":"genome/1","files":...}` with sorted keys, compact separators and Unicode preserved. It differs from the hash of `main.py` alone. The candidate column on validation and held-out episodes joins to `searches.selected_sha256` and `final_checks.package_sha256`. Trial-only draft sources are omitted. Never add a returned cached episode to the physical execution count.

For a paired display, join `exposures.key` to `clips.key` within the same run. The exposure's `source_sha256` identifies the recorded simulator rollout. In the clip table that field identifies the actual H3 input file, a rollout in B or a PNG in C, D and G. `initial_rgb` in the episode and exposure tables hashes decoded RGB pixels. `rgb_key` in the clip table records the RGB digest used for cache identity. These are different quantities. `shown_prompt_sha256` refers to the normalized prompt that produced the image sequence. The `text_shown` column indicates whether the text itself was visible to the coding agent.

## Extraction

The [source digest list](sources.csv) identifies the original evidence files by logical archive path and SHA-256. Original private exports are excluded. The [release manifest](../SHA256SUMS) covers the actual distributed files.

- `Imagination_CDG/data/all/csv/` is the combined export of the AB and CDG phases. It already includes AB. Each table here retains a subset of fields with search IDs expanded to the full keys. `attempts.csv` became `mutations.csv`. The episode export drops the `audit_` prefix and renames the recording hash to `rollout_sha256`. `display_frames.csv` supplies the common sampling pattern and per-sheet hashes.
- Program contents came from each phase's `runs/<id>/programs/` directory. Identical packages are stored once. Normalized prompts are separated from raw agent output. The original per-clip `source.json` supplied the cache RGB digest. Two byte-identical-per-task input PNGs are retained once each.
- The handoff tables supply the task names and selected steps. `analysis/data/power.csv` supplies the time-aligned board measurements. The manuscript cross-check independently projects search, mutation, episode, clip and revision records onto the manuscript fields, reconstructs costs from individual physical executions, and checks the shared power readings.
- Raw paths, service transcripts, scratch data, infrastructure settings and video payloads were excluded. Archived source hashes and abbreviated Git identifiers preserve provenance for the implementation changes described in the [integration notes](../extension/README.md).
