from flask import Blueprint, request, jsonify, current_app, make_response
from flask_jwt_extended import jwt_required
from werkzeug.utils import secure_filename
from ..models import db, ImportDocument, ImportItem, ImportImage, ImportLink, Topic, Collection, collection_topic_tree, Link, TopicLink
from ..utils.image_handler import ImageHandler
from ..utils.image_registry import is_image_registry_document
from ..utils.link_reference_codes import generate_unique_link_reference_code
from ..extensions import limiter
from ..utils.settings import get_setting
from .topics import _sanitize_content

def _import_rate_limit():
    return get_setting('import_rate_limit', '20 per hour')
import re
import html
from docx import Document
import io
import subprocess
import tempfile
import os
import shutil
import uuid
import zipfile
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET

import_bp = Blueprint('import_handler', __name__, url_prefix='/api/import')
SOURCES = ('word', 'markdown')
PANDOC_TIMEOUT_SECONDS = int(os.environ.get('PANDOC_TIMEOUT_SECONDS', '900'))
DOCX_MAX_ENTRIES = 10000
DOCX_MAX_ENTRY_BYTES = 50 * 1024 * 1024
DOCX_MAX_EXPANDED_BYTES = 200 * 1024 * 1024


class DocxValidationError(ValueError):
    pass


def _validate_docx_archive(file_content):
    try:
        with zipfile.ZipFile(io.BytesIO(file_content)) as archive:
            entries = archive.infolist()
            if len(entries) > DOCX_MAX_ENTRIES:
                raise DocxValidationError('DOCX archive contains too many entries')
            total = 0
            names = set()
            for entry in entries:
                name = entry.filename.replace('\\', '/')
                if name.startswith('/') or '..' in name.split('/') or name in names:
                    raise DocxValidationError('DOCX archive contains an unsafe or duplicate entry')
                names.add(name)
                total += entry.file_size
                if entry.file_size > DOCX_MAX_ENTRY_BYTES or total > DOCX_MAX_EXPANDED_BYTES:
                    raise DocxValidationError('DOCX archive exceeds the expanded size limit')
                if entry.flag_bits & 1:
                    raise DocxValidationError('Encrypted DOCX entries are not supported')
    except zipfile.BadZipFile as exc:
        raise DocxValidationError('Invalid DOCX archive') from exc

def detect_heading_level_from_style(style_name: str):
    """Extract heading level (1-6) from a Word style name.

    Supports variants like:
      - Heading 1
      - SC Heading 2 / Heading 2, SC Heading 2
      - Heading 3 (SC)
      - Heading Level 4
      - HEADING LEVEL 5 (case-insensitive)
    Returns int or None if not matched.
    """
    if not style_name:
        return None
    sn = style_name.lower()
    patterns = [
        r'(?:^|[\s,;:()\-])heading\s+level\s*(\d)\b',   # heading level 2
        r'(?:^|[\s,;:()\-])sc\s+heading\s*(\d)\b',      # sc heading 2
        r'(?:^|[\s,;:()\-])heading\s*(\d)\b',            # heading 2
    ]
    for pat in patterns:
        m = re.search(pat, sn)
        if m:
            try:
                lvl = int(m.group(1))
                if 1 <= lvl <= 6:
                    return lvl
            except ValueError:
                return None
    return None


def _style_level_from_list_name(style_name: str):
    """Infer a zero-based nesting level from common Word list style names."""
    if not style_name:
        return 0

    match = re.search(r'(?:^|\s)(\d+)\s*$', style_name.strip())
    if not match:
        return 0

    try:
        return max(0, int(match.group(1)) - 1)
    except ValueError:
        return 0


def _base_docx_list_style_key(style_value: str):
    cleaned = re.sub(r'\d+$', '', (style_value or '').strip())
    return cleaned or (style_value or '').strip()


def _docx_list_kind_from_num_fmt(num_fmt: str):
    if not num_fmt:
        return None

    lowered = num_fmt.lower()
    if lowered == 'bullet':
        return 'bullet'
    if lowered in {'decimal', 'lowerletter', 'upperletter', 'lowerroman', 'upperroman'}:
        return 'numbered'
    return None


def _build_docx_numbering_maps(doc):
    """Build lookup tables for DOCX numbering metadata."""
    numbering_part = getattr(getattr(doc, 'part', None), 'numbering_part', None)
    if numbering_part is None:
        return {}, {}

    root = numbering_part.element
    abstract_levels = {}
    style_kinds = {}

    for abstract in root.xpath('./*[local-name()="abstractNum"]'):
        abstract_id = abstract.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}abstractNumId')
        if not abstract_id:
            continue

        level_map = {}
        for level in abstract.xpath('./*[local-name()="lvl"]'):
            ilvl_raw = level.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}ilvl')
            try:
                ilvl = int(ilvl_raw or 0)
            except ValueError:
                ilvl = 0

            num_fmt = level.xpath('string(./*[local-name()="numFmt"]/@*[local-name()="val"])')
            kind = _docx_list_kind_from_num_fmt(num_fmt)
            if kind:
                level_map[ilvl] = kind

            style_id = level.xpath('string(./*[local-name()="pStyle"]/@*[local-name()="val"])')
            if style_id and kind:
                style_kinds[style_id] = kind

        if level_map:
            abstract_levels[abstract_id] = level_map

    num_kinds = {}
    for num in root.xpath('./*[local-name()="num"]'):
        num_id = num.get('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numId')
        abstract_id = num.xpath('string(./*[local-name()="abstractNumId"]/@*[local-name()="val"])')
        if num_id and abstract_id in abstract_levels:
            num_kinds[num_id] = abstract_levels[abstract_id]

    return num_kinds, style_kinds


def _detect_docx_list_info(paragraph, num_kinds, style_kinds):
    """Return list metadata for a paragraph when Word encodes it as a list."""
    style = getattr(paragraph, 'style', None)
    style_name = getattr(style, 'name', '') or ''
    style_id = getattr(style, 'style_id', '') or ''

    ilvl = paragraph._p.xpath('string(./w:pPr/w:numPr/w:ilvl/@w:val)')
    num_id = paragraph._p.xpath('string(./w:pPr/w:numPr/w:numId/@w:val)')

    if num_id:
        try:
            level = max(0, int(ilvl or 0))
        except ValueError:
            level = 0
        kind = num_kinds.get(num_id, {}).get(level) or num_kinds.get(num_id, {}).get(0)
        if kind:
            return {'kind': kind, 'level': level, 'key': f'num:{num_id}'}

    lowered_style_name = style_name.lower()
    style_kind = style_kinds.get(style_id)
    if style_kind:
        base_style_key = _base_docx_list_style_key(style_id or style_name)
        return {
            'kind': style_kind,
            'level': _style_level_from_list_name(style_name or style_id),
            'key': f'style:{base_style_key}',
        }

    if 'list bullet' in lowered_style_name or 'bullet list' in lowered_style_name:
        base_style_key = _base_docx_list_style_key(style_id or style_name)
        return {
            'kind': 'bullet',
            'level': _style_level_from_list_name(style_name),
            'key': f'style:{base_style_key}',
        }

    if 'list number' in lowered_style_name or 'numbered list' in lowered_style_name or 'number list' in lowered_style_name:
        base_style_key = _base_docx_list_style_key(style_id or style_name)
        return {
            'kind': 'numbered',
            'level': _style_level_from_list_name(style_name),
            'key': f'style:{base_style_key}',
        }

    return None


def _convert_docx_to_markdown_fallback(file_content):
    """Best-effort DOCX to markdown conversion when pandoc is unavailable."""
    _validate_docx_archive(file_content)
    doc = Document(io.BytesIO(file_content))
    num_kinds, style_kinds = _build_docx_numbering_maps(doc)
    blocks = []
    current_list_lines = []
    numbering_state = {}
    active_list_key = None

    def flush_list_block():
        nonlocal current_list_lines, active_list_key
        if current_list_lines:
            blocks.append('\n'.join(current_list_lines))
            current_list_lines = []
        active_list_key = None

    for paragraph in doc.paragraphs:
        text = (paragraph.text or '').strip()
        style = getattr(paragraph, 'style', None)
        style_name_raw = getattr(style, 'name', '') or ''

        heading_level = detect_heading_level_from_style(style_name_raw)
        if heading_level is not None and text:
            flush_list_block()
            hashes = '#' * min(heading_level, 6)
            blocks.append(f'{hashes} {text}')
            continue

        list_info = _detect_docx_list_info(paragraph, num_kinds, style_kinds)
        if list_info and text:
            level = max(0, list_info['level'])
            indent = '    ' * level

            if list_info['kind'] == 'numbered':
                if active_list_key != list_info['key']:
                    numbering_state[list_info['key']] = {}
                counters = numbering_state.setdefault(list_info['key'], {})
                counters[level] = counters.get(level, 0) + 1
                for depth in list(counters.keys()):
                    if depth > level:
                        counters.pop(depth, None)
                marker = f"{counters[level]}."
            else:
                marker = '-'

            current_list_lines.append(f'{indent}{marker} {text}')
            active_list_key = list_info['key']
            continue

        flush_list_block()
        if text:
            blocks.append(text)

    flush_list_block()

    for table in doc.tables:
        table_rows = []
        for row in table.rows:
            table_rows.append([cell.text.strip().replace('\n', ' ') for cell in row.cells])
        if not table_rows:
            continue

        header = table_rows[0]
        aligns = ['---'] * len(header)
        table_lines = ['| ' + ' | '.join(header) + ' |', '| ' + ' | '.join(aligns) + ' |']
        for row in table_rows[1:]:
            table_lines.append('| ' + ' | '.join(row) + ' |')
        blocks.append('\n'.join(table_lines))

    return '\n\n'.join(blocks).strip()


def _docx_image_wrap_styles(file_content):
    """Return float and contour styles for anchored Word images with text wrapping."""
    word_ns = 'http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing'
    drawing_ns = 'http://schemas.openxmlformats.org/drawingml/2006/main'
    office_rel_ns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    package_rel_ns = 'http://schemas.openxmlformats.org/package/2006/relationships'

    try:
        with zipfile.ZipFile(io.BytesIO(file_content)) as docx_zip:
            document_root = ET.fromstring(docx_zip.read('word/document.xml'))
            relationships_root = ET.fromstring(docx_zip.read('word/_rels/document.xml.rels'))
    except (KeyError, ET.ParseError, zipfile.BadZipFile):
        return {}

    targets = {
        relation.get('Id'): os.path.basename(unquote(relation.get('Target', '').replace('\\', '/')))
        for relation in relationships_root.findall(f'{{{package_rel_ns}}}Relationship')
    }
    wrapped_images = {}
    for anchor in document_root.iter(f'{{{word_ns}}}anchor'):
        wrap = next((
            anchor.find(f'{{{word_ns}}}{wrap_name}')
            for wrap_name in ('wrapSquare', 'wrapTight')
            if anchor.find(f'{{{word_ns}}}{wrap_name}') is not None
        ), None)
        if wrap is None:
            continue

        image = anchor.find(f'.//{{{drawing_ns}}}blip')
        if image is None:
            continue
        image_name = targets.get(image.get(f'{{{office_rel_ns}}}embed'))
        if not image_name:
            continue

        alignment = anchor.find(f'{{{word_ns}}}positionH/{{{word_ns}}}align')
        float_side = 'right' if alignment is not None and alignment.text == 'right' else 'left'
        style = [f'float: {float_side}']

        if wrap.tag == f'{{{word_ns}}}wrapTight':
            polygon = wrap.find(f'{{{word_ns}}}wrapPolygon')
            points = []
            if polygon is not None:
                for point in polygon:
                    try:
                        x = max(0, min(21600, int(point.get('x'))))
                        y = max(0, min(21600, int(point.get('y'))))
                    except (TypeError, ValueError):
                        points = []
                        break
                    points.append(f'{x / 216:g}% {y / 216:g}%')
            if len(points) >= 3:
                style.append(f'shape-outside: polygon({", ".join(points)})')

        wrapped_images[image_name] = '; '.join(style)

    return wrapped_images


