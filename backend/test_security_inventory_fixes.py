from datetime import datetime, timedelta
from unittest.mock import patch
import importlib

import pytest
from flask import Flask
from flask_jwt_extended import create_access_token
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text

from backend.app import apply_security_headers, create_app
from backend.extensions import db, jwt, request_rate_limit_key
from backend.models import (
    Publication, Review, ReviewBatch, ReviewBatchToken, ReviewFeedback,
    ReviewToken, Stakeholder, Task, Topic, User, Collection, Project,
    ProjectStakeholder, PublicationNode,
)
from backend.routes.bulk_reviews import bulk_reviews_bp
from backend.routes.collections import collections_bp
from backend.routes.public_images import public_images_bp
from backend.routes.publications import pubs_bp
from backend.routes.projects import projects_bp
from backend.routes.review_tokens import review_tokens_bp
from backend.routes.reviews import reviews_bp
from backend.routes.stakeholders import stakeholders_bp
from backend.routes.tasks import tasks_bp
from backend.routes.topics import topics_bp
from backend.utils.url_security import is_public_http_url


@pytest.fixture
def app(tmp_path):
    flask_app = Flask(__name__)
    flask_app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{tmp_path / "inventory.sqlite"}',
        JWT_SECRET_KEY='inventory-security-testing-secret-at-least-32-bytes',
        STATIC_FOLDER=str(tmp_path / 'static'),
    )
    db.init_app(flask_app)
    jwt.init_app(flask_app)
    for blueprint in (
        bulk_reviews_bp, collections_bp, public_images_bp, pubs_bp, review_tokens_bp,
        projects_bp, stakeholders_bp, tasks_bp, topics_bp, reviews_bp,
    ):
        flask_app.register_blueprint(blueprint)
    with flask_app.app_context():
        db.create_all()
        db.session.add_all([
            User(id=1, name='Admin', email='admin@example.com', role='admin'),
            User(id=2, name='Owner', email='owner@example.com', role='author'),
            User(id=3, name='Other', email='other@example.com', role='author'),
        ])
        db.session.commit()
        yield flask_app
        db.session.remove()
        db.drop_all()


def auth(app, user_id):
    with app.app_context():
        return {'Authorization': f'Bearer {create_access_token(identity=str(user_id))}'}


def seed_review():
    requester = Stakeholder(id=10, name='Owner', email='owner@example.com')
    reviewer = Stakeholder(
        id=11, name='Reviewer', email='reviewer@example.com', can_review=True
    )
    topic = Topic(id=1, title='Topic', content='<p>Safe</p>')
    db.session.add_all([requester, reviewer, topic])
    db.session.flush()
    review = Review(
        id=1, topic_id=topic.id, requested_by=requester.id,
        reviewer_id=reviewer.id, status='pending',
    )
    db.session.add(review)
    db.session.commit()
    return review


def test_publication_node_replacement_denies_outsider_without_mutation(app):
    with app.app_context():
        publication = Publication(title='Guide', created_by=3)
        topic = Topic(title='Topic', content='Body')
        db.session.add_all([publication, topic])
        db.session.flush()
        original = PublicationNode(
            publication=publication, topic=topic, position=0,
            title_snapshot='Original', content_snapshot='Original',
        )
        db.session.add(original)
        db.session.commit()
        publication_id = publication.id
        topic_id = topic.id

    client = app.test_client()
    denied = client.post(
        f'/api/publications/{publication_id}/nodes',
        json={'tree': [{'topic_id': topic_id}]},
        headers=auth(app, 2),
    )
    assert denied.status_code == 403
    assert PublicationNode.query.one().title_snapshot == 'Original'


