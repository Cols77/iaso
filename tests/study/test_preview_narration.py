"""A design preview adds synchronized speech without changing its captions."""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from iaso import study
from iaso.study import living, video


@pytest.mark.sr("SR-495")
def test_preview_job_places_speech_in_each_caption_cue(repo, tmp_path, monkeypatch):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("The narration render requires ffmpeg")
    voice = tmp_path / "voice.py"
    voice.write_text(
        "import math, struct, sys, wave\n"
        "text = sys.stdin.read().strip()\n"
        "assert text in ('eye-ah-so reads this.', 'The second caption.')\n"
        "with wave.open(sys.argv[2], 'wb') as audio:\n"
        "    audio.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))\n"
        "    tone = 440 if text.startswith('eye') else 660\n"
        "    audio.writeframes(b''.join(struct.pack('<h', int(12000 * "
        "math.sin(2 * math.pi * tone * i / 24000))) for i in range(12000)))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("IASO_VOICE_CMD", f'"{sys.executable}" "{voice}"')
    slug = living.publish(repo, loop="sample", stage="plan", title="Design preview",
                          body="```video\nflow\n```", records=[])
    board = {"question": "What happens?", "goals": ["First", "Second"], "context": "Preview",
             "beats": [
                 {"shows": "First", "subtitle": "IASO reads this.", "seconds": 1.5},
                 {"shows": "Second", "subtitle": "The second caption.", "seconds": 1.5,
                  "recap": True},
             ]}
    video.storyboard(repo, slug, "flow", json.dumps(board))

    def silent_scene(scene: Path, folder: Path) -> Path:
        output = folder / "manim.mp4"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i",
                        "color=black:s=160x90:d=3", "-c:v", "mpeg4", str(output)], check=True)
        return output

    monkeypatch.setattr(video, "run_manim", silent_scene)
    monkeypatch.setattr(video, "extract_frames", lambda *args: [])
    video.job(repo, slug, "flow")

    clip = study.get(repo, slug)["clips"]["flow"]
    assert clip["state"] == "checking", clip["reason"]
    assert video.path(repo, slug, "flow", ".vtt").read_text() == video.vtt(board)
    pcm = subprocess.check_output(
        [ffmpeg, "-v", "error", "-i", str(video.path(repo, slug, "flow", ".mp4")),
         "-map", "0:a:0", "-ar", "24000", "-f", "s16le", "pipe:1"]
    )

    def peak(at: float) -> int:
        sample = int(at * 24000)
        return max(abs(val) for val in struct.unpack_from("<2400h", pcm, sample * 2))

    assert peak(0.1) > 8000
    assert peak(0.9) < 500
    assert peak(1.6) > 8000