def _preserve_docx_image_wrapping(file_content, markdown_content):
    """Translate Word image wrapping metadata into HTML retained by topic content."""
    wrapped_images = _docx_image_wrap_styles(file_content)
    if not wrapped_images:
        return markdown_content

    def replace_image(match):
        alt_text, raw_image_ref = match.groups()
        image_ref = raw_image_ref.strip().split(maxsplit=1)[0].strip('<>')
        image_path = urlparse(image_ref).path
        if os.path.basename(unquote(image_path)) not in wrapped_images:
            return match.group(0)
        return (
            f'<img src="{html.escape(image_ref, quote=True)}" '
            f'alt="{html.escape(alt_text, quote=True)}" '
            f'style="{wrapped_images[os.path.basename(unquote(image_path))]}">'
        )

    return re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', replace_image, markdown_content)


def _convert_word_to_markdown(file_content, import_doc_id):
    """Convert Word document to Markdown using pandoc with proper image handling"""
    _validate_docx_archive(file_content)
    try:
        # Create unique temporary directory for this import
        temp_base_dir = tempfile.mkdtemp(prefix=f'import_{import_doc_id}_')
        temp_media_dir = os.path.join(temp_base_dir, 'media')
        
        # Create temporary files for input and output
        with tempfile.NamedTemporaryFile(suffix='.docx', delete=False, dir=temp_base_dir) as temp_input:
            temp_input.write(file_content)
            temp_input_path = temp_input.name
        
        with tempfile.NamedTemporaryFile(suffix='.md', delete=False, dir=temp_base_dir) as temp_output:
            temp_output_path = temp_output.name
        
        try:
            # Use pandoc to convert Word to Markdown with better list handling
            cmd = [
                'pandoc',
                '--from', 'docx',
                '--to', 'gfm',
                '--wrap', 'none',  # Don't wrap lines
                '--extract-media', temp_media_dir,  # Extract images to our temp media dir
                '--markdown-headings=atx',  # Use ATX-style headings (#)
                '--list-tables',  # Use pipe tables for better compatibility
                '--strip-comments',  # Remove HTML comments
                temp_input_path,
                '-o', temp_output_path
            ]
            
            current_app.logger.debug(f"PANDOC: Running command: {' '.join(cmd)}")
            current_app.logger.info(f"🔄 PANDOC: Converting Word document to Markdown (import {import_doc_id})")
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=PANDOC_TIMEOUT_SECONDS)
            
            if result.returncode != 0:
                current_app.logger.debug(f"PANDOC ERROR: {result.stderr}")
                current_app.logger.error(f"❌ PANDOC ERROR: {result.stderr}")
                raise Exception(f"Pandoc conversion failed: {result.stderr}")
            
            # Check if pandoc extracted any images
            if os.path.exists(temp_media_dir):
                extracted_files = os.listdir(temp_media_dir)
                current_app.logger.debug(f"PANDOC SUCCESS: Extracted {len(extracted_files)} files to {temp_media_dir}")
                current_app.logger.info(f"🖼️  PANDOC EXTRACTED: {len(extracted_files)} files - {extracted_files}")
                if extracted_files:
                    for fname in extracted_files[:5]:
                        fpath = os.path.join(temp_media_dir, fname)
                        fsize = os.path.getsize(fpath) if os.path.isfile(fpath) else 'DIR'
                        current_app.logger.debug(f"     - {fname} ({fsize} bytes)")
            else:
                current_app.logger.debug(f"PANDOC: No media directory created - document likely has no images")
                current_app.logger.info(f"ℹ️  PANDOC: No images extracted (temp_media_dir not created)")
            
            # Read the converted Markdown
            with open(temp_output_path, 'r', encoding='utf-8') as f:
                markdown_content = f.read()

            markdown_content = _preserve_docx_image_wrapping(file_content, markdown_content)
            
            current_app.logger.debug(f"PANDOC SUCCESS: Converted {len(file_content)} bytes to {len(markdown_content)} chars of Markdown")
            current_app.logger.info(f"✅ PANDOC SUCCESS: Converted {len(file_content)} bytes to {len(markdown_content)} chars of Markdown")
            
            # If pandoc misses embedded media, pull files directly from DOCX package.
            fallback_media_count = _extract_docx_media_fallback(file_content, temp_media_dir)
            if fallback_media_count:
                current_app.logger.info(
                    f"🧩 DOCX fallback extracted {fallback_media_count} embedded media file(s) "
                    f"for import {import_doc_id}"
                )

            # Initialize image handler
            image_handler = ImageHandler(import_doc_id)
            
            # Extract and store images permanently
            current_app.logger.info(f"🎯 Starting image extraction for import {import_doc_id}")
            updated_markdown, stored_images = image_handler.extract_and_store_images(
                temp_media_dir, markdown_content
            )
            
            current_app.logger.info(f"📦 Image extraction complete: {len(stored_images)} images stored")
            
            # Store image metadata in database
            for image_info in stored_images:
                import_image = ImportImage(
                    document_id=import_doc_id,
                    filename=image_info['filename'],
                    original_name=image_info['original_name'],
                    public_url=image_info['public_url'],
                    backend_path=image_info['backend_path'],
                    frontend_path=image_info['frontend_path'],
                    width=image_info['width'],
                    height=image_info['height'],
                    format=image_info['format'],
                    file_size=image_info['file_size'],
                    mime_type=image_info['mime_type']
                )
                db.session.add(import_image)
            
            current_app.logger.debug(f"IMAGE PROCESSING: Stored {len(stored_images)} images")
            current_app.logger.info(f"✅ IMAGE PROCESSING: Stored {len(stored_images)} images in database")
            
            if stored_images:
                for img in stored_images:
                    current_app.logger.debug(f"   ✅ {img['filename']} -> {img['public_url']}")
                    current_app.logger.debug(f"      Backend: {img['backend_path']}")
                    current_app.logger.debug(f"      Frontend: {img['frontend_path']}")
                    current_app.logger.info(f"   ✅ Stored image: {img['filename']} (URL: {img['public_url']})")
            else:
                current_app.logger.debug(f"   ⚠️  No images were successfully stored!")
                current_app.logger.warning(f"⚠️  IMAGE PROCESSING: No images were successfully stored")
            
            # Post-process the markdown to fix issues
            updated_markdown = _post_process_markdown(updated_markdown)
            
            # Additional cleaning for HTML comments and formatting issues
            updated_markdown = _clean_markdown_content(updated_markdown)
            
            # Fix progressive list indentation issues from Word conversion
            updated_markdown = _fix_list_indentation(updated_markdown)
            current_app.logger.debug(f"LIST INDENTATION: Fixed progressive indentation issues")
            
            # NOTE: Blank line removal now happens per-topic during content cleaning
            # to preserve document structure for heading detection
            
            # Validate image references
            validation_issues = image_handler.validate_markdown_images(updated_markdown)
            if validation_issues:
                for issue in validation_issues:
                    current_app.logger.debug(f"IMAGE VALIDATION: {issue['message']}")
            
            # Clean up temporary directory
            image_handler.cleanup_temp_images(temp_base_dir)
            
            return updated_markdown
            
        finally:
            # Clean up temporary files
            try:
                os.unlink(temp_input_path)
                os.unlink(temp_output_path)
            except OSError:
                pass  # Files might already be deleted
                
    except subprocess.TimeoutExpired:
        current_app.logger.debug("PANDOC ERROR: Conversion timed out")
        raise Exception("Word to Markdown conversion timed out")
    except FileNotFoundError:
        current_app.logger.debug("PANDOC ERROR: Pandoc not found")
        raise Exception("Pandoc is not installed. Please contact your system administrator to install pandoc for Word document conversion.")
    except subprocess.CalledProcessError as e:
        current_app.logger.debug(f"PANDOC ERROR: Process failed with code {e.returncode}: {e.stderr}")
        raise Exception(f"Pandoc conversion failed: {e.stderr}")
    except Exception as e:
        current_app.logger.debug(f"PANDOC ERROR: {str(e)}")
        # Check if it's a pandoc not found error
        if "pandoc" in str(e).lower() and ("not found" in str(e).lower() or "command not found" in str(e).lower()):
            raise Exception("Pandoc is not installed. Please contact your system administrator to install pandoc for Word document conversion.")
        raise Exception(f"Failed to convert Word to Markdown: {str(e)}")


