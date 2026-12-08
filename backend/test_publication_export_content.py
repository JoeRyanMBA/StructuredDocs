import io
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from flask import Flask
from flask_jwt_extended import create_access_token

from backend.extensions import db, jwt
from backend.models import EntityTag, Publication, PublicationNode, Snippet, Tag, Topic, User
from backend.routes import publications
from backend.routes.publications import _select_publication_content
from backend.services.kb_generator import _rewrite_internal_topic_links
from backend.services.kb_generator import generate_mobile_kb_html, generate_mobile_kb_html_inline
from backend.services.pdf_generator import convert_markdown_to_html


def test_empty_snapshot_remains_authoritative():
    assert _select_publication_content('', '<img src="current.png">') == ''
    assert _select_publication_content(None, 'current topic content') == 'current topic content'


def test_mobile_kb_escapes_topic_and_publication_titles():
    publication = SimpleNamespace(
        title='<img src=x onerror=alert(1)>',
        description='',
        form_number='FORM',
    )
    tree = [{
        'id': 1,
        'topic_id': 1,
        'title': '<script>alert(1)</script>',
        'content': '<p>Safe</p>',
        'children': [],
    }]

    html = generate_mobile_kb_html_inline(publication, tree)

    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert '<img src=x onerror=alert(1)>' not in html
    assert '&lt;script&gt;' in html


@pytest.mark.parametrize(
    ('alignment', 'wrapping', 'style'),
    [
        ('left', 'none', 'display: block; margin-left: 0; margin-right: auto'),
        ('center', 'none', 'display: block; margin-left: auto; margin-right: auto'),
        ('right', 'none', 'display: block; margin-left: auto; margin-right: 0'),
        ('left', 'text-right', 'float: left; margin: 0 12px 8px 0'),
        ('right', 'text-left', 'float: right; margin: 0 0 8px 12px'),
        (
            'center', 'watermark',
            'position: absolute; z-index: -1; top: 0px; left: 50%; '
            'transform: translateX(-50%); opacity: 0.18',
        ),
    ],
)
def test_mobile_kb_conversion_preserves_editor_image_layout(alignment, wrapping, style):
    source = (
        '<p><img src="https://example.test/image.png" alt="Layout sample" '
        f'data-sd-image-size="50%" data-sd-image-alignment="{alignment}" '
        f'data-sd-image-wrapping="{wrapping}" style="{style}; width: 50%; height: auto"></p>'
    )

    image = BeautifulSoup(convert_markdown_to_html(source), 'html.parser').find('img')

    assert image['src'] == 'https://example.test/image.png'
    assert image['data-sd-image-size'] == '50%'
    assert image['data-sd-image-alignment'] == alignment
    assert image['data-sd-image-wrapping'] == wrapping
    assert 'width: 50%' in image['style']
    image_style = image['style'].lower()
    for declaration in style.split('; '):
        assert declaration.lower() in image_style


@pytest.mark.parametrize(
    ('size', 'size_style'),
    [('full', 'width: 100%'), ('original', '')],
)
def test_mobile_kb_conversion_preserves_full_and_original_image_sizes(size, size_style):
    source = (
        '<img src="https://example.test/size.png" '
        f'data-sd-image-size="{size}" data-sd-image-alignment="center" '
        f'data-sd-image-wrapping="none" style="{size_style}; '
        'margin-left: auto; margin-right: auto">'
    )

    image = BeautifulSoup(convert_markdown_to_html(source), 'html.parser').find('img')

    assert image['data-sd-image-size'] == size
    assert ('width: 100%' in image.get('style', '')) == bool(size_style)
    assert image['data-sd-image-alignment'] == 'center'


