"""
Mind Unlocked — cinematic story Reel builder
Run from app/: python main.py
Requires: edge-tts, Pillow, requests (requests optional for non-storyboard topics)
FFmpeg + FFprobe must be installed on the runner.

For the Deja Vu topic, storyboard panels in assets/ are cropped into story
scenes. Captions are rendered as independent transparent overlays after scene
crossfades, preventing duplicate/ghosted subtitles during transitions.
"""

import asyncio
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

import edge_tts
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from content import TOPICS

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
OUT = BASE / "output"
STORYBOARD = ASSETS / "deja_vu_storyboard.png"

W, H, FPS = 1080, 1920, 30
VOICE = "hi-IN-MadhurNeural"
VOICE_RATE = "-4%"
VOICE_PITCH = "+0Hz"
GOLD = (245, 196, 102)
WHITE = (250, 248, 242)
MUTED = (193, 205, 219)
DARK = (5, 10, 20)

FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
]

# Six panels, in reading order: left-to-right, top-to-bottom.
# Coordinates are normalized against the supplied 1199 x 1312 storyboard.
PANEL_BOXES = [
    (5, 5, 579, 431),
    (589, 5, 1193, 431),
    (5, 443, 579, 847),
    (589, 443, 1193, 847),
    (5, 859, 579, 1307),
    (589, 859, 1193, 1307),
]

def log(msg):
    print(f"[MindUnlocked] {msg}", flush=True)

def run(cmd):
    subprocess.run([str(x) for x in cmd], check=True)

def font(size):
    for p in FONT_PATHS:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()

def split_sentences(text):
    parts = re.split(r"(?<=[.!?।])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]

def duration(path):
    raw = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ], text=True).strip()
    value = float(raw)
    if value <= 0:
        raise RuntimeError(f"Invalid duration: {path}")
    return value

def clean_output():
    OUT.mkdir(parents=True, exist_ok=True)
    for p in OUT.iterdir():
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()

def crop_panels():
    if not STORYBOARD.exists():
        raise FileNotFoundError(
            "Missing app/assets/deja_vu_storyboard.png. "
            "Upload the supplied storyboard image into this exact path."
        )
    with Image.open(STORYBOARD) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        panels = []
        for i, box in enumerate(PANEL_BOXES, 1):
            panel = im.crop(box)
            # Remove any black separator edge left by the contact-sheet layout.
            panel = panel.crop((3, 3, panel.width - 3, panel.height - 3))
            path = OUT / f"story_panel_{i:02d}.jpg"
            panel.save(path, quality=94)
            panels.append(path)
    return panels

def fit_cover(image, size):
    sw, sh = size
    scale = max(sw / image.width, sh / image.height)
    resized = image.resize((int(image.width * scale), int(image.height * scale)),
                           Image.Resampling.LANCZOS)
    x = (resized.width - sw) // 2
    y = (resized.height - sh) // 2
    return resized.crop((x, y, x + sw, y + sh))

def wrap_text(draw, text, face, max_width):
    words = text.split()
    lines, line = [], ""
    for word in words:
        test = word if not line else line + " " + word
        if draw.textbbox((0, 0), test, font=face)[2] <= max_width:
            line = test
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines

def rounded_gradient(canvas, box, radius=34):
    x1, y1, x2, y2 = box
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle(box, radius=radius, fill=(4, 8, 16, 218),
                        outline=(245, 196, 102, 210), width=2)
    canvas.alpha_composite(layer)

def create_caption_overlay(sentence, scene_no):
    """Create a transparent caption layer, composited after all scene transitions."""
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card = (54, 1510, 1026, 1832)
    rounded_gradient(overlay, card, 34)
    draw = ImageDraw.Draw(overlay)
    face = font(47)
    lines = wrap_text(draw, sentence, face, 850)
    if len(lines) > 3:
        face = font(41)
        lines = wrap_text(draw, sentence, face, 850)
    if len(lines) > 4:
        face = font(36)
        lines = wrap_text(draw, sentence, face, 850)
    line_h = int(face.size * 1.28)
    total_h = len(lines[:4]) * line_h
    y = card[1] + (card[3] - card[1] - total_h) // 2
    for line in lines[:4]:
        bbox = draw.textbbox((0, 0), line, font=face, stroke_width=1)
        x = (W - (bbox[2] - bbox[0])) // 2
        draw.text((x, y), line, font=face, fill=WHITE,
                  stroke_width=1, stroke_fill=(0, 0, 0))
        y += line_h
    path = OUT / f"caption_{scene_no:02d}.png"
    overlay.save(path)
    return path


