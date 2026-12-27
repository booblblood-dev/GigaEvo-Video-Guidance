# Planner API (runtime contract `runtime/1`), PullCubeTool (ManiSkill 3, Panda)

The package's `main.py` defines `make_planner(spec) -> Planner` with `reset(info)`, `act(obs)`
and optionally `log()`. The planner runs in its own process; the simulator in another.

- `spec` (static): `task` (text), `robot`, `action_dim`, `action_layout` (name -> `[start, stop)`
  index range of the action vector), `control_freq_hz`, `horizon`, `cameras` (per camera: width,
  height, `fx fy cx cy`, `depth_units`, `extrinsic_key`, `extrinsic_frame`, `camera_axes`),
  `proprio_keys`, `notes` (the robot's measured action semantics). No scene facts.
- `info` (per episode): `{"horizon": int}`, plus `"start_stage"` in arena episodes. Nothing else.
- `obs` (per step, numpy arrays): `<cam>_image` (HxWx3 uint8, top row first), `<cam>_depth`
  (HxW float32, metres along the camera axis, 0 = no return), `<cam>_extrinsic` (4x4 camera pose
  in the robot base frame, OpenCV axes) for `base_camera`, and the
  proprioception keys: `joint_pos`/`joint_vel` (arm and finger joints, order in the spec note
  `joint order`), `eef_pos`/`eef_quat` (tool centre point in the base frame, quaternion w, x, y,
  z). No privileged object poses or world-frame state.
- `act` returns a float vector of `action_dim` in [-1, 1]; build it from `action_layout`.
- `log()` returns a small dict of JSON scalars; `stage` names the planner's current stage.

Allowed imports: the Python standard library subset of the gate, `numpy`, `scipy` and the
package's own modules. An exception is a `planner_exception`; the evaluator decides success.