def _extract_docx_media_fallback(file_content, temp_media_dir):
    """Extract /word/media/* files directly from DOCX as a fallback for missed pandoc media."""
    extracted_count = 0
    try:
        os.makedirs(temp_media_dir, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(file_content)) as docx_zip:
            media_entries = [
                name for name in docx_zip.namelist()
                if name.lower().startswith('word/media/') and not name.endswith('/')
            ]

            for entry in media_entries:
                filename = os.path.basename(entry)
                if not filename:
                    continue

                target_path = os.path.join(temp_media_dir, filename)
                # Keep pandoc-extracted files when present.
                if os.path.exists(target_path):
                    continue

                with docx_zip.open(entry) as src, open(target_path, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
                extracted_count += 1

    except zipfile.BadZipFile:
        current_app.logger.warning("DOCX fallback media extraction skipped: invalid zip payload")
    except Exception as e:
        current_app.logger.warning(f"DOCX fallback media extraction failed: {e}")

    return extracted_count


def _convert_word_to_markdown_no_images(file_content):
    """Convert Word document to Markdown using pandoc without image processing"""
    _validate_docx_archive(file_content)
    try:
        # Create unique temporary directory for this conversion
        temp_base_dir = tempfile.mkdtemp(prefix='temp_conversion_')
        
        # Create temporary files for input and output
        with tempfile.NamedTemporaryFile(suffix='.docx', delete=False, dir=temp_base_dir) as temp_input:
            temp_input.write(file_content)
            temp_input_path = temp_input.name
        
        with tempfile.NamedTemporaryFile(suffix='.md', delete=False, dir=temp_base_dir) as temp_output:
            temp_output_path = temp_output.name
        
        try:
            # Use pandoc to convert Word to Markdown without image extraction
            cmd = [
                'pandoc',
                '--from', 'docx',
                '--to', 'gfm',
                '--wrap', 'none',
                '--markdown-headings=atx',
                '--list-tables',
                '--strip-comments',
                temp_input_path,
                '-o', temp_output_path
            ]
            
            current_app.logger.debug(f"PANDOC (NO IMAGES): Running command: {' '.join(cmd)}")
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=PANDOC_TIMEOUT_SECONDS)
            
            if result.returncode != 0:
                current_app.logger.debug(f"PANDOC ERROR: {result.stderr}")
                raise Exception(f"Pandoc conversion failed: {result.stderr}")
            
            # Read the converted Markdown
            with open(temp_output_path, 'r', encoding='utf-8') as f:
                markdown_content = f.read()
            
            current_app.logger.debug(f"PANDOC SUCCESS (NO IMAGES): Converted {len(file_content)} bytes to {len(markdown_content)} chars")
            
            return markdown_content
            
        finally:
            # Clean up temporary files
            try:
                os.unlink(temp_input_path)
                os.unlink(temp_output_path)
                shutil.rmtree(temp_base_dir)
            except Exception as cleanup_error:
                current_app.logger.debug(f"Cleanup warning: {cleanup_error}")
                
    except subprocess.TimeoutExpired:
        current_app.logger.debug("PANDOC ERROR: Conversion timed out")
        raise Exception("Word document conversion timed out")
    except FileNotFoundError:
        current_app.logger.debug("PANDOC ERROR: Pandoc not found")
        raise Exception("Pandoc is not installed. Please contact your system administrator to install pandoc for Word document conversion.")
    except subprocess.CalledProcessError as e:
        current_app.logger.debug(f"PANDOC ERROR: Process failed with code {e.returncode}: {e.stderr}")
        raise Exception(f"Pandoc conversion failed: {e.stderr}")
    except Exception as e:
        current_app.logger.debug(f"PANDOC ERROR: {str(e)}")
        # Check if it's a pandoc not found error
        if "pandoc" in str(e).lower() and ("not found" in str(e).lower() or "command not found" in str(e).lower()):
            raise Exception("Pandoc is not installed. Please contact your system administrator to install pandoc for Word document conversion.")
        raise Exception(f"Failed to convert Word to Markdown: {str(e)}")


def _post_process_markdown(markdown_content):
    """Post-process markdown to fix nested lists and handle margin notes while preserving blank lines"""
    lines = markdown_content.split('\n')
    processed_lines = []
    
    i = 0
    while i < len(lines):
        line = lines[i]
        
        # Handle HTML comment blocks that contain nested lists
        if line.strip() == '```{=html}' and i + 1 < len(lines):
            # Look for the closing block
            j = i + 1
            html_content = []
            while j < len(lines) and lines[j].strip() != '```':
                html_content.append(lines[j])
                j += 1
            
            if j < len(lines):  # Found closing ```
                # Process the HTML content to extract nested lists
                html_text = '\n'.join(html_content)
                converted_list = _convert_html_list_to_markdown(html_text)
                if converted_list:
                    # Replace the entire HTML fenced block with converted markdown
                    processed_lines.extend(converted_list.split('\n'))
                else:
                    # Could not convert; keep original fenced block
                    processed_lines.append(lines[i])
                    processed_lines.extend(html_content)
                    processed_lines.append('```')
                # Skip past the closing fence
                i = j + 1
                continue
            else:
                # No closing fence found; keep the line as-is
                processed_lines.append(line)
                i += 1
                continue
        
        # Default: keep line
        processed_lines.append(line)
        i += 1

    # Join back the processed lines; further cleaning handled by other steps
    return '\n'.join(processed_lines)


def _convert_html_list_to_markdown(html_content):
    """Convert HTML list content to proper markdown lists"""
    # Remove HTML comments
    html_content = re.sub(r'<!--.*?-->', '', html_content, flags=re.DOTALL)
    
    # Convert <ul> and <li> tags to markdown
    # This is a simple conversion - for complex nested lists you might need a proper HTML parser
    html_content = re.sub(r'<ul[^>]*>', '', html_content)
    html_content = re.sub(r'</ul>', '', html_content)
    html_content = re.sub(r'<ol[^>]*>', '', html_content)
    html_content = re.sub(r'</ol>', '', html_content)
    
    lines = html_content.split('\n')
    markdown_lines = []
    
    for line in lines:
        line = line.strip()
        if not line:
            continue
            
        # Convert <li> tags to markdown list items
        if line.startswith('<li>') and line.endswith('</li>'):
            content = line[4:-5].strip()  # Remove <li> and </li>
            # Determine nesting level based on leading whitespace in original
            # For now, just use simple bullet points
            markdown_lines.append(f"- {content}")
        elif '<li>' in line:
            # Handle multi-line or partial li tags
            content = re.sub(r'</?li[^>]*>', '', line).strip()
            if content:
                markdown_lines.append(f"- {content}")
    
    return '\n'.join(markdown_lines) if markdown_lines else None


def _clean_markdown_content(content):
    """Additional cleaning for problematic patterns in converted markdown"""
    # Remove HTML comments that appear as standalone lines or inline
    content = re.sub(r'<!--\s*-->\s*\n?', '', content)
    content = re.sub(r'<!---->\s*\n?', '', content)
    
    # Fix patterns where list items are separated by HTML comments
    # Pattern: list item, HTML comment, list item -> continuous list
    lines = content.split('\n')
    cleaned_lines = []
    
    for i, line in enumerate(lines):
        # Skip HTML comment lines entirely
        if re.match(r'^\s*<!--.*?-->\s*$', line):
            continue
        
        # Skip empty paragraphs (lines with only whitespace)
        if line.strip() == '':
            # Keep one blank line but skip excessive ones
            if cleaned_lines and cleaned_lines[-1].strip() != '':
                cleaned_lines.append('')
            continue
        
        # Skip lines that are just paragraph tags or whitespace
        if re.match(r'^\s*</?p>\s*$', line):
            continue
            
        # Clean up lines that contain only HTML paragraph tags with whitespace
        line = re.sub(r'^\s*<p>\s*</p>\s*$', '', line)
        if line.strip() == '':
            continue
        
        # Remove empty markdown paragraph indicators
        if re.match(r'^\s*&nbsp;\s*$', line):
            continue
            
        # Remove lines with only whitespace characters and HTML entities
        if re.match(r'^\s*(&nbsp;|\s|&\w+;)*\s*$', line):
            continue
        
        # Keep the line
        cleaned_lines.append(line)
    
    # Join back and clean up excessive whitespace
    cleaned_content = '\n'.join(cleaned_lines)
    
    # Remove excessive blank lines (more than 2 consecutive)
    cleaned_content = re.sub(r'\n\s*\n\s*\n+', '\n\n', cleaned_content)
    
    # Remove blank lines at the beginning and end
    cleaned_content = cleaned_content.strip()
    
    # Remove empty list items that might have been created
    cleaned_content = re.sub(r'^[\s]*[-*+]\s*$', '', cleaned_content, flags=re.MULTILINE)
    
    # Clean up any remaining empty paragraph patterns
    cleaned_content = re.sub(r'\n\s*<p>\s*</p>\s*\n', '\n', cleaned_content)
    cleaned_content = re.sub(r'<p>\s*</p>', '', cleaned_content)
    
    return cleaned_content


def _strip_fragment_links(content):
    """Replace [text](#anchor) bookmark links with plain text."""
    if not content:
        return content
    return re.sub(r'\[([^\]]+)\]\(#[^)]*\)', r'\1', content)


def _extract_and_store_links(document_id, content, position=0):
    """Extract links from content and store in database
    
    Args:
        document_id: The ImportDocument ID
        content: The text content to extract links from
        position: Starting position in document for link ordering
        
    Returns:
        int: Number of links extracted
    """
    if not content:
        return 0
    
    links_extracted = 0
    
    # Pattern to match markdown links: [text](url) or [text](url "title")
    markdown_link_pattern = r'\[([^\]]+)\]\(([^)]+?)(?:\s+"([^"]*)")?\)'
    
    # Pattern to match plain URLs (http/https)
    url_pattern = r'https?://[^\s<>"{}|\\^`\[\]]+[^\s<>"{}|\\^`\[\].,;:!?)]'
    
    # Extract markdown-style links
    for match in re.finditer(markdown_link_pattern, content):
        title = match.group(1).strip()
        url = match.group(2).strip()
        description = match.group(3).strip() if match.group(3) else None

        # Skip fragment-only URLs (Word document bookmarks — meaningless outside the source doc)
        if url.startswith('#'):
            continue
        
        # Truncate title to 200 characters (database column limit)
        if len(title) > 200:
            title = title[:197] + '...'
        
        # Get surrounding context (50 chars before and after)
        start = max(0, match.start() - 50)
        end = min(len(content), match.end() + 50)
        context = content[start:end].replace('\n', ' ').strip()
        
        # Determine link type and if it's internal
        link_type, is_internal = _classify_link(url)
        
        # Store the link
        import_link = ImportLink(
            document_id=document_id,
            title=title,
            url=url,
            description=description,
            link_type=link_type,
            is_internal=is_internal,
            context=context,
            position_in_document=position + match.start()
        )
        
        db.session.add(import_link)
        links_extracted += 1
        current_app.logger.debug(f"LINK EXTRACTED: [{title}]({url}) - type: {link_type}, internal: {is_internal}")
    
    # Extract plain URLs (not already captured as markdown links)
    existing_urls = set()
    for match in re.finditer(markdown_link_pattern, content):
        existing_urls.add(match.group(2).strip())
    
    for match in re.finditer(url_pattern, content):
        url = match.group(0)
        if url in existing_urls:
            continue  # Skip URLs already captured as markdown links
        
        # Create title from URL
        parsed = urlparse(url)
        title = parsed.netloc or url
        
        # Truncate title to 200 characters (database column limit)
        if len(title) > 200:
            title = title[:197] + '...'
        
        # Get surrounding context
        start = max(0, match.start() - 50)
        end = min(len(content), match.end() + 50)
        context = content[start:end].replace('\n', ' ').strip()
        
        # Determine link type and if it's internal
        link_type, is_internal = _classify_link(url)
        
        # Store the link
        import_link = ImportLink(
            document_id=document_id,
            title=title,
            url=url,
            description=None,
            link_type=link_type,
            is_internal=is_internal,
            context=context,
            position_in_document=position + match.start()
        )
        
        db.session.add(import_link)
        links_extracted += 1
        current_app.logger.debug(f"URL EXTRACTED: {url} - type: {link_type}, internal: {is_internal}")
    
    return links_extracted


