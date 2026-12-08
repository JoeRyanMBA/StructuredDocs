import os
import sys
import types
import io
import zipfile
from pathlib import Path

from flask import Flask
import pytest

from backend.services import pdf_generator as pdf_generator_module
from backend.services import kb_generator as kb_generator_module
from backend.services.pdf_generator import convert_image_to_base64, convert_markdown_to_html
from backend.routes.import_handler import _extract_docx_media_fallback, _preserve_docx_image_wrapping
from backend.utils.image_handler import ImageHandler
from backend.utils.image_registry import build_import_image_basename_map, normalize_import_image_public_url, normalize_stale_temp_image_refs_in_content, normalize_stale_temp_image_refs_in_tree
from backend.utils.storage import LocalStorage, resolve_local_storage_root


def test_normalize_import_image_public_url_keeps_canonical_relative_path():
    assert normalize_import_image_public_url('/imports/5/image.png', document_id=5, filename='image.png') == '/images/imports/5/image.png'
    assert normalize_import_image_public_url('images/imports/5/image.png', document_id=5, filename='image.png') == '/images/imports/5/image.png'
    assert normalize_import_image_public_url('/images/imports/5/image.png', document_id=5, filename='image.png') == '/images/imports/5/image.png'


def test_normalize_import_image_public_url_preserves_remote_urls():
    url = 'https://cdn.example.com/images/imports/5/image.png'
    assert normalize_import_image_public_url(url, document_id=5, filename='image.png') == url


def test_html_export_rejects_unsafe_link_schemes():
    with Flask(__name__).app_context():
        html = convert_markdown_to_html(
            '[unsafe](javascript:alert(1))\n\n'
            '<a href="data:text/html,test">data link</a>\n\n'
            '[safe](https://example.com)'
        )
    assert 'javascript:' not in html
    assert 'href="data:' not in html
    assert 'href="https://example.com"' in html


def test_word_image_wrapping_is_preserved_in_html_for_square_and_tight_wraps():
        document_xml = '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
                xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
                xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
            <w:body>
                <wp:anchor><wp:positionH><wp:align>right</wp:align></wp:positionH>
                    <wp:wrapSquare wrapText="bothSides"/><a:blip r:embed="rId1"/>
                </wp:anchor>
                <wp:anchor><wp:positionH><wp:align>left</wp:align></wp:positionH>
                    <wp:wrapTight wrapText="bothSides"><wp:wrapPolygon>
                        <wp:start x="0" y="0"/><wp:lineTo x="21600" y="0"/>
                        <wp:lineTo x="21600" y="21600"/><wp:lineTo x="0" y="21600"/>
                    </wp:wrapPolygon></wp:wrapTight><a:blip r:embed="rId2"/>
                </wp:anchor>
            </w:body>
        </w:document>'''
        relationships_xml = '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
            <Relationship Id="rId1" Target="media/square.png"/>
            <Relationship Id="rId2" Target="media/tight.png"/>
        </Relationships>'''
        docx_bytes = io.BytesIO()
        with zipfile.ZipFile(docx_bytes, 'w') as docx:
                docx.writestr('word/document.xml', document_xml)
                docx.writestr('word/_rels/document.xml.rels', relationships_xml)

        markdown = '![square](media/square.png)\n![tight](media/tight.png)'
        wrapped = _preserve_docx_image_wrapping(docx_bytes.getvalue(), markdown)

        assert '<img src="media/square.png" alt="square" style="float: right">' in wrapped
        assert 'style="float: left; shape-outside: polygon(0% 0%, 100% 0%, 100% 100%, 0% 100%)"' in wrapped

        with Flask(__name__).app_context():
            exported = convert_markdown_to_html(wrapped)
        assert 'float: right' in exported
        assert 'shape-outside: polygon(0% 0%, 100% 0%, 100% 100%, 0% 100%)' in exported