def test_publication_creator_and_project_manager_can_refresh_nodes(app):
    with app.app_context():
        creator_pub = Publication(title='Creator guide', created_by=2)
        project = Project(name='Owned project')
        stakeholder = Stakeholder(name='Owner', email='owner@example.com', active=True)
        db.session.add_all([creator_pub, project, stakeholder])
        db.session.flush()
        collection = Collection(
            name='Project collection', form_number='OWNER-1', project_id=project.id
        )
        db.session.add(collection)
        db.session.flush()
        managed_pub = Publication(
            title='Managed guide', created_by=3,
            source_collection_id=collection.id,
        )
        topic = Topic(title='Topic', content='Updated')
        db.session.add_all([managed_pub, topic, ProjectStakeholder(
            project_id=project.id, stakeholder_id=stakeholder.id,
            role='project_manager',
        )])
        db.session.commit()
        creator_pub_id, managed_pub_id, topic_id = (
            creator_pub.id, managed_pub.id, topic.id
        )

    client = app.test_client()
    allowed_creator = client.post(
        f'/api/publications/{creator_pub_id}/nodes',
        json={'tree': [{'topic_id': topic_id}]},
        headers=auth(app, 2),
    )
    allowed_manager = client.post(
        f'/api/publications/{managed_pub_id}/nodes',
        json={'tree': [{'topic_id': topic_id}]},
        headers=auth(app, 2),
    )
    assert allowed_creator.status_code == 200
    assert allowed_manager.status_code == 200


def test_publication_listing_preserves_unrelated_same_title_records(app):
    with app.app_context():
        db.session.add_all([
            Publication(title='Shared title', created_by=2),
            Publication(title='Shared title', created_by=3),
        ])
        db.session.commit()

    response = app.test_client().get(
        '/api/publications', headers=auth(app, 1)
    )

    assert response.status_code == 200
    assert response.get_json()['total'] == 2
    assert len(response.get_json()['publications']) == 2


def test_publication_listing_deduplicates_versions_of_same_source(app):
    with app.app_context():
        collection = Collection(name='Source', form_number='SOURCE-1')
        db.session.add(collection)
        db.session.flush()
        db.session.add_all([
            Publication(
                title='Old title',
                created_by=2,
                source_collection_id=collection.id,
                created_at=datetime.now() - timedelta(days=1),
            ),
            Publication(
                title='New title',
                created_by=2,
                source_collection_id=collection.id,
                created_at=datetime.now(),
            ),
        ])
        db.session.commit()

    response = app.test_client().get(
        '/api/publications', headers=auth(app, 1)
    )

    assert response.status_code == 200
    assert response.get_json()['total'] == 1
    assert response.get_json()['publications'][0]['title'] == 'New title'


def test_security_headers_disable_referrer_leakage():
    response = apply_security_headers(Flask(__name__).make_response('ok'))
    assert response.headers['Referrer-Policy'] == 'no-referrer'


def test_missing_frontend_asset_does_not_reflect_requested_path(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path / "assets.sqlite"}')
    monkeypatch.setenv('SECRET_KEY', 'asset-security-testing-secret')
    monkeypatch.setenv('JWT_SECRET_KEY', 'asset-security-testing-secret')
    monkeypatch.setenv('SKIP_BLUEPRINTS', '1')
    monkeypatch.delenv('ENABLE_BLUEPRINTS', raising=False)
    monkeypatch.delenv('ENABLE_BLUEPRINTS_FILE', raising=False)
    frontend_dir = tmp_path / 'frontend'
    frontend_dir.mkdir()
    app = create_app()
    app.config['FRONTEND_FOLDER'] = str(frontend_dir)

    payload = '%3Csvg%20onload=alert(document.cookie)%3E.js'
    response = app.test_client().get(f'/assets/{payload}')

    assert response.status_code == 404
    assert response.get_data(as_text=True) == 'Not Found'
    assert '<svg' not in response.get_data(as_text=True)


@pytest.mark.parametrize('status', ['approved', 'published', 'unexpected'])
def test_direct_topic_approval_is_rejected(app, status):
    client = app.test_client()
    headers = auth(app, 2)
    created = client.post('/api/topics', json={'title': 'Topic', 'status': status}, headers=headers)
    assert created.status_code == 403

    with app.app_context():
        topic = Topic(title='Draft', status='draft', content='')
        db.session.add(topic)
        db.session.commit()
        topic_id = topic.id
    updated = client.put(f'/api/topics/{topic_id}', json={'status': status}, headers=headers)
    assert updated.status_code == (400 if status == 'unexpected' else 403)
    assert db.session.get(Topic, topic_id).status == 'draft'


