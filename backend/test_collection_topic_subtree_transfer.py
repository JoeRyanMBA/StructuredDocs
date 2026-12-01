import pytest
from flask import Flask
from flask_jwt_extended import create_access_token
from sqlalchemy import event, select

from backend.extensions import db, jwt
from backend.models import Collection, Topic, collection_topic_tree
from backend.routes.collections import collections_bp


@pytest.fixture
def collections_app(tmp_path):
    app = Flask(__name__)
    app.config.update(
        TESTING=True,
        SQLALCHEMY_DATABASE_URI=f'sqlite:///{tmp_path / "subtree-transfer.sqlite"}',
        JWT_SECRET_KEY='subtree-transfer-testing-secret-key',
    )
    db.init_app(app)
    jwt.init_app(app)
    app.register_blueprint(collections_bp)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def auth_headers():
    return {'Authorization': f'Bearer {create_access_token(identity="1")}'}


def add_topic(title):
    topic = Topic(title=title)
    db.session.add(topic)
    db.session.flush()
    return topic


def assign(collection, topic, parent=None, position=0):
    db.session.execute(
        collection_topic_tree.insert().values(
            collection_id=collection.id,
            topic_id=topic.id,
            parent_topic_id=parent.id if parent else None,
            position=position,
        )
    )


def hierarchy_rows(collection_id):
    rows = db.session.execute(
        select(collection_topic_tree)
        .where(collection_topic_tree.c.collection_id == collection_id)
        .order_by(
            collection_topic_tree.c.position,
            collection_topic_tree.c.topic_id,
        )
    ).mappings().all()
    rows = sorted(
        rows,
        key=lambda row: (
            row['parent_topic_id'] is not None,
            row['position'],
            row['topic_id'],
        ),
    )
    return [
        (row['topic_id'], row['parent_topic_id'], row['position'])
        for row in rows
    ]


