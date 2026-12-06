import asyncio
import html
import random
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFont
import edge_tts

from content import TOPICS

# ============================================================
# MIND UNLOCKED - FACEBOOK REEL BUILDER
# Runs from the app/ directory in GitHub Actions.
# ============================================================

OUT = Path("output")
OUT.mkdir(parents=True, exist_ok=True)

WIDTH, HEIGHT = 1080, 1920
VOICE = "hi-IN-MadhurNeural"       # Male Hindi (India)
VOICE_RATE = "-3%"
VOICE_PITCH = "+0Hz"
VOICE_RETRIES = 3

GOLD = (244, 194, 92)
WHITE = (250, 250, 246)
NAVY = (10, 18, 38)
MUTED = (160, 178, 205)
FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
]


def log(message):
    print(f"[MindUnlocked] {message}", flush=True)


def run(command):
    subprocess.run(command, check=True)


def get_font(size):
    for font_path in FONT_CANDIDATES:
        if Path(font_path).exists():
            return ImageFont.truetype(font_path, size)
    return ImageFont.load_default()


def split_sentences(text):
    parts = re.split(r"(?<=[.!?।])\s+", text.strip())
    return [part.strip() for part in parts if part.strip()]


def get_audio_duration(path):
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


# -------------------- IMAGE BACKGROUNDS --------------------

def make_fallback_background():
    """Create a polished branded background if online image retrieval fails."""
    image = Image.new("RGB", (WIDTH, HEIGHT), NAVY)
    draw = ImageDraw.Draw(image)

    # Layered abstract rings and soft panels.
    draw.ellipse((510, 160, 1320, 970), outline=(35, 58, 94), width=22)
    draw.ellipse((590, 240, 1240, 890), outline=(24, 43, 73), width=12)
    draw.ellipse((-340, 1050, 520, 1910), outline=(35, 58, 94), width=20)
    draw.ellipse((-230, 1160, 410, 1800), outline=(24, 43, 73), width=12)
    draw.rounded_rectangle((100, 450, 980, 1450), radius=80,
                           fill=(13, 27, 49), outline=(29, 48, 78), width=4)
    return image


def download_topic_image(topic):
    """
    Try a Wikimedia Commons raster image. If Wikimedia blocks the request,
    returns None and the video uses the local branded background.
    """
    query = topic.get("image_query") or topic.get("title", "psychology")
    api_url = "https://commons.wikimedia.org/w/api.php"

    try:
        response = requests.get(
            api_url,
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query + " photograph",
                "gsrnamespace": 6,
                "gsrlimit": 12,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "iiurlwidth": 1400,
                "format": "json",
            },
            headers={"User-Agent": "MindUnlockedReels/1.0 (educational project)"},
            timeout=15,
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})

        for page in pages.values():
            info = page.get("imageinfo", [{}])[0]
            mime = info.get("mime", "")
            # Skip SVGs, logos and non-raster assets.
            if mime not in ("image/jpeg", "image/png", "image/webp"):
                continue

            image_url = info.get("thumburl") or info.get("url")
            if not image_url:
                continue

            image_response = requests.get(
                image_url,
                headers={"User-Agent": "Mozilla/5.0 MindUnlockedReels/1.0"},
                timeout=20,
            )
            image_response.raise_for_status()

            source_path = OUT / "topic_source_image"
            source_path.write_bytes(image_response.content)

            with Image.open(source_path) as source:
                image = source.convert("RGB")

            scale = max(WIDTH / image.width, HEIGHT / image.height)
            image = image.resize(
                (int(image.width * scale), int(image.height * scale)),
                Image.Resampling.LANCZOS,
            )
            left = (image.width - WIDTH) // 2
            top = (image.height - HEIGHT) // 2
            image = image.crop((left, top, left + WIDTH, top + HEIGHT))

            # Darken the image so white captions remain readable.
            image = ImageEnhance.Brightness(image).enhance(0.43)
            image.save(OUT / "topic_background.jpg", quality=92)

            metadata = info.get("extmetadata", {})
            artist = re.sub(
                r"<.*?>", "",
                metadata.get("Artist", {}).get("value", "Author not listed"),
            )
            license_name = html.unescape(
                metadata.get("LicenseShortName", {}).get("value", "Wikimedia Commons")
            )
            page_title = page.get("title", "")
            credit = (
                f"Image credit: {artist}; {license_name}; "
                f"https://commons.wikimedia.org/wiki/{quote(page_title.replace(' ', '_'))}"
            )
            log(f"Using Wikimedia image: {page_title}")
            return image, credit

        log("No suitable raster image found; using branded background.")
    except Exception as error:
        log(f"Online image unavailable ({error}); using branded background.")

    return None, "Background: locally generated Mind Unlocked design"


