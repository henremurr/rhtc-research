from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.routing import APIRoute

from app.options.dashboard_passkeys import consume_publish_approval
from app.options.publish_jobs import claim_publish_job, finish_publish_job, publish_digest, release_publish_job
from app.options.news import NewsPublishedInput, mark_news_published
from app.options.youtube_oauth import saved_refresh_token

BASE = Path(__file__).parent
ARTWORK_DIR = BASE / "static" / "youtube-artwork"
MAX_AUDIO_BYTES = 100 * 1024 * 1024
UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024
MAX_PUBLISH_BODY_BYTES = MAX_AUDIO_BYTES + 64 * 1024
publish_slot = asyncio.Lock()


class YouTubeRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        if self.path != "/api/youtube/publish":
            return handler

        async def bounded_publish(request: Request):
            length = request.headers.get("content-length", "")
            if length.isdecimal() and (
                len(length) > 10 or int(length) > MAX_PUBLISH_BODY_BYTES
            ):
                raise HTTPException(413, "The YouTube upload is too large.")
            if publish_slot.locked():
                raise HTTPException(429, "A YouTube upload is already in progress.",
                                    headers={"Retry-After": "30"})

            received = 0

            async def bounded_receive():
                nonlocal received
                message = await request.receive()
                received += len(message.get("body", b""))
                if received > MAX_PUBLISH_BODY_BYTES:
                    raise HTTPException(413, "The YouTube upload is too large.")
                return message

            async with publish_slot:
                return await handler(Request(request.scope, receive=bounded_receive))

        return bounded_publish


router = APIRouter(prefix="/api/youtube", tags=["youtube"], route_class=YouTubeRoute)

SERIES_ARTWORKS: dict[str, tuple[str, str]] = {
    "ai_infrastructure": ("AI & Infrastructure", "RHTC_AI_and_Infrastructure_16x9.jpg"),
    "energy_fuels_infrastructure": ("Energy, Fuels & Infrastructure", "RHTC_Energy_Fuels_and_Infrastructure_16x9.jpg"),
    "defense_space_infrastructure": ("Defense, Space & Infrastructure", "RHTC_Defense_Space_and_Infrastructure_16x9.jpg"),
    "policy_power_news": ("RHTC Policy & Power", "RHTC_Policy_and_Power_News_16x9.jpg"),
    "think_tank_watch": ("Think-Tank Watch", "RHTC_Think_Tank_Watch_16x9.jpg"),
    "three_peaks_audio_brief": ("Three Peaks Audio Brief", "RHTC_Three_Peaks_Audio_Brief_16x9.jpg"),
    "pentagon_contract_watch": ("Pentagon Contract Watch", "RHTC_Pentagon_Contract_Watch_16x9.jpg"),
}


def missing_youtube_settings() -> list[str]:
    return [
        key
        for key in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET")
        if not os.getenv(key)
    ] + ([] if saved_refresh_token() else ["YOUTUBE_REFRESH_TOKEN"])


def artwork_for_series(series: str) -> Path:
    item = SERIES_ARTWORKS.get(series)
    if not item:
        raise HTTPException(400, "Choose a valid RHTC YouTube series.")
    path = ARTWORK_DIR / item[1]
    if not path.is_file():
        raise HTTPException(503, f"The {item[0]} video artwork is missing from this deployment.")
    return path


def google_error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("status") or "")
    description = payload.get("error_description")
    return str(description or error or "")


