"""
Mind Unlocked — cinematic story Reel builder
Run from app/: python main.py
Requires: Pillow, Mithi v2 Flash dependencies, FFmpeg + FFprobe
FFmpeg + FFprobe must be installed on the runner.

For the Deja Vu topic, storyboard panels in assets/ are cropped into story
scenes. Captions are rendered as independent transparent overlays after scene
crossfades, preventing duplicate/ghosted subtitles during transitions.
"""

import random
import re
import shutil
import subprocess
import time
from pathlib import Path
import importlib.util
import sys

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from content import TOPICS

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
OUT = BASE / "output"
STORYBOARD = ASSETS / "deja_vu_storyboard.png"

W, H, FPS = 1080, 1920, 30
TTS_REPO = "Oomni/mithi-v2-flash"
TTS_DIR = BASE / "models" / "mithi-v2-flash"
TTS_VOICE = "vaidehi"
TTS_LANGUAGE = "hi"
GOLD = (245, 196, 102)
WHITE = (250, 248, 242)
MUTED = (193, 205, 219)
DARK = (5, 10, 20)

FONT_PATHS = [
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf",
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
    # Devanagari font for Hindi captions.
    for p in FONT_PATHS:
        if Path(p).exists():
            return ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.RAQM)
    return ImageFont.load_default()

LATIN_FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
]

def latin_font(size):
    # Use a Latin-capable font for the English brand header; the Devanagari
    # font intentionally used for Hindi captions may not contain Latin glyphs.
    for p in LATIN_FONT_PATHS:
        if Path(p).exists():
            return ImageFont.truetype(p, size, layout_engine=ImageFont.Layout.RAQM)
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
    draw.text((68, 92), "MIND UNLOCKED", font=latin_font(42), fill=GOLD)
    draw.text((70, 151), "PSYCHOLOGY  •  MIND MYSTERIES",
              font=latin_font(22), fill=MUTED)
    draw.line((70, 205, 1010, 205), fill=(245, 196, 102, 150), width=2)

    # Captions are composited only after scene crossfades, preventing double-text ghosting.
    # Tiny scene progress line, separate from the caption.
    draw.rounded_rectangle((70, 1880, 1010, 1888), radius=4, fill=(65, 76, 94))
    draw.rounded_rectangle((70, 1880, 70 + int(940 * scene_no / total), 1888),
                           radius=4, fill=GOLD)

    out = OUT / f"scene_{scene_no:02d}.png"
    canvas.convert("RGB").save(out, quality=95)
    return out

def load_mithi():
    """Download and load the free open-source Mithi Hindi TTS model once."""
    global _MITHI_TTS
    if "_MITHI_TTS" in globals():
        return _MITHI_TTS

    from huggingface_hub import snapshot_download

    TTS_DIR.mkdir(parents=True, exist_ok=True)
    log("Preparing Mithi v2 Flash Hindi voice model (first run downloads ~200 MB).")
    snapshot_download(
        repo_id=TTS_REPO,
        local_dir=str(TTS_DIR),
        ignore_patterns=["README.md", "assets/**", ".gitattributes"],
    )

    model_script = TTS_DIR / "run.py"
    if not model_script.exists():
        raise FileNotFoundError("Mithi model download did not include run.py.")
    spec = importlib.util.spec_from_file_location("mithi_v2_runtime", model_script)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load Mithi TTS runtime.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    import torch
    torch.set_num_threads(min(4, torch.get_num_threads()))
    _MITHI_TTS = module.Mithi(str(TTS_DIR), device="cpu")
    return _MITHI_TTS


def create_voice(text, target):
    """Generate one continuous Hindi narration track with Mithi v2 Flash."""
    error = None
    for attempt in range(1, 3):
        try:
            if target.exists():
                target.unlink()
            log(f"Generating Hindi narration with Mithi v2 Flash / {TTS_VOICE} ({attempt}/2)")
            tts = load_mithi()
            audio = tts.synthesize(text, lang=TTS_LANGUAGE, voice=TTS_VOICE)
            tts.save(audio, str(target))
            if not target.exists() or target.stat().st_size < 1000:
                raise RuntimeError("Mithi returned an empty audio file.")
            return
        except Exception as exc:
            error = exc
            log(f"Mithi TTS attempt {attempt} failed: {exc}")
            time.sleep(attempt * 2)
    raise RuntimeError(f"Could not generate Hindi narration with Mithi: {error}")


