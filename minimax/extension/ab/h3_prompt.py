"""MiniMax H3 Ref2VA syntax. No imports from the search engine or generator."""
import re

SECTIONS = (
    "subject_definitions", "summary", "retention_analysis",
    "detailed_description", "overall_soundscape", "non_diegetic_music",
)
_HEADER = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?(?:[*_]{2})?("
    + "|".join(name.replace("_", r"[_ -]") for name in SECTIONS)
    + r")[ \t]*(?:[*_]{2})?[:：](?:[*_]{2})?[ \t]*"
)


def prompt_guide(first_reference=False):
    """Instructions for a sidecar produced in the same coding session."""
    picture = ""
    opening = "Begin with the exact source starting configuration."
    summary = "[video editing]"
    if first_reference:
        picture = " Define <Picture 1> as the first frame of <Video 1> and retain its initial layout."
        opening = "State explicitly that [Shot 1] begins exactly as in <Picture 1>, with the original starting configuration."
        summary = "[video editing + keyframe completion]"
    return f"""Alongside your final program, write a short English H3 edit prompt for its intended successful execution. It will accompany a future recording. Refer to that starting scene without guessing random positions. Describe visible changes and the successful end state. Leave the movement open, without code, coordinates, timing or prescribed trajectories. Use these six headings in order, plain text.

subject_definitions:
Define <Video 1> as the source recording and label the robot and relevant objects in it as <Subject 1>, <Subject 2>, etc.{picture}

summary:
{summary} The target video is an edited version of <Video 1>. State the goal.

retention_analysis:
For each label describe what stays or changes. Use entries like <Subject 1> (appears in [Shot 1]): partially_preserved - same robot, changed action.

detailed_description:
Keep the original simulator style, camera, environment and object identities. In one continuous [Shot 1] use your labels to describe the desired interaction. {opening} Show the change happening through the robot's visible interaction during the shot, reaching the goal by the end.

overall_soundscape:
Silent simulation.

non_diegetic_music:
None."""


def validate_prompt(text, first_reference=False):
    """Allow common presentation wrappers. Never add, rewrite or infer a goal."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty_prompt")
    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip()
    if "\x00" in text or len(text) > 16000:
        raise ValueError("invalid_prompt_size_or_nul")
    fenced = re.fullmatch(r"(\x60{3}|~{3})[^\n]*\n(.*)\n[\t ]*\1", text, re.S)
    if fenced:
        text = fenced[2].strip()
    parts = list(_HEADER.finditer(text))
    if [m[1].lower().replace("-", "_").replace(" ", "_") for m in parts] != list(SECTIONS):
        raise ValueError("six_ordered_sections_required")
    if text[:parts[0].start()].strip():
        raise ValueError("unexpected_preamble")
    bodies = {}
    for i, name in enumerate(SECTIONS):
        body = text[parts[i].end():parts[i+1].start() if i + 1 < len(parts) else None].strip()
        if not body:
            raise ValueError(f"empty_{name}")
        bodies[name] = body
    if "<Video 1>" not in bodies["subject_definitions"] or "<Subject 1>" not in bodies["subject_definitions"]:
        raise ValueError("missing_video_or_subject_definition")
    if not re.match(r"\[[^\]\n]*\bvideo editing\b[^\]\n]*\]", bodies["summary"], re.I):
        raise ValueError("missing_video_editing_tag")
    if "[Shot 1]" not in bodies["detailed_description"]:
        raise ValueError("missing_shot_tag")
    if not re.search(r"\b(?:fully_preserved|partially_preserved|weak_reference|attribute_transfer)\b",
                     bodies["retention_analysis"]):
        raise ValueError("missing_retention_marker")
    labels = set(re.findall(r"<(Video|Picture|Audio) (\d+)>", text))
    expected = {("Video", "1")}
    if first_reference:
        expected.add(("Picture", "1"))
    if labels != expected:
        raise ValueError("incorrect_reference_labels")
    return "\n\n".join(f"{name}:\n{body}" for name, body in bodies.items())