def test_docx_image_with_undefined_extension_is_stored_as_png(tmp_path):
    from PIL import Image

    png_bytes = io.BytesIO()
    Image.new('RGBA', (2, 2), (255, 0, 0, 255)).save(png_bytes, format='PNG')
    docx_bytes = io.BytesIO()
    with zipfile.ZipFile(docx_bytes, 'w') as docx:
        docx.writestr('word/media/image1.undefined', png_bytes.getvalue())

    media_dir = tmp_path / 'media'
    assert _extract_docx_media_fallback(docx_bytes.getvalue(), str(media_dir)) == 1

    handler = ImageHandler.__new__(ImageHandler)
    handler.import_doc_id = 5
    handler.backend_images_dir = tmp_path / 'stored' / 'imports' / '5'
    handler.storage = LocalStorage(str(tmp_path / 'stored'))

    with Flask(__name__).app_context():
        updated, stored_images = handler.extract_and_store_images(
            str(media_dir), '![Figure](/tmp/import_5/media/media/image1.undefined)'
        )

    assert len(stored_images) == 1
    assert stored_images[0]['filename'].endswith('.png')
    assert stored_images[0]['mime_type'] == 'image/png'
    assert '/tmp/import_5/' not in updated
    assert updated.startswith('![Figure](/images/imports/5/')


def test_resolve_local_storage_root_uses_repo_local_data_directory_when_env_unset():
    root = resolve_local_storage_root()
    assert root.endswith('/data/images') or root.endswith('/backend/static/images')


def test_convert_image_to_base64_rejects_files_outside_image_roots(tmp_path):
    secret = tmp_path / 'secret.txt'
    secret.write_text('private contents')

    app = Flask(__name__)
    with app.app_context():
        result = convert_image_to_base64(str(secret))

    assert result == str(secret)


def test_convert_image_to_base64_can_resolve_imported_image_from_local_storage_root(tmp_path, monkeypatch):
    storage_root = tmp_path / 'custom-images'
    storage_root.mkdir()
    image_path = storage_root / 'imports' / '5' / 'image.png'
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b'fake-image-bytes')

    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(storage_root))
    app = Flask(__name__)
    with app.app_context():
        result = convert_image_to_base64('/images/imports/5/image.png')

    assert result.startswith('data:image/png;base64,')
    assert 'ZmFrZS1pbWFnZS1ieXRlcw==' or 'ZmFrZS1pbWFnZS1pbWFnZS1ieXRlcw==' in result


def test_convert_markdown_to_html_rewrites_tmp_pandoc_image_paths_to_data_urls(tmp_path, monkeypatch):
    storage_root = tmp_path / 'custom-images'
    storage_root.mkdir()
    image_path = storage_root / 'imports' / '5' / 'image1.png'
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b'fake-image-bytes')

    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(storage_root))
    app = Flask(__name__)
    with app.app_context():
        html = convert_markdown_to_html('![Figure](/tmp/import_8_kr60p3wc/media/media/image1.png)')

    assert '/tmp/import_8_kr60p3wc' not in html
    assert 'data:image/png;base64,' in html
    assert 'Figure' in html


def test_convert_markdown_to_html_unescapes_escaped_dollar_signs():
    html = convert_markdown_to_html(r'Price: \$5 and $6')

    assert r'\$' not in html
    assert '$5 and $6' in html


def test_convert_markdown_to_html_escapes_image_alt_text_and_strips_event_handlers():
    html = convert_markdown_to_html(
        '![<script>alert(1)</script>](https://example.com/image.png)'
        '<img src="https://example.com/image.png" alt="x" onerror="alert(1)">'
    )

    assert '<script>' not in html
    assert 'onerror=' not in html


def test_convert_markdown_to_html_drops_attribute_injection_from_markdown_image_url():
    html = convert_markdown_to_html(
        '![Figure](https://example.com/image.png" onerror="alert(1))'
    )

    assert '<img' not in html
    assert 'onerror=' not in html


def test_convert_markdown_to_html_does_not_inject_link_attributes():
    html = convert_markdown_to_html(
        '<p title="[Open](https://example.com onmouseover=alert(1)//)">Topic</p>'
    )

    assert 'onmouseover=' not in html
    assert '<a ' not in html


def test_convert_markdown_to_html_does_not_double_escape_image_query_entities():
    url = 'https://example.com/image.png?signature=a&amp;expires=b'
    html = convert_markdown_to_html(f'![Figure]({url})')

    assert 'signature=a&amp;expires=b' in html
    assert 'signature=a&amp;amp;expires=b' not in html


