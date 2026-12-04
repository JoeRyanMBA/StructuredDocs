from flask import Flask
from flask_jwt_extended import create_access_token, create_refresh_token

from backend.extensions import db, jwt
from backend.models import User
from backend.routes.users import users_bp


def _auth_app(tmp_path):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{tmp_path / "logout.sqlite"}',
        JWT_SECRET_KEY='logout-revocation-testing-secret-at-least-32-bytes',
    )
    db.init_app(app)
    jwt.init_app(app)
    app.register_blueprint(users_bp)
    return app


def test_logout_revokes_existing_access_and_refresh_tokens(tmp_path):
    app = _auth_app(tmp_path)
    with app.app_context():
        db.create_all()
        user = User(id=1, name='User', email='user@example.com', auth_version=0)
        db.session.add(user)
        db.session.commit()
        access_token = create_access_token(
            identity='1',
            additional_claims={'auth_version': 0},
        )
        refresh_token = create_refresh_token(
            identity='1',
            additional_claims={'auth_version': 0},
        )

    client = app.test_client()
    logout = client.post(
        '/api/users/logout',
        headers={'Authorization': f'Bearer {refresh_token}'},
    )

    assert logout.status_code == 200
    assert client.get(
        '/api/users/me',
        headers={'Authorization': f'Bearer {access_token}'},
    ).status_code == 401
    assert client.post(
        '/api/users/refresh',
        headers={'Authorization': f'Bearer {refresh_token}'},
    ).status_code == 401

    with app.app_context():
        current_version = db.session.get(User, 1).auth_version
        replacement_token = create_access_token(
            identity='1',
            additional_claims={'auth_version': current_version},
        )

    assert client.get(
        '/api/users/me',
        headers={'Authorization': f'Bearer {replacement_token}'},
    ).status_code == 200

    with app.app_context():
        db.session.remove()
        db.drop_all()
