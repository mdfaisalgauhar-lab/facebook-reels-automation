import asyncio
import re
import subprocess
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import edge_tts

from content import TOPICS

# Output files are saved inside app/output/
OUT = Path("output")
OUT.mkdir(exist_ok=True)

W, H = 1080, 1920
BG = (10, 18, 38)
GOLD = (244, 194, 92)
WHITE = (250, 250, 246)
MUTED = (160, 178, 205)

# Existing female Hindi neural voice. Rate/pitch are kept close to natural.
VOICE = "hi-IN-SwaraNeural"
VOICE_RATE = "-3%"
VOICE_PITCH = "+0Hz"


def run(command):
    subprocess.run(command, check=True)


def get_duration(path):
    result = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    )
    return float(result.strip())


def get_font(size):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def split_sentences(narration):
    # Keep punctuation with the sentence that is spoken.
    pieces = re.split(r"(?<=[.!?।])\s+", narration.strip())
    return [piece.strip() for piece in pieces if piece.strip()]


def create_scene(sentence, index, total):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    # Subtle decorative rings and framed layout.
    draw.ellipse((720, -180, 1280, 380), outline=(34, 52, 82), width=9)
    draw.ellipse((-250, 1500, 390, 2140), outline=(34, 52, 82), width=9)
    draw.rounded_rectangle(
        (58, 120, 1022, 1800), radius=48, outline=GOLD, width=4
    )

    draw.text((105, 205), "MIND UNLOCKED", font=get_font(48), fill=GOLD)
    draw.text(
        (105, 285), "PSYCHOLOGY  •  MIND FACTS",
        font=get_font(25), fill=MUTED
    )

    # Wrap by character count so the complete spoken sentence remains readable.
    lines = textwrap.wrap(sentence.upper(), width=21)
    font = get_font(72)
    line_boxes = [draw.textbbox((0, 0), line, font=font) for line in lines]
    line_heights = [box[3] - box[1] for box in line_boxes]
    gap = 34
    block_height = sum(line_heights) + gap * max(0, len(lines) - 1)
    y = (H - block_height) // 2

    for line, box, line_height in zip(lines, line_boxes, line_heights):
        line_width = box[2] - box[0]
        x = (W - line_width) // 2
        draw.text((x, y), line, font=font, fill=WHITE)
        y += line_height + gap

    draw.rounded_rectangle(
        (105, 1600, 975, 1685), radius=30, fill=(22, 36, 62)
    )
    draw.text(
        (145, 1622), f"FACT {index:02d}  /  {total:02d}",
        font=get_font(28), fill=GOLD
    )

    image_path = OUT / f"scene_{index:02d}.png"
    image.save(image_path)
    return image_path


async def create_voice(sentence, output_path):
    communicator = edge_tts.Communicate(
        sentence,
        VOICE,
        rate=VOICE_RATE,
        pitch=VOICE_PITCH,
    )
    await communicator.save(str(output_path))


def build_video(topic):
    narration = topic["narration"].strip()
    sentences = split_sentences(narration)
    if not sentences:
        raise ValueError("The selected topic has no narration sentences.")

    audio_parts = []
    video_parts = []
    scene_paths = []

    # Each sentence gets its own voice file. Its measured audio duration is
    # used for the matching caption card, avoiding estimated word-count timing.
    for index, sentence in enumerate(sentences, start=1):
        mp3_path = OUT / f"sentence_{index:02d}.mp3"
        wav_path = OUT / f"sentence_{index:02d}.wav"

        asyncio.run(create_voice(sentence, mp3_path))
        run([
            "ffmpeg", "-y", "-i", str(mp3_path),
            "-ar", "48000", "-ac", "2", str(wav_path)
        ])

        duration = get_duration(wav_path)
        audio_parts.append((wav_path, duration))

        scene_path = create_scene(sentence, index, len(sentences))
        scene_paths.append(scene_path)

        clip_path = OUT / f"clip_{index:02d}.mp4"
        run([
            "ffmpeg", "-y",
            "-loop", "1", "-i", str(scene_path),
            "-t", f"{duration:.3f}",
            "-vf",
            "zoompan=z='min(zoom+0.00035,1.05)':d=1:"
            "s=1080x1920:fps=30,format=yuv420p",
            "-r", "30", "-an",
            "-c:v", "libx264", "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            str(clip_path),
        ])
        video_parts.append(clip_path)

    # Join audio sentence files in narration order.
    audio_list = OUT / "audio_list.txt"
    with audio_list.open("w", encoding="utf-8") as handle:
        for wav_path, _ in audio_parts:
            handle.write(f"file '{wav_path.resolve()}'\n")

    joined_audio = OUT / "voice.wav"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(audio_list), "-c", "copy", str(joined_audio)
    ])

    # Join the matching animated sentence clips.
    video_list = OUT / "video_list.txt"
    with video_list.open("w", encoding="utf-8") as handle:
        for clip_path in video_parts:
            handle.write(f"file '{clip_path.resolve()}'\n")

    silent_video = OUT / "silent_video.mp4"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(video_list), "-c", "copy", str(silent_video)
    ])

    final_video = OUT / "reel.mp4"
    run([
        "ffmpeg", "-y",
        "-i", str(silent_video),
        "-i", str(joined_audio),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy", "-c:a", "aac",
        "-shortest", "-movflags", "+faststart",
        str(final_video),
    ])

    # Keep a complete text caption file for the social post.
    (OUT / "caption.txt").write_text(
        narration + "\n\n" + topic["caption"] +
        "\nSource: " + topic["source"],
        encoding="utf-8",
    )

    print(f"Created {final_video} with {len(sentences)} sentence-matched cards.")
    print(f"Female voice: {VOICE} ({VOICE_RATE}, {VOICE_PITCH})")


if __name__ == "__main__":
    import random

    topic = random.choice(TOPICS)
    print("Creating:", topic["title"])
    build_video(topic)
    print("Preview created successfully!")
    