def _classify_link(url):
    """Classify a link by type and determine if it's internal
    
    Returns:
        tuple: (link_type, is_internal)
    """
    if not url:
        return 'other', False
    
    url_lower = url.lower()
    parsed = urlparse(url)
    
    # Determine if internal (same domain or relative URL)
    is_internal = False
    if not parsed.netloc:  # Relative URL
        is_internal = True
    elif parsed.netloc:
        # You could add logic here to check if it's your internal domain
        # For now, assume external unless it's a relative path
        is_internal = False
    
    # Classify link type based on URL patterns and file extensions
    if any(word in url_lower for word in ['form', 'submit', 'application']):
        return 'form', is_internal
    elif any(ext in url_lower for ext in ['.pdf', '.doc', '.docx', '.txt', '.rtf']):
        return 'document', is_internal
    elif any(word in url_lower for word in ['policy', 'policies']):
        return 'policy', is_internal
    elif any(word in url_lower for word in ['procedure', 'process', 'sop']):
        return 'procedure', is_internal
    elif any(word in url_lower for word in ['regulation', 'rule', 'law', 'legal']):
        return 'regulation', is_internal
    elif parsed.netloc:  # Has domain, likely external website
        return 'website', is_internal
    else:
        return 'other', is_internal


def _fix_list_indentation(content):
    """Fix progressive list indentation issues from Word document conversion"""
    if not content or not content.strip():
        return content
    
    lines = content.split('\n')
    fixed_lines = []
    
    # Track the current indentation context
    current_list_type = None  # 'bullet' or 'numbered'
    indentation_stack = []  # Track indentation levels
    
    for line in lines:
        original_line = line
        stripped = line.strip()
        
        # Check if this is a list item (bullet or numbered)
        bullet_match = re.match(r'^(\s*)[-*+]\s+(.*)$', line)
        numbered_match = re.match(r'^(\s*)(\d+\.)\s+(.*)$', line)
        
        if bullet_match:
            leading_spaces = bullet_match.group(1)
            content_text = bullet_match.group(2)
            space_count = len(leading_spaces)
            
            # Determine indentation level (0, 1, 2, or 3 max)
            if space_count == 0:
                level = 0
            elif space_count <= 3:
                level = 1
            elif space_count <= 7:
                level = 2
            else:
                level = 3  # Cap at 3 levels
            
            # Apply consistent indentation
            indent = "  " * level  # 2 spaces per level
            fixed_line = f"{indent}- {content_text}"
            fixed_lines.append(fixed_line)
            
        elif numbered_match:
            leading_spaces = numbered_match.group(1)
            number_part = numbered_match.group(2)
            content_text = numbered_match.group(3)
            space_count = len(leading_spaces)
            
            # Determine indentation level (0, 1, 2, or 3 max)
            if space_count == 0:
                level = 0
            elif space_count <= 3:
                level = 1
            elif space_count <= 7:
                level = 2
            else:
                level = 3  # Cap at 3 levels
            
            # Apply consistent indentation
            indent = "  " * level  # 2 spaces per level
            fixed_line = f"{indent}{number_part} {content_text}"
            fixed_lines.append(fixed_line)
            
        else:
            # Not a list item, keep as is
            fixed_lines.append(original_line)
    
    return '\n'.join(fixed_lines)


def _remove_all_blank_lines(content):
    """Remove all blank lines from content - specifically for Word document imports"""
    if not content or not content.strip():
        return ''
    
    lines = content.split('\n')
    cleaned_lines = []
    
    for line in lines:
        # Skip any line that is empty or contains only whitespace
        if line.strip() == '':
            continue
        
        # Skip lines that are just HTML paragraph tags (including with whitespace inside)
        if re.match(r'^\s*<\s*/?p\s*/?>\s*$', line):
            continue
        
        # Skip empty HTML paragraph pairs specifically
        if re.match(r'^\s*<p></p>\s*$', line):
            continue
        
        # Skip lines with only non-breaking spaces or similar HTML entities
        if re.match(r'^\s*(&nbsp;|\s|&\w+;)*\s*$', line):
            continue
            
        # Skip empty list items
        if re.match(r'^\s*[-*+]\s*$', line):
            continue
            
        # Skip empty numbered list items
        if re.match(r'^\s*\d+\.\s*$', line):
            continue
        
        # Skip Word document artifacts
        if re.match(r'^\s*\[\s*\]\s*$', line):  # Empty checkboxes
            continue
            
        if re.match(r'^\s*\\\s*$', line):  # Stray backslashes
            continue
            
        # Skip lines with only formatting marks or tabs
        if re.match(r'^\s*[\t\r\f\v]+\s*$', line):
            continue
            
        # Skip Word table artifacts like empty table cells
        if re.match(r'^\s*\|\s*\|\s*$', line):
            continue
        
        # Skip HTML comments
        if re.match(r'^\s*<!--.*?-->\s*$', line):
            continue
        
        # Skip empty HTML tags more broadly
        if re.match(r'^\s*<\s*/?[^>]*>\s*$', line.strip()):
            continue
        
        # Keep all non-empty lines
        cleaned_lines.append(line)
    
    # Join lines without any blank lines between them
    cleaned_content = '\n'.join(cleaned_lines)
    
    # Remove leading/trailing whitespace
    cleaned_content = cleaned_content.strip()
    
    return cleaned_content


def _clean_topic_content(content):
    """Clean up topic content by removing empty paragraphs and excessive whitespace"""
    if not content or not content.strip():
        return ''
    
    lines = content.split('\n')
    cleaned_lines = []
    
    for line in lines:
        # Skip completely empty lines, but preserve intentional spacing
        if line.strip() == '':
            # Only add blank line if the previous line wasn't blank
            if cleaned_lines and cleaned_lines[-1].strip() != '':
                cleaned_lines.append('')
            continue
        
        # Remove lines that are just HTML paragraph tags
        if re.match(r'^\s*</?p>\s*$', line):
            continue
        
        # Remove lines with only non-breaking spaces or similar
        if re.match(r'^\s*(&nbsp;|\s|&\w+;)*\s*$', line):
            continue
            
        # Remove empty list items
        if re.match(r'^\s*[-*+]\s*$', line):
            continue
            
        # Remove empty numbered list items
        if re.match(r'^\s*\d+\.\s*$', line):
            continue
        
        # Remove Word document artifacts
        if re.match(r'^\s*\[\s*\]\s*$', line):  # Empty checkboxes
            continue
            
        if re.match(r'^\s*\\\s*$', line):  # Stray backslashes
            continue
            
        # Remove lines with only formatting marks or tabs
        if re.match(r'^\s*[\t\r\f\v]+\s*$', line):
            continue
            
        # Remove Word table artifacts like empty table cells
        if re.match(r'^\s*\|\s*\|\s*$', line):
            continue
        
        cleaned_lines.append(line)
    
    # Join and clean up
    cleaned_content = '\n'.join(cleaned_lines)
    
    # Remove excessive blank lines (more than 2 consecutive)
    cleaned_content = re.sub(r'\n\s*\n\s*\n\s*\n+', '\n\n\n', cleaned_content)
    
    # Clean up common Word artifacts in the content
    cleaned_content = re.sub(r'\s*\n\s*\n\s*\n\s*\n+', '\n\n', cleaned_content)  # Multiple newlines
    # NOTE: Removed the aggressive single newline joining to preserve paragraph breaks
    
    # Remove leading/trailing whitespace
    cleaned_content = cleaned_content.strip()
    
    # If content is now just whitespace or empty, return empty string
    if not cleaned_content or not cleaned_content.strip():
        return ''
    
    return cleaned_content


