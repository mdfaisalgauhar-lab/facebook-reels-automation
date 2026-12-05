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

VOICE = "hi-IN-SwaraNeural"
VOICE_RATE = "-3%"
VOICE_PITCH = "+0Hz"

# Keep every text element inside the gold frame with a safe margin.
SIDE_MARGIN = 110
MAX_TEXT_WIDTH = W - (SIDE_MARGIN * 2)
MAX_TEXT_HEIGHT = 900
MIN_FONT_SIZE = 42
MAX_FONT_SIZE = 72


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
    pieces = re.split(r"(?<=[.!?।])\s+", narration.strip())
    return [piece.strip() for piece in pieces if piece.strip()]


def wrap_by_pixel_width(draw, text, font, max_width):
    """Wrap text using measured pixel width, not a fixed character count."""
    words = text.upper().split()
    lines = []
    current = ""

    for word in words:
        candidate = word if not current else current + " " + word
        box = draw.textbbox((0, 0), candidate, font=font)
        if box[2] - box[0] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            # A single unusually long word is split safely by characters.
            if draw.textbbox((0, 0), word, font=font)[2] <= max_width:
                current = word
            else:
                piece = ""
                for char in word:
                    test = piece + char
                    if draw.textbbox((0, 0), test, font=font)[2] <= max_width:
                        piece = test
                    else:
                        if piece:
                            lines.append(piece)
                        piece = char
                current = piece

    if current:
        lines.append(current)
    return lines


def fit_text(draw, sentence):
    """Choose the largest font that fits both width and height limits."""
    for size in range(MAX_FONT_SIZE, MIN_FONT_SIZE - 1, -2):
        font = get_font(size)
        lines = wrap_by_pixel_width(draw, sentence, font, MAX_TEXT_WIDTH)
        boxes = [draw.textbbox((0, 0), line, font=font) for line in lines]
        heights = [box[3] - box[1] for box in boxes]
        gap = max(18, int(size * 0.42))
        total_height = sum(heights) + gap * max(0, len(lines) - 1)
        widest = max((box[2] - box[0] for box in boxes), default=0)

        if widest <= MAX_TEXT_WIDTH and total_height <= MAX_TEXT_HEIGHT:
            return font, lines, boxes, heights, gap, total_height

    font = get_font(MIN_FONT_SIZE)
    lines = wrap_by_pixel_width(draw, sentence, font, MAX_TEXT_WIDTH)
    boxes = [draw.textbbox((0, 0), line, font=font) for line in lines]
    heights = [box[3] - box[1] for box in boxes]
    gap = 18
    total_height = sum(heights) + gap * max(0, len(lines) - 1)
    return font, lines, boxes, heights, gap, total_height


def create_scene(sentence, index, total):
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    # Decorative rings and original navy/gold frame.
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

    # Pixel-based wrapping prevents captions from crossing screen edges.
    font, lines, boxes, heights, gap, block_height = fit_text(draw, sentence)
    y = (H - block_height) // 2

    for line, box, line_height in zip(lines, boxes, heights):
        line_width = box[2] - box[0]
        x = (W - line_width) // 2
        # Final safety clamp in case a font has unusual side bearings.
        x = max(SIDE_MARGIN, min(x, W - SIDE_MARGIN - line_width))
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

    for index, sentence in enumerate(sentences, start=1):
        mp3_path = OUT / f"sentence_{index:02d}.mp3"
        wav_path = OUT / f"sentence_{index:02d}.wav"

        asyncio.run(create_voice(sentence, mp3_path))
        run([
            "ffmpeg", "-y", "-i", str(mp3_path),
            "-ar", "48000", "-ac", "2", str(wav_path)
        ])

        duration = get_duration(wav_path)
        audio_parts.append(wav_path)

        scene_path = create_scene(sentence, index, len(sentences))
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

    # Join sentence audio in narration order.
    audio_list = OUT / "audio_list.txt"
    with audio_list.open("w", encoding="utf-8") as handle:
        for wav_path in audio_parts:
            handle.write(f"file '{wav_path.resolve()}'\n")

    joined_audio = OUT / "voice.wav"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(audio_list), "-c", "copy", str(joined_audio)
    ])

    # Join matching sentence cards.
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
    
