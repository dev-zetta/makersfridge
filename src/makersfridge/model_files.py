from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
from struct import Struct
from xml.parsers import expat
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo
from zlib import error as ZlibError

MAX_MODEL_BYTES = 32 * 1024 * 1024
MAX_MODEL_PACKAGE_BYTES = 128 * 1024 * 1024
MAX_MODEL_PACKAGE_MEMBERS = 1024
ZIP_END = Struct("<4s4H2LH")
MAX_ZIP_DIRECTORY_BYTES = 2 * 1024 * 1024
MAX_XML_HEADER_BYTES = 64 * 1024
MODEL_FORMATS = {
    ".step": ("step", "model/step"),
    ".stp": ("step", "model/step"),
    ".stl": ("stl", "model/stl"),
    ".3mf": ("3mf", "model/3mf"),
}
WINDOWS_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])", re.IGNORECASE)


class ModelFileError(ValueError):
    """The file is missing, unsupported, or has invalid model packaging."""


class ModelFileTooLarge(ModelFileError):
    """The file exceeds the supported upload size."""


@dataclass(frozen=True)
class ModelFile:
    filename: str
    format: str
    media_type: str
    size: int
    sha256: str


def _validate_filename(filename: str) -> str:
    filename = filename.strip()
    if (
        not filename
        or len(filename) > 180
        or not filename.isprintable()
        or len(filename.encode()) > 255
        or filename.endswith(".")
        or any(character in '<>:"/\\|?*' for character in filename)
        or WINDOWS_DEVICE.fullmatch(filename.partition(".")[0].rstrip())
    ):
        raise ModelFileError("Choose a model file with a valid filename.")
    return filename


def _is_step(content: bytes) -> bool:
    head = content[:512].removeprefix(b"\xef\xbb\xbf").lstrip()
    return (
        head.startswith(b"ISO-10303-21;")
        and b"END-ISO-10303-21;" in content
        and b"\0" not in content
    )


def _is_stl(content: bytes) -> bool:
    if len(content) >= 84:
        faces = int.from_bytes(content[80:84], "little")
        if faces and len(content) == 84 + 50 * faces:
            return True

    head = content[:4096].removeprefix(b"\xef\xbb\xbf").lstrip()
    return (
        re.match(rb"solid(?:[ \t]|[\r\n])", head, re.IGNORECASE) is not None
        and re.search(rb"(?im)^[ \t]*facet[ \t]+normal[ \t]+", content) is not None
        and re.search(rb"(?im)^[ \t]*endsolid(?:[ \t].*)?[ \t\r\n]*\Z", content[-4096:])
        is not None
        and b"\0" not in content
    )


def _bounded_zip_directory(content: bytes) -> bool:
    # Check before ZipFile builds its entry index. An upload cannot need ZIP64.
    end = content.rfind(b"PK\x05\x06", max(0, len(content) - ZIP_END.size - 65535))
    if end < 0 or len(content) < end + ZIP_END.size:
        return False
    _, disk, directory_disk, disk_members, members, size, offset, comment = ZIP_END.unpack_from(
        content, end
    )
    return (
        disk == directory_disk == 0
        and 0 < disk_members == members <= MAX_MODEL_PACKAGE_MEMBERS
        and size <= MAX_ZIP_DIRECTORY_BYTES
        and offset + size == end
        and end + ZIP_END.size + comment == len(content)
        and (end < 20 or content[end - 20 : end - 16] != b"PK\x06\x07")
    )


def _safe_zip_member(info: ZipInfo) -> bool:
    name = info.orig_filename.rstrip("/")
    return (
        name == info.filename.rstrip("/")
        and "\\" not in name
        and ":" not in name
        and name.isprintable()
        and all(part not in {"", ".", ".."} for part in name.split("/"))
        and not stat.S_ISLNK(info.external_attr >> 16)
        and not info.flag_bits & 1
        and info.compress_type in {ZIP_STORED, ZIP_DEFLATED}
    )


class _XmlRootFound(Exception):
    pass


def _xml_root(package: ZipFile, name: str) -> str | None:
    def handle_element(element: str, _: dict[str, str]) -> None:
        raise _XmlRootFound(element.rsplit(" ", 1)[-1])

    def reject_doctype(*_: object) -> None:
        raise ModelFileError("3MF XML must not contain a document type declaration.")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.StartElementHandler = handle_element
    parser.StartDoctypeDeclHandler = reject_doctype
    with package.open(name) as part:
        try:
            parser.Parse(part.read(MAX_XML_HEADER_BYTES), False)
        except _XmlRootFound as root:
            return str(root)
    return None


def _is_3mf(content: bytes) -> bool:
    if not content.startswith(b"PK\x03\x04") or not _bounded_zip_directory(content):
        return False
    try:
        with ZipFile(BytesIO(content)) as package:
            members = package.infolist()
            if (
                len(members) > MAX_MODEL_PACKAGE_MEMBERS
                or sum(member.file_size for member in members) > MAX_MODEL_PACKAGE_BYTES
                or not all(_safe_zip_member(member) for member in members)
            ):
                return False
            names = {member.filename.casefold() for member in members}
            if len(names) != len(members):
                return False
            model_parts = [
                member.filename for member in members if member.filename.lower().endswith(".model")
            ]
            return (
                _xml_root(package, "[Content_Types].xml") == "Types"
                and _xml_root(package, "_rels/.rels") == "Relationships"
                and bool(model_parts)
                and all(_xml_root(package, name) == "model" for name in model_parts)
            )
    except (BadZipFile, EOFError, LookupError, NotImplementedError, ZlibError, expat.ExpatError):
        return False


def validate_model_file(filename: str, content: bytes) -> ModelFile:
    if not content:
        raise ModelFileError("Choose a non-empty CAD file.")
    if len(content) > MAX_MODEL_BYTES:
        raise ModelFileTooLarge("CAD files can be up to 32 MiB.")
    filename = _validate_filename(filename)
    model_format = MODEL_FORMATS.get(PurePosixPath(filename).suffix.lower())
    if model_format is None:
        raise ModelFileError("Choose a STEP, STL, or 3MF file.")
    format_name, media_type = model_format
    validators = {"step": _is_step, "stl": _is_stl, "3mf": _is_3mf}
    if not validators[format_name](content):
        raise ModelFileError(f"The file does not look like a valid {format_name.upper()} model.")
    return ModelFile(filename, format_name, media_type, len(content), sha256(content).hexdigest())
