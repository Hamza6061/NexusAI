"""Bounded cloud image analysis contracts."""

from pydantic import BaseModel, ConfigDict, Field

from nexusai.api.schemas.intelligence import GenerationResponse
from nexusai.application.services.image_validation import (
    MAX_IMAGE_BASE64_CHARACTERS,
    ImageMediaType,
    PreparedMediaType,
)

# Allow JSON punctuation and escaped question text as bounded overhead.
MAX_VISION_BODY_BYTES = MAX_IMAGE_BASE64_CHARACTERS + 16_384


class VisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=1000)
    media_type: ImageMediaType
    image_base64: str = Field(
        min_length=4, max_length=MAX_IMAGE_BASE64_CHARACTERS, repr=False
    )


class VisionResponse(BaseModel):
    answer: str
    image_width: int
    image_height: int
    media_type: PreparedMediaType
    generation: GenerationResponse
    elapsed_ms: float
