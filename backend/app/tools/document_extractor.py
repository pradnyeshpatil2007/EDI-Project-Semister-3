"""
backend/app/tools/document_extractor.py

Ingestion and structural extraction engine for user-uploaded study materials:
PDF, PPTX/PPT, DOCX, TXT, and Markdown (MD).

Key Architecture:
- Two-tier representation:
  Tier 1: High-level DocumentManifest (structural outline: TOC, slide titles, H1/H2 headings,
          atomic section snippets). Fits compactly in Agent 1's context window (~1-3 KB).
  Tier 2: Persisted content chunks (5-10 pages or 6-12 slides per chunk) stored locally
          on disk under logs/materials/{session_id}/chunks/. Agent 2 loads only the specific
          chunks referenced by each node, avoiding dual-read token exhaustion.
- Zero mock data.
- 100% offline, free parsers (pypdf, python-pptx, python-docx).
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Optional
from uuid import uuid4

from app.schemas.course_schemas import DocumentManifest, DocumentReference, DocumentSection

logger = logging.getLogger(__name__)

BASE_MATERIALS_DIR = Path(__file__).resolve().parent.parent.parent / "logs" / "materials"
BASE_MATERIALS_DIR.mkdir(parents=True, exist_ok=True)


def ensure_materials_dir(session_id: str) -> Path:
    session_dir = BASE_MATERIALS_DIR / session_id / "chunks"
    session_dir.mkdir(parents=True, exist_ok=True)
    return session_dir


def _clean_text(text: str) -> str:
    """Normalize excess whitespace while preserving line-level structure."""
    if not text:
        return ""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def parse_pdf(file_path: Path, file_id: str, file_name: str, session_id: str) -> tuple[dict, list[DocumentSection], list[dict]]:
    """
    Parses a PDF file into structural sections and 5-10 page chunks.
    Uses pypdf.
    """
    import pypdf

    reader = pypdf.PdfReader(str(file_path))
    total_pages = len(reader.pages)
    
    sections: list[DocumentSection] = []
    chunks: list[dict] = []
    
    # Try reading outline / bookmarks if available
    outline_titles: list[str] = []
    try:
        if reader.outline:
            for item in reader.outline:
                if isinstance(item, dict) and "/Title" in item:
                    outline_titles.append(str(item["/Title"]))
                elif hasattr(item, "title"):
                    outline_titles.append(str(item.title))
    except Exception as e:
        logger.debug("Could not extract PDF outline: %s", e)

    # Chunk into 5-8 pages per unit
    CHUNK_SIZE = 6
    for start_idx in range(0, total_pages, CHUNK_SIZE):
        end_idx = min(start_idx + CHUNK_SIZE, total_pages)
        page_texts = []
        first_heading = ""
        
        for p_idx in range(start_idx, end_idx):
            try:
                page = reader.pages[p_idx]
                p_text = page.extract_text() or ""
                p_text = _clean_text(p_text)
                if p_text:
                    if not first_heading:
                        first_line = p_text.split("\n")[0][:100].strip()
                        if len(first_line) > 3:
                            first_heading = first_line
                    page_texts.append(f"--- Page {p_idx + 1} ---\n{p_text}")
            except Exception as ex:
                logger.warning("Error reading page %d of %s: %s", p_idx + 1, file_name, ex)

        full_chunk_text = "\n\n".join(page_texts)
        if not full_chunk_text.strip():
            continue

        chunk_id = f"chk_{file_id}_{start_idx + 1}_{end_idx}"
        title = first_heading if first_heading else f"{file_name} (Pages {start_idx + 1}-{end_idx})"
        
        snippet = full_chunk_text[:200].replace("\n", " ").strip() + "..."
        
        sec = DocumentSection(
            section_id=chunk_id,
            file_id=file_id,
            file_name=file_name,
            title=title,
            page_start=start_idx + 1,
            page_end=end_idx,
            slide_numbers=None,
            snippet=snippet,
            char_count=len(full_chunk_text),
        )
        sections.append(sec)

        chunk_data = {
            "chunk_id": chunk_id,
            "file_id": file_id,
            "file_name": file_name,
            "title": title,
            "page_start": start_idx + 1,
            "page_end": end_idx,
            "slide_numbers": None,
            "text": full_chunk_text,
        }
        chunks.append(chunk_data)

    file_summary = {
        "file_id": file_id,
        "file_name": file_name,
        "file_type": "pdf",
        "total_pages_or_slides": total_pages,
        "outline_sample": outline_titles[:10] if outline_titles else [s.title for s in sections[:5]],
    }
    return file_summary, sections, chunks


def parse_pptx(file_path: Path, file_id: str, file_name: str, session_id: str) -> tuple[dict, list[DocumentSection], list[dict]]:
    """
    Parses a PPTX file into slide chunks (6-10 slides each).
    Uses python-pptx.
    """
    from pptx import Presentation

    prs = Presentation(str(file_path))
    slides = list(prs.slides)
    total_slides = len(slides)

    sections: list[DocumentSection] = []
    chunks: list[dict] = []

    CHUNK_SIZE = 8
    for start_idx in range(0, total_slides, CHUNK_SIZE):
        end_idx = min(start_idx + CHUNK_SIZE, total_slides)
        slide_texts = []
        chunk_titles = []

        for s_idx in range(start_idx, end_idx):
            slide = slides[s_idx]
            slide_num = s_idx + 1
            s_title = ""
            s_body_parts = []

            for shape in slide.shapes:
                if not shape.has_text_frame:
                    continue
                text = _clean_text(shape.text_frame.text)
                if not text:
                    continue
                # If shape is title
                if shape == slide.shapes.title or (not s_title and len(text.split("\n")[0]) < 100):
                    if not s_title:
                        s_title = text.split("\n")[0]
                s_body_parts.append(text)

            if s_title:
                chunk_titles.append(s_title)
            joined_slide = f"--- Slide {slide_num}: {s_title or 'Untitled'} ---\n" + "\n".join(s_body_parts)
            slide_texts.append(joined_slide)

        full_chunk_text = "\n\n".join(slide_texts)
        if not full_chunk_text.strip():
            continue

        chunk_id = f"chk_{file_id}_slides_{start_idx + 1}_{end_idx}"
        main_title = chunk_titles[0] if chunk_titles else f"{file_name} (Slides {start_idx + 1}-{end_idx})"
        snippet = full_chunk_text[:200].replace("\n", " ").strip() + "..."

        sec = DocumentSection(
            section_id=chunk_id,
            file_id=file_id,
            file_name=file_name,
            title=main_title,
            page_start=None,
            page_end=None,
            slide_numbers=list(range(start_idx + 1, end_idx + 1)),
            snippet=snippet,
            char_count=len(full_chunk_text),
        )
        sections.append(sec)

        chunk_data = {
            "chunk_id": chunk_id,
            "file_id": file_id,
            "file_name": file_name,
            "title": main_title,
            "page_start": None,
            "page_end": None,
            "slide_numbers": list(range(start_idx + 1, end_idx + 1)),
            "text": full_chunk_text,
        }
        chunks.append(chunk_data)

    file_summary = {
        "file_id": file_id,
        "file_name": file_name,
        "file_type": "pptx",
        "total_pages_or_slides": total_slides,
        "outline_sample": [s.title for s in sections[:8]],
    }
    return file_summary, sections, chunks


def parse_docx(file_path: Path, file_id: str, file_name: str, session_id: str) -> tuple[dict, list[DocumentSection], list[dict]]:
    """
    Parses a DOCX document using python-docx. Groups by Heading 1/2 or word budget (~1500 words).
    """
    import docx

    doc = docx.Document(str(file_path))
    sections: list[DocumentSection] = []
    chunks: list[dict] = []

    current_title = ""
    current_paragraphs: list[str] = []
    chunk_index = 1
    total_words = 0

    def flush_chunk():
        nonlocal current_title, current_paragraphs, chunk_index
        if not current_paragraphs:
            return
        chunk_text = "\n\n".join(current_paragraphs)
        if not chunk_text.strip():
            return
        chunk_id = f"chk_{file_id}_part_{chunk_index}"
        title = current_title if current_title else f"{file_name} (Section {chunk_index})"
        snippet = chunk_text[:200].replace("\n", " ").strip() + "..."
        sec = DocumentSection(
            section_id=chunk_id,
            file_id=file_id,
            file_name=file_name,
            title=title,
            snippet=snippet,
            char_count=len(chunk_text),
        )
        sections.append(sec)
        chunks.append({
            "chunk_id": chunk_id,
            "file_id": file_id,
            "file_name": file_name,
            "title": title,
            "text": chunk_text,
        })
        chunk_index += 1
        current_paragraphs = []
        current_title = ""

    for p in doc.paragraphs:
        txt = _clean_text(p.text)
        if not txt:
            continue
        # Check if heading
        is_heading = p.style.name.startswith("Heading 1") or p.style.name.startswith("Heading 2")
        words = len(txt.split())
        total_words += words

        if is_heading:
            if current_paragraphs and len(" ".join(current_paragraphs).split()) > 300:
                flush_chunk()
            current_title = txt
            current_paragraphs.append(f"## {txt}")
        else:
            current_paragraphs.append(txt)
            if len(" ".join(current_paragraphs).split()) >= 1200:
                flush_chunk()

    flush_chunk()

    file_summary = {
        "file_id": file_id,
        "file_name": file_name,
        "file_type": "docx",
        "total_pages_or_slides": max(1, total_words // 300),
        "outline_sample": [s.title for s in sections[:8]],
    }
    return file_summary, sections, chunks


def parse_plaintext_or_md(file_path: Path, file_id: str, file_name: str, session_id: str) -> tuple[dict, list[DocumentSection], list[dict]]:
    """
    Parses a plain text or Markdown (.md / .txt) file into structural sections.
    """
    content = file_path.read_text(encoding="utf-8", errors="replace")
    content = _clean_text(content)
    lines = content.split("\n")

    sections: list[DocumentSection] = []
    chunks: list[dict] = []

    current_title = ""
    current_lines: list[str] = []
    chunk_index = 1

    def flush_chunk():
        nonlocal current_title, current_lines, chunk_index
        if not current_lines:
            return
        chunk_text = "\n".join(current_lines)
        if not chunk_text.strip():
            return
        chunk_id = f"chk_{file_id}_part_{chunk_index}"
        title = current_title if current_title else f"{file_name} (Section {chunk_index})"
        snippet = chunk_text[:200].replace("\n", " ").strip() + "..."
        sec = DocumentSection(
            section_id=chunk_id,
            file_id=file_id,
            file_name=file_name,
            title=title,
            snippet=snippet,
            char_count=len(chunk_text),
        )
        sections.append(sec)
        chunks.append({
            "chunk_id": chunk_id,
            "file_id": file_id,
            "file_name": file_name,
            "title": title,
            "text": chunk_text,
        })
        chunk_index += 1
        current_lines = []
        current_title = ""

    for line in lines:
        stripped = line.strip()
        is_heading = stripped.startswith("# ") or stripped.startswith("## ") or stripped.startswith("### ")
        if is_heading:
            if current_lines:
                flush_chunk()
            heading_text = stripped.lstrip("#").strip()
            current_title = heading_text
            current_lines.append(line)
        else:
            current_lines.append(line)
            if len("\n".join(current_lines).split()) >= 1200:
                flush_chunk()

    flush_chunk()

    total_words = len(content.split())
    file_summary = {
        "file_id": file_id,
        "file_name": file_name,
        "file_type": "md" if file_name.endswith(".md") else "txt",
        "total_pages_or_slides": max(1, total_words // 300),
        "outline_sample": [s.title for s in sections[:8]],
    }
    return file_summary, sections, chunks


def process_uploaded_files(
    saved_files: list[tuple[Path, str]], # list of (path, original_filename)
    session_id: Optional[str] = None,
) -> tuple[str, DocumentManifest]:
    """
    Processes multiple uploaded files, stores chunks in logs/materials/{session_id}/chunks,
    and returns (session_id, DocumentManifest).
    """
    if not session_id:
        session_id = uuid4().hex[:12]

    chunks_dir = ensure_materials_dir(session_id)
    all_files_meta: list[dict] = []
    all_sections: list[DocumentSection] = []
    total_chunk_count = 0

    for path, orig_name in saved_files:
        ext = path.suffix.lower()
        file_id = f"doc_{uuid4().hex[:8]}"

        try:
            if ext == ".pdf":
                summary, sections, chunks = parse_pdf(path, file_id, orig_name, session_id)
            elif ext in [".pptx", ".ppt"]:
                summary, sections, chunks = parse_pptx(path, file_id, orig_name, session_id)
            elif ext == ".docx":
                summary, sections, chunks = parse_docx(path, file_id, orig_name, session_id)
            elif ext in [".txt", ".md"]:
                summary, sections, chunks = parse_plaintext_or_md(path, file_id, orig_name, session_id)
            else:
                # Fallback as text
                summary, sections, chunks = parse_plaintext_or_md(path, file_id, orig_name, session_id)

            # Persist chunks to disk
            for chunk in chunks:
                chunk_file = chunks_dir / f"{chunk['chunk_id']}.json"
                chunk_file.write_text(json.dumps(chunk, ensure_ascii=False, indent=2), encoding="utf-8")
                total_chunk_count += 1

            all_files_meta.append(summary)
            all_sections.extend(sections)
            logger.info("Processed %s: %d sections created", orig_name, len(sections))

        except Exception as e:
            logger.error("Failed to parse %s: %s", orig_name, e, exc_info=True)

    detected_topic = None
    if all_sections:
        first_title = all_sections[0].title
        if first_title and not any(k in first_title.lower() for k in ["unit 1", "chapter 1", "section 1", "part 1"]):
            detected_topic = first_title
        else:
            cleaned_names = [Path(f["file_name"]).stem.replace("_", " ").replace("-", " ").title() for f in all_files_meta]
            detected_topic = ", ".join(cleaned_names)
    elif all_files_meta:
        cleaned_names = [Path(f["file_name"]).stem.replace("_", " ").replace("-", " ").title() for f in all_files_meta]
        detected_topic = ", ".join(cleaned_names)

    manifest = DocumentManifest(
        files=all_files_meta,
        sections=all_sections,
        detected_topic=detected_topic,
        total_chunks=total_chunk_count,
    )

    # Persist the manifest itself
    manifest_path = BASE_MATERIALS_DIR / session_id / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    return session_id, manifest


def get_document_chunks_content(chunk_ids: list[str], session_id: Optional[str] = None) -> str:
    """
    Reads the content of specified chunks from disk. If session_id is None, searches
    all active material session directories.
    """
    if not chunk_ids:
        return ""

    texts: list[str] = []
    for chunk_id in chunk_ids:
        found = False
        if session_id:
            cand = BASE_MATERIALS_DIR / session_id / "chunks" / f"{chunk_id}.json"
            if cand.exists():
                try:
                    data = json.loads(cand.read_text(encoding="utf-8"))
                    texts.append(f"### Source: {data.get('file_name')} - {data.get('title')}\n{data.get('text', '')}")
                    found = True
                except Exception as ex:
                    logger.warning("Error reading chunk %s: %s", cand, ex)

        if not found:
            # Search all session dirs under BASE_MATERIALS_DIR
            if BASE_MATERIALS_DIR.exists():
                for s_dir in BASE_MATERIALS_DIR.iterdir():
                    if s_dir.is_dir():
                        cand = s_dir / "chunks" / f"{chunk_id}.json"
                        if cand.exists():
                            try:
                                data = json.loads(cand.read_text(encoding="utf-8"))
                                texts.append(f"### Source: {data.get('file_name')} - {data.get('title')}\n{data.get('text', '')}")
                                found = True
                                break
                            except Exception:
                                pass

    return "\n\n".join(texts)