def test_mobile_kb_and_public_html_keep_published_image_layout(publication_app):
    app, pub_id, _, _ = publication_app
    layouts = [
        ('left', 'none', 'margin-left: 0; margin-right: auto'),
        ('center', 'none', 'margin-left: auto; margin-right: auto'),
        ('right', 'none', 'margin-left: auto; margin-right: 0'),
        ('left', 'text-right', 'float: left'),
        ('right', 'text-left', 'float: right'),
    ]
    image_html = ''.join(
        f'<p><img src="https://example.test/{alignment}-{wrapping}.png" '
        f'data-sd-image-size="50%" data-sd-image-alignment="{alignment}" '
        f'data-sd-image-wrapping="{wrapping}" style="width: 50%; {style}"></p>'
        for alignment, wrapping, style in layouts
    )
    with app.app_context():
        topic = Topic.query.filter_by(title='Universal').one()
        topic_id = topic.id
        topic.content = image_html
        pub = db.session.get(Publication, pub_id)
        pub.is_public = True
        pub.public_slug = 'guide'
        db.session.commit()
    # The fixture has loaded existing node rows into its app-scoped session;
    # clear them before save_nodes replaces those rows with new snapshots.
    db.session.expunge_all()

    headers = {'Authorization': f'Bearer {create_access_token(identity="1")}'}
    client = app.test_client()
    saved = client.post(
        f'/api/publications/{pub_id}/nodes',
        json={'tree': [{'topic_id': topic_id}]},
        headers=headers,
    )
    assert saved.status_code == 200
    with app.app_context():
        snapshot = PublicationNode.query.filter_by(publication_id=pub_id).one()
        for alignment, wrapping, _style in layouts:
            assert f'data-sd-image-alignment="{alignment}"' in snapshot.content_snapshot
            assert f'data-sd-image-wrapping="{wrapping}"' in snapshot.content_snapshot

    exported = client.get(
        f'/api/publications/{pub_id}/export/mobile-kb', headers=headers
    )
    hosted = client.get('/docs/guide/')
    assert exported.status_code == hosted.status_code == 200

    for response in (exported, hosted):
        soup = BeautifulSoup(response.get_data(as_text=True), 'html.parser')
        images = soup.select('.content-section img')
        assert len(images) == len(layouts)
        for image, (alignment, wrapping, style) in zip(images, layouts):
            assert image['src'] == (
                f'https://example.test/{alignment}-{wrapping}.png'
            )
            assert image['data-sd-image-alignment'] == alignment
            assert image['data-sd-image-wrapping'] == wrapping
            assert image['data-sd-image-size'] == '50%'
            for declaration in style.split('; '):
                assert declaration in image['style']
        assert '[data-sd-image-alignment="center"]' in soup.style.string


def test_mobile_kb_escapes_child_and_sibling_navigation_titles(monkeypatch, tmp_path):
    monkeypatch.setattr(
        'backend.services.kb_generator.__file__',
        str(tmp_path / 'backend' / 'services' / 'kb_generator.py'),
    )
    (tmp_path / 'collection_mobile_kb.html').write_text(
        '<!-- Dynamic content sections will be inserted here -->', encoding='utf-8'
    )
    monkeypatch.setattr(
        'backend.services.kb_generator.get_export_branding_settings',
        lambda *_args: {'brand_name': 'Example', 'html_logo': '', 'html_primary_color': '#005a9c', 'html_accent_color': '#112E51'},
    )
    payload = '<img src=x onerror=alert(1)>'
    tree = [{
        'id': 1, 'title': 'Parent', 'content': '', 'children': [
            {'id': 2, 'title': payload, 'content': '', 'children': []},
            {'id': 3, 'title': 'Sibling', 'content': '', 'children': []},
        ],
    }]
    with Flask(__name__).app_context():
        html = generate_mobile_kb_html(SimpleNamespace(id=1, title='Guide'), tree)
    assert payload not in html
    assert html.count('&lt;img src=x onerror=alert(1)&gt;') >= 3


def test_non_empty_snapshot_remains_authoritative():
    assert _select_publication_content('published snapshot', 'newer topic content') == 'published snapshot'


