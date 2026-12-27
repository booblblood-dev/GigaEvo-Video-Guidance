# MiniMax H3 and three failed robot executions

Each pair contains a recorded development episode and its generated alternative. The simulator scored the recorded program. The generated clip illustrates what the coding agent received as a sequence of paired frames. It has no simulator score.

## PullCubeTool · The cube stays behind

[Simulator recording](tool-sim.mp4) · [MiniMax H3 video edit](tool-h3.mp4)

The red hook passes over the blue cube and then moves back to the left. Both clips end with the cube still on the right. Compare frames 0, 43 and 123. The simulator recorded contact between the held tool and the cube, but the cube ended about as far from the robot base as it began.

Search seed 5197, scene 8100. H3 received the recording, its first frame and a prompt. The agent received the same paired frames at edits 2 through 6.

## PegInsertionSide · A different viewpoint

[Simulator recording](peg-sim.mp4) · [MiniMax H3 generation from one frame](peg-h3.mp4)

Compare the opening frames. The generated view is much lower, and the peg appears larger in the foreground. By frame 123 the box fills much of the right side. The simulator camera stays fixed and the peg remains on the table.

Search seed 7901, scene 7100. H3 received only the first image and a prompt. The agent received paired frames from both clips at edits 2 through 6.

## PegInsertionSide · The grasp is missing from the demonstration

[Simulator recording](grasp-sim.mp4) · [MiniMax H3 video edit](grasp-h3.mp4)

The recorded episode starts with the peg on the table and the gripper beside the box. In the first generated frame the peg already appears between the fingers. The two peg examples share the same initial simulator image, but their programs and prompts differ.

Search seed 3107, scene 7100. H3 received the recording, its first frame and a prompt. The agent received the same paired frames at edits 5 and 6.

## Viewing notes

All six silent videos contain 124 frames at 24 frames per second, numbered 0 through 123. Each recording covers five seconds of simulated motion. The `-sim` files are original 960 × 544 RGB H.264 recordings. If a browser cannot play them, open them in a player with H.264 4:4:4 support. The `-h3` files are compressed viewing copies at the original resolution and frame rate.

We selected these examples to illustrate specific discrepancies. The logs establish delivery of the paired images. They do not measure attention to the images or the effect of repetition on program quality.