def _parse_and_store(file, imp_doc, source, preserve_hierarchy=False):
    """Extract heading‐1s and content blocks into ImportItem rows."""
    file.stream.seek(0)

    if source == 'word':
        # Parse Word document: try pandoc first, then python-docx fallback
        current_app.logger.debug(f"PARSING WORD DOC: {imp_doc.filename}")
        # Read file content for conversion attempts
        file_content = file.read()
        file.stream.seek(0)  # Reset stream for potential future reads

        lines = []
        heading_levels = []  # Track original heading levels for hierarchy
        try:
            # Primary conversion via pandoc
            markdown_content = _convert_word_to_markdown(file_content, imp_doc.id)

            # Parse lines and optionally promote headers based on preserve_hierarchy setting
            for line in markdown_content.splitlines():
                if line.strip().startswith('#'):
                    hash_count = len(line) - len(line.lstrip('#'))
                    heading_levels.append(hash_count)  # Store original level
                    
                    if preserve_hierarchy:
                        # Keep original heading level
                        lines.append(line)
                        current_app.logger.debug(f"HEADING PRESERVED: '{line.strip()}' (level H{hash_count})")
                    else:
                        # Promote all headings to H1 (original behavior)
                        heading_text = line.lstrip('#').strip()
                        promoted_line = f"# {heading_text}"
                        lines.append(promoted_line)
                        current_app.logger.debug(f"HEADING PROMOTED: '{promoted_line}' (was H{hash_count})")
                else:
                    heading_levels.append(None)  # Not a heading
                    lines.append(line)

            md_snippet = '\n'.join(lines[:10])
            current_app.logger.debug(f"MARKDOWN SNIPPET (first 10 lines):\n{md_snippet}")
            current_app.logger.info(f"Parsed Markdown snippet for {imp_doc.filename}:\n{md_snippet}")
        except Exception as e:
            # Fallback: attempt to read headings and paragraphs via python-docx
            current_app.logger.debug(f"PANDOC/CONVERSION ERROR: {e}")
            current_app.logger.error(f"Pandoc or conversion failed for {imp_doc.filename}: {e}")
            snippet = file_content[:500]
            current_app.logger.error(f"First 500 bytes of file: {snippet}")

            try:
                markdown_content = _convert_docx_to_markdown_fallback(file_content)
                lines = markdown_content.splitlines()
                md_snippet = '\n'.join(lines[:10])
                current_app.logger.debug(f"DOCX FALLBACK SNIPPET (first 10 lines):\n{md_snippet}")
                current_app.logger.info(f"DOCX fallback parsed snippet for {imp_doc.filename}:\n{md_snippet}")
            except Exception as e2:
                current_app.logger.debug(f"DOCX FALLBACK ERROR: {e2}")
                current_app.logger.error(f"DOCX fallback failed for {imp_doc.filename}: {e2}")
                lines = []

        paras = [('md', line) for line in lines]
        full_text = '\n'.join(lines)
    else:
        # Markdown file processing with image validation
        raw = file.read().decode('utf-8')
        
        # For markdown files, validate existing image references
        if imp_doc.id:  # Only if document is already saved
            image_handler = ImageHandler(imp_doc.id)
            validation_issues = image_handler.validate_markdown_images(raw)
            if validation_issues:
                for issue in validation_issues:
                    current_app.logger.debug(f"MARKDOWN IMAGE VALIDATION: {issue['message']}")
        
        # Optionally promote headers based on preserve_hierarchy setting
        lines = []
        for line in raw.splitlines():
            if line.strip().startswith('#'):
                # Count the number of # characters
                hash_count = len(line) - len(line.lstrip('#'))
                if not preserve_hierarchy and hash_count > 1:
                    # Promote to H1: replace multiple # with single #
                    content = line.lstrip('#').strip()
                    line = f"# {content}"
                    current_app.logger.debug(f"PROMOTED: '{line.strip()}' (was H{hash_count})")
                elif preserve_hierarchy:
                    current_app.logger.debug(f"PRESERVED: '{line.strip()}' (level H{hash_count})")
            lines.append(line)
        
        paras = [('md', line) for line in lines]
        full_text = '\n'.join(lines)

    items, buffer, order, current_title = [], [], 0, None
    current_app.logger.debug(f"PARSING: source={source}, paragraphs={len(paras)}")

    def commit_buffer():
        nonlocal order, current_title, buffer
        if current_title:
            content = '\n'.join(buffer).strip()
            
            # Apply additional content cleaning
            if source == 'word':
                # For Word documents, preserve paragraph breaks for consistent topic formatting
                content = _clean_topic_content(content)
            else:
                # For Markdown documents, use the existing cleaning that preserves paragraph breaks
                content = _clean_topic_content(content)
            
            # Only create an item if we have actual content (not just empty lines/whitespace)
            if content:
                items.append((order, current_title, content))
                current_app.logger.debug(f"COMMITTED: order={order}, title='{current_title}', content_len={len(content)}")
                order += 1
            else:
                current_app.logger.debug(f"SKIPPED EMPTY: title='{current_title}' (no substantive content)")
            buffer = []

    for style, text in paras:
        if preserve_hierarchy:
            # With hierarchy preservation, any heading level can be a topic
            is_heading = text.strip().startswith('#')
        else:
            # Original behavior: only H1 creates new topics
            is_heading = text.strip().startswith('#') and not text.strip().startswith('##')
        
        current_app.logger.debug(f"LINE: '{text}' -> heading={is_heading} (preserve_hierarchy={preserve_hierarchy})")
        
        if is_heading:
            heading_text = text.strip().lstrip('#').strip()

            # Section/page-break artifacts can appear as empty headings after DOCX conversion.
            # Ignore them so they do not create phantom topics or reset the current content buffer.
            if not heading_text:
                current_app.logger.debug("SKIPPED EMPTY HEADING: probable section break artifact")
                continue

            # Check if we have a current title but no substantive content yet
            current_buffer_content = '\n'.join(buffer).strip()
            current_buffer_has_content = bool(current_buffer_content and 
                                            not all(line.strip() == '' or line.strip().startswith('#') 
                                                   for line in current_buffer_content.split('\n')))
            
            if current_title and not current_buffer_has_content:
                # Merge this heading into the content of the previous heading
                if preserve_hierarchy:
                    # Keep original heading level when merging
                    hash_count = len(text.strip()) - len(text.strip().lstrip('#'))
                    hashes = '#' * min(hash_count + 1, 6)  # Make it one level deeper in content
                    buffer.append(f"{hashes} {heading_text}")
                else:
                    buffer.append(f"## {heading_text}")  # Add as H2 in content
                current_app.logger.debug(f"MERGED_HEADING: '{heading_text}' added to content of '{current_title}' (no substantive content found)")
            else:
                # Normal case: commit previous section and start new one
                commit_buffer()
                current_title = heading_text
                current_app.logger.debug(f"NEW_TITLE: '{current_title}'")
        else:
            buffer.append(text)

    commit_buffer()
    current_app.logger.debug(f"FINAL: {len(items)} items created")

    # Fallback: if no items were created, use entire content as a single item
    if not items:
        try:
            fallback_title = os.path.splitext(imp_doc.filename)[0] if getattr(imp_doc, 'filename', None) else 'Imported Document'
            fallback_content = full_text if 'full_text' in locals() else ''
            if source == 'word':
                fallback_content = _clean_topic_content(fallback_content)
            else:
                fallback_content = _clean_topic_content(fallback_content)

            if fallback_content and fallback_content.strip():
                current_app.logger.debug(f"FALLBACK: Creating single item from full document. title='{fallback_title}', content_len={len(fallback_content)}")
                items.append((0, fallback_title, fallback_content))
            else:
                current_app.logger.debug("FALLBACK: Full document content is empty after cleaning; no item created")
        except Exception as e:
            current_app.logger.debug(f"FALLBACK ERROR: {e}")

    # Extract links from the full document content
    total_links_extracted = 0
    try:
        links_count = _extract_and_store_links(imp_doc.id, full_text)
        total_links_extracted += links_count
        current_app.logger.debug(f"LINK EXTRACTION: Extracted {links_count} links from document")
    except Exception as e:
        current_app.logger.debug(f"LINK EXTRACTION ERROR: {e}")
        current_app.logger.error(f"Link extraction failed for {imp_doc.filename}: {e}")

    for order, title, content in items:
        # If preserve_hierarchy is enabled and we have heading level info, encode it in the title
        if preserve_hierarchy and len(items) > order:
            # Find the original heading level for this title by checking the parsed lines
            heading_level = 1  # Default to H1
            for line in full_text.split('\n'):
                if line.strip().lstrip('#').strip() == title.strip():
                    heading_level = len(line) - len(line.lstrip('#')) if line.strip().startswith('#') else 1
                    break
            # Encode level in title format: "LEVEL:3:Actual Title"
            encoded_title = f"LEVEL:{heading_level}:{title}"
        else:
            encoded_title = title
            
        db.session.add(ImportItem(
            document_id=imp_doc.id,
            heading_order=order,
            title=encoded_title,
            content=content
        ))
    
    # Store the link extraction summary in logs
    if total_links_extracted > 0:
        current_app.logger.info(f"Successfully extracted {total_links_extracted} links from {imp_doc.filename}")
    
    return total_links_extracted


def _upload_file(source):
    current_app.logger.debug(f"UPLOAD: Starting upload with source={source}")
    file = request.files.get('file')
    import_type = request.form.get('import_type', 'topics')  # Default to topics for backward compatibility
    preserve_hierarchy = request.form.get('preserve_hierarchy', 'false').lower() == 'true'
    
    if not file or source not in SOURCES:
        current_app.logger.debug(f"UPLOAD: Missing file or invalid source. file={file}, source={source}")
        return jsonify({'error': 'Missing file or invalid source'}), 400

    if source == 'word':
        try:
            _validate_docx_archive(file.read())
        except DocxValidationError as exc:
            current_app.logger.warning('Rejected DOCX upload: %s', exc)
            return jsonify({'error': 'Invalid or oversized DOCX archive'}), 422
        finally:
            file.stream.seek(0)

    try:
        if import_type == 'collection':
            return _import_as_collection(file, source)
        elif import_type == 'topic':
            return _import_as_single_topic(file, source)
        elif import_type == 'bulk-collection':
            return _import_as_bulk_collection_item(file, source)
        else:
            # 'topics' and legacy values → regular topic import
            return _import_as_topics(file, source, preserve_hierarchy)

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Upload failed")
        current_app.logger.debug(f"UPLOAD: Exception occurred: {e}")
        return jsonify({'error': str(e)}), 500


def _import_as_topics(file, source, preserve_hierarchy=False):
    """Import document as individual topics (original functionality)
    
    Args:
        file: The uploaded file
        source: The source type (e.g., 'word', 'text')
        preserve_hierarchy: If True, preserve heading hierarchy by creating a collection; if False, promote all to H1
    """
    if preserve_hierarchy:
        # When hierarchy preservation is requested, automatically create as collection
        # Use package-relative import to avoid importing backend.models twice
        from ..models import Collection, Topic, collection_topic_tree, Project
        
        # Set default collection parameters
        import datetime
        collection_name = f"Document Import - {secure_filename(file.filename)}"
        collection_form_number = f"AUTO_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        
        # Try to get a default project (use the first available project)
        default_project = Project.query.first()
        if not default_project:
            return jsonify({'error': 'No projects available. Please create a project first before importing with hierarchy.'}), 400
        
        # Create a temporary ImportDocument for proper image processing
        temp_imp_doc = ImportDocument(filename=secure_filename(file.filename), source_type=source)
        db.session.add(temp_imp_doc)
        db.session.flush()  # get temp_imp_doc.id for image processing
        
        # Parse document with hierarchical structure preservation AND image processing
        try:
            hierarchical_items = _parse_hierarchical_structure_with_images(file, source, temp_imp_doc.id)
        except Exception as parse_error:
            # Log the error but continue to fallback
            current_app.logger.debug(f"HIERARCHICAL PARSING ERROR: {parse_error}")
            current_app.logger.error(f"❌ HIERARCHICAL PARSING ERROR: {str(parse_error)}", exc_info=True)
            hierarchical_items = []
        
        if not hierarchical_items:
            current_app.logger.debug("HIERARCHICAL PARSING FAILED: Falling back to regular flat parsing")
            # Fall back to regular parsing logic
            file.stream.seek(0)
            temp_imp_doc = ImportDocument(filename=secure_filename(file.filename), source_type=source)
            db.session.add(temp_imp_doc)
            db.session.flush()
            
            _parse_and_store(file, temp_imp_doc, source, preserve_hierarchy=False)
            items_count = ImportItem.query.filter_by(document_id=temp_imp_doc.id).count()
            
            if items_count == 0:
                # Commit any extracted links before rolling back
                links_count = ImportLink.query.filter_by(document_id=temp_imp_doc.id).count()
                current_app.logger.debug(f"COLLECTION IMPORT: Preserving {links_count} extracted links before rollback")
                if links_count > 0:
                    db.session.commit()
                
                db.session.rollback()
                error_msg = f"No content items could be extracted from the document. "
                if source == 'word':
                    error_msg += "This may be due to: 1) The document has no recognizable headings, 2) Pandoc conversion failed, or 3) The document structure is not supported."
                else:
                    error_msg += "This may be due to: 1) The document has no H1 headings (# Title), or 2) The file is empty or corrupted."
                return jsonify({'error': error_msg}), 422
            
            # Convert ImportItems to hierarchical format
            import_items = ImportItem.query.filter_by(document_id=temp_imp_doc.id).order_by(ImportItem.heading_order).all()
            hierarchical_items = []
            for item in import_items:
                hierarchical_items.append({
                    'title': item.title,
                    'content': item.content,
                    'level': 1,  # All items are H1 in flat parsing
                    'parent_index': None  # No hierarchy in fallback
                })
            
            # Clean up temporary import document
            ImportItem.query.filter_by(document_id=temp_imp_doc.id).delete()
            db.session.delete(temp_imp_doc)
            
            current_app.logger.debug(f"FALLBACK SUCCESS: Created {len(hierarchical_items)} flat items")
        
        # Create the collection
        collection = Collection(
            name=collection_name,
            form_number=collection_form_number,
            description=f"Auto-generated collection from {file.filename} with preserved hierarchy",
            project_id=default_project.id
        )
        collection.archived = False
        db.session.add(collection)
        db.session.flush()  # get collection.id
        
        # Create topics with hierarchy - do this in two passes
        created_topics = []
        topic_id_map = {}
        
        # Pass 1: Create all topics first
        for i, item in enumerate(hierarchical_items):
            # Clean the content
            content = _clean_topic_content(item['content']) if item['content'] else ''
            
            topic = Topic(
                title=item['title'],
                content=_sanitize_content(content)
            )
            db.session.add(topic)
            db.session.flush()  # get topic.id
            created_topics.append(topic)
            topic_id_map[i] = topic.id
        
        # Pass 2: Create hierarchical relationships
        for i, item in enumerate(hierarchical_items):
            # Determine parent topic ID
            parent_topic_id = None
            if item['parent_index'] is not None and item['parent_index'] in topic_id_map:
                parent_topic_id = topic_id_map[item['parent_index']]
            
            # Add topic to collection with hierarchical relationship
            db.session.execute(
                collection_topic_tree.insert().values(
                    collection_id=collection.id,
                    topic_id=topic_id_map[i],
                    parent_topic_id=parent_topic_id,
                    position=i
                )
            )
        
        db.session.commit()
        current_app.logger.debug(f"HIERARCHICAL_TOPIC_IMPORT: Created collection '{collection_name}' with {len(created_topics)} topics")
        
        # Return collection info instead of import document
        collection_dict = collection.to_dict()
        collection_dict['topics_count'] = len(created_topics)
        collection_dict['message'] = f"Document imported as collection with {len(created_topics)} topics in hierarchical structure"
        
        return jsonify(collection_dict), 201
    
    # Original flat topic import logic
    imp_doc = ImportDocument(
        filename=secure_filename(file.filename),
        source_type=source
    )
    db.session.add(imp_doc)
    db.session.flush()  # get imp_doc.id
    current_app.logger.debug(f"UPLOAD: Created ImportDocument with ID={imp_doc.id}")

    _parse_and_store(file, imp_doc, source, preserve_hierarchy)
    
    # Check if any items were created
    items_count = ImportItem.query.filter_by(document_id=imp_doc.id).count()
    current_app.logger.debug(f"UPLOAD: Created {items_count} import items")
    
    if items_count == 0:
        # Commit any extracted links so they aren't lost when we delete the import document
        links_count = ImportLink.query.filter_by(document_id=imp_doc.id).count()
        current_app.logger.debug(f"UPLOAD: Preserving {links_count} extracted links before deleting import")
        if links_count > 0:
            db.session.commit()
        
        # Delete the ImportDocument since it has no items, but keep the links
        db.session.delete(imp_doc)
        db.session.commit()
        # Try to log more details for debugging
        file_content = b""  # ensure defined even if read fails below
        try:
            file.stream.seek(0)
            file_content = file.read()
            snippet = file_content[:500]
        except Exception as e:
            snippet = f"Could not read file content: {e}"
        # Try to get a snippet of the Markdown if possible
        try:
            markdown_content = _convert_word_to_markdown(file_content, imp_doc.id) if source == 'word' else file_content.decode('utf-8')
            md_lines = markdown_content.splitlines()[:10]
            md_snippet = '\n'.join(md_lines)
        except Exception as e:
            md_snippet = f"Could not get Markdown snippet: {e}"
        error_msg = f"No content items could be extracted from {imp_doc.filename}. "
        if source == 'word':
            error_msg += "This may be due to: 1) The document has no recognizable headings, 2) Pandoc conversion failed, or 3) The document structure is not supported."
        else:
            error_msg += "This may be due to: 1) The document has no H1 headings (# Title), or 2) The file is empty or corrupted."
        error_msg += f"\nFirst 500 bytes of file: {snippet}\nMarkdown snippet (first 10 lines):\n{md_snippet}"
        current_app.logger.debug(f"UPLOAD: {error_msg}")
        current_app.logger.error(error_msg)
        return jsonify({'error': error_msg}), 422
    
    db.session.commit()
    current_app.logger.debug(f"UPLOAD: Committed to database")
    return jsonify(imp_doc.to_dict(include_items=True)), 201


