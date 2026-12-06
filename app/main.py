"""
Mind Unlocked — reliable Facebook Reel preview builder.

Expected execution directory: app/
Input: content.py containing TOPICS = [{title, narration, caption?, source?, image_query?}, ...]
Output: output/reel.mp4 and output/caption.txt

Features:
- Hindi male Edge TTS voice (Madhur Neural), retry with clear failure.
- Optional Wikimedia Commons topic image with safe local fallback.
- One visual scene per narration sentence, with subtle crop/zoom variation.
- Captions are rendered ONCE (no duplicate text on the background cards).
- Word highlighting uses Edge TTS word-boundary offsets, not guessed timings.
- Pixel-measured line wrapping and vertical-safe caption placement.
- Consistent audio/video encoding and reliable FFmpeg concat/re-encode.
"""

import asyncio
import html
import random
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

import edge_tts
import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from content import TOPICS


# ----------------------------- SETTINGS -----------------------------

BASE_DIR = Path(__file__).resolve().parent
OUT = BASE_DIR / "output"
OUT.mkdir(parents=True, exist_ok=True)

WIDTH, HEIGHT = 1080, 1920
FPS = 30

VOICE = "hi-IN-MadhurNeural"       # Hindi (India), male
VOICE_RATE = "-3%"
VOICE_PITCH = "+0Hz"
TTS_ATTEMPTS = 3

NAVY = (10, 18, 38)
GOLD = (244, 194, 92)
WHITE = (250, 250, 246)
MUTED = (160, 178, 205)

# Keep captions away from Reels UI overlays at the top and bottom.
CAPTION_FONT_SIZE = 50
CAPTION_MAX_WIDTH = 820
CAPTION_MARGIN_BOTTOM = 520
CAPTION_OUTLINE = 4

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
)

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "MindUnlockedReels/2.0 (educational video project)"})


# ----------------------------- UTILITIES -----------------------------

def log(message):
    print(f"[MindUnlocked] {message}", flush=True)


def run(command):
    """Run FFmpeg/FFprobe and show a useful error if a command fails."""
    subprocess.run([str(x) for x in command], check=True)


def get_font(size):
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def split_sentences(text):
    # Retain punctuation and support Hindi danda as well as English punctuation.
    return [
        part.strip()
        for part in re.split(r"(?<=[.!?।])\s+", text.strip())
        if part.strip()
    ]


def probe_duration(path):
    result = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    )
    duration = float(result.strip())
    if duration <= 0:
        raise RuntimeError(f"Invalid media duration for {path}")
    return duration


def clean_output_folder():
    """Remove old generated files so stale clips cannot enter a new Reel."""
    for item in OUT.iterdir():
        if item.is_file():
            item.unlink()
        elif item.is_dir():
            shutil.rmtree(item)


# ----------------------------- VISUALS -----------------------------

def fallback_background():
    image = Image.new("RGB", (WIDTH, HEIGHT), NAVY)
    draw = ImageDraw.Draw(image)
    draw.ellipse((560, 160, 1320, 920), outline=(34, 55, 90), width=22)
    draw.ellipse((640, 240, 1240, 840), outline=(24, 42, 72), width=12)
    draw.ellipse((-360, 1080, 500, 1940), outline=(34, 55, 90), width=20)
    draw.ellipse((-240, 1190, 400, 1830), outline=(24, 42, 72), width=12)
    # A restrained central visual motif instead of a blank panel.
    draw.ellipse((250, 560, 830, 1140), outline=(42, 67, 105), width=10)
    draw.ellipse((330, 640, 750, 1060), outline=(30, 50, 82), width=7)
    draw.ellipse((430, 740, 650, 960), fill=(18, 35, 61), outline=(GOLD), width=3)
    draw.line((470, 850, 610, 850), fill=GOLD, width=5)
    draw.line((540, 780, 540, 920), fill=GOLD, width=5)
    return image


