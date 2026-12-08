from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_jwt_extended import JWTManager
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask import current_app
import os
import hashlib
from flask import request, has_request_context

try:
	import sentry_sdk  # type: ignore
	from sentry_sdk.integrations.flask import FlaskIntegration  # type: ignore
except Exception:  # pragma: no cover - sentry optional
	sentry_sdk = None  # type: ignore
	FlaskIntegration = None  # type: ignore

try:
	import redis  # type: ignore
except Exception:  # pragma: no cover
	redis = None  # type: ignore

try:
	import rq  # type: ignore
except Exception:  # pragma: no cover
	rq = None  # type: ignore

db = SQLAlchemy()
migrate = Migrate()
jwt = JWTManager()


def request_rate_limit_key():
    """Partition a shared NAT by the target credential or token when available."""
    base = get_remote_address()
    if not has_request_context():
        return base

    discriminator = ''
    view_args = request.view_args or {}
    token = view_args.get('token')
    if token:
        discriminator = str(token)
    elif request.path == '/api/users/login':
        data = request.get_json(silent=True)
        if isinstance(data, dict):
            discriminator = str(data.get('email') or data.get('username') or '').strip().lower()

    if discriminator:
        digest = hashlib.sha256(discriminator.encode('utf-8')).hexdigest()[:20]
        return f'{base}:{digest}'
    return base


@jwt.token_in_blocklist_loader
def token_is_revoked(_jwt_header, jwt_payload):
    from backend.models import User

    try:
        user_id = int(jwt_payload.get('sub'))
    except (TypeError, ValueError):
        return True

    user = db.session.get(User, user_id)
    if not user or not user.active:
        return True

    token_version = jwt_payload.get('auth_version', 0)
    return token_version != user.auth_version

# Choose storage backend for limiter (defaults to Redis if available)
def _limiter_storage_uri() -> str:
	explicit = os.environ.get('RATE_LIMIT_STORAGE_URI')
	if explicit:
		return explicit
	redis_url = os.environ.get('REDIS_URL') or os.environ.get('REDISCLOUD_URL')
	if redis_url:
		return redis_url
	return 'memory://'

# Limiter configured later with app context (key_func needs request context)
limiter: Limiter | None = Limiter(  # type: ignore
	key_func=request_rate_limit_key,
	default_limits=["200 per day", "50 per hour"],
	storage_uri=_limiter_storage_uri()
)

# Redis / RQ handles (initialized in app factory if redis available)
redis_conn = None
task_queue = None

def init_sentry(dsn: str | None):  # lightweight helper
	if dsn and sentry_sdk and FlaskIntegration:
		sentry_sdk.init(dsn=dsn, integrations=[FlaskIntegration()], traces_sample_rate=float(
			(dsn and 0.1) or 0.0))
		return True
	return False