def _import_as_single_topic(file, source):
    """Import an entire document as a single topic without heading splitting.

    The full file content becomes one ImportItem so the user can review and
    optionally rename it before committing.
    """
    imp_doc = ImportDocument(
        filename=secure_filename(file.filename),
        source_type=source
    )
    db.session.add(imp_doc)
    db.session.flush()

    file.stream.seek(0)
    markdown_content = ''

    if source == 'word':
        file_content = file.read()
        try:
            markdown_content = _convert_word_to_markdown(file_content, imp_doc.id)
        except Exception as e:
            current_app.logger.error(f'Single-topic pandoc conversion failed: {e}', exc_info=True)
            try:
                markdown_content = _convert_docx_to_markdown_fallback(file_content)
            except Exception as e2:
                current_app.logger.error(f'Single-topic python-docx fallback failed: {e2}', exc_info=True)
    else:
        markdown_content = file.read().decode('utf-8')

    title = os.path.splitext(secure_filename(file.filename))[0]
    content = _clean_topic_content(markdown_content)

    if not content:
        db.session.delete(imp_doc)
        db.session.commit()
        return jsonify({'error': 'No content could be extracted from the file.'}), 422

    db.session.add(ImportItem(
        document_id=imp_doc.id,
        heading_order=0,
        title=title,
        content=content
    ))

    try:
        _extract_and_store_links(imp_doc.id, markdown_content)
    except Exception as e:
        current_app.logger.error(f'Link extraction failed for single topic import: {e}')

    db.session.commit()
    return jsonify(imp_doc.to_dict(include_items=True)), 201


def _import_as_bulk_collection_item(file, source):
    """Import a single file as one topic, adding it to a new or existing collection.

    When ``existing_collection_id`` is present in the form data the topic is
    appended to that collection.  Otherwise a new collection is created from
    the form fields ``collection_name``, ``collection_form_number``,
    ``collection_description``, and ``project_id``.
    """
    from ..models import Project
    from sqlalchemy import func as sqlfunc

    existing_collection_id = request.form.get('existing_collection_id', '').strip()

    if existing_collection_id:
        try:
            collection = Collection.query.get(int(existing_collection_id))
            if not collection:
                return jsonify({'error': 'Collection not found'}), 404
        except (ValueError, TypeError):
            return jsonify({'error': 'Invalid collection ID'}), 400
    else:
        collection_name = request.form.get('collection_name', '').strip()
        collection_form_number = request.form.get('collection_form_number', '').strip()
        collection_description = request.form.get('collection_description', '').strip()
        project_id_str = request.form.get('project_id', '').strip()

        if not collection_name:
            return jsonify({'error': 'Collection name is required'}), 400
        if not collection_form_number:
            return jsonify({'error': 'Collection ID (Form Number) is required'}), 400
        if not project_id_str:
            return jsonify({'error': 'Project selection is required'}), 400

        try:
            project_id = int(project_id_str)
            project = Project.query.get(project_id)
            if not project:
                return jsonify({'error': 'Selected project does not exist'}), 400
        except (ValueError, TypeError):
            return jsonify({'error': 'Invalid project ID'}), 400

        if Collection.query.filter_by(form_number=collection_form_number).first():
            return jsonify({'error': f'Collection ID "{collection_form_number}" already exists'}), 400

        collection = Collection(
            name=collection_name,
            form_number=collection_form_number,
            description=collection_description or None,
            project_id=project_id
        )
        db.session.add(collection)
        db.session.flush()

    # Use a temporary ImportDocument so pandoc image extraction works correctly
    temp_imp_doc = ImportDocument(filename=secure_filename(file.filename), source_type=source)
    db.session.add(temp_imp_doc)
    db.session.flush()

    file.stream.seek(0)
    markdown_content = ''

    if source == 'word':
        file_content = file.read()
        try:
            markdown_content = _convert_word_to_markdown(file_content, temp_imp_doc.id)
        except Exception as e:
            current_app.logger.error(f'Bulk-collection pandoc conversion failed: {e}', exc_info=True)
            try:
                markdown_content = _convert_docx_to_markdown_fallback(file_content)
            except Exception as e2:
                current_app.logger.error(f'Bulk-collection python-docx fallback failed: {e2}', exc_info=True)
    else:
        markdown_content = file.read().decode('utf-8')

    title = os.path.splitext(secure_filename(file.filename))[0]
    content = _strip_fragment_links(_clean_topic_content(markdown_content))

    if not content:
        db.session.rollback()
        return jsonify({'error': f'No content could be extracted from "{file.filename}".'}), 422

    # Determine the next position within the collection
    max_pos = db.session.execute(
        db.select(sqlfunc.max(collection_topic_tree.c.position))
        .where(collection_topic_tree.c.collection_id == collection.id)
    ).scalar()
    next_pos = (max_pos + 1) if max_pos is not None else 0

    topic = Topic(title=title, content=_sanitize_content(content))
    db.session.add(topic)
    db.session.flush()

    db.session.execute(
        collection_topic_tree.insert().values(
            collection_id=collection.id,
            topic_id=topic.id,
            parent_topic_id=None,
            position=next_pos
        )
    )

    temp_imp_doc.status = 'approved'
    temp_imp_doc.review_step = 'final_approved'
    db.session.commit()

    topics_count = db.session.execute(
        db.select(sqlfunc.count())
        .select_from(collection_topic_tree)
        .where(collection_topic_tree.c.collection_id == collection.id)
    ).scalar()

    return jsonify({
        'collection_id': collection.id,
        'collection_name': collection.name,
        'topic_id': topic.id,
        'topics_count': topics_count,
        'message': f'Added topic "{title}" to collection "{collection.name}"'
    }), 201


def _parse_hierarchical_structure_with_images(file, source, import_doc_id):
    """Parse document preserving hierarchical heading structure WITH image processing"""
    file.stream.seek(0)
    
    try:
        # Get markdown content based on source type WITH proper image processing
        if source == 'word':
            file_content = file.read()
            file.stream.seek(0)
            # Use full image processing for hierarchical parsing
            markdown_content = _convert_word_to_markdown(file_content, import_doc_id)
            # Extract links from converted markdown and store under ImportDocument
            try:
                links_count = _extract_and_store_links(import_doc_id, markdown_content)
                current_app.logger.info(f"HIERARCHICAL IMPORT: Extracted {links_count} links for import document {import_doc_id}")
            except Exception as e:
                current_app.logger.error(f"HIERARCHICAL IMPORT: Link extraction failed for import document {import_doc_id}: {e}")
        else:
            # For markdown files, read directly
            markdown_content = file.read().decode('utf-8')
            file.stream.seek(0)
            
            # For markdown files, validate existing image references
            if import_doc_id:
                image_handler = ImageHandler(import_doc_id)
                validation_issues = image_handler.validate_markdown_images(markdown_content)
                if validation_issues:
                    for issue in validation_issues:
                        current_app.logger.debug(f"MARKDOWN IMAGE VALIDATION: {issue['message']}")
            # Extract links from markdown input and store
            try:
                links_count = _extract_and_store_links(import_doc_id, markdown_content)
                current_app.logger.info(f"HIERARCHICAL IMPORT (markdown): Extracted {links_count} links for import document {import_doc_id}")
            except Exception as e:
                current_app.logger.error(f"HIERARCHICAL IMPORT (markdown): Link extraction failed for import document {import_doc_id}: {e}")

        return _parse_hierarchical_content(markdown_content)
        
    except Exception as e:
        current_app.logger.debug(f"HIERARCHICAL PARSING ERROR: {e}")
        current_app.logger.error(f"❌ HIERARCHICAL PARSING ERROR: {str(e)}", exc_info=True)
        # Re-raise the exception so the caller can see the actual error
        raise


