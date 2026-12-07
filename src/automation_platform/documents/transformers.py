from pathlib import Path

from .extractors import extract_text

TRANSFORMER_VERSION = "docling-2.156.0-markdown-docx-v2"


def transform_document(
    original: Path, title: str, directory: Path
) -> tuple[Path, Path]:
    from docx import Document
    from docx.shared import Inches, Pt

    text = extract_text(original)
    directory.mkdir(parents=True, exist_ok=True)
    markdown = directory / "content.md"
    content = text if text.startswith("#") else f"# {title}\n\n{text}"
    content = content.rstrip("\n") + "\n"
    markdown.write_text(content, encoding="utf-8", newline="\n")
    document = Document()
    normal = document.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(12)
    normal.paragraph_format.space_after = Pt(0)
    document.core_properties.title = title
    for section in document.sections:
        section.page_width = Inches(8.5)
        section.page_height = Inches(11)
        section.top_margin = section.bottom_margin = Inches(1)
        section.left_margin = section.right_margin = Inches(1)
    for line in content.splitlines():
        document.add_paragraph(line)
    docx = directory / "document.docx"
    document.save(docx)
    if not markdown.stat().st_size or not Document(docx).paragraphs:
        raise ValueError("Transformation produced an invalid document.")
    return markdown, docx
