"""Headless MiniMax-H3 Base Ref2VA. One complete RGB source, one edit, no LoRA.

Run with the ComfyUI environment's Python. Main arguments and shape checks are
deliberately independent of the coding agent and of simulator internals.
"""
from __future__ import annotations

import os
import sys

if __name__ == "__main__":
    # GigaEvo installs this file next to evolution/selectors.py. That module
    # would shadow the stdlib selectors imported by subprocess and asyncio.
    script_dir = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p) != script_dir]

import argparse
import gc
import hashlib
import json
import logging
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

SCRIPT = Path(__file__).resolve()
if __package__:
    from .h3_prompt import validate_prompt
else:
    spec = spec_from_file_location("h3_prompt", SCRIPT.with_name("h3_prompt.py"))
    prompt_module = module_from_spec(spec)
    spec.loader.exec_module(prompt_module)
    validate_prompt = prompt_module.validate_prompt

FPS = 24
WEIGHTS = {
    "diffusion_models": "minimax_h3_ref2va_pruned_fp8_scaled.safetensors",
    "text_encoders": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    "vae": "minimax_h3_video_vae_fp16.safetensors",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def json_save(path, obj):
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def now():
    return datetime.now(timezone.utc).isoformat()


def release_pages(root, *kinds):
    """Avoid accumulating 53 GB of inactive model pages in the WSL file cache."""
    if not hasattr(os, "posix_fadvise"):
        return
    for kind in kinds:
        try:
            with (root / "weights" / kind / WEIGHTS[kind]).open("rb") as weights:
                os.posix_fadvise(weights.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
        except OSError as e:
            # A filesystem may decline this performance hint.
            print(f"cache hint unavailable for {kind}: {type(e).__name__}", file=sys.stderr)


def media_info(path, pixels=False):
    """Check all display timestamps against 0,1/24,..., independent of container rounding."""
    import av
    import numpy as np
    with av.open(str(path)) as movie:
        require(len(movie.streams.video) == 1 and not movie.streams.audio, "expected one silent RGB stream")
        video = movie.streams.video[0]
        ctx = video.codec_context
        w, h, n = ctx.width, ctx.height, video.frames
        require(ctx.format.name in ("gbrp", "rgb24"), "lossless RGB source required")
        require(video.average_rate == FPS and video.time_base and video.duration is not None, "invalid FPS or duration")
        require(n >= 5 and n <= 362 and n % 17 == 5, "invalid H3 length, would change frame count")
        require(video.duration * video.time_base == Fraction(n, FPS), "invalid duration")
        require(w > 0 and h > 0 and w % 32 == h % 32 == 0 and w * h <= 768 * 1344, "unsupported canvas")
        frames = np.empty((n, h, w, 3), dtype=np.uint8) if pixels else None
        hashes = []
        for i, frame in enumerate(movie.decode(video)):
            require(i < n and frame.pts is not None and frame.pts * frame.time_base == Fraction(i, FPS),
                    f"timestamp discontinuity at {i}")
            rgb = frame.to_ndarray(format="rgb24")
            require(rgb.shape == (h, w, 3), "changing frame size")
            hashes.append(hashlib.sha256(rgb.tobytes()).hexdigest())
            if pixels:
                frames[i] = rgb
        require(len(hashes) == n, "frame-count mismatch")
        data = dict(width=w, height=h, length=n, fps=FPS, duration_s=n / FPS, codec=ctx.name,
                    pixel_format=ctx.format.name, time_base=str(video.time_base), pts_verified=True,
                    rgb_sha256=hashes, file_sha256=sha(path))
        return data, frames


def write_movie(path, frames, shape):
    """Lossless H.264 RGB. Verify the decoded file against the original uint8 pixels."""
    import av
    import torch
    require(tuple(frames.shape) == shape, f"unexpected decoder shape {tuple(frames.shape)}")
    hashes = []
    with av.open(str(path), mode="w") as movie:
        stream = movie.add_stream("libx264rgb", rate=FPS, options={"preset": "veryfast", "crf": "0", "threads": "4"})
        ctx = stream.codec_context
        ctx.width, ctx.height, ctx.pix_fmt = shape[2], shape[1], "rgb24"
        for i, x in enumerate(frames):
            require(bool(torch.isfinite(x).all()), "nonfinite H3 output")
            a = x.clamp(0, 1).mul(255).round().to(torch.uint8).cpu().contiguous().numpy()
            hashes.append(hashlib.sha256(a.tobytes()).hexdigest())
            frame = av.VideoFrame.from_ndarray(a, format="rgb24")
            frame.pts, frame.time_base = i, Fraction(1, FPS)
            for packet in stream.encode(frame):
                movie.mux(packet)
        for packet in stream.encode():
            movie.mux(packet)
    data, _ = media_info(path)
    require(data["rgb_sha256"] == hashes, "non-lossless RGB output")
    return data


def equal_packet(a, b, torch):
    if type(a) is not type(b):
        return False
    if isinstance(a, torch.Tensor):
        return a.device == b.device and a.dtype == b.dtype and torch.equal(a, b)
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal_packet(a[k], b[k], torch) for k in a)
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(equal_packet(x, y, torch) for x, y in zip(a, b))
    return a == b


def worker(args):
    out, root, tmp = args.out, args.runtime, args.tmp
    record = out / "generation.json"
    stats = json.loads(record.read_text(encoding="utf-8"))
    origin = stats["start_monotonic"]
    feature_file = tmp / "features.pt"
    sys.path.insert(0, str(root / "ComfyUI"))
    reserve = 4.0 if args.worker == "encoder" else 3.0
    stats.setdefault("reserve_vram_gib", {})[args.worker] = reserve
    sys.argv = [str(SCRIPT), "--base-directory", str(tmp), "--reserve-vram", str(reserve),
                "--disable-pinned-memory", "--use-pytorch-cross-attention", "--disable-auto-launch",
                "--preview-method", "none", "--offline", "--disable-all-custom-nodes"]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    import comfy.options
    comfy.options.enable_args_parsing()
    import torch
    import folder_paths
    import nodes
    import comfy.model_management as mm
    import comfy.nested_tensor
    import comfyui_version
    import node_helpers
    from comfy.ldm.minimax.model import VISUAL_COND_TIMESTEP
    from comfy_extras.nodes_minimax_h3 import MiniMaxH3ReferenceToVideo, temporal_shape
    from comfy_extras import nodes_custom_sampler as sampler

    def stamp(label):
        elapsed = round(time.monotonic() - origin, 3)
        peak = round(torch.cuda.max_memory_allocated() / 2**30, 4)
        stats["stages_s"][label] = elapsed
        stats["peak_allocated_gib"] = max(stats.get("peak_allocated_gib", 0.0), peak)
        stats["peak_by_worker_gib"][args.worker] = peak
        print("STAGE", label, elapsed, "s", peak, "GiB peak", flush=True)
        json_save(record, stats)

    def vae():
        return nodes.VAELoader().load_vae(WEIGHTS["vae"])[0]

    for kind, file in WEIGHTS.items():
        path = root / "weights" / kind
        folder_paths.add_model_folder_path(kind, str(path), is_default=True)
        require(Path(folder_paths.get_full_path_or_raise(kind, file)).resolve() == (path / file).resolve(),
                "unexpected weight path")
    w, h, n = (stats[key] for key in ("width", "height", "length"))
    nf, latent_t, audio_t = temporal_shape(n)
    require(nf == n, "Comfy would snap output length")
    expected = [(1, 24, latent_t, h // 16, w // 16), (1, 32, 2, audio_t)]
    require(sha(out / "prompt.txt") == stats["prompt_sha256"], "prompt changed")
    stats.update(torch_version=str(torch.__version__), comfy_version=comfyui_version.__version__,
                 device=torch.cuda.get_device_name(0), cuda_version=torch.version.cuda)
    with torch.inference_mode():
        torch.manual_seed(args.seed)
        stamp(args.worker + "_imports")
        if args.worker == "encoder":
            source_info, rgb = media_info(args.source, True)
            require(source_info["file_sha256"] == stats["source_sha256"], "source changed")
            frames = torch.from_numpy(rgb).float().div_(255.0)
            del rgb
            prompt = (out / "prompt.txt").read_text(encoding="utf-8")
            stamp("source_decoded")
            clip = nodes.CLIPLoader().load_clip(WEIGHTS["text_encoders"], "minimax")[0]
            stamp("text_weights")
            video_vae = vae()
            stamp("vae_loaded")
            video_ids = list(range(0, n, FPS // 2))

            class CheckedVAE:
                """Verify the actual post-processor input, prior to VAE compression."""
                def encode(self, x):
                    is_ref_picture = len(x) == 1
                    target = frames[:1] if is_ref_picture else frames
                    require(torch.equal(x, target), "H3 preprocessing changed the source RGB tensor")
                    kind = "picture" if is_ref_picture else "video"
                    stats[kind + "_vae_input"] = list(x.shape)
                    stats[kind + "_rgb_equal"] = True
                    stamp(kind + "_vae_input_checked")
                    z = video_vae.encode(x)
                    stats[kind + "_ref_latent"] = list(z.shape)
                    if not is_ref_picture:
                        require(tuple(z.shape) == expected[0], "reference latent shape mismatch")
                    stamp(kind + "_vae_complete")
                    return z

            class CheckedClip:
                def tokenize(self, text, minimax_ref_items):
                    images = [item["data"] for item in minimax_ref_items if item["type"] == "image"]
                    videos = [item for item in minimax_ref_items if item["type"] == "video"]
                    require(text == prompt and len(videos) == 1 and len(images) == int(args.first_reference),
                            "unexpected conditioning")
                    require(not images or torch.equal(images[0], frames[:1]), "changed initial frame")
                    require(torch.equal(videos[0]["data"], frames[video_ids]), "unexpected Qwen samples")
                    require(videos[0]["timestamps"] == [j / FPS for j in video_ids], "Qwen timestamp mismatch")
                    stats["qwen_frame_ids"] = video_ids
                    stats["qwen_final_pair_padding"] = len(video_ids) % 2
                    return clip.tokenize(text, minimax_ref_items=minimax_ref_items)

                def encode_from_tokens_scheduled(self, tokens):
                    stamp("qwen_start")
                    result = clip.encode_from_tokens_scheduled(tokens)
                    stats["qwen_condition_shape"] = list(result[0][0].shape)
                    stamp("qwen_end")
                    return result

            optional = {"ref_image_0": frames[:1]} if args.first_reference else None
            positive, latent = MiniMaxH3ReferenceToVideo.execute(
                CheckedClip(), prompt, w, h, n, vae=CheckedVAE(), ref_videos={"ref_video_0": frames},
                ref_images=optional, ref_image_size="match")
            refs = positive[0][1]["minimax_refs"]
            stats["condition_kinds"] = [ref["kind"] for ref in refs]
            require(stats["condition_kinds"] == (["image", "video"] if args.first_reference else ["video"]),
                    "incomplete reference conditioning")
            packet = positive, tuple(latent["samples"].unbind())
            require([tuple(x.shape) for x in packet[1]] == expected, "initial latent shape mismatch")
            torch.save(packet, feature_file)
            require(equal_packet(packet, torch.load(feature_file, weights_only=True), torch), "lossy transfer")
            stats["transfer_sha256"] = sha(feature_file)
            stats["transfer_bytes"] = feature_file.stat().st_size
            stats["lossless_transfer"] = True
            stamp("encoding_saved")
            return

        require(stats["transfer_sha256"] == sha(feature_file), "feature transfer changed")
        positive, parts = torch.load(feature_file, weights_only=True)
        latent = {"samples": comfy.nested_tensor.NestedTensor(parts)}
        require([tuple(x.shape) for x in parts] == expected, "diffusion input shape mismatch")
        stamp("encoding_loaded")
        model = nodes.UNETLoader().load_unet(WEIGHTS["diffusion_models"], "default")[0]
        require(not model.patches, "unexpected model patches")
        stats["patch_count"] = len(model.patches)
        stats["sampling_settings"] = dict(model.model.model_config.sampling_settings)
        parameter = stats["reference_weight_requested"]
        if parameter is not None:
            positive = node_helpers.conditioning_set_values(positive, {"minimax_visual_cond_noise_aug": parameter})
        stats["reference_weight"] = VISUAL_COND_TIMESTEP if parameter is None else parameter
        stats["reference_weight_default"] = VISUAL_COND_TIMESTEP
        stats["dit_calls_checked"] = 0

        def verify_dit_input(module, inputs, kwargs):
            # Observation only. No replacement tensor, layer change, guide or additional inference.
            payload = kwargs["minimax_payload"]
            require(int(payload["seed"]) == args.seed, "unexpected DiT seed")
            value = float(payload.get("visual_cond_noise_aug", VISUAL_COND_TIMESTEP))
            require(value == stats["reference_weight"], "unexpected DiT reference weight")
            require([r["kind"] for r in payload["refs"]] == stats["condition_kinds"],
                    "missing reference block at DiT")
            shapes = [list(z.shape) for z in payload["cond_video_latents"]]
            require(shapes[-1] == stats["video_ref_latent"], "wrong video latent at DiT")
            stats["dit_reference_shapes"] = shapes
            stats["dit_reference_seed"] = int(payload["seed"])
            stats["dit_calls_checked"] += 1

        stamp("base_loaded")
        guider = sampler.BasicGuider.execute(model, positive)[0]
        noise = sampler.RandomNoise.execute(args.seed)[0]
        alg = sampler.KSamplerSelect.execute(stats["sampler"])[0]
        schedule = sampler.BasicScheduler.execute(model, stats["scheduler"], args.steps, 1.0)[0]
        require(len(schedule) == args.steps + 1, "wrong diffusion schedule")
        stats["sigmas"] = schedule.tolist()
        stamp("sampling_start")
        observer = model.model.diffusion_model.register_forward_pre_hook(verify_dit_input, with_kwargs=True)
        try:
            samples = sampler.SamplerCustomAdvanced.execute(noise, guider, alg, schedule, latent)[0]
        finally:
            observer.remove()
        require(stats["dit_calls_checked"] > 0, "missing DiT observation")
        stamp("sampling_end")
        del model, guider, positive, alg, schedule, latent, noise, parts
        mm.unload_all_models()
        gc.collect()
        mm.soft_empty_cache()
        result = nodes.VAEDecode().decode(vae(), samples)[0]
        stamp("decoded")
        data = write_movie(out / "edited.mp4", result, (n, h, w, 3))
        stats.update(output_sha256=data["file_sha256"], output=data)
        stamp("output_verified")


def run(args):
    started = time.monotonic()
    out, root = args.out, args.runtime
    out.mkdir(parents=True, exist_ok=False)
    record = out / "generation.json"
    stats = dict(started_utc=now(), start_monotonic=started, status="started", model="MiniMax H3 Base Ref2VA",
                 seed=args.seed, steps=args.steps, first_reference=args.first_reference, fps=FPS, cfg=1.0,
                 sampler="res_multistep", scheduler="simple", denoise=1.0, loras=[], weights=WEIGHTS,
                 stages_s={}, peak_by_worker_gib={}, script_sha256=sha(SCRIPT),
                 reference_weight_requested=args.reference_weight,
                 prompt_parser_sha256=sha(SCRIPT.with_name("h3_prompt.py")))
    json_save(record, stats)
    try:
        require(0 <= args.seed < 2**63 and 1 <= args.steps <= 1000, "invalid seed or step count")
        require(args.reference_weight is None or 0 < args.reference_weight <= 1, "invalid reference weight")
        raw = args.prompt.read_text(encoding="utf-8")
        prompt = validate_prompt(raw, args.first_reference)
        (out / "prompt.txt").write_text(prompt, encoding="utf-8")
        stats.update(prompt_sha256=sha(out / "prompt.txt"), raw_prompt_sha256=sha(args.prompt))
        info, _ = media_info(args.source)
        stats.update(source=info, source_sha256=info["file_sha256"], source_frame_count=info["length"],
                     width=info["width"], height=info["height"], length=info["length"],
                     source_frame_ids=list(range(info["length"])))
        stats["weight_bytes"] = {k: (root / "weights" / k / file).stat().st_size for k, file in WEIGHTS.items()}
        release_pages(root, "diffusion_models")
        stats["stages_s"]["preflight"] = round(time.monotonic() - started, 3)
        json_save(record, stats)
        # Separate processes keep the text model and DiT from coexisting under RAM pressure.
        with tempfile.TemporaryDirectory(prefix="h3-ref2va-") as work, (out / "generation.log").open("x") as log:
            env = {k: v for k, v in os.environ.items() if k in
                   {"PATH", "LD_LIBRARY_PATH", "LANG", "LC_ALL", "CUDA_VISIBLE_DEVICES", "SYSTEMROOT"}}
            env.update(HOME=work, TMPDIR=work, XDG_CACHE_HOME=work, HF_HOME=work, HF_HUB_OFFLINE="1",
                       TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", PYTHONNOUSERSITE="1",
                       OMP_NUM_THREADS="4", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="4", TOKENIZERS_PARALLELISM="false")
            for stage in ("encoder", "sampler"):
                cmd = [sys.executable, "-B", "-u", str(SCRIPT), "--source", str(args.source), "--prompt",
                       str(out / "prompt.txt"), "--out", str(out), "--runtime", str(root), "--steps", str(args.steps),
                       "--seed", str(args.seed), "--worker", stage, "--tmp", work]
                if args.first_reference:
                    cmd.append("--first-reference")
                proc = subprocess.run(cmd, env=env, cwd=work, stdout=log, stderr=subprocess.STDOUT,
                                      timeout=1800 if stage == "encoder" else 7200)
                if proc.returncode:
                    raise RuntimeError(f"H3 {stage} exited with code {proc.returncode}, see generation.log")
                if stage == "encoder":
                    release_pages(root, "text_encoders", "vae")
                else:
                    release_pages(root, "diffusion_models", "vae")
        stats = json.loads(record.read_text())
        require(stats["source_sha256"] == sha(args.source), "source changed during inference")
        require(stats["output_sha256"] == sha(out / "edited.mp4"), "output changed after verification")
        stats["status"] = "ok"
    except BaseException as e:
        stats = json.loads(record.read_text())
        stats.update(status="error", error=f"{type(e).__name__}: {e}")
        raise
    finally:
        stats.update(ended_utc=now(), wall_s=round(time.monotonic() - started, 3))
        json_save(record, stats)
        print(json.dumps({key: stats.get(key) for key in ("status", "wall_s", "output_sha256", "error")}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--prompt", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new directory, never overwritten")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--steps", type=int, default=20)
    parser.add_argument("--first-reference", action="store_true", help="use <Picture 1> in addition to the complete clip")
    parser.add_argument("--reference-weight", type=float, default=None,
                        help="native visual condition coefficient (if omitted use the model default, 0.999 in v0.49.0)")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--worker", choices=("encoder", "sampler"), help=argparse.SUPPRESS)
    parser.add_argument("--tmp", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.source = args.source.resolve()
    args.prompt = args.prompt.resolve()
    args.out = args.out.resolve()
    args.runtime = args.runtime.resolve()
    if args.worker:
        worker(args)
    else:
        run(args)


if __name__ == "__main__":
    main()
