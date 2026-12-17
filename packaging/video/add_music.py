"""Lays music under the video. From the repository root:

    .venv/Scripts/python packaging/video/add_music.py film.mp4 song.mp3 out.mp4

The song is repeated or cut to the film's length, faded in and out. Beside
out.mp4 comes out-github.mp4, below the 10 MB GitHub takes as an attachment.
Use only music whose licence allows it, and keep the song itself out of the
repository.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

FADE_IN, FADE_OUT = 1.0, 4.0        # seconds
LOUDNESS = -18                      # LUFS, quiet enough to sit behind
GITHUB_BITS = 9.5e6 * 8             # the whole file


def length(path: str) -> float:
    return float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", path],
        check=True, capture_output=True, text=True).stdout)


def add_music(film: str, song: str, out: str):
    whole = length(film)
    sound = (f"aloop=loop=-1:size=2000000000,atrim=0:{whole},"
             f"loudnorm=I={LOUDNESS}:TP=-1.5,aresample=48000,"
             f"afade=t=in:d={FADE_IN},"
             f"afade=t=out:st={whole - FADE_OUT}:d={FADE_OUT}")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", film, "-i", song,
         "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", sound,
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out],
        check=True)


def for_github(film: str) -> str:
    out = os.path.splitext(film)[0] + "-github.mp4"
    sound = 128_000
    rate = int(GITHUB_BITS / length(film)) - sound
    with tempfile.TemporaryDirectory() as tmp:
        for n, rest in ((1, ["-an", "-f", "null", os.devnull]),
                        (2, ["-c:a", "aac", "-b:a", str(sound),
                             "-movflags", "+faststart", out])):
            subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", film,
                 "-c:v", "libx264", "-preset", "veryslow", "-tune",
                 "animation", "-b:v", str(rate), "-pix_fmt", "yuv420p",
                 "-pass", str(n), "-passlogfile", os.path.join(tmp, "pass"),
                 *rest], check=True)
    return out


if __name__ == "__main__":
    add_music(*sys.argv[1:4])
    for_github(sys.argv[3])
