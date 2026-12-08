# backend/routes/topics.py

from flask import Blueprint, request, jsonify, current_app
from sqlalchemy import select
from ..models import db, Topic, Link, TopicLink, User, Review, Stakeholder, ReviewToken, Collection, Project, collection_topic_tree
from datetime import datetime, timedelta
from ..utils.email_service import email_service
from flask_jwt_extended import jwt_required, get_jwt_identity
import bleach
import re
from bleach.css_sanitizer import CSSSanitizer
from ..utils.audit import log_audit
from ..utils.review_identity import current_review_stakeholder

topics_bp = Blueprint('topics', __name__, url_prefix='/api/topics')

# Allowlist for TinyMCE HTML content — blocks <script>/<iframe>/event handlers
_SAFE_TAGS = list(bleach.ALLOWED_TAGS) + [
    'p', 'div', 'span', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'ul', 'ol', 'li',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th', 'colgroup', 'col',
    'img', 'figure', 'figcaption', 'br', 'hr',
    'pre', 'code', 'blockquote', 'sub', 'sup',
    'u', 's', 'strike', 'del', 'ins', 'dl', 'dt', 'dd',
]
_TOPIC_CSS_SANITIZER = CSSSanitizer(
    allowed_css_properties={
        'float', 'position', 'z-index', 'top', 'left', 'margin',
        'margin-top', 'margin-right', 'margin-bottom', 'margin-left', 'width', 'height',
        'opacity', 'transform', 'shape-outside',
    }
)
_SAFE_SHAPE_OUTSIDE_VALUE = re.compile(
    r'polygon\(\s*-?\d+(?:\.\d+)?%\s+-?\d+(?:\.\d+)?%'
    r'(?:\s*,\s*-?\d+(?:\.\d+)?%\s+-?\d+(?:\.\d+)?%){2,}\s*\)',
    re.IGNORECASE,
)


def _allow_attrs(tag, name, value):
    """Attribute allowlist for bleach — blocks event handlers, allows everything else."""
    if name.startswith('on'):  # onclick, onload, etc.
        return False
    if name in ('class', 'id', 'style', 'title', 'lang', 'dir'):
        if name == 'style':
            shape_values = re.findall(r'(?:^|;)\s*shape-outside\s*:\s*([^;]+)', value, re.IGNORECASE)
            if shape_values and not all(_SAFE_SHAPE_OUTSIDE_VALUE.fullmatch(item.strip()) for item in shape_values):
                return False
            transform_values = re.findall(r'(?:^|;)\s*transform\s*:\s*([^;]+)', value, re.IGNORECASE)
            safe_transforms = {'translatex(-50%)', 'translatex(-100%)'}
            if transform_values and not all(item.strip().lower() in safe_transforms for item in transform_values):
                return False
        return True
    if name.startswith('data-') or name.startswith('aria-'):
        return True
    if tag == 'a' and name in ('href', 'target', 'rel'):
        return True
    if tag == 'img' and name in ('src', 'alt', 'width', 'height'):
        return True
    if tag in ('td', 'th') and name in ('colspan', 'rowspan', 'scope'):
        return True
    if tag == 'table' and name in ('border', 'cellpadding', 'cellspacing', 'width'):
        return True
    if tag == 'col' and name == 'span':
        return True
    return False


def _sanitize_content(html):
    """Strip dangerous tags/attributes from TinyMCE HTML while preserving formatting."""
    if not html:
        return html
    return bleach.clean(
        html,
        tags=_SAFE_TAGS,
        attributes=_allow_attrs,
        css_sanitizer=_TOPIC_CSS_SANITIZER,
        strip=True,
    )

