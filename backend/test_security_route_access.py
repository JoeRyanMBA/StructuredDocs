from io import BytesIO
import importlib

import pytest
from flask import Flask
from flask_jwt_extended import create_access_token, create_refresh_token
from werkzeug.security import generate_password_hash
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

import backend.routes.admin as admin_routes
from backend.extensions import db, jwt
from backend.models import FeedbackReport, Link, Notification, User
from backend.routes.admin import admin_bp
from backend.routes.diagnostics import diagnostics_bp
from backend.routes.feedback import feedback_bp
from backend.routes.images import images_bp
from backend.routes.metrics import metrics_bp
from backend.routes.notifications import notifications_bp
from backend.routes.stakeholders import stakeholders_bp
from backend.routes.users import users_bp
from backend.routes.help_links import help_links_bp
from backend.routes.collections import collections_bp
from backend.routes.links import links_bp


@pytest.fixture
def security_app(tmp_path):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{tmp_path / "security.sqlite"}',
        JWT_SECRET_KEY='security-route-testing-secret-key-at-least-32-bytes',
        STATIC_FOLDER=str(tmp_path / 'static'),
    )
    db.init_app(app)
    jwt.init_app(app)
    for blueprint in (
        admin_bp, diagnostics_bp, feedback_bp, images_bp, metrics_bp,
        notifications_bp, stakeholders_bp, users_bp, help_links_bp, collections_bp,
        links_bp,
    ):
        app.register_blueprint(blueprint)
    with app.app_context():
        db.create_all()
        db.session.add_all([
            User(id=1, name='Regular User', email='user@example.com', role='author'),
            User(id=2, name='Admin User', email='admin@example.com', role='admin'),
            User(id=3, name='Other User', email='other@example.com', role='author'),
        ])
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


def headers(app, user_id):
    with app.app_context():
        token = create_access_token(identity=str(user_id))
    return {'Authorization': f'Bearer {token}'}


def test_stakeholder_management_is_admin_only(security_app):
    client = security_app.test_client()
    user_headers = headers(security_app, 1)

    assert client.get('/api/stakeholders/', headers=user_headers).status_code == 403
    assert client.post(
        '/api/stakeholders/', json={'name': 'New', 'email': 'new@example.com'},
        headers=user_headers,
    ).status_code == 403


def test_notifications_are_scoped_and_mutations_are_admin_only(security_app):
    with security_app.app_context():
        db.session.add_all([
            Notification(user_id=1, title='Mine', message='Visible to me'),
            Notification(user_id=3, title='Other', message='Private'),
            Notification(user_id=None, title='Global', message='Everyone'),
        ])
        db.session.commit()
        other_id = Notification.query.filter_by(title='Other').one().id
        own_id = Notification.query.filter_by(title='Mine').one().id
        global_id = Notification.query.filter_by(title='Global').one().id

    client = security_app.test_client()
    user_headers = headers(security_app, 1)
    result = client.get('/api/notifications', headers=user_headers)
    assert result.status_code == 200
    assert {item['title'] for item in result.get_json()} == {'Mine', 'Global'}
    assert client.get(f'/api/notifications/{other_id}', headers=user_headers).status_code == 403
    assert client.patch(f'/api/notifications/{global_id}', headers=user_headers).status_code == 403
    assert client.put(
        f'/api/notifications/{own_id}', json={'title': 'Changed'}, headers=user_headers
    ).status_code == 403
    assert client.post(
        '/api/notifications', json={'title': 'Injected', 'message': 'No'}, headers=user_headers
    ).status_code == 403


def test_feedback_reports_are_admin_only_beyond_submission(security_app):
    with security_app.app_context():
        report = FeedbackReport(message='Private report')
        db.session.add(report)
        db.session.commit()
        report_id = report.id

    client = security_app.test_client()
    user_headers = headers(security_app, 1)
    assert client.get('/api/feedback', headers=user_headers).status_code == 403
    assert client.get(f'/api/feedback/{report_id}', headers=user_headers).status_code == 403
    assert client.patch(
        f'/api/feedback/{report_id}', json={'status': 'archived'}, headers=user_headers
    ).status_code == 403
    submitted = client.post(
        '/api/feedback', json={'message': 'New report'}, headers=user_headers
    )
    assert submitted.status_code == 201


@pytest.mark.parametrize(
    'path',
    [
        '/api/admin/stats',
        '/api/admin/activity',
        '/api/admin/system-logs',
        '/api/admin/users',
        '/api/admin/notifications',
        '/diagnostics/storage',
        '/api/metrics/',
    ],
)
def test_admin_diagnostics_and_metrics_are_admin_only(security_app, path):
    response = security_app.test_client().get(path, headers=headers(security_app, 1))
    assert response.status_code == 403


def test_admin_api_key_uses_constant_time_comparison(security_app, monkeypatch):
    api_key = 'test-admin-api-key'
    monkeypatch.setenv('ADMIN_API_KEY', api_key)
    comparisons = []
    compare_digest = admin_routes.hmac.compare_digest

    def track_comparison(supplied, expected):
        comparisons.append((supplied, expected))
        return compare_digest(supplied, expected)

    monkeypatch.setattr(admin_routes.hmac, 'compare_digest', track_comparison)
    response = security_app.test_client().get(
        '/api/admin/email-status', headers={'X-Admin-Token': api_key}
    )

    assert response.status_code == 200
    assert comparisons == [(api_key.encode(), api_key.encode())]


