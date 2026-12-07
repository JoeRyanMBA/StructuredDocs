from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime, timezone, timedelta
from collections import defaultdict
import uuid
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from ..models import db, Collection, Topic, collection_topic_tree, Project, Publication, PublicationNode, ProjectStakeholder, Stakeholder, User, build_variable_mapping_for_collection, substitute_variables_in_text
from ..services.export_branding import get_export_branding_template_for_collection
from ..utils.audit import log_audit
from .users import _require_admin

collections_bp = Blueprint('collections', __name__, url_prefix='/api/collections')


def _snapshot_publication_content(content):
    from .publications import snapshot_snippets
    return snapshot_snippets(content)


def _can_manage_collection_project(project_id):
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return False
    user = db.session.get(User, user_id)
    if not user or not user.active:
        return False
    if user.role == 'admin':
        return True
    if project_id is None or not user.email:
        return False
    return (
        db.session.query(ProjectStakeholder.id)
        .join(Stakeholder, Stakeholder.id == ProjectStakeholder.stakeholder_id)
        .filter(
            ProjectStakeholder.project_id == project_id,
            ProjectStakeholder.role == 'project_manager',
            Stakeholder.active.is_(True),
            db.func.lower(db.func.trim(Stakeholder.email)) == user.email.strip().lower(),
        )
        .first()
        is not None
    )


def _require_non_negative_int(value, field_name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f'{field_name} must be a non-negative integer')
    return value


def _optional_int(value, field_name):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f'{field_name} must be a positive integer or null')
    return value

@collections_bp.route('', methods=['GET'])
@collections_bp.route('/', methods=['GET'])
@jwt_required()
def list_collections():
    current_app.logger.debug(f" Collections GET request received")
    try:
        from sqlalchemy.orm import joinedload
        from sqlalchemy import func as sqlfunc

        # Load all collections with their projects in one query (no topics JOIN)
        all_cols = Collection.query \
            .options(joinedload(Collection.project)) \
            .order_by(Collection.position).all()

        # Count topics per collection in a single GROUP BY query
        topic_counts = dict(
            db.session.query(
                collection_topic_tree.c.collection_id,
                sqlfunc.count(collection_topic_tree.c.topic_id)
            ).group_by(collection_topic_tree.c.collection_id).all()
        )

        col_map = {c.id: c for c in all_cols}

        def build_col_dict(col):
            return {
                'id': col.id,
                'name': col.name,
                'form_number': col.form_number,
                'description': col.description,
                'position': col.position,
                'parentId': col.parent_id,
                'projectId': col.project_id,
                'archived': col.archived,
                'topics_count': topic_counts.get(col.id, 0),
                'created_at': col.created_at.isoformat() if col.created_at else None,
                'updated_at': col.updated_at.isoformat() if col.updated_at else None,
                'projectName': col.project.name if col.project else None,
                'topics': [],  # Full topic tree loaded per-collection on the detail page
                'children': [
                    build_col_dict(col_map[c.id])
                    for c in sorted(
                        [c for c in all_cols if c.parent_id == col.id],
                        key=lambda x: x.position
                    )
                ]
            }

        roots = sorted([c for c in all_cols if c.parent_id is None], key=lambda x: x.position)
        tree = [build_col_dict(c) for c in roots]
        current_app.logger.info(f" Returning {len(roots)} root collections ({len(all_cols)} total)")
        return jsonify(tree), 200
    except Exception as e:
        current_app.logger.error(f" Error in list_collections: {e}")
        return jsonify({"error": str(e)}), 500

@collections_bp.route('/<int:collection_id>', methods=['GET'])
@jwt_required()
def get_collection(collection_id):
    """Get a single collection with its full topic hierarchy."""
    try:
        col = db.session.get(Collection, collection_id)
        if not col:
            return jsonify({"error": "Collection not found"}), 404
        return jsonify(col.to_dict(include_children=True, include_topics=True)), 200
    except Exception as e:
        current_app.logger.exception(f"Error in get_collection {collection_id}: {e}")
        return jsonify({"error": str(e)}), 500


@collections_bp.route('/stats', methods=['GET'])
@jwt_required()
def get_collections_stats():
    """Get statistics for collections dashboard"""
    try:
        from sqlalchemy import func as sqlfunc

        total_collections = db.session.query(sqlfunc.count(Collection.id)).scalar() or 0
        root_collections = db.session.query(sqlfunc.count(Collection.id)).filter_by(parent_id=None).scalar() or 0

        # Count total topics via pivot table (single query, no lazy loading)
        total_topics = db.session.query(sqlfunc.count(collection_topic_tree.c.topic_id)).scalar() or 0

        now = datetime.utcnow()
        one_week_ago = now - timedelta(days=7)
        new_this_week = db.session.query(sqlfunc.count(Collection.id))\
            .filter(Collection.created_at >= one_week_ago).scalar() or 0

        avg_topics = round(total_topics / total_collections) if total_collections > 0 else 0

        stats = {
            'total': total_collections,
            'active': total_collections,
            'totalTopics': total_topics,
            'newThisWeek': new_this_week,
            'avgTopics': avg_topics,
            'rootCollections': root_collections,
        }

        current_app.logger.debug(f"📊 Collections stats: {stats}")
        return jsonify(stats), 200

    except Exception as e:
        current_app.logger.error(f" Error calculating collections stats: {e}")
        return jsonify({"error": str(e)}), 500

