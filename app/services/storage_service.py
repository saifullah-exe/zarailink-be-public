import asyncio
import cloudinary
import cloudinary.uploader
import cloudinary.api
import cloudinary.utils
import time
import uuid
from cloudinary.utils import cloudinary_url
from fastapi import UploadFile
from app.core.config import get_settings

settings = get_settings()

cloudinary.config(
    cloud_name=settings.cloudinary_cloud_name,
    api_key=settings.cloudinary_api_key,
    api_secret=settings.cloudinary_api_secret
)

async def upload_image(file: UploadFile, folder: str) -> str:
    try:
        contents = await file.read()
        
        def _upload():
            return cloudinary.uploader.upload(contents, folder=folder, resource_type="image")
            
        result = await asyncio.to_thread(_upload)
        return result["secure_url"]
    except Exception as e:
        raise RuntimeError(f"Image upload failed: {str(e)}")

async def upload_audio(file: UploadFile, folder: str) -> str:
    """Upload audio file to Cloudinary. Returns secure_url."""
    try:
        contents = await file.read()
        def _upload():
            return cloudinary.uploader.upload(
                contents,
                folder=folder,
                resource_type="video"   # Cloudinary uses "video" for audio files
            )
        result = await asyncio.to_thread(_upload)
        return result["secure_url"]
    except Exception as e:
        raise RuntimeError(f"Audio upload failed: {str(e)}")


# --- ZaraiReels video helpers -------------------------------------------------

REEL_MAX_BYTES = 50 * 1024 * 1024
REEL_MIN_DURATION_SEC = 5
REEL_MAX_DURATION_SEC = 180
REEL_FORMATS = {"mp4", "mov"}

# One constant used by BOTH explicit(eager=...) and the URL builder. If they differ even slightly,
# Cloudinary treats them as different derivatives and every first play transcodes on the fly.
PLAYBACK_TRANSFORMATION = {"width": 854, "height": 854, "crop": "limit",
                           "quality": "auto", "video_codec": "auto"}
THUMBNAIL_TRANSFORMATION = {"start_offset": "1", "width": 480, "crop": "limit", "quality": "auto"}
# Adaptive-bitrate HLS. Cloudinary also builds sp_auto on the fly (verified 2026-10-17: master playlist,
# 3 variants); eager generation at finalize just means the first viewer doesn't wait for it.
HLS_TRANSFORMATION = {"streaming_profile": "auto"}


def build_playback_url(public_id: str) -> str:
    return cloudinary_url(public_id, resource_type="video", format="mp4", secure=True,
                          transformation=[PLAYBACK_TRANSFORMATION])[0]


def build_hls_url(public_id: str) -> str:
    return cloudinary_url(public_id, resource_type="video", format="m3u8", secure=True,
                          transformation=[HLS_TRANSFORMATION])[0]


def build_thumbnail_url(public_id: str) -> str:
    return cloudinary_url(public_id, resource_type="video", format="jpg", secure=True,
                          transformation=[THUMBNAIL_TRANSFORMATION])[0]


def make_reel_signature(user_id: uuid.UUID) -> dict:
    """Signed direct-upload params. overwrite=false is a security control: without it the
    signature could be reused to replace an already-approved video."""
    public_id = f"zarailink/reels/{user_id}/{uuid.uuid4().hex}"
    params = {"timestamp": str(int(time.time())), "public_id": public_id,
              "overwrite": "false", "allowed_formats": "mp4,mov"}
    signature = cloudinary.utils.api_sign_request(params, settings.cloudinary_api_secret)
    return {
        "upload_url": f"https://api.cloudinary.com/v1_1/{settings.cloudinary_cloud_name}/video/upload",
        "fields": {**params, "api_key": settings.cloudinary_api_key, "signature": signature},
        "max_bytes": REEL_MAX_BYTES,
        "max_duration_sec": REEL_MAX_DURATION_SEC,
    }


async def get_video_resource(public_id: str) -> dict:
    # media_metadata=True is what makes the Admin API return `duration` (verified 2026-10-17; without it finalize always 422s)
    return await asyncio.to_thread(cloudinary.api.resource, public_id, resource_type="video", media_metadata=True)


async def trigger_playback_derivative(public_id: str) -> None:
    await asyncio.to_thread(cloudinary.uploader.explicit, public_id, type="upload",
                            resource_type="video", eager=[PLAYBACK_TRANSFORMATION, {**HLS_TRANSFORMATION, "format": "m3u8"}], eager_async=True)


async def destroy_video(public_id: str) -> None:
    await asyncio.to_thread(cloudinary.uploader.destroy, public_id, resource_type="video", invalidate=True)


async def list_reel_assets(next_cursor: str | None = None) -> dict:
    kwargs = {"type": "upload", "resource_type": "video", "prefix": "zarailink/reels/", "max_results": 500}
    if next_cursor:
        kwargs["next_cursor"] = next_cursor
    return await asyncio.to_thread(cloudinary.api.resources, **kwargs)