def test_internal_topic_links_are_rewritten_for_hosted_knowledge_bases():
    tree = [{
        'id': 10,
        'topic_id': 4,
        'children': [{'id': 20, 'topic_id': 8, 'children': []}],
    }]

    rendered = _rewrite_internal_topic_links(
        '<a href="/topics/8/edit">Included</a> '
        '<a href="/topics/99/edit">Not included</a>',
        tree,
    )

    assert 'href="#"' in rendered
    assert "showSection('section-20')" in rendered
    assert '/topics/8/edit' not in rendered
    assert '/topics/99/edit' not in rendered
    assert 'unavailable-topic-link' in rendered


@pytest.fixture
def publication_app(tmp_path):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{tmp_path / "publication.sqlite"}',
        JWT_SECRET_KEY='publication-testing-secret-key-at-least-32-bytes',
    )
    db.init_app(app)
    jwt.init_app(app)
    app.register_blueprint(publications.pubs_bp)
    app.register_blueprint(publications.public_docs_bp)
    with app.app_context():
        db.create_all()
        db.session.add_all([
            User(id=1, name='Admin', email='admin@example.com', role='admin'),
            User(id=2, name='Author', email='author@example.com', role='author'),
        ])
        admin, other = Tag(name='Admin'), Tag(name='Other')
        pub = Publication(title='Guide')
        topics = [Topic(title=title, content=title) for title in (
            'Universal', 'Admin parent', 'Universal child', 'Other child',
            'Admin grandchild', 'After parent',
        )]
        db.session.add_all([admin, other, pub, *topics])
        db.session.flush()
        nodes = [PublicationNode(publication=pub, topic=topic, position=position,
                                 title_snapshot=topic.title, content_snapshot=topic.content)
                 for position, topic in enumerate(topics)]
        nodes[2].parent = nodes[1]
        nodes[3].parent = nodes[1]
        nodes[4].parent = nodes[3]
        db.session.add_all(nodes)
        db.session.add_all([
            EntityTag(entity_type='topic', entity_id=topics[1].id, tag_id=admin.id),
            EntityTag(entity_type='topic', entity_id=topics[3].id, tag_id=other.id),
            EntityTag(entity_type='topic', entity_id=topics[4].id, tag_id=admin.id),
            EntityTag(entity_type='topic', entity_id=topics[4].id, tag_id=other.id),
        ])
        snippet = Snippet(title='Tagged snippet', content='Snippet text')
        db.session.add(snippet)
        db.session.flush()
        db.session.add(EntityTag(entity_type='snippet', entity_id=snippet.id, tag_id=admin.id))
        nodes[0].content_snapshot = publications.snapshot_snippets(
            f'<div class="sd-snippet-ref" data-snippet-id="{snippet.id}"></div>'
        )
        db.session.commit()
        yield app, pub.id, admin.id, other.id
        db.session.remove()
        db.drop_all()


def test_snippet_rendering_removes_active_html(publication_app):
    snippet = Snippet.query.one()
    snippet.content = 'Safe **bold**\n\n<img src=x onerror=alert(1)><script>alert(2)</script>'
    db.session.commit()
    result = publications.resolve_snippets(
        publications.snapshot_snippets(
            f'<div class="sd-snippet-ref" data-snippet-id="{snippet.id}"></div>'
        ),
        [], include_all=True,
    )
    assert '<strong>bold</strong>' in result
    assert 'onerror' not in result
    assert '<script' not in result


def test_publication_snippet_snapshot_does_not_change_after_source_edit(
    publication_app
):
    snapshot = PublicationNode.query.order_by(PublicationNode.position).first().content_snapshot
    snippet = Snippet.query.one()
    snippet.content = 'Changed after publication'
    db.session.commit()

    result = publications.resolve_snippets(snapshot, [], include_all=True)

    assert 'Snippet text' in result
    assert 'Changed after publication' not in result