def get_topic_background(topic):
    """
    Fetch one raster image from Wikimedia Commons.
    Any network/API/image failure falls back to a locally generated background.
    """
    query = topic.get("image_query") or topic.get("title") or "psychology"
    try:
        response = SESSION.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": f"{query} photograph",
                "gsrnamespace": 6,
                "gsrlimit": 15,
                "prop": "imageinfo",
                "iiprop": "url|extmetadata",
                "iiurlwidth": 1500,
                "format": "json",
            },
            timeout=(8, 18),
        )
        response.raise_for_status()
        pages = response.json().get("query", {}).get("pages", {})

        candidates = list(pages.values())
        random.shuffle(candidates)

        for page in candidates:
            info = page.get("imageinfo", [{}])[0]
            if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
                continue

            image_url = info.get("thumburl") or info.get("url")
            if not image_url:
                continue

            image_response = SESSION.get(image_url, timeout=(8, 20))
            image_response.raise_for_status()

            source_path = OUT / "topic_source_image"
            source_path.write_bytes(image_response.content)

            with Image.open(source_path) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB")

            if image.width < 300 or image.height < 300:
                continue

            scale = max(WIDTH / image.width, HEIGHT / image.height)
            image = image.resize(
                (int(image.width * scale), int(image.height * scale)),
                Image.Resampling.LANCZOS,
            )
            left = (image.width - WIDTH) // 2
            top = (image.height - HEIGHT) // 2
            image = image.crop((left, top, left + WIDTH, top + HEIGHT))
            image = ImageEnhance.Brightness(image).enhance(0.43)

            metadata = info.get("extmetadata", {})
            artist = re.sub(
                r"<.*?>", "",
                metadata.get("Artist", {}).get("value", "Author not listed"),
            )
            license_name = html.unescape(
                metadata.get("LicenseShortName", {}).get("value", "Wikimedia Commons")
            )
            page_title = page.get("title", "")
            page_link = (
                "https://commons.wikimedia.org/wiki/"
                + quote(page_title.replace(" ", "_"))
            )
            credit = f"Image credit: {artist}; {license_name}; {page_link}"

            log(f"Topic image loaded: {page_title}")
            return image, credit

        log("No suitable Wikimedia raster image; using branded fallback.")
    except Exception as error:
        log(f"Image service unavailable; using branded fallback ({error}).")

    return fallback_background(), "Background: locally generated Mind Unlocked artwork"


def make_scene(background, sentence_index, total_sentences):
    """
    Create a visual card only. Caption text is deliberately NOT printed here;
    the timed subtitle track is the single source of on-screen captions.
    """
    image = background.copy()

    # Slightly different crop/scale per sentence gives visual movement between cards.
    zoom = 1.0 + min(sentence_index - 1, 5) * 0.025
    resized = image.resize(
        (int(WIDTH * zoom), int(HEIGHT * zoom)),
        Image.Resampling.LANCZOS,
    )
    max_x = max(0, resized.width - WIDTH)
    max_y = max(0, resized.height - HEIGHT)
    x = int(max_x * ((sentence_index - 1) % 3) / 2) if max_x else 0
    y = int(max_y * ((sentence_index - 1) % 3) / 2) if max_y else 0
    image = resized.crop((x, y, x + WIDTH, y + HEIGHT))

    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (4, 10, 23, 95))
    image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(image)

    draw.rounded_rectangle(
        (48, 100, 1032, 1815), radius=48, outline=GOLD, width=4
    )
    draw.text((95, 175), "MIND UNLOCKED", font=get_font(48), fill=GOLD)
    draw.text(
        (98, 250), "PSYCHOLOGY  •  MIND FACTS",
        font=get_font(25), fill=MUTED,
    )

    # Compact scene marker; spoken captions are rendered separately below.
    draw.text(
        (100, 1585), f"INSIGHT  {sentence_index:02d} / {total_sentences:02d}",
        font=get_font(24), fill=MUTED,
    )
    draw.rounded_rectangle((100, 1640, 980, 1650), radius=5, fill=(35, 50, 75))
    progress_width = int(880 * sentence_index / max(1, total_sentences))
    draw.rounded_rectangle((100, 1640, 100 + progress_width, 1650),
                           radius=5, fill=GOLD)

    path = OUT / f"scene_{sentence_index:02d}.png"
    image.save(path)
    return path


# ----------------------------- VOICE -----------------------------

async def tts_stream(sentence, mp3_path):
    communicator = edge_tts.Communicate(
        sentence,
        VOICE,
        rate=VOICE_RATE,
        pitch=VOICE_PITCH,
    )
    boundaries = []

    # Write audio and word-boundary metadata from the same TTS stream.
    with mp3_path.open("wb") as audio_file:
        async for chunk in communicator.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                boundaries.append({
                    "text": chunk.get("text", ""),
                    "offset": float(chunk.get("offset", 0)) / 10_000_000,
                    "duration": float(chunk.get("duration", 0)) / 10_000_000,
                })

    if not mp3_path.exists() or mp3_path.stat().st_size < 1000:
        raise RuntimeError("TTS returned an empty or incomplete audio file.")

    return boundaries


