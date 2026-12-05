from __future__ import annotations

from pathlib import Path
from struct import Struct
from typing import Annotated, BinaryIO, Literal
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator

from makersfridge.model_files import MAX_MODEL_BYTES, validate_model_file
from makersfridge.models import Asset, AssetKind, Product, RightsStatus, Sha256, utc_now
from makersfridge.storage import Catalog, atomic_write
from makersfridge.validation import sha256_file

COMMUNITY_MODELS_SUPPLIER = "community-models"
MAX_METADATA_BYTES = 16 * 1024
MAX_CONTAINER_OVERHEAD = 1024
SUBMISSION_ENTRIES = {"submission.json", "model"}
ZIP_END = Struct("<4s4H2LH")


class ModelSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = 1
    id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    name: str = Field(min_length=1, max_length=120, pattern=r"\S")
    description: str = Field(max_length=2000)
    filename: str = Field(min_length=1, max_length=180)
    size: int = Field(gt=0, le=MAX_MODEL_BYTES)
    sha256: Sha256

    @field_validator("name")
    @classmethod
    def printable_name(cls, value: str) -> str:
        if not value.isprintable():
            raise ValueError("Model name must be printable")
        return value

    @field_validator("description")
    @classmethod
    def printable_description(cls, value: str) -> str:
        if any(not character.isprintable() and character not in "\r\n\t" for character in value):
            raise ValueError("Model description contains unsupported control characters")
        return value


def write_model_submission(
    output: BinaryIO, submission: ModelSubmission, content: bytes
) -> None:
    """Write the two entries used by the app's release submission download."""
    with ZipFile(output, "w", compression=ZIP_STORED) as archive:
        archive.writestr("submission.json", submission.model_dump_json())
        archive.writestr("model", content)


def _check_envelope(stream: BinaryIO) -> None:
    """Bound ZIP directory parsing to the compact two-entry format the app writes."""
    size = stream.seek(0, 2)
    if not ZIP_END.size <= size <= MAX_MODEL_BYTES + MAX_METADATA_BYTES + MAX_CONTAINER_OVERHEAD:
        raise ValueError("Submission ZIP is empty or too large")
    stream.seek(-ZIP_END.size, 2)
    magic, disk, directory_disk, disk_count, count, length, offset, comment_size = ZIP_END.unpack(
        stream.read(ZIP_END.size)
    )
    if (
        magic != b"PK\x05\x06"
        or disk != 0
        or directory_disk != 0
        or disk_count != count
        or count != len(SUBMISSION_ENTRIES)
        or not 0 < length <= MAX_CONTAINER_OVERHEAD
        or offset + length + ZIP_END.size != size
        or comment_size != 0
    ):
        raise ValueError("Invalid submission ZIP. Download a new bundle from the model library.")
    if size >= ZIP_END.size + 20:
        stream.seek(-ZIP_END.size - 20, 2)
        if stream.read(4) == b"PK\x06\x07":
            raise ValueError("Submission ZIP uses an unsupported ZIP64 directory")


def _read_entry(archive: ZipFile, entry: ZipInfo, limit: int) -> bytes:
    if (
        entry.compress_type != ZIP_STORED
        or entry.compress_size != entry.file_size
        or not 0 < entry.file_size <= limit
    ):
        raise ValueError(f"Invalid size or encoding for submission entry {entry.filename!r}")
    with archive.open(entry) as stream:
        return stream.read(limit + 1)


def _read_submission(bundle: Path) -> tuple[ModelSubmission, bytes]:
    if not bundle.is_file():
        raise ValueError("Choose a release submission ZIP file")
    try:
        with bundle.open("rb") as stream:
            _check_envelope(stream)
            with ZipFile(stream) as archive:
                entries = archive.infolist()
                if (
                    len(entries) != len(SUBMISSION_ENTRIES)
                    or {entry.filename for entry in entries} != SUBMISSION_ENTRIES
                ):
                    raise ValueError("Submission ZIP must contain submission.json and model")
                metadata = _read_entry(
                    archive, archive.getinfo("submission.json"), MAX_METADATA_BYTES
                )
                submission = ModelSubmission.model_validate_json(metadata)
                content = _read_entry(archive, archive.getinfo("model"), submission.size)
    except (BadZipFile, NotImplementedError, RuntimeError) as error:
        raise ValueError(
            "Invalid submission ZIP. Download a new bundle from the model library."
        ) from error
    return submission, content


def import_model_submission(
    catalog: Catalog,
    bundle: Path,
    *,
    author: str,
    source_url: str,
    license_url: str,
) -> Product:
    """Stage an authorized model for review in the versioned release catalog."""
    author = author.strip()
    if not 0 < len(author) <= 120 or not author.isprintable():
        raise ValueError("Author must be a printable name of up to 120 characters")
    source = HttpUrl(source_url)
    license_source = HttpUrl(license_url)
    if any(url.username or url.password for url in (source, license_source)):
        raise ValueError("Source and license URLs cannot contain credentials")
    submission, content = _read_submission(bundle)
    model = validate_model_file(submission.filename, content)
    if (
        model.filename != submission.filename
        or model.size != submission.size
        or model.sha256 != submission.sha256
    ):
        raise ValueError("The submitted model does not match the recorded filename, size or hash")

    product_id = f"custom-{submission.id}"
    root = catalog.root.resolve()
    catalog = Catalog(root)
    product_path = catalog.product_path(product_id)
    blob = catalog.blob_path(model.sha256, Path(model.filename).suffix)
    for path in (product_path, blob):
        if path.resolve() != path:
            raise ValueError("Submission cannot use catalog paths that resolve through symlinks")

    with catalog.writer_lock():
        existing = catalog.load_product(product_id) if product_path.exists() else None
        timestamp = existing.first_seen if existing else utc_now()
        product = Product(
            id=product_id,
            name=submission.name,
            supplier_id=COMMUNITY_MODELS_SUPPLIER,
            manufacturer=author,
            description_text=submission.description,
            assets=[
                Asset(
                    id="cad-model",
                    kind=AssetKind.MODEL,
                    source_url=source,
                    original_filename=model.filename,
                    media_type=model.media_type,
                    sha256=model.sha256,
                    size=model.size,
                    blob_path=blob.relative_to(root).as_posix(),
                    rights_status=RightsStatus.LICENSED,
                    license_url=license_source,
                    retrieved_at=timestamp,
                    role="component",
                )
            ],
            first_seen=timestamp,
            last_seen=timestamp,
        )
        if existing and existing != product:
            raise ValueError(f"Catalog already contains a different record for {product_id}")
        created_blob = not blob.exists()
        if created_blob:
            atomic_write(blob, content)
        elif blob.stat().st_size != model.size or sha256_file(blob) != model.sha256:
            raise ValueError(f"Existing catalog blob does not match its SHA-256: {model.sha256}")
        if existing is None:
            try:
                catalog.write_product(product)
            except BaseException:
                if created_blob:
                    blob.unlink()
                raise
        return product
