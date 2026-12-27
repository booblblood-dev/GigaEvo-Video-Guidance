"""Minimal pulling-task registration in a GigaEvo checkout."""
import json, os, sys, shutil
from pathlib import Path
SOURCE=Path(__file__).resolve().parents[1]/"configs"/"pull_cube_tool"

def build(repo):
    peg=repo/"tasks/maniskill/peg_insertion_side"
    t=json.loads((peg/"task.json").read_text())
    t["simulator_task"].update(task_id="PullCubeTool",env_name="PullCubeTool-v1",robot="panda",
      cameras=["base_camera"],description=(
        "Use the red L-shaped tool within reach to pull the distant blue cube into the robot's reach. "
        "ManiSkill PullCubeTool-v1 succeeds when the cube is less than 0.6 m from the robot base "
        "in the horizontal plane. The initial placements vary. Only RGB-D and robot proprioception "
        "are available to the planner."))
    t["seed_protocol"]=dict(task_id="PullCubeTool",version="maniskill-pullcubetool-2026-12-19-v1",
        **{name:[dict(seed=n) for n in range(start,start+count)] for name,start,count in
        [("development",8100,10),("validation",8200,10),("heldout",8300,20)]})
    t["scratch_seeds"]=list(range(8400,8412))
    t["planner_manifest"].update(planner_id="pull_cube_tool_seed",task_id="PullCubeTool")
    t["robot_manifest_version"]="panda/1"
    (SOURCE/"task.json").write_text(json.dumps(t,indent=1)+"\n")
    api=(peg/"PLANNER_API.md").read_text().replace("PegInsertionSide","PullCubeTool")
    suffix=" and \x60hand_camera\x60"
    assert api.count(suffix)==1
    (SOURCE/"PLANNER_API.md").write_text(api.replace(suffix,""))

def install(repo):
    assert repo.name=="repo" and repo.is_relative_to(Path(os.environ['L']).resolve())
    dest=repo/"tasks/maniskill/pull_cube_tool"
    shutil.copytree(SOURCE,dest)
    p=repo/"src/gigaevo_robotics/simulators/maniskill/probe.py"
    s=p.read_text()
    anchor='    "PegInsertionSide-v1": ("peg", "box"),'
    assert s.count(anchor)==1
    s=s.replace(anchor,anchor+'\n    "PullCubeTool-v1": ("l_shape_tool", "cube"),')
    # GigaEvo normally approximates actors as a cube at their frame origin. For a long
    # asymmetric tool the origin is at the end of the handle. Use the actual boxes for
    # the optional diagnostic distances. Neither contact nor native success is approximated.
    anchor="    def bbox_dist(self, name: str, point: np.ndarray) -> float:\n"
    assert s.count(anchor)==1
    s=s.replace(anchor,anchor+'''        if name == "l_shape_tool":
            m = np.asarray(_np(self._actor(name).pose.to_transformation_matrix()), dtype=float)
            local = m[:3, :3].T @ (np.asarray(point) - m[:3, 3])
            length, hook = self.u.handle_length, self.u.hook_length
            width, height = self.u.width, self.u.height
            def gap(center, half):
                return float(np.linalg.norm(np.maximum(np.abs(local-center)-half, 0.)))
            return min(gap([length/2, 0., 0.], [length/2, width/2, height/2]),
                       gap([length-hook/2, width, 0.], [hook/2, width, height/2]))
''')
    anchor='    def fixture_gap(self, name: str, fixture: str) -> float:\n'
    assert s.count(anchor)==1
    s=s.replace(anchor,anchor+'''        if name == "l_shape_tool" and fixture == "cube":
            return max(0., self.bbox_dist(name, self.obj_pos(fixture))-self.u.cube_half_size)
''')
    compile(s,str(p),'exec')
    p.write_text(s)

if __name__=="__main__":
    repo=Path(sys.argv[2]).resolve()
    {"build":build,"install":install}[sys.argv[1]](repo)
