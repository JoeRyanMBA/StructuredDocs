import base64
import json
import os
import re
import sys
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask
from PIL import Image as PILImage
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Image, ImageAndFlowables, Paragraph, SimpleDocTemplate

import backend.services.pdf_generator as pdf_generator
from backend.services import export_branding
from backend.pdf_config import PDFConfig
from backend.services.pdf_generator import (
    _OverlayImageFlowable,
    _collect_overlay_paragraphs,
    _decode_pdf_layout_marker,
    convert_markdown_to_pdf_paragraphs,
)


@pytest.fixture(autouse=True)
def image_storage_root(monkeypatch, tmp_path):
    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(tmp_path))


def _image_path(tmp_path):
    path = tmp_path / 'layout-sample.png'
    PILImage.new('RGB', (120, 80), 'blue').save(path)
    return str(path)


def test_pdf_rejects_forged_layout_marker_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    marker = pdf_generator._encode_pdf_layout_marker({
        'src': 'http://127.0.0.1:8080/private',
        'width': 100,
        'height': 100,
        'mode': 'float',
    })
    image = Mock(side_effect=AssertionError('Untrusted URL reached ReportLab'))
    monkeypatch.setattr(pdf_generator, 'Image', image)
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')

    with Flask(__name__).app_context():
        output = pdf_generator.generate_pdf(publication, [{
            'id': 1,
            'title': 'Topic',
            'content': marker,
            'children': [],
        }])

    assert output.getvalue().startswith(b'%PDF')
    image.assert_not_called()


@pytest.mark.parametrize('mode', ['float', 'overlay'])
def test_pdf_does_not_load_images_from_layout_text(monkeypatch, tmp_path, mode):
    image_path = _image_path(tmp_path)
    marker = pdf_generator._encode_pdf_layout_marker({
        'src': image_path,
        'width': 120,
        'height': 80,
        'mode': mode,
        'side': 'left',
        'text': 'Safe text <img src="http://127.0.0.1:8080/private"/>',
    })
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    unexpected_image_load = Mock(
        side_effect=AssertionError('Layout text attempted to load an image')
    )
    monkeypatch.setattr(
        'reportlab.platypus.paraparser.ImageReader',
        unexpected_image_load,
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')

    with Flask(__name__).app_context():
        output = pdf_generator.generate_pdf(publication, [{
            'id': 1,
            'title': 'Topic',
            'content': marker,
            'children': [],
        }])

    assert output.getvalue().startswith(b'%PDF')
    unexpected_image_load.assert_not_called()


def test_pdf_treats_publication_metadata_as_text(monkeypatch):
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    payload = '<img src="http://127.0.0.1:8080/private"/>'
    publication = SimpleNamespace(
        id=1,
        title=payload,
        description=payload,
        form_number='1',
    )
    unexpected_image_load = Mock(
        side_effect=AssertionError('Publication metadata attempted to load an image')
    )
    monkeypatch.setattr(
        'reportlab.platypus.paraparser.ImageReader',
        unexpected_image_load,
    )

    with Flask(__name__).app_context():
        output = pdf_generator.generate_pdf(publication, [])

    assert output.getvalue().startswith(b'%PDF')
    unexpected_image_load.assert_not_called()


def test_pdf_rejects_untrusted_layout_marker_sources(monkeypatch, tmp_path):
    monkeypatch.setattr(pdf_generator, 'get_export_branding_settings', lambda: {'pdf_cover_background': '__none__'})
    url = 'http://127.0.0.1:8080/private'
    marker = pdf_generator._encode_pdf_layout_marker({
        'src': url, 'width': 100, 'height': 100, 'mode': 'float',
    })
    assert convert_markdown_to_pdf_paragraphs(marker) == [marker]
    image = Mock(side_effect=AssertionError('Untrusted URL reached ReportLab'))
    monkeypatch.setattr(pdf_generator, 'Image', image)
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    with Flask(__name__).app_context():
        pdf = pdf_generator.generate_pdf(publication, [
            {'id': 1, 'title': 'Topic', 'content': marker, 'children': []},
        ])
    assert pdf.getvalue().startswith(b'%PDF')
    image.assert_not_called()


@pytest.mark.parametrize(
    'link_markup',
    [
        '<a href="/topics/4/edit">Create a project</a>',
        '[Create a project](/topics/4/edit)',
    ],
)
def test_published_topic_links_in_numbered_lists_use_pdf_anchors(link_markup):
    tree = [
        {
            'id': 42,
            'topic_id': 4,
            'children': [{'id': 81, 'topic_id': 8, 'children': []}],
        },
    ]
    topic_anchors = pdf_generator._collect_topic_anchors(tree)

    paragraphs = convert_markdown_to_pdf_paragraphs(
        f'<ol><li>{link_markup}.</li></ol>',
        topic_anchors=topic_anchors,
    )

    assert paragraphs == [
        '__ORDERED__1__:<link href="#node_42">Create a project</link>.'
    ]


def test_wrapped_markdown_list_item_is_one_pdf_paragraph():
    paragraphs = convert_markdown_to_pdf_paragraphs(
        '- First part of the item\n'
        '  continuation of the item\n'
        '- Next item'
    )

    assert paragraphs == [
        '__BULLET__:First part of the item continuation of the item',
        '__BULLET__:Next item',
    ]


def test_web_links_in_paragraphs_and_bullets_create_pdf_annotations(monkeypatch):
    url = 'https://example.com/docs?guide=pdf&lang=en'
    markdown = f'- [Import Guide]({url})\n\nSee <a href="{url.replace("&", "&amp;")}">the guide</a>.'
    paragraphs = convert_markdown_to_pdf_paragraphs(markdown)
    escaped_url = url.replace('&', '&amp;')
    assert paragraphs == [
        f'__BULLET__:<link href="{escaped_url}">Import Guide</link>',
        f'See <link href="{escaped_url}">the guide</link>.',
    ]

    monkeypatch.setattr(pdf_generator, 'get_export_branding_settings', lambda: {'pdf_cover_background': '__none__'})
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': markdown, 'children': []}]
    with Flask(__name__).app_context():
        pdf = pdf_generator.generate_pdf(publication, tree)

    assert pdf.getvalue().count(f'/URI ({url})'.encode()) == 2


def test_pdf_cover_treats_publication_metadata_as_text(monkeypatch):
    monkeypatch.setattr(pdf_generator, 'get_export_branding_settings', lambda: {'pdf_cover_background': '__none__'})
    payload = '<img src="http://127.0.0.1:8123/private"/>'
    publication = SimpleNamespace(id=1, title=payload, description=payload, form_number='1')

    def reject_image(*args, **kwargs):
        raise AssertionError('Publication metadata attempted to load an image')

    monkeypatch.setattr('reportlab.platypus.paraparser.ImageReader', reject_image)
    with Flask(__name__).app_context():
        output = pdf_generator.generate_pdf(publication, [])

    assert output.getvalue().startswith(b'%PDF')


def test_pdf_local_image_resolution_stays_inside_allowed_roots(monkeypatch, tmp_path):
    root = tmp_path / 'images'
    root.mkdir()
    image = root / 'safe.png'
    image.write_bytes(b'image')
    secret = tmp_path / 'secret.png'
    secret.write_bytes(b'secret')
    (root / 'link.png').symlink_to(secret)
    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(root))
    with Flask(__name__).app_context():
        assert pdf_generator._resolve_local_image_path_for_pdf('/images/safe.png') == str(image)
        assert pdf_generator._resolve_local_image_path_for_pdf(str(image)) == str(image)
        assert pdf_generator._resolve_local_image_path_for_pdf(str(secret)) == ''
        assert pdf_generator._resolve_local_image_path_for_pdf('/images/../secret.png') == ''
        assert pdf_generator._resolve_local_image_path_for_pdf('/images/link.png') == ''


