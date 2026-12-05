import re 
import os
import asyncio
import subprocess
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import edge_tts

from content import TOPICS

OUT = Path("output")
OUT.mkdir(exist_ok=True)

W, H = 1080, 1920
BG = (12, 20, 42)
GOLD = (232, 190, 105)
WHITE = (250, 250, 245)

def get_font(size):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"
    ]
    for path in paths:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()

def create_scene(text, number):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle(
        (65, 150, 1015, 1770),
        radius=45, outline=GOLD, width=5
    )

    draw.text(
        (105, 230), "MIND UNLOCKED",
        font=get_font(48), fill=GOLD
    )

    lines = textwrap.wrap(text.upper(), width=18)
    font = get_font(85)
    heights = [
        draw.textbbox((0, 0), line, font=font)[3]
        for line in lines
    ]

    y = (H - sum(heights) - 30 * len(lines)) // 2

    for line, height in zip(lines, heights):
        box = draw.textbbox((0, 0), line, font=font)
        x = (W - (box[2] - box[0])) // 2
        draw.text((x, y), line, font=font, fill=WHITE)
        y += height + 30

    draw.text(
        (105, 1650), f"PSYCHOLOGY | FACTS | {number}/5",
        font=get_font(28), fill=GOLD
    )

    path = OUT / f"scene_{number}.png"
    image.save(path)
    return path

async def create_voice(text):
    voice = edge_tts.Communicate(
        text,
        "hi-IN-SwaraNeural",
        rate="-8%",
        pitch="-2Hz"
    )
    await voice.save(str(OUT / "voice.mp3"))

def build_video(topic):
    narration = topic["narration"].strip()

    # Split narration into spoken sentences
    captions = [
        part.strip()
        for part in re.split(r"(?<=[.!?।])\s+", narration)
        if part.strip()
    ]

    asyncio.run(create_voice(narration))
    audio = OUT / "voice.mp3"

    duration = float(subprocess.check_output([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(audio)
    ], text=True).strip())

    scenes = [
        create_scene(text, i + 1)
        for i, text in enumerate(captions)
    ]

    weights = [max(1, len(text.split())) for text in captions]
    total = sum(weights)
    durations = [
        duration * weight / total
        for weight in weights
    ]

    with open(OUT / "scenes.txt", "w") as file:
        for scene, seconds in zip(scenes, durations):
            file.write(f"file '{scene.resolve()}'\n")
            file.write(f"duration {seconds:.3f}\n")
        file.write(f"file '{scenes[-1].resolve()}'\n")

    subprocess.run([
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0",
        "-i", str(OUT / "scenes.txt"),
        "-i", str(audio),
        "-vf", "scale=1080:1920,fps=30,format=yuv420p",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-c:a", "aac",
        "-shortest",
        "-movflags", "+faststart",
        str(OUT / "reel.mp4")
    ], check=True)

    (OUT / "caption.txt").write_text(
        narration + "\n\n" + topic["caption"] +
        "\nSource: " + topic["source"],
        encoding="utf-8"
    )

if __name__ == "__main__":
    import random
    topic = random.choice(TOPICS)
    print("Creating:", topic["title"])
    build_video(topic)
    print("Preview created successfully!")