@router.get("/status")
async def youtube_status(verify: bool = Query(False), verify_token: bool = Query(False)) -> dict[str, Any]:
    try:
        missing = missing_youtube_settings()
    except HTTPException:
        missing = ["YOUTUBE_REFRESH_TOKEN"]
    ffmpeg_ready = shutil.which("ffmpeg") is not None
    result: dict[str, Any] = {
        "configured": not missing and ffmpeg_ready,
        "missing": missing,
        "ffmpeg_ready": ffmpeg_ready,
        "privacy_note": "Unverified YouTube API projects may restrict uploads to private viewing.",
    }
    if (verify or verify_token) and not missing:
        timeout = httpx.Timeout(connect=20.0, read=30.0, write=30.0, pool=20.0)
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                token = await refresh_access_token(client)
                if not verify:
                    result["authorization"] = "valid"
                    return result
                channel = await client.get(
                    "https://www.googleapis.com/youtube/v3/channels",
                    params={"part": "id,snippet", "mine": "true"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if channel.status_code == 200:
                    items = channel.json().get("items") or []
                    result["authorization"] = "valid"
                    result["channel_title"] = (
                        str(items[0].get("snippet", {}).get("title") or "") if items else ""
                    )
                else:
                    result["authorization"] = "invalid"
                    result["authorization_error"] = google_error_message(channel) or "YouTube rejected the channel authorization."
        except HTTPException as exc:
            result["authorization"] = "unreachable" if exc.status_code == 503 else "invalid"
            result["authorization_error"] = str(exc.detail)
        except httpx.HTTPError:
            result["authorization"] = "unreachable"
            result["authorization_error"] = "Google authorization could not be reached."
    return result


async def refresh_access_token(client: httpx.AsyncClient) -> str:
    missing = missing_youtube_settings()
    if missing:
        raise HTTPException(503, "YouTube upload is not configured. Add " + ", ".join(missing) + " to Railway Variables.")
    response = await client.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": os.environ["YOUTUBE_CLIENT_ID"],
            "client_secret": os.environ["YOUTUBE_CLIENT_SECRET"],
            "refresh_token": saved_refresh_token(),
            "grant_type": "refresh_token",
        },
    )
    if response.status_code == 429 or response.status_code >= 500:
        raise HTTPException(503, "Google authorization is temporarily unavailable.")
    if response.status_code != 200:
        reason = google_error_message(response)
        detail = "Google could not refresh the YouTube authorization."
        if reason:
            detail += f" Google reported: {reason}"
        detail += " Reconnect the channel and update its refresh token."
        raise HTTPException(502, detail)
    token = response.json().get("access_token")
    if not token:
        raise HTTPException(502, "Google returned no YouTube access token.")
    return str(token)


def render_video(audio_path: Path, artwork_path: Path, output_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise HTTPException(503, "MP4 conversion is unavailable. Install the system FFmpeg package.")
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
        "-protocol_whitelist", "file", "-f", "image2", "-loop", "1", "-framerate", "1", "-i", str(artwork_path),
        "-protocol_whitelist", "file", "-f", "mp3", "-i", str(audio_path),
        "-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-crf", "29",
        "-r", "30", "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart",
        str(output_path),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=900, check=False)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(504, "MP4 conversion took too long. Try a shorter episode.") from exc
    if completed.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
        detail = completed.stderr[-1200:].strip() or "FFmpeg could not encode the supplied MP3."
        raise HTTPException(422, f"MP4 conversion failed: {detail}")


async def set_custom_thumbnail(client: httpx.AsyncClient, token: str, video_id: str, artwork_path: Path) -> bool:
    try:
        response = await client.post(
            "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
            params={"videoId": video_id},
            content=artwork_path.read_bytes(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "image/jpeg",
            },
        )
    except httpx.HTTPError:
        return False
    return response.status_code in (200, 201)


async def start_youtube_upload(client: httpx.AsyncClient, token: str, video_path: Path, title: str, description: str, series_name: str, privacy_status: str) -> dict[str, Any]:
    size = video_path.stat().st_size
    metadata = {
        "snippet": {
            "title": title,
            "description": description,
            "categoryId": "25",
            "tags": ["RHTC", "Three Peaks", series_name],
            "defaultLanguage": "en",
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }
    session = await client.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        json=metadata,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": "video/mp4",
            "X-Upload-Content-Length": str(size),
        },
    )
    if session.status_code not in (200, 201):
        try:
            message = session.json().get("error", {}).get("message", "")
        except Exception:
            message = ""
        raise HTTPException(502, f"YouTube could not start the upload: {message or 'check the Google API project and channel authorization.'}")
    upload_url = session.headers.get("location")
    if not upload_url:
        raise HTTPException(502, "YouTube did not return an upload session.")
    video_id = None
    with video_path.open("rb") as video:
        offset = 0
        while offset < size:
            chunk = video.read(UPLOAD_CHUNK_BYTES)
            if not chunk:
                break
            end = offset + len(chunk) - 1
            response = await client.put(
                upload_url,
                content=chunk,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{size}",
                },
            )
            if response.status_code == 308:
                accepted = response.headers.get("range", "")
                if accepted:
                    match = re.fullmatch(r"bytes=0-(\d+)", accepted)
                    if not match:
                        raise HTTPException(502, "YouTube returned an invalid resumable-upload range.")
                    confirmed_offset = int(match.group(1)) + 1
                    if confirmed_offset > end + 1:
                        raise HTTPException(502, "YouTube acknowledged bytes beyond the current upload chunk.")
                else:
                    confirmed_offset = 0
                video.seek(confirmed_offset)
                offset = confirmed_offset
                continue
            if response.status_code not in (200, 201):
                try:
                    message = response.json().get("error", {}).get("message", "")
                except Exception:
                    message = ""
                raise HTTPException(502, f"YouTube upload failed: {message or 'the upload did not complete.'}")
            try:
                upload_data = response.json()
            except ValueError as exc:
                raise HTTPException(502, "YouTube returned an unreadable upload response.") from exc
            video_id = upload_data.get("id")
            status_data = upload_data.get("status")
            if isinstance(status_data, dict):
                actual_privacy_status = str(status_data.get("privacyStatus") or privacy_status).lower()
            else:
                actual_privacy_status = privacy_status
            break
    if not video_id:
        raise HTTPException(502, "YouTube did not confirm the uploaded video.")
    return {"video_id": str(video_id), "url": f"https://www.youtube.com/watch?v={video_id}", "privacy_status": actual_privacy_status}