def _parse_hierarchical_content(markdown_content):
    """Parse markdown content into hierarchical structure"""
    hierarchical_items = []
    current_stack = []  # Stack to track heading hierarchy levels
    current_content = []
    
    for line in markdown_content.splitlines():
        stripped = line.strip()
        
        if stripped.startswith('#'):
            # This is a heading - determine its level
            hash_count = len(line) - len(line.lstrip('#'))
            title = stripped.lstrip('#').strip()

            # Ignore phantom headings produced by section/page break artifacts.
            if not title:
                continue
            
            # Commit content to the current item in stack
            if current_stack and current_content:
                content_text = '\n'.join(current_content).strip()
                if content_text:
                    current_stack[-1]['content'] = content_text
                current_content = []
            
            # Pop items from stack that are at same or deeper level
            while current_stack and current_stack[-1]['level'] >= hash_count:
                completed_item = current_stack.pop()
                hierarchical_items.append(completed_item)
            
            # Create new heading item
            heading_item = {
                'title': title,
                'level': hash_count,
                'content': '',
                'parent_index': None
            }
            
            # Set parent reference if there's a parent in the stack
            if current_stack:
                # The parent is the most recent item at a shallower level (stack top)
                parent_item = current_stack[-1]
                # We'll set the parent_index after we know where the parent will be in the final list
                heading_item['parent_item'] = parent_item
            
            current_stack.append(heading_item)
        else:
            # This is content - add to current content buffer
            current_content.append(line)
    
    # Don't forget content for the last heading(s)
    if current_stack and current_content:
        content_text = '\n'.join(current_content).strip()
        if content_text:
            current_stack[-1]['content'] = content_text
    
    # Pop all remaining items from stack
    while current_stack:
        completed_item = current_stack.pop()
        hierarchical_items.append(completed_item)
    
    # Now resolve parent indices correctly
    # Since items are added to the list when they're popped from the stack,
    # parents appear AFTER children in the list. We need to reverse the lookup.
    for i, item in enumerate(hierarchical_items):
        if 'parent_item' in item:
            parent_item = item['parent_item']
            # Find the parent in the hierarchical_items list (it should appear after this item)
            for j in range(i + 1, len(hierarchical_items)):
                potential_parent = hierarchical_items[j]
                if (potential_parent['title'] == parent_item['title'] and 
                    potential_parent['level'] == parent_item['level']):
                    item['parent_index'] = j
                    break
            # Remove the temporary parent_item reference
            del item['parent_item']
        else:
            item['parent_index'] = None
    
    current_app.logger.debug(f"HIERARCHICAL PARSING: Found {len(hierarchical_items)} hierarchical items")
    return hierarchical_items


def _parse_hierarchical_structure(file, source):
    """Parse document preserving hierarchical heading structure (legacy version without images)"""
    file.stream.seek(0)
    
    try:
        # Get markdown content based on source type
        if source == 'word':
            file_content = file.read()
            file.stream.seek(0)
            # For hierarchical parsing, skip image processing to avoid DB constraint issues
            # Images will be processed later when the real document is created
            markdown_content = _convert_word_to_markdown_no_images(file_content)
        else:
            # For markdown files, read directly
            markdown_content = file.read().decode('utf-8')
            file.stream.seek(0)
        
        return _parse_hierarchical_content(markdown_content)
        
        hierarchical_items = []
        current_stack = []  # Stack to track heading hierarchy levels
        current_content = []
        
        for line in markdown_content.splitlines():
            stripped = line.strip()
            
            if stripped.startswith('#'):
                # This is a heading - determine its level
                hash_count = len(line) - len(line.lstrip('#'))
                title = stripped.lstrip('#').strip()
                
                # Commit content to the current item in stack
                if current_stack and current_content:
                    content_text = '\n'.join(current_content).strip()
                    if content_text:
                        current_stack[-1]['content'] = content_text
                    current_content = []
                
                # Pop items from stack that are at same or deeper level
                while current_stack and current_stack[-1]['level'] >= hash_count:
                    completed_item = current_stack.pop()
                    hierarchical_items.append(completed_item)
                
                # Create new heading item
                heading_item = {
                    'title': title,
                    'level': hash_count,
                    'content': '',
                    'parent_index': None
                }
                
                # Set parent relationship - we'll fix this after all items are processed
                # For now, just track the parent level
                heading_item['parent_level'] = current_stack[-1]['level'] if current_stack else None
                
                current_stack.append(heading_item)
                current_app.logger.debug(f"HIERARCHICAL HEADING: Level {hash_count} - '{title}' (parent: {heading_item['parent_index']})")
                
            else:
                # Regular content line
                current_content.append(line)
        
        # Process remaining items in stack
        if current_stack and current_content:
            content_text = '\n'.join(current_content).strip()
            if content_text:
                current_stack[-1]['content'] = content_text
        
        # Add all remaining stack items to hierarchical_items
        hierarchical_items.extend(current_stack)
        
        # Fix parent relationships - find the correct parent for each item
        for i, item in enumerate(hierarchical_items):
            if item.get('parent_level') is not None:
                # Find the most recent item with the parent level
                for j in range(i - 1, -1, -1):
                    if hierarchical_items[j]['level'] == item['parent_level']:
                        item['parent_index'] = j
                        break
            # Remove the temporary parent_level field
            item.pop('parent_level', None)
        
        current_app.logger.debug(f"HIERARCHICAL PARSING: Created {len(hierarchical_items)} hierarchical items")
        return hierarchical_items
        
    except Exception as e:
        current_app.logger.debug(f"HIERARCHICAL PARSING ERROR: {e}")
        current_app.logger.error(f"Hierarchical parsing failed: {e}")
        # Return empty list to trigger the error handling in calling function
        return []


def _import_as_collection(file, source):
    """Import document as a collection with hierarchical structure"""
    # Use package-relative import to avoid importing backend.models twice
    from ..models import Collection, Topic, collection_topic_tree, Project, ImportDocument, ImportLink, Link, TopicLink
    from werkzeug.utils import secure_filename
    
    # Get collection details from form
    collection_name = request.form.get('collection_name', '').strip()
    collection_form_number = request.form.get('collection_form_number', '').strip()
    collection_description = request.form.get('collection_description', '').strip()
    project_id = request.form.get('project_id', '').strip()
    
    if not collection_name:
        return jsonify({'error': 'Collection name is required'}), 400
    if not collection_form_number:
        return jsonify({'error': 'Collection ID (Form Number) is required'}), 400
    if not project_id:
        return jsonify({'error': 'Project selection is required'}), 400
    
    # Validate that the project exists
    try:
        project_id = int(project_id)
        project = Project.query.get(project_id)
        if not project:
            return jsonify({'error': 'Selected project does not exist'}), 400
    except ValueError:
        return jsonify({'error': 'Invalid project ID'}), 400
    
    # Check if form number already exists
    existing_collection = Collection.query.filter_by(form_number=collection_form_number).first()
    if existing_collection:
        return jsonify({'error': f'Collection ID "{collection_form_number}" already exists'}), 400
    
    # Create a temporary ImportDocument for proper image processing
    temp_imp_doc = ImportDocument(filename=secure_filename(file.filename), source_type=source)
    db.session.add(temp_imp_doc)
    db.session.flush()  # get temp_imp_doc.id for image processing

    # Parse document with hierarchical structure preservation AND image processing
    try:
        hierarchical_items = _parse_hierarchical_structure_with_images(file, source, temp_imp_doc.id)
    except Exception as e:
        # Capture the actual error from parsing/conversion
        error_msg = f"Import failed: {str(e)}"
        current_app.logger.error(f"❌ IMPORT ERROR: {error_msg}", exc_info=True)
        return jsonify({'error': error_msg}), 422

    if not hierarchical_items:
        error_msg = f"No content items could be extracted from the document. "
        if source == 'word':
            error_msg += "This may be due to: 1) The document has no recognizable headings, 2) Pandoc conversion failed, or 3) The document structure is not supported."
        else:
            error_msg += "This may be due to: 1) The document has no H1 headings (# Title), or 2) The file is empty or corrupted."
        return jsonify({'error': error_msg}), 422
    
    current_app.logger.debug(f"COLLECTION_IMPORT: Parsed {len(hierarchical_items)} hierarchical items from document")
    
    # Create the collection
    collection = Collection(
        name=collection_name,
        form_number=collection_form_number,
        description=collection_description or None,
        project_id=project_id
    )
    db.session.add(collection)
    db.session.flush()  # get collection.id
    current_app.logger.debug(f"COLLECTION_IMPORT: Created collection with ID={collection.id}")
    
    # Convert hierarchical items to topics and add them to the collection with proper hierarchy
    # IMPORTANT: Parents appear AFTER children in hierarchical_items due to stack-pop order during parsing.
    # Therefore we must do this in TWO PASSES: (1) create topics, (2) create relationships using parent_index.
    created_topics = []
    topic_id_map = {}  # Map from item index to topic ID for parent relationships

    # Pass 1: Create all topics first so every index is available
    for i, item in enumerate(hierarchical_items):
        content = _strip_fragment_links(_clean_topic_content(item['content']) if item['content'] else '')
        topic = Topic(title=item['title'], content=_sanitize_content(content))
        db.session.add(topic)
        db.session.flush()  # get topic.id
        created_topics.append(topic)
        topic_id_map[i] = topic.id
        current_app.logger.debug(f"COLLECTION_IMPORT: Created topic '{item['title']}' (level {item['level']}) -> topic_id={topic.id}")

    # Pass 2: Insert hierarchical relationships using parent_index mapping
    linked = 0
    for i, item in enumerate(hierarchical_items):
        parent_topic_id = None
        if item['parent_index'] is not None:
            parent_idx = item['parent_index']
            parent_topic_id = topic_id_map.get(parent_idx)

        db.session.execute(
            collection_topic_tree.insert().values(
                collection_id=collection.id,
                topic_id=topic_id_map[i],
                parent_topic_id=parent_topic_id,
                position=i
            )
        )

        hierarchy_info = f"parent: {parent_topic_id}" if parent_topic_id else "root level"
        current_app.logger.debug(f"COLLECTION_IMPORT: Linked topic_idx={i} -> {hierarchy_info}")
        if parent_topic_id:
            linked += 1

    current_app.logger.debug(f"COLLECTION_IMPORT: Created {len(created_topics)} topics; linked {linked} with parents")

    # Pass 3: Associate ImportLinks with their topics based on URL presence in content
    import_links = ImportLink.query.filter_by(document_id=temp_imp_doc.id).all()
    if import_links:
        for i, item in enumerate(hierarchical_items):
            content = item.get('content') or ''
            topic_id = topic_id_map[i]
            for imp_link in import_links:
                if imp_link.url and imp_link.url in content:
                    link_obj = Link.query.filter_by(url=imp_link.url).first()
                    if not link_obj:
                        link_obj = Link(
                            title=imp_link.title or imp_link.url,
                            url=imp_link.url,
                            description=imp_link.description,
                            reference_code=generate_unique_link_reference_code(Link),
                            link_type=imp_link.link_type,
                            is_internal=imp_link.is_internal,
                        )
                        db.session.add(link_obj)
                        db.session.flush()
                    exists = TopicLink.query.filter_by(
                        topic_id=topic_id, link_id=link_obj.id
                    ).first()
                    if not exists:
                        db.session.add(TopicLink(
                            topic_id=topic_id,
                            link_id=link_obj.id,
                            context=(imp_link.context or '')[:200] or None,
                        ))

    # Commit everything — mark the staging doc as approved so it's not shown as pending
    temp_imp_doc.status = 'approved'
    temp_imp_doc.review_step = 'final_approved'
    db.session.commit()
    current_app.logger.debug(f"COLLECTION_IMPORT: Successfully committed collection import and cleaned up temporary data")
    
    return jsonify({
        'collection_id': collection.id,
        'collection_name': collection.name,
        'collection_form_number': collection.form_number,
        'topics_count': len(created_topics),
        'message': f'Successfully imported {len(created_topics)} topics into collection "{collection.name}"'
    }), 201