@pytest.mark.parametrize('content', [
    'Body text\n\n- Bullet item\n    - Nested bullet\n\n1. Numbered item',
    '<p>Body text</p><ul><li>Bullet item<ul><li>Nested bullet</li></ul></li></ul>'
    '<ol><li>Numbered item</li></ol>',
])
def test_pdf_first_level_lists_are_indented_from_body(monkeypatch, content):
    positions = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        text = paragraph.getPlainText()
        if text in ('Body text', '•\xa0\xa0Bullet item', '•\xa0\xa0Nested bullet', '1.\xa0\xa0Numbered item'):
            positions[text] = (x + paragraph.style.leftIndent + paragraph.style.firstLineIndent, paragraph.style)
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(pdf_generator, 'get_export_branding_settings', lambda: {'pdf_cover_background': '__none__'})
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]
    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    body = positions['Body text'][0]
    bullet, bullet_style = positions['•\xa0\xa0Bullet item']
    nested, _ = positions['•\xa0\xa0Nested bullet']
    numbered, numbered_style = positions['1.\xa0\xa0Numbered item']
    assert bullet == pytest.approx(body + PDFConfig.INDENTS['list_indent'])
    assert numbered == pytest.approx(bullet)
    assert nested == pytest.approx(bullet + PDFConfig.INDENTS['content_per_level'])
    assert bullet_style.firstLineIndent < 0
    assert numbered_style.firstLineIndent < 0


@pytest.mark.parametrize('content', [
    '1. Parent\n    1. Child\n    2. Next child\n        - Grandchild\n2. Next parent',
    '<ol><li>Parent<ol><li>Child</li><li>Next child<ul><li>Grandchild</li></ul></li></ol></li>'
    '<li>Next parent</li></ol>',
])
def test_pdf_nested_lists_preserve_indentation_and_numbering(monkeypatch, content):
    items = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        style = paragraph.style
        if style.name.startswith(('BulletItem', 'NumberedItem')):
            items[paragraph.getPlainText()] = x + style.leftIndent + style.firstLineIndent
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(pdf_generator, 'get_export_branding_settings', lambda: {'pdf_cover_background': '__none__'})
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]
    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    parent, child, next_child, grandchild, next_parent = (
        '1.\xa0\xa0Parent', 'a.\xa0\xa0Child', 'b.\xa0\xa0Next child',
        '•\xa0\xa0Grandchild', '2.\xa0\xa0Next parent',
    )
    assert list(items) == [parent, child, next_child, grandchild, next_parent]
    assert items[parent] == pytest.approx(items[next_parent])
    assert items[child] == pytest.approx(items[next_child])
    assert items[grandchild] > items[child] > items[parent]


@pytest.mark.parametrize('container_markup', [
    (
        '<ol><li data-list-level="1">Parent item</li></ol>\n'
        '<p>{image}</p>\n'
        '<ol><li data-list-level="2" style="margin-left:1.5rem">'
        'Child item</li></ol>'
    ),
    (
        '1. Parent item\n'
        '{image}\n'
        '    1. Child item'
    ),
])
def test_image_between_list_levels_preserves_child_depth(tmp_path, container_markup):
    image_path = _image_path(tmp_path)
    image_tag = f'<img src="{image_path}" alt="Example">'
    paragraphs = convert_markdown_to_pdf_paragraphs(
        container_markup.format(image=image_tag)
    )

    assert paragraphs[0] == '__ORDERED__1__:Parent item'
    assert any(item.startswith('__PDF_IMG__:') for item in paragraphs)
    assert paragraphs[-1] == '__ORDERED__1__1__:Child item'


def test_image_between_list_levels_renders_child_as_nested_list(monkeypatch, tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        '<ol><li data-list-level="1">Parent item</li></ol>'
        f'<p><img src="{image_path}" alt="Example"></p>'
        '<ol><li data-list-level="2" style="margin-left:1.5rem;'
        'list-style-type:lower-alpha">Child item</li></ol>'
    )
    positions = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        if paragraph.getPlainText() in (
            '1.\xa0\xa0Parent item',
            'a.\xa0\xa0Child item',
        ):
            positions[paragraph.getPlainText()] = paragraph.style.leftIndent
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]

    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    assert set(positions) == {'1.\xa0\xa0Parent item', 'a.\xa0\xa0Child item'}
    assert positions['a.\xa0\xa0Child item'] > positions['1.\xa0\xa0Parent item']


def test_nested_html_list_keeps_explicit_numbers_and_parent_sequence():
    content = (
        '<ol start="7"><li>Parent<ol start="3"><li>Child</li>'
        '<li value="9">Another child</li></ol></li><li>Next parent</li></ol>'
    )
    assert convert_markdown_to_pdf_paragraphs(content) == [
        '__ORDERED__7__:Parent',
        '__ORDERED__3__1__:Child',
        '__ORDERED__9__1__:Another child',
        '__ORDERED__8__:Next parent',
    ]


