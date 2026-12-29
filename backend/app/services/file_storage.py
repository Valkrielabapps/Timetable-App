"""
Where uploaded documents are kept.

Production: a Cloudflare R2 bucket (S3-compatible), set by the R2_* settings
in app/core/config.py. Development and tests: a plain folder
(FILE_STORAGE_DIR). With neither set, StorageNotConfigured is raised, which
the routers turn into a clear 503 - writing a lesson plan in the app still
works, only attaching a document does not.

Files are only ever read back through the API (after the access check), never
through a public link, so a bucket can stay fully private.
"""
from pathlib import Path

from app.core.config import settings


class StorageNotConfigured(Exception):
    pass


def _r2_ready() -> bool:
    return all([settings.r2_account_id, settings.r2_access_key_id, settings.r2_secret_access_key, settings.r2_bucket])


def configured() -> bool:
    return _r2_ready() or bool(settings.file_storage_dir)


def _r2():
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=f"https://{settings.r2_account_id}.r2.cloudflarestorage.com",
        aws_access_key_id=settings.r2_access_key_id,
        aws_secret_access_key=settings.r2_secret_access_key,
        region_name="auto",
        config=Config(signature_version="s3v4", retries={"max_attempts": 3, "mode": "standard"}),
    )


def _local_path(key: str) -> Path:
    root = Path(settings.file_storage_dir).resolve()
    path = (root / key).resolve()
    if root not in path.parents:  # a key can never climb out of the folder
        raise ValueError("bad storage key")
    return path


def put(key: str, data: bytes, content_type: str) -> None:
    if _r2_ready():
        _r2().put_object(Bucket=settings.r2_bucket, Key=key, Body=data, ContentType=content_type)
    elif settings.file_storage_dir:
        path = _local_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        raise StorageNotConfigured()


def get(key: str) -> bytes:
    if _r2_ready():
        return _r2().get_object(Bucket=settings.r2_bucket, Key=key)["Body"].read()
    if settings.file_storage_dir:
        return _local_path(key).read_bytes()
    raise StorageNotConfigured()


def delete(key: str) -> None:
    """Best effort: a file that is already gone, or storage that is down, must
    not stop a plan from being edited or deleted."""
    try:
        if _r2_ready():
            _r2().delete_object(Bucket=settings.r2_bucket, Key=key)
        elif settings.file_storage_dir:
            _local_path(key).unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