def test_copy_subtree_preserves_hierarchy_and_inserts_in_destination_order(
    collections_app,
):
    source = Collection(name='Source', form_number='SRC-1', position=0)
    destination = Collection(name='Destination', form_number='DST-1', position=1)
    db.session.add_all([source, destination])
    db.session.flush()

    first = add_topic('First destination')
    root = add_topic('Selected root')
    child_a = add_topic('Child A')
    child_b = add_topic('Child B')
    last = add_topic('Last destination')
    assign(destination, first, position=10)
    assign(destination, last, position=20)
    assign(source, root, position=4)
    assign(source, child_a, root, position=3)
    assign(source, child_b, root, position=8)
    db.session.commit()

    response = collections_app.test_client().post(
        f'/api/collections/{source.id}/topics/{root.id}/transfer',
        json={
            'operation': 'copy',
            'destination_collection_id': destination.id,
            'destination_position': 1,
        },
        headers=auth_headers(),
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload['operation'] == 'copy'
    assert payload['topic_ids'] == [root.id, child_a.id, child_b.id]
    assert payload['destination_collection_created'] is False
    assert hierarchy_rows(destination.id) == [
        (first.id, None, 0),
        (root.id, None, 1),
        (last.id, None, 2),
        (child_a.id, root.id, 0),
        (child_b.id, root.id, 1),
    ]
    assert hierarchy_rows(source.id) == [
        (root.id, None, 4),
        (child_a.id, root.id, 3),
        (child_b.id, root.id, 8),
    ]


def test_move_subtree_can_create_destination_collection(collections_app):
    source = Collection(name='Source', form_number='SRC-2', position=0)
    db.session.add(source)
    db.session.flush()
    source_sibling = add_topic('Source sibling')
    root = add_topic('Move root')
    child = add_topic('Move child')
    assign(source, source_sibling, position=0)
    assign(source, root, position=1)
    assign(source, child, root, position=0)
    db.session.commit()

    response = collections_app.test_client().post(
        '/api/collections/topic-tree-transfer',
        json={
            'source_collection_id': source.id,
            'root_topic_id': root.id,
            'operation': 'move',
            'new_collection': {
                'name': 'Created destination',
                'description': 'Created atomically',
                'position': 2,
            },
        },
        headers=auth_headers(),
    )

    assert response.status_code == 200
    payload = response.get_json()
    destination = db.session.get(Collection, payload['destination_collection_id'])
    assert destination is not None
    assert destination.name == 'Created destination'
    assert destination.form_number.startswith('AUTO-')
    assert payload['destination_collection_created'] is True
    assert hierarchy_rows(destination.id) == [
        (root.id, None, 0),
        (child.id, root.id, 0),
    ]
    assert hierarchy_rows(source.id) == [(source_sibling.id, None, 0)]
    assert Topic.query.count() == 3


def test_duplicate_destination_topic_rejects_move_without_changing_source(
    collections_app,
):
    source = Collection(name='Source', form_number='SRC-3', position=0)
    destination = Collection(name='Destination', form_number='DST-3', position=1)
    db.session.add_all([source, destination])
    db.session.flush()
    root = add_topic('Shared root')
    child = add_topic('Child')
    assign(source, root, position=0)
    assign(source, child, root, position=0)
    assign(destination, child, position=0)
    db.session.commit()

    before_source = hierarchy_rows(source.id)
    before_destination = hierarchy_rows(destination.id)
    response = collections_app.test_client().post(
        f'/api/collections/{source.id}/topics/{root.id}/transfer',
        json={
            'operation': 'move',
            'destination_collection_id': destination.id,
        },
        headers=auth_headers(),
    )

    assert response.status_code == 409
    assert response.get_json()['topic_ids'] == [child.id]
    assert hierarchy_rows(source.id) == before_source
    assert hierarchy_rows(destination.id) == before_destination


def test_transfer_write_failure_rolls_back_destination_repacking_and_source_move(
    collections_app,
):
    source = Collection(name='Source', form_number='SRC-4', position=0)
    destination = Collection(name='Destination', form_number='DST-4', position=1)
    db.session.add_all([source, destination])
    db.session.flush()
    existing = add_topic('Existing')
    root = add_topic('Move root')
    assign(source, root, position=0)
    assign(destination, existing, position=7)
    db.session.commit()

    def fail_destination_insert(conn, cursor, statement, parameters, context, executemany):
        if 'INSERT INTO collection_topic_tree' in statement:
            raise RuntimeError('simulated hierarchy insert failure')

    event.listen(db.engine, 'before_cursor_execute', fail_destination_insert)
    try:
        response = collections_app.test_client().post(
            f'/api/collections/{source.id}/topics/{root.id}/transfer',
            json={
                'operation': 'move',
                'destination_collection_id': destination.id,
                'destination_position': 0,
            },
            headers=auth_headers(),
        )
    finally:
        event.remove(db.engine, 'before_cursor_execute', fail_destination_insert)

    assert response.status_code == 500
    assert hierarchy_rows(source.id) == [(root.id, None, 0)]
    assert hierarchy_rows(destination.id) == [(existing.id, None, 7)]


def test_transfer_rejects_subtree_that_exceeds_destination_depth(collections_app):
    source = Collection(name='Source', form_number='DEPTH-SRC', position=0)
    destination = Collection(name='Destination', form_number='DEPTH-DST', position=1)
    db.session.add_all([source, destination])
    db.session.flush()

    root = add_topic('Root')
    child = add_topic('Child')
    assign(source, root, position=0)
    assign(source, child, root, position=0)

    destination_ancestor = None
    for depth in range(4):
        ancestor = add_topic(f'Destination ancestor {depth}')
        assign(destination, ancestor, destination_ancestor, position=0)
        destination_ancestor = ancestor
    db.session.commit()

    response = collections_app.test_client().post(
        f'/api/collections/{source.id}/topics/{root.id}/transfer',
        json={
            'operation': 'copy',
            'destination_collection_id': destination.id,
            'destination_parent_topic_id': destination_ancestor.id,
        },
        headers=auth_headers(),
    )

    assert response.status_code == 400
    assert 'five-level' in response.get_json()['error']
    assert hierarchy_rows(source.id) == [
        (root.id, None, 0),
        (child.id, root.id, 0),
    ]
    assert child.id not in {
        row[0] for row in hierarchy_rows(destination.id)
    }


@pytest.mark.parametrize(
    'payload,error',
    [
        ({'operation': 'merge', 'destination_collection_id': 999}, 'operation'),
        ({'operation': 'copy'}, 'exactly one'),
        (
            {
                'operation': 'copy',
                'new_collection': {'name': ''},
            },
            'name',
        ),
        (
            {
                'operation': 'copy',
                'destination_collection_id': 999,
                'destination_position': -1,
            },
            'destination_position',
        ),
    ],
)
def test_transfer_validates_request_without_creating_collection(
    collections_app, payload, error
):
    source = Collection(name='Source', form_number='VALIDATION-SRC', position=0)
    db.session.add(source)
    db.session.flush()
    topic = add_topic('Validation topic')
    assign(source, topic, position=0)
    db.session.commit()

    response = collections_app.test_client().post(
        f'/api/collections/{source.id}/topics/{topic.id}/transfer',
        json=payload,
        headers=auth_headers(),
    )

    assert response.status_code == 400
    assert error in response.get_json()['error']
    assert Collection.query.count() == 1