@pytest.mark.parametrize(
    'content',
    [
        (
            'The Text features include:<br>'
            '<strong>Bold.</strong> Apply bold formatting to the selected text.<br>'
            '<strong>Italics.</strong> Italicize the selected text.'
        ),
        (
            '<div>The Text features include:</div>'
            '<div><strong>Bold.</strong> Apply bold formatting to the selected text.</div>'
            '<div><strong>Italics.</strong> Italicize the selected text.</div>'
        ),
    ],
)
def test_pdf_preserves_html_line_breaks_in_editor_text(content):
    sanitized = pdf_generator._pdf_sanitize_text(content)

    assert convert_markdown_to_pdf_paragraphs(sanitized) == [
        'The Text features include:<br/>'
        '<b>Bold.</b> Apply bold formatting to the selected text.<br/>'
        '<b>Italics.</b> Italicize the selected text.'
    ]


def test_pdf_preserves_adjacent_indented_html_paragraphs(monkeypatch):
    content = (
        '<p style="margin-left: 40px">The wrapping options are:</p>'
        '<p style="margin-left: 40px"><strong>Above and below.</strong> '
        'No text will appear on either side of the image.</p>'
        '<p style="margin-left: 40px"><strong>Text left of image.</strong> '
        'Text will only appear to the left of the image.</p>'
        '<p style="margin-left: 40px"><strong>Watermark.</strong> '
        'Text appears on top of the image.</p>'
    )

    assert convert_markdown_to_pdf_paragraphs(content) == [
        '__PDF_INDENT__30__:The wrapping options are:',
        '__PDF_INDENT__30__:<b>Above and below.</b> No text will appear on either side of the image.',
        '__PDF_INDENT__30__:<b>Text left of image.</b> Text will only appear to the left of the image.',
        '__PDF_INDENT__30__:<b>Watermark.</b> Text appears on top of the image.',
    ]

    rendered = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        plain_text = paragraph.getPlainText()
        if plain_text.startswith(('The wrapping options', 'Above and below.')):
            rendered[plain_text] = paragraph.style.leftIndent
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]
    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    assert len(rendered) == 2
    assert all(indent == pytest.approx(30) for indent in rendered.values())


def test_pdf_keeps_explanatory_paragraph_with_following_image(monkeypatch, tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        '<p>The next image illustrates the selected wrapping option.</p>'
        f'<p><img src="{image_path}" width="120" height="80"></p>'
    )
    keep_with_next = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        if paragraph.getPlainText().startswith('The next image illustrates'):
            keep_with_next['value'] = paragraph.style.keepWithNext
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]

    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    assert keep_with_next == {'value': 1}


def test_default_pdf_palette_uses_neutral_heading_colors():
    heading_keys = ('h1_color', 'h2_color', 'h3_color', 'h4_color', 'h5_color')

    for key in heading_keys:
        heading_color = PDFConfig.COLORS[key]
        assert heading_color.red == heading_color.green == heading_color.blue


def test_flat_editor_ordered_list_levels_preserve_numbering_and_depth(monkeypatch):
    content = (
        '<ol>'
        '<li data-list-level="1" style="list-style-type: decimal">First</li>'
        '<li data-list-level="2" style="margin-left: 1.5rem; list-style-type: lower-alpha">Child A</li>'
        '<li data-list-level="2" style="margin-left: 1.5rem; list-style-type: lower-alpha">Child B</li>'
        '<li data-list-level="3" style="margin-left: 3rem; list-style-type: lower-roman">Grandchild</li>'
        '<li data-list-level="1" style="list-style-type: decimal">Second</li>'
        '</ol>'
    )

    assert convert_markdown_to_pdf_paragraphs(content) == [
        '__ORDERED__1__:First',
        '__ORDERED__1__1__:Child A',
        '__ORDERED__2__1__:Child B',
        '__ORDERED__1__2__:Grandchild',
        '__ORDERED__2__:Second',
    ]

    positions = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        positions[paragraph.getPlainText()] = paragraph.style.leftIndent
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]

    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    assert '1.\xa0\xa0First' in positions
    assert 'a.\xa0\xa0Child A' in positions
    assert 'b.\xa0\xa0Child B' in positions
    assert 'i.\xa0\xa0Grandchild' in positions
    assert positions['a.\xa0\xa0Child A'] > positions['1.\xa0\xa0First']
    assert positions['i.\xa0\xa0Grandchild'] > positions['a.\xa0\xa0Child A']


def test_image_layout_markers_preserve_float_and_overlay_text(tmp_path):
    image_path = _image_path(tmp_path)
    cases = [
        (
            f'Before <img src="{image_path}" style="float: left" width="120" height="80"> after',
            'float',
            'left',
            'Before after',
            False,
        ),
        (
            f'<img src="{image_path}" style="position: absolute; z-index: 1" width="120" height="80"> overlay text',
            'overlay',
            'right',
            'overlay text',
            True,
        ),
        (
            f'<img src="{image_path}" style="position: absolute; z-index: -1" width="120" height="80"> overlay text',
            'overlay',
            'right',
            'overlay text',
            False,
        ),
    ]

    for content, mode, side, expected_text, image_on_top in cases:
        paragraphs = convert_markdown_to_pdf_paragraphs(content)
        marker = next(item for item in paragraphs if item.startswith('__PDF_LAYOUT_IMG__:'))
        payload = _decode_pdf_layout_marker(marker)

        assert payload['mode'] == mode
        assert payload['side'] == side
        assert payload['text'] == expected_text
        assert payload['image_on_top'] is image_on_top


def test_uppercase_single_quoted_image_attributes_are_parsed(tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        f"<IMG SRC='{image_path}' STYLE='float: left' WIDTH='60' HEIGHT='40'> "
        'Text beside the image.'
    )

    paragraphs = convert_markdown_to_pdf_paragraphs(content)
    marker = next(item for item in paragraphs if item.startswith('__PDF_LAYOUT_IMG__:'))
    payload = _decode_pdf_layout_marker(marker)

    assert payload['src'] == image_path
    assert payload['mode'] == 'float'
    assert payload['side'] == 'left'
    assert payload['text'] == 'Text beside the image.'
    assert payload['width'] == 60
    assert payload['height'] == 40