@pytest.mark.parametrize(
    'url',
    [
        'javascript:alert(document.cookie)',
        'JaVaScRiPt:alert(1)',
        'data:text/html,<script>alert(1)</script>',
        '//attacker.example/path',
        'javascript&#58;alert(1)',
        'https://example.com onmouseover=alert(1)//',
    ],
)
def test_convert_markdown_to_html_rejects_unsafe_link_destinations(url):
    html = convert_markdown_to_html(f'[Open]({url})')

    assert html == '<p>Open</p>'


@pytest.mark.parametrize(
    'url',
    [
        'https://example.com/docs',
        'http://example.com/docs',
        '/api/public/guide',
        './related',
        '#section',
    ],
)
def test_convert_markdown_to_html_preserves_safe_link_destinations(url):
    html = convert_markdown_to_html(f'[Open]({url})')

    assert f'href="{url}"' in html
    assert 'rel="noopener noreferrer"' in html


def test_convert_markdown_to_html_coalesces_soft_wrapped_paragraph_lines():
    html = convert_markdown_to_html(
        'First line of one paragraph.\n'
        'Second line of the same paragraph.\n\n'
        'Next paragraph.'
    )

    assert html == (
        '<p>First line of one paragraph. Second line of the same paragraph.</p>\n'
        '<p>Next paragraph.</p>'
    )


def test_convert_markdown_to_html_preserves_wrapped_list_item_text():
    html = convert_markdown_to_html(
        '- First part of the item\n'
        '  continuation of the item\n'
        '- Next item'
    )

    assert '<li>First part of the item continuation of the item</li>' in html
    assert html.count('<ul>') == 1


def test_convert_markdown_to_html_preserves_explicit_markdown_line_breaks():
    html = convert_markdown_to_html('First line  \nSecond line')

    assert html == '<p>First line<br/> Second line</p>'


def test_convert_markdown_to_html_resolves_canonical_import_paths_without_leading_slash(tmp_path, monkeypatch):
    storage_root = tmp_path / 'custom-images'
    storage_root.mkdir()
    image_path = storage_root / 'imports' / '5' / 'image2.png'
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b'fake-image-bytes-2')

    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(storage_root))
    app = Flask(__name__)
    with app.app_context():
        html = convert_markdown_to_html('![Figure](images/imports/5/image2.png)')

    assert 'data:image/png;base64,' in html
    assert 'Figure' in html


def test_convert_image_to_base64_resolves_image_from_static_backgrounds_folder(tmp_path):
    backgrounds_dir = tmp_path / 'backgrounds'
    backgrounds_dir.mkdir()
    asset_path = backgrounds_dir / 'uploaded_logo.png'
    asset_path.write_bytes(b'fake-branding-bytes')

    app = Flask(__name__, static_folder=str(backgrounds_dir))
    with app.app_context():
        app.config['STATIC_FOLDER'] = str(backgrounds_dir)
        result = convert_image_to_base64('uploaded_logo.png')

    assert result.startswith('data:image/png;base64,')


def test_normalize_stale_temp_image_refs_in_content_rewrites_pandoc_tmp_urls():
    content = 'Before\n![Figure](/tmp/import_8_kr60p3wc/media/media/image1.png)\nAfter\n<img src="/tmp/import_8_kr60p3wc/media/media/image2.png" alt="alt">'
    rewritten = normalize_stale_temp_image_refs_in_content(
        content,
        basename_map={
            'image1.png': '/images/imports/5/image1.png',
            'image2.png': '/images/imports/5/image2.png',
        }
    )

    assert '/tmp/import_8_kr60p3wc' not in rewritten
    assert '/images/imports/5/image1.png' in rewritten
    assert '/images/imports/5/image2.png' in rewritten


def test_import_image_basename_map_matches_original_name_and_document_id():
    images = [
        types.SimpleNamespace(
            document_id=document_id,
            filename=f'image1_{document_id}.png',
            original_name='image1.undefined',
            public_url=f'/images/imports/{document_id}/image1_{document_id}.png',
        )
        for document_id in (5, 11)
    ]

    mapping = build_import_image_basename_map(images)

    assert mapping['5/image1.undefined'] == images[0].public_url
    assert mapping['11/image1.undefined'] == images[1].public_url