def prepare_background(topic):
    image, credit = download_topic_image(topic)
    if image is None:
        image = make_fallback_background()

    # Gentle dark overlay, keeping the photo visible.
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (4, 10, 23, 95))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    return image, credit


# -------------------- SCENE / TEXT LAYOUT --------------------

def wrap_text_by_pixels(draw, text, font, max_width):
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
            current = word

    if current:
        lines.append(current)
    return lines


def create_scene(background, sentence, index, total):
    image = background.copy()
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle(
        (48, 100, 1032, 1815),
        radius=48,
        outline=GOLD,
        width=4,
    )

    draw.text((95, 175), "MIND UNLOCKED", font=get_font(48), fill=GOLD)
    draw.text(
        (98, 250),
        "PSYCHOLOGY  •  MIND FACTS",
        font=get_font(25),
        fill=MUTED,
    )

    # Choose a font size that fits the full sentence inside the frame.
    font_size = 72
    while font_size >= 40:
        text_font = get_font(font_size)
        lines = wrap_text_by_pixels(draw, sentence, text_font, 860)
        boxes = [draw.textbbox((0, 0), line, font=text_font) for line in lines]
        heights = [box[3] - box[1] for box in boxes]
        gap = max(16, int(font_size * 0.36))
        block_height = sum(heights) + gap * max(0, len(lines) - 1)
        widest = max((box[2] - box[0] for box in boxes), default=0)

        if block_height <= 900 and widest <= 860:
            break
        font_size -= 2

    y = (HEIGHT - block_height) // 2
    for line, box, line_height in zip(lines, boxes, heights):
        line_width = box[2] - box[0]
        x = max(110, min((WIDTH - line_width) // 2, WIDTH - 110 - line_width))
        draw.text((x + 3, y + 4), line, font=text_font, fill=(0, 0, 0))
        draw.text((x, y), line, font=text_font, fill=WHITE)
        y += line_height + gap

    draw.rounded_rectangle(
        (100, 1610, 980, 1700),
        radius=28,
        fill=(13, 28, 51),
    )
    draw.text(
        (140, 1634),
        f"FACT {index:02d}  /  {total:02d}",
        font=get_font(30),
        fill=GOLD,
    )

    image_path = OUT / f"scene_{index:02d}.png"
    image.save(image_path)
    return image_path


# -------------------- MALE HINDI VOICE --------------------

async def synthesize_with_voice(sentence, voice):
    """
    Stream audio and word boundaries from one TTS request.
    Audio is written as it arrives; boundaries drive karaoke captions.
    """
    communicator = edge_tts.Communicate(
        sentence,
        voice,
        rate=VOICE_RATE,
        pitch=VOICE_PITCH,
    )

    word_events = []
    mp3_path = OUT / "current_sentence.mp3"

    with mp3_path.open("wb") as audio_file:
        async for chunk in communicator.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                word_events.append({
                    "text": chunk.get("text", ""),
                    "offset": chunk.get("offset", 0) / 10_000_000,
                    "duration": chunk.get("duration", 0) / 10_000_000,
                })

    if not mp3_path.exists() or mp3_path.stat().st_size < 1000:
        raise RuntimeError("TTS returned an empty or incomplete audio file.")

    return mp3_path, word_events


async def create_voice(sentence, output_path):
    """
    Retry the requested Hindi male voice. The same voice is retained on every
    retry so a temporary service failure does not silently change the voice.
    """
    last_error = None

    for attempt in range(1, VOICE_RETRIES + 1):
        try:
            log(f"Generating male Hindi voice ({attempt}/{VOICE_RETRIES})...")
            mp3_path, word_events = await synthesize_with_voice(sentence, VOICE)
            output_path.write_bytes(mp3_path.read_bytes())
            return word_events
        except Exception as error:
            last_error = error
            log(f"Voice request failed: {error}")
            if attempt < VOICE_RETRIES:
                time.sleep(attempt * 4)

    raise RuntimeError(
        f"Male Hindi TTS failed after {VOICE_RETRIES} attempts. "
        "Please rerun the workflow after a few minutes. "
        f"Last error: {last_error}"
    )


# -------------------- WORD-SYNCED CAPTIONS --------------------

def ass_time(seconds):
    centiseconds = max(0, int(round(seconds * 100)))
    hours, remainder = divmod(centiseconds, 360000)
    minutes, remainder = divmod(remainder, 6000)
    secs, cs = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass(text):
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\n", r"\N")
    )


def create_ass_captions(sentence_rows):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,DejaVu Sans,52,&H005CC2F4,&H00F6FAFA,&H00101826,&H990A1226,1,0,1,3,1,2,90,90,280,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]

    for row in sentence_rows:
        sentence = row["sentence"]
        words = row["words"]
        start = row["start"]
        end = row["end"]

        if words:
            karaoke_text = "".join(
                r"{\k" + str(max(1, int(round(word["duration"] * 100)))) + "}"
                + escape_ass(word["text"]) + " "
                for word in words
            ).strip()
        else:
            # If the TTS service omits word timings, keep the sentence visible.
            karaoke_text = escape_ass(sentence)

        lines.append(
            f"Dialogue: 0,{ass_time(start)},{ass_time(end)},"
            f"Karaoke,,0,0,0,,{karaoke_text}\n"
        )

    ass_path = OUT / "captions.ass"
    ass_path.write_text("".join(lines), encoding="utf-8")
    return ass_path


