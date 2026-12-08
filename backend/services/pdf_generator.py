import logging
from flask import current_app, has_app_context
import re
import os
import base64
import mimetypes
import io
import json
import traceback
import tempfile
import shutil
import subprocess
import http.client
import ssl
from urllib.parse import urljoin, urlsplit
import socket
from datetime import datetime
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
import bleach
from bleach.css_sanitizer import CSSSanitizer
import mistune
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.utils import ImageReader
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle, Image, ImageAndFlowables, NextPageTemplate, Flowable
from reportlab.platypus.flowables import AnchorFlowable
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY, TA_RIGHT
from reportlab.platypus.doctemplate import PageTemplate, BaseDocTemplate
from reportlab.platypus.frames import Frame
from reportlab.pdfgen import canvas
from backend.pdf_config import PDFConfig, CorporateConfig, AcademicConfig, CompactConfig, OrganizationConfig
from backend.utils.storage import resolve_local_storage_root
from backend.utils.url_security import resolve_public_http_url
from backend.utils.image_registry import normalize_stale_temp_image_refs_in_tree
from .export_branding import (
    DEFAULT_PDF_COVER_LOGO_PLACEMENT,
    NO_COVER_BACKGROUND_SENTINEL,
    get_export_branding_settings,
    resolve_brand_asset_path,
)



def _color_hex(color) -> str:
    """Convert a ReportLab Color to a CSS hex string for use in Paragraph XML link tags."""
    try:
        r = int(color.red * 255)
        g = int(color.green * 255)
        b = int(color.blue * 255)
        return f'#{r:02x}{g:02x}{b:02x}'
    except Exception:
        return '#000000'


def _collect_topic_anchors(nodes):
    """Map topic IDs to the publication-node anchors used in the PDF."""
    anchors = {}
    for node in nodes:
        topic_id = node.get('topic_id')
        node_id = node.get('id')
        if topic_id is not None and node_id is not None:
            anchors[str(topic_id)] = f'node_{node_id}'
        anchors.update(_collect_topic_anchors(node.get('children') or []))
    return anchors


def _format_pdf_links(text, topic_anchors):
    def pdf_href(href):
        href = unescape(href).strip()
        try:
            parsed = urlsplit(href)
        except ValueError:
            return None
        if not parsed.scheme and not parsed.netloc:
            topic_match = re.fullmatch(
                r'/topics/(\d+)/edit/?',
                parsed.path,
                re.IGNORECASE,
            )
            if topic_match and topic_anchors:
                anchor = topic_anchors.get(topic_match.group(1))
                if anchor:
                    return f'#{anchor}'
        if parsed.scheme in ('http', 'https') and parsed.hostname:
            return escape(href, quote=True).replace('*', '&#42;').replace('`', '&#96;')
        return None

    def replace_html_link(match):
        href_match = re.search(
            r'\bhref\s*=\s*(["\'])(.*?)\1',
            match.group('attrs'),
            re.IGNORECASE | re.DOTALL,
        )
        if not href_match:
            return match.group(0)

        href = pdf_href(href_match.group(2))
        if not href:
            return match.group(0)
        return f'<link href="{href}">{match.group("content")}</link>'

    text = re.sub(
        r'<a\b(?P<attrs>[^>]*)>(?P<content>.*?)</a\s*>',
        replace_html_link,
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )

    def replace_markdown_link(match):
        href = pdf_href(match.group(2))
        if not href:
            return match.group(0)
        return f'<link href="{href}">{match.group(1)}</link>'

    return re.sub(
        r'(?<!!)\[([^\]]+)\]\(([^)]+)\)',
        replace_markdown_link,
        text,
    )


def _preserve_html_block_breaks(text: str) -> str:
    """Keep visual HTML block boundaries as ReportLab line breaks."""
    block_tags = r'div|section|article|header|footer|aside|main|figure|figcaption|blockquote'
    text = re.sub(
        rf'</\s*(?:{block_tags})\s*>',
        '<br/>',
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf'<\s*(?:{block_tags})\b[^>]*>',
        '',
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r'(?:<br\s*/?>\s*)+$', '', text, flags=re.IGNORECASE)