def test_mobile_kb_export_embeds_stale_docx_image_urls(monkeypatch, tmp_path):
    storage_root = tmp_path / 'images'
    image_path = storage_root / 'imports' / '11' / 'image1_11.png'
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b'fake-image-bytes')
    monkeypatch.setenv('IMAGE_STORAGE_ROOT', str(storage_root))
    monkeypatch.setattr(
        kb_generator_module,
        'normalize_stale_temp_image_refs_in_tree',
        lambda tree: normalize_stale_temp_image_refs_in_tree(
            tree, basename_map={'11/image1.undefined': '/images/imports/11/image1_11.png'}
        ),
    )
    monkeypatch.setattr(kb_generator_module, 'get_export_branding_settings', lambda *_args: {
        'brand_name': 'Acme',
        'html_logo': '',
        'html_primary_color': '#005a9c',
        'html_accent_color': '#112E51',
    })

    html = kb_generator_module.generate_mobile_kb_html(
        types.SimpleNamespace(title='Knowledge Base', id=1),
        [{
            'id': 1,
            'title': 'Visual Content',
            'content': '<img src="/tmp/import_11_g4y44p3u/media/media/image1.undefined" alt="Figure">',
            'children': [],
        }],
    )

    assert '/tmp/import_11_g4y44p3u/' not in html
    assert 'data:image/png;base64,ZmFrZS1pbWFnZS1ieXRlcw==' in html


def test_normalize_stale_temp_image_refs_in_content_keeps_unknown_paths():
    content = '![Figure](/tmp/unknown/media/ghost.png)'
    rewritten = normalize_stale_temp_image_refs_in_content(content, basename_map={})
    assert rewritten == content


def test_normalize_stale_temp_image_refs_in_tree_handles_nested_export_nodes():
    tree = [{
        'content': '<img src="/tmp/import_11_g4y44p3u/media/image1.undefined">',
        'children': [{'content': '![Figure](/tmp/import_11_g4y44p3u/media/image2.undefined)', 'children': []}],
    }]
    basename_map = {
        '11/image1.undefined': '/images/imports/11/image1_abc.png',
        '11/image2.undefined': '/images/imports/11/image2_def.png',
    }

    normalized = normalize_stale_temp_image_refs_in_tree(tree, basename_map=basename_map)

    assert '/tmp/import_11_' not in str(normalized)
    assert '/images/imports/11/image1_abc.png' in normalized[0]['content']
    assert '/images/imports/11/image2_def.png' in normalized[0]['children'][0]['content']


def test_pdf_generator_exposes_datetime_for_footer_logo_rendering():
    assert hasattr(pdf_generator_module, 'datetime')
    assert pdf_generator_module.datetime is not None


def test_export_branding_falls_back_to_default_logos_when_settings_are_blank_or_invalid(monkeypatch):
    settings = {
        'export_brand_name': 'Acme Docs',
        'export_pdf_title_logo': '',
        'export_pdf_footer_logo': 'missing_footer_logo.png',
        'export_pdf_cover_background': 'missing_cover.png',
        'export_html_logo': '',
        'export_html_primary_color': '#005a9c',
        'export_html_accent_color': '#112E51',
    }

    monkeypatch.setattr('backend.services.export_branding.get_setting', lambda key, default=None: settings.get(key, default or ''))

    branding = pdf_generator_module.get_export_branding_settings()

    assert branding['brand_name'] == 'Acme Docs'
    assert branding['pdf_title_logo'] == 'Title_Page_Logo.png'
    assert branding['pdf_footer_logo'] == 'Footer_Logo.png'
    assert branding['pdf_cover_background'] == 'SC Cover Background.png'