def test_editing_approved_topic_invalidates_approval(app):
    with app.app_context():
        topic = Topic(title='Approved', content='<p>Original</p>', status='approved')
        db.session.add(topic)
        db.session.commit()
        topic_id = topic.id

    response = app.test_client().put(
        f'/api/topics/{topic_id}',
        json={'content': '<p>Changed</p>'},
        headers=auth(app, 2),
    )

    assert response.status_code == 200
    assert response.get_json()['status'] == 'draft'
    assert db.session.get(Topic, topic_id).content == '<p>Changed</p>'


def test_editing_topic_invalidates_active_review(app):
    with app.app_context():
        review = seed_review()
        token = ReviewToken(
            token='active-review',
            review_id=review.id,
            reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=1),
        )
        review.topic.status = 'pending_review'
        db.session.add(token)
        db.session.commit()
        topic_id = review.topic_id

    response = app.test_client().put(
        f'/api/topics/{topic_id}',
        json={'content': '<p>Changed during review</p>'},
        headers=auth(app, 2),
    )

    assert response.status_code == 200
    with app.app_context():
        review = db.session.get(Review, 1)
        assert review.status == 'declined'
        assert ReviewToken.query.filter_by(token='active-review').one().is_active is False
        assert db.session.get(Topic, topic_id).status == 'draft'


def test_collection_project_move_requires_source_and_destination_management(app):
    with app.app_context():
        source = Project(name='Source')
        destination = Project(name='Destination')
        manager = Stakeholder(
            name='Owner', email='owner@example.com', active=True
        )
        outsider = Stakeholder(
            name='Other', email='other@example.com', active=True
        )
        db.session.add_all([source, destination, manager, outsider])
        db.session.flush()
        collection = Collection(
            name='Collection', form_number='MOVE-1', project_id=source.id
        )
        db.session.add(collection)
        db.session.add_all([
            ProjectStakeholder(
                project_id=source.id,
                stakeholder_id=manager.id,
                role='project_manager',
            ),
            ProjectStakeholder(
                project_id=destination.id,
                stakeholder_id=outsider.id,
                role='project_manager',
            ),
        ])
        db.session.commit()
        collection_id, source_id, destination_id = (
            collection.id, source.id, destination.id
        )

    response = app.test_client().put(
        f'/api/collections/{collection_id}',
        json={'project_id': destination_id},
        headers=auth(app, 2),
    )

    assert response.status_code == 403
    assert db.session.get(Collection, collection_id).project_id == source_id


def test_task_delete_is_limited_to_admin_or_creator(app):
    with app.app_context():
        owner_task = Task(title='Owned', created_by='owner@example.com')
        unrelated_task = Task(title='Other', created_by='someone@example.com')
        db.session.add_all([owner_task, unrelated_task])
        db.session.commit()
        owner_id, unrelated_id = owner_task.id, unrelated_task.id

    client = app.test_client()
    assert client.delete(f'/api/tasks/{unrelated_id}', headers=auth(app, 2)).status_code == 403
    assert client.delete(f'/api/tasks/{owner_id}', headers=auth(app, 2)).status_code == 200
    assert db.session.get(Task, owner_id) is None


def test_inactive_user_access_token_is_rejected_without_auth_version_change(app):
    headers = auth(app, 2)
    with app.app_context():
        user = db.session.get(User, 2)
        user.active = False
        db.session.commit()

    response = app.test_client().get('/api/tasks/', headers=headers)

    assert response.status_code == 401


def test_task_update_cannot_reassign_ownership(app):
    with app.app_context():
        task = Task(title='Owned', created_by='other@example.com')
        db.session.add(task)
        db.session.commit()
        task_id = task.id

    client = app.test_client()
    updated = client.put(
        f'/api/tasks/{task_id}',
        json={'created_by': 'owner@example.com', 'title': 'Still owned'},
        headers=auth(app, 2),
    )
    assert updated.status_code == 200
    with app.app_context():
        assert db.session.get(Task, task_id).created_by == 'other@example.com'
    assert client.delete(
        f'/api/tasks/{task_id}', headers=auth(app, 2)
    ).status_code == 403