def make_vertical_scene(panel_path, scene_no, total, sentence, topic_title):
    with Image.open(panel_path) as im:
        panel = ImageOps.exif_transpose(im).convert("RGB")

    # Fill the portrait canvas with a softened extension of the panel.
    blurred = fit_cover(panel, (W, H)).filter(ImageFilter.GaussianBlur(34))
    blurred = ImageEnhance.Brightness(blurred).enhance(0.34)
    canvas = blurred.convert("RGBA")

    # Main sharp cinematic panel: preserve the entire original panel, no severe crop.
    max_w, max_h = 1000, 1120
    scale = min(max_w / panel.width, max_h / panel.height)
    sharp = panel.resize((int(panel.width * scale), int(panel.height * scale)),
                         Image.Resampling.LANCZOS)
    # Gentle cinematic grade on the sharp panel.
    sharp = ImageEnhance.Contrast(sharp).enhance(1.08)
    sharp = ImageEnhance.Color(sharp).enhance(0.92)
    px = (W - sharp.width) // 2
    py = 360 + (1120 - sharp.height) // 2

    # Soft shadow and framed image.
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle((px - 8, py - 8, px + sharp.width + 8, py + sharp.height + 8),
                         radius=30, fill=(0, 0, 0, 170))
    shadow = shadow.filter(ImageFilter.GaussianBlur(20))
    canvas.alpha_composite(shadow)
    mask = Image.new("L", sharp.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, sharp.width - 1, sharp.height - 1),
                                           radius=24, fill=255)
    canvas.paste(sharp.convert("RGBA"), (px, py), mask)

    draw = ImageDraw.Draw(canvas)
    draw.text((68, 92), "MIND UNLOCKED", font=font(42), fill=GOLD)
    draw.text((70, 151), "PSYCHOLOGY  •  MIND MYSTERIES",
              font=font(22), fill=MUTED)
    draw.line((70, 205, 1010, 205), fill=(245, 196, 102, 150), width=2)

    # Captions are composited only after scene crossfades, preventing double-text ghosting.
    # Tiny scene progress line, separate from the caption.
    draw.rounded_rectangle((70, 1880, 1010, 1888), radius=4, fill=(65, 76, 94))
    draw.rounded_rectangle((70, 1880, 70 + int(940 * scene_no / total), 1888),
                           radius=4, fill=GOLD)

    out = OUT / f"scene_{scene_no:02d}.png"
    canvas.convert("RGB").save(out, quality=95)
    return out

async def tts_to_file(text, target):
    comm = edge_tts.Communicate(text, VOICE, rate=VOICE_RATE, pitch=VOICE_PITCH)
    with target.open("wb") as f:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
    if not target.exists() or target.stat().st_size < 1000:
        raise RuntimeError("TTS returned an empty audio file.")

def create_voice(text, target):
    error = None
    for attempt in range(1, 4):
        try:
            if target.exists():
                target.unlink()
            log(f"Generating Hindi male narration ({attempt}/3)")
            asyncio.run(tts_to_file(text, target))
            return
        except Exception as exc:
            error = exc
            log(f"TTS attempt {attempt} failed: {exc}")
            time.sleep(attempt * 3)
    raise RuntimeError(f"Could not generate voice after 3 attempts: {error}")

def create_scene_clip(image_path, audio_path, clip_path, clip_duration):
    # Slow Ken Burns zoom, alternating drift direction per scene.
    direction = "1" if int(re.search(r"scene_(\d+)", image_path.name).group(1)) % 2 else "-1"
    # A visible but restrained Ken Burns push-in on every short scene.
    # Resetting per scene keeps the motion continuous without an abrupt jump.
    zoom_expr = "min(zoom+0.00042,1.085)"
    x_expr = f"iw/2-(iw/zoom/2)+({direction})*iw*0.024*sin(on/210)"
    y_expr = "ih/2-(ih/zoom/2)+ih*0.016*sin(on/260)"
    vf = (
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':"
        f"d=1:s={W}x{H}:fps={FPS},format=yuv420p"
    )
    run([
        "ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", image_path,
        "-i", audio_path, "-t", f"{clip_duration:.3f}",
        "-vf", vf, "-map", "0:v:0", "-map", "1:a:0",
        "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest",
        "-movflags", "+faststart", clip_path
    ])