def create_scene_clip(image_path, clip_path, clip_duration):
    # Stronger continuous Ken Burns movement; subtitles are added after transitions.
    scene_no = int(re.search(r"scene_(\d+)", image_path.name).group(1))
    direction = "1" if scene_no % 2 else "-1"
    zoom_expr = "min(zoom+0.00095,1.14)"
    x_expr = f"iw/2-(iw/zoom/2)+({direction})*iw*0.035*sin(on/180)"
    y_expr = "ih/2-(ih/zoom/2)+ih*0.022*sin(on/230)"
    vf = (
        f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':"
        f"d=1:s={W}x{H}:fps={FPS},format=yuv420p"
    )
    run([
        "ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-i", image_path,
        "-t", f"{clip_duration:.3f}", "-vf", vf, "-an",
        "-r", str(FPS), "-c:v", "libx264", "-preset", "medium",
        "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        clip_path
    ])

def build(topic):
    narration = str(topic.get("narration", "")).strip()
    sentences = split_sentences(narration)
    if not sentences:
        raise ValueError("Topic narration is empty.")

    title = str(topic.get("title", "")).lower()
    if "deja" in title or "déjà" in title:
        panels = crop_panels()
        log("Using six distinct storyboard panels for six short visual beats.")
    else:
        raise RuntimeError(
            "This sample currently has Deja Vu visuals only. "
            "Add a matching storyboard before enabling another topic."
        )

    if len(sentences) != len(panels):
        raise ValueError(
            f"Deja Vu needs exactly {len(panels)} narration beats; "
            f"received {len(sentences)}. Keep one short line per storyboard panel."
        )

    # One uninterrupted TTS generation preserves prosody and pitch across the reel.
    narration_audio = OUT / "narration.wav"
    create_voice(narration, narration_audio)
    total_audio = duration(narration_audio)

    # Give each of the six unique storyboard panels its own timed beat.
    word_counts = [max(1, len(s.split())) for s in sentences]
    total_words = sum(word_counts)
    overlap = 0.24
    transition_total = overlap * (len(sentences) - 1)
    scene_durations = [
        max(2.0, (total_audio + transition_total) * count / total_words)
        for count in word_counts
    ]
    # Normalize to narration length plus the planned visual overlap.
    target_sum = total_audio + transition_total
    scale = target_sum / sum(scene_durations)
    scene_durations = [d * scale for d in scene_durations]

    clips, caption_overlays = [], []
    for idx, (sentence, panel) in enumerate(zip(sentences, panels), 1):
        scene = make_vertical_scene(panel, idx, len(sentences), sentence,
                                    topic.get("title", ""))
        caption_overlays.append(create_caption_overlay(sentence, idx))
        clip = OUT / f"clip_{idx:02d}.mp4"
        create_scene_clip(scene, clip, scene_durations[idx - 1])
        clips.append(clip)

    final = OUT / "reel.mp4"
    clip_durations = [duration(p) for p in clips]
    cmd = ["ffmpeg", "-y"]
    for clip in clips:
        cmd += ["-i", clip]
    narration_input = len(clips)
    cmd += ["-i", narration_audio]

    graph = []
    for i in range(len(clips)):
        graph.append(
            f"[{i}:v]fps={FPS},scale={W}:{H}:flags=lanczos,setsar=1,format=yuv420p[v{i}]"
        )

    caption_switches = []
    if len(clips) == 1:
        graph.append("[v0]null[vbase]")
    else:
        cumulative = clip_durations[0]
        previous = "v0"
        for i in range(1, len(clips)):
            offset = max(0.0, cumulative - overlap * i)
            caption_switches.append(offset + overlap / 2)
            next_video = f"vx{i}"
            graph.append(
                f"[{previous}][v{i}]xfade=transition=fade:duration={overlap}:"
                f"offset={offset:.3f}[{next_video}]"
            )
            previous = next_video
            cumulative += clip_durations[i]
        graph.append(f"[{previous}]null[vbase]")

    # Add one caption layer at a time, after the video transitions. No duplicate text.
    for overlay_path in caption_overlays:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-i", overlay_path]
    video_label = "vbase"
    caption_edges = [0.0] + caption_switches + [total_audio + 0.5]
    for i in range(len(caption_overlays)):
        input_index = narration_input + 1 + i
        next_label = f"vcaption{i}"
        graph.append(
            f"[{video_label}][{input_index}:v]overlay=0:0:"
            f"enable='between(t,{caption_edges[i]:.3f},{caption_edges[i+1]:.3f})':"
            f"eof_action=pass[{next_label}]"
        )
        video_label = next_label
    graph.append(f"[{video_label}]null[vout]")
    graph.append(f"[{narration_input}:a]aresample=48000,alimiter=limit=0.95[aout]")

    cmd += [
        "-filter_complex", ";".join(graph),
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{total_audio:.3f}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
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
    log("Six unique visual beats; continuous narration; no synthetic drone/music.")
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
    
