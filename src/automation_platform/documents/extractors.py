import os
import re
from functools import lru_cache
from pathlib import Path

SUPPORTED_EXTENSIONS = {".txt", ".md", ".docx", ".pdf", ".xlsx", ".pptx"}


@lru_cache(maxsize=1)
def get_converter(artifacts_path=None):
    try:
        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            PdfPipelineOptions,
            RapidOcrOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ModuleNotFoundError as error:
        if error.name == "docling":
            raise ImportError(
                'Install the document dependencies: python -m pip install -e ".[documents]"'
            ) from None
        raise
    options = PdfPipelineOptions(
        artifacts_path=artifacts_path,
        do_ocr=True,
        do_table_structure=True,
        ocr_options=RapidOcrOptions(backend="torch", lang=["es"]),
        enable_remote_services=False,
        accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU),
    )
    return DocumentConverter(
        allowed_formats=[
            InputFormat.PDF,
            InputFormat.DOCX,
            InputFormat.XLSX,
            InputFormat.PPTX,
        ],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)},
    )


def extract_text(path: Path) -> str:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Unsupported source extension: {suffix}")
    if suffix in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8-sig")
    else:
        result = get_converter(
            os.environ.get("DOCLING_ARTIFACTS_PATH") or None
        ).convert(path)
        if result.status.value != "success":
            raise ValueError(
                f"Incomplete Docling conversion: {result.status.value}. The document was not prepared."
            )
        export_options = {
            "image_placeholder": "",
            "traverse_pictures": True,
            "compact_tables": True,
        }
        if suffix == ".xlsx":
            sheets = [
                group
                for group in result.document.groups
                if group.label.value == "sheet"
            ]
            parts = []
            for page_no, sheet in zip(
                sorted(result.document.pages), sheets, strict=True
            ):
                body = result.document.export_to_markdown(
                    page_no=page_no, **export_options
                )
                if body.strip():
                    parts.append(f"## {sheet.name}\n\n{body}")
            text = "\n\n".join(parts)
        else:
            text = result.document.export_to_markdown(**export_options)
    if not text.strip():
        raise ValueError("Document has no readable text after extraction.")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", text):
        raise ValueError("Document contains invalid text characters.")
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()