def test_multiline_image_tag_is_parsed_as_one_image(tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        f"<img\n src='{image_path}'\n style='float: left'\n"
        " width='60' height='40'> Text beside the image."
    )

    paragraphs = convert_markdown_to_pdf_paragraphs(content)
    marker = next(item for item in paragraphs if item.startswith('__PDF_LAYOUT_IMG__:'))
    payload = _decode_pdf_layout_marker(marker)

    assert payload['src'] == image_path
    assert payload['mode'] == 'float'
    assert payload['side'] == 'left'
    assert payload['text'] == 'Text beside the image.'
    assert payload['width'] == 60
    assert payload['height'] == 40


def test_image_inside_markdown_list_is_parsed(tmp_path):
    image_path = _image_path(tmp_path)
    content = f"- Text before <img src='{image_path}' style='float: left'> text after"

    paragraphs = convert_markdown_to_pdf_paragraphs(content)

    assert any(item.startswith('__PDF_LAYOUT_IMG__:') for item in paragraphs)


def test_layout_image_marker_survives_long_trailing_text(tmp_path):
    trailing_text = 'x' * 285
    for extra_path_length in range(3):
        image_path = tmp_path / (
            f'layout-{extra_path_length}' + ('x' * extra_path_length) + '.png'
        )
        PILImage.new('RGB', (120, 80), 'blue').save(image_path)
        content = (
            f'<img src="{image_path}" style="width:25%;height:auto;float:left">'
            f'{trailing_text}'
        )

        paragraphs = convert_markdown_to_pdf_paragraphs(content)
        marker = next(
            item for item in paragraphs if item.startswith('__PDF_LAYOUT_IMG__:')
        )
        payload = _decode_pdf_layout_marker(marker)

        assert payload['mode'] == 'float'
        assert payload['text'] == trailing_text


def test_watermark_text_is_top_aligned_over_image():
    image = Mock()
    paragraph = Mock()
    paragraph.wrap.return_value = (84, 30)
    canvas = Mock()
    flowable = _OverlayImageFlowable(
        image,
        paragraph,
        100,
        200,
        padding=8,
        image_opacity=0.18,
    )
    flowable.wrap(100, 200)
    flowable.canv = canvas

    flowable.draw()

    paragraph.drawOn.assert_called_once_with(canvas, 8, 162)
    canvas.setFillAlpha.assert_called_once_with(0.18)


def test_watermark_reserves_space_for_text_taller_than_image():
    image = Mock()
    paragraph = Mock()
    paragraph.wrap.return_value = (84, 180)
    canvas = Mock()
    flowable = _OverlayImageFlowable(image, paragraph, 100, 80, padding=8)

    assert flowable.wrap(100, 300) == (100, 196)
    flowable.canv = canvas
    flowable.draw()

    image.drawOn.assert_called_once_with(canvas, 0, 116)
    paragraph.drawOn.assert_called_once_with(canvas, 8, 8)


@pytest.mark.parametrize('alignment, image_x', [('left', 0), ('center', 100), ('right', 200)])
def test_watermark_uses_page_width_and_preserves_image_alignment(alignment, image_x):
    image = Mock()
    paragraph = Mock()
    paragraph.wrap.return_value = (284, 30)
    canvas = Mock()
    flowable = _OverlayImageFlowable(
        image, paragraph, 100, 80, padding=8, image_alignment=alignment,
    )

    assert flowable.wrap(300, 400) == (300, 80)
    paragraph.wrap.assert_called_once_with(284, 400)
    flowable.canv = canvas
    flowable.draw()

    image.drawOn.assert_called_once_with(canvas, image_x, 0)


def test_watermark_text_can_continue_across_pdf_pages(monkeypatch, tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        f'<p><img src="{image_path}" data-sd-image-wrapping="watermark" '
        'width="120" height="80"></p>'
        f'<p>{"Long watermark text " * 1000}</p>'
        '<ul><li>Following list item</li></ul>'
    )
    overlay_pages = []
    draw = _OverlayImageFlowable.draw

    def record_overlay(flowable):
        overlay_pages.append((flowable.canv.getPageNumber(), flowable.image is not None))
        return draw(flowable)

    monkeypatch.setattr(_OverlayImageFlowable, 'draw', record_overlay)
    monkeypatch.setattr(pdf_generator, 'get_export_branding_settings', lambda: {'pdf_cover_background': '__none__'})
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]
    with Flask(__name__).app_context():
        pdf = pdf_generator.generate_pdf(publication, tree)

    assert pdf.getvalue().startswith(b'%PDF')
    assert len(overlay_pages) > 1
    assert overlay_pages[0][1] is True
    image_pages = [page for page, has_image in overlay_pages if has_image]
    assert len(set(image_pages)) == 1
    assert any(not has_image and page > image_pages[0] for page, has_image in overlay_pages)


def test_wrapped_editor_image_respects_saved_size_option(tmp_path):
    image_path = tmp_path / 'large-layout-image.png'
    PILImage.new('RGB', (1200, 800), 'blue').save(image_path)

    cases = [
        ('original', 180),
        ('25%', 100),
        ('50%', 200),
        ('75%', 300),
    ]
    for size, expected_width in cases:
        paragraphs = convert_markdown_to_pdf_paragraphs(
            f'<img src="{image_path}" data-sd-image-size="{size}" style="float:left">'
        )
        marker = next(item for item in paragraphs if item.startswith('__PDF_LAYOUT_IMG__:'))
        payload = _decode_pdf_layout_marker(marker)

        assert payload['width'] == expected_width
        assert payload['height'] == int(800 * expected_width / 1200)


def test_pdf_image_flowable_prefers_css_width_over_legacy_dimensions(tmp_path):
    image_path = _image_path(tmp_path)

    for css_width, expected_width in [('25%', 100), ('50%', 200), ('75%', 300), ('180px', 135)]:
        paragraphs = convert_markdown_to_pdf_paragraphs(
            f'<img src="{image_path}" width="600" height="400" style="width:{css_width};height:auto">'
        )
        marker = next(item for item in paragraphs if item.startswith('__PDF_IMG__:'))
        _, _src, width, height = marker.split(':', 3)

        assert int(width) == expected_width
        assert int(height) == int(80 * expected_width / 120)