# ReportLab-safe text sanitization: strip unsupported tags and fix entities
class _NoImageMarkupParser(HTMLParser):
    allowed_tags = {
        'b': 'b',
        'strong': 'b',
        'i': 'i',
        'em': 'i',
        'u': 'u',
        'sub': 'sub',
        'sup': 'sup',
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.open_tags = []
        self.ignored_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.ignored_depth:
            if tag in {'script', 'style'}:
                self.ignored_depth += 1
            return
        if tag in {'script', 'style'}:
            self.ignored_depth = 1
            return
        if tag == 'img':
            return
        if tag == 'br':
            self.parts.append('<br/>')
            return
        mapped_tag = self.allowed_tags.get(tag)
        if mapped_tag:
            self.parts.append(f'<{mapped_tag}>')
            self.open_tags.append(mapped_tag)

    def handle_startendtag(self, tag, attrs):
        if tag.lower() == 'br':
            self.handle_starttag('br', attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.ignored_depth:
            if tag in {'script', 'style'}:
                self.ignored_depth -= 1
            return
        mapped_tag = self.allowed_tags.get(tag)
        if not mapped_tag or mapped_tag not in self.open_tags:
            return
        while self.open_tags:
            open_tag = self.open_tags.pop()
            self.parts.append(f'</{open_tag}>')
            if open_tag == mapped_tag:
                break

    def handle_data(self, data):
        if not self.ignored_depth:
            self.parts.append(escape(data, quote=False))

    def get_markup(self):
        while self.open_tags:
            self.parts.append(f'</{self.open_tags.pop()}>')
        return ''.join(self.parts)


def _pdf_strip_images(s: str) -> str:
    parser = _NoImageMarkupParser()
    parser.feed(s)
    parser.close()
    return parser.get_markup()


def _pdf_sanitize_text(s: str, *, strip_images: bool = False) -> str:
    if not s:
        return ''
    if strip_images:
        return _pdf_strip_images(s).strip()
    # Normalize line endings and non-breaking spaces
    s = s.replace('\r\n', '\n').replace('\r', '\n').replace('\u00A0', ' ')
    s = _preserve_html_block_breaks(s)
    # Remove soft hyphen characters which can break tag parsing
    try:
        s = s.replace('\u00AD', '')
    except Exception:
        pass
    # Remove script/style tags entirely
    s = re.sub(r'<\s*(script|style)[^>]*>.*?<\s*/\s*\1\s*>', '', s, flags=re.IGNORECASE|re.DOTALL)
    if strip_images:
        s = re.sub(r'<\s*img\b[^>]*>', '', s, flags=re.IGNORECASE | re.DOTALL)
    # Normalize <br> HTML tags to XHTML self-closing form required by ReportLab's XML parser
    s = re.sub(r'<br\s*/?>', '<br/>', s, flags=re.IGNORECASE)
    # Replace unsupported tags with their inner text (expanded list)
    # Note: ul/ol/li are intentionally excluded here — they are handled by
    # convert_markdown_to_pdf_paragraphs which converts them to markdown bullets/numbers.
    s = re.sub(
        r'</?(div|span|section|article|header|footer|aside|main'
        r'|table|thead|tbody|tfoot|tr|th|td|caption'
        r'|figure|figcaption|blockquote|hr)[^>]*>',
        '', s, flags=re.IGNORECASE
    )
    # Remove onclick/href/js URLs that ReportLab can't handle
    s = re.sub(r'href\s*=\s*"javascript:[^"]*"', '', s, flags=re.IGNORECASE)
    # Escape stray ampersands
    s = re.sub(r'&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9A-Fa-f]+;)', '&amp;', s)
    # Fix common mis-nested bold/italic tags (e.g., <b><i>..</b></i> -> <b><i>..</i></b>)
    # Apply a few passes to catch nested occurrences
    for _ in range(2):
        s = re.sub(r'<b>\s*<i>(.*?)</b>\s*</i>', r'<b><i>\1</i></b>', s, flags=re.DOTALL | re.IGNORECASE)
        s = re.sub(r'<i>\s*<b>(.*?)</i>\s*</b>', r'<i><b>\1</b></i>', s, flags=re.DOTALL | re.IGNORECASE)
    # Remove Pandoc-style attribute blocks like {width=".." height=".."}
    s = re.sub(r'\{\s*(?:width|height|style|class)\s*=\s*"[^"]*"[^}]*\}', '', s)
    return s.strip()


def _format_inline_markdown_for_pdf(text: str) -> str:
    """Convert basic inline markdown syntax to ReportLab-compatible inline tags."""
    if not text:
        return ''
    formatted = str(text)
    formatted = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', formatted)
    formatted = re.sub(r'\*(.*?)\*', r'<i>\1</i>', formatted)
    formatted = re.sub(r'`(.*?)`', r'<font face="Courier">\1</font>', formatted)
    return formatted


def _pdf_debug(message: str) -> None:
    """Log PDF diagnostics without assuming a Flask app context exists."""
    if has_app_context():
        current_app.logger.debug(message)
        return
    logging.getLogger(__name__).debug(message)


def _pdf_warning(message: str) -> None:
    """Log actionable PDF failures at the application's normal production level."""
    if has_app_context():
        current_app.logger.warning(message)
        return
    logging.getLogger(__name__).warning(message)


def _describe_pdf_image_source(src: str) -> str:
    """Describe an image source without logging URL secrets or data payloads."""
    source = (src or '').strip()
    if not source:
        return '<empty>'
    if source.lower().startswith('data:'):
        media_type = source[5:].split(';', 1)[0].split(',', 1)[0]
        return f'{media_type} data URL ({len(source)} chars)'

    parsed = urlsplit(source)
    if parsed.scheme in ('http', 'https'):
        host = parsed.netloc.rsplit('@', 1)[-1]
        return f'{parsed.scheme}://{host}/{Path(parsed.path).name}'[:300]
    path = parsed.path or source.split('?', 1)[0].split('#', 1)[0]
    return Path(path).name[:200] or '<unknown>'

class _OverlayImageFlowable(Flowable):
    """Draw an image first and a paragraph over it at the same coordinates."""

    def __init__(
        self,
        image,
        paragraph,
        width,
        height,
        padding=8,
        image_on_top=False,
        image_opacity=1,
        image_alignment='left',
    ):
        super().__init__()
        self.image = image
        self.paragraph = paragraph
        self.image_width = width
        self.image_height = height
        self.padding = padding
        self.image_on_top = image_on_top
        self.image_opacity = max(0, min(1, image_opacity))
        self.image_alignment = image_alignment

    def wrap(self, available_width, available_height):
        self.width = available_width
        text_width = max(1, self.width - (self.padding * 2))
        self.text_width_used, self.text_height = self.paragraph.wrap(
            text_width, available_height
        )
        self.height = max(self.image_height, self.text_height + (self.padding * 2))
        return self.width, self.height

    def split(self, available_width, available_height):
        if self.image_height > available_height:
            return []
        text_width = max(1, available_width - (self.padding * 2))
        parts = self.paragraph.split(text_width, available_height - (self.padding * 2))
        if len(parts) < 2:
            return []
        return [
            _OverlayImageFlowable(
                self.image if index == 0 else None,
                part,
                self.image_width,
                self.image_height if index == 0 else 0,
                padding=self.padding,
                image_on_top=self.image_on_top,
                image_opacity=self.image_opacity,
                image_alignment=self.image_alignment,
            )
            for index, part in enumerate(parts)
        ]

    def draw(self):
        text_y = max(self.padding, self.height - self.padding - self.text_height)
        if not self.image_on_top:
            self._draw_image()
            self.paragraph.drawOn(self.canv, self.padding, text_y)
        else:
            self.paragraph.drawOn(self.canv, self.padding, text_y)
            self._draw_image()

    def _draw_image(self):
        if self.image is None:
            return
        image_x = {
            'left': 0,
            'center': (self.width - self.image_width) / 2,
            'right': self.width - self.image_width,
        }.get(self.image_alignment, 0)
        if self.image_opacity >= 1:
            self.image.drawOn(self.canv, image_x, self.height - self.image_height)
            return

        self.canv.saveState()
        try:
            self.canv.setFillAlpha(self.image_opacity)
            self.image.drawOn(self.canv, image_x, self.height - self.image_height)
        finally:
            self.canv.restoreState()


def _encode_pdf_layout_marker(payload):
    return '__PDF_LAYOUT_IMG__:' + base64.urlsafe_b64encode(
        json.dumps(payload, separators=(',', ':')).encode('utf-8')
    ).decode('ascii')


def _decode_pdf_layout_marker(marker):
    try:
        encoded = marker.split(':', 1)[1]
        return json.loads(base64.urlsafe_b64decode(encoded).decode('utf-8'))
    except (IndexError, ValueError, TypeError, json.JSONDecodeError):
        return None


def _is_safe_pdf_resolved_image(source, temp_dir):
    if not isinstance(source, str) or not os.path.isabs(source):
        return False
    path = os.path.realpath(source)
    if not os.path.isfile(path):
        return False
    if temp_dir:
        real_temp_dir = os.path.realpath(temp_dir)
        try:
            if os.path.commonpath([real_temp_dir, path]) == real_temp_dir:
                return True
        except ValueError:
            return False
    return _resolve_local_image_path_for_pdf(path) == path


def _collect_overlay_paragraphs(paragraphs, start_index):
    overlay_paragraphs = []
    while start_index < len(paragraphs):
        paragraph = paragraphs[start_index].strip()
        indented = re.fullmatch(
            r'__PDF_INDENT__\d+(?:\.\d+)?__:(.*)',
            paragraph,
            re.DOTALL,
        )
        if indented:
            paragraph = indented.group(1).strip()
        if (
            not paragraph
            or paragraph.startswith('__')
            or paragraph.startswith('<font face="Helvetica-Bold"')
        ):
            break
        overlay_paragraphs.append(paragraph)
        start_index += 1

    return '<br/><br/>'.join(overlay_paragraphs), start_index


def _resolve_pdf_renderable_image_path(image_path: str, temp_dir: str | None = None) -> str:
    """Return a filesystem path that ReportLab can draw for PDF exports.

    Uploads may be SVGs, but ReportLab cannot render SVG directly. Convert SVGs
    to a temporary PNG on demand and return the converted path; PNG/JPG/GIF
    files pass through unchanged.
    """
    candidate = (image_path or '').strip()
    if not candidate:
        return ''

    resolved = resolve_brand_asset_path(candidate, '')
    if resolved:
        candidate = resolved

    if not os.path.exists(candidate):
        return candidate

    ext = os.path.splitext(candidate)[1].lower()
    if ext != '.svg':
        return candidate
    if not _is_self_contained_svg(candidate):
        _pdf_debug("Rejected SVG with external resource references")
        return ''

    base_name = os.path.splitext(os.path.basename(candidate))[0] or 'brand_logo'
    conversion_dir = temp_dir or tempfile.mkdtemp(prefix='sd_svg_pdf_')
    os.makedirs(conversion_dir, exist_ok=True)
    png_fd, png_path = tempfile.mkstemp(
        prefix=f'{base_name}_', suffix='.png', dir=conversion_dir
    )
    os.close(png_fd)

    try:
        import cairosvg
        cairosvg.svg2png(url=candidate, write_to=png_path, output_width=1200)
        if os.path.exists(png_path):
            return png_path
    except Exception as exc:
        _pdf_debug(f"SVG logo requested for PDF; cairosvg unavailable or failed: {exc}")

    fallback_commands = []
    for exe in ('rsvg-convert', 'convert', 'magick'):
        resolved_binary = shutil.which(exe)
        if resolved_binary:
            fallback_commands.append((exe, resolved_binary))

    for exe, resolved_binary in fallback_commands:
        try:
            if exe == 'rsvg-convert':
                cmd = [resolved_binary, candidate, '-o', png_path]
            elif exe == 'convert':
                cmd = [resolved_binary, candidate, '-resize', '1200x', png_path]
            else:
                cmd = [resolved_binary, candidate, png_path]

            completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if completed.returncode == 0 and os.path.exists(png_path):
                return png_path
        except Exception as exc:
            _pdf_debug(f"Warning: fallback SVG converter '{exe}' failed: {exc}")

    return candidate


def _is_self_contained_svg(path: str) -> bool:
    """Reject SVGs that can make secondary resource or file requests."""
    try:
        source = Path(path).read_text(encoding='utf-8')
        if '<!DOCTYPE' in source.upper() or '<!ENTITY' in source.upper():
            return False
        root = ET.fromstring(source)
    except (OSError, UnicodeError, ET.ParseError):
        return False

    blocked_tags = {'script', 'foreignobject'}

    def has_external_css_url(value):
        for match in re.finditer(
            r'url\(\s*(?:["\']([^"\']*)["\']|([^\'")]*))\s*\)',
            str(value),
            re.IGNORECASE,
        ):
            target = (match.group(1) or match.group(2) or '').strip()
            if target and not target.startswith('#'):
                return True
        return False

    for element in root.iter():
        tag = element.tag.rsplit('}', 1)[-1].lower()
        if tag in blocked_tags:
            return False
        for attribute, value in element.attrib.items():
            attribute_name = attribute.rsplit('}', 1)[-1].lower()
            text = str(value).strip()
            if attribute_name in {'href', 'src'} and text and not text.startswith('#'):
                return False
            if has_external_css_url(text):
                return False
        if tag == 'style':
            css = element.text or ''
            if '@import' in css.lower() or has_external_css_url(css):
                return False
    return True


def _resolve_local_image_path_for_pdf(src: str) -> str:
    """Resolve a web/relative image path to an absolute local file path for PDF embedding."""
    if not src:
        return ''

    source = src.strip()
    if not source:
        return ''

    # Non-local sources are handled elsewhere
    if source.startswith(('http://', 'https://', 'data:')):
        return ''

    normalized = source.replace('\\', '/')
    if normalized.startswith('images/') and not normalized.startswith('/images/'):
        normalized = '/' + normalized

    if normalized.startswith('/images/'):
        rel_path = normalized[len('/images/'):]
    elif normalized.startswith('/static/images/'):
        rel_path = normalized[len('/static/images/'):]
    elif normalized.startswith('static/images/'):
        rel_path = normalized[len('static/images/'):]
    else:
        rel_path = normalized.lstrip('/')

    candidate_roots = []
    configured_root = (os.environ.get('IMAGE_STORAGE_ROOT') or '').strip()
    if configured_root:
        candidate_roots.append(configured_root)
    configured_branding_root = (os.environ.get('EXPORT_BRANDING_ASSETS_DIR') or '').strip()
    if configured_branding_root:
        candidate_roots.append(configured_branding_root)
    candidate_roots.append(resolve_local_storage_root())
    candidate_roots.append('/app/data/images')

    try:
        static_root = os.path.join(current_app.root_path, 'static')
        candidate_roots.extend([
            os.path.join(static_root, 'images'),
            os.path.join(static_root, 'backgrounds'),
        ])
        if getattr(current_app, 'static_folder', None):
            candidate_roots.append(current_app.static_folder)
    except Exception:
        pass

    try:
        root_dir = Path(__file__).resolve().parents[2]
        candidate_roots.extend([
            str(root_dir / 'frontend' / 'dist' / 'images'),
            str(root_dir / 'frontend' / 'public' / 'images'),
            str(root_dir / 'backend' / 'static' / 'images'),
            str(root_dir / 'backend' / 'static' / 'backgrounds'),
        ])
    except Exception:
        pass

    absolute_source = os.path.realpath(source) if os.path.isabs(source) else ''
    for root in candidate_roots:
        if not root:
            continue
        real_root = os.path.realpath(root)
        candidates = [os.path.join(real_root, rel_path)]
        if absolute_source:
            candidates.insert(0, absolute_source)
        for candidate in candidates:
            real_candidate = os.path.realpath(candidate)
            try:
                inside_root = os.path.commonpath([real_root, real_candidate]) == real_root
            except ValueError:
                inside_root = False
            if inside_root and os.path.isfile(real_candidate):
                return real_candidate

    return ''


def _get_import_image_for_pdf(src: str):
    match = re.match(r'^/images/imports/(\d+)/([^/?#]+)(?:[?#].*)?$', (src or '').strip())
    if not match:
        return None

    try:
        from backend.models import ImportImage
        return ImportImage.query.filter_by(
            document_id=int(match.group(1)),
            filename=match.group(2),
        ).first()
    except Exception as exc:
        _pdf_debug(f"Could not look up imported PDF image {src}: {exc}")
        return None


def _resolve_registered_import_image_for_pdf(image_record, temp_dir: str | None) -> str:
    configured_root = (os.environ.get('IMAGE_STORAGE_ROOT') or '').strip()
    roots = [root for root in (
        configured_root,
        resolve_local_storage_root(),
        '/app/data/images',
    ) if root]
    if has_app_context():
        roots.append(os.path.join(current_app.root_path, 'static', 'images'))

    remote_urls = []
    for value in (image_record.backend_path, image_record.frontend_path, image_record.public_url):
        path = (value or '').strip()
        if not path:
            continue
        if path.startswith(('http://', 'https://')):
            remote_urls.append(path)
            continue
        if os.path.isabs(path) and os.path.isfile(path):
            return path

        normalized = path.replace('\\', '/').lstrip('/')
        relative_paths = [normalized]
        if normalized.startswith('images/'):
            relative_paths.append(normalized[len('images/'):])
        for root in roots:
            for relative_path in relative_paths:
                candidate = os.path.join(root, relative_path)
                if os.path.isfile(candidate):
                    return candidate

    if temp_dir:
        backend_path = (getattr(image_record, 'backend_path', '') or '').strip()
        if backend_path:
            try:
                from backend.utils.storage import get_storage_backend
                image_data = get_storage_backend().read_file(backend_path)
                if image_data:
                    filename = getattr(image_record, 'filename', '') or backend_path
                    extension = os.path.splitext(filename)[1]
                    if not extension:
                        extension = mimetypes.guess_extension(
                            getattr(image_record, 'mime_type', '') or ''
                        ) or '.img'
                    os.makedirs(temp_dir, exist_ok=True)
                    file_descriptor, image_path = tempfile.mkstemp(
                        prefix='sd_import_pdf_', suffix=extension, dir=temp_dir
                    )
                    with os.fdopen(file_descriptor, 'wb') as image_file:
                        image_file.write(image_data)
                    return image_path
            except Exception as exc:
                _pdf_debug(f"Could not read registered image from storage: {exc}")

        for url in remote_urls:
            downloaded = _download_image_for_pdf(url, temp_dir)
            if downloaded:
                return downloaded
    return ''


def _resolve_pdf_image_source(src: str, temp_dir: str | None) -> str:
    source = (src or '').strip()
    if source.lower().startswith('data:image/'):
        if not temp_dir:
            return ''
        try:
            header, payload = source[5:].split(',', 1)
            mime_type, *parameters = header.split(';')
            if not mime_type.lower().startswith('image/'):
                return ''
            if any(parameter.lower() == 'base64' for parameter in parameters):
                image_bytes = base64.b64decode(payload, validate=True)
            else:
                from urllib.parse import unquote_to_bytes
                image_bytes = unquote_to_bytes(payload)
            extension = {
                'image/jpeg': '.jpg',
                'image/svg+xml': '.svg',
            }.get(mime_type.lower(), mimetypes.guess_extension(mime_type) or '.img')
            file_descriptor, image_path = tempfile.mkstemp(
                prefix='sd_pdf_embedded_', suffix=extension, dir=temp_dir
            )
            with os.fdopen(file_descriptor, 'wb') as image_file:
                image_file.write(image_bytes)
            return image_path
        except (ValueError, OSError):
            return ''

    if source.startswith(('http://', 'https://')):
        parsed_source = urlsplit(source)
        if parsed_source.path.startswith(('/images/', '/static/images/')):
            local_path = _resolve_local_image_path_for_pdf(parsed_source.path)
            if local_path:
                return local_path

            image_record = _get_import_image_for_pdf(parsed_source.path)
            if image_record:
                registered_path = _resolve_registered_import_image_for_pdf(image_record, temp_dir)
                if registered_path:
                    return registered_path
        return _download_image_for_pdf(source, temp_dir) if temp_dir else ''

    local_path = _resolve_local_image_path_for_pdf(source)
    if local_path:
        return local_path

    image_record = _get_import_image_for_pdf(source)
    if image_record:
        registered_path = _resolve_registered_import_image_for_pdf(image_record, temp_dir)
        if registered_path:
            return registered_path

    # Legacy pandoc references may retain only a media basename. Restrict this
    # fallback to the PDF's private temp directory.
    if temp_dir:
        basename = os.path.basename(source)
        try:
            real_temp_dir = os.path.realpath(temp_dir)
            for match in Path(real_temp_dir).rglob(basename):
                real_match = os.path.realpath(str(match))
                if real_match.startswith(real_temp_dir + os.sep) and match.is_file():
                    return real_match
        except (OSError, PermissionError):
            pass

    # Match the KB export fallback for legacy Pandoc media paths that only
    # resolve by basename in the stored image directories.
    embedded_source = convert_image_to_base64(source)
    if embedded_source.startswith('data:image/') and embedded_source != source:
        return _resolve_pdf_image_source(embedded_source, temp_dir)

    return ''


def _is_markdown_table_separator(line: str) -> bool:
    """Return True when *line* looks like a markdown table separator row."""
    if not line:
        return False
    candidate = line.strip()
    if '|' not in candidate:
        return False
    # Examples: | --- | :---: | ---: |
    return bool(re.match(r'^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$', candidate))


def _split_markdown_table_row(line: str):
    """Split a markdown table row into cell values."""
    if line is None:
        return []
    row = line.strip()
    if row.startswith('|'):
        row = row[1:]
    if row.endswith('|'):
        row = row[:-1]
    cells = [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', row)]
    return cells


def _consume_markdown_table(lines, start_index):
    """Parse a markdown table block from *lines* starting at *start_index*.

    Returns (table_rows, next_index).
    table_rows is None when no table starts at start_index.
    """
    if start_index + 1 >= len(lines):
        return None, start_index

    header_line = lines[start_index].strip()
    separator_line = lines[start_index + 1].strip()
    if '|' not in header_line or not _is_markdown_table_separator(separator_line):
        return None, start_index

    header_cells = _split_markdown_table_row(header_line)
    if not header_cells:
        return None, start_index

    table_rows = [header_cells]
    i = start_index + 2
    while i < len(lines):
        row_line = lines[i]
        stripped = row_line.strip()
        if not stripped or '|' not in stripped:
            break
        if _is_markdown_table_separator(stripped):
            i += 1
            continue
        row_cells = _split_markdown_table_row(stripped)
        if not row_cells:
            break
        # Normalize row width to match header width
        if len(row_cells) < len(header_cells):
            row_cells += [''] * (len(header_cells) - len(row_cells))
        elif len(row_cells) > len(header_cells):
            row_cells = row_cells[:len(header_cells)]
        table_rows.append(row_cells)
        i += 1

    return table_rows, i


_COVER_LOGO_INSET = 0.25 * inch
_COVER_LOGO_WIDTH = 2 * inch
_COVER_LOGO_HEIGHT = _COVER_LOGO_WIDTH / 1.77


def _draw_cover_logo(canvas, pagesize, branding, footer_text_y):
    try:
        logo_path = _resolve_pdf_renderable_image_path(branding.get('pdf_title_logo', ''))
        if not logo_path or not os.path.exists(logo_path):
            return

        vertical, horizontal = branding.get('pdf_cover_logo_placement', DEFAULT_PDF_COVER_LOGO_PLACEMENT).split('-')
        page_width, page_height = pagesize
        x = {
            'left': _COVER_LOGO_INSET,
            'center': (page_width - _COVER_LOGO_WIDTH) / 2,
            'right': page_width - _COVER_LOGO_INSET - _COVER_LOGO_WIDTH,
        }[horizontal]
        y = _COVER_LOGO_INSET
        if vertical == 'top':
            y = page_height - _COVER_LOGO_INSET - _COVER_LOGO_HEIGHT
        elif horizontal != 'left':
            # Clear the centered brand name and right-aligned form details.
            y = footer_text_y + 10

        canvas.drawImage(
            logo_path, x, y, width=_COVER_LOGO_WIDTH, height=_COVER_LOGO_HEIGHT,
            preserveAspectRatio=True, mask='auto',
        )
    except (OSError, ValueError) as exc:
        _pdf_warning(f"Could not draw PDF cover logo: {exc}")


class BackgroundImageDocTemplate(BaseDocTemplate):
    """Custom document template that supports background images, headers and footers on pages"""
    
    def __init__(self, filename, background_image_path=None, publication=None, branding=None, **kwargs):
        BaseDocTemplate.__init__(self, filename, **kwargs)
        self.background_image_path = background_image_path
        self.publication = publication
        self.branding = branding or {}
        self.brand_name = self.branding.get('brand_name', 'StructuredDocs')
        self.page_count = 0  # Track page numbers across templates
        self.toc_start_page = 2  # TOC starts at page 2 (roman numerals)
        self.content_start_page = 1  # Content pages start after TOC
        
        # Position content much closer to header
        content_top_margin = 0.005 * inch  # Ultra-minimal top margin - reduced by ~24pts
        footer_space = 0.8 * inch  # Balanced footer space to prevent overlap without excessive gap
        content_height = self.height - content_top_margin - footer_space
        # Calculate Y position from bottom to position content from top
        content_y_from_bottom = self.bottomMargin + footer_space
        
        # Create frame for content with header and footer space reserved
        frame = Frame(
            self.leftMargin, content_y_from_bottom,
            self.width, content_height,
            id='normal'
        )
        
        # Create separate frame for title page with standard spacing
        title_content_top = 0.05 * inch  # Normal spacing for title page
        title_footer_space = 1.1 * inch  # Normal footer space for title page
        title_content_height = self.height - title_content_top - title_footer_space
        title_content_y = self.bottomMargin + title_footer_space
        
        title_frame = Frame(
            self.leftMargin, title_content_y,
            self.width, title_content_height,
            id='title'
        )

        # Create page templates
        title_template = PageTemplate(
            id='title_page',
            frames=[title_frame],
            onPage=self.add_title_page_with_footer
        )
        
        toc_template = PageTemplate(
            id='toc_page',
            frames=[frame],
            onPage=self.add_toc_page_with_footer
        )
        
        normal_template = PageTemplate(
            id='normal_page', 
            frames=[frame],
            onPage=self.add_normal_page_with_footer
        )
        
        self.addPageTemplates([title_template, toc_template, normal_template])
    
    def add_title_page_with_footer(self, canvas, doc):
        """Add background image and footer to title page"""
        if self.background_image_path and os.path.exists(self.background_image_path):
            canvas.saveState()
            try:
                page_width, page_height = self.pagesize
                image = ImageReader(self.background_image_path)
                image_width, image_height = image.getSize()
                scale = max(page_width / image_width, page_height / image_height)
                width, height = image_width * scale, image_height * scale

                page_bounds = canvas.beginPath()
                page_bounds.rect(0, 0, page_width, page_height)
                canvas.clipPath(page_bounds, stroke=0, fill=0)
                canvas.drawImage(
                    image,
                    (page_width - width) / 2,
                    (page_height - height) / 2,
                    width=width,
                    height=height,
                    mask='auto'
                )
            except (OSError, ValueError) as exc:
                _pdf_warning(f"Could not draw PDF title-page background: {exc}")
            finally:
                canvas.restoreState()
        
        # Add title page footer
        self.add_title_footer(canvas, doc)
    
    def add_toc_page_with_footer(self, canvas, doc):
        """Add header and footer to TOC pages"""
        self.add_header(canvas, doc)
        self.add_toc_footer(canvas, doc)
    
    def add_normal_page_with_footer(self, canvas, doc):
        """Add header and footer to normal content pages"""
        self.add_header(canvas, doc)
        self.add_content_footer(canvas, doc)
    
    def add_title_footer(self, canvas, doc):
        """Add footer for title page with Organization logo"""
        try:
            canvas.saveState()
            page_width, _ = self.pagesize
            footer_text_y = _COVER_LOGO_INSET + _COVER_LOGO_HEIGHT - 32
            _draw_cover_logo(canvas, self.pagesize, self.branding, footer_text_y)

            canvas.setFont("Helvetica", 10)
            right_margin_x = page_width - 0.5 * inch  # Use 0.5" right margin
            
            # Top row: Organization name (centered) and form number (right)
            canvas.drawCentredString(page_width / 2, footer_text_y, self.brand_name)
            
            if self.publication is not None:
                form_number = getattr(self.publication, 'form_number', f"xx.{self.publication.id:04d}")
            else:
                form_number = "xx.0000"
            form_text = f"Form: {form_number}"
            text_width = canvas.stringWidth(form_text, "Helvetica", 10)
            canvas.drawString(right_margin_x - text_width, footer_text_y, form_text)
            
            # Bottom row: "Revised:" with date - right-aligned under form number
            revised_text = f"Revised: {datetime.now().strftime('%m/%d/%Y')}"
            revised_text_width = canvas.stringWidth(revised_text, "Helvetica", 10)
            canvas.drawString(right_margin_x - revised_text_width, footer_text_y - 15, revised_text)
            
            canvas.restoreState()
        except Exception as e:
            _pdf_debug(f"Warning: Could not add title footer: {e}")
    
    def add_toc_footer(self, canvas, doc):
        """Add footer for TOC pages with horizontal line"""
        try:
            canvas.saveState()
            page_width, page_height = self.pagesize
            
            # Keep the footer compact, but align the logo flush with the left margin.
            logo_x = self.leftMargin
            logo_y = 0.18 * inch
            logo_width = 1.2 * inch
            logo_height = 0.55 * inch
            
            # Footer text positioning - align with top of logo
            footer_text_y = logo_y + logo_height - 12

            # Horizontal line positioning - directly above the text (no gap)
            line_y = footer_text_y + 12
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(0.5)
            canvas.line(self.leftMargin, line_y, page_width - self.rightMargin, line_y)
            
            # Add Organization logo
            footer_logo_path = _resolve_pdf_renderable_image_path(
                self.branding.get('pdf_footer_logo', '')
            )
            if os.path.exists(footer_logo_path):
                try:
                    canvas.drawImage(
                        footer_logo_path,
                        logo_x, logo_y,
                        width=logo_width,
                        height=logo_height,
                        preserveAspectRatio=True,
                        mask='auto'  # Enable transparency support
                    )
                except:
                    _pdf_debug("Warning: Could not load footer logo")
            
            # Set font for footer text
            canvas.setFont("Helvetica", 9)
            footer_text_y = logo_y + logo_height - 12
            
            # Top row: Organization name (centered) and revision date (right)
            canvas.drawCentredString(page_width / 2, footer_text_y, self.brand_name)
            
            # Removed form_number, using revision date instead
            revised_text = f"Revised: {datetime.now().strftime('%m/%d/%y')}"
            right_margin_x = page_width - self.rightMargin
            text_width = canvas.stringWidth(revised_text, "Helvetica", 9)
            canvas.drawString(right_margin_x - text_width, footer_text_y, revised_text)
            
            # Bottom row: Page number in roman numerals (starts at ii) - anchored to the right margin
            roman_page = self.int_to_roman(doc.page)
            page_text = f"Page {roman_page}"
            page_text_width = canvas.stringWidth(page_text, "Helvetica", 9)
            canvas.drawString(page_width - self.rightMargin - page_text_width, footer_text_y - 12, page_text)
            
            canvas.restoreState()
        except Exception as e:
            _pdf_debug(f"Warning: Could not add TOC footer: {e}")

    def add_content_footer(self, canvas, doc):
        """Add footer for content pages with horizontal line"""
        try:
            canvas.saveState()
            page_width, page_height = self.pagesize
            
            # Align the footer logo flush with the left page margin.
            logo_x = self.leftMargin
            logo_y = 0.25 * inch - 6
            logo_width = 1.5 * inch
            logo_height = logo_width / 1.77
            
            # Footer text positioning - align with top of logo
            footer_text_y = logo_y + logo_height - 24  # Move down 24 pts from original
            
            # Horizontal line positioning - directly above the text (no gap)
            line_y = footer_text_y + 18  # Position line 18pt above text for more space
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(0.5)
            canvas.line(self.leftMargin, line_y, page_width - self.rightMargin, line_y)
            canvas.line(self.leftMargin, line_y, page_width - self.rightMargin, line_y)
            
            # Add organization logo
            footer_logo_path = _resolve_pdf_renderable_image_path(
                self.branding.get('pdf_footer_logo', '')
            )
            if os.path.exists(footer_logo_path):
                try:
                    canvas.drawImage(
                        footer_logo_path,
                        logo_x, logo_y,
                        width=logo_width,
                        height=logo_height,
                        preserveAspectRatio=True,
                        mask='auto'  # Enable transparency support
                    )
                except:
                    _pdf_debug("Warning: Could not load footer logo")
            
            # Set font for footer text
            canvas.setFont("Helvetica", 9)
            
            # Footer text positioning - below the horizontal line
            footer_text_y = logo_y + logo_height - 24  # Move down 24 pts from original
            
            # Top row: Organization name (centered) and revision date (right)
            canvas.drawCentredString(page_width / 2, footer_text_y, self.brand_name)
            
            # Removed form_number, using revision date instead
            revised_text = f"Revised: {datetime.now().strftime('%m/%d/%y')}"
            right_margin_x = page_width - self.rightMargin
            text_width = canvas.stringWidth(revised_text, "Helvetica", 9)
            canvas.drawString(right_margin_x - text_width, footer_text_y, revised_text)
            
            # Bottom row: Page number in Arabic numerals - right-aligned
            page_text = f"Page {doc.page}"
            page_text_width = canvas.stringWidth(page_text, "Helvetica", 9)
            canvas.drawString(right_margin_x - page_text_width, footer_text_y - 12, page_text)
            
            canvas.restoreState()
        except Exception as e:
            _pdf_debug(f"Warning: Could not add content footer: {e}")
            _pdf_debug(f"Warning: Could not add content footer: {e}")
    
    def int_to_roman(self, num):
        """Convert integer to roman numerals"""
        val = [1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1]
        syms = ["m", "cm", "d", "cd", "c", "xc", "l", "xl", "x", "ix", "v", "iv", "i"]
        roman_num = ''
        i = 0
        while num > 0:
            for _ in range(num // val[i]):
                roman_num += syms[i]
                num -= val[i]
            i += 1
        return roman_num
    
    def add_header(self, canvas, doc):
        """Add header with publication info and horizontal line"""
        if not self.publication:
            return
            
        try:
            # Save canvas state
            canvas.saveState()
            
            # Get page dimensions
            page_width, page_height = self.pagesize
            
            # Header positioning (right-aligned at right margin) - within the page bounds
            right_margin_x = page_width - self.rightMargin
            header_y = page_height - 0.5 * inch  # 0.5 inches from the top of the page
            
            # Set font for header text (0.9rem ≈ 9pt)
            canvas.setFont("Helvetica", 9)
            
            # Publication ID + Title (single line header)
            form_number = getattr(self.publication, 'form_number', f"PUB-{self.publication.id}")
            collection_name = self.publication.title or "Unknown Collection"
            header_line = f"{form_number}, {collection_name}"
            text_width = canvas.stringWidth(header_line, "Helvetica", 9)
            canvas.drawString(right_margin_x - text_width, header_y, header_line)
            
            # Horizontal line from left margin to right margin (closer to text)
            line_y = header_y - 4  # Reduced space - closer to the text
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(0.5)
            canvas.line(self.leftMargin, line_y, right_margin_x, line_y)
            
            # Restore canvas state
            canvas.restoreState()
            
        except Exception as e:
            _pdf_debug(f"Warning: Could not add header: {e}")


class HeaderDocTemplate(BaseDocTemplate):
    """Document template with headers and footers for PDF documents without background images"""
    
    def __init__(self, filename, publication=None, branding=None, **kwargs):
        BaseDocTemplate.__init__(self, filename, **kwargs)
        self.publication = publication
        self.branding = branding or {}
        self.brand_name = self.branding.get('brand_name', 'StructuredDocs')
        self.page_count = 0  # Track page numbers across templates
        self.toc_start_page = 2  # TOC starts at page 2 (roman numerals)
        self.content_start_page = 1  # Content pages start after TOC
        
        # Position content much closer to header
        content_top_margin = 0.005 * inch  # Ultra-minimal top margin - reduced by ~24pts
        footer_space = 0.8 * inch  # Balanced footer space to prevent overlap without excessive gap
        content_height = self.height - content_top_margin - footer_space
        # Calculate Y position from bottom to position content from top
        content_y_from_bottom = self.bottomMargin + footer_space
        
        # Create frame for content with header and footer space reserved
        frame = Frame(
            self.leftMargin, content_y_from_bottom,
            self.width, content_height,
            id='normal'
        )
        
        # Create separate frame for title page with standard spacing
        title_content_top = 0.05 * inch  # Normal spacing for title page
        title_footer_space = 1.1 * inch  # Normal footer space for title page
        title_content_height = self.height - title_content_top - title_footer_space
        title_content_y = self.bottomMargin + title_footer_space
        
        title_frame = Frame(
            self.leftMargin, title_content_y,
            self.width, title_content_height,
            id='title'
        )

        # Create page templates
        title_template = PageTemplate(
            id='title_page',
            frames=[title_frame],
            onPage=self.add_title_page_with_footer
        )
        
        toc_template = PageTemplate(
            id='toc_page',
            frames=[frame],
            onPage=self.add_toc_page_with_footer
        )
        
        normal_template = PageTemplate(
            id='normal_page',
            frames=[frame],
            onPage=self.add_normal_page_with_footer
        )
        
        self.addPageTemplates([title_template, toc_template, normal_template])
    
    def add_title_page_with_footer(self, canvas, doc):
        """Add footer to title page (no header)"""
        self.add_title_footer(canvas, doc)
    
    def add_toc_page_with_footer(self, canvas, doc):
        """Add header and footer to TOC pages"""
        self.add_header(canvas, doc)
        self.add_toc_footer(canvas, doc)
    
    def add_normal_page_with_footer(self, canvas, doc):
        """Add header and footer to normal content pages"""
        self.add_header(canvas, doc)
        self.add_content_footer(canvas, doc)
    
    def add_title_footer(self, canvas, doc):
        """Add footer for title page with Organization logo"""
        try:
            canvas.saveState()
            page_width, _ = self.pagesize
            footer_text_y = _COVER_LOGO_INSET + _COVER_LOGO_HEIGHT - 26
            _draw_cover_logo(canvas, self.pagesize, self.branding, footer_text_y)

            canvas.setFont("Helvetica", 9)
            right_margin_x = page_width - 0.5 * inch  # Use 0.5" right margin
            
            # Top row: "StructuredDocs" (centered) and revision date (right)
            canvas.drawCentredString(page_width / 2, footer_text_y, self.brand_name)
            
            form_number = getattr(self.publication, 'form_number', f"xx.{self.publication.id if self.publication else '0000':04d}")
            form_text = f"Form: {form_number}"
            text_width = canvas.stringWidth(form_text, "Helvetica", 10)
            canvas.drawString(right_margin_x - text_width, footer_text_y, form_text)
            
            # Bottom row: "Revised:" with date - right-aligned under form number
            revised_text = f"Revised: {datetime.now().strftime('%m/%d/%Y')}"
            revised_text_width = canvas.stringWidth(revised_text, "Helvetica", 10)
            canvas.drawString(right_margin_x - revised_text_width, footer_text_y - 15, revised_text)
            
            canvas.restoreState()
        except Exception as e:
            _pdf_debug(f"Warning: Could not add title footer: {e}")
    
    def add_toc_footer(self, canvas, doc):
        """Add footer for TOC pages with horizontal line"""
        try:
            canvas.saveState()
            page_width, page_height = self.pagesize

            # Keep the footer compact while aligning the logo flush with the left margin.
            logo_x = self.leftMargin
            logo_y = 0.18 * inch
            logo_width = 1.2 * inch
            logo_height = 0.55 * inch

            footer_text_y = logo_y + logo_height - 12
            line_y = footer_text_y + 12
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(0.5)
            canvas.line(self.leftMargin, line_y, page_width - self.rightMargin, line_y)

            footer_logo_path = _resolve_pdf_renderable_image_path(
                self.branding.get('pdf_footer_logo', '')
            )
            if os.path.exists(footer_logo_path):
                try:
                    canvas.drawImage(
                        footer_logo_path,
                        logo_x, logo_y,
                        width=logo_width,
                        height=logo_height,
                        preserveAspectRatio=True,
                        mask='auto'
                    )
                except:
                    _pdf_debug("Warning: Could not load footer logo")

            canvas.setFont("Helvetica", 9)
            canvas.drawCentredString(page_width / 2, footer_text_y, self.brand_name)

            revised_text = f"Revised: {datetime.now().strftime('%m/%d/%y')}"
            right_margin_x = page_width - self.rightMargin
            text_width = canvas.stringWidth(revised_text, "Helvetica", 9)
            canvas.drawString(right_margin_x - text_width, footer_text_y, revised_text)

            roman_page = self.int_to_roman(doc.page)
            page_text = f"Page {roman_page}"
            page_text_width = canvas.stringWidth(page_text, "Helvetica", 9)
            canvas.drawString(page_width - self.rightMargin - page_text_width, footer_text_y - 12, page_text)

            canvas.restoreState()
        except Exception as e:
            _pdf_debug(f"Warning: Could not add TOC footer: {e}")

    def add_content_footer(self, canvas, doc):
        """Add footer for content pages with horizontal line"""
        try:
            canvas.saveState()
            page_width, page_height = self.pagesize

            # Keep the footer compact while aligning the logo flush with the left margin.
            logo_x = self.leftMargin
            logo_y = 0.18 * inch
            logo_width = 1.2 * inch
            logo_height = 0.55 * inch

            footer_text_y = logo_y + logo_height - 12
            line_y = footer_text_y + 12
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(0.5)
            canvas.line(self.leftMargin, line_y, page_width - self.rightMargin, line_y)

            footer_logo_path = _resolve_pdf_renderable_image_path(
                self.branding.get('pdf_footer_logo', '')
            )
            if os.path.exists(footer_logo_path):
                try:
                    canvas.drawImage(
                        footer_logo_path,
                        logo_x, logo_y,
                        width=logo_width,
                        height=logo_height,
                        preserveAspectRatio=True,
                        mask='auto'
                    )
                except:
                    _pdf_debug("Warning: Could not load footer logo")

            canvas.setFont("Helvetica", 9)
            canvas.drawCentredString(page_width / 2, footer_text_y, self.brand_name)

            revised_text = f"Revised: {datetime.now().strftime('%m/%d/%y')}"
            right_margin_x = page_width - self.rightMargin
            text_width = canvas.stringWidth(revised_text, "Helvetica", 9)
            canvas.drawString(right_margin_x - text_width, footer_text_y, revised_text)

            page_text = f"Page {doc.page}"
            page_text_width = canvas.stringWidth(page_text, "Helvetica", 9)
            canvas.drawString(page_width - self.rightMargin - page_text_width, footer_text_y - 12, page_text)

            canvas.restoreState()
        except Exception as e:
            _pdf_debug(f"Warning: Could not add content footer: {e}")
            _pdf_debug(f"Warning: Could not add content footer: {e}")
    
    def int_to_roman(self, num):
        """Convert integer to roman numerals"""
        val = [1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1]
        syms = ["m", "cm", "d", "cd", "c", "xc", "l", "xl", "x", "ix", "v", "iv", "i"]
        roman_num = ''
        i = 0
        while num > 0:
            for _ in range(num // val[i]):
                roman_num += syms[i]
                num -= val[i]
            i += 1
        return roman_num
    
    def add_header(self, canvas, doc):
        """Add header with publication info and horizontal line"""
        _pdf_debug("DEBUG: HeaderDocTemplate add_header called")
        if not self.publication:
            _pdf_debug("DEBUG: No publication object")
            return
        
        try:
            _pdf_debug(f"DEBUG: Adding header for publication: {self.publication.title}")
            # Save canvas state
            canvas.saveState()
            
            # Get page dimensions
            page_width, page_height = self.pagesize
            
            # Header positioning (right-aligned at right margin) - within the page bounds
            right_margin_x = page_width - self.rightMargin
            header_y = page_height - 0.5 * inch  # 0.5 inches from the top of the page
            
            # Set font for header text (0.9rem ≈ 9pt)
            canvas.setFont("Helvetica", 9)
            
            # Publication ID + Title (single line header)
            form_number = getattr(self.publication, 'form_number', f"PUB-{self.publication.id}")
            collection_name = self.publication.title or "Unknown Collection"
            header_line = f"{form_number}, {collection_name}"
            text_width = canvas.stringWidth(header_line, "Helvetica", 9)
            canvas.drawString(right_margin_x - text_width, header_y, header_line)
            
            # Horizontal line from left margin to right margin (closer to text)
            line_y = header_y - 4  # Reduced space - closer to the text
            canvas.setStrokeColor(colors.black)
            canvas.setLineWidth(0.5)
            canvas.line(self.leftMargin, line_y, right_margin_x, line_y)
            
            # Restore canvas state
            canvas.restoreState()
            _pdf_debug("DEBUG: Header drawing completed successfully")
            
        except Exception as e:
            _pdf_debug(f"WARNING: Could not add header: {e}")
            import traceback
            traceback.print_exc()


# Pass strict_slashes here so both /api/publications and /api/publications/ match

def generate_pdf(publication, tree, config_type='default', background_image_path=None):
    """Generate PDF document from publication tree with configurable formatting and optional background image"""
    normalize_stale_temp_image_refs_in_tree(tree)
    _pdf_temp_dir = tempfile.mkdtemp(prefix='sd_pdf_imgs_')
    topic_anchors = _collect_topic_anchors(tree)

    # Ensure config_type is always defined
    if not config_type:
        config_type = 'default'

    template_name = getattr(publication, 'branding_template_name', '') or ''
    branding = get_export_branding_settings(template_name) if template_name else get_export_branding_settings()

    # Select configuration based on type
    if config_type == 'corporate':
        config = CorporateConfig
    elif config_type == 'academic':
        config = AcademicConfig
    elif config_type == 'compact':
        config = CompactConfig
    elif config_type == 'organization':
        config = OrganizationConfig
    else:
        config = PDFConfig

    # If no background image is specified, use the default SC Cover Background.png
    if not background_image_path:
        cover_setting = (branding.get('pdf_cover_background', '') or '').strip()
        if cover_setting == NO_COVER_BACKGROUND_SENTINEL:
            current_app.logger.debug("DEBUG: Cover background disabled by admin setting")
        else:
            default_bg_path = resolve_brand_asset_path(
                cover_setting,
                'SC Cover Background.png'
            )
            if default_bg_path and os.path.exists(default_bg_path):
                background_image_path = default_bg_path
                current_app.logger.debug("Using default PDF background image")

    def _make_doc(buf):
        """Create a fresh doc template writing to the given buffer."""
        if background_image_path and os.path.exists(background_image_path):
            current_app.logger.debug("DEBUG: Using BackgroundImageDocTemplate")
            return BackgroundImageDocTemplate(
                buf,
                background_image_path=background_image_path,
                publication=publication,
                branding=branding,
                pagesize=config.PAGE_SIZE,
                rightMargin=config.MARGINS['right'],
                leftMargin=config.MARGINS['left'],
                topMargin=config.MARGINS['top'],
                bottomMargin=config.MARGINS['bottom']
            )
        else:
            current_app.logger.debug("DEBUG: Using HeaderDocTemplate")
            return HeaderDocTemplate(
                buf,
                publication=publication,
                branding=branding,
                pagesize=config.PAGE_SIZE,
                rightMargin=config.MARGINS['right'],
                leftMargin=config.MARGINS['left'],
                topMargin=config.MARGINS['top'],
                bottomMargin=config.MARGINS['bottom']
            )

    base_styles = config.get_base_styles()

    def _make_story(anchor_pages, doc):
        """Build and return the complete story list.

        anchor_pages: dict mapping anchor_id → actual page number collected from a
        prior dry-run build.  Pass an empty dict on the first (measurement) pass.
        """
        story = []
        content_frame = next(
            template.frames[0]
            for template in doc.pageTemplates
            if template.id == 'normal_page'
        )

        def fit_image(width, height, bottom_padding=0):
            scale = min(
                1,
                content_frame._aW / width,
                (content_frame._aH - bottom_padding) / height,
            )
            return width * scale, height * scale
    
        story.append(NextPageTemplate('title_page'))
        # Create styles using configuration
        title_style = config.create_title_style(base_styles)
        subtitle_style = config.create_subtitle_style(base_styles)
    
        center_cover_text = branding.get('pdf_cover_text_alignment') == 'center'
        cover_text_style = {
            'alignment': TA_CENTER if center_cover_text else TA_RIGHT,
            'leftIndent': 0,
            'rightIndent': 0 if center_cover_text else -0.5 * inch,
        }
        enhanced_title_style = ParagraphStyle('EnhancedTitle', parent=title_style, **cover_text_style)
        enhanced_subtitle_style = ParagraphStyle('EnhancedSubtitle', parent=subtitle_style, **cover_text_style)
        if isinstance(doc, BackgroundImageDocTemplate):
            enhanced_title_style.textColor = colors.white
            enhanced_title_style.fontSize = title_style.fontSize + 4
            enhanced_title_style.leading = title_style.fontSize + 8
            enhanced_subtitle_style.textColor = colors.white
            enhanced_subtitle_style.fontSize = subtitle_style.fontSize + 3

        cover_text_color = branding.get('pdf_cover_text_color')
        if cover_text_color:
            custom_color = colors.HexColor(cover_text_color)
            enhanced_title_style.textColor = custom_color
            enhanced_subtitle_style.textColor = custom_color

        cover_text = [Paragraph(escape(publication.title), enhanced_title_style)]
        if publication.description:
            cover_text.append(Paragraph(
                escape(publication.description),
                enhanced_subtitle_style,
            ))

        cover_offset = 84
        if branding.get('pdf_cover_text_vertical_alignment') == 'center':
            title_frame = next(
                template.frames[0] for template in doc.pageTemplates if template.id == 'title_page'
            )
            block_height = sum(p.wrap(title_frame._aW, title_frame._aH)[1] for p in cover_text)
            if len(cover_text) == 2:
                gap = (cover_text[0].getSpaceAfter(), cover_text[1].getSpaceBefore())
                block_height += max(gap) if title_frame._oASpace else sum(gap)
            # Center on the physical page, but keep the block within the cover frame if it fits.
            frame_top = title_frame._y2 - title_frame._topPadding
            desired_top = (doc.pagesize[1] + block_height) / 2
            offset = frame_top - desired_top - cover_text[0].getSpaceBefore()
            max_offset = title_frame._aH - block_height - cover_text[0].getSpaceBefore()
            cover_offset = max(0, min(offset, max_offset))

        if cover_offset:
            story.append(Spacer(1, cover_offset))
        story.extend(cover_text)
    
        # Page break to TOC (switches to TOC page template)
        story.append(NextPageTemplate('toc_page'))
        story.append(PageBreak())
    
        # Table of contents
        # Create TOC heading with forced left alignment to overcome any ReportLab frame margins
        page_width, page_height = config.PAGE_SIZE
        total_margins = config.MARGINS['left'] + config.MARGINS['right']
        usable_width = page_width - total_margins
    
        # Create TOC heading aligned exactly to the 1-inch margin (same as TOC entries)
        toc_heading_style = ParagraphStyle(
            'TOCHeading',
            fontName=config.FONTS['heading'],
            fontSize=config.FONT_SIZES['h1'],
            textColor=config.COLORS['heading'],
            leftIndent=-6,  # Compensate for ReportLab's apparent 6pt default offset
            rightIndent=0,
            firstLineIndent=0,
            spaceBefore=0,
            spaceAfter=12,
            alignment=TA_LEFT,
            bulletIndent=0,
            listIndent=0
        )
        story.append(Paragraph("Table of Contents", toc_heading_style))
        story.append(Spacer(1, 12))
    
        # Build TOC with perfect alignment using consistent table approach
        def add_toc_entries(nodes, level=0, page_counter={'value': 1}):
            # Calculate page dimensions once for all entries
            page_width, page_height = config.PAGE_SIZE
            total_margins = config.MARGINS['left'] + config.MARGINS['right']
            usable_width = page_width - total_margins
            page_num_width = 50  # Fixed width for page numbers
            title_width = usable_width - page_num_width  # Remaining width for titles
        
            for node in nodes:
                anchor_id = f'node_{node["id"]}'
                # Use actual page number from dry-run build; fall back to rough estimate
                estimated = page_counter['value']
                page_counter['value'] += max(1, len(node.get('content', '')) // 2000)
                page_num = anchor_pages.get(anchor_id, estimated)
            
                title_text = _pdf_sanitize_text(node['title'], strip_images=True)
                font_size = config.FONT_SIZES['toc'] if level == 0 else max(9, config.FONT_SIZES['toc'] - (level * 0.5))
            
                if level == 0:
                    # Level 0: bold heading style, linked title and linked page number
                    title_style = ParagraphStyle(
                        'TOCTitle0',
                        fontName=config.FONTS['heading'],
                        fontSize=config.FONT_SIZES['toc'],
                        textColor=config.COLORS['heading'],
                        alignment=TA_LEFT,
                        leftIndent=0,
                        spaceAfter=0,
                        spaceBefore=0,
                        leading=config.FONT_SIZES['toc'] + 4,
                    )
                    page_style = ParagraphStyle(
                        'TOCPage0',
                        fontName=config.FONTS['body'],
                        fontSize=config.FONT_SIZES['toc'],
                        textColor=config.COLORS['heading'],
                        alignment=TA_RIGHT,
                        spaceAfter=0,
                        spaceBefore=0,
                        leading=config.FONT_SIZES['toc'] + 4,
                    )
                    title_para = Paragraph(f'<link href="#{anchor_id}" color="{_color_hex(config.COLORS["heading"])}">{title_text}</link>', title_style)
                    page_para = Paragraph(f'<link href="#{anchor_id}" color="{_color_hex(config.COLORS["heading"])}">{page_num}</link>', page_style)
                    toc_data = [[title_para, page_para]]
                
                    # Create table with proper margin alignment
                    toc_table = Table(toc_data, colWidths=[title_width, page_num_width])
                    toc_table.setStyle(TableStyle([
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 2),
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ]))
                
                else:
                    # Nested levels: indented entries with consistent right alignment
                    indent_width = level * config.INDENTS['toc_per_level']
                
                    title_style = ParagraphStyle(
                        f'TOCTitle{level}',
                        fontName=config.FONTS['body'],
                        fontSize=font_size,
                        textColor=config.COLORS['text'],
                        alignment=TA_LEFT,
                        leftIndent=indent_width,
                        spaceAfter=0,
                        spaceBefore=0,
                        leading=font_size + 4,
                    )
                    page_style = ParagraphStyle(
                        f'TOCPage{level}',
                        fontName=config.FONTS['body'],
                        fontSize=font_size,
                        textColor=config.COLORS['text'],
                        alignment=TA_RIGHT,
                        spaceAfter=0,
                        spaceBefore=0,
                        leading=font_size + 4,
                    )
                    link_color = _color_hex(config.COLORS['text'])
                    title_para = Paragraph(f'<link href="#{anchor_id}" color="{link_color}">{title_text}</link>', title_style)
                    page_para = Paragraph(f'<link href="#{anchor_id}" color="{link_color}">{page_num}</link>', page_style)
                    toc_data = [[title_para, page_para]]
                
                    # Use SAME column widths as level 0 to ensure page numbers align to right margin
                    toc_table = Table(toc_data, colWidths=[title_width, page_num_width])
                    toc_table.setStyle(TableStyle([
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                        ('TOPPADDING', (0, 0), (-1, -1), 2),
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ]))
            
                story.append(toc_table)
            
                if node['children']:
                    add_toc_entries(node['children'], level + 1, page_counter)
    
        add_toc_entries(tree)
    
        # Switch to normal page template for content sections
        story.append(NextPageTemplate('normal_page'))
        story.append(PageBreak())
    
        # Content sections
        def add_content_nodes(nodes, level=0):
            for node in nodes:
                # Named anchor so TOC links can navigate directly to this section
                story.append(AnchorFlowable(f'node_{node["id"]}'))

                # Create proper heading hierarchy based on collection structure
                heading_text = _pdf_sanitize_text(node['title'], strip_images=True)
            
                # Use config-based heading styles
                current_heading_style = config.create_heading_style(base_styles, level)
            
                # Guard against empty headings — ReportLab fails on whitespace-only text
                safe_heading = heading_text.strip() or '&nbsp;'
                try:
                    story.append(Paragraph(safe_heading, current_heading_style))
                except Exception:
                    story.append(Paragraph('&nbsp;', current_heading_style))
            
                # Add content with proper indentation for hierarchy
                if node['content']:
                    # Convert markdown-like content to paragraphs
                    sanitized_content = _pdf_sanitize_text(node['content'])
                    html_image_count = len(re.findall(r'<img\b', sanitized_content, re.IGNORECASE))
                    markdown_image_count = len(re.findall(r'!\[[^\]]*\]\([^)]+\)', sanitized_content))
                    content_paragraphs = convert_markdown_to_pdf_paragraphs(
                        sanitized_content,
                        temp_dir=_pdf_temp_dir,
                        topic_anchors=topic_anchors,
                    )
                    layout_image_count = sum(
                        item.startswith('__PDF_LAYOUT_IMG__:') for item in content_paragraphs
                    )
                    standalone_image_count = sum(
                        item.startswith('__PDF_IMG__:') for item in content_paragraphs
                    )
                    current_app.logger.info(
                        'PDF topic %s image references: html=%d markdown=%d; parsed: layout=%d standalone=%d',
                        node.get('topic_id', node.get('id')),
                        html_image_count,
                        markdown_image_count,
                        layout_image_count,
                        standalone_image_count,
                    )
                    paragraph_index = 0
                    while paragraph_index < len(content_paragraphs):
                        para = content_paragraphs[paragraph_index]
                        paragraph_index += 1
                        if not para or not para.strip():
                            continue
                        if para.startswith('__PDF_LAYOUT_IMG__:'):
                            layout = _decode_pdf_layout_marker(para)
                            if (
                                not isinstance(layout, dict)
                                or not _is_safe_pdf_resolved_image(
                                    layout.get('src'),
                                    _pdf_temp_dir,
                                )
                            ):
                                _pdf_warning('PDF skipped unsafe positioned image source')
                                continue
                            if layout.get('mode') == 'overlay':
                                following_text, paragraph_index = _collect_overlay_paragraphs(
                                    content_paragraphs,
                                    paragraph_index
                                )
                                if following_text:
                                    layout['text'] = '<br/><br/>'.join(
                                        part for part in (layout.get('text', '').strip(), following_text)
                                        if part
                                    )
                            elif layout.get('mode') == 'float' and not layout.get('text', '').strip():
                                if paragraph_index < len(content_paragraphs):
                                    following = content_paragraphs[paragraph_index]
                                    if following and not following.startswith('__'):
                                        layout['text'] = following.strip()
                                        paragraph_index += 1
                            try:
                                width, height = fit_image(
                                    int(layout['width']),
                                    int(layout['height']),
                                    bottom_padding=3 if layout.get('mode') == 'float' else 0,
                                )
                                image = Image(
                                    layout['src'],
                                    width=width,
                                    height=height,
                                )
                                layout_text = _pdf_sanitize_text(
                                    layout.get('text', '').strip(),
                                    strip_images=True,
                                )
                                if layout_text and layout.get('mode') == 'overlay':
                                    overlay_style = ParagraphStyle(
                                        f'OverlayContent{level}',
                                        parent=config.create_content_style(base_styles, level),
                                        alignment=TA_LEFT,
                                        leftIndent=0,
                                        rightIndent=0,
                                        spaceAfter=0,
                                    )
                                    overlay = _OverlayImageFlowable(
                                        image,
                                        Paragraph(layout_text, overlay_style),
                                        width,
                                        height,
                                        image_on_top=bool(layout.get('image_on_top')),
                                        image_opacity=float(
                                            layout.get('image_opacity', 1)
                                        ),
                                        image_alignment=layout.get('side', 'left'),
                                    )
                                    overlay.hAlign = {
                                        'left': 'LEFT',
                                        'center': 'CENTER',
                                        'right': 'RIGHT',
                                    }.get(layout.get('side'), 'LEFT')
                                    story.append(overlay)
                                elif layout_text and layout.get('mode') == 'float':
                                    float_style = ParagraphStyle(
                                        f'FloatContent{level}',
                                        parent=config.create_content_style(base_styles, level),
                                        alignment=TA_LEFT,
                                        leftIndent=0,
                                        rightIndent=0,
                                        spaceAfter=0,
                                    )
                                    story.append(ImageAndFlowables(
                                        image,
                                        [Paragraph(layout_text, float_style)],
                                        imageRightPadding=6,
                                        imageBottomPadding=3,
                                        imageSide=layout.get('side', 'right')
                                    ))
                                else:
                                    story.append(image)
                            except Exception as exc:
                                _pdf_warning(
                                    'PDF failed to create positioned image flowable '
                                    f'for {_describe_pdf_image_source(layout.get("src", ""))}: '
                                    f'{type(exc).__name__}'
                                )
                            continue
                        # Standalone image sentinel — emit as a proper Image flowable so
                        # ReportLab can handle page breaks correctly (inline img in Paragraph
                        # causes overflow/overlap).
                        if para.startswith('__PDF_IMG__:'):
                            img_src = ''
                            try:
                                _, img_src, img_w, img_h = para.split(':', 3)
                                if not _is_safe_pdf_resolved_image(
                                    img_src,
                                    _pdf_temp_dir,
                                ):
                                    _pdf_warning('PDF skipped unsafe standalone image source')
                                    continue
                                width, height = fit_image(int(img_w), int(img_h))
                                story.append(Image(img_src, width=width, height=height))
                            except Exception as exc:
                                _pdf_warning(
                                    'PDF failed to create standalone image flowable '
                                    f'for {_describe_pdf_image_source(img_src)}: '
                                    f'{type(exc).__name__}'
                                )
                            continue
                        # Table sentinel — render a ReportLab Table flowable.
                        if para.startswith('__TABLE__:'):
                            try:
                                raw_json = para[len('__TABLE__:'):]
                                table_rows = json.loads(raw_json)
                                if table_rows and isinstance(table_rows, list):
                                    normalized = []
                                    max_cols = max(len(r) for r in table_rows if isinstance(r, list))
                                    if max_cols > 0:
                                        for row in table_rows:
                                            row = row if isinstance(row, list) else ['']
                                            row = row + [''] * (max_cols - len(row))
                                            normalized.append(row)

                                        table_data = []
                                        for r_idx, row in enumerate(normalized):
                                            base_cell_style = config.create_content_style(base_styles, level)
                                            cell_style = ParagraphStyle(
                                                f'TableCell{level}_{r_idx}',
                                                parent=base_cell_style,
                                                leftIndent=0,
                                                rightIndent=0,
                                                firstLineIndent=0,
                                                spaceAfter=0,
                                                alignment=TA_LEFT,
                                            )
                                            if r_idx == 0:
                                                cell_style = ParagraphStyle(
                                                    f'TableHeader{level}',
                                                    parent=cell_style,
                                                    fontName=config.FONTS['heading'],
                                                    alignment=TA_LEFT,
                                                )
                                            table_data.append([
                                                Paragraph(_pdf_sanitize_text(
                                                    _format_inline_markdown_for_pdf(
                                                        str(cell) or '&nbsp;'
                                                    ),
                                                    strip_images=True,
                                                ), cell_style)
                                                for cell in row
                                            ])

                                        available_width = (
                                            config.PAGE_SIZE[0]
                                            - config.MARGINS['left']
                                            - config.MARGINS['right']
                                            - max(0, (level - 1) * config.INDENTS['content_per_level'])
                                        )
                                        col_width = max(48, available_width / max_cols)
                                        pdf_table = Table(
                                            table_data,
                                            colWidths=[col_width] * max_cols,
                                            hAlign='LEFT'
                                        )
                                        pdf_table.setStyle(TableStyle([
                                            ('GRID', (0, 0), (-1, -1), 0.5, config.COLORS['border']),
                                            ('BACKGROUND', (0, 0), (-1, 0), config.COLORS['light_bg']),
                                            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                            ('LEFTPADDING', (0, 0), (-1, -1), 2),
                                            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
                                            ('TOPPADDING', (0, 0), (-1, -1), 3),
                                            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                                        ]))
                                        story.append(Spacer(1, 4))
                                        story.append(pdf_table)
                                        story.append(Spacer(1, 6))
                            except Exception:
                                current_app.logger.debug('PDF: failed to render table sentinel')
                            continue
                        keep_with_next = (
                            paragraph_index < len(content_paragraphs)
                            and content_paragraphs[paragraph_index].startswith(
                                ('__PDF_IMG__:', '__PDF_LAYOUT_IMG__:')
                            )
                        )
                        # Bullet list item — use hanging-indent bullet style
                        bullet = re.fullmatch(r'__BULLET__(?:(\d+)__)?:(.*)', para, re.DOTALL)
                        if bullet:
                            # Use &nbsp; so ReportLab's XML parser doesn't collapse the spaces
                            bullet_text = '•&nbsp;&nbsp;' + bullet.group(2)
                            bullet_style = ParagraphStyle(
                                f'BulletItemBeforeImage{paragraph_index}',
                                parent=config.create_bullet_style(
                                    base_styles,
                                    max(1, level) + int(bullet.group(1) or 0),
                                ),
                                keepWithNext=keep_with_next,
                            )
                            try:
                                story.append(Paragraph(bullet_text, bullet_style))
                            except ValueError:
                                current_app.logger.exception('PDF: could not render bullet list item')
                            continue
                        # Numbered list item — use hanging-indent numbered style
                        numbered = re.fullmatch(r'__ORDERED__(-?\d+)__(?:(\d+)__)?:(.*)', para, re.DOTALL)
                        if numbered:
                            list_depth = int(numbered.group(2) or 0)
                            marker = _pdf_ordered_list_marker(
                                numbered.group(1),
                                list_depth,
                            )
                            num_text = f'{marker}.&nbsp;&nbsp;{numbered.group(3)}'
                            num_style = ParagraphStyle(
                                f'NumberedItemBeforeImage{paragraph_index}',
                                parent=config.create_numbered_style(
                                    base_styles,
                                    max(1, level) + list_depth,
                                    marker=f'{marker}.',
                                ),
                                keepWithNext=keep_with_next,
                            )
                            try:
                                story.append(Paragraph(num_text, num_style))
                            except ValueError:
                                current_app.logger.exception('PDF: could not render numbered list item')
                            continue
                        indented = re.fullmatch(
                            r'__PDF_INDENT__(\d+(?:\.\d+)?)__:(.*)',
                            para,
                            re.DOTALL,
                        )
                        if indented:
                            base_indented_style = config.create_content_style(base_styles, level)
                            indented_style = ParagraphStyle(
                                f'IndentedContent{level}',
                                parent=base_indented_style,
                                leftIndent=(
                                    base_indented_style.leftIndent
                                    + float(indented.group(1))
                                ),
                                keepWithNext=keep_with_next,
                            )
                            try:
                                story.append(Paragraph(indented.group(2), indented_style))
                            except Exception:
                                current_app.logger.debug(
                                    f"PDF: skipped unparseable indented paragraph {para!r}"
                                )
                            continue
                        # Create content style that matches the hierarchy level
                        level_content_style = config.create_content_style(base_styles, level)
                        if keep_with_next:
                            level_content_style = ParagraphStyle(
                                f'ContentBeforeImage{paragraph_index}',
                                parent=level_content_style,
                                keepWithNext=True,
                            )
                        try:
                            story.append(Paragraph(para, level_content_style))
                        except Exception:
                            # Log the bad paragraph text for diagnostics and skip it
                            current_app.logger.debug(
                                f"PDF: skipped unparseable paragraph text {para!r}"
                            )
                            continue
            
                # Add spacing after content
                story.append(Spacer(1, 8))
            
                # Recursively add children with increased level
                if node['children']:
                    add_content_nodes(node['children'], level + 1)
                
                    # Add extra spacing after a section with children
                    if level < 2:  # Only for top-level sections
                        story.append(Spacer(1, 16))
    
        add_content_nodes(tree)
    
        return story

    # Two-pass PDF build: pass 1 measures actual page numbers for the TOC;
    # pass 2 uses those numbers so TOC links and displayed numbers are correct.
    anchor_pages = {}

    def _capture_anchors(flowable):
        if isinstance(flowable, AnchorFlowable):
            anchor_pages[flowable._name] = dry_doc.page

    try:
        dry_buf = io.BytesIO()
        dry_doc = _make_doc(dry_buf)
        dry_doc.afterFlowable = _capture_anchors
        dry_doc.build(_make_story(anchor_pages, dry_doc))
    except Exception as _e:
        current_app.logger.debug(f"DEBUG: PDF dry-run pass failed (page numbers may be estimates): {_e}")

    buffer = io.BytesIO()
    doc = _make_doc(buffer)
    try:
        doc.build(_make_story(anchor_pages, doc))
    finally:
        shutil.rmtree(_pdf_temp_dir, ignore_errors=True)
    buffer.seek(0)
    return buffer

def _resolve_public_http_url(url: str):
    """Compatibility wrapper for the shared outbound URL validator."""
    return resolve_public_http_url(url, resolver=socket.getaddrinfo)


def _new_pinned_connection(parsed_url, address, timeout):
    """Create a connection pinned to a validated IP while keeping hostname TLS verification."""
    host = parsed_url.hostname
    port = parsed_url.port or (443 if parsed_url.scheme.lower() == 'https' else 80)

    if parsed_url.scheme.lower() == 'https':
        class PinnedHTTPSConnection(http.client.HTTPSConnection):
            def connect(self):
                sock = socket.create_connection((address, port), timeout=self.timeout)
                self.sock = self._context.wrap_socket(sock, server_hostname=host)

        return PinnedHTTPSConnection(host, port=port, timeout=timeout, context=ssl.create_default_context())

    class PinnedHTTPConnection(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.create_connection((address, port), timeout=self.timeout)

    return PinnedHTTPConnection(host, port=port, timeout=timeout)


def _fetch_public_http_url(url, max_bytes=10 * 1024 * 1024):
    parsed_url, addresses = _resolve_public_http_url(url)
    if parsed_url is None:
        return None

    path = parsed_url.path or '/'
    if parsed_url.query:
        path += '?' + parsed_url.query
    for address in addresses:
        connection = _new_pinned_connection(parsed_url, address, timeout=10)
        try:
            connection.request(
                'GET',
                path,
                headers={'User-Agent': 'StructuredDocs-PDF-Image/1.0'},
            )
            response = connection.getresponse()
            headers = {key.lower(): value for key, value in response.getheaders()}
            if response.status == 200:
                content_length = headers.get('content-length')
                if content_length and int(content_length) > max_bytes:
                    return response.status, headers, None
                body = response.read(max_bytes + 1)
                if len(body) > max_bytes:
                    body = None
            else:
                body = b''
            return response.status, headers, body
        except (OSError, http.client.HTTPException, ssl.SSLError, ValueError):
            continue
        finally:
            connection.close()
    return None


def _download_image_for_pdf(url: str, temp_dir: str) -> str:
    """Download an external image URL to *temp_dir* and return the local path.

    Returns an empty string if the download fails or the image cannot be
    validated, so the caller can safely skip the image without crashing.
    """
    try:
        redirect_count = 0
        while redirect_count <= 5:
            result = _fetch_public_http_url(url)
            if not result:
                return ''
            status, headers, body = result
            if status not in (301, 302, 303, 307, 308):
                break
            if redirect_count == 5:
                return ''
            location = headers.get('location')
            if not location:
                return ''
            url = urljoin(url, location)
            redirect_count += 1
        if status != 200 or body is None:
            return ''
        content_type = headers.get('content-type', '')
        if 'png' in content_type:
            ext = '.png'
        elif 'gif' in content_type:
            ext = '.gif'
        elif 'webp' in content_type:
            ext = '.webp'
        elif 'svg' in content_type:
            ext = '.svg'
        else:
            # Try to guess from URL, default to jpg
            url_lower = url.lower().split('?')[0]
            if url_lower.endswith('.png'):
                ext = '.png'
            elif url_lower.endswith('.gif'):
                ext = '.gif'
            elif url_lower.endswith('.webp'):
                ext = '.webp'
            elif url_lower.endswith('.svg'):
                ext = '.svg'
            else:
                ext = '.jpg'
        tmp_path = os.path.join(temp_dir, f'img_{abs(hash(url)) % 10**9}{ext}')
        with open(tmp_path, 'wb') as f:
            f.write(body)
        return tmp_path
    except Exception:
        return ''


_PDF_LIST_ITEM = re.compile(r'^([ \t]*)([-*]|-?\d+\.)[ \t]+(.*)$')
_PDF_IMAGE_ONLY_LINE = re.compile(
    r'^(?:(?:<img\b[^>]*>)|(?:!\[[^\]]*\]\([^)]+\)))'
    r'(?:\s*(?:(?:<img\b[^>]*>)|(?:!\[[^\]]*\]\([^)]+\))))*$',
    flags=re.IGNORECASE | re.DOTALL,
)


def _pdf_ordered_list_marker(value, depth):
    """Format a list number to match the editor's four ordered-list levels."""
    number = int(value)
    if depth % 4 == 0:
        return str(number)

    def alphabetic(raw):
        result = ''
        current = raw
        while current > 0:
            current, remainder = divmod(current - 1, 26)
            result = chr(65 + remainder) + result
        return result or '?'

    def roman(raw):
        values = (
            (1000, 'm'), (900, 'cm'), (500, 'd'), (400, 'cd'),
            (100, 'c'), (90, 'xc'), (50, 'l'), (40, 'xl'),
            (10, 'x'), (9, 'ix'), (5, 'v'), (4, 'iv'), (1, 'i'),
        )
        remaining = max(1, raw)
        result = ''
        for amount, numeral in values:
            count, remaining = divmod(remaining, amount)
            result += numeral * count
        return result

    level = depth % 4
    if level == 1:
        return alphabetic(number).lower()
    if level == 2:
        return roman(number)
    return alphabetic(number)


def _html_lists_to_pdf_markdown(text):
    def render_list(tag, depth=0):
        start = tag.get('start', '1')
        counters = {
            depth: int(start)
            if isinstance(start, str) and re.fullmatch(r'-?\d+', start)
            else 1
        }
        for item in tag.find_all(['li', 'ol', 'ul'], recursive=False):
            if item.name in ('ol', 'ul'):
                yield from render_list(item, depth + 1)
                continue

            item_depth = depth
            data_level = item.get('data-list-level')
            style = str(item.get('style') or '')
            list_style_match = re.search(
                r'(?:^|;)\s*list-style-type\s*:\s*([^;]+)',
                style,
                re.IGNORECASE,
            )
            list_style = (
                list_style_match.group(1).strip().lower()
                if list_style_match
                else ''
            )
            level_from_style = {
                'decimal': 1,
                'lower-alpha': 2,
                'lower-roman': 3,
                'upper-alpha': 4,
            }.get(list_style)
            margin_match = re.search(
                r'(?:^|;)\s*margin-left\s*:\s*(\d+(?:\.\d+)?)'
                r'\s*(px|rem|em)?',
                style,
                re.IGNORECASE,
            )
            if isinstance(data_level, str) and data_level.isdigit():
                item_depth = max(0, int(data_level) - 1)
            elif level_from_style:
                item_depth = level_from_style - 1
            elif margin_match:
                margin = float(margin_match.group(1))
                unit = (margin_match.group(2) or 'px').lower()
                pixels = margin if unit == 'px' else margin * 16
                item_depth = max(0, round(pixels / 24))

            # Keep attacker-controlled indentation bounded to avoid huge
            # intermediate strings and unbounded counter dictionaries.
            item_depth = min(item_depth, 20)
            nested = item.find_all(['ol', 'ul'], recursive=False)
            for child in nested:
                child.extract()
            value = item.get('value')
            if isinstance(value, str) and re.fullmatch(r'-?\d+', value):
                counters[item_depth] = int(value)
            else:
                counters.setdefault(item_depth, 1)
            marker = (
                f'{counters[item_depth]}.'
                if tag.name == 'ol'
                else '-'
            )
            body = re.sub(r'\s*\n\s*', ' ', item.decode_contents()).strip()
            if body:
                yield f'{"    " * item_depth}{marker} {body}'
            counters[item_depth] += 1
            for deeper_depth in [key for key in counters if key > item_depth]:
                del counters[deeper_depth]
            for child in nested:
                yield from render_list(child, item_depth + 1)

    pieces = []
    depth = start = cursor = 0
    for token in re.finditer(r'</?(?:ol|ul)\b[^>]*>', text, re.IGNORECASE):
        if not token.group().startswith('</'):
            if depth == 0:
                start = token.start()
            depth += 1
        elif depth:
            depth -= 1
            if depth == 0:
                tag = BeautifulSoup(text[start:token.end()], 'html.parser').find(['ol', 'ul'])
                if tag is not None:
                    pieces.extend((text[cursor:start], '\n', '\n'.join(render_list(tag)), '\n'))
                    cursor = token.end()
    pieces.append(text[cursor:])
    return ''.join(pieces)


def _html_indented_paragraphs_to_pdf_markers(text):
    """Preserve the paragraph indentation emitted by the rich-text editor."""
    paragraph_re = re.compile(
        r'<p\b(?P<attrs>[^>]*)>(?P<body>.*?)</p>',
        flags=re.IGNORECASE | re.DOTALL,
    )

    def replace_paragraph(match):
        style_match = re.search(
            r'\bstyle\s*=\s*(["\'])(.*?)\1',
            match.group('attrs'),
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not style_match:
            return match.group(0)

        indent_match = re.search(
            r'(?:^|;)\s*margin-left\s*:\s*'
            r'(\d+(?:\.\d+)?)\s*(px|pt|in|cm|mm|em|rem)?'
            r'\s*(?:!important)?(?=\s*(?:;|$))',
            style_match.group(2),
            flags=re.IGNORECASE,
        )
        if not indent_match:
            return match.group(0)

        value = float(indent_match.group(1))
        unit = (indent_match.group(2) or 'px').lower()
        points = {
            'px': value * 0.75,
            'pt': value,
            'in': value * inch,
            'cm': value * inch / 2.54,
            'mm': value * inch / 25.4,
            'em': value * 12,
            'rem': value * 12,
        }[unit]
        body = re.sub(r'\s*\n\s*', ' ', match.group('body')).strip()
        return f'__PDF_INDENT__{points:g}__:{body}\n'

    return paragraph_re.sub(replace_paragraph, text)


def convert_markdown_to_pdf_paragraphs(text, temp_dir=None, topic_anchors=None):
    """Convert markdown-like text to PDF paragraphs with better hierarchy support"""
    if not text:
        return [""]
    
    # Normalize line endings and strip non-breaking spaces that can confuse parser
    safe_text = text.replace('\r\n', '\n').replace('\r', '\n').replace('\u00A0', ' ')

    # Unescape Pandoc/Markdown backslash-escaped characters (e.g. \$ -> $, \* -> *)
    # Pandoc escapes $ and other chars to prevent LaTeX/Markdown interpretation
    safe_text = re.sub(r'\\([\\`*_{}\[\]()\#+\-.!$|~^])', r'\1', safe_text)

    # Pre-process HTML structural tags produced by snippet resolution (mistune output)
    # into markdown / ReportLab-compatible format before the line-by-line pass below.
    # Convert <strong>/<em> to ReportLab-supported <b>/<i>
    safe_text = re.sub(r'<strong>(.*?)</strong>', r'<b>\1</b>', safe_text, flags=re.IGNORECASE | re.DOTALL)
    safe_text = re.sub(r'<em>(.*?)</em>', r'<i>\1</i>', safe_text, flags=re.IGNORECASE | re.DOTALL)
    safe_text = _preserve_html_block_breaks(safe_text)
    # ReportLab supports XHTML line breaks inside Paragraph flowables.
    safe_text = re.sub(r'<br\s*/?>', '<br/>', safe_text, flags=re.IGNORECASE)
    # Convert HTML headings (h1–h6) to markdown heading syntax
    for _lvl in range(6, 0, -1):
        safe_text = re.sub(
            r'<h' + str(_lvl) + r'[^>]*>(.*?)</h' + str(_lvl) + r'>',
            '\n' + '#' * _lvl + r' \1\n',
            safe_text, flags=re.IGNORECASE | re.DOTALL
        )
    safe_text = _html_lists_to_pdf_markdown(safe_text)
    # Strip any stray <li> tags not caught above
    safe_text = re.sub(r'<li[^>]*>(.*?)</li>', r'- \1\n', safe_text, flags=re.IGNORECASE | re.DOTALL)
    # Strip table tags (extract text content only — ReportLab has no table flowable here)
    safe_text = re.sub(r'</?(?:table|thead|tbody|tfoot|tr|th|td|caption)[^>]*>', '\n', safe_text, flags=re.IGNORECASE)
    safe_text = _html_indented_paragraphs_to_pdf_markers(safe_text)
    # Strip <p> wrappers, preserving paragraph boundaries.
    safe_text = re.sub(r'<p[^>]*>', '', safe_text, flags=re.IGNORECASE)
    safe_text = re.sub(r'</p>', '\n\n', safe_text, flags=re.IGNORECASE)

    def flatten_image_tag(match):
        image_tag = match.group(0)
        source_match = re.search(
            r'\bsrc\s*=\s*(["\'])(.*?)\1',
            image_tag,
            re.IGNORECASE | re.DOTALL,
        )
        if not source_match:
            return re.sub(r'\s+', ' ', image_tag)

        source = source_match.group(2)
        if source.lstrip().lower().startswith('data:'):
            source = re.sub(r'\s+', '', source)
        prefix = re.sub(r'\s+', ' ', image_tag[:source_match.start(2)])
        suffix = re.sub(r'\s+', ' ', image_tag[source_match.end(2):])
        return prefix + source + suffix

    safe_text = re.sub(
        r'<img\b[^>]*>',
        flatten_image_tag,
        safe_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    def isolate_structural_image_tags(line):
        stripped_line = line.lstrip()
        is_structural_line = (
            stripped_line.startswith(('#', '|'))
            or bool(_PDF_LIST_ITEM.match(line))
        )
        if not is_structural_line:
            return line
        return re.sub(
            r'<img\b[^>]*>',
            lambda match: f'\n{match.group(0)}\n',
            line,
            flags=re.IGNORECASE | re.DOTALL,
        )

    safe_text = '\n'.join(
        isolate_structural_image_tags(line) for line in safe_text.split('\n')
    )

    normalized_lines = []
    for line in safe_text.split('\n'):
        if (
            normalized_lines
            and not _PDF_LIST_ITEM.fullmatch(line)
            and _PDF_LIST_ITEM.fullmatch(normalized_lines[-1])
            and line.strip()
            and (line.startswith('  ') or line.startswith('\t'))
        ):
            normalized_lines[-1] = f'{normalized_lines[-1].rstrip()} {line.strip()}'
        else:
            normalized_lines.append(line)

    lines = normalized_lines
    paragraphs = []
    current_paragraph = []
    list_indents = []
    
    # Utility to escape ampersands that are not part of known entities
    def escape_unescaped_ampersands(s: str) -> str:
        # Replace & that are not followed by a valid entity pattern
        return re.sub(r'&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9A-Fa-f]+;)', '&amp;', s)

    def format_list_item_text(item_text: str) -> str:
        """Normalize inline markdown within list item text for ReportLab rendering."""
        if not item_text:
            return ''
        linked_text = _format_pdf_links(item_text.strip(), topic_anchors)
        return _pdf_sanitize_text(_format_inline_markdown_for_pdf(linked_text))
    
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        list_item = _PDF_LIST_ITEM.fullmatch(line)
        # A block image inserted between a parent and child list item is not the
        # end of the list. Keep the indentation stack so the child remains
        # nested after the image is emitted as its own flowable.
        if stripped and not list_item and not _PDF_IMAGE_ONLY_LINE.fullmatch(stripped):
            list_indents.clear()

        table_rows, next_index = _consume_markdown_table(lines, i)
        if table_rows:
            if current_paragraph:
                paragraphs.append(' '.join(current_paragraph))
                current_paragraph = []
            paragraphs.append(f'__TABLE__:{json.dumps(table_rows)}')
            i = next_index
            continue
        
        # Handle headers (these will be rendered as bold text within content)
        if stripped.startswith('#'):
            # Finish any current paragraph or list
            if current_paragraph:
                paragraphs.append(' '.join(current_paragraph))
                current_paragraph = []
            
            # Convert markdown headers to styled headings with appropriate font sizes
            header_level = len(stripped) - len(stripped.lstrip('#'))
            header_text = stripped.lstrip('#').strip()
            if header_text:
                # Map markdown heading levels to appropriate font sizes
                # H1 (header_level=1) -> H2 style, H2 -> H3 style, etc.
                if header_level == 1:  # # Header
                    font_size = 16  # H2 equivalent size
                elif header_level == 2:  # ## Header  
                    font_size = 14  # H3 equivalent size
                elif header_level == 3:  # ### Header
                    font_size = 12  # H4 equivalent size
                else:  # #### and deeper
                    font_size = 11  # H5+ equivalent size
                
                # Use explicit font tag with size to ensure proper rendering
                paragraphs.append(f'<font face="Helvetica-Bold" size="{font_size}"><b>{header_text}</b></font>')
            
            
        elif list_item:
            if current_paragraph:
                paragraphs.append(' '.join(current_paragraph))
                current_paragraph = []
            whitespace, marker, body = list_item.groups()
            indent = len(whitespace.expandtabs(4))
            while list_indents and indent < list_indents[-1]:
                list_indents.pop()
            if not list_indents or indent > list_indents[-1]:
                list_indents.append(indent)
            depth = len(list_indents) - 1
            suffix = f'{depth}__' if depth else ''
            prefix = f'__ORDERED__{marker[:-1]}__' if marker.endswith('.') else '__BULLET__'
            paragraphs.append(f'{prefix}{suffix}:{format_list_item_text(body)}')
            
        # Handle empty lines (paragraph breaks)
        elif not stripped:
            if current_paragraph:
                paragraphs.append(' '.join(current_paragraph))
                current_paragraph = []
                
        # Regular text
        else:
            indent_match = re.fullmatch(
                r'__PDF_INDENT__(\d+(?:\.\d+)?)__:(.*)',
                stripped,
                flags=re.DOTALL,
            )
            paragraph_indent = float(indent_match.group(1)) if indent_match else 0
            if indent_match:
                if current_paragraph:
                    paragraphs.append(' '.join(current_paragraph))
                    current_paragraph = []
                formatted_line = indent_match.group(2).strip()
            else:
                formatted_line = stripped

            # Handle basic markdown formatting within text
            formatted_line = _format_pdf_links(formatted_line, topic_anchors)
            # Bold text
            formatted_line = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', formatted_line)
            # Italic text
            formatted_line = re.sub(r'\*(.*?)\*', r'<i>\1</i>', formatted_line)
            # Code
            formatted_line = re.sub(r'`(.*?)`', r'<font face="Courier">\1</font>', formatted_line)
            
            # Handle markdown images first - convert to simple HTML
            formatted_line = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', r'<img src="\2">', formatted_line)
            
            # Clean up HTML tags that ReportLab doesn't support
            # Remove div, span, p tags but keep their content
            formatted_line = re.sub(r'</?div[^>]*>', '', formatted_line)
            formatted_line = re.sub(r'</?span[^>]*>', '', formatted_line)
            formatted_line = re.sub(r'</?p[^>]*>', '', formatted_line)
            # Keep destinations visible for links that could not become PDF links.
            formatted_line = re.sub(
                r'<a\s[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
                lambda m: f'{m.group(2)} ({m.group(1)})',
                formatted_line, flags=re.IGNORECASE | re.DOTALL
            )
            formatted_line = re.sub(r'</?a[^>]*>', '', formatted_line)
            
            # Handle images - ReportLab only supports specific img attributes
            if re.search(r'<img\b', formatted_line, re.IGNORECASE):
                # Preserve the small CSS subset that ReportLab can reproduce with
                # flowables; other image attributes remain intentionally ignored.
                def clean_img_tag(match):
                    img_tag = match.group(0)
                    # Extract src attribute
                    src_match = re.search(
                        r'\bsrc\s*=\s*(["\'])(.*?)\1',
                        img_tag,
                        re.IGNORECASE | re.DOTALL,
                    )
                    src = src_match.group(2) if src_match else ""

                    if not src:
                        _pdf_warning('PDF skipped image tag with no src attribute')
                        return ''
                    source_label = _describe_pdf_image_source(src)
                    src = _resolve_pdf_image_source(src, temp_dir)
                    if not src:
                        _pdf_warning(f'PDF could not resolve image source {source_label}')
                        return ''
                    src = _resolve_pdf_renderable_image_path(src, temp_dir)
                    if not src or not os.path.isfile(src):
                        _pdf_warning(f'PDF image file unavailable after resolution: {source_label}')
                        return ''
                    
                    # Extract width and height if present
                    width_match = re.search(
                        r'\bwidth\s*=\s*(["\'])(.*?)\1',
                        img_tag,
                        re.IGNORECASE | re.DOTALL,
                    )
                    height_match = re.search(
                        r'\bheight\s*=\s*(["\'])(.*?)\1',
                        img_tag,
                        re.IGNORECASE | re.DOTALL,
                    )
                    style_match = re.search(r'style=["\']([^"\']*)["\']', img_tag, re.IGNORECASE)
                    class_match = re.search(r'class=["\']([^"\']*)["\']', img_tag, re.IGNORECASE)
                    image_size_match = re.search(
                        r'\bdata-sd-image-size\s*=\s*(["\'])(.*?)\1',
                        img_tag,
                        re.IGNORECASE | re.DOTALL,
                    )
                    wrapping_match = re.search(
                        r'\bdata-sd-image-wrapping\s*=\s*(["\'])(.*?)\1',
                        img_tag,
                        re.IGNORECASE | re.DOTALL,
                    )
                    alignment_match = re.search(
                        r'\bdata-sd-image-alignment\s*=\s*(["\'])(.*?)\1',
                        img_tag,
                        re.IGNORECASE | re.DOTALL,
                    )
                    style = style_match.group(1).lower() if style_match else ''
                    image_class = class_match.group(1).lower() if class_match else ''
                    image_size = image_size_match.group(2).lower() if image_size_match else ''
                    image_wrapping = (
                        wrapping_match.group(2).lower() if wrapping_match else ''
                    )
                    image_alignment = (
                        alignment_match.group(2).lower() if alignment_match else ''
                    )
                    float_match = re.search(r'\bfloat\s*:\s*(left|right)', style)
                    z_index_match = re.search(r'\bz-index\s*:\s*(-?\d+)', style)
                    opacity_match = re.search(
                        r'(?:^|;)\s*opacity\s*:\s*(\d+(?:\.\d+)?)',
                        style,
                    )
                    is_overlay = bool(
                        re.search(r'\bposition\s*:\s*(absolute|fixed)', style)
                        or re.search(r'\b(z-index|overlay)\b', image_class)
                        or image_wrapping == 'watermark'
                    )
                    
                    # Build clean img tag with only supported attributes
                    clean_attrs = []
                    if src and os.path.exists(src):
                        # Validate image and read natural dimensions for scaling
                        try:
                            from PIL import Image as PILImage
                            with open(src, 'rb') as _f:
                                pil_img = PILImage.open(_f)
                                pil_img.verify()
                            with open(src, 'rb') as _f:
                                pil_img = PILImage.open(_f)
                                natural_w, natural_h = pil_img.size
                        except Exception as exc:
                            _pdf_warning(
                                f'PDF image validation failed for {source_label}: {type(exc).__name__}'
                            )
                            return ''
                        clean_attrs.append(f'src="{src}"')
                        # Constrain to fit within the content column (~400pt ≈ 5.5 inches).
                        # Use explicit width/height from the original tag if provided,
                        # otherwise scale the natural image size down as needed.
                        MAX_WIDTH = 400
                        style_width_match = re.search(
                            r'(?:^|;)\s*width\s*:\s*(\d+(?:\.\d+)?)\s*(px|pt|in|cm|mm|%)?(?=\s*(?:;|$))',
                            style,
                            re.IGNORECASE,
                        )
                        if float_match and image_size == 'original':
                            # The editor's original-size float is capped at 320 CSS pixels
                            # or 45% of the content column, whichever is smaller.
                            max_float_width = min(int(MAX_WIDTH * 0.45), int(320 * 0.75))
                            w = min(int(natural_w * 0.75), max_float_width)
                            h = int(natural_h * w / natural_w)
                        elif style_width_match:
                            css_width = float(style_width_match.group(1))
                            unit = (style_width_match.group(2) or 'px').lower()
                            if unit == '%':
                                w = int(MAX_WIDTH * css_width / 100)
                            elif unit == 'px':
                                w = int(css_width * 0.75)
                            elif unit == 'in':
                                w = int(css_width * inch)
                            elif unit == 'cm':
                                w = int(css_width * inch / 2.54)
                            elif unit == 'mm':
                                w = int(css_width * inch / 25.4)
                            else:
                                w = int(css_width)
                            h = int(natural_h * w / natural_w)
                        elif image_size in ('25%', '50%', '75%'):
                            w = int(MAX_WIDTH * float(image_size.rstrip('%')) / 100)
                            h = int(natural_h * w / natural_w)
                        elif width_match:
                            try:
                                w = int(width_match.group(2))
                                h = (
                                    int(height_match.group(2))
                                    if height_match
                                    else int(natural_h * w / natural_w)
                                )
                            except (ValueError, ZeroDivisionError):
                                w, h = natural_w, natural_h
                        elif image_size == 'original':
                            w = int(natural_w * 0.75)
                            h = int(natural_h * 0.75)
                        else:
                            w, h = natural_w, natural_h
                        if w > MAX_WIDTH and w > 0:
                            h = int(h * MAX_WIDTH / w)
                            w = MAX_WIDTH
                        clean_attrs.append(f'width="{w}"')
                        clean_attrs.append(f'height="{h}"')
                    if not clean_attrs:
                        _pdf_warning(f'PDF image produced no renderable attributes: {source_label}')
                        return ''
                    if is_overlay or float_match:
                        return _encode_pdf_layout_marker({
                            'src': src,
                            'width': w,
                            'height': h,
                            'mode': 'overlay' if is_overlay else 'float',
                            'side': (
                                float_match.group(1)
                                if float_match
                                else image_alignment or 'right'
                            ),
                            'image_on_top': bool(z_index_match and int(z_index_match.group(1)) > 0),
                            'image_opacity': (
                                float(opacity_match.group(1)) if opacity_match else 1
                            ),
                            'text': '',
                        }) + ' '
                    # Return a sentinel so the caller can emit a standalone Image flowable
                    # instead of embedding inside a Paragraph (which causes overflow issues).
                    return f'__PDF_IMG__:{src}:{w}:{h}'
                
                formatted_line = re.sub(
                    r'<img\b[^>]*>',
                    clean_img_tag,
                    formatted_line,
                    flags=re.IGNORECASE | re.DOTALL,
                )
                layout_marker_re = re.compile(r'__PDF_LAYOUT_IMG__:[A-Za-z0-9_-]+=*')
                layout_match = layout_marker_re.search(formatted_line)
                if layout_match:
                    layout = _decode_pdf_layout_marker(layout_match.group(0))
                    if layout:
                        surrounding_text = (
                            formatted_line[:layout_match.start()].strip()
                            + ' '
                            + formatted_line[layout_match.end():].strip()
                        ).strip()
                        layout['text'] = surrounding_text
                        if current_paragraph:
                            paragraphs.append(' '.join(current_paragraph))
                            current_paragraph = []
                        paragraphs.append(_encode_pdf_layout_marker(layout))
                    formatted_line = ''
                # If this line contains an image sentinel, flush surrounding text and
                # emit the image as its own paragraph entry so generate_pdf can use
                # a proper Image flowable (not a Paragraph).
                img_sentinel_re = re.compile(r'__PDF_IMG__:([^:]+):(\d+):(\d+)')
                if img_sentinel_re.search(formatted_line):
                    # Flush any accumulated paragraph text first
                    if current_paragraph:
                        paragraphs.append(' '.join(current_paragraph))
                        current_paragraph = []
                    # Emit each image sentinel as a standalone entry; emit surrounding text too
                    parts = img_sentinel_re.split(formatted_line)
                    # parts: [pre, src, w, h, post, src2, w2, h2, post2, ...]
                    idx = 0
                    while idx < len(parts):
                        chunk = parts[idx].strip()
                        if chunk:
                            paragraphs.append(chunk)
                        idx += 1
                        if idx + 2 < len(parts):
                            img_src, img_w, img_h = parts[idx], parts[idx+1], parts[idx+2]
                            paragraphs.append(f'__PDF_IMG__:{img_src}:{img_w}:{img_h}')
                            idx += 3
                    formatted_line = ''  # already handled
            
            # Escape stray ampersands and clean up extra whitespace
            formatted_line = escape_unescaped_ampersands(formatted_line)
            # Final PDF sanitization pass to fix misnested tags and remove attribute blocks
            formatted_line = _pdf_sanitize_text(formatted_line)
            # Clean up extra whitespace and empty content
            formatted_line = formatted_line.strip()
            if formatted_line:
                if paragraph_indent:
                    paragraphs.append(
                        f'__PDF_INDENT__{paragraph_indent:g}__:{formatted_line}'
                    )
                else:
                    current_paragraph.append(formatted_line)

        i += 1
    
    # Add any remaining content
    if current_paragraph:
        paragraphs.append(' '.join(current_paragraph))
    
    return [p for p in paragraphs if p.strip()]

def convert_image_to_base64(image_src):
    """Convert an image reference to a base64 data URL for embedding in standalone HTML.

    - Absolute http/https URLs are returned as-is (they work from any browser).
    - /images/<filename> paths and bare filenames are resolved by searching all
      known local image directories; if found, the file is embedded as base64.
    - Temporary pandoc paths such as /tmp/.../media/image1.png are also resolved
      by basename so legacy imports still render correctly.
    - Falls back to the original src if the image cannot be found.
    """
    try:
        if image_src.startswith('http://') or image_src.startswith('https://') or image_src.startswith('data:'):
            return image_src

        normalized_src = str(image_src).strip().replace('\\', '/')
        if normalized_src.startswith('file://'):
            normalized_src = normalized_src[7:]
        normalized_src = normalized_src.replace('\\', '/')

        if normalized_src.startswith('/images/'):
            rel_path = normalized_src[len('/images/'):]
        elif normalized_src.startswith('images/'):
            rel_path = normalized_src[len('images/'):]
        elif normalized_src.startswith('/static/images/'):
            rel_path = normalized_src[len('/static/images/'):]
        elif normalized_src.startswith('static/images/'):
            rel_path = normalized_src[len('static/images/'):]
        else:
            rel_path = normalized_src.lstrip('/')

        basename = os.path.basename(normalized_src) or os.path.basename(rel_path)
        candidate_roots = []
        try:
            static_root = os.path.join(current_app.root_path, 'static')
            candidate_roots.extend([
                os.path.join(static_root, 'images'),
                os.path.join(static_root, 'backgrounds'),
            ])
            if getattr(current_app, 'static_folder', None):
                candidate_roots.append(current_app.static_folder)
        except Exception:
            pass
        try:
            root_dir = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
            candidate_roots += [
                os.path.join(root_dir, 'frontend', 'dist', 'images'),
                os.path.join(root_dir, 'frontend', 'public', 'images'),
                os.path.join(root_dir, 'backend', 'static', 'images'),
                os.path.join(root_dir, 'backend', 'static', 'backgrounds'),
            ]
        except Exception:
            pass
        candidate_roots.append(resolve_local_storage_root())
        candidate_roots.append('/app/data/images')

        candidate_paths = []
        for root in candidate_roots:
            if root:
                candidate_paths.append(os.path.join(root, rel_path))
                if basename:
                    candidate_paths.append(os.path.join(root, basename))
                    try:
                        for match in Path(root).rglob(basename):
                            if match.is_file():
                                candidate_paths.append(str(match))
                    except (OSError, PermissionError):
                        pass

        full_image_path = None
        for candidate in candidate_paths:
            candidate = candidate.strip()
            if not candidate:
                continue
            real_candidate = os.path.realpath(candidate)
            allowed = any(
                real_candidate == os.path.realpath(root)
                or real_candidate.startswith(os.path.realpath(root) + os.sep)
                for root in candidate_roots if root
            )
            if allowed and os.path.isfile(real_candidate):
                full_image_path = real_candidate
                break

        if not full_image_path:
            current_app.logger.debug(f"Warning: Image not found for '{image_src}' (searched {len(candidate_roots)} directories)")
            return image_src  # Return original — broken but at least doesn't crash

        mime_type, _ = mimetypes.guess_type(full_image_path)
        if not mime_type:
            mime_type = 'image/jpeg'

        with open(full_image_path, 'rb') as image_file:
            image_data = base64.b64encode(image_file.read()).decode('utf-8')
            return f"data:{mime_type};base64,{image_data}"

    except Exception as e:
        current_app.logger.debug(f"Error converting image {image_src} to base64: {str(e)}")
        return image_src

def _safe_markdown_link_url(raw_url):
    url = unescape(str(raw_url or '').strip())
    if not url or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
        return None
    if '\\' in url:
        return None

    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme:
        if scheme not in {'http', 'https'} or not parsed.netloc:
            return None
    elif parsed.netloc or url.startswith('//'):
        return None

    return escape(url, quote=True)


def _safe_image_src(raw_url):
    url = unescape(str(raw_url or '')).strip()
    if not url or any(ord(char) < 32 or ord(char) == 127 for char in url):
        return ''
    if any(character in url for character in ('"', "'", '<', '>')):
        return ''
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme and scheme not in {'http', 'https', 'data'}:
        return ''
    if scheme == 'data' and not url.lower().startswith(('data:image/png', 'data:image/jpeg', 'data:image/gif', 'data:image/webp')):
        return ''
    if not scheme and (parsed.netloc or url.startswith('//')):
        return ''
    return escape(url, quote=True)


def convert_markdown_to_html(markdown_text):
    """Basic markdown to HTML conversion for mobile display"""
    if not markdown_text:
        return "<p>No content available.</p>"
    
    html = re.sub(r'\\\$', '$', markdown_text)
    
    # Headers
    html = re.sub(r'^### (.*$)', r'<h3>\1</h3>', html, flags=re.MULTILINE)
    html = re.sub(r'^## (.*$)', r'<h2>\1</h2>', html, flags=re.MULTILINE)
    html = re.sub(r'^# (.*$)', r'<h2>\1</h2>', html, flags=re.MULTILINE)  # Convert h1 to h2 since page already has h1
    
    # Bold and italic
    html = re.sub(r'\*\*(.*?)\*\*', r'<strong>\1</strong>', html)
    html = re.sub(r'\*(.*?)\*', r'<em>\1</em>', html)
    
    # Code
    html = re.sub(r'`(.*?)`', r'<code>\1</code>', html)
    
    # Images - handle both markdown format and direct HTML img tags, convert to base64
    def replace_markdown_image(match):
        alt_text = escape(match.group(1), quote=True)
        image_src = match.group(2)
        base64_src = convert_image_to_base64(image_src)
        safe_src = _safe_image_src(base64_src)
        if not safe_src:
            return alt_text
        return f'<img src="{safe_src}" alt="{alt_text}" class="mobile-kb-image">'
    
    def replace_html_image(match):
        pre_attrs = match.group(1)
        image_src = match.group(2)
        post_attrs = match.group(3)
        base64_src = convert_image_to_base64(image_src)
        safe_src = _safe_image_src(base64_src)
        if not safe_src:
            return ''
        alt_match = re.search(r'\balt\s*=\s*(["\'])(.*?)\1', pre_attrs + post_attrs, re.IGNORECASE)
        alt_text = escape(unescape(alt_match.group(2)), quote=True) if alt_match else ''
        style_match = re.search(r'\bstyle\s*=\s*(["\'])(.*?)\1', pre_attrs + post_attrs, re.IGNORECASE)
        style = _safe_mobile_image_style(style_match.group(2) if style_match else '')
        style_attr = f' style="{style}"' if style else ''
        preserved_attrs = []
        image_attrs = pre_attrs + post_attrs
        for attr, allowed_values in (
            ('data-sd-image-size', {
                '25%', '50%', '75%', 'full', 'original', 'custom',
                'intrinsic-25%', 'intrinsic-50%', 'intrinsic-75%',
            }),
            ('data-sd-image-alignment', {'left', 'center', 'right'}),
            ('data-sd-image-wrapping', {'none', 'text-left', 'text-right', 'watermark'}),
        ):
            attr_match = re.search(
                rf'(?<![\w:-]){re.escape(attr)}\s*=\s*(["\'])(.*?)\1',
                image_attrs,
                re.IGNORECASE,
            )
            if attr_match and attr_match.group(2).lower() in allowed_values:
                preserved_attrs.append(
                    f' {attr}="{escape(attr_match.group(2).lower(), quote=True)}"'
                )
        for attr in ('width', 'height'):
            attr_match = re.search(
                rf'(?<![\w:-]){attr}\s*=\s*(["\'])(.*?)\1',
                image_attrs,
                re.IGNORECASE,
            )
            if attr_match and re.fullmatch(r'\d+(?:px|%)?', attr_match.group(2).strip(), re.IGNORECASE):
                preserved_attrs.append(
                    f' {attr}="{escape(attr_match.group(2).strip(), quote=True)}"'
                )
        return (
            f'<img src="{safe_src}" alt="{alt_text}" class="mobile-kb-image"'
            f'{style_attr}{"".join(preserved_attrs)}>'
        )
    
    html = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', replace_markdown_image, html)
    html = re.sub(r'<img([^>]*?)src="([^"]*)"([^>]*?)>', replace_html_image, html)

    def unwrap_floated_image_paragraph(match):
        image_html = match.group(1)
        if re.search(r'\bfloat\s*:\s*(?:left|right)\b', image_html, re.IGNORECASE):
            return image_html
        return match.group(0)

    html = re.sub(
        r'<p\b[^>]*>\s*(<img\b[^>]*>)\s*(?:<br\s*/?>)?\s*</p>',
        unwrap_floated_image_paragraph,
        html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    
    # Links
    def replace_markdown_link(match):
        label = escape(match.group(1), quote=False)
        href = _safe_markdown_link_url(match.group(2))
        if href is None:
            return label
        return f'<a href="{href}" target="_blank" rel="noopener noreferrer">{label}</a>'

    html = re.sub(
        r'(?<!!)\[([^\]]+)\]\(((?:[^()\n]|\([^()\n]*\))*)\)',
        replace_markdown_link,
        html,
    )
    
    # Lists — handle both markdown (- / 1.) and already-HTML content from TinyMCE
    lines = html.split('\n')
    in_list = False
    list_type = None   # 'ul' or 'ol'
    result_lines = []
    paragraph_lines = []

    # Regex to detect a line that is already an HTML tag (open or close).
    # Such lines must be passed through as-is so existing <ul>/<li> structure is preserved.
    _html_tag_re = re.compile(r'^</?[a-zA-Z][a-zA-Z0-9]*[\s>/]', re.IGNORECASE)

    def flush_paragraph():
        if not paragraph_lines:
            return

        result_lines.append(
            f'<p>{" ".join(line.strip() for line in paragraph_lines)}</p>'
        )
        paragraph_lines.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        table_rows, next_index = _consume_markdown_table(lines, i)
        if table_rows:
            flush_paragraph()
            if in_list:
                result_lines.append(f'</{list_type}>')
                in_list = False
                list_type = None

            header = table_rows[0]
            body = table_rows[1:]
            table_html = ['<table>', '<thead>', '<tr>']
            table_html.extend([f'<th>{cell}</th>' for cell in header])
            table_html.extend(['</tr>', '</thead>'])
            if body:
                table_html.append('<tbody>')
                for row in body:
                    table_html.append('<tr>')
                    table_html.extend([f'<td>{cell}</td>' for cell in row])
                    table_html.append('</tr>')
                table_html.append('</tbody>')
            table_html.append('</table>')
            result_lines.append(''.join(table_html))
            i = next_index
            continue
        if stripped.startswith('- ') or stripped.startswith('* '):
            flush_paragraph()
            if not in_list:
                result_lines.append('<ul>')
                in_list = True
                list_type = 'ul'
            result_lines.append(f'<li>{stripped[2:]}</li>')
        elif re.match(r'^\d+\. ', stripped):
            flush_paragraph()
            if not in_list:
                result_lines.append('<ol>')
                in_list = True
                list_type = 'ol'
            result_lines.append(f'<li>{stripped[stripped.index(". ") + 2:]}</li>')
        else:
            if in_list and stripped and (line.startswith('  ') or line.startswith('\t')):
                result_lines[-1] = result_lines[-1][:-5] + ' ' + stripped + '</li>'
                i += 1
                continue
            if in_list:
                result_lines.append(f'</{list_type}>')
                in_list = False
                list_type = None
            if stripped:
                # Pass HTML block-level tags through as-is (TinyMCE content is already HTML)
                if stripped.startswith('<img') or '<img' in stripped or _html_tag_re.match(stripped):
                    flush_paragraph()
                    result_lines.append(stripped)
                else:
                    hard_break = line.endswith('  ')
                    paragraph_lines.append(f'{stripped}<br/>' if hard_break else stripped)
            else:
                flush_paragraph()

        i += 1

    flush_paragraph()
    if in_list:
        result_lines.append(f'</{list_type}>')
    
    rendered = '\n'.join(result_lines)
    allowed_tags = set(bleach.ALLOWED_TAGS) | {
        'p', 'h1', 'h2', 'h3', 'table', 'thead', 'tbody', 'tr', 'th', 'td',
        'div', 'span', 'img', 'br', 'sup', 'sub',
    }
    allowed_attributes = {
        '*': ['class', 'style', 'data-topic-id', 'data-list-level'],
        'a': ['href', 'title', 'target', 'rel'],
        'img': [
            'src', 'alt', 'width', 'height', 'data-sd-image-size',
            'data-sd-image-alignment', 'data-sd-image-wrapping',
        ],
        'td': ['colspan', 'rowspan'],
        'th': ['colspan', 'rowspan', 'scope'],
    }
    def allow_attribute(tag, name, value):
        if tag == 'img' and name == 'src':
            return bool(_safe_image_src(value))
        if tag == 'a' and name == 'href':
            return _safe_markdown_link_url(value) is not None
        return name in allowed_attributes.get(tag, ()) or name in allowed_attributes['*']

    css_sanitizer = CSSSanitizer(allowed_css_properties={
        'float', 'shape-outside', 'width', 'height', 'max-width', 'max-height',
        'text-align', 'margin', 'margin-left', 'margin-right', 'margin-top',
        'margin-bottom', 'display', 'clear', 'position', 'z-index', 'top',
        'left', 'transform', 'opacity', 'padding', 'border', 'border-radius',
        'object-fit',
    })
    sanitized = bleach.clean(
        rendered,
        tags=allowed_tags,
        attributes=allow_attribute,
        protocols=['http', 'https', 'data'],
        strip=True,
        css_sanitizer=css_sanitizer,
    )
    return sanitized.replace('<br>', '<br/>')


def _safe_mobile_image_style(style):
    """Keep only the editor's visual image-layout declarations for KB output."""
    safe_styles = []
    length = r'(?:0|auto|\d+(?:\.\d+)?(?:px|rem|em|%))'
    for declaration in style.split(';'):
        if ':' not in declaration:
            continue
        name, value = (part.strip().lower() for part in declaration.split(':', 1))
        if name == 'float' and value in {'left', 'right'}:
            safe_styles.append(f'{name}: {value}')
        elif name == 'shape-outside' and re.fullmatch(r'polygon\([^;{}]*\)', value):
            safe_styles.append(f'{name}: {value}')
        elif name in {'width', 'height', 'max-width', 'max-height'} and (
            re.fullmatch(length, value) or value == 'min(45%, 320px)'
        ):
            safe_styles.append(f'{name}: {value}')
        elif name in {'margin', 'margin-left', 'margin-right', 'margin-top', 'margin-bottom'}:
            if re.fullmatch(rf'{length}(?:\s+{length}){{0,3}}', value):
                safe_styles.append(f'{name}: {value}')
        elif name == 'display' and value == 'block':
            safe_styles.append(f'{name}: {value}')
        elif name == 'clear' and value == 'both':
            safe_styles.append(f'{name}: {value}')
        elif name == 'position' and value == 'absolute':
            safe_styles.append(f'{name}: {value}')
        elif name == 'z-index' and value == '-1':
            safe_styles.append(f'{name}: {value}')
        elif name in {'top', 'left'} and value in {'0', '0px', '50%', '100%'}:
            safe_styles.append(f'{name}: {value}')
        elif name == 'transform' and value in {'translatex(-50%)', 'translatex(-100%)'}:
            safe_styles.append(f'{name}: {value}')
        elif name == 'opacity' and value == '0.18':
            safe_styles.append(f'{name}: {value}')
    return '; '.join(safe_styles)
