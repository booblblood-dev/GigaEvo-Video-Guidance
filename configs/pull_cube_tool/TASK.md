# PullCubeTool-v1

Use the red L-shaped tool to bring the distant blue cube into the arm's reach.
The Panda has 100 steps at 20 Hz. Tool and cube placements vary between episodes.

The official ManiSkill evaluator tests whether the cube is less than 0.6 m from the base in the horizontal plane.
Only camera RGB-D, calibration relative to the robot base and robot proprioception are available.
Simulator state, object poses, reward, segmentation, success flags and demonstration solvers are excluded.

See the [ManiSkill environment](https://github.com/mani-skill/ManiSkill/blob/main/mani_skill/envs/tasks/tabletop/pull_cube_tool.py).