def test_export_branding_preserves_no_cover_background_sentinel(monkeypatch, tmp_path):
    import backend.services.export_branding as export_branding_module

    logo_title = tmp_path / 'Example_Logo.svg'
    logo_title.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>')
    logo_footer = tmp_path / 'Footer_Logo.svg'
    logo_footer.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>')

    monkeypatch.setattr(
        export_branding_module,
        'resolve_brand_asset_path',
        lambda value, fallback='': str(
            logo_title if value == 'Example_Logo.svg'
            else logo_footer if value == 'Footer_Logo.svg'
            else (tmp_path / (value or fallback))
        ) if value in {'Example_Logo.svg', 'Footer_Logo.svg'} else '',
    )

    settings = {
        'export_brand_name': 'Acme Docs',
        'export_pdf_title_logo': 'Example_Logo.svg',
        'export_pdf_footer_logo': 'Footer_Logo.svg',
        'export_pdf_cover_background': '__none__',
        'export_html_logo': '',
        'export_html_primary_color': '#005a9c',
        'export_html_accent_color': '#112E51',
    }

    monkeypatch.setattr('backend.services.export_branding.get_setting', lambda key, default=None: settings.get(key, default or ''))

    branding = export_branding_module.get_export_branding_settings()

    assert branding['pdf_title_logo'] == 'Example_Logo.svg'
    assert branding['pdf_footer_logo'] == 'Footer_Logo.svg'
    assert branding['pdf_cover_background'] == '__none__'


def test_clear_branding_asset_references_removes_deleted_filename_from_setting_values(monkeypatch):
    from backend.routes import admin

    settings = {
        'export_pdf_title_logo': 'old_title.png',
        'export_pdf_footer_logo': 'keep_footer.png',
        'export_pdf_cover_background': 'old_cover.png',
        'export_html_logo': 'old_title.png',
    }
    calls = []

    def fake_get_setting(key, default=None):
        return settings.get(key, default or '')

    def fake_set_setting(key, value):
        calls.append((key, value))
        settings[key] = value

    monkeypatch.setattr(admin, 'get_setting', fake_get_setting)
    monkeypatch.setattr(admin, 'set_setting', fake_set_setting)

    cleared = admin._clear_branding_asset_references('old_title.png')

    assert cleared == ['export_pdf_title_logo', 'export_html_logo']
    assert settings['export_pdf_title_logo'] == ''
    assert settings['export_html_logo'] == ''
    assert settings['export_pdf_footer_logo'] == 'keep_footer.png'
    assert settings['export_pdf_cover_background'] == 'old_cover.png'


def test_pdf_uses_png_when_svg_logo_is_uploaded(tmp_path, monkeypatch):
    svg_path = tmp_path / 'brand_logo.svg'
    svg_path.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>')

    def fake_svg2png(url, write_to, **kwargs):
        with open(write_to, 'wb') as fh:
            fh.write(b'fake-png-bytes')

    monkeypatch.setitem(
        sys.modules,
        'cairosvg',
        types.SimpleNamespace(svg2png=fake_svg2png),
    )

    resolved = pdf_generator_module._resolve_pdf_renderable_image_path(str(svg_path))

    assert resolved.endswith('.png')
    assert os.path.exists(resolved)
    assert resolved != str(svg_path)


def test_pdf_rejects_svg_with_external_resource_before_conversion(tmp_path, monkeypatch):
    svg_path = tmp_path / 'unsafe.svg'
    svg_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<image href="http://127.0.0.1:8080/secret"/>'
        '</svg>'
    )
    converted = []
    monkeypatch.setitem(
        sys.modules,
        'cairosvg',
        types.SimpleNamespace(
            svg2png=lambda **kwargs: converted.append(kwargs)
        ),
    )

    resolved = pdf_generator_module._resolve_pdf_renderable_image_path(str(svg_path))

    assert resolved == ''
    assert converted == []


@pytest.mark.parametrize(
    'resource',
    [
        'url(#gradient)',
        "url('#gradient')",
        'url( #gradient )',
    ],
)
def test_pdf_allows_svg_internal_fragment_resources(
    tmp_path, monkeypatch, resource
):
    svg_path = tmp_path / 'safe.svg'
    svg_path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        f'<rect fill="{resource}"/>'
        '</svg>'
    )
    monkeypatch.setitem(
        sys.modules,
        'cairosvg',
        types.SimpleNamespace(
            svg2png=lambda url, write_to, **kwargs: Path(write_to).write_bytes(b'png')
        ),
    )

    resolved = pdf_generator_module._resolve_pdf_renderable_image_path(str(svg_path))

    assert resolved.endswith('.png')