def create_voice(sentence, mp3_path):
    last_error = None
    for attempt in range(1, TTS_ATTEMPTS + 1):
        try:
            if mp3_path.exists():
                mp3_path.unlink()
            log(f"Creating Hindi male voice ({attempt}/{TTS_ATTEMPTS})...")
            boundaries = asyncio.run(tts_stream(sentence, mp3_path))
            return boundaries
        except Exception as error:
            last_error = error
            log(f"TTS attempt failed: {error}")
            if attempt < TTS_ATTEMPTS:
                time.sleep(attempt * 4)

    raise RuntimeError(
        f"{VOICE} failed after {TTS_ATTEMPTS} attempts. "
        f"Last error: {last_error}"
    )


# ----------------------------- CAPTIONS -----------------------------

def ass_time(seconds):
    centiseconds = max(0, int(round(seconds * 100)))
    hours, rest = divmod(centiseconds, 360000)
    minutes, rest = divmod(rest, 6000)
    secs, cs = divmod(rest, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def escape_ass(text):
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\n", r"\N")
    )


def wrap_words_for_ass(words, max_chars=34):
    """Create readable subtitle lines without changing the spoken word order."""
    lines = []
    current = []
    current_len = 0

    for word in words:
        token = word["text"]
        extra = len(token) + (1 if current else 0)
        if current and current_len + extra > max_chars:
            lines.append(current)
            current = [word]
            current_len = len(token)
        else:
            current.append(word)
            current_len += extra

    if current:
        lines.append(current)
    return lines


def make_karaoke_text(words, sentence_duration):
    """
    Build explicit line breaks using measured font widths. This prevents
    long karaoke captions from running off the left/right edges on mobile.
    """
    if not words:
        return ""

    ordered = sorted(words, key=lambda item: item["offset"])
    font = get_font(CAPTION_FONT_SIZE)
    measure = ImageDraw.Draw(Image.new("RGB", (10, 10))).textbbox
    max_width = 820
    lines = []
    current = []
    current_width = 0

    for word in ordered:
        token = str(word["text"]).strip()
        if not token:
            continue
        box = measure((0, 0), token, font=font)
        word_width = box[2] - box[0]
        space_width = measure((0, 0), " ", font=font)[2]
        needed = word_width + (space_width if current else 0)

        if current and current_width + needed > max_width:
            lines.append(current)
            current = [word]
            current_width = word_width
        else:
            current.append(word)
            current_width += needed

    if current:
        lines.append(current)

    encoded_lines = []
    for line in lines:
        encoded_words = []
        for index, word in enumerate(line):
            start = max(0.0, float(word["offset"]))
            if index + 1 < len(line):
                next_start = max(start, float(line[index + 1]["offset"]))
            else:
                # Keep the final word visible to the end of its line/sentence.
                next_start = sentence_duration
            duration_cs = max(1, int(round((next_start - start) * 100)))
            encoded_words.append(
                r"{\kf" + str(duration_cs) + "}" + escape_ass(str(word["text"]))
            )
        encoded_lines.append(" ".join(encoded_words))

    # Explicit ASS line breaks are reliable even when karaoke tags are present.
    return r"\N".join(encoded_lines)


def create_ass_file(sentence_rows):
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Karaoke,DejaVu Sans,{CAPTION_FONT_SIZE},&H005CC2F4,&H00F6FAFA,&H00101826,&HCC081326,1,0,3,{CAPTION_OUTLINE},2,2,110,110,{CAPTION_MARGIN_BOTTOM},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    output = [header]

    for row in sentence_rows:
        words = row["words"]
        start_time = row["start"]
        sentence_duration = row["duration"]
        end_time = start_time + sentence_duration

        if words:
            # One subtitle event per sentence; ASS wraps it within safe margins.
            text = make_karaoke_text(words, sentence_duration)
        else:
            # Fallback: full sentence, still timed to the correct audio segment.
            text = escape_ass(row["sentence"])

        output.append(
            f"Dialogue: 0,{ass_time(start_time)},{ass_time(end_time)},"
            f"Karaoke,,0,0,0,,{text}\n"
        )

    ass_path = OUT / "captions.ass"
    ass_path.write_text("".join(output), encoding="utf-8")
    return ass_path