def test_original_image_pixels_are_converted_to_pdf_points(tmp_path):
    image_path = tmp_path / 'original-size.png'
    PILImage.new('RGB', (400, 200), 'blue').save(image_path)

    for content in (
        f'<img src="{image_path}" data-sd-image-size="original">',
        (
            f'<img src="{image_path}" data-sd-image-size="original" '
            'style="width:400px;height:200px">'
        ),
    ):
        paragraphs = convert_markdown_to_pdf_paragraphs(content)
        marker = next(
            item for item in paragraphs if item.startswith('__PDF_IMG__:')
        )
        _, _src, width, height = marker.split(':', 3)

        assert int(width) == 300
        assert int(height) == 150


def test_absolute_app_image_url_resolves_from_local_storage(tmp_path, monkeypatch):
    image_path = tmp_path / 'inserted-image.png'
    PILImage.new('RGB', (120, 80), 'blue').save(image_path)
    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(tmp_path))
    monkeypatch.setattr(
        pdf_generator,
        '_download_image_for_pdf',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError('should resolve locally')),
    )

    resolved = pdf_generator._resolve_pdf_image_source(
        'https://app.example.test/images/inserted-image.png?cache=1',
        str(tmp_path),
    )

    assert resolved == str(image_path)


def test_canonical_import_image_with_word_dimensions_is_embedded_in_pdf(tmp_path, monkeypatch):
    storage_root = tmp_path / 'images'
    image_path = storage_root / 'imports' / '12' / 'image1_7e7394d5.png'
    image_path.parent.mkdir(parents=True)
    PILImage.new('RGB', (512, 512), 'blue').save(image_path)
    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(storage_root))

    with Flask(__name__).app_context():
        paragraphs = convert_markdown_to_pdf_paragraphs(
            '<img src="/images/imports/12/image1_7e7394d5.png" '
            'style="width:2.08333in;height:2.08333in">',
            temp_dir=str(tmp_path),
        )

    marker = next(item for item in paragraphs if item.startswith('__PDF_IMG__:'))
    _, resolved_path, width, height = marker.split(':', 3)
    assert resolved_path == str(image_path)
    assert int(width) == 149
    assert int(height) == 149

    output_path = tmp_path / 'canonical-import-image.pdf'
    SimpleDocTemplate(str(output_path), pagesize=letter).build([
        Image(resolved_path, width=int(width), height=int(height)),
    ])

    assert b'/Subtype /Image' in output_path.read_bytes()


def test_embedded_data_image_is_decoded_and_rendered_in_pdf(tmp_path):
    source_path = _image_path(tmp_path)
    with open(source_path, 'rb') as source_file:
        image_data = base64.b64encode(source_file.read()).decode('ascii')
    data_url = f'data:image/png;base64,{image_data}'
    paragraphs = convert_markdown_to_pdf_paragraphs(
        f'<img src="{data_url}" style="width:50%;height:auto">',
        temp_dir=str(tmp_path),
    )

    marker = next(item for item in paragraphs if item.startswith('__PDF_IMG__:'))
    _, image_path, width, height = marker.split(':', 3)
    assert int(width) == 200
    assert int(height) == 133

    output_path = tmp_path / 'embedded-image.pdf'
    SimpleDocTemplate(str(output_path), pagesize=letter).build([
        Image(image_path, width=int(width), height=int(height)),
    ])
    assert output_path.exists()
    assert os.path.getsize(output_path) > 0


def test_pdf_image_download_rejects_private_url(tmp_path, monkeypatch):
    connections = []
    monkeypatch.setattr(
        pdf_generator,
        '_new_pinned_connection',
        lambda *args, **kwargs: connections.append(True),
    )

    assert pdf_generator._download_image_for_pdf(
        'http://127.0.0.1/admin',
        str(tmp_path),
    ) == ''
    assert connections == []