def build(topic):
    narration = str(topic.get("narration", "")).strip()
    sentences = split_sentences(narration)
    if not sentences:
        raise ValueError("Topic narration is empty.")

    title = str(topic.get("title", "")).lower()
    if "deja" in title or "déjà" in title:
        panels = crop_panels()
        log("Using the six-panel consistent-character Deja Vu storyboard.")
    else:
        # Don't misleadingly reuse the Deja Vu character storyboard for another topic.
        raise RuntimeError(
            "This cinematic sample currently contains Deja Vu visuals only. "
            "Set the Deja Vu topic first; create a separate storyboard asset "
            "before enabling other topics."
        )

    clips = []
    caption_overlays = []
    for idx, sentence in enumerate(sentences, 1):
        panel = panels[min(idx - 1, len(panels) - 1)]
        scene = make_vertical_scene(panel, idx, len(sentences), sentence, topic.get("title", ""))
        caption_overlays.append(create_caption_overlay(sentence, idx))
        mp3 = OUT / f"voice_{idx:02d}.mp3"
        create_voice(sentence, mp3)
        wav = OUT / f"voice_{idx:02d}.wav"
        run(["ffmpeg", "-y", "-i", mp3, "-ar", "48000", "-ac", "2",
             "-c:a", "pcm_s16le", wav])
        clip = OUT / f"clip_{idx:02d}.mp4"
        create_scene_clip(scene, wav, clip, duration(wav))
        clips.append(clip)

    # Join scenes with short video and audio crossfades instead of abrupt cuts.
    final = OUT / "reel.mp4"
    overlap = 0.45
    clip_durations = [duration(OUT / f"voice_{i:02d}.wav")
                      for i in range(1, len(clips) + 1)]
    # Create an original, quiet ambient bed locally with FFmpeg (no copyrighted track).
    total_audio = sum(clip_durations) - overlap * max(0, len(clips) - 1)
    music = OUT / "ambient_bed.wav"
    music_expr = (
        "aevalsrc=0.020*sin(2*PI*110*t)+0.014*sin(2*PI*164.81*t)+"
        "0.010*sin(2*PI*220*t):s=48000:d=" + f"{total_audio:.3f}"
    )
    run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", music_expr,
        "-af", f"lowpass=f=900,afade=t=in:st=0:d=1.2,"
              f"afade=t=out:st={max(0.0, total_audio - 1.5):.3f}:d=1.5,volume=0.55",
        "-c:a", "pcm_s16le", music
    ])

    cmd = ["ffmpeg", "-y"]
    for clip in clips:
        cmd += ["-i", clip]
    music_input = len(clips)
    cmd += ["-i", music]
    graph = []
    for i in range(len(clips)):
        graph.append(
            f"[{i}:v]fps={FPS},scale={W}:{H}:flags=lanczos,setsar=1,format=yuv420p[v{i}]"
        )
    if len(clips) == 1:
        graph.append("[v0]null[vbase]")
        graph.append(
            f"[0:a][{music_input}:a]amix=inputs=2:duration=first:"
            "weights='1 0.16':normalize=0,alimiter=limit=0.95[aout]"
        )
    else:
        cumulative = clip_durations[0]
        previous = "v0"
        audio_previous = "0:a"
        for i in range(1, len(clips)):
            offset = max(0.0, cumulative - overlap * i)
            next_video = f"vx{i}"
            next_audio = f"ax{i}"
            graph.append(
                f"[{previous}][v{i}]xfade=transition=fade:duration={overlap}:"
                f"offset={offset:.3f}[{next_video}]"
            )
            graph.append(
                f"[{audio_previous}][{i}:a]acrossfade=d={overlap}:c1=tri:c2=tri[{next_audio}]"
            )
            previous = next_video
            audio_previous = next_audio
            cumulative += clip_durations[i]
        graph.append(f"[{previous}]null[vbase]")
        graph.append(
            f"[{audio_previous}][{music_input}:a]amix=inputs=2:duration=first:"
            "weights='1 0.16':normalize=0,alimiter=limit=0.95[aout]"
        )
    # Switch captions at the midpoint of each visual crossfade.
    # This ensures only one caption is visible at any instant.
    caption_switches = []
    elapsed = 0.0
    for i, clip_len in enumerate(clip_durations[:-1]):
        elapsed += clip_len
        caption_switches.append(max(0.0, elapsed - overlap * (i + 1) + overlap / 2))

    for overlay_path in caption_overlays:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-i", overlay_path]
    video_label = "vbase"
    for i, switch in enumerate(caption_switches):
        start = 0.0 if i == 0 else caption_switches[i - 1]
        end = switch
        next_label = f"vsub{i}"
        input_index = music_input + 1 + i
        graph.append(
            f"[{video_label}][{input_index}:v]overlay=0:0:"
            f"enable='between(t,{start:.3f},{end:.3f})':eof_action=pass"
            f"[{next_label}]"
        )
        video_label = next_label
    final_start = caption_switches[-1] if caption_switches else 0.0
    final_input = music_input + len(caption_overlays)
    if caption_overlays:
        graph.append(
            f"[{video_label}][{final_input}:v]overlay=0:0:"
            f"enable='gte(t,{final_start:.3f})':eof_action=pass[vout]"
        )
    else:
        graph.append("[vbase]null[vout]")

    cmd += [
        "-filter_complex", ";".join(graph),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", final
    ]
    run(cmd)

    if not final.exists() or final.stat().st_size < 50000:
        raise RuntimeError("Final MP4 failed validation.")
    total = duration(final)
    (OUT / "caption.txt").write_text(
        topic.get("caption", "") + "\n\n" + narration + "\n\nSource: " +
        topic.get("source", "Not provided"), encoding="utf-8"
    )
    log(f"SUCCESS: {final} | {W}x{H} | {FPS} FPS | {total:.1f}s")
    log("Captions are independently composited after transitions to prevent ghosting.")
    return final

def main():
    if not TOPICS:
        raise RuntimeError("No topics found in content.py")
    clean_output()
    # This first cinematic sample intentionally selects Deja Vu so the matching
    # storyboard and narration stay aligned. Other topics need their own assets.
    topic = next((t for t in TOPICS if "deja" in str(t.get("title", "")).lower()
                  or "déjà" in str(t.get("title", "")).lower()), TOPICS[0])
    log(f"Selected topic: {topic.get('title', 'Untitled')}")
    build(topic)

if __name__ == "__main__":
    main()
    
