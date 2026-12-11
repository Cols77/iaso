"""Read a design preview's timed captions using the README video's TTS workflow."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

VOICE_MODEL = "en_GB-cori-medium.onnx"


def _command() -> list[str]:
    if configured := os.environ.get("IASO_VOICE_CMD"):
        return shlex.split(configured)
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    voice = data / "iaso" / "voice"
    model = voice / VOICE_MODEL
    local = voice / ".venv" / ("Scripts/piper.exe" if os.name == "nt" else "bin/piper")
    piper = str(local) if local.is_file() else shutil.which("piper")
    if not piper or not model.is_file():
        raise RuntimeError("design preview narration needs Piper and the Cori voice, "
                           "or IASO_VOICE_CMD set to a local speech command")
    return [piper, "-m", str(model), "--length-scale", "0.92"]


def _run(command: list[str], step: str, data: str | None = None) -> None:
    result = subprocess.run(command, input=data, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=60)
    if result.returncode:
        errors = result.stderr.strip().splitlines()
        raise RuntimeError(f"{step}: {errors[-1] if errors else 'command failed'}")


def add_to_video(mp4: Path, cues: list[dict[str, Any]], folder: Path) -> Path:
    """Mux one spoken caption per cue while keeping the animation and caption timing."""
    command = _command()
    if not command:
        raise RuntimeError("IASO_VOICE_CMD has no command")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("design preview narration needs ffmpeg to add the audio track")
    inputs, filters, tracks = [], [], []
    for index, cue in enumerate(cues, 1):
        audio = folder / f"voice-{index}.wav"
        spoken = re.sub(r"\bIASO\b", "eye-ah-so", cue["text"], flags=re.IGNORECASE)
        _run([*command, "-f", str(audio)], f"text to speech for beat {index}", spoken + "\n")
        with wave.open(str(audio)) as samples:
            duration = samples.getnframes() / samples.getframerate()
        if duration <= 0:
            raise RuntimeError(f"text to speech made no audio for beat {index}")

        length = cue["end"] - cue["start"]
        # Leave a short pause between beats. Speed up long readings so every word fits.
        tempo = max(1.0, duration / (length - 0.12))
        delay = round(cue["start"] * 1000)
        track = f"[beat{index}]"
        inputs.extend(("-i", str(audio)))
        filters.append(f"[{index}:a]aresample=24000,aformat=channel_layouts=mono,"
                       f"atempo={tempo:.6f},atrim=duration={length:.6f},"
                       f"adelay={delay}:all=1{track}")
        tracks.append(track)

    filters.append("".join(tracks) + f"amix=inputs={len(tracks)}:normalize=0,"
                   f"apad=whole_dur={cues[-1]['end']:.6f}[speech]")
    output = folder / "narrated.mp4"
    _run([ffmpeg, "-nostdin", "-v", "error", "-i", str(mp4), *inputs,
          "-filter_complex", ";".join(filters), "-map", "0:v:0", "-map", "[speech]",
          "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart", str(output)],
         "adding speech to the clip")
    return output