def test_pdf_uses_cli_svg_converter_when_cairosvg_is_missing(tmp_path, monkeypatch):
    svg_path = tmp_path / 'brand_logo.svg'
    svg_path.write_text('<svg xmlns="http://www.w3.org/2000/svg"></svg>')

    real_import = __import__

    def fake_import(name, *args, **kwargs):
        if name == 'cairosvg':
            raise ModuleNotFoundError('No module named cairosvg')
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr('builtins.__import__', fake_import)

    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        out_path = cmd[-1]
        if out_path.endswith('.png'):
            Path(out_path).write_bytes(b'cli-png-bytes')
        return types.SimpleNamespace(returncode=0, stdout='', stderr='')

    monkeypatch.setattr(pdf_generator_module.subprocess, 'run', fake_run)
    monkeypatch.setattr(pdf_generator_module.shutil, 'which', lambda executable: '/usr/bin/' + executable if executable in {'rsvg-convert', 'convert', 'magick'} else None)

    resolved = pdf_generator_module._resolve_pdf_renderable_image_path(str(svg_path))

    assert resolved.endswith('.png')
    assert os.path.exists(resolved)
    assert calls


def test_mobile_kb_header_logo_uses_its_own_row(monkeypatch):
    monkeypatch.setattr(kb_generator_module, 'convert_markdown_to_html', lambda content: f'<p>{content}</p>')
    monkeypatch.setattr(
        kb_generator_module,
        'get_export_branding_settings',
        lambda: {
            'brand_name': 'Acme',
            'html_logo': 'brand.png',
            'html_primary_color': '#005a9c',
            'html_accent_color': '#112E51',
        },
    )
    monkeypatch.setattr(kb_generator_module, 'resolve_brand_asset_path', lambda value: '/tmp/brand.png')
    monkeypatch.setattr(kb_generator_module.os.path, 'exists', lambda *_args, **_kwargs: True)
    monkeypatch.setattr(kb_generator_module, '_resolve_html_logo_src', lambda value: 'data:image/png;base64,ZmFrZQ==')

    html = kb_generator_module.generate_mobile_kb_html_inline(
        types.SimpleNamespace(title='Knowledge Base', id=1),
        [{'id': 1, 'title': 'Overview', 'content': 'Hello', 'children': []}],
    )

    assert 'kb-header-logo-row' in html
    assert 'kb-header-inner' in html
    assert 'justify-content: flex-start' in html
    assert 'gap: 0;' in html
    assert 'width: auto;' in html
    assert 'display: block;' in html
    assert 'margin: 0;' in html
    assert 'object-fit: contain;' in html
    assert html.index('kb-header-logo-row') < html.index('kb-header-inner')
    assert '.kb-header-logo-row .kb-brand-logo {\n            width: auto;\n            max-width: 120px;\n            height: 36px;\n            max-height: 36px;\n            object-fit: contain;' in html


def test_mobile_kb_image_paragraphs_reset_spacing_with_extra_markup(monkeypatch):
    monkeypatch.setattr(kb_generator_module, 'get_export_branding_settings', lambda: {
        'brand_name': 'Acme',
        'html_logo': '',
        'html_primary_color': '#005a9c',
        'html_accent_color': '#112E51',
    })
    monkeypatch.setattr(
        kb_generator_module,
        'convert_markdown_to_html',
        lambda content: '<p>Before</p><p><img src="data:image/png;base64,ZmFrZQ==" style="float: right"><br></p><p>After</p>',
    )

    html = kb_generator_module.generate_mobile_kb_html_inline(
        types.SimpleNamespace(title='Knowledge Base', id=1),
        [{'id': 1, 'title': 'Overview', 'content': 'ignored', 'children': []}],
    )

    assert '.content-section p:has(> img)' in html
    assert '.content-section p:has(> img[style*="float"]) {\n            display: contents;' in html
    assert '.content-section p:has(> img[style*="float"]) > br {\n            display: none;' in html
    assert 'p:has(img:only-child)' not in html
    assert '.content-section img[style*="float"] {\n            max-width: min(45%, 320px);\n            margin: 0 12px 8px;' in html
    assert '.content-section {\n            display: none;\n            position: relative;\n            isolation: isolate;' in html
    assert 'height: auto !important;' in html
    assert 'max-height: none;' in html


