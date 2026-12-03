from io import BytesIO

import pytest
from flask import Flask
from flask_jwt_extended import create_access_token

from backend.extensions import db, jwt
from backend.models import FeedbackReport, Notification, User
from backend.routes.admin import admin_bp
from backend.routes.diagnostics import diagnostics_bp
from backend.routes.feedback import feedback_bp
from backend.routes.images import images_bp
from backend.routes.metrics import metrics_bp
from backend.routes.notifications import notifications_bp
from backend.routes.stakeholders import stakeholders_bp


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
        notifications_bp, stakeholders_bp,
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
