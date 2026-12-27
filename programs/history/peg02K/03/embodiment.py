"""Robot numbers of this embodiment, written by the warm start from the simulator
plugin (SimAdapter.template_facts): motion model, gripper commands, fixed slices."""

FACTS = {'gripper': {'close': -1.0, 'open': 1.0},
 'hold': {},
 'motion': {'arm_reach': 0.0,
            'base_command_dead_band': 0.0,
            'base_dead_band': 0.0,
            'base_max_speed': 0.0,
            'base_translation_dims': 0,
            'eef_translation': {'arm': 3}}}