@import_bp.route('/upload', methods=['POST'])
@jwt_required()
@limiter.limit(_import_rate_limit)
def upload_generic():
    return _upload_file(request.form.get('source', '').lower())


@import_bp.route('/markdown', methods=['POST'])
@jwt_required()
@limiter.limit(_import_rate_limit)
def upload_markdown():
    return _upload_file('markdown')


@import_bp.route('/history', methods=['GET'])
@jwt_required()
def get_import_history():
    """Get list of all import documents with their status"""
    try:
        current_app.logger.info("Fetching import history...")
        docs = [
            doc for doc in ImportDocument.query.order_by(ImportDocument.created_at.desc()).all()
            if not is_image_registry_document(doc)
        ]
        current_app.logger.info(f"Found {len(docs)} import documents")
        
        result = []
        for i, doc in enumerate(docs):
            try:
                current_app.logger.info(f"Processing doc {i+1}: ID={doc.id}, filename={doc.filename}")
                doc_dict = doc.to_dict(include_items=False)
                result.append(doc_dict)
                current_app.logger.info(f"Successfully processed doc {doc.id}")
            except Exception as e:
                current_app.logger.error(f"Error processing doc {doc.id}: {str(e)}")
                # Continue with other documents instead of failing completely
                continue
                
        current_app.logger.info(f"Returning {len(result)} documents")
        return jsonify(result), 200
    except Exception as e:
        current_app.logger.error(f"Error fetching import history: {str(e)}")
        import traceback
        current_app.logger.error(traceback.format_exc())
        return jsonify({'error': f'Failed to fetch import history: {str(e)}'}), 500


@import_bp.route('/staging/<int:doc_id>/images', methods=['GET'])
@jwt_required()
def get_import_images(doc_id):
    """Get all images associated with an import document
    
    Returns all database records regardless of whether files exist on disk.
    Includes 'file_exists' field so frontend can handle missing files.
    """
    try:
        doc = ImportDocument.query.get_or_404(doc_id)
        
        # Get images from database - return ALL records, not just ones with files on disk
        db_images = ImportImage.query.filter_by(document_id=doc_id).order_by(ImportImage.created_at.desc()).all()
        
        # Convert to dicts with file_exists field
        from pathlib import Path
        images_data = []
        for img in db_images:
            img_dict = img.to_dict(include_file_exists=True)
            if (not (img_dict.get('public_url') or '').startswith('/images/imports/')) and img_dict.get('filename'):
                img_dict['public_url'] = f"/images/imports/{doc_id}/{img_dict['filename']}"
            
            # Log warnings for missing files
            if not img_dict.get('file_exists', False):
                current_app.logger.warning(
                    f"⚠️  Image file missing: {doc_id}/{img.filename} "
                    f"(backend: {img.backend_path}, frontend: {img.frontend_path})"
                )
            
            images_data.append(img_dict)
        
        return jsonify({
            'document_id': doc_id,
            'document_filename': doc.filename,
            'images': images_data,
            'total_count': len(images_data)
        }), 200
        
    except Exception as e:
        current_app.logger.error(f"Error fetching images for import {doc_id}: {str(e)}")
        return jsonify({'error': f'Failed to fetch images: {str(e)}'}), 500


@import_bp.route('/staging/<int:doc_id>/links', methods=['GET'])
@jwt_required()
def get_import_links(doc_id):
    """Get all links extracted from an import document"""
    try:
        doc = ImportDocument.query.get_or_404(doc_id)
        
        # Get links from database
        db_links = ImportLink.query.filter_by(document_id=doc_id).order_by(ImportLink.position_in_document).all()
        links_data = [link.to_dict() for link in db_links]
        
        return jsonify({
            'document_id': doc_id,
            'document_filename': doc.filename,
            'links': links_data,
            'total_count': len(links_data)
        }), 200
        
    except Exception as e:
        current_app.logger.error(f"Error fetching links for import {doc_id}: {str(e)}")
        return jsonify({'error': f'Failed to fetch links: {str(e)}'}), 500


@import_bp.route('/staging/<int:doc_id>', methods=['GET'])
@jwt_required()
def get_staging(doc_id):
    doc = ImportDocument.query.get_or_404(doc_id)
    result = doc.to_dict(include_items=True)
    
    # Include image information
    images = ImportImage.query.filter_by(document_id=doc_id).all()
    result['images'] = [img.to_dict() for img in images]
    result['images_count'] = len(images)
    
    return jsonify(result), 200


@import_bp.route('/staging/<int:doc_id>/sme_approve', methods=['POST'])
@jwt_required()
def sme_approve(doc_id):
    """Deprecated two-step approval — kept for backwards compatibility, now a no-op redirect to commit."""
    return jsonify({'message': 'Use /commit directly'}), 200


@import_bp.route('/staging/<int:doc_id>/commit', methods=['POST'])
@jwt_required()
def commit_import(doc_id):
    """Commit a staged import: create topics and optionally add them to a collection."""
    try:
        doc = ImportDocument.query.get_or_404(doc_id)

        data = request.get_json(silent=True) or {}
        collection_id = data.get('collection_id')

        # Validate collection if provided
        collection = None
        if collection_id:
            collection = Collection.query.get(collection_id)
            if not collection:
                return jsonify({'error': 'Collection not found'}), 404

        if not doc.items:
            return jsonify({'error': 'No items to commit'}), 400

        # Determine starting position in collection
        start_position = 0
        if collection:
            from sqlalchemy import func as sqlfunc
            max_pos = db.session.execute(
                db.select(sqlfunc.max(collection_topic_tree.c.position))
                .where(collection_topic_tree.c.collection_id == collection_id)
            ).scalar()
            start_position = (max_pos + 1) if max_pos is not None else 0

        created_topics = []
        for idx, item in enumerate(sorted(doc.items, key=lambda i: i.heading_order)):
            title = item.title
            # Strip encoded level prefix if present (e.g. "LEVEL:3:Actual Title")
            if title.startswith('LEVEL:'):
                parts = title.split(':', 2)
                if len(parts) == 3:
                    title = parts[2]

            topic = Topic(title=title, content=_sanitize_content(_strip_fragment_links(item.content)))
            db.session.add(topic)
            db.session.flush()  # get topic.id before commit

            if collection:
                db.session.execute(
                    collection_topic_tree.insert().values(
                        collection_id=collection_id,
                        topic_id=topic.id,
                        position=start_position + idx,
                        parent_topic_id=None
                    )
                )

            # Associate any ImportLinks whose URL appears in this topic's content
            if item.content:
                for imp_link in doc.links:
                    if imp_link.url and imp_link.url in item.content:
                        # Find or create the canonical Link record
                        link_obj = Link.query.filter_by(url=imp_link.url).first()
                        if not link_obj:
                            link_obj = Link(
                                title=imp_link.title or imp_link.url,
                                url=imp_link.url,
                                description=imp_link.description,
                                reference_code=generate_unique_link_reference_code(Link),
                                link_type=imp_link.link_type,
                                is_internal=imp_link.is_internal,
                            )
                            db.session.add(link_obj)
                            db.session.flush()
                        # Create the TopicLink if it doesn't already exist
                        exists = TopicLink.query.filter_by(
                            topic_id=topic.id, link_id=link_obj.id
                        ).first()
                        if not exists:
                            db.session.add(TopicLink(
                                topic_id=topic.id,
                                link_id=link_obj.id,
                                context=(imp_link.context or '')[:200] or None,
                            ))

            created_topics.append(topic)

        doc.status = 'approved'
        doc.review_step = 'final_approved'
        db.session.commit()

        current_app.logger.info(
            f'Import {doc_id} committed: {len(created_topics)} topics'
            + (f' → collection {collection_id}' if collection_id else ' (no collection)')
        )
        return jsonify({
            'message': 'Import committed successfully',
            'topics_created': len(created_topics),
            'collection_id': collection_id
        }), 200

    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error committing import {doc_id}: {str(e)}')
        return jsonify({'error': 'Failed to commit import'}), 500


@import_bp.route('/staging/<int:doc_id>', methods=['DELETE'])
@jwt_required()
def delete_staging(doc_id):
    """Delete a staging import document and all its items."""
    from sqlalchemy import text
    try:
        doc = ImportDocument.query.get_or_404(doc_id)
        if doc.status == 'approved':
            return jsonify({'error': 'Cannot delete a committed import. The topics and links it created are still in use.'}), 409
        # Use raw SQL so the DB-level CASCADE handles child tables
        # (ImportItems, ImportLinks, ImportImages all have ondelete='CASCADE')
        db.session.execute(text("DELETE FROM import_documents WHERE id = :doc_id"), {"doc_id": doc_id})
        db.session.commit()
        return jsonify({'message': 'Import deleted'}), 200
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting import {doc_id}: {str(e)}')
        return jsonify({'error': f'Failed to delete import: {str(e)}'}), 500


@import_bp.route('/staging/<int:doc_id>/reprocess', methods=['POST'])
@jwt_required()
def reprocess_document(doc_id):
    """Reprocess an existing import document to extract items"""
    try:
        doc = ImportDocument.query.get_or_404(doc_id)
        
        # Delete existing items
        ImportItem.query.filter_by(document_id=doc_id).delete()
        
        # Since we don't have the original file, we can't reprocess
        # This would need to be enhanced to store the original file
        return jsonify({'error': 'Reprocessing requires the original file to be stored'}), 400
        
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error reprocessing document {doc_id}: {str(e)}")
        return jsonify({'error': f'Failed to reprocess document: {str(e)}'}), 500


@import_bp.route('/staging/<int:doc_id>/reject', methods=['POST'])
@jwt_required()
def reject_import(doc_id):
    """Reject an import document"""
    try:
        doc = ImportDocument.query.get_or_404(doc_id)
        doc.status = 'rejected'
        db.session.commit()
        current_app.logger.info(f"Import document {doc_id} rejected")
        return jsonify({'message': 'Import rejected successfully'}), 200
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error rejecting import {doc_id}: {str(e)}")
        return jsonify({'error': 'Failed to reject import'}), 500