def test_collection_publish_does_not_reuse_same_title_publication(app):
    with app.app_context():
        collection = Collection(
            name='Shared title', form_number='SHARED-1', description='New content'
        )
        topic = Topic(title='New topic', content='<p>New</p>')
        existing = Publication(title='Shared title', created_by=3)
        db.session.add_all([collection, topic, existing])
        db.session.flush()
        collection.topics.append(topic)
        original = PublicationNode(
            publication=existing,
            topic=topic,
            title_snapshot='Original snapshot',
            content_snapshot='Original content',
        )
        db.session.add(original)
        db.session.commit()
        collection_id, existing_id = collection.id, existing.id

    response = app.test_client().post(
        f'/api/collections/{collection_id}/publish',
        headers=auth(app, 2),
    )

    assert response.status_code == 201
    assert response.get_json()['publication_id'] != existing_id
    with app.app_context():
        original_publication = db.session.get(Publication, existing_id)
        assert original_publication.source_collection_id is None
        assert [node.title_snapshot for node in original_publication.nodes] == [
            'Original snapshot'
        ]


def test_project_stakeholder_query_failure_hides_database_details(app, monkeypatch):
    with app.app_context():
        project = Project(name='Restricted project')
        manager = Stakeholder(
            name='Manager', email='owner@example.com', active=True
        )
        db.session.add_all([project, manager])
        db.session.flush()
        db.session.add(ProjectStakeholder(
            project_id=project.id,
            stakeholder_id=manager.id,
            role='project_manager',
        ))
        db.session.commit()
        project_id = project.id

    from sqlalchemy.orm import Query
    original_filter_by = Query.filter_by

    def fail_stakeholder_lookup(query, **kwargs):
        if query.column_descriptions[0].get('entity') is Stakeholder:
            raise RuntimeError('SELECT secret FROM stakeholders')
        return original_filter_by(query, **kwargs)

    monkeypatch.setattr(Query, 'filter_by', fail_stakeholder_lookup)
    response = app.test_client().post(
        f'/api/projects/{project_id}/stakeholders',
        json={
            'name': 'Reviewer',
            'email': 'reviewer@example.com',
            'role': 'reviewer',
        },
        headers=auth(app, 2),
    )

    assert response.status_code == 500
    assert response.get_json() == {'error': 'Failed to query stakeholder'}


def test_structured_request_logging_uses_route_template_not_token(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path / "logging.sqlite"}')
    monkeypatch.setenv('SECRET_KEY', 'logging-security-testing-secret')
    monkeypatch.setenv('JWT_SECRET_KEY', 'logging-security-testing-secret')
    monkeypatch.setenv('LOG_FORMAT', 'json')
    monkeypatch.setenv('ENABLE_BLUEPRINTS', 'review_tokens')
    monkeypatch.delenv('SKIP_BLUEPRINTS', raising=False)
    monkeypatch.delenv('ENABLE_BLUEPRINTS_FILE', raising=False)
    flask_app = create_app()
    secret = 'a' * 64

    flask_app.test_client().get(f'/api/review/{secret}')
    output = capsys.readouterr().out

    assert secret not in output
    assert '"path": "/api/review/<token>"' in output


def test_stakeholder_deactivation_invalidates_review_and_batch_tokens(app):
    with app.app_context():
        review = seed_review()
        batch = ReviewBatch(requester_id=10, reviewer_id=11)
        db.session.add(batch)
        db.session.flush()
        review_token = ReviewToken(
            token='review-secret', review_id=review.id,
            reviewer_email='reviewer@example.com', expires_at=datetime.now() + timedelta(days=1),
        )
        batch_token = ReviewBatchToken(
            token='batch-secret', batch_id=batch.id,
            reviewer_email='reviewer@example.com', expires_at=datetime.now() + timedelta(days=1),
        )
        db.session.add_all([review_token, batch_token])
        db.session.commit()

    response = app.test_client().delete('/api/stakeholders/11', headers=auth(app, 1))
    assert response.status_code == 200
    assert ReviewToken.query.filter_by(token='review-secret').one().is_active is False
    assert ReviewBatchToken.query.filter_by(token='batch-secret').one().is_active is False