@collections_bp.route('', methods=['PUT'])
@collections_bp.route('/', methods=['PUT'])
@jwt_required()
def update_collections():
    """
    Expect payload: an array of nested nodes:
    [
      { id, parentId, position, children:[ ... ], topics: [...] },
      …
    ]
    """
    payload = request.get_json()
    current_app.logger.debug(f" Updating collections with payload: {payload}")

    def walk(nodes):
      for node in nodes:
        col = Collection.query.get(node['id'])
        if not col:
            current_app.logger.warning(f" Collection {node['id']} not found, skipping")
            continue
        
        # Update collection properties
        col.parent_id = node.get('parentId')
        col.position  = node.get('position', 0)
        
        # Handle topics assignment
        if 'topics' in node:
            current_app.logger.debug(f"📋 Updating topics for collection {col.id}: {node['topics']}")
            
            # Clear existing relationships for this collection
            db.session.execute(
                collection_topic_tree.delete().where(
                    collection_topic_tree.c.collection_id == col.id
                )
            )
            
            # Add new relationships with hierarchical support
            def add_topics_recursively(topics, parent_topic_id=None, collection=col):
                for idx, t in enumerate(topics):
                    current_app.logger.debug(f"➕ Adding topic {t['id']} to collection {collection.id} at position {idx}, parent: {parent_topic_id}")
                    db.session.execute(
                        collection_topic_tree.insert().values(
                            collection_id=collection.id,
                            topic_id=t['id'],
                            position=idx,
                            parent_topic_id=parent_topic_id
                        )
                    )
                    # Recursively add child topics
                    if 'children' in t and t['children']:
                        add_topics_recursively(t['children'], t['id'], collection)
            
            add_topics_recursively(node['topics'])
        
        # Recurse into children
        if node.get('children'):
          walk(node['children'])

    try:
        walk(payload)
        db.session.commit()
        current_app.logger.debug("✅ Collections updated successfully")
        return jsonify({'message': 'collection tree updated'}), 200
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f" Error updating collections: {e}")
        return jsonify({'error': str(e)}), 500

@collections_bp.route('', methods=['POST'])
@jwt_required()
def create_collection():
    """
    Create a new collection.
    Expects JSON payload: { 
        "name": str, 
        "form_number": str,
        "description": str (optional),
        "parentId": int (optional), 
        "position": int (optional),
        "projectId": int (optional)
    }
    """
    data = request.get_json()
    name = data.get('name')
    form_number = data.get('form_number')
    description = data.get('description')
    parent_id = data.get('parentId')
    project_id = data.get('projectId')
    position = data.get('position', 0)

    if not name:
        return jsonify({'error': 'Collection name is required'}), 400
    
    if not form_number:
        return jsonify({'error': 'Collection ID (Form Number) is required'}), 400
    
    # Check if form_number already exists
    existing = Collection.query.filter_by(form_number=form_number).first()
    if existing:
        return jsonify({'error': f'Collection ID "{form_number}" already exists'}), 400

    new_collection = Collection(
        name=name, 
        form_number=form_number,
        description=description,
        parent_id=parent_id, 
        project_id=project_id,
        position=position
    )
    db.session.add(new_collection)
    db.session.commit()
    log_audit('create', 'collection', new_collection.id, details={'name': new_collection.name})
    return jsonify(new_collection.to_dict()), 201


