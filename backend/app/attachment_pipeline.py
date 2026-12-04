from __future__ import annotations

import hashlib
import logging
from email.message import EmailMessage
from pathlib import Path

try:
    import pytesseract
except ImportError:  # pragma: no cover
    pytesseract = None

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

try:
    from pdf2image import convert_from_path
except ImportError:  # pragma: no cover
    convert_from_path = None

from sqlalchemy.orm import Session

from .config import ARCHIVE_DIR
from .database import SessionLocal
from .models import Attachment, Email
from .storage import compute_sha256, ensure_safe_path, safe_write_bytes

try:
    import rawpy
except Exception:  # pragma: no cover
    rawpy = None

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

ATTACHMENT_EXTENSIONS = {
    "pdf": "pdf",
    "jpg": "jpg",
    "jpeg": "jpg",
    "png": "png",
    "gif": "gif",
    "bmp": "bmp",
    "tiff": "tiff",
    "tif": "tiff",
    "webp": "webp",
    "heic": "heic",
    "cr2": "cr2",
    "nef": "nef",
    "arw": "arw",
    "orf": "orf",
    "rw2": "rw2",
    "dng": "dng",
    "txt": "txt",
    "docx": "docx",
}

IMAGE_EXTENSIONS = {
    "jpg",
    "jpeg",
    "png",
    "gif",
    "bmp",
    "tiff",
    "tif",
    "webp",
    "heic",
    "cr2",
    "nef",
    "arw",
    "orf",
    "rw2",
    "dng",
}


def _safe_attachment_dir(extension: str) -> Path:
    path = ARCHIVE_DIR / "attachments" / extension
    return ensure_safe_path(path, [ARCHIVE_DIR])


def _generate_attachment_path(sha256_hash: str, extension: str) -> Path:
    safe_dir = _safe_attachment_dir(extension)
    return safe_dir / f"{sha256_hash}.{extension}"


def _normalize_extension(filename: str) -> str:
    if "." in filename:
        ext = filename.rsplit(".", 1)[1].lower()
    else:
        ext = "bin"
    if ext not in ATTACHMENT_EXTENSIONS:
        ext = "bin"
    return ext


def _store_attachment_bytes(data: bytes, filename: str, mime_type: str) -> tuple[Path, str]:
    extension = _normalize_extension(filename)
    sha256_hash = compute_sha256(data)
    target_path = _generate_attachment_path(sha256_hash, extension)
    if not target_path.exists():
        safe_write_bytes(target_path, data)
    return target_path, sha256_hash


def _open_image(image_path: Path) -> Image.Image:
    try:
        image = Image.open(image_path)
        image.load()
        return image
    except Exception as exc:
        if rawpy is not None and image_path.suffix.lower().lstrip(".") in {
            "cr2",
            "nef",
            "arw",
            "orf",
            "rw2",
            "dng",
        }:
            with rawpy.imread(str(image_path)) as raw:
                rgb = raw.postprocess(output_bps=8)
            return Image.fromarray(rgb)
        raise


def _generate_image_thumbnail(image_path: Path, thumbnail_path: Path) -> Path:
    if Image is None:
        raise RuntimeError("Pillow is required for image thumbnail generation")
    image = _open_image(image_path)
    try:
        image.thumbnail((400, 400))
        thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
        image.convert("RGB").save(thumbnail_path, format="PNG")
    finally:
        image.close()
    return thumbnail_path


def _generate_pdf_thumbnail(pdf_path: Path, thumbnail_path: Path) -> Path:
    if convert_from_path is None:
        raise RuntimeError("pdf2image is required for PDF thumbnail generation")
    pages = convert_from_path(str(pdf_path), dpi=150, first_page=1, last_page=1)
    if not pages:
        raise ValueError(f"Unable to render PDF for thumbnail: {pdf_path}")
    page = pages[0]
    page.thumbnail((400, 400))
    thumbnail_path.parent.mkdir(parents=True, exist_ok=True)
    page.save(thumbnail_path, format="PNG")
    return thumbnail_path


def extract_text_from_image(image_path: Path) -> str:
    with Image.open(image_path) as image:
        if image.mode not in {"RGB", "L"}:
            image = image.convert("RGB")
        try:
            return pytesseract.image_to_string(image)
        except TypeError as exc:
            logger.warning("OCR skipped unsupported image type for %s: %s", image_path, exc)
            return ""


