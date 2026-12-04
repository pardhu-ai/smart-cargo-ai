"""Shared in-memory validation for uploaded cargo images."""

import cv2
import numpy as np
from fastapi import HTTPException, UploadFile

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
SUPPORTED_IMAGE_TYPES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/bmp",
        "image/tiff",
    }
)


async def decode_uploaded_image(file: UploadFile) -> np.ndarray:
    """Validate the multipart type and limits, then decode the image in memory."""
    media_type = (file.content_type or "").split(";", maxsplit=1)[0].strip().lower()
    if media_type not in SUPPORTED_IMAGE_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Unsupported image type. Upload a JPEG, PNG, WebP, BMP, or TIFF image.",
        )

    contents = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds the 10 MiB upload limit.")
    if not contents:
        raise HTTPException(status_code=400, detail="The uploaded image is empty.")

    try:
        image = cv2.imdecode(np.frombuffer(contents, dtype=np.uint8), cv2.IMREAD_COLOR)
    except cv2.error as error:
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid image.") from error
    if image is None:
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid image.")

    image_height, image_width = image.shape[:2]
    if image_width * image_height > MAX_IMAGE_PIXELS:
        raise HTTPException(status_code=413, detail="Image dimensions exceed the 40 megapixel limit.")
    return image
