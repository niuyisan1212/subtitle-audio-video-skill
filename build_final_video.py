from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parent
GENERATOR = SKILL_ROOT / "scripts" / "generate_whiteboard.py"


def resolve_path(value: str | Path, base: Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return base / path


def run_checked(command: list[str], label: str) -> subprocess.CompletedProcess[str]:
    print(f"\n[{label}]", flush=True)
    print(" ".join(command), flush=True)
    return subprocess.run(command, check=True, text=True)


def generate_scene_clips(plan: dict, plan_path: Path, clips_root: Path) -> list[Path]:
    animation_python = plan.get("animation_python") or sys.executable
    animation_python = str(resolve_path(animation_python, plan_path.parent)) if not Path(animation_python).is_absolute() else animation_python
    if not Path(animation_python).exists():
        raise FileNotFoundError(f"动画 Python 不存在: {animation_python}")
    if not GENERATOR.exists():
        raise FileNotFoundError(f"动画脚本不存在: {GENERATOR}")

    clips: list[Path] = []
    for index, scene in enumerate(plan["scenes"], start=1):
        image = resolve_path(scene["image"], plan_path.parent)
        if not image.exists():
            raise FileNotFoundError(f"场景图片不存在: {image}")
        duration = int(scene["duration_ms"])
        if duration <= 0:
            raise ValueError(f"场景时长必须为正数: {scene['id']}")

        scene_dir = clips_root / scene["id"]
        scene_dir.mkdir(parents=True, exist_ok=True)
        existing = sorted(
            scene_dir.glob("*_h264.mp4"),
            key=lambda item: item.stat().st_mtime,
        )
        if existing and not plan.get("force_regenerate", False):
            clip = existing[-1]
            clips.append(clip)
            print(f"复用已生成场景: {clip}", flush=True)
            continue
        before = set(scene_dir.glob("*.mp4"))
        command = [
            animation_python,
            str(GENERATOR),
            str(image),
            "--output-dir",
            str(scene_dir),
            "--duration",
            str(duration),
        ]
        print(
            f"\n场景 {index}/{len(plan['scenes'])}: {scene['id']} "
            f"{duration}ms | 字幕 {scene['subtitle_ids']}",
            flush=True,
        )
        run_checked(command, f"生成白板动画 {scene['id']}")
        after = set(scene_dir.glob("*.mp4")) - before
        candidates = sorted(
            after or set(scene_dir.glob("*_h264.mp4")) or set(scene_dir.glob("*.mp4")),
            key=lambda item: item.stat().st_mtime,
        )
        if not candidates:
            raise RuntimeError(f"场景没有生成视频: {scene['id']}")
        clip = candidates[-1]
        clips.append(clip)
        print(f"场景完成: {clip}", flush=True)
    return clips


def write_concat_list(clips: list[Path], path: Path) -> None:
    lines = []
    for clip in clips:
        escaped = str(clip.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _parse_srt_timestamp(value: str) -> int:
    match = re.fullmatch(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})", value.strip())
    if not match:
        raise ValueError(f"无法解析 SRT 时间戳: {value}")
    hours, minutes, seconds, millis = (int(part) for part in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _format_srt_timestamp(milliseconds: int) -> str:
    milliseconds = max(0, int(milliseconds))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def write_single_line_srt(source: Path, destination: Path) -> Path:
    """合并重叠字幕，并生成不带换行的单行 SRT。"""
    raw_blocks = re.split(r"\r?\n\s*\r?\n", source.read_text(encoding="utf-8-sig").strip())
    events: list[tuple[int, int, int, str]] = []
    for block_index, block in enumerate(raw_blocks):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        time_index = next((index for index, line in enumerate(lines) if " --> " in line), None)
        if time_index is None or time_index + 1 >= len(lines):
            continue
        start_text, end_text = [part.strip() for part in lines[time_index].split(" --> ", 1)]
        start_ms = _parse_srt_timestamp(start_text)
        end_ms = _parse_srt_timestamp(end_text)
        caption = " ".join(lines[time_index + 1:]).strip()
        if caption and end_ms > start_ms:
            events.append((start_ms, end_ms, block_index, caption))

    boundaries = sorted({point for start, end, _, _ in events for point in (start, end)})
    segments: list[tuple[int, int, str]] = []
    for start_ms, end_ms in zip(boundaries, boundaries[1:]):
        active = [event for event in events if event[0] <= start_ms < event[1]]
        if not active:
            continue
        active.sort(key=lambda event: event[2])
        captions: list[str] = []
        for _, _, _, caption in active:
            if caption not in captions:
                captions.append(caption)
        merged = " ".join(captions).replace("\n", " ").replace("\r", " ")
        merged = re.sub(r"\s+", " ", merged).strip()
        if segments and segments[-1][1] == start_ms and segments[-1][2] == merged:
            segments[-1] = (segments[-1][0], end_ms, merged)
        else:
            segments.append((start_ms, end_ms, merged))

    output_blocks = []
    for index, (start_ms, end_ms, caption) in enumerate(segments, start=1):
        output_blocks.append(
            f"{index}\n"
            f"{_format_srt_timestamp(start_ms)} --> {_format_srt_timestamp(end_ms)}\n"
            f"{caption}"
        )
    destination.write_text("\n\n".join(output_blocks) + "\n", encoding="utf-8-sig")
    return destination


def build_final_video(plan: dict, clips: list[Path], project_root: Path) -> Path:
    output = resolve_path(plan["output_video"], project_root)
    output.parent.mkdir(parents=True, exist_ok=True)
    concat_list = output.parent / "concat_list.txt"
    write_concat_list(clips, concat_list)

    subtitle_path = resolve_path(plan["source_srt"], project_root)
    audio_path = resolve_path(plan["source_audio"], project_root)
    if not subtitle_path.exists():
        raise FileNotFoundError(f"字幕文件不存在: {subtitle_path}")
    if not audio_path.exists():
        raise FileNotFoundError(f"音频文件不存在: {audio_path}")

    style = plan.get("subtitle_style", {})
    single_line_subtitle_path = output.parent / f"{subtitle_path.stem}.singleline.srt"
    write_single_line_srt(subtitle_path, single_line_subtitle_path)
    force_style = ",".join(
        [
            f"FontName={style.get('font_name', 'Microsoft YaHei')}",
            f"FontSize={style.get('font_size', 22)}",
            f"PrimaryColour={style.get('primary_colour', '&H00FFFFFF')}",
            f"OutlineColour={style.get('outline_colour', '&H80000000')}",
            "BorderStyle=1",
            f"Outline={style.get('outline', 2)}",
            f"Shadow={style.get('shadow', 0)}",
            f"Alignment={style.get('alignment', 2)}",
            f"MarginV={style.get('margin_v', 24)}",
            "WrapStyle=2",
        ]
    )
    subtitle_rel = os.path.relpath(single_line_subtitle_path, project_root).replace("\\", "/")
    subtitle_filter = f"subtitles={subtitle_rel}:force_style='{force_style}'"
    canvas_width = int(style.get("canvas_width", 1920))
    canvas_height = int(style.get("canvas_height", 1080))
    artwork_height = int(style.get("artwork_height", canvas_height))
    band_height = int(style.get("band_height", canvas_height - artwork_height))
    band_color = str(style.get("band_color", "#F6F1E3")).lstrip("#")
    # 先将白板片段等比例放入上方画布，再在底部添加固定字幕区，保持 16:9。
    video_filter = (
        f"scale={canvas_width}:{artwork_height}:force_original_aspect_ratio=decrease:"
        f"force_divisible_by=2,"
        f"pad={canvas_width}:{artwork_height}:(ow-iw)/2:0:color=0x{band_color},"
        f"pad={canvas_width}:{artwork_height + band_height}:0:0:color=0x{band_color},"
        f"setsar=1,{subtitle_filter}"
    )

    command = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-i",
        str(audio_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-vf",
        video_filter,
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "20",
        "-maxrate",
        "6000k",
        "-bufsize",
        "12000k",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-r",
        "30",
        "-g",
        "300",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-shortest",
        "-movflags",
        "+faststart",
        str(output),
    ]
    run_checked(command, "合成视频、音频和底部字幕")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description="生成带白板动画、音频和底部字幕的最终视频")
    parser.add_argument(
        "--plan",
        type=Path,
        required=True,
        help="分镜与素材配置 JSON",
    )
    args = parser.parse_args()
    plan_path = args.plan.resolve()
    plan = json.loads(plan_path.read_text(encoding="utf-8"))

    if not plan.get("scenes"):
        raise ValueError("分镜配置 scenes 不能为空")

    durations = [int(scene["duration_ms"]) for scene in plan["scenes"]]
    if sum(durations) != int(plan["scenes"][-1]["end_ms"]):
        raise ValueError("分镜总时长与最后一个场景的结束时间不一致")
    if any(scene["end_ms"] - scene["start_ms"] != scene["duration_ms"] for scene in plan["scenes"]):
        raise ValueError("存在场景 start/end/duration 不一致")

    clips_root = plan_path.parent / plan.get("clips_dir", "generated_clips")
    clips = generate_scene_clips(plan, plan_path, clips_root)
    final = build_final_video(plan, clips, plan_path.parent)
    print(f"\nFINAL_VIDEO={final.resolve()}", flush=True)


if __name__ == "__main__":
    main()