def test_mobile_kb_preserves_non_wrapped_image_alignment(monkeypatch):
    monkeypatch.setattr(kb_generator_module, 'get_export_branding_settings', lambda: {
        'brand_name': 'Acme',
        'html_logo': '',
        'html_primary_color': '#005a9c',
        'html_accent_color': '#112E51',
    })
    monkeypatch.setattr(
        kb_generator_module,
        'convert_markdown_to_html',
        lambda content: (
            '<p><img src="image.png" data-sd-image-alignment="center" '
            'data-sd-image-wrapping="none"></p>'
        ),
    )

    html = kb_generator_module.generate_mobile_kb_html_inline(
        types.SimpleNamespace(title='Knowledge Base', id=1),
        [{'id': 1, 'title': 'Overview', 'content': 'ignored', 'children': []}],
    )

    assert '.content-section img[data-sd-image-alignment="center"][data-sd-image-wrapping="none"]' in html
    assert 'margin-left: auto;\n            margin-right: auto;' in html


def test_mobile_kb_has_previous_and_next_topic_navigation(monkeypatch):
    monkeypatch.setattr(kb_generator_module, 'get_export_branding_settings', lambda: {
        'brand_name': 'Acme',
        'html_logo': '',
        'html_primary_color': '#005a9c',
        'html_accent_color': '#112E51',
    })
    monkeypatch.setattr(kb_generator_module, 'convert_markdown_to_html', lambda content: content)
    tree = [{
        'id': 1,
        'title': 'First',
        'content': 'First topic',
        'children': [{
            'id': 2,
            'title': 'Nested',
            'content': 'Nested topic',
            'children': [],
        }],
    }, {
        'id': 3,
        'title': 'Last',
        'content': 'Last topic',
        'children': [],
    }]

    html = kb_generator_module.generate_mobile_kb_html_inline(
        types.SimpleNamespace(title='Knowledge Base', id=1), tree
    )

    assert 'Topic 1 of 3' in html
    assert 'Topic 2 of 3' in html
    assert 'Topic 3 of 3' in html
    assert 'disabled>Previous topic</button>' in html
    assert 'onclick="showSection(\'section-2\')">Next topic</button>' in html
    assert 'onclick="showSection(\'section-1\')">Previous topic</button>' in html
    assert 'onclick="showSection(\'section-3\')">Next topic</button>' in html
    assert 'disabled>Next topic</button>' in html


def test_mobile_kb_supports_stable_topic_hash_deep_links(monkeypatch):
    monkeypatch.setattr(kb_generator_module, 'get_export_branding_settings', lambda: {
        'brand_name': 'Acme',
        'html_logo': '',
        'html_primary_color': '#005a9c',
        'html_accent_color': '#112E51',
    })
    monkeypatch.setattr(kb_generator_module, 'convert_markdown_to_html', lambda content: content)
    tree = [{
        'id': 91,
        'topic_id': 24,
        'title': 'Administrative Features',
        'content': 'Help content',
        'children': [],
    }]

    html = kb_generator_module.generate_mobile_kb_html_inline(
        types.SimpleNamespace(title='Knowledge Base', id=1), tree
    )

    assert 'id="section-91" class="content-section" data-topic-id="24"' in html
    assert "if (value.startsWith('topic-'))" in html
    assert "section.dataset.topicId === topicId" in html
    assert "'#topic-' + encodeURIComponent(topicId)" in html
    assert 'resolveSectionId(window.location.hash)' in html
    assert "window.addEventListener('hashchange'" in html


def test_clicking_parent_topic_opens_content_and_expands_nested_menu(monkeypatch):
    monkeypatch.setattr(kb_generator_module, 'get_export_branding_settings', lambda: {
        'brand_name': 'Acme',
        'html_logo': '',
        'html_primary_color': '#005a9c',
        'html_accent_color': '#112E51',
    })
    monkeypatch.setattr(kb_generator_module, 'convert_markdown_to_html', lambda content: content)
    tree = [{
        'id': 1,
        'title': 'Parent',
        'content': 'Parent content',
        'children': [{
            'id': 2,
            'title': 'Nested parent',
            'content': 'Nested content',
            'children': [{'id': 3, 'title': 'Child', 'content': 'Child content', 'children': []}],
        }],
    }]

    html = kb_generator_module.generate_mobile_kb_html_inline(
        types.SimpleNamespace(title='Knowledge Base', id=1), tree
    )

    assert "showSection('section-1'); expandParent('1'); return false;" in html
    assert "showSection('section-2'); expandParent('2'); return false;" in html
    assert 'data-parent="1"' in html
    assert 'data-parent="2"' in html
    assert 'onclick="function expandParent' not in html