def extract_text_from_pdf(pdf_path: Path) -> str:
    text_parts: list[str] = []
    images = convert_from_path(str(pdf_path), dpi=200)
    for page in images:
        text_parts.append(pytesseract.image_to_string(page))
    return "\n".join(text_parts)


def extract_attachments_from_message(message: EmailMessage) -> list[tuple[str, str, bytes]]:
    attachments: list[tuple[str, str, bytes]] = []
    if hasattr(message, "iter_attachments"):
        for part in message.iter_attachments():
            filename = part.get_filename()
            if not filename:
                continue
            data = part.get_payload(decode=True)
            if not data:
                continue
            attachments.append((filename, part.get_content_type(), data))
    else:
        for part in message.walk():
            if part.is_multipart():
                continue
            filename = part.get_filename()
            if not filename:
                continue
            data = part.get_payload(decode=True)
            if not data:
                continue
            attachments.append((filename, part.get_content_type(), data))
    return attachments


def _attachment_text_for_file(extension: str, file_path: Path) -> str | None:
    if extension in IMAGE_EXTENSIONS:
        try:
            return extract_text_from_image(file_path)
        except Exception as exc:
            logger.warning("OCR skipped for %s: %s", file_path, exc)
            return ""
    if extension == "pdf":
        try:
            return extract_text_from_pdf(file_path)
        except Exception as exc:
            logger.warning("PDF OCR skipped for %s: %s", file_path, exc)
            return ""
    return None


def save_attachment_for_email(email: Email, filename: str, mime_type: str, data: bytes, session: Session) -> Attachment:
    attachment_path, sha256_hash = _store_attachment_bytes(data, filename, mime_type)
    extension = _normalize_extension(filename)
    thumbnail_path = None
    extracted_text = None

    if extension in IMAGE_EXTENSIONS:
        thumbnail_dir = ARCHIVE_DIR / "thumbnails"
        thumbnail_file = thumbnail_dir / f"{sha256_hash}.png"
        try:
            thumbnail_path = _generate_image_thumbnail(attachment_path, thumbnail_file).as_posix()
        except Exception as exc:
            logger.warning("Unable to generate thumbnail for %s: %s", attachment_path, exc)
            thumbnail_path = None
        extracted_text = _attachment_text_for_file(extension, attachment_path)
    elif extension == "pdf":
        thumbnail_dir = ARCHIVE_DIR / "thumbnails"
        thumbnail_file = thumbnail_dir / f"{sha256_hash}.png"
        try:
            thumbnail_path = _generate_pdf_thumbnail(attachment_path, thumbnail_file).as_posix()
        except Exception as exc:
            # Like image thumbnails: a thumbnail failure must not abort sync.
            logger.warning("Unable to generate PDF thumbnail for %s: %s", attachment_path, exc)
            thumbnail_path = None
        extracted_text = _attachment_text_for_file(extension, attachment_path)

    attachment_record = Attachment(
        email_id=email.id,
        filename=filename,
        extension=extension,
        mime_type=mime_type,
        size=len(data),
        sha256=sha256_hash,
        file_path=str(attachment_path),
        thumbnail_path=thumbnail_path,
        extracted_text=extracted_text,
    )
    session.add(attachment_record)
    return attachment_record


def process_pending_attachments() -> dict[str, int]:
    processed = 0
    with SessionLocal() as session:
        pending = session.query(Attachment).filter(
            (Attachment.thumbnail_path == None) | (Attachment.extracted_text == None)
        ).all()
        for attachment in pending:
            file_path = Path(attachment.file_path)
            if not file_path.exists():
                continue
            try:
                thumbnail_path = None
                extracted_text = _attachment_text_for_file(attachment.extension, file_path)
                if attachment.extension in IMAGE_EXTENSIONS:
                    thumbnail_dir = ARCHIVE_DIR / "thumbnails"
                    thumbnail_path = _generate_image_thumbnail(file_path, thumbnail_dir / f"{attachment.sha256}.png").as_posix()
                elif attachment.extension == "pdf":
                    thumbnail_dir = ARCHIVE_DIR / "thumbnails"
                    thumbnail_path = _generate_pdf_thumbnail(file_path, thumbnail_dir / f"{attachment.sha256}.png").as_posix()

                if thumbnail_path:
                    attachment.thumbnail_path = thumbnail_path
                if extracted_text is not None:
                    attachment.extracted_text = extracted_text
                processed += 1
            except Exception as exc:
                logger.warning("Failed to process attachment %s: %s", attachment.id, exc)
        if processed:
            session.commit()
    return {"processed": processed}
