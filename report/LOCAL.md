# Supplementary evidence for RQ4

[Per-seed results and code](../minimax/README.md) · [Recorded clips](../examples/minimax/README.md) · [Paper](GigaEvo-Video-Guidance.pdf)

The main comparison evaluates a single Kling 4.5 demonstration and a mandatory plan against standard GigaEvo-Robotics. The local study tests whether this idea can be implemented with a locally deployed generator. The order of the sections follows the research questions. The two studies have separate controls.

## Before the first mutation

A single image-conditioned MiniMax H3 demonstration accompanied the first edit. The agent received the generated frames together with the parent code and diagnostics. The Kling module required a plan before opening those materials. Each single-video variant yielded 28/60 PullCubeTool successes. Their controls differed, with 21/60 in the main comparison and 31/60 in the local study.

For the local study, the program from seed 5197 solved 16 scenes against seven for the matched standard program. The other pairs lost eight and four successes. All local procedures and their control scored 0/60 on PegInsertionSide.

## Using feedback from a failed execution

- **Editing a recording.** On selecting an eligible parent, the generator used the first failed development recording and the initial frame. The agent could compare the revised video with the actual execution. The resulting programs solved 30/60 episodes. All three PullCubeTool searches produced a successful program before the agent received its first clip.
- **Generating from the first frame.** The generator received the initial image and a prompt, while the agent still received the recorded execution. The selected programs matched the control at 31/60. Under the stricter tool-use criterion, both this variant and recording edits achieved 30/60 against 28/60 for the control.
- **Revising the prompt and the program.** When a parent was selected again, the algorithm could test a proposed prompt for the same scene with the same input image and generator noise. It favored the prompt associated with the larger increase in development successes over the parent. Three of eleven comparisons across tasks changed the preferred prompt. No subsequent display used a winning revision. The selected programs solved 18/60.

In five of nine PullCubeTool searches using later generation, the first success preceded the first display. Three first successes coincided with the first display. One search never succeeded. The two tasks together account for 55 distinct clips and 90 deliveries. Forty clips were delivered once. Contact sheets and metadata establish that frames were supplied to the agent. They cannot establish attention or attribution of an edit to a frame.

## Examples and scope

In the [recorded tool example](../examples/minimax/tool-sim.mp4), contact with the grasped tool lasted 57 simulation ticks. The cube started 0.837 m from the base, came no closer than 0.831 m and finished at 0.838 m. Only the simulator produced those measurements. The [video edit](../examples/minimax/tool-h3.mp4) also leaves the cube behind. The parent was selected for edits two through six. One of the five children improved the parent's count.

In the insertion task, a [video edit](../examples/minimax/grasp-h3.mp4) started with the peg between the gripper fingers. A separate [image-conditioned clip](../examples/minimax/peg-h3.mp4) changed the viewpoint and apparent size of the box. These cases were selected to illustrate failure modes. They do not measure error rates.

Local inference used MiniMax H3 Base Ref2VA with FP8 weights, an INT8 visual encoder and an FP16 video autoencoder. The runs used 12 sampling steps, guidance scale 1, denoising strength 1 and reference weight 0.999. The next comparison would keep the single image-to-video call, preliminary planning, coding agent and task access fixed across generators. That comparison remains untested.