def test_mobile_kb_floated_image_is_unwrapped_for_text_flow():
    html = convert_markdown_to_html(
        '<p><img src="data:image/png;base64,ZmFrZQ==" '
        'style="float: right; margin: 0 0 8px 12px"><br></p>\n'
        '<p>Text should flow beside the image.</p>'
    )

    image_html, following_paragraph = html.split('\n', maxsplit=1)
    assert image_html.startswith('<img src="data:image/png;base64,ZmFrZQ=="')
    assert 'float: right' in image_html
    assert following_paragraph == '<p>Text should flow beside the image.</p>'


def test_pdf_title_and_footer_templates_use_svg_rasterization(monkeypatch):
    calls = []

    def fake_rasterize(path):
        calls.append(path)
        return '/tmp/converted-brand-logo.png'

    def fake_resolve(value, fallback=''):
        return '/tmp/original-brand-logo.svg' if value else fallback

    monkeypatch.setattr(pdf_generator_module, '_resolve_pdf_renderable_image_path', fake_rasterize)
    monkeypatch.setattr(pdf_generator_module, 'resolve_brand_asset_path', fake_resolve)
    monkeypatch.setattr(pdf_generator_module.os.path, 'exists', lambda *_args, **_kwargs: True)

    class DummyCanvas:
        def saveState(self):
            pass

        def restoreState(self):
            pass

        def setFont(self, *args, **kwargs):
            pass

        def drawImage(self, path, *args, **kwargs):
            calls.append(path)

        def drawCentredString(self, *args, **kwargs):
            pass

        def drawString(self, *args, **kwargs):
            pass

        def stringWidth(self, *args, **kwargs):
            return 10

        def line(self, *args, **kwargs):
            pass

    template = pdf_generator_module.HeaderDocTemplate.__new__(pdf_generator_module.HeaderDocTemplate)
    template.branding = {'pdf_title_logo': 'brand.svg', 'pdf_footer_logo': 'brand.svg', 'brand_name': 'Acme'}
    template.publication = types.SimpleNamespace(form_number='FORM-1', id=1)
    template.pagesize = (612, 792)
    template.leftMargin = 36
    template.rightMargin = 36
    template.bottomMargin = 36
    template.width = 540
    template.height = 720

    template.add_title_footer(DummyCanvas(), object())
    template.add_content_footer(DummyCanvas(), types.SimpleNamespace(page=1))

    assert calls.count('/tmp/converted-brand-logo.png') >= 1
    assert any(path == '/tmp/converted-brand-logo.png' for path in calls)


def test_pdf_footer_logo_starts_at_left_margin(monkeypatch):
    monkeypatch.setattr(pdf_generator_module, '_resolve_pdf_renderable_image_path', lambda value: '/tmp/footer-logo.png')
    monkeypatch.setattr(pdf_generator_module.os.path, 'exists', lambda *_args, **_kwargs: True)

    captured = []

    class DummyCanvas:
        def saveState(self):
            pass

        def restoreState(self):
            pass

        def setFont(self, *args, **kwargs):
            pass

        def setStrokeColor(self, *args, **kwargs):
            pass

        def setLineWidth(self, *args, **kwargs):
            pass

        def drawImage(self, path, x, y, width=None, height=None, **kwargs):
            captured.append((path, x, y, width, height))

        def drawCentredString(self, *args, **kwargs):
            pass

        def drawString(self, *args, **kwargs):
            pass

        def stringWidth(self, *args, **kwargs):
            return 10

        def line(self, *args, **kwargs):
            pass

    template = pdf_generator_module.HeaderDocTemplate.__new__(pdf_generator_module.HeaderDocTemplate)
    template.branding = {'pdf_footer_logo': 'brand.png', 'brand_name': 'Acme'}
    template.publication = types.SimpleNamespace(form_number='FORM-1', id=1)
    template.pagesize = (612, 792)
    template.leftMargin = 36
    template.rightMargin = 36
    template.bottomMargin = 36
    template.width = 540
    template.height = 720

    template.add_content_footer(DummyCanvas(), types.SimpleNamespace(page=1))

    assert captured
    assert captured[0][1] == 36