# GET /api/topics → List all topics (supports ?page=&limit=&status= filtering)
@topics_bp.route('', methods=['GET'])
@topics_bp.route('/', methods=['GET'])
@jwt_required()
def list_topics():
    try:
        page = max(1, request.args.get('page', 1, type=int))
        limit = min(200, max(1, request.args.get('limit', 100, type=int)))
        status_filter = request.args.get('status')

        q = Topic.query
        if status_filter:
            q = q.filter(Topic.status == status_filter)
        q = q.order_by(Topic.created_at.desc())

        total = q.count()
        topics = q.offset((page - 1) * limit).limit(limit).all()

        return jsonify({
            'topics': [t.to_dict() for t in topics],
            'total': total,
            'page': page,
            'limit': limit,
            'pages': max(1, (total + limit - 1) // limit),
        }), 200
    except Exception as e:
        current_app.logger.exception("Failed to list topics")
        return jsonify({'error': 'Failed to list topics'}), 500


# GET /api/topics/usage-summary → Per-topic collection + project usage counts
@topics_bp.route('/usage-summary', methods=['GET'])
@jwt_required()
def topics_usage_summary():
    try:
        rows = db.session.execute(
            select(
                collection_topic_tree.c.topic_id,
                Collection.id.label('col_id'),
                Collection.name.label('col_name'),
                Project.id.label('proj_id'),
                Project.name.label('proj_name'),
            )
            .join(Collection, collection_topic_tree.c.collection_id == Collection.id)
            .outerjoin(Project, Collection.project_id == Project.id)
        ).fetchall()

        usage = {}
        for row in rows:
            tid = str(row.topic_id)
            if tid not in usage:
                usage[tid] = {'collections': {}, 'projects': {}}
            usage[tid]['collections'][row.col_id] = row.col_name
            if row.proj_id:
                usage[tid]['projects'][row.proj_id] = row.proj_name

        result = {
            tid: {
                'collections': [{'id': k, 'name': v} for k, v in d['collections'].items()],
                'projects':    [{'id': k, 'name': v} for k, v in d['projects'].items()],
            }
            for tid, d in usage.items()
        }
        return jsonify(result), 200
    except Exception as e:
        current_app.logger.exception("Failed to build topic usage summary")
        return jsonify({'error': str(e)}), 500

# POST /api/topics → Create a new topic (defaults to draft)
@topics_bp.route('', methods=['POST'])
@topics_bp.route('/', methods=['POST'])
@jwt_required()
def create_topic():
    data = request.get_json() or {}
    try:
        requested_status = data.get('status', 'draft')
        if requested_status != 'draft':
            return jsonify({'error': 'New topics must start in draft status'}), 403
        topic = Topic(
            title=(data.get('title') or 'Untitled'),
            content=_sanitize_content(data.get('content')),
            frontmatter=data.get('frontmatter'),
            status=requested_status
        )
        db.session.add(topic)
        db.session.commit()
        log_audit('create', 'topic', topic.id, details={'title': topic.title})
        return jsonify(topic.to_dict()), 201
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Failed to create topic")
        return jsonify({'error': str(e)}), 500

# GET /api/topics/search → Search topics by title (used by topic link picker)
@topics_bp.route('/search', methods=['GET'])
@jwt_required()
def search_topics():
    try:
        q = (request.args.get('q') or '').strip()
        query = Topic.query
        if q:
            query = query.filter(Topic.title.ilike(f'%{q}%'))
        topics = query.order_by(Topic.title).limit(20).all()
        return jsonify([t.to_dict(include_collections=True) for t in topics]), 200
    except Exception as e:
        current_app.logger.exception("Failed to search topics")
        return jsonify({'error': str(e)}), 500

# GET /api/topics/<id> → Fetch a single topic
@topics_bp.route('/<int:topic_id>', methods=['GET'])
@jwt_required()
def get_topic(topic_id):
    topic = Topic.query.get(topic_id)
    if topic:
        return jsonify(topic.to_dict(include_collections=True)), 200
    return jsonify({'error': 'Topic not found'}), 404

# PUT /api/topics/<id> → Update a topic
@topics_bp.route('/<int:topic_id>', methods=['PUT'])
@jwt_required()
def update_topic(topic_id):
    data = request.get_json() or {}
    topic = Topic.query.get(topic_id)
    if not topic:
        return jsonify({'error': 'Topic not found'}), 404

    try:
        previous_status = topic.status
        new_title = data.get('title', topic.title)
        new_content = _sanitize_content(data.get('content', topic.content))
        new_frontmatter = data.get('frontmatter', topic.frontmatter)
        substantive_change = (
            new_title != topic.title
            or new_content != topic.content
            or new_frontmatter != topic.frontmatter
        )
        requested_status = data.get('status')
        if requested_status in {'approved', 'published'}:
            return jsonify({'error': 'Topics can only be approved through the review workflow'}), 403
        allowed_statuses = {
            'draft',
            'pending_review',
            'revisions_requested',
            'rejected',
            'archived',
        }
        if requested_status is not None and requested_status not in allowed_statuses:
            return jsonify({'error': 'Invalid topic status'}), 400
        topic.title = new_title
        topic.content = new_content
        topic.frontmatter = new_frontmatter
        if substantive_change and previous_status in {'approved', 'published'}:
            topic.status = 'draft'
        elif substantive_change:
            active_reviews = Review.query.filter(
                Review.topic_id == topic.id,
                Review.status.in_(('pending', 'in_progress')),
            ).all()
            for active_review in active_reviews:
                active_review.status = 'declined'
                for token in active_review.tokens:
                    token.is_active = False
                if (
                    active_review.sequence
                    and active_review.sequence.status == 'active'
                ):
                    active_review.sequence.status = 'paused'
                    active_review.sequence.paused_at = datetime.utcnow()
            if active_reviews:
                topic.status = 'draft'
            elif requested_status is not None and previous_status not in {'approved', 'published'}:
                topic.status = requested_status
        elif 'status' in data:
            topic.status = data['status']
        db.session.commit()
        log_audit('update', 'topic', topic_id, details={'title': topic.title, 'status': topic.status})
        return jsonify(topic.to_dict()), 200

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception("Failed to update topic")
        return jsonify({'error': str(e)}), 500

# POST /api/topics/<id>/review → Convenience wrapper to create a review request
@topics_bp.route('/<int:topic_id>/review', methods=['POST'])
@jwt_required()
def create_topic_review(topic_id):
    """Create a simple review request for a topic.

    Accepts JSON body (all optional for quick path):
      reviewer_id: Stakeholder ID of reviewer
      priority: low|medium|high|urgent (default medium)
      message: author message
      due_in_days: int (default 7)

    If reviewer_id is missing, attempts to auto-select a reviewer.
    """
    data = request.get_json(silent=True) or {}
    topic = Topic.query.get(topic_id)
    if not topic:
        return jsonify({'error': 'Topic not found'}), 404

    try:
        reviewer_id = data.get('reviewer_id')
        if not reviewer_id:
            # Try to locate any existing active reviewer-capable stakeholder
            first = Stakeholder.query.filter(Stakeholder.can_review == True, Stakeholder.active == True).first()  # noqa: E712
            if not first:
                # Auto-provision a default reviewer to keep UX simple for first-time deployments
                import os
                default_email = os.environ.get('DEFAULT_REVIEWER_EMAIL', 'reviewer@example.com')
                default_name = os.environ.get('DEFAULT_REVIEWER_NAME', 'Auto Reviewer')
                # Re-check by email in case created concurrently
                existing = Stakeholder.query.filter(Stakeholder.email == default_email).first()
                if existing:
                    first = existing
                else:
                    try:
                        first = Stakeholder()  # type: ignore[call-arg]
                        # Manually assign fields (avoids strict type stubs complaining about signature)
                        first.name = default_name
                        first.email = default_email
                        first.can_review = True
                        first.active = True
                        db.session.add(first)
                        db.session.flush()  # Assign ID within current txn
                        current_app.logger.info('Auto-provisioned default reviewer stakeholder (%s)', default_email)
                    except Exception:
                        # If creation fails, abort with guidance
                        current_app.logger.warning('Failed to auto-provision default reviewer stakeholder')
                        return jsonify({'error': 'No reviewer available. Create a reviewer stakeholder or pass reviewer_id.'}), 400
            reviewer_id = first.id

        reviewer = Stakeholder.query.get(reviewer_id)
        if not reviewer:
            return jsonify({'error': 'Invalid reviewer_id'}), 400
        if not reviewer.can_review:
            return jsonify({'error': 'Selected reviewer cannot review'}), 400
        requester, error = current_review_stakeholder(create=True)
        if error:
            return error
        if requester is None:
            raise RuntimeError('Requester stakeholder was not resolved')
        if reviewer.id == requester.id and not data.get('reviewer_id'):
            reviewer = Stakeholder.query.filter(
                Stakeholder.can_review.is_(True),
                Stakeholder.active.is_(True),
                Stakeholder.id != requester.id,
            ).first()
            if reviewer is None:
                return jsonify({'error': 'No reviewer available. Create a reviewer stakeholder or pass reviewer_id.'}), 400
        if reviewer.id == requester.id:
            return jsonify({'error': 'The requester cannot review their own topic'}), 403

        priority = data.get('priority', 'medium')
        if priority not in ('low','medium','high','urgent'):
            priority = 'medium'
        due_in_days = data.get('due_in_days')
        try:
            due_in_days = int(due_in_days) if due_in_days is not None else 7
        except Exception:
            due_in_days = 7
        due_date = datetime.utcnow() + timedelta(days=max(1, min(due_in_days, 30)))

        review = Review(
            topic_id=topic.id,
            requested_by=requester.id,
            reviewer_id=reviewer.id,
            priority=priority,
            due_date=due_date,
            author_message=data.get('message','')
        )
        topic.status = 'pending_review'
        topic.updated_at = datetime.utcnow()
        db.session.add(review)
        db.session.flush()

        # Create token for external access
        token = ReviewToken(
            token=__import__('secrets').token_urlsafe(32),
            review_id=review.id,
            reviewer_email=reviewer.email,
            expires_at=due_date + timedelta(days=7)
        )
        db.session.add(token)
        db.session.commit()

        # Best-effort email (non-fatal on failure)
        try:
            if email_service:
                email_service.send_review_notification(
                    reviewer_email=reviewer.email,
                    reviewer_name=reviewer.name,
                    topic_title=topic.title,
                    topic_id=topic.id,
                    author_message=review.author_message,
                    due_date=due_date,
                    priority=priority,
                    review_token=token.token
                )
        except Exception:
            current_app.logger.warning('Email dispatch failed for review %s', review.id)

        return jsonify({'message':'Review requested','review': review.to_dict()}), 201
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('Failed to create review via topic convenience endpoint')
        return jsonify({'error': str(e)}), 500

# DELETE /api/topics/bulk → Delete multiple topics by IDs
@topics_bp.route('/bulk', methods=['DELETE'])
@topics_bp.route('/bulk/delete', methods=['POST'])
@jwt_required()
def bulk_delete_topics():
    try:
        payload = request.get_json(silent=True) or {}
        ids = payload.get('ids')
        if not ids or not isinstance(ids, list):
            return jsonify({'error': 'Provide body { "ids": [1,2,3] }'}), 400

        # Convert IDs to integers and de-dup
        invalid_ids = []
        valid_ids = set()
        for x in ids:
            try:
                ix = int(x)
                if ix > 0:
                    valid_ids.add(ix)
                else:
                    invalid_ids.append(x)
            except Exception:
                invalid_ids.append(x)

        if invalid_ids:
            current_app.logger.warning(f"Bulk delete received invalid topic IDs: {invalid_ids}")

        try:
            id_list = sorted(valid_ids)
        except Exception:
            return jsonify({'error': 'All ids must be integers'}), 400

        if not id_list and invalid_ids:
            return jsonify({'error': 'No valid topic IDs provided', 'invalid_ids': invalid_ids}), 400

        if not id_list:
            return jsonify({'deleted': 0, 'not_found': []}), 200

        # Enforce admin authorization
        user_id = get_jwt_identity()
        current_app.logger.info(f"Bulk delete attempt by user_id: {user_id}")
        
        # Token identity may be a string; cast to int for DB lookup when possible
        try:
            user_pk = int(user_id) if user_id is not None else None
        except (TypeError, ValueError):
            current_app.logger.warning(f"Could not convert user_id to int: {user_id}")
            user_pk = None
        
        current_user = User.query.get(user_pk) if user_pk is not None else None
        if not current_user:
            current_app.logger.warning(f"User not found for ID: {user_pk}")
            return jsonify({'error': 'User not found or session expired'}), 401
        if not getattr(current_user, 'active', False):
            return jsonify({'error': 'Account is inactive'}), 403
        
        # Accept roles: admin or superadmin (fallback to role string) or boolean is_admin
        is_admin = False
        try:
            if hasattr(current_user, 'is_admin') and current_user.is_admin:
                is_admin = True
            elif hasattr(current_user, 'role') and str(current_user.role).lower() in ('admin', 'superadmin'):
                is_admin = True
        except Exception as e:
            current_app.logger.error(f"Error checking admin status: {e}")
            is_admin = False
        
        current_app.logger.info(f"User {current_user.email} (role: {current_user.role}) admin check: {is_admin}")
        
        if not is_admin:
            return jsonify({
                'error': 'Admin role required for bulk deletion', 
                'user_role': current_user.role,
                'required_role': 'admin'
            }), 403

        # Fetch existing topics
        existing = Topic.query.filter(Topic.id.in_(id_list)).all()
        existing_ids = {t.id for t in existing}
        missing = [i for i in id_list if i not in existing_ids]

        # Delete in a transaction
        deleted_count = 0
        try:
            if existing:
                # Pre-delete pivot rows to avoid StaleDataError when SQLAlchemy expects a specific count
                from backend.models import collection_topic_tree
                deleted_assoc = db.session.execute(
                    collection_topic_tree.delete().where(collection_topic_tree.c.topic_id.in_(existing_ids))
                )
                current_app.logger.info(
                    f"Bulk delete: removed {deleted_assoc.rowcount} collection_topic_tree rows for topics {sorted(list(existing_ids))}"
                )
                # Flush to ensure consistent state before topic deletes
                db.session.flush()

            for t in existing:
                db.session.delete(t)
            db.session.commit()
            deleted_count = len(existing)
            for tid in existing_ids:
                log_audit('delete', 'topic', tid)
        except Exception as e:
            db.session.rollback()
            current_app.logger.exception('Bulk delete failed')
            return jsonify({'error': str(e)}), 500

        # Diagnostics before returning
        try:
            from backend.models import collection_topic_tree
            leftover = db.session.execute(
                collection_topic_tree.select().where(collection_topic_tree.c.topic_id.in_(id_list))
            ).fetchall()
            if leftover:
                current_app.logger.warning(
                    f"Bulk delete diagnostics: leftover collection_topic_tree rows for topic IDs { [r.topic_id for r in leftover] }"
                )
        except Exception:
            pass

        return jsonify({
            'deleted': deleted_count,
            'not_found': missing,
            'invalid_ids': invalid_ids
        }), 200
    except Exception as e:
        current_app.logger.exception('Bulk delete endpoint error')
        return jsonify({'error': str(e)}), 500