@router.post("/publish")
async def publish_video(
    request: Request,
    audio: UploadFile = File(...),
    title: str = Form(..., min_length=1, max_length=100),
    description: str = Form("", max_length=5000),
    series: str = Form("policy_power_news"),
    privacy_status: str = Form("public"),
    story_url: str = Form("", max_length=2000),
    approval: str = Form("", max_length=80),
) -> dict[str, Any]:
    if privacy_status not in {"private", "unlisted", "public"}:
        raise HTTPException(400, "Choose Private, Unlisted, or Public visibility.")
    if not title.strip():
        raise HTTPException(400, "Enter a YouTube video title.")
    artwork_path = artwork_for_series(series)
    if missing_youtube_settings():
        raise HTTPException(503, "YouTube upload is not configured. Add YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, and YOUTUBE_REFRESH_TOKEN to Railway Variables.")
    if audio.content_type not in {"audio/mpeg", "audio/mp3", "application/octet-stream"} and not (audio.filename or "").lower().endswith(".mp3"):
        raise HTTPException(415, "Choose the narrated MP3 file.")
    payload = await audio.read(MAX_AUDIO_BYTES + 1)
    if len(payload) > MAX_AUDIO_BYTES:
        raise HTTPException(413, "The MP3 is larger than the 100 MB upload limit.")
    is_mp3 = payload.startswith(b"ID3") or (len(payload) > 1 and payload[0] == 0xFF and payload[1] & 0xE0 == 0xE0)
    if not is_mp3:
        raise HTTPException(400, "The supplied file does not look like a valid MP3.")
    with tempfile.TemporaryDirectory(prefix="rhtc-youtube-") as temp_dir:
        work = Path(temp_dir)
        audio_path = work / "episode.mp3"
        video_path = work / "episode.mp4"
        audio_path.write_bytes(payload)
        digest = publish_digest("youtube", title, description, series, privacy_status,
                                story_url, hashlib.sha256(payload).hexdigest())
        await asyncio.to_thread(consume_publish_approval, request, digest, approval)
        cached = await asyncio.to_thread(claim_publish_job, digest)
        if cached is not None:
            return cached
        try:
            await asyncio.to_thread(render_video, audio_path, artwork_path, video_path)
        except Exception:
            await asyncio.to_thread(release_publish_job, digest)
            raise
        timeout = httpx.Timeout(connect=20.0, read=180.0, write=180.0, pool=20.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            try:
                token = await refresh_access_token(client)
            except Exception:
                await asyncio.to_thread(release_publish_job, digest)
                raise
            result = await start_youtube_upload(client, token, video_path, title.strip(), description.strip(), SERIES_ARTWORKS[series][0], privacy_status)
            result.update(title=title.strip(), series=SERIES_ARTWORKS[series][0])
            await asyncio.to_thread(finish_publish_job, digest, result)
            if story_url.strip():
                # Record the confirmed YouTube ID before sending it back to the
                # browser. A lost browser response must not make a successful
                # upload look unpublished or invite a duplicate upload.
                await mark_news_published(NewsPublishedInput(
                    url=story_url,
                    video_id=result["video_id"],
                    video_url=result["url"],
                    privacy_status=result["privacy_status"],
                ))
            result["thumbnail_set"] = await set_custom_thumbnail(client, token, result["video_id"], artwork_path)
    return result