@collections_bp.route(
    '/<int:source_collection_id>/topics/<int:topic_id>/transfer',
    methods=['POST'],
)
@collections_bp.route('/topic-tree-transfer', methods=['POST'])
@jwt_required()
def transfer_topic_subtree(source_collection_id=None, topic_id=None):
    """Atomically copy or move a topic subtree between collections.

    The subtree is identified by the selected topic's row in the source
    collection hierarchy. Exactly one of ``destination_collection_id`` or
    ``new_collection`` must be supplied.
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON request body is required'}), 400

    if source_collection_id is None:
        try:
            source_collection_id = _optional_int(
                data.get('source_collection_id'),
                'source_collection_id',
            )
            topic_id = _optional_int(data.get('root_topic_id'), 'root_topic_id')
        except ValueError as exc:
            current_app.logger.warning(
                'Invalid topic-tree-transfer request payload',
                exc_info=exc,
            )
            return jsonify({
                'error': 'Invalid value for source_collection_id or root_topic_id'
            }), 400
        if source_collection_id is None or topic_id is None:
            return jsonify({
                'error': 'source_collection_id and root_topic_id are required'
            }), 400

    operation = data.get('operation')
    if operation not in ('copy', 'move'):
        return jsonify({'error': 'operation must be either "copy" or "move"'}), 400

    destination_collection_id = data.get('destination_collection_id')
    new_collection_data = data.get('new_collection')
    if (destination_collection_id is None) == (new_collection_data is None):
        return jsonify({
            'error': 'Provide exactly one of destination_collection_id or new_collection'
        }), 400

    try:
        destination_collection_id = (
            _optional_int(destination_collection_id, 'destination_collection_id')
            if destination_collection_id is not None else None
        )
        destination_parent_topic_id = _optional_int(
            data.get('destination_parent_topic_id'),
            'destination_parent_topic_id',
        )
        requested_position = data.get('destination_position')
        if requested_position is not None:
            requested_position = _require_non_negative_int(
                requested_position, 'destination_position'
            )
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    try:
        # Lock the collection rows used by the operation. On databases that
        # support row locks this serializes competing transfers into the same
        # source or destination hierarchy.
        source_collection = db.session.execute(
            select(Collection)
            .where(Collection.id == source_collection_id)
            .with_for_update()
        ).scalar_one_or_none()
        if source_collection is None:
            return jsonify({'error': 'Source collection not found'}), 404

        destination_collection = None
        destination_created = False
        new_collection_args = None
        if destination_collection_id is not None:
            destination_collection = db.session.execute(
                select(Collection)
                .where(Collection.id == destination_collection_id)
                .with_for_update()
            ).scalar_one_or_none()
            if destination_collection is None:
                return jsonify({'error': 'Destination collection not found'}), 404
            if destination_collection.id == source_collection.id:
                return jsonify({
                    'error': 'Source and destination collections must be different'
                }), 400
        else:
            if not isinstance(new_collection_data, dict):
                return jsonify({'error': 'new_collection must be an object'}), 400

            name = new_collection_data.get('name')
            form_number = new_collection_data.get('form_number')
            if not isinstance(name, str) or not name.strip():
                return jsonify({'error': 'New collection name is required'}), 400
            if len(name.strip()) > 200:
                return jsonify({'error': 'New collection name cannot exceed 200 characters'}), 400
            if form_number is None:
                form_number = f'AUTO-{uuid.uuid4().hex[:12].upper()}'
            elif not isinstance(form_number, str) or not form_number.strip():
                return jsonify({'error': 'New collection form_number must be a non-empty string'}), 400
            if len(form_number.strip()) > 100:
                return jsonify({'error': 'New collection form_number cannot exceed 100 characters'}), 400

            description = new_collection_data.get('description')
            if description is not None and not isinstance(description, str):
                return jsonify({'error': 'New collection description must be a string or null'}), 400

            try:
                new_parent_id = _optional_int(
                    new_collection_data.get(
                        'parent_id',
                        new_collection_data.get('parentId'),
                    ),
                    'new_collection.parent_id',
                )
                new_project_id = _optional_int(
                    new_collection_data.get(
                        'project_id',
                        new_collection_data.get('projectId'),
                    ),
                    'new_collection.project_id',
                )
                new_collection_position = _require_non_negative_int(
                    new_collection_data.get('position', 0),
                    'new_collection.position',
                )
            except ValueError as exc:
                return jsonify({'error': str(exc)}), 400

            if db.session.execute(
                select(Collection.id).where(Collection.form_number == form_number.strip())
            ).first():
                return jsonify({'error': 'A collection with that form_number already exists'}), 409
            if new_parent_id is not None and db.session.get(Collection, new_parent_id) is None:
                return jsonify({'error': 'New collection parent not found'}), 404
            if new_project_id is not None and db.session.get(Project, new_project_id) is None:
                return jsonify({'error': 'New collection project not found'}), 404

            new_collection_args = {
                'name': name.strip(),
                'form_number': form_number.strip(),
                'description': description,
                'parent_id': new_parent_id,
                'project_id': new_project_id,
                'position': new_collection_position,
            }

        source_rows = db.session.execute(
            select(collection_topic_tree)
            .where(collection_topic_tree.c.collection_id == source_collection_id)
            .order_by(
                collection_topic_tree.c.position,
                collection_topic_tree.c.topic_id,
            )
            .with_for_update()
        ).mappings().all()

        selected_rows = [row for row in source_rows if row['topic_id'] == topic_id]
        if not selected_rows:
            return jsonify({'error': 'Selected topic is not assigned to the source collection'}), 404
        if len(selected_rows) != 1:
            return jsonify({
                'error': 'Source collection hierarchy contains duplicate assignments for the selected topic'
            }), 409

        children_by_parent = defaultdict(list)
        for row in source_rows:
            children_by_parent[row['parent_topic_id']].append(row)
        for children in children_by_parent.values():
            children.sort(key=lambda row: (row['position'], row['topic_id']))

        # Capture hierarchy and order before destination rows are changed.
        subtree_rows = []
        subtree_topic_ids = set()

        def collect_subtree(current_topic_id):
            if current_topic_id in subtree_topic_ids:
                raise ValueError('cycle or duplicate assignment')
            subtree_topic_ids.add(current_topic_id)
            subtree_rows.append(current_topic_id)
            for child_row in children_by_parent.get(current_topic_id, []):
                collect_subtree(child_row['topic_id'])

        try:
            collect_subtree(topic_id)
        except ValueError:
            return jsonify({
                'error': 'Source collection hierarchy contains a cycle or duplicate assignment'
            }), 409

        if destination_collection_id is not None:
            destination_rows = db.session.execute(
                select(collection_topic_tree)
                .where(collection_topic_tree.c.collection_id == destination_collection_id)
                .order_by(
                    collection_topic_tree.c.position,
                    collection_topic_tree.c.topic_id,
                )
                .with_for_update()
            ).mappings().all()
        else:
            destination_rows = []
        destination_topic_ids = {row['topic_id'] for row in destination_rows}
        duplicate_ids = sorted(subtree_topic_ids.intersection(destination_topic_ids))
        if duplicate_ids:
            return jsonify({
                'error': 'One or more subtree topics are already assigned to the destination collection',
                'topic_ids': duplicate_ids,
            }), 409

        if destination_parent_topic_id is not None and (
            destination_parent_topic_id not in destination_topic_ids
        ):
            return jsonify({
                'error': 'destination_parent_topic_id is not assigned to the destination collection'
            }), 400

        subtree_depth = {}

        def measure_subtree_depth(parent_topic_id):
            depths = [
                measure_subtree_depth(child_row['topic_id'])
                for child_row in children_by_parent.get(parent_topic_id, [])
            ]
            subtree_depth[parent_topic_id] = 1 + max(depths, default=0)
            return subtree_depth[parent_topic_id]

        subtree_height = measure_subtree_depth(topic_id)
        if destination_parent_topic_id is None:
            destination_parent_depth = -1
        else:
            destination_rows_by_topic = {
                row['topic_id']: row for row in destination_rows
            }
            destination_parent_depth = 0
            ancestor_id = destination_parent_topic_id
            visited_ancestors = set()
            while True:
                if ancestor_id in visited_ancestors:
                    return jsonify({
                        'error': 'Destination collection hierarchy contains a cycle'
                    }), 409
                visited_ancestors.add(ancestor_id)
                ancestor = destination_rows_by_topic.get(ancestor_id)
                if ancestor is None:
                    return jsonify({
                        'error': 'Destination collection hierarchy is incomplete'
                    }), 409
                if ancestor['parent_topic_id'] is None:
                    break
                destination_parent_depth += 1
                ancestor_id = ancestor['parent_topic_id']

        resulting_max_depth = destination_parent_depth + subtree_height
        if resulting_max_depth > 4:
            return jsonify({
                'error': (
                    'The transferred subtree would exceed the supported '
                    'five-level topic hierarchy'
                )
            }), 400

        destination_siblings = [
            row for row in destination_rows
            if row['parent_topic_id'] == destination_parent_topic_id
        ]
        destination_siblings.sort(key=lambda row: (row['position'], row['topic_id']))
        destination_position = (
            len(destination_siblings)
            if requested_position is None else requested_position
        )
        if destination_position > len(destination_siblings):
            return jsonify({
                'error': (
                    'destination_position cannot exceed the number of existing '
                    'destination siblings'
                )
            }), 400

        if new_collection_args is not None:
            destination_collection = Collection(**new_collection_args)
            db.session.add(destination_collection)
            # Obtain the id while retaining this entire operation in one transaction.
            db.session.flush()
            destination_created = True
            destination_collection_id = destination_collection.id

        # Repack only the affected sibling level. This removes collisions from
        # sparse or duplicated existing positions while preserving its order.
        for index, row in enumerate(destination_siblings):
            new_position = index if index < destination_position else index + 1
            db.session.execute(
                collection_topic_tree.update()
                .where(
                    collection_topic_tree.c.collection_id == destination_collection_id,
                    collection_topic_tree.c.topic_id == row['topic_id'],
                    collection_topic_tree.c.parent_topic_id.is_(
                        row['parent_topic_id']
                    ),
                )
                .values(position=new_position)
            )

        subtree_parent = {topic_id: destination_parent_topic_id}
        subtree_position = {topic_id: destination_position}

        def queue_children(parent_topic_id):
            for child_index, child_row in enumerate(
                children_by_parent.get(parent_topic_id, [])
            ):
                child_topic_id = child_row['topic_id']
                subtree_parent[child_topic_id] = parent_topic_id
                subtree_position[child_topic_id] = child_index
                queue_children(child_topic_id)

        queue_children(topic_id)

        for current_topic_id in subtree_rows:
            db.session.execute(
                collection_topic_tree.insert().values(
                    collection_id=destination_collection_id,
                    topic_id=current_topic_id,
                    parent_topic_id=subtree_parent[current_topic_id],
                    position=subtree_position[current_topic_id],
                )
            )

        if operation == 'move':
            db.session.execute(
                collection_topic_tree.delete().where(
                    collection_topic_tree.c.collection_id == source_collection_id,
                    collection_topic_tree.c.topic_id.in_(subtree_topic_ids),
                )
            )

        log_audit(
            operation,
            'topic_subtree',
            resource_id=topic_id,
            details={
                'source_collection_id': source_collection_id,
                'destination_collection_id': destination_collection_id,
                'topic_ids': subtree_rows,
            },
        )
        if destination_created:
            log_audit(
                'create',
                'collection',
                resource_id=destination_collection_id,
                details={'name': destination_collection.name},
            )
        db.session.commit()

        return jsonify({
            'message': f'Topic subtree {operation} completed',
            'operation': operation,
            'source_collection_id': source_collection_id,
            'destination_collection_id': destination_collection_id,
            'destination_parent_topic_id': destination_parent_topic_id,
            'destination_position': destination_position,
            'root_topic_id': topic_id,
            'topic_ids': subtree_rows,
            'topic_count': len(subtree_rows),
            'destination_collection_created': destination_created,
            'destination_collection': destination_collection.to_dict(
                include_children=False,
                include_topics=False,
            ),
        }), 200
    except IntegrityError:
        db.session.rollback()
        current_app.logger.exception('Topic subtree transfer integrity error')
        return jsonify({'error': 'Topic subtree transfer conflicted with stored data'}), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Topic subtree transfer failed')
        return jsonify({'error': 'Internal server error'}), 500

@collections_bp.route('/<int:collection_id>', methods=['PUT'])
@jwt_required()
def update_collection(collection_id):
    """
    Update a specific collection's properties.
    Expects JSON payload with fields to update: { "name": str, "form_number": str, "description": str, etc. }
    """
    try:
        collection = Collection.query.get_or_404(collection_id)
        data = request.get_json()
        
        # Update allowed fields
        if 'name' in data:
            collection.name = data['name']
        
        if 'form_number' in data:
            # Check if form_number already exists (excluding current collection)
            existing = Collection.query.filter(
                Collection.form_number == data['form_number'],
                Collection.id != collection_id
            ).first()
            if existing:
                return jsonify({'error': f'Collection ID "{data["form_number"]}" already exists'}), 400
            collection.form_number = data['form_number']
        
        if 'description' in data:
            collection.description = data['description']
        
        if 'project_id' in data and data['project_id'] != collection.project_id:
            new_project_id = data['project_id']
            if (
                not _can_manage_collection_project(collection.project_id)
                or not _can_manage_collection_project(new_project_id)
            ):
                return jsonify({'error': 'Forbidden'}), 403
            collection.project_id = new_project_id
        
        if 'parent_id' in data:
            collection.parent_id = data['parent_id']
        
        if 'position' in data:
            collection.position = data['position']
        
        db.session.commit()
        log_audit('update', 'collection', collection_id, details={'name': collection.name})
        return jsonify(collection.to_dict()), 200
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@collections_bp.route('/<int:collection_id>/publish', methods=['POST'])
@jwt_required()
def publish_collection(collection_id):
    """
    Convert a collection to a publication for publishing.
    This creates a Publication and PublicationNode structure from the Collection.
    """
    current_app.logger.debug(f"🎯 PUBLISH: Starting publish for collection {collection_id}")
    try:
        collection = Collection.query.get_or_404(collection_id)
        current_app.logger.debug(f"🎯 PUBLISH: Found collection '{collection.name}' with {len(collection.topics)} topics")
        existing_pub = Publication.query.filter_by(source_collection_id=collection.id).first()
        if existing_pub:
            from .publications import _can_manage_publication
            if not _can_manage_publication(existing_pub):
                return jsonify({'error': 'Forbidden'}), 403

        # Determine which variable slugs are actually used in this collection's content
        current_app.logger.debug(f"🎯 PUBLISH: Scanning for variable tokens in collection content")
        import re
        token_re = re.compile(r'\{\{([A-Za-z0-9_\-]+)\}\}')
        used_slugs = set()
        def gather_used_slugs(coll):
            # Scan topics directly in this collection
            for t in coll.topics:
                for field in ((t.title or ''), (t.content or '')):
                    for slug in token_re.findall(field):
                        used_slugs.add(slug)
            # Recurse into child collections
            for child in getattr(coll, 'children', []) or []:
                gather_used_slugs(child)
        gather_used_slugs(collection)
        current_app.logger.debug(f"🎯 PUBLISH: Found variable tokens: {used_slugs}")

        if existing_pub:
            current_app.logger.debug(f"🎯 PUBLISH: Found existing publication '{existing_pub.title}' (id={existing_pub.id})")
            var_mapping, unresolved = build_variable_mapping_for_collection(collection.id)
            current_app.logger.debug(f"🎯 PUBLISH: Variable mapping: {var_mapping}, unresolved: {unresolved}")
            # Only consider unresolved variables that are actually used in this collection
            unresolved_in_use = [s for s in unresolved if s in used_slugs]
            current_app.logger.debug(f"🎯 PUBLISH: Unresolved variables in use: {unresolved_in_use}")
            if unresolved_in_use:
                current_app.logger.debug(f"🎯 PUBLISH: Blocking publish - unresolved variables detected")
                # Get detailed variable information for the frontend
                from ..models import Variable
                variables_info = []
                for var_slug in unresolved_in_use:
                    var = Variable.query.filter_by(slug=var_slug).first()
                    if var:
                        variables_info.append({
                            'id': var.id,
                            'slug': var.slug,
                            'name': var.name,
                            'description': var.description,
                            'values': [{'id': v.id, 'value': v.value, 'is_default': v.is_default} for v in var.values]
                        })
                
                return jsonify({
                    'error': 'Variables must be configured before publishing.',
                    'requires_variable_selection': True,
                    'unresolved_variables': unresolved_in_use,
                    'variables_info': variables_info,
                    'publish_setup_endpoint': f'/api/variables/collections/{collection.id}/publish-setup',
                    'collection_id': collection.id,
                    'message': f'This collection contains {len(unresolved_in_use)} variable(s) that need to be configured before publishing.'
                }), 400
            current_app.logger.debug(f"🎯 PUBLISH: Updating existing publication")
            existing_pub.description = collection.description or f"Published from Collection '{collection.name}' containing {len(collection.topics)} topics"
            existing_pub.form_number = collection.form_number
            existing_pub.source_collection_id = collection.id
            existing_pub.branding_template_name = get_export_branding_template_for_collection(collection.id)
            if existing_pub.created_by is None:
                existing_pub.created_by = int(get_jwt_identity())
            # Use naive UTC to match DB column
            existing_pub.created_at = datetime.utcnow()
            current_app.logger.debug(f"🎯 PUBLISH: Deleting existing publication nodes")
            PublicationNode.query.filter_by(publication_id=existing_pub.id).delete()

            def rebuild_nodes(coll, parent_pub_node_id=None):
                current_app.logger.debug(f"🎯 PUBLISH: Rebuilding nodes for collection '{coll.name}'")
                nodes_created = []
                hierarchical_topics = coll.to_tree()
                current_app.logger.debug(f"🎯 PUBLISH: Collection tree has {len(hierarchical_topics)} top-level topics")

                def recurse(topics, parent_node_id):
                    for idx, topic_data in enumerate(topics):
                        current_app.logger.debug(f"🎯 PUBLISH: Processing topic {topic_data['id']} at position {idx}")
                        topic_obj = Topic.query.get(topic_data['id'])
                        if not topic_obj:
                            current_app.logger.debug(f"🎯 PUBLISH: WARNING - Topic {topic_data['id']} not found in database")
                            continue
                        title_sub = substitute_variables_in_text(getattr(topic_obj, 'title', '') or '', var_mapping) if topic_obj else ''
                        content_sub = substitute_variables_in_text(getattr(topic_obj, 'content', '') or '', var_mapping) if topic_obj else ''
                        # Create node with or without snapshots (for backwards compatibility)
                        try:
                            node = PublicationNode(
                                publication_id=existing_pub.id,
                                topic_id=topic_data['id'],
                                parent_id=parent_node_id,
                                position=idx,
                                title_snapshot=title_sub,
                                content_snapshot=_snapshot_publication_content(content_sub)
                            )
                        except Exception as e:
                            current_app.logger.debug(f"🎯 PUBLISH: Snapshot columns not available, creating without snapshots: {e}")
                            node = PublicationNode(
                                publication_id=existing_pub.id,
                                topic_id=topic_data['id'],
                                parent_id=parent_node_id,
                                position=idx
                            )
                        db.session.add(node)
                        db.session.flush()
                        nodes_created.append(node)
                        current_app.logger.debug(f"🎯 PUBLISH: Created node {node.id} for topic {topic_data['id']}")
                        if topic_data.get('children'):
                            recurse(topic_data['children'], node.id)

                recurse(hierarchical_topics, parent_pub_node_id)
                current_app.logger.debug(f"🎯 PUBLISH: Processing {len(coll.children)} child collections")
                for child_coll in sorted(coll.children, key=lambda x: x.position):
                    child_nodes = rebuild_nodes(child_coll, parent_pub_node_id)
                    nodes_created.extend(child_nodes)
                return nodes_created

            current_app.logger.debug(f"🎯 PUBLISH: Starting node rebuild for existing publication")
            nodes = rebuild_nodes(collection)
            current_app.logger.debug(f"🎯 PUBLISH: Committing {len(nodes)} nodes to database")
            db.session.commit()
            current_app.logger.debug(f"🎯 PUBLISH: Successfully updated existing publication {existing_pub.id}")
            return jsonify({
                'message': 'Publication updated with current collection content',
                'publication_id': existing_pub.id,
                'nodes_created': len(nodes),
                'redirect_url': f'/publications/{existing_pub.id}',
                'variable_mapping_used': var_mapping,
                'unresolved_variables': []
            }), 200

        # New publication path
        current_app.logger.debug(f"🎯 PUBLISH: Creating new publication")
        var_mapping, unresolved = build_variable_mapping_for_collection(collection.id)
        current_app.logger.debug(f"🎯 PUBLISH: Variable mapping: {var_mapping}, unresolved: {unresolved}")
        # Only consider unresolved variables that are actually used in this collection
        unresolved_in_use = [s for s in unresolved if s in used_slugs]
        current_app.logger.debug(f"🎯 PUBLISH: Unresolved variables in use: {unresolved_in_use}")
        if unresolved_in_use:
            current_app.logger.debug(f"🎯 PUBLISH: Blocking new publication - unresolved variables detected")
            # Get detailed variable information for the frontend
            from ..models import Variable
            variables_info = []
            for var_slug in unresolved_in_use:
                var = Variable.query.filter_by(slug=var_slug).first()
                if var:
                    variables_info.append({
                        'id': var.id,
                        'slug': var.slug,
                        'name': var.name,
                        'description': var.description,
                        'values': [{'id': v.id, 'value': v.value, 'is_default': v.is_default} for v in var.values]
                    })
            
            return jsonify({
                'error': 'Variables must be configured before publishing.',
                'requires_variable_selection': True,
                'unresolved_variables': unresolved_in_use,
                'variables_info': variables_info,
                'publish_setup_endpoint': f'/api/variables/collections/{collection.id}/publish-setup',
                'collection_id': collection.id,
                'message': f'This collection contains {len(unresolved_in_use)} variable(s) that need to be configured before publishing.'
            }), 400
        current_app.logger.debug(f"🎯 PUBLISH: Creating new publication object")
        publication = Publication(
            title=f"{collection.name}",
            description=collection.description or f"Published from Collection '{collection.name}' containing {len(collection.topics)} topics",
            form_number=collection.form_number,
            source_collection_id=collection.id,
            branding_template_name=get_export_branding_template_for_collection(collection.id),
            created_by=int(get_jwt_identity()),
        )
        db.session.add(publication)
        db.session.flush()
        current_app.logger.debug(f"🎯 PUBLISH: Created publication {publication.id} titled '{publication.title}'")

        def build_nodes(coll, parent_pub_node_id=None):
            current_app.logger.debug(f"🎯 PUBLISH: Building nodes for collection '{coll.name}'")
            nodes_created = []
            hierarchical_topics = coll.to_tree()
            current_app.logger.debug(f"🎯 PUBLISH: Collection tree has {len(hierarchical_topics)} top-level topics")

            def recurse(topics, parent_node_id):
                for idx, topic_data in enumerate(topics):
                    current_app.logger.debug(f"🎯 PUBLISH: Processing topic {topic_data['id']} at position {idx}")
                    topic_obj = Topic.query.get(topic_data['id'])
                    if not topic_obj:
                        current_app.logger.debug(f"🎯 PUBLISH: WARNING - Topic {topic_data['id']} not found in database")
                        continue
                    title_sub = substitute_variables_in_text(getattr(topic_obj, 'title', '') or '', var_mapping) if topic_obj else ''
                    content_sub = substitute_variables_in_text(getattr(topic_obj, 'content', '') or '', var_mapping) if topic_obj else ''
                    node = PublicationNode(
                        publication_id=publication.id,
                        topic_id=topic_data['id'],
                        parent_id=parent_node_id,
                        position=idx,
                        title_snapshot=title_sub,
                        content_snapshot=_snapshot_publication_content(content_sub)
                    )
                    db.session.add(node)
                    db.session.flush()
                    nodes_created.append(node)
                    current_app.logger.debug(f"🎯 PUBLISH: Created node {node.id} for topic {topic_data['id']}")
                    if topic_data.get('children'):
                        recurse(topic_data['children'], node.id)

            recurse(hierarchical_topics, parent_pub_node_id)
            current_app.logger.debug(f"🎯 PUBLISH: Processing {len(coll.children)} child collections")
            for child_coll in sorted(coll.children, key=lambda x: x.position):
                child_nodes = build_nodes(child_coll, parent_pub_node_id)
                nodes_created.extend(child_nodes)
            return nodes_created

        current_app.logger.debug(f"🎯 PUBLISH: Starting node build for new publication")
        nodes = build_nodes(collection)
        current_app.logger.debug(f"🎯 PUBLISH: Committing {len(nodes)} nodes to database")
        db.session.commit()
        current_app.logger.debug(f"🎯 PUBLISH: Successfully created new publication {publication.id}")
        return jsonify({
            'message': 'Collection published successfully',
            'publication_id': publication.id,
            'nodes_created': len(nodes),
            'redirect_url': f'/publications/{publication.id}',
            'variable_mapping_used': var_mapping,
            'unresolved_variables': []
        }), 201
    except Exception as e:
        current_app.logger.debug(f"🎯 PUBLISH: ERROR - Exception during publish: {str(e)}")
        current_app.logger.debug(f"🎯 PUBLISH: ERROR - Exception type: {type(e).__name__}")
        import traceback
        current_app.logger.debug(f"🎯 PUBLISH: ERROR - Traceback: {traceback.format_exc()}")
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@collections_bp.route('/<int:collection_id>', methods=['DELETE'])
@jwt_required()
def delete_collection(collection_id):
    """Delete a collection (and its nested children) by ID.

    This performs a hard delete. Because the SQLAlchemy relationship on
    Collection.children uses cascade='all, delete-orphan', child collections
    will be deleted automatically. The association table entries in
    collection_topic_tree use ON DELETE CASCADE (if supported by the DB) so
    topic associations are removed. Topics themselves are NOT deleted; they
    simply become un-associated from this collection hierarchy.

    Returns JSON: { message: str, deleted_id: int }
    """
    _, error = _require_admin()
    if error:
        return error
    try:
        collection = Collection.query.get_or_404(collection_id)

        # If a publication exists for this collection, only allow deletion once the
        # collection is archived. At that point, delete the publication too so no
        # orphaned records are left behind.
        existing_pub = Publication.query.filter_by(source_collection_id=collection.id).first()
        if existing_pub:
            if not collection.archived:
                return jsonify({'error': 'This collection has a publication. Archive the collection before deleting it.'}), 400
            db.session.delete(existing_pub)

        db.session.delete(collection)
        db.session.commit()
        log_audit('delete', 'collection', collection_id)
        return jsonify({'message': 'Collection deleted', 'deleted_id': collection_id}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@collections_bp.route('/<int:collection_id>/archive', methods=['POST'])
@jwt_required()
def archive_collection(collection_id):
    """Soft archive (toggle) a collection.
    Request body (optional): {"archived": true|false}
    Returns updated collection object.
    """
    _, error = _require_admin()
    if error:
        return error
    try:
        collection = Collection.query.get_or_404(collection_id)
        data = request.get_json(silent=True) or {}
        target_state = data.get('archived')
        if target_state is None:
            # toggle
            collection.archived = not collection.archived
        else:
            collection.archived = bool(target_state)
        db.session.commit()
        return jsonify({'message': 'Collection archive state updated', 'collection': collection.to_dict()}), 200
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@collections_bp.route('/<int:collection_id>/variables/check', methods=['GET'])
@jwt_required()
def check_collection_variables(collection_id):
    """
    Check what variables need to be configured before publishing this collection.
    Returns variable information to help users configure them.
    """
    try:
        collection = Collection.query.get_or_404(collection_id)
        var_mapping, unresolved = build_variable_mapping_for_collection(collection.id)
        
        if not unresolved:
            return jsonify({
                'ready_to_publish': True,
                'message': 'All variables are configured. Ready to publish!',
                'variables_configured': len(var_mapping)
            }), 200
        
        # Get detailed variable information for unresolved variables
        from ..models import Variable
        variables_info = []
        for var_slug in unresolved:
            var = Variable.query.filter_by(slug=var_slug).first()
            if var:
                variables_info.append({
                    'id': var.id,
                    'slug': var.slug,
                    'name': var.name,
                    'description': var.description,
                    'values': [{'id': v.id, 'value': v.value, 'is_default': v.is_default} for v in var.values]
                })
        
        return jsonify({
            'ready_to_publish': False,
            'unresolved_variables': unresolved,
            'variables_info': variables_info,
            'collection_id': collection.id,
            'message': f'Please configure {len(unresolved)} variable(s) before publishing.',
            'variables_endpoint': f'/api/variables/collections/{collection.id}/selections',
            'publish_setup_endpoint': f'/api/variables/collections/{collection.id}/publish-setup',
            'configure_endpoint': f'/api/variables/collections/{collection.id}/configure-for-publish'
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@collections_bp.route('/<int:collection_id>/prepare-publish', methods=['GET'])
@jwt_required()
def prepare_collection_for_publish(collection_id):
    """
    Comprehensive endpoint to prepare a collection for publishing.
    Returns variable configuration status and collection preview.
    """
    try:
        collection = Collection.query.get_or_404(collection_id)
        
        # Get variable mapping status
        var_mapping, unresolved = build_variable_mapping_for_collection(collection.id)
        
        # Get topics with their hierarchical structure
        topics_tree = collection.to_tree()
        
        # If there are unresolved variables, get their details
        variables_info = []
        if unresolved:
            from ..models import Variable
            for var_slug in unresolved:
                var = Variable.query.filter_by(slug=var_slug).first()
                if var:
                    variables_info.append({
                        'id': var.id,
                        'slug': var.slug,
                        'name': var.name,
                        'description': var.description,
                        'values': [{'id': v.id, 'value': v.value, 'is_default': v.is_default} for v in var.values]
                    })
        
        return jsonify({
            'collection': {
                'id': collection.id,
                'name': collection.name,
                'description': collection.description,
                'topics_count': len(collection.topics)
            },
            'publishing_status': {
                'ready_to_publish': len(unresolved) == 0,
                'variables_configured': len(var_mapping),
                'variables_needed': len(unresolved),
                'unresolved_variables': unresolved
            },
            'variables_info': variables_info,
            'topics_preview': topics_tree,
            'actions': {
                'configure_variables': f'/api/variables/collections/{collection.id}/configure-for-publish',
                'publish': f'/api/collections/{collection.id}/publish',
                'preview_with_variables': f'/api/variables/collections/{collection.id}/preview'
            }
        }), 200
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500