# -------------------- VIDEO BUILD --------------------

def build_video(topic):
    narration = topic["narration"].strip()
    sentence_list = split_sentences(narration)

    if not sentence_list:
        raise ValueError("The selected topic has no narration.")

    background, image_credit = prepare_background(topic)

    audio_files = []
    video_files = []
    caption_rows = []
    timeline = 0.0

    for index, sentence in enumerate(sentence_list, start=1):
        mp3_path = OUT / f"sentence_{index:02d}.mp3"
        wav_path = OUT / f"sentence_{index:02d}.wav"

        word_events = asyncio.run(create_voice(sentence, mp3_path))

        run([
            "ffmpeg", "-y",
            "-i", str(mp3_path),
            "-ar", "48000",
            "-ac", "2",
            str(wav_path),
        ])

        duration = get_audio_duration(wav_path)
        audio_files.append(wav_path)

        scene_path = create_scene(
            background, sentence, index, len(sentence_list)
        )

        clip_path = OUT / f"clip_{index:02d}.mp4"
        run([
            "ffmpeg", "-y",
            "-loop", "1",
            "-i", str(scene_path),
            "-t", f"{duration:.3f}",
            "-vf",
            "zoompan=z='min(zoom+0.00045,1.06)':d=1:"
            "s=1080x1920:fps=30,format=yuv420p",
            "-r", "30",
            "-an",
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-pix_fmt", "yuv420p",
            str(clip_path),
        ])
        video_files.append(clip_path)

        caption_rows.append({
            "sentence": sentence,
            "words": word_events,
            "start": timeline,
            "end": timeline + duration,
        })
        timeline += duration

    # Concatenate audio parts with identical WAV settings.
    audio_list = OUT / "audio_list.txt"
    audio_list.write_text(
        "".join(f"file '{path.resolve()}'\n" for path in audio_files),
        encoding="utf-8",
    )

    joined_audio = OUT / "voice.wav"
    run([
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(audio_list),
        "-c", "copy",
        str(joined_audio),
    ])

    # Concatenate same-format video clips.
    video_list = OUT / "video_list.txt"
    video_list.write_text(
        "".join(f"file '{path.resolve()}'\n" for path in video_files),
        encoding="utf-8",
    )

    silent_video = OUT / "silent_video.mp4"
    run([
        "ffmpeg", "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(video_list),
        "-c", "copy",
        str(silent_video),
    ])

    ass_path = create_ass_captions(caption_rows)
    final_video = OUT / "reel.mp4"

    # Burn gold karaoke captions and normalize narration loudness.
    run([
        "ffmpeg", "-y",
        "-i", str(silent_video),
        "-i", str(joined_audio),
        "-vf", f"subtitles={ass_path.resolve().as_posix()}",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-shortest",
        "-movflags", "+faststart",
        str(final_video),
    ])

    caption_file = OUT / "caption.txt"
    caption_file.write_text(
        narration
        + "\n\n"
        + topic.get("caption", "")
        + "\nSource: "
        + topic.get("source", "Source not provided")
        + "\n"
        + image_credit,
        encoding="utf-8",
    )

    log(f"SUCCESS: Created {final_video}")
    log(f"Voice: {VOICE} | Rate: {VOICE_RATE} | Pitch: {VOICE_PITCH}")
    log(f"Scenes: {len(sentence_list)} | Duration: {timeline:.1f}s")
    log("Captions: word-boundary karaoke timing when provided by TTS.")


if __name__ == "__main__":
    if not TOPICS:
        raise RuntimeError("No topics found in content.py.")

    selected_topic = random.choice(TOPICS)
    log(f"Selected topic: {selected_topic['title']}")
    build_video(selected_topic)
    