@pytest.mark.parametrize(
    'url',
    [
        'javascript:alert(1)',
        'data:text/html,<script>alert(1)</script>',
        'https://[::1',
    ],
)
def test_link_creation_rejects_non_http_schemes(security_app, url):
    response = security_app.test_client().post(
        '/api/links/',
        json={'title': 'Unsafe', 'url': url},
        headers=headers(security_app, 1),
    )

    assert response.status_code == 400
    assert Link.query.count() == 0


def test_link_update_rejects_unsafe_url_without_partial_changes(security_app):
    link = Link(title='Original', url='https://example.com')
    db.session.add(link)
    db.session.commit()

    response = security_app.test_client().put(
        f'/api/links/{link.id}',
        json={'title': 'Changed', 'url': 'javascript:alert(1)'},
        headers=headers(security_app, 1),
    )

    assert response.status_code == 400
    db.session.refresh(link)
    assert link.title == 'Original'
    assert link.url == 'https://example.com'


def test_link_creation_accepts_http_and_https_urls(security_app):
    for url in ('http://example.com', 'https://example.com/path'):
        response = security_app.test_client().post(
            '/api/links/',
            json={'title': 'Safe', 'url': url},
            headers=headers(security_app, 1),
        )
        assert response.status_code == 201
        assert response.get_json()['url'] == url


def test_deactivated_admin_token_is_rejected(security_app):
    with security_app.app_context():
        admin = db.session.get(User, 2)
        admin.active = False
        db.session.commit()

    client = security_app.test_client()
    admin_headers = headers(security_app, 2)

    assert client.get('/api/admin/stats', headers=admin_headers).status_code == 403
    assert client.get('/api/notifications', headers=admin_headers).status_code == 200
    assert client.post(
        '/api/notifications',
        json={'title': 'Blocked', 'message': 'Inactive admin'},
        headers=admin_headers,
    ).status_code == 403


def test_svg_upload_is_rejected(security_app):
    response = security_app.test_client().post(
        '/api/images/upload',
        data={'image': (BytesIO(b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'), 'unsafe.svg')},
        headers=headers(security_app, 2),
        content_type='multipart/form-data',
    )
    assert response.status_code == 400


def test_inactive_admin_cannot_delete_help_links(security_app):
    admin_headers = headers(security_app, 2)
    with security_app.app_context():
        db.session.get(User, 2).active = False
        db.session.commit()
    assert security_app.test_client().delete('/api/admin/help-links/1', headers=admin_headers).status_code == 403


def test_deactivation_revokes_access_and_refresh_even_after_reactivation(security_app):
    security_app.config['JWT_ENFORCE_ACTIVE_USER'] = True
    with security_app.app_context():
        user = db.session.get(User, 1)
        user.password_hash = generate_password_hash('password-for-test')
        db.session.commit()
        access = create_access_token(identity='1')
        refresh = create_refresh_token(identity='1')
    client = security_app.test_client()
    admin_headers = headers(security_app, 2)
    access_headers = {'Authorization': f'Bearer {access}'}
    refresh_headers = {'Authorization': f'Bearer {refresh}'}
    assert client.get('/api/notifications', headers=access_headers).status_code == 200
    assert client.delete('/api/users/1', headers=admin_headers).status_code == 200
    assert client.get('/api/notifications', headers=access_headers).status_code == 401
    assert client.post('/api/users/refresh', headers=refresh_headers).status_code == 401
    assert client.put('/api/users/1', json={'active': True}, headers=admin_headers).status_code == 200
    assert client.get('/api/notifications', headers=access_headers).status_code == 401
    assert client.post('/api/users/refresh', headers=refresh_headers).status_code == 401
    login = client.post('/api/users/login', json={'email': 'user@example.com', 'password': 'password-for-test'})
    assert login.status_code == 200
    fresh_headers = {'Authorization': f"Bearer {login.get_json()['access_token']}"}
    assert client.get('/api/notifications', headers=fresh_headers).status_code == 200


def test_logout_revokes_all_access_and_refresh_tokens(security_app):
    security_app.config['JWT_ENFORCE_ACTIVE_USER'] = True
    with security_app.app_context():
        db.session.get(User, 1).password_hash = generate_password_hash('password-for-test')
        db.session.commit()
        access = create_access_token(identity='1')
        other_access = create_access_token(identity='1')
        refresh = create_refresh_token(identity='1')
    client = security_app.test_client()
    assert client.post('/api/users/logout', headers={'Authorization': f'Bearer {access}'}).status_code == 200
    assert client.get('/api/users/me', headers={'Authorization': f'Bearer {other_access}'}).status_code == 401
    assert client.post('/api/users/refresh', headers={'Authorization': f'Bearer {refresh}'}).status_code == 401
    login = client.post('/api/users/login', json={'email': 'user@example.com', 'password': 'password-for-test'})
    assert login.status_code == 200
    assert client.get('/api/users/me', headers={'Authorization': f"Bearer {login.json['access_token']}"}).status_code == 200


@pytest.mark.parametrize(('method', 'url'), [
    ('delete', '/api/collections/1'),
    ('post', '/api/collections/1/archive'),
])
def test_collection_destructive_actions_require_admin(security_app, method, url):
    assert getattr(security_app.test_client(), method)(url, headers=headers(security_app, 1)).status_code == 403


def test_user_auth_version_migration_preserves_existing_rows():
    migration = importlib.import_module('backend.migrations.versions.20261203_add_user_auth_version')
    engine = create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        connection.execute(text('INSERT INTO users (id) VALUES (1)'))
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
            assert connection.execute(text('SELECT auth_version FROM users WHERE id = 1')).scalar_one() == 0
            migration.upgrade()
            migration.downgrade()