def test_stakeholder_patch_deactivation_invalidates_tokens_and_authenticated_access(app):
    with app.app_context():
        review = seed_review()
        batch = ReviewBatch(requester_id=10, reviewer_id=11)
        reviewer_user = User(
            id=4, name='Reviewer', email='reviewer@example.com', role='reviewer'
        )
        db.session.add_all([batch, reviewer_user])
        db.session.flush()
        review_token = ReviewToken(
            token='patched-review-secret', review_id=review.id,
            reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=1),
        )
        batch_token = ReviewBatchToken(
            token='patched-batch-secret', batch_id=batch.id,
            reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=1),
        )
        db.session.add_all([review_token, batch_token])
        db.session.commit()

    client = app.test_client()
    response = client.patch(
        '/api/stakeholders/11',
        json={'active': False},
        headers=auth(app, 1),
    )

    assert response.status_code == 200
    with app.app_context():
        assert ReviewToken.query.filter_by(
            token='patched-review-secret'
        ).one().is_valid()[0] is False
        assert ReviewBatchToken.query.filter_by(
            token='patched-batch-secret'
        ).one().is_valid()[0] is False
    assert client.get(
        '/api/reviews/my-reviews', headers=auth(app, 4)
    ).status_code == 403


def test_project_stakeholder_creation_requires_project_manager_or_admin(app):
    with app.app_context():
        project = Project(name='Restricted project')
        manager = Stakeholder(
            name='Manager', email='owner@example.com', active=True
        )
        db.session.add_all([project, manager])
        db.session.flush()
        db.session.add(ProjectStakeholder(
            project_id=project.id,
            stakeholder_id=manager.id,
            role='project_manager',
        ))
        db.session.commit()
        project_id = project.id

    client = app.test_client()
    denied = client.post(
        f'/api/projects/{project_id}/stakeholders',
        json={
            'name': 'Unauthorized reviewer',
            'email': 'unauthorized@example.com',
            'role': 'admin',
            'can_review': True,
        },
        headers=auth(app, 3),
    )
    assert denied.status_code == 403
    with app.app_context():
        assert Stakeholder.query.filter_by(
            email='unauthorized@example.com'
        ).first() is None

    allowed = client.post(
        f'/api/projects/{project_id}/stakeholders',
        json={
            'name': 'Authorized reviewer',
            'email': 'authorized@example.com',
            'role': 'reviewer',
            'can_review': True,
        },
        headers=auth(app, 2),
    )
    assert allowed.status_code == 201
    with app.app_context():
        stakeholder = Stakeholder.query.filter_by(
            email='authorized@example.com'
        ).one()
        association = ProjectStakeholder.query.filter_by(
            project_id=project_id, stakeholder_id=stakeholder.id
        ).one()
        assert stakeholder.role == 'stakeholder'
        assert stakeholder.can_review is False
        assert association.role == 'reviewer'
        assert association.can_review is True


def test_review_token_responses_hide_bearer_credentials_and_email_replacement(
    app, monkeypatch
):
    delivered = []
    monkeypatch.setattr(
        'backend.routes.review_tokens.email_service.send_review_notification',
        lambda **kwargs: delivered.append(kwargs) or True,
    )
    with app.app_context():
        seed_review()
        old = ReviewToken(
            token='old-secret', review_id=1, reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=1),
        )
        db.session.add(old)
        db.session.commit()

    response = app.test_client().post(
        '/api/reviews/1/generate-token',
        json={'max_access_count': 2},
        headers=auth(app, 2),
    )
    assert response.status_code == 201
    assert 'token' not in response.get_json()
    assert 'review_url' not in response.get_json()
    assert response.get_json()['email_sent'] is True
    assert delivered[0]['review_token'] == ReviewToken.query.filter_by(is_active=True).one().token
    assert ReviewToken.query.filter_by(token='old-secret').one().is_active is False
    assert 'token' not in ReviewToken.query.filter_by(is_active=True).one().to_dict()


def test_review_token_access_limit_is_not_silently_raised(app):
    with app.app_context():
        review = seed_review()
        token = ReviewToken(
            token='limited-secret', review_id=review.id,
            reviewer_email='reviewer@example.com', expires_at=datetime.now() + timedelta(days=1),
            max_access_count=1,
        )
        db.session.add(token)
        db.session.commit()

    client = app.test_client()
    assert client.get('/api/review/limited-secret').status_code == 200
    assert client.get('/api/review/limited-secret').status_code == 403
    submitted = client.post(
        '/api/review/limited-secret/feedback',
        json={'recommendation': 'approve'},
    )
    assert submitted.status_code == 201


