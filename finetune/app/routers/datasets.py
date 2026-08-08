import uuid

from fastapi import APIRouter, HTTPException, UploadFile

from app.dataset_utils import DatasetFormatError, validate_and_save_upload
from app.schemas import DatasetUploadResponse
from app.settings import settings

router = APIRouter(prefix="/finetune/api/datasets", tags=["datasets"])


@router.post("/upload", response_model=DatasetUploadResponse)
async def upload_dataset(file: UploadFile) -> DatasetUploadResponse:
    raw = await file.read()
    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    if len(raw) > max_bytes:
        raise HTTPException(413, f"upload exceeds {settings.MAX_UPLOAD_MB}MB limit")

    upload_id = uuid.uuid4().hex
    dest = settings.DATASETS_DIR / f"{upload_id}.jsonl"
    try:
        num_examples = validate_and_save_upload(raw, dest)
    except DatasetFormatError as exc:
        raise HTTPException(400, str(exc)) from exc

    return DatasetUploadResponse(upload_id=upload_id, num_examples=num_examples)
