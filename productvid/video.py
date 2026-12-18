"""Video assembly with ffmpeg.

Pipeline:

1. Each slide image becomes a short Ken Burns segment (zoom/pan) with
   ``zoompan``.
2. Segments are joined with ``xfade`` cross-dissolves.
3. A royalty-free music bed is trimmed, faded, loudness-normalised and muxed
   as AAC.

Only the supplied product images are used — no stock footage, no generated
imagery. Everything visual comes from the product photos + typography.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

log = logging.getLogger(__name__)


class VideoError(RuntimeError):
    pass


def find_ffmpeg() -> str:
    """Locate ffmpeg: PATH first, then the imageio-ffmpeg bundled binary."""
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # noqa: BLE001
        raise VideoError(
            "ffmpeg is required but was not found on PATH and imageio-ffmpeg is not "
            "installed. Run: pip install imageio-ffmpeg (or install ffmpeg)."
        ) from exc


def run_command(cmd: Sequence[str], *, timeout: int | None = None) -> subprocess.CompletedProcess:
    log.debug("ffmpeg: %s", " ".join(cmd))
    proc = subprocess.run(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        tail = "\n".join((proc.stderr or "").strip().splitlines()[-25:])
        raise VideoError(f"ffmpeg failed (exit {proc.returncode}):\n{tail}")
    return proc


@dataclass
class SlideSpec:
    """One slide in the video."""

    image_path: Path
    duration: float
    kind: str = "slide"  # intro | slide | outro
    motion: str = "zoom_in"  # zoom_in | zoom_out | pan_left | pan_right | zoom_in_tl
    overlay_path: Path | None = None  # static RGBA layer composited AFTER zoompan


@dataclass
class VideoPlan:
    slides: list[SlideSpec]
    fps: int
    width: int
    height: int
    transition_seconds: float
    music_path: Path | None = None
    music_volume: float = 0.55
    fade_in_seconds: float = 1.5
    fade_out_seconds: float = 2.5
    target_lufs: float = -14.0
    work_dir: Path = field(default_factory=lambda: Path("work"))
    output_path: Path = field(default_factory=lambda: Path("output/video.mp4"))

    @property
    def total_duration(self) -> float:
        n = len(self.slides)
        if n == 0:
            return 0.0
        return sum(s.duration for s in self.slides) - self.transition_seconds * (n - 1)


def _zoompan_expr(motion: str, frames: int, width: int, height: int) -> tuple[str, str, str]:
    """Return (z, x, y) expressions for the zoompan filter."""
    # zoompan expressions use: on (output frame), zoom (previous zoom), iw/ih, in, out.
    # Keep motion subtle: max ~14% zoom over a segment.
    ZMAX = 1.14
    if motion == "zoom_out":
        z = f"if(eq(on,0),{ZMAX},max(zoom-{(ZMAX - 1.0) / max(frames, 1):.6f},1.0))"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z = f"1.12"
        x = f"(iw-iw/zoom)*(1-on/{max(frames, 1)})"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "pan_right":
        z = f"1.12"
        x = f"(iw-iw/zoom)*(on/{max(frames, 1)})"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "zoom_in_tl":
        z = f"min(1+{(ZMAX - 1.0) / max(frames, 1):.6f}*on,{ZMAX})"
        x = f"(iw-iw/zoom)*0.25*(1-on/{max(frames, 1)})"
        y = f"(ih-ih/zoom)*0.25*(1-on/{max(frames, 1)})"
    else:  # zoom_in (default)
        z = f"min(1+{(ZMAX - 1.0) / max(frames, 1):.6f}*on,{ZMAX})"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    return z, x, y


def make_segment(
    ffmpeg: str,
    slide: SlideSpec,
    fps: int,
    width: int,
    height: int,
    out_path: Path,
) -> Path:
    """Render one slide into a Ken Burns MP4 segment.

    If the slide has an overlay PNG, the photo is zoomed first and the text
    layer is composited statically on top, so titles/UI never get cropped by
    the Ken Burns motion.
    """
    frames = max(1, int(round(slide.duration * fps)))
    # Upscale before zoompan to stop it from jittering (zoompan works in pixels).
    up_w, up_h = width * 2, height * 2
    z, x, y = _zoompan_expr(slide.motion, frames, up_w, up_h)
    base_chain = (
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=increase:in_range=full:out_range=tv,"
        f"crop={up_w}:{up_h},"
        f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={fps}"
    )

    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    if slide.overlay_path and Path(slide.overlay_path).exists():
        cmd += ["-loop", "1", "-i", str(slide.image_path), "-loop", "1", "-i", str(slide.overlay_path)]
        graph = (
            f"[0:v]{base_chain},scale=out_range=tv:out_color_matrix=bt709[b];"
            f"[b][1:v]overlay=0:0:format=auto,format=yuv420p[v]"
        )
    else:
        cmd += ["-loop", "1", "-i", str(slide.image_path)]
        graph = f"[0:v]{base_chain},scale=out_range=tv:out_color_matrix=bt709,format=yuv420p[v]"
    cmd += [
        "-filter_complex", graph,
        "-map", "[v]",
        "-frames:v", str(frames),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-color_range", "tv",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-movflags", "+faststart",
        str(out_path),
    ]
    run_command(cmd)
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise VideoError(f"Segment was not created: {out_path}")
    return out_path


def build_video(plan: VideoPlan) -> Path:
    """Render the complete video according to the plan."""
    if not plan.slides:
        raise VideoError("No slides to render")

    ffmpeg = find_ffmpeg()
    work = plan.work_dir
    work.mkdir(parents=True, exist_ok=True)
    seg_dir = work / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)

    # 1) Render segments
    segments: list[Path] = []
    for i, slide in enumerate(plan.slides):
        seg_path = seg_dir / f"seg_{i:03d}.mp4"
        log.info("Rendering segment %d/%d (%s, %.2fs)", i + 1, len(plan.slides), slide.kind, slide.duration)
        make_segment(ffmpeg, slide, plan.fps, plan.width, plan.height, seg_path)
        segments.append(seg_path)

    # 2) Assemble with crossfades
    n = len(segments)
    trans = max(0.0, min(plan.transition_seconds, min(s.duration for s in plan.slides) / 2.1))
    inputs: list[str] = []
    for seg in segments:
        inputs += ["-i", str(seg)]

    filter_parts: list[str] = []
    if n == 1:
        filter_parts.append("[0:v]copy[vout]")
    elif trans <= 0.01:
        chain = "".join(f"[{i}:v]" for i in range(n))
        filter_parts.append(f"{chain}concat=n={n}:v=1:a=0[vout]")
    else:
        # Offset of each xfade = sum of previous durations - transitions consumed.
        offsets: list[float] = []
        elapsed = plan.slides[0].duration
        for i in range(1, n):
            offsets.append(elapsed - trans)
            elapsed += plan.slides[i].duration - trans

        prev_label = "0:v"
        for i in range(1, n):
            out_label = "vout" if i == n - 1 else f"vx{i}"
            filter_parts.append(
                f"[{prev_label}][{i}:v]xfade=transition=fade:duration={trans:.3f}:offset={offsets[i - 1]:.3f}[{out_label}]"
            )
            prev_label = out_label

    total = plan.total_duration
    video_only = work / "video_only.mp4"
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        *inputs,
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "19",
        "-pix_fmt", "yuv420p", "-color_range", "tv",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-r", str(plan.fps), "-movflags", "+faststart",
        str(video_only),
    ]
    log.info("Assembling %d segments with crossfades (total %.1fs)", n, total)
    run_command(cmd)

    # 3) Mux audio (or copy video-only)
    plan.output_path.parent.mkdir(parents=True, exist_ok=True)
    if plan.music_path and plan.music_path.exists():
        fade_out_start = max(0.0, total - plan.fade_out_seconds)
        afilter = (
            f"volume={plan.music_volume:.3f},"
            f"afade=t=in:st=0:d={min(plan.fade_in_seconds, max(total / 4, 0.2)):.2f},"
            f"afade=t=out:st={fade_out_start:.2f}:d={plan.fade_out_seconds:.2f},"
            f"loudnorm=I={plan.target_lufs}:TP=-1.5:LRA=11"
        )
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(video_only),
            "-stream_loop", "-1", "-i", str(plan.music_path),
            "-filter_complex", f"[1:a]{afilter}[aout]",
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-t", f"{total:.3f}", "-movflags", "+faststart",
            str(plan.output_path),
        ]
        run_command(cmd)
    else:
        log.warning("No music file configured/found — producing a silent video")
        shutil.copyfile(video_only, plan.output_path)

    if not plan.output_path.exists():
        raise VideoError(f"Output video missing: {plan.output_path}")
    return plan.output_path


def probe_duration(ffmpeg: str, path: Path) -> float:
    """Read media duration using the ffmpeg banner (ffprobe is not bundled)."""
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    import re

    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if not m:
        return 0.0
    h, mi, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mi * 60 + s