def test_batch_token_access_limit_is_enforced(app):
    with app.app_context():
        db.session.add_all([
            Stakeholder(id=10, name='Owner', email='owner@example.com'),
            Stakeholder(id=11, name='Reviewer', email='reviewer@example.com'),
        ])
        db.session.flush()
        topic = Topic(id=1, title='Topic', content='Body')
        db.session.add(topic)
        batch = ReviewBatch(requester_id=10, reviewer_id=11)
        db.session.add(batch)
        db.session.flush()
        review = Review(topic_id=1, requested_by=10, reviewer_id=11, batch_id=batch.id)
        db.session.add_all([review, ReviewBatchToken(
            token='limited-batch', batch_id=batch.id,
            reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=1),
            max_access_count=1,
        )])
        db.session.commit()
        review_id = review.id

    client = app.test_client()
    assert client.get('/api/bulk-review/limited-batch').status_code == 200
    assert client.get('/api/bulk-review/limited-batch').status_code == 403
    submitted = client.post(
        f'/api/bulk-review/limited-batch/review/{review_id}/feedback',
        json={'recommendation': 'approve'},
    )
    assert submitted.status_code == 201


def test_follow_up_uses_newest_active_token_and_emails_it(app, monkeypatch):
    with app.app_context():
        review = seed_review()
        db.session.add_all([
            ReviewToken(
                token='old-valid', review_id=review.id,
                reviewer_email='reviewer@example.com',
                expires_at=datetime.now() + timedelta(days=2),
            ),
            ReviewToken(
                token='new-deactivated', review_id=review.id,
                reviewer_email='reviewer@example.com',
                expires_at=datetime.now() + timedelta(days=2),
                is_active=False,
            ),
        ])
        db.session.commit()
    delivered = []
    monkeypatch.setattr(
        'backend.routes.reviews.email_service.send_review_reminder',
        lambda **kwargs: delivered.append(kwargs) or True,
    )

    response = app.test_client().post(
        '/api/reviews/1/follow-up', headers=auth(app, 2)
    )
    assert response.status_code == 200
    assert delivered[0]['review_token'] == 'old-valid'


def test_follow_up_regenerates_exhausted_token(app, monkeypatch):
    with app.app_context():
        review = seed_review()
        review.due_date = datetime.now() - timedelta(days=30)
        db.session.add(ReviewToken(
            token='exhausted', review_id=review.id,
            reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=2),
            access_count=1, max_access_count=1,
        ))
        db.session.commit()
    delivered = []
    monkeypatch.setattr(
        'backend.routes.reviews.email_service.send_review_reminder',
        lambda **kwargs: delivered.append(kwargs) or True,
    )

    response = app.test_client().post(
        '/api/reviews/1/follow-up', headers=auth(app, 2)
    )
    assert response.status_code == 200
    replacement = ReviewToken.query.filter_by(is_active=True).one()
    assert replacement.token == delivered[0]['review_token']
    assert replacement.token != 'exhausted'
    assert replacement.expires_at > datetime.now() + timedelta(days=13)


def test_bulk_review_sanitizes_stored_feedback_and_hides_portal_token(app, monkeypatch):
    monkeypatch.setattr(
        'backend.routes.bulk_reviews.email_service.send_bulk_review_notification',
        lambda **kwargs: True,
    )
    with app.app_context():
        requester = Stakeholder(id=10, name='Owner', email='owner@example.com')
        reviewer = Stakeholder(id=11, name='Reviewer', email='reviewer@example.com', can_review=True)
        db.session.add_all([
            requester, reviewer,
            Topic(id=1, title='One', content='<p>One</p>'),
            Topic(id=2, title='Two', content='<p>Two</p>'),
        ])
        db.session.commit()

    client = app.test_client()
    created = client.post(
        '/api/reviews/bulk-request',
        json={'topic_ids': [1, 2], 'reviewer_id': 11},
        headers=auth(app, 2),
    )
    assert created.status_code == 201
    assert 'portal_url' not in created.get_json()
    with app.app_context():
        token = ReviewBatchToken.query.one().token
        review_id = Review.query.first().id
    submitted = client.post(
        f'/api/bulk-review/{token}/review/{review_id}/feedback',
        json={
            'recommendation': 'approve_with_changes',
            'feedback': '<img src=x onerror=alert(1)>Unsafe',
            'edited_content': '<p>Safe</p><script>alert(1)</script>',
            'feedback_items': [{'comment': '<script>alert(2)</script>Comment'}],
        },
    )
    assert submitted.status_code == 201
    review = db.session.get(Review, review_id)
    assert '<script' not in review.edited_content
    assert '<img' not in review.feedback
    assert '<script' not in ReviewFeedback.query.one().comment


