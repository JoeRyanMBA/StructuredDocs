import io
import zipfile

import pytest
from flask import Flask
from flask_jwt_extended import create_access_token

from backend.extensions import db, jwt, limiter
from backend.models import Collection, ImportDocument, ImportItem, Topic
from backend.routes import import_handler


@pytest.fixture
def import_app(tmp_path):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{tmp_path / "import.sqlite"}',
        JWT_SECRET_KEY='import-testing-secret-key-at-least-32-bytes',
        RATELIMIT_ENABLED=False,
    )
    db.init_app(app)
    jwt.init_app(app)
    limiter.init_app(app)
    app.register_blueprint(import_handler.import_bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _headers():
    return {'Authorization': f'Bearer {create_access_token(identity="1")}'}


def _archive(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, contents in entries:
            archive.writestr(name, contents)
    return data.getvalue()


def test_docx_limits_reject_upload_before_conversion(import_app, monkeypatch):
    monkeypatch.setattr(import_handler, 'DOCX_MAX_ENTRY_BYTES', 32)
    payload = _archive([('word/document.xml', b'a' * 33)])
    response = import_app.test_client().post(
        '/api/import/upload',
        data={'source': 'word', 'file': (io.BytesIO(payload), 'document.docx')},
        headers=_headers(),
    )
    assert response.status_code == 422
    assert response.get_json()['error'] == 'Invalid or oversized DOCX archive'
    assert ImportDocument.query.count() == 0
    with pytest.raises(ValueError, match='expanded size'):
        import_handler._convert_docx_to_markdown_fallback(payload)


def test_docx_rejects_unsafe_entries_and_total_size(monkeypatch):
    monkeypatch.setattr(import_handler, 'DOCX_MAX_EXPANDED_BYTES', 5)
    with pytest.raises(ValueError, match='expanded size'):
        import_handler._validate_docx_archive(_archive([('a', b'123'), ('b', b'456')]))
    with pytest.raises(ValueError, match='unsafe'):
        import_handler._validate_docx_archive(_archive([('../outside', b'x')]))
    import_handler._validate_docx_archive(_archive([('word/document.xml', b'ok')]))


def test_bulk_and_staged_imports_sanitize_html_but_preserve_markdown(import_app):
    collection = Collection(name='Collection', form_number='C1')
    document = ImportDocument(filename='test.md', source_type='markdown')
    db.session.add_all([collection, document])
    db.session.flush()
    payload = '**bold**\n\n<img src="/images/a.png" onerror="alert(1)"><script>alert(2)</script>'
    db.session.add(ImportItem(document_id=document.id, heading_order=0, title='Staged', content=payload))
    db.session.commit()
    client = import_app.test_client()
    response = client.post(
        '/api/import/markdown',
        data={
            'import_type': 'bulk-collection', 'existing_collection_id': str(collection.id),
            'file': (io.BytesIO(payload.encode()), 'bulk.md'),
        },
        headers=_headers(),
    )
    assert response.status_code == 201, response.get_json()
    response = client.post(f'/api/import/staging/{document.id}/commit', json={}, headers=_headers())
    assert response.status_code == 200, response.get_json()
    for topic in Topic.query.all():
        assert '**bold**' in topic.content
        assert 'src="/images/a.png"' in topic.content
        assert 'onerror' not in topic.content
        assert '<script' not in topic.content