def test_pdf_image_download_pins_validated_address(monkeypatch):
    dns_calls = []
    pinned_addresses = []

    def fake_getaddrinfo(host, port, type):
        dns_calls.append((host, port, type))
        address = '93.184.216.34' if len(dns_calls) == 1 else '127.0.0.1'
        return [(2, 1, 6, '', (address, port))]

    class FakeResponse:
        status = 200

        @staticmethod
        def getheaders():
            return [('content-type', 'image/png')]

        @staticmethod
        def read(_limit):
            return b'image'

    class FakeConnection:
        def __init__(self, _parsed_url, address, timeout):
            pinned_addresses.append(address)

        @staticmethod
        def request(*_args, **_kwargs):
            return None

        @staticmethod
        def getresponse():
            return FakeResponse()

        @staticmethod
        def close():
            return None

    monkeypatch.setattr(pdf_generator.socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(pdf_generator, '_new_pinned_connection', FakeConnection)

    assert pdf_generator._fetch_public_http_url(
        'https://rebind.example/image.png'
    ) == (200, {'content-type': 'image/png'}, b'image')
    assert len(dns_calls) == 1
    assert pinned_addresses == ['93.184.216.34']


def test_imported_remote_image_url_resolves_to_downloaded_file(tmp_path, monkeypatch):
    image_path = _image_path(tmp_path)
    public_url = '/images/imports/9/image3_511f306e.png'
    image_record = SimpleNamespace(
        backend_path='',
        frontend_path='https://cdn.example.com/images/imports/9/image3_511f306e.png',
        public_url=public_url,
    )
    monkeypatch.setattr(pdf_generator, '_resolve_local_image_path_for_pdf', lambda _src: '')
    monkeypatch.setattr(pdf_generator, '_get_import_image_for_pdf', lambda _src: image_record)
    monkeypatch.setattr(pdf_generator, '_download_image_for_pdf', lambda _url, _temp_dir: image_path)

    assert pdf_generator._resolve_pdf_image_source(public_url, str(tmp_path)) == image_path


def test_imported_image_resolves_through_configured_storage_backend(tmp_path, monkeypatch):
    image_bytes = base64.b64decode(
        'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j'
        'mZkAAAAASUVORK5CYII='
    )
    image_record = SimpleNamespace(
        backend_path='images/imports/12/image1_7e7394d5.png',
        frontend_path='',
        public_url='/images/imports/12/image1_7e7394d5.png',
        filename='image1_7e7394d5.png',
        mime_type='image/png',
    )
    storage = SimpleNamespace(read_file=lambda path: image_bytes)
    monkeypatch.setattr(pdf_generator, '_resolve_local_image_path_for_pdf', lambda _src: '')
    monkeypatch.setattr(pdf_generator, '_get_import_image_for_pdf', lambda _src: image_record)
    monkeypatch.setattr('backend.utils.storage.get_storage_backend', lambda: storage)

    resolved = pdf_generator._resolve_pdf_image_source(
        image_record.public_url, str(tmp_path)
    )

    assert resolved.endswith('.png')
    with PILImage.open(resolved) as image:
        assert image.size == (1, 1)


def test_legacy_pandoc_image_path_resolves_by_basename(tmp_path):
    image_path = tmp_path / 'imports' / '42' / 'pdf_legacy_basename_image.png'
    image_path.parent.mkdir(parents=True)
    PILImage.new('RGB', (120, 80), 'blue').save(image_path)

    with Flask(__name__).app_context():
        resolved = pdf_generator._resolve_pdf_image_source(
            'media/pdf_legacy_basename_image.png',
            str(tmp_path),
        )

    assert resolved
    with PILImage.open(resolved) as resolved_image:
        assert resolved_image.size == (120, 80)


def test_svg_content_image_is_rasterized_for_pdf(tmp_path, monkeypatch):
    svg_path = tmp_path / 'topic-image.svg'
    svg_path.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>')

    def fake_svg2png(url, write_to, **kwargs):
        PILImage.new('RGB', (120, 80), 'blue').save(write_to, format='PNG')

    monkeypatch.setitem(
        sys.modules,
        'cairosvg',
        SimpleNamespace(svg2png=fake_svg2png),
    )

    paragraphs = convert_markdown_to_pdf_paragraphs(
        f'<img src="{svg_path}" width="120" height="80">',
        temp_dir=str(tmp_path),
    )

    image_marker = next(item for item in paragraphs if item.startswith('__PDF_IMG__:'))
    image_path = image_marker.split(':', 3)[1]
    assert image_path.endswith('.png')
    assert os.path.exists(image_path)

    output_path = tmp_path / 'svg-content.pdf'
    SimpleDocTemplate(str(output_path), pagesize=letter).build([
        Image(image_path, width=120, height=80),
    ])
    assert output_path.exists()
    assert os.path.getsize(output_path) > 0


def test_downloaded_svg_keeps_its_format_for_pdf_rasterization(tmp_path, monkeypatch):
    monkeypatch.setattr(
        pdf_generator,
        '_fetch_public_http_url',
        lambda _url: (200, {'content-type': 'image/svg+xml'}, b'<svg></svg>'),
    )

    downloaded_path = pdf_generator._download_image_for_pdf(
        'https://cdn.example.com/topic-image.svg', str(tmp_path)
    )

    assert downloaded_path.endswith('.svg')
    assert open(downloaded_path, 'rb').read() == b'<svg></svg>'


def test_pdf_image_download_rejects_private_url(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(pdf_generator, '_new_pinned_connection', lambda *_args, **_kwargs: calls.append(True))

    assert pdf_generator._download_image_for_pdf(
        'http://127.0.0.1/admin', str(tmp_path)
    ) == ''
    assert calls == []


def test_pdf_image_download_uses_the_ip_it_validated(monkeypatch):
    dns_calls = []
    pinned_addresses = []

    def fake_getaddrinfo(host, port, type):
        dns_calls.append((host, port, type))
        address = '93.184.216.34' if len(dns_calls) == 1 else '127.0.0.1'
        return [(2, 1, 6, '', (address, port))]

    class FakeResponse:
        status = 200

        @staticmethod
        def getheaders():
            return [('content-type', 'image/png')]

        @staticmethod
        def read(_limit):
            return b'image'

    class FakeConnection:
        def __init__(self, _parsed_url, address, timeout):
            pinned_addresses.append(address)

        @staticmethod
        def request(*_args, **_kwargs):
            return None

        @staticmethod
        def getresponse():
            return FakeResponse()

        @staticmethod
        def close():
            return None

    monkeypatch.setattr(pdf_generator.socket, 'getaddrinfo', fake_getaddrinfo)
    monkeypatch.setattr(pdf_generator, '_new_pinned_connection', FakeConnection)

    result = pdf_generator._fetch_public_http_url('https://rebind.example/image.png')

    assert result == (200, {'content-type': 'image/png'}, b'image')
    assert len(dns_calls) == 1
    assert pinned_addresses == ['93.184.216.34']


def test_image_layout_flowables_build_pdf(tmp_path):
    image_path = _image_path(tmp_path)
    output_path = tmp_path / 'layout.pdf'
    styles = getSampleStyleSheet()
    image = Image(image_path, width=120, height=80)

    story = [
        ImageAndFlowables(
            image,
            [Paragraph('Text on the right.', styles['BodyText'])],
            imageSide='left',
        ),
        ImageAndFlowables(
            image,
            [Paragraph('Text wraps around the image.', styles['BodyText'])],
            imageSide='right',
        ),
        _OverlayImageFlowable(
            image,
            Paragraph('Text overlays the image.', styles['BodyText']),
            120,
            80,
        ),
    ]
    SimpleDocTemplate(str(output_path), pagesize=letter).build(story)

    assert output_path.exists()
    assert os.path.getsize(output_path) > 0


@pytest.mark.parametrize('image_size', [(612, 792), (100, 100), (100, 200)])
def test_pdf_cover_image_fills_page_without_distortion(tmp_path, image_size):
    image_path = tmp_path / 'cover.png'
    PILImage.new('RGB', image_size, 'blue').save(image_path)
    output = BytesIO()
    doc = pdf_generator.BackgroundImageDocTemplate(
        output, background_image_path=str(image_path), pagesize=letter,
    )
    canvas = Canvas(output, pagesize=letter)

    doc.add_title_page_with_footer(canvas, doc)

    image_transform = re.search(r'^(.+) cm\n/FormXob\.\S+ Do$', canvas.getCurrentPageContent(), re.M)
    assert image_transform is not None
    width, _, _, height, x, y = map(float, image_transform[1].split())
    page_width, page_height = letter
    assert width >= page_width
    assert height >= page_height
    assert min(width / page_width, height / page_height) == pytest.approx(1)
    assert width / height == pytest.approx(image_size[0] / image_size[1])
    assert 2 * x + width == pytest.approx(page_width)
    assert 2 * y + height == pytest.approx(page_height)


@pytest.mark.parametrize('template_class, footer_y', [
    (pdf_generator.HeaderDocTemplate, 73.355932),
    (pdf_generator.BackgroundImageDocTemplate, 67.355932),
])
@pytest.mark.parametrize('placement, expected_x', [
    (None, 18),
    ('top-left', 18),
    ('top-center', 234),
    ('top-right', 450),
    ('bottom-center', 234),
    ('bottom-right', 450),
])
def test_pdf_cover_logo_placement(tmp_path, monkeypatch, template_class, footer_y, placement, expected_x):
    logo = tmp_path / 'cover-logo.png'
    PILImage.new('RGB', (177, 100), 'blue').save(logo)
    settings = {'export_pdf_title_logo': str(logo)}
    if placement is not None:
        settings['export_branding_templates'] = json.dumps([
            {'name': 'Cover', 'settings': {'export_pdf_cover_logo_placement': placement}},
        ])
    monkeypatch.setattr(export_branding, 'get_setting', lambda key, default: settings.get(key, default))
    branding = export_branding.get_export_branding_settings('Cover' if placement else '')
    output = BytesIO()
    doc = template_class(
        output, publication=SimpleNamespace(id=1, form_number='1'), branding=branding, pagesize=letter,
    )
    canvas = Canvas(output, pagesize=letter)
    doc.add_title_page_with_footer(canvas, doc)

    page = canvas.getCurrentPageContent()
    transform = re.search(r'^(.+) cm\n/FormXob\.\S+ Do$', page, re.M)
    assert transform is not None
    width, _, _, height, x, y = map(float, transform[1].split())
    assert width == pytest.approx(144)
    assert x == pytest.approx(expected_x)
    footer = re.search(r'([\d.]+) Tm \(Form: 1\)', page)
    assert footer is not None
    assert float(footer[1]) == pytest.approx(footer_y, abs=0.001)
    if placement and placement.startswith('top-'):
        assert y + height == pytest.approx(letter[1] - 18, abs=0.001)
    elif placement:
        assert y >= footer_y + 9
        assert y + height < letter[1] / 2
    else:
        assert y == pytest.approx(18)


@pytest.mark.parametrize(
    'default_alignment, default_color, template, with_background, centered, expected_colors',
    [
        (None, None, None, False, False, ('#222222', '#4a4a4a')),
        ('center', '005a9c', None, False, True, ('#005a9c', '#005a9c')),
        ('right', '#ffffff', {
            'export_pdf_cover_text_alignment': 'center',
            'export_pdf_cover_text_color': '#112e51',
        }, True, True, ('#112e51', '#112e51')),
        ('center', '#005a9c', {}, True, False, ('#ffffff', '#ffffff')),
    ],
)
def test_pdf_cover_text_style(
    tmp_path, monkeypatch, default_alignment, default_color, template, with_background, centered, expected_colors,
):
    settings = {'export_pdf_cover_background': '__none__'}
    if with_background:
        settings['export_pdf_cover_background'] = _image_path(tmp_path)
    if default_alignment:
        settings['export_pdf_cover_text_alignment'] = default_alignment
    if default_color is not None:
        settings['export_pdf_cover_text_color'] = default_color
    if template is not None:
        settings['export_branding_templates'] = json.dumps([{'name': 'Test', 'settings': template}])
    monkeypatch.setattr(export_branding, 'get_setting', lambda key, default: settings.get(key, default))
    title, subtitle = 'Cover test title', 'Cover test subtitle'
    publication = SimpleNamespace(
        id=1, title=title, description=subtitle, form_number='1',
        branding_template_name='Test' if template is not None else '',
    )
    tree = [{'id': 1, 'title': 'Topic', 'content': 'Body text', 'children': []}]
    text_edges = {}
    text_colors = {}
    draw_on = Paragraph.drawOn

    def record_cover_text(paragraph, canvas, x, y, _sW=0):
        before = len(canvas.getCurrentPageContent())
        draw_on(paragraph, canvas, x, y, _sW)
        if canvas.getPageNumber() == 1 and paragraph.text in (title, subtitle):
            emitted = canvas.getCurrentPageContent()[before:]
            offset = re.search(r'([\d.]+) 0 Td \(', emitted)
            assert offset is not None
            left = x + float(offset[1])
            style = paragraph.style
            width = canvas.stringWidth(paragraph.text, style.fontName, style.fontSize)
            text_edges[paragraph.text] = (left, left + width)
            fill = re.search(r'^([\d.]+ [\d.]+ [\d.]+) rg$', emitted, re.M)
            assert fill is not None
            text_colors[paragraph.text] = tuple(map(float, fill[1].split()))

    monkeypatch.setattr(Paragraph, 'drawOn', record_cover_text)
    with Flask(__name__).app_context():
        pdf = pdf_generator.generate_pdf(publication, tree)

    assert pdf.getvalue().startswith(b'%PDF')
    assert set(text_edges) == {title, subtitle}
    for text, expected_color in zip((title, subtitle), expected_colors):
        rgb = tuple(int(expected_color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        assert text_colors[text] == pytest.approx(rgb, abs=1e-6)
    for left, right in text_edges.values():
        if centered:
            assert (left + right) / 2 == pytest.approx(letter[0] / 2, abs=0.01)
        else:
            assert right == pytest.approx(570, abs=0.01)


@pytest.mark.parametrize('template, with_subtitle, centered', [
    (None, False, True),
    ({'export_pdf_cover_text_vertical_alignment': 'center'}, True, True),
    ({}, True, False),
])
def test_pdf_cover_vertical_alignment(tmp_path, monkeypatch, template, with_subtitle, centered):
    title = 'A cover title long enough to wrap onto multiple lines'
    subtitle = 'A subtitle that should stay with the title and wrap across multiple lines as well' if with_subtitle else ''
    settings = {
        'export_pdf_cover_background': '__none__',
        'export_pdf_cover_text_vertical_alignment': 'center',
    }
    if template is not None:
        settings['export_branding_templates'] = json.dumps([{'name': 'Cover', 'settings': template}])
        settings['export_pdf_cover_background'] = _image_path(tmp_path)
    monkeypatch.setattr(export_branding, 'get_setting', lambda key, default: settings.get(key, default))
    publication = SimpleNamespace(
        id=1, title=title, description=subtitle, form_number='1',
        branding_template_name='Cover' if template is not None else '',
    )
    tree = [{'id': 1, 'title': 'Topic', 'content': 'Body text', 'children': []}]
    bounds = {}
    draw_on = Paragraph.drawOn

    def record_position(paragraph, canvas, x, y, _sW=0):
        if paragraph.text in (title, subtitle):
            bounds[paragraph.text] = (y, y + paragraph.height, canvas.getPageNumber(), len(paragraph.blPara.lines))
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_position)
    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    assert bounds[title][3] > 1
    assert all(page == 1 for _, _, page, _ in bounds.values())
    top = bounds[title][1]
    if centered:
        bottom = bounds[subtitle if with_subtitle else title][0]
        assert (top + bottom) / 2 == pytest.approx(letter[1] / 2)
    else:
        assert top == pytest.approx(626.4)  # Unchanged cover header offset


@pytest.mark.parametrize('style', ['', 'float: left', 'position: absolute'])
@pytest.mark.parametrize('config_type', ['default', 'corporate', 'academic', 'compact', 'organization'])
def test_pdf_export_fits_tall_images_on_a_page(tmp_path, monkeypatch, style, config_type):
    image_path = tmp_path / 'tall.png'
    PILImage.new('RGB', (254, 4312), 'blue').save(image_path)
    small_image_path = _image_path(tmp_path)
    images = []

    def record_image(*args, **kwargs):
        image = Image(*args, **kwargs)
        images.append(image)
        return image

    monkeypatch.setattr(pdf_generator, 'Image', record_image)
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{
        'id': 1,
        'title': 'Topic',
        'content': (
            f'<img src="{image_path}" style="{style}"> Image text\n\n'
            f'<img src="{small_image_path}">'
        ),
        'children': [],
    }]

    with Flask(__name__).app_context():
        pdf = pdf_generator.generate_pdf(publication, tree, config_type)

    assert pdf.getvalue().startswith(b'%PDF')
    assert b'/Subtype /Image' in pdf.getvalue()
    tall_images = [image for image in images if image.filename == str(image_path)]
    small_images = [image for image in images if image.filename == small_image_path]
    assert tall_images and small_images
    for image in tall_images:
        assert 0 < image.drawHeight < 4312
        assert image.drawWidth / image.drawHeight == pytest.approx(254 / 4312)
    assert all((image.drawWidth, image.drawHeight) == (120, 80) for image in small_images)


def test_overlay_paragraphs_collect_until_structural_content(tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        f'<img src="{image_path}" style="position: absolute; z-index: -1" width="120" height="80">'
        '\n\nFirst paragraph with **inline formatting**.\n\n'
        'Second paragraph.\n\n## Next heading\n\n- list content'
    )
    paragraphs = convert_markdown_to_pdf_paragraphs(content)
    marker_index = next(
        index for index, item in enumerate(paragraphs)
        if item.startswith('__PDF_LAYOUT_IMG__:')
    )
    payload = _decode_pdf_layout_marker(paragraphs[marker_index])

    text, next_index = _collect_overlay_paragraphs(paragraphs, marker_index + 1)

    assert payload['mode'] == 'overlay'
    assert text == 'First paragraph with <b>inline formatting</b>.<br/><br/>Second paragraph.'
    assert paragraphs[next_index].startswith('<font face="Helvetica-Bold"')


def test_watermark_collects_following_indented_editor_paragraphs(tmp_path):
    image_path = _image_path(tmp_path)
    content = (
        f'<p><img src="{image_path}" data-sd-image-wrapping="watermark" '
        'data-sd-image-alignment="center" '
        'style="position:absolute;z-index:-1;top:0;left:50%;'
        'transform:translateX(-50%);opacity:0.18;width:120px" '
        'width="120" height="80"></p>'
        '<p style="margin-left: 40px">Watermark text.</p>'
        '<p style="margin-left: 40px">More explanatory text.</p>'
        '<p>Next section paragraph.</p>'
    )
    paragraphs = convert_markdown_to_pdf_paragraphs(content)
    marker_index = next(
        index for index, item in enumerate(paragraphs)
        if item.startswith('__PDF_LAYOUT_IMG__:')
    )
    payload = _decode_pdf_layout_marker(paragraphs[marker_index])

    text, next_index = _collect_overlay_paragraphs(
        paragraphs,
        marker_index + 1,
    )

    assert payload['side'] == 'center'
    assert payload['image_opacity'] == pytest.approx(0.18)
    assert text == 'Watermark text.<br/><br/>More explanatory text.<br/><br/>Next section paragraph.'
    assert next_index == len(paragraphs)


@pytest.mark.parametrize(
    'image_style',
    [
        'float: left',
        'position: absolute; z-index: -1; opacity: 0.18',
    ],
)
def test_pdf_keeps_explanatory_text_with_wrapped_images(
    monkeypatch,
    tmp_path,
    image_style,
):
    image_path = _image_path(tmp_path)
    content = (
        '<p>The image demonstrates the selected layout.</p>'
        f'<img src="{image_path}" style="{image_style}" '
        'width="120" height="80"> Image details.'
    )
    keep_with_next = {}
    draw_on = Paragraph.drawOn

    def record_paragraph(paragraph, canvas, x, y, _sW=0):
        if paragraph.getPlainText().startswith('The image demonstrates'):
            keep_with_next['value'] = paragraph.style.keepWithNext
        return draw_on(paragraph, canvas, x, y, _sW)

    monkeypatch.setattr(Paragraph, 'drawOn', record_paragraph)
    monkeypatch.setattr(
        pdf_generator,
        'get_export_branding_settings',
        lambda: {'pdf_cover_background': '__none__'},
    )
    publication = SimpleNamespace(id=1, title='Guide', description='', form_number='1')
    tree = [{'id': 1, 'title': 'Topic', 'content': content, 'children': []}]

    with Flask(__name__).app_context():
        pdf_generator.generate_pdf(publication, tree)

    assert keep_with_next == {'value': 1}