def test_failed_bulk_email_can_be_securely_recovered_by_authenticated_requester(
    app, monkeypatch
):
    deliveries = []
    monkeypatch.setattr(
        'backend.routes.bulk_reviews.email_service.send_bulk_review_notification',
        lambda **kwargs: deliveries.append(kwargs) or len(deliveries) > 1,
    )
    with app.app_context():
        db.session.add_all([
            Stakeholder(id=10, name='Owner', email='owner@example.com'),
            Stakeholder(id=11, name='Reviewer', email='reviewer@example.com', can_review=True),
            Stakeholder(id=12, name='Outsider', email='other@example.com'),
            Topic(id=1, title='One', content='One'),
            Topic(id=2, title='Two', content='Two'),
        ])
        db.session.commit()

    client = app.test_client()
    created = client.post(
        '/api/reviews/bulk-request',
        json={'topic_ids': [1, 2], 'reviewer_id': 11},
        headers=auth(app, 2),
    )
    assert created.status_code == 201
    assert created.get_json()['email_delivery_unavailable'] is True
    assert 'portal_url' not in created.get_json()
    batch_id = created.get_json()['batch']['id']
    with app.app_context():
        batch = db.session.get(ReviewBatch, batch_id)
        batch.due_date = datetime.now() - timedelta(days=30)
        batch_token = ReviewBatchToken.query.one()
        batch_token.access_count = batch_token.max_access_count
        db.session.commit()

    denied = client.post(
        f'/api/reviews/batches/{batch_id}/resend', headers=auth(app, 3)
    )
    assert denied.status_code == 403
    resend = client.post(
        f'/api/reviews/batches/{batch_id}/resend', headers=auth(app, 2)
    )
    assert resend.status_code == 200
    assert resend.get_json()['email_sent'] is True
    assert 'token' not in resend.get_json()
    assert 'portal_url' not in resend.get_json()
    replacement = ReviewBatchToken.query.filter_by(is_active=True).one()
    assert deliveries[-1]['batch_token'] == replacement.token
    assert replacement.expires_at > datetime.now() + timedelta(days=13)


def test_publication_created_by_migration_preserves_rows():
    migration = importlib.import_module(
        'backend.migrations.versions.20261207_add_publication_created_by'
    )
    engine = create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE users (id INTEGER PRIMARY KEY)'))
        connection.execute(text('CREATE TABLE publications (id INTEGER PRIMARY KEY)'))
        connection.execute(text('INSERT INTO publications (id) VALUES (1)'))
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
            assert connection.execute(
                text('SELECT created_by FROM publications WHERE id = 1')
            ).scalar_one() is None
            migration.upgrade()
            migration.downgrade()


def test_publication_owner_migration_merges_existing_auth_heads():
    config = Config('backend/alembic.ini')
    config.set_main_option('script_location', 'backend/migrations')
    assert ScriptDirectory.from_config(config).get_heads() == [
        '20261207_publication_owner'
    ]