# ----------------------------- BUILD REEL -----------------------------

def build_video(topic):
    narration = str(topic.get("narration", "")).strip()
    sentence_list = split_sentences(narration)
    if not sentence_list:
        raise ValueError("Selected topic has no narration sentences.")

    background, image_credit = get_topic_background(topic)

    audio_files = []
    video_files = []
    caption_rows = []
    timeline = 0.0

    for index, sentence in enumerate(sentence_list, start=1):
        mp3_path = OUT / f"sentence_{index:02d}.mp3"
        wav_path = OUT / f"sentence_{index:02d}.wav"

        word_boundaries = create_voice(sentence, mp3_path)

        # Normalize every sentence to the same PCM WAV format before concat.
        run([
            "ffmpeg", "-y", "-i", mp3_path,
            "-vn", "-ar", "48000", "-ac", "2",
            "-c:a", "pcm_s16le", wav_path,
        ])
        duration = probe_duration(wav_path)
        audio_files.append(wav_path)

        scene_path = make_scene(background, index, len(sentence_list))
        clip_path = OUT / f"clip_{index:02d}.mp4"

        run([
            "ffmpeg", "-y",
            "-loop", "1", "-framerate", str(FPS), "-i", scene_path,
            "-t", f"{duration:.3f}",
            "-vf", f"zoompan=z='min(zoom+0.00035,1.05)':d=1:s={WIDTH}x{HEIGHT}:fps={FPS},format=yuv420p",
            "-r", str(FPS),
            "-an",
            "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "20", "-pix_fmt", "yuv420p",
            "-video_track_timescale", "90000",
            clip_path,
        ])
        video_files.append(clip_path)

        caption_rows.append({
            "sentence": sentence,
            "words": word_boundaries,
            "start": timeline,
            "duration": duration,
        })
        timeline += duration

    # Concat audio with identical sample rate/channel/codec.
    audio_list = OUT / "audio_list.txt"
    audio_list.write_text(
        "".join(f"file '{path.resolve().as_posix()}'\n" for path in audio_files),
        encoding="utf-8",
    )
    joined_audio = OUT / "voice.wav"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", audio_list, "-c:a", "pcm_s16le", joined_audio,
    ])

    # Re-encode concatenated video to avoid stream-copy timestamp edge cases.
    video_list = OUT / "video_list.txt"
    video_list.write_text(
        "".join(f"file '{path.resolve().as_posix()}'\n" for path in video_files),
        encoding="utf-8",
    )
    silent_video = OUT / "silent_video.mp4"
    run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", video_list,
        "-vf", f"fps={FPS},format=yuv420p",
        "-r", str(FPS),
        "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "20", "-pix_fmt", "yuv420p",
        silent_video,
    ])

    ass_path = create_ass_file(caption_rows)
    final_video = OUT / "reel.mp4"

    # Use an absolute subtitle path; quote it for FFmpeg's filter parser.
    subtitle_path = ass_path.resolve().as_posix().replace(":", r"\:")
    run([
        "ffmpeg", "-y",
        "-i", silent_video,
        "-i", joined_audio,
        "-vf", f"subtitles=filename='{subtitle_path}'",
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-shortest", "-movflags", "+faststart",
        final_video,
    ])

    # Validate final output before declaring success.
    if not final_video.exists() or final_video.stat().st_size < 50_000:
        raise RuntimeError("Final Reel was not created correctly (missing or too small).")

    final_duration = probe_duration(final_video)
    caption_text = (
        narration
        + "\n\n"
        + str(topic.get("caption", ""))
        + "\nSource: "
        + str(topic.get("source", "Source not provided"))
        + "\n"
        + image_credit
    )
    (OUT / "caption.txt").write_text(caption_text, encoding="utf-8")

    log(f"SUCCESS: {final_video}")
    log(f"Voice: {VOICE} | rate {VOICE_RATE} | pitch {VOICE_PITCH}")
    log(f"Video: {WIDTH}x{HEIGHT} at {FPS} FPS | {final_duration:.1f} seconds")
    log(f"Scenes: {len(sentence_list)} | explicit safe-area multiline karaoke captions: enabled")


def main():
    if not TOPICS:
        raise RuntimeError("No topics found in content.py.")

    clean_output_folder()
    topic = random.choice(TOPICS)
    log(f"Selected topic: {topic.get('title', 'Untitled topic')}")
    build_video(topic)


if __name__ == "__main__":
    main()
        
