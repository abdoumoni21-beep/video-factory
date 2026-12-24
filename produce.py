"""Video factory: script -> English voice -> stock footage -> captions -> 9:16 MP4."""
import asyncio
import math
import os
import re
import subprocess
import sys
import time

import requests

W, H, FPS = 1080, 1920, 30
SEG = 5.0  # seconds per footage segment
TAIL = 0.4  # extra seconds after the last word

VOICE = os.environ.get("VOICE", "").strip() or "en-US-ChristopherNeural"
SCRIPT = os.environ.get("SCRIPT", "").strip()
QUERY = os.environ.get("MEDIA_QUERY", "").strip() or "nature"
PEXELS = os.environ.get("PEXELS_API_KEY", "").strip()
WORK = "work"
OUT = "out"
COLORS = ["0x0f172a", "0x1e1b4b", "0x064e3b", "0x4c0519", "0x1c1917"]


def run(cmd):
    print("$", " ".join(cmd[:8]), "...", flush=True)
    subprocess.run(cmd, check=True)


def duration(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path],
        capture_output=True, text=True, check=True)
    return float(r.stdout.strip())


def split_sentences(text):
    parts = re.split(r"\n+|(?<=[.!?؟…])\s+", text)
    return [p.strip() for p in parts if p.strip()]


def synth(text, path):
    """Text to speech with edge-tts (retries a few times)."""
    import edge_tts

    async def go():
        await edge_tts.Communicate(text, VOICE).save(path)

    for attempt in range(3):
        try:
            asyncio.run(go())
            return
        except Exception as e:  # network hiccup
            print("TTS retry", attempt + 1, e, flush=True)
            time.sleep(2)
    raise RuntimeError("TTS failed")


def ass_time(t):
    h = int(t // 3600)
    m = int(t % 3600 // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_ass(timeline, path):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans,84,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,80,80,480,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for text, start, dur in timeline:
        words = text.split()
        chunks = [" ".join(words[i:i + 4]) for i in range(0, len(words), 4)]
        total_chars = sum(len(c) for c in chunks) or 1
        t = start
        for c in chunks:
            d = dur * len(c) / total_chars
            clean = c.replace("{", "(").replace("}", ")").replace("\\", "")
            lines.append(
                f"Dialogue: 0,{ass_time(t)},{ass_time(t + d)},Default,,0,0,0,,{clean}")
            t += d
    with open(path, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")


def fetch_clips(count):
    """Download portrait stock clips from Pexels. Returns a list of file paths."""
    if not PEXELS:
        print("No PEXELS_API_KEY: using plain backgrounds", flush=True)
        return []
    try:
        r = requests.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": PEXELS},
            params={"query": QUERY, "orientation": "portrait", "per_page": 15},
            timeout=30)
        r.raise_for_status()
        videos = r.json().get("videos", [])
    except Exception as e:
        print("Pexels failed:", e, flush=True)
        return []
    paths = []
    for v in videos:
        if len(paths) >= count:
            break
        files = [f for f in v.get("video_files", [])
                 if f.get("file_type") == "video/mp4" and f.get("width")]
        if not files:
            continue
        big = [f for f in files if f["width"] >= 1080]
        f = min(big, key=lambda x: x["width"]) if big else max(files, key=lambda x: x["width"])
        p = f"{WORK}/clip{len(paths)}.mp4"
        try:
            with requests.get(f["link"], stream=True, timeout=60) as resp:
                resp.raise_for_status()
                with open(p, "wb") as out:
                    for chunk in resp.iter_content(1 << 20):
                        out.write(chunk)
            paths.append(p)
        except Exception as e:
            print("Clip download failed:", e, flush=True)
    return paths


def make_segments(clips, total_video):
    n = max(1, math.ceil(total_video / SEG))
    enc = ["-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
           "-pix_fmt", "yuv420p"]
    segs = []
    for i in range(n):
        length = min(SEG, total_video - i * SEG)
        seg = f"{WORK}/seg{i}.mp4"
        if clips:
            clip = clips[i % len(clips)]
            vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{H},fps={FPS},setsar=1,"
                  f"tpad=stop_mode=clone:stop_duration={length}")
            run(["ffmpeg", "-y", "-loglevel", "error", "-i", clip, "-t", f"{length:.3f}",
                 "-vf", vf] + enc + [seg])
        else:
            color = COLORS[i % len(COLORS)]
            run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                 f"color=c={color}:s={W}x{H}:r={FPS}", "-t", f"{length:.3f}"] + enc + [seg])
        segs.append(seg)
    return segs


def write_concat(paths, listfile):
    with open(listfile, "w") as f:
        for p in paths:
            f.write(f"file '{os.path.abspath(p)}'\n")


def main():
    if not SCRIPT:
        sys.exit("SCRIPT is empty")
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)

    # 1) voice, one sentence at a time so we know exact timings
    sentences = split_sentences(SCRIPT)
    timeline, wavs, t = [], [], 0.0
    for i, s in enumerate(sentences):
        mp3, wav = f"{WORK}/s{i}.mp3", f"{WORK}/s{i}.wav"
        synth(s, mp3)
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ar", "44100",
             "-ac", "1", "-c:a", "pcm_s16le", wav])
        d = duration(wav)
        timeline.append((s, t, d))
        wavs.append(wav)
        t += d
    total = t
    write_concat(wavs, f"{WORK}/voice.txt")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i",
         f"{WORK}/voice.txt", "-c", "copy", f"{WORK}/voice.wav"])

    # 2) captions
    build_ass(timeline, "captions.ass")

    # 3) footage
    total_video = total + TAIL
    clips = fetch_clips(math.ceil(total_video / SEG))
    segs = make_segments(clips, total_video)
    write_concat(segs, f"{WORK}/segs.txt")
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i",
         f"{WORK}/segs.txt", "-c", "copy", f"{WORK}/video.mp4"])

    # 4) final mix: video + captions + voice (+ optional music.mp3 in the repo)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", f"{WORK}/video.mp4",
           "-i", f"{WORK}/voice.wav"]
    fc = "[0:v]ass=captions.ass[v];"
    if os.path.exists("music.mp3"):
        cmd += ["-stream_loop", "-1", "-i", "music.mp3"]
        fc += ("[1:a]apad[va];[2:a]volume=0.12[m];"
               "[va][m]amix=inputs=2:duration=first:dropout_transition=0[a]")
    else:
        fc += "[1:a]apad[a]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]",
            "-t", f"{total_video:.3f}", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", f"{OUT}/video.mp4"]
    run(cmd)
    print(f"Done: {OUT}/video.mp4 ({total_video:.1f}s)", flush=True)


if __name__ == "__main__":
    main()