def test_batch_token_is_invalidated_when_batch_completes(app):
    with app.app_context():
        requester = Stakeholder(id=10, name='Owner', email='owner@example.com')
        reviewer = Stakeholder(id=11, name='Reviewer', email='reviewer@example.com')
        topic = Topic(id=1, title='Topic', content='Body')
        db.session.add_all([requester, reviewer, topic])
        db.session.flush()
        batch = ReviewBatch(requester_id=10, reviewer_id=11)
        db.session.add(batch)
        db.session.flush()
        review = Review(topic_id=1, requested_by=10, reviewer_id=11, batch_id=batch.id)
        token = ReviewBatchToken(
            token='batch-complete', batch_id=batch.id, reviewer_email='reviewer@example.com',
            expires_at=datetime.now() + timedelta(days=1),
        )
        db.session.add_all([review, token])
        db.session.commit()
        review_id = review.id

    response = app.test_client().post(
        f'/api/bulk-review/batch-complete/review/{review_id}/feedback',
        json={'recommendation': 'approve'},
    )
    assert response.status_code == 201
    assert ReviewBatchToken.query.filter_by(token='batch-complete').one().is_active is False


def test_outbound_url_validator_rejects_private_and_non_http_urls(monkeypatch):
    public = '93.184.216.34'
    monkeypatch.setattr(
        'backend.utils.url_security.socket.getaddrinfo',
        lambda *args, **kwargs: [(None, None, None, None, (public, 443))],
    )
    assert is_public_http_url(f'https://{public}/image.png')
    assert not is_public_http_url('http://127.0.0.1/private')
    assert not is_public_http_url('file:///etc/passwd')
    assert not is_public_http_url('http://user:pass@example.com/')


def test_public_image_redirect_logs_no_absolute_path_or_url(app, caplog):
    with app.app_context():
        with patch('backend.routes.public_images.is_public_http_url', return_value=False):
            response = app.test_client().get('/images/imports/999/not-found.png')
    assert response.status_code == 404
    assert '/workspaces/' not in caplog.text
    assert 'not-found.png' not in caplog.text


def test_shared_ip_rate_limit_key_only_uses_credentials_for_login(app):
    with app.test_request_context('/api/users/login', method='POST',
                                  json={'email': 'a@example.com'},
                                  environ_base={'REMOTE_ADDR': '203.0.113.10'}):
        first = request_rate_limit_key()
    with app.test_request_context('/api/users/login', method='POST',
                                  json={'email': 'b@example.com'},
                                  environ_base={'REMOTE_ADDR': '203.0.113.10'}):
        second = request_rate_limit_key()
    assert first != second

    with app.test_request_context('/api/reviews/1/generate-token', method='POST',
                                  json={'email': 'a@example.com'},
                                  environ_base={'REMOTE_ADDR': '203.0.113.10'}):
        first = request_rate_limit_key()
    with app.test_request_context('/api/reviews/1/generate-token', method='POST',
                                  json={'email': 'b@example.com'},
                                  environ_base={'REMOTE_ADDR': '203.0.113.10'}):
        second = request_rate_limit_key()
    assert first == second


def test_bulk_review_portal_does_not_expose_declined_review_content(app):
    with app.app_context():
        requester = Stakeholder(id=10, name='Owner', email='owner@example.com')
        reviewer = Stakeholder(id=11, name='Reviewer', email='reviewer@example.com')
        visible_topic = Topic(id=1, title='Visible', content='Current visible content')
        declined_topic = Topic(id=2, title='Declined', content='Revised confidential draft')
        db.session.add_all([requester, reviewer, visible_topic, declined_topic])
        db.session.flush()
        batch = ReviewBatch(requester_id=10, reviewer_id=11)
        db.session.add(batch)
        db.session.flush()
        db.session.add_all([
            Review(
                topic_id=visible_topic.id, requested_by=10, reviewer_id=11,
                batch_id=batch.id, status='pending',
            ),
            Review(
                topic_id=declined_topic.id, requested_by=10, reviewer_id=11,
                batch_id=batch.id, status='declined',
            ),
            ReviewBatchToken(
                token='declined-review-batch', batch_id=batch.id,
                reviewer_email='reviewer@example.com',
                expires_at=datetime.now() + timedelta(days=1),
            ),
        ])
        db.session.commit()

    response = app.test_client().get('/api/bulk-review/declined-review-batch')

    assert response.status_code == 200
    topics = response.get_json()['topics']
    assert [topic['topic_title'] for topic in topics] == ['Visible']
    assert 'Revised confidential draft' not in response.get_data(as_text=True)
