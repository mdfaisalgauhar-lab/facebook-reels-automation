"""Publish the generated Reel to a Facebook Page using Meta's Reels Publishing API."""
import os
import sys
import time
from pathlib import Path

import requests

GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v27.0")
BASE_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"


def check(response, label):
    try:
        data = response.json()
    except ValueError:
        raise RuntimeError(f"{label} failed: HTTP {response.status_code}; non-JSON response")
    if not response.ok or data.get("error") or data.get("success") is False:
        # Do not print access tokens or request headers.
        raise RuntimeError(f"{label} failed: HTTP {response.status_code}; {data}")
    return data


def publish_reel(video_path: Path, page_id: str, token: str, title: str, description: str):
    if not video_path.is_file():
        raise FileNotFoundError(f"Reel file not found: {video_path}")
    size = video_path.stat().st_size
    if size <= 0:
        raise RuntimeError("Reel file is empty.")

    # Phase 1: initialize an upload session.
    start = requests.post(
        f"{BASE_URL}/{page_id}/video_reels",
        data={"upload_phase": "START", "access_token": token},
        timeout=60,
    )
    session = check(start, "Reel upload initialization")
    video_id = session.get("video_id")
    upload_url = session.get("upload_url") or f"https://rupload.facebook.com/video-upload/{GRAPH_VERSION}/{video_id}"
    if not video_id:
        raise RuntimeError(f"Meta did not return a video_id: {session}")

    # Phase 2: upload the local MP4 binary.
    with video_path.open("rb") as handle:
        upload = requests.post(
            upload_url,
            data=handle,
            headers={
                "Authorization": f"OAuth {token}",
                "offset": "0",
                "file_size": str(size),
                "Content-Type": "application/octet-stream",
            },
            timeout=(60, 900),
        )
    check(upload, "Reel binary upload")

    # Phase 3: finish and publish the Reel.
    finish = requests.post(
        f"{BASE_URL}/{page_id}/video_reels",
        data={
            "upload_phase": "FINISH",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "title": title[:255],
            "description": description,
            "access_token": token,
        },
        timeout=120,
    )
    result = check(finish, "Reel publish request")
    if result.get("success") is not True and not result.get("post_id"):
        raise RuntimeError(f"Meta did not confirm publishing: {result}")

    print(f"Meta accepted Reel publish request. video_id={video_id}")
    if result.get("post_id"):
        print(f"Facebook post_id={result['post_id']}")
    print("Note: Meta may take a short time to finish processing the Reel.")


if __name__ == "__main__":
    token = os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip()
    page_id = os.environ.get("META_PAGE_ID", "").strip()
    if not token or not page_id:
        sys.exit("Missing META_PAGE_ACCESS_TOKEN or META_PAGE_ID GitHub Actions secret.")
    root = Path(__file__).resolve().parent
    video = root / "output" / "reel.mp4"
    caption_file = root / "output" / "caption.txt"
    caption = caption_file.read_text(encoding="utf-8").strip() if caption_file.exists() else ""
    title = "Mind Unlocked | Psychology"
    publish_reel(video, page_id, token, title, caption)
