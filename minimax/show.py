"""Inspect a recorded program or generation prompt as text without running it."""
import argparse
import sys

from verify import integrity, objects, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", help="full run key from data/searches.csv")
    parser.add_argument("--step", type=int, choices=range(7), help="step 0 is the common template")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--program", metavar="FILE", help="print a program file, e.g. main.py")
    action.add_argument("--prompt", action="store_true", help="show the normalized prompt submitted at this step")
    action.add_argument("--shown", action="store_true", help="show the prompt used for this step's generated clip")
    args = parser.parse_args()
    integrity()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    search = next((s for s in rows("searches") if s["run"] == args.run), None)
    if search is None:
        parser.error("No such recorded run.")
    step = str(args.step) if args.step is not None else search["selected_step"]
    programs = {p["step"]: p for p in rows("programs") if p["run"] == args.run}
    exposures = {x["step"]: x for x in rows("exposures") if x["run"] == args.run}
    if args.program:
        if step not in programs:
            parser.error(f"Step {step} yielded no program.")
        files = next(p["files"] for p in objects("packages") if p["sha256"] == programs[step]["sha256"])
        if args.program not in files:
            parser.error("Available files: " + ", ".join(sorted(files)))
        sys.stdout.write(files[args.program])
    elif args.prompt or args.shown:
        if args.shown:
            key = exposures.get(step, {}).get("shown_prompt_sha256")
            prompt = next((x for x in objects("prompts") if x["normalized_sha256"] == key), None)
        else:
            prompt = next((x for x in objects("prompts") if x["run"] == args.run and x["step"] == step), None)
        if prompt is None:
            parser.error(f"No corresponding prompt at step {step}.")
        sys.stdout.write(prompt["normalized_text"])
    else:
        print(f"{args.run}   selected step {search['selected_step']}   held out {search['heldout_wins']}/20")
        print("Step  Parent   Dev   Archive   Visual evidence                    Clip SHA-256 prefix")
        for edit in rows("mutations"):
            if edit["run"] != args.run:
                continue
            i = edit["step"]
            rate = f"{round(10 * float(edit['rate']))}/10" if edit["rate"] else "--"
            x = exposures[i]
            status = x["generation"] or x["status"]
            archive = "no child" if i not in programs else ("admitted" if edit["admitted"] == "True" else "rejected")
            print(f"{i:>4}  {edit['parent_step']:>6} {rate:>5}   {archive:9} {status:34} {x['output_sha256'][:16]}")


if __name__ == "__main__":
    main()