@pytest.mark.parametrize('endpoint', ['export/mobile-kb', 'preview/mobile-kb', 'export/pdf'])
@pytest.mark.parametrize('selection,expected,snippet_visible', [
    ('none', [('Universal', []), ('Universal child', []), ('After parent', [])], False),
    ('admin', [('Universal', []), ('Admin parent', [
        ('Universal child', []), ('Admin grandchild', []),
    ]), ('After parent', [])], True),
    ('other', [('Universal', []), ('Universal child', []), ('Other child', [
        ('Admin grandchild', []),
    ]), ('After parent', [])], False),
])
def test_exports_filter_topic_tags_and_promote_children(
    publication_app, monkeypatch, endpoint, selection, expected, snippet_visible
):
    app, pub_id, admin_id, other_id = publication_app
    captured = []

    def kb_generator(pub, tree):
        captured.append(tree)
        return 'KB'

    def pdf_generator(pub, tree, config, background):
        captured.append(tree)
        return io.BytesIO(b'%PDF test')

    monkeypatch.setattr(publications, 'generate_mobile_kb_html', kb_generator)
    monkeypatch.setattr(publications, 'generate_pdf', pdf_generator)
    tag_id = {'none': None, 'admin': admin_id, 'other': other_id}[selection]
    headers = {'Authorization': f'Bearer {create_access_token(identity="1")}'}
    response = app.test_client().get(
        f'/api/publications/{pub_id}/{endpoint}',
        query_string={'tag_ids': tag_id} if tag_id else {},
        headers=headers,
    )

    assert response.status_code == 200

    def shape(nodes):
        return [(node['title'], shape(node['children'])) for node in nodes]

    assert shape(captured[0]) == expected
    assert ('Snippet text' in captured[0][0]['content']) is snippet_visible


def test_real_exports_use_current_topic_tags_without_changing_snapshot(publication_app):
    app, pub_id, admin_id, _ = publication_app
    headers = {'Authorization': f'Bearer {create_access_token(identity="1")}'}
    client = app.test_client()
    url = f'/api/publications/{pub_id}'

    html = client.get(f'{url}/export/mobile-kb', headers=headers)
    assert html.status_code == 200
    assert 'Admin parent' not in html.get_data(as_text=True)
    assert 'Universal child' in html.get_data(as_text=True)
    assert PublicationNode.query.filter_by(publication_id=pub_id).count() == 6

    pdf = client.get(f'{url}/export/pdf', headers=headers)
    assert pdf.status_code == 200
    assert pdf.data.startswith(b'%PDF')

    assignment = EntityTag.query.filter_by(
        entity_type='topic', tag_id=admin_id,
        entity_id=Topic.query.filter_by(title='Admin parent').one().id,
    ).one()
    db.session.delete(assignment)
    db.session.commit()
    html = client.get(f'{url}/export/mobile-kb', headers=headers)
    assert 'Admin parent' in html.get_data(as_text=True)


def test_publication_hosting_is_private_by_default(publication_app):
    app, pub_id, _, _ = publication_app
    with app.app_context():
        pub = Publication.query.get(pub_id)
        assert pub.is_public is False
        assert pub.public_slug is None

    response = app.test_client().get('/docs/guide/')
    assert response.status_code == 404


def test_enable_and_disable_public_hosting_preserves_slug(publication_app):
    app, pub_id, _, _ = publication_app
    headers = {'Authorization': f'Bearer {create_access_token(identity="1")}'}
    client = app.test_client()

    enabled = client.patch(
        f'/api/publications/{pub_id}/public',
        json={'is_public': True},
        headers=headers,
    )
    assert enabled.status_code == 200
    assert enabled.json['is_public'] is True
    assert enabled.json['public_slug'] == 'guide'
    assert enabled.json['public_url'] == '/docs/guide/'
    assert enabled.json['public_pdf_url'] == '/docs/guide/document.pdf'

    disabled = client.patch(
        f'/api/publications/{pub_id}/public',
        json={'is_public': False},
        headers=headers,
    )
    assert disabled.status_code == 200
    assert disabled.json['is_public'] is False
    assert disabled.json['public_slug'] == 'guide'
    assert client.get('/docs/guide/').status_code == 404

    cleared = client.patch(
        f'/api/publications/{pub_id}/public',
        json={'is_public': False, 'clear_slug': True},
        headers=headers,
    )
    assert cleared.status_code == 200
    assert cleared.json['public_slug'] is None


@pytest.mark.parametrize('route', ['public', 'public-hosting'])
def test_public_hosting_requires_admin(publication_app, route):
    app, pub_id, _, _ = publication_app
    response = app.test_client().patch(
        f'/api/publications/{pub_id}/{route}',
        json={'is_public': True},
        headers={'Authorization': f'Bearer {create_access_token(identity="2")}'},
    )
    assert response.status_code == 403
    assert db.session.get(Publication, pub_id).is_public is False


def test_pdf_export_error_escapes_publication_title_and_exception(publication_app, monkeypatch):
    app, pub_id, _, _ = publication_app
    malicious_title = '</title><script>alert(1)</script><title>'
    publication = db.session.get(Publication, pub_id)
    publication.title = malicious_title
    db.session.commit()

    def fail_pdf_export(*_args, **_kwargs):
        raise RuntimeError('<script>alert(2)</script>')

    monkeypatch.setattr(
        publications,
        '_pdf_export_bytes',
        fail_pdf_export,
    )

    response = app.test_client().get(
        f'/api/publications/{pub_id}/export/pdf',
        headers={'Authorization': 'Bearer ' + create_access_token(identity='1')},
    )

    body = response.get_data(as_text=True)
    assert response.status_code == 500
    assert malicious_title not in body
    assert '&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;&lt;title&gt;' in body
    assert '<script>alert(2)</script>' not in body
    assert '&lt;script&gt;alert(2)&lt;/script&gt;' in body


def test_public_slug_conflict_returns_409(publication_app):
    app, pub_id, _, _ = publication_app
    with app.app_context():
        other = Publication(title='Other', is_public=True, public_slug='shared-guide')
        db.session.add(other)
        db.session.commit()

    response = app.test_client().patch(
        f'/api/publications/{pub_id}/public-hosting',
        json={'is_public': True, 'public_slug': ' Shared Guide '},
        headers={'Authorization': f'Bearer {create_access_token(identity="1")}'},
    )
    assert response.status_code == 409
    assert 'already in use' in response.json['error']


def test_public_html_and_pdf_are_unauthenticated_and_include_all_topics_by_default(
    publication_app, monkeypatch
):
    app, pub_id, _, _ = publication_app
    captured_trees = []

    def kb_generator(pub, tree):
        captured_trees.append(tree)
        return '<html><body>Public guide</body></html>'

    def pdf_generator(pub, tree, config, background):
        captured_trees.append(tree)
        return io.BytesIO(b'%PDF public')

    monkeypatch.setattr(publications, 'generate_mobile_kb_html', kb_generator)
    monkeypatch.setattr(publications, 'generate_pdf', pdf_generator)

    with app.app_context():
        pub = Publication.query.get(pub_id)
        pub.is_public = True
        pub.public_slug = 'public-guide'
        db.session.commit()

    client = app.test_client()
    html = client.get('/docs/public-guide/')
    pdf = client.get('/docs/public-guide/document.pdf')

    assert html.status_code == 200
    assert html.content_type.startswith('text/html')
    assert html.headers.get('Content-Disposition') is None
    assert pdf.status_code == 200
    assert pdf.data.startswith(b'%PDF')
    assert pdf.content_type == 'application/pdf'
    assert pdf.headers['Content-Disposition'].startswith('inline;')

    for tree in captured_trees:
        titles = [node['title'] for node in tree]
        assert 'Admin parent' in titles
        assert 'Other child' in tree[1]['children'][1]['title']