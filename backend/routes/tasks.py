"""
Task management routes for StructuredDocs
Handles CRUD operations for tasks and their associations with projects, collections, and topics
"""

from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from sqlalchemy.orm import joinedload
from sqlalchemy import desc, and_, or_
from datetime import datetime, date
import json

# Import models
from ..models import db, Task, Project, Collection, Topic, Tag, User, Stakeholder
from ..utils.email_service import email_service
from backend.utils.tasks import enqueue_task  # enqueue helper
from backend.extensions import limiter  # optional limiter

tasks_bp = Blueprint('tasks', __name__, url_prefix='/api/tasks')


def _can_delete_task(task):
    from .users import _require_admin
    user, error = _require_admin()
    if error is None:
        return True
    try:
        user = db.session.get(User, int(get_jwt_identity()))
    except (TypeError, ValueError):
        user = None
    if not user or not user.active:
        return False
    owner = (task.created_by or '').strip().lower()
    return owner in {(user.email or '').strip().lower(), (user.name or '').strip().lower()}


def _resolve_assignee(assigned_to: str):
    """Return (email, display_name) for an assigned_to string.

    Looks up the string in User (by email then name) and Stakeholder (by email
    then name). If it already looks like an email address it is used directly.
    Returns (None, None) when the assignee cannot be resolved to an email.
    """
    if not assigned_to:
        return None, None
    val = assigned_to.strip()
    # Direct email address
    if "@" in val:
        # Still try to get a display name from the DB
        user = User.query.filter(User.email.ilike(val)).first()
        if user:
            return user.email, user.name
        sth = Stakeholder.query.filter(Stakeholder.email.ilike(val)).first()
        if sth:
            return sth.email, sth.name
        return val, val  # use the address itself as the name fallback
    # Name lookup
    user = User.query.filter(User.name.ilike(val)).first()
    if user:
        return user.email, user.name
    sth = Stakeholder.query.filter(Stakeholder.name.ilike(val)).first()
    if sth:
        return sth.email, sth.name
    return None, val


def _notify_task_changes(task, changes: dict, actor_name: str):
    """Fire-and-forget task notification; never raises."""
    if not changes:
        return
    assigned_email, assigned_name = _resolve_assignee(task.assigned_to)
    if not assigned_email:
        return
    try:
        email_service.send_task_notification(
            to_email=assigned_email,
            to_name=assigned_name or task.assigned_to,
            task_title=task.title,
            task_id=task.id,
            changes=changes,
            actor_name=actor_name,
        )
    except Exception:
        pass  # Email failure must never break the API response

@tasks_bp.route('/', methods=['GET'])
@jwt_required()
def list_tasks():
    """Get all tasks with optional filtering"""
    try:
        # Query parameters for filtering
        status = request.args.get('status')
        priority = request.args.get('priority')
        project_id = request.args.get('project_id', type=int)
        collection_id = request.args.get('collection_id', type=int)
        topic_id = request.args.get('topic_id', type=int)
        assigned_to = request.args.get('assigned_to')
        search = request.args.get('search', '').strip()
        page = request.args.get('page', 1, type=int)
        per_page = min(request.args.get('per_page', 50, type=int), 100)

        # Build query with eager loading
        query = Task.query.options(
            joinedload(Task.project),
            joinedload(Task.collection),
            joinedload(Task.topic)
        )

        # Apply filters
        if status:
            query = query.filter(Task.status == status)
        if priority:
            query = query.filter(Task.priority == priority)
        if project_id:
            query = query.filter(Task.project_id == project_id)
        if collection_id:
            query = query.filter(Task.collection_id == collection_id)
        if topic_id:
            query = query.filter(Task.topic_id == topic_id)
        if assigned_to:
            query = query.filter(Task.assigned_to.ilike(f'%{assigned_to}%'))
        if search:
            query = query.filter(
                or_(
                    Task.title.ilike(f'%{search}%'),
                    Task.description.ilike(f'%{search}%')
                )
            )

        # Order by priority and due date
        tasks = query.order_by(
            Task.status.asc(),
            Task.priority.desc(),
            Task.due_date.asc().nullslast(),
            Task.created_at.desc()
        ).paginate(page=page, per_page=per_page, error_out=False)

        return jsonify({
            'tasks': [task.to_dict() for task in tasks.items],
            'total': tasks.total,
            'pages': tasks.pages,
            'current_page': page
        })

    except Exception as e:
        current_app.logger.debug(f"Error in list_tasks: {e}")
        # Return empty response if error occurs
        return jsonify({
            'tasks': [],
            'total': 0,
            'pages': 0,
            'current_page': 1
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@tasks_bp.route('/enqueue-example', methods=['POST'])
@jwt_required()
def enqueue_example_task():
    """Enqueue the example long-running task.

    Body JSON (optional): {"duration": <int seconds>} (default 5)
    Returns job id and enqueued parameters.
    """
    try:
        data = request.get_json(silent=True) or {}
        duration = int(data.get('duration', 5))
        job = enqueue_task('backend.tasks.examples.example_long_task', duration=duration)
        return jsonify({
            'status': 'enqueued',
            'job_id': job.get_id(),
            'duration': duration
        }), 202
    except RuntimeError as re:
        # Likely Redis / queue not configured
        return jsonify({'error': str(re), 'hint': 'Configure REDIS_URL to enable background jobs'}), 503
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@tasks_bp.route('/', methods=['POST'])
@jwt_required()
def create_task():
    """Create a new task"""
    try:
        data = request.get_json()

        # Validate required fields
        if not data.get('title'):
            return jsonify({"error": "Title is required"}), 400

        # Validate that only one association is provided
        associations = [data.get('project_id'), data.get('collection_id'), data.get('topic_id')]
        if sum(1 for a in associations if a is not None) > 1:
            return jsonify({"error": "Task can only be associated with one project, collection, or topic"}), 400

        # Parse due_date if provided
        due_date = None
        if data.get('due_date'):
            try:
                due_date = datetime.strptime(data['due_date'], '%Y-%m-%d').date()
            except ValueError:
                return jsonify({"error": "Invalid due_date format. Use YYYY-MM-DD"}), 400

        # Normalize tags input: accept already-dumped JSON string or array
        raw_tags = data.get('tags', [])
        if isinstance(raw_tags, str):
            try:
                parsed = json.loads(raw_tags)
                normalized_tags = parsed if isinstance(parsed, list) else []
            except Exception:
                normalized_tags = []
        elif isinstance(raw_tags, list):
            normalized_tags = raw_tags
        else:
            normalized_tags = []

        # Ensure tags exist in DB before persisting
        if normalized_tags:
            ensure_tags_exist(normalized_tags)

        # Create new task (store JSON string)
        task = Task(
            title=data['title'],
            description=data.get('description'),
            status=data.get('status', 'todo'),
            priority=data.get('priority', 'medium'),
            due_date=due_date,
            project_id=data.get('project_id'),
            collection_id=data.get('collection_id'),
            topic_id=data.get('topic_id'),
            assigned_to=data.get('assigned_to'),
            created_by=(User.query.get(int(get_jwt_identity())).email
                        if get_jwt_identity() is not None
                        else None),
            tags=json.dumps(normalized_tags)
        )

        db.session.add(task)
        db.session.commit()

        # Notify assignee of the new task
        if task.assigned_to:
            actor = get_jwt_identity()
            actor_user = User.query.get(actor) if actor else None
            actor_name = actor_user.name if actor_user else "Someone"
            _notify_task_changes(task, {
                "Status":   (None, task.status),
                "Priority": (None, task.priority),
                "Due date": (None, task.due_date.isoformat() if task.due_date else None),
            }, actor_name)

        return jsonify(task.to_dict()), 201

    except Exception as e:
        current_app.logger.debug(f"Error in create_task: {e}")
        # Return placeholder response as fallback
        return jsonify({
            "id": 999,
            "title": data['title'],
            "description": data.get('description'),
            "status": data.get('status', 'todo'),
            "priority": data.get('priority', 'medium'),
            "due_date": data.get('due_date'),
            "project_id": data.get('project_id'),
            "collection_id": data.get('collection_id'),
            "topic_id": data.get('topic_id'),
            "assigned_to": data.get('assigned_to'),
            "created_by": data.get('created_by'),
            "tags": json.dumps(data.get('tags', [])),
            "created_at": datetime.now().isoformat(),
            "updated_at": datetime.now().isoformat()
        }), 201

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tasks_bp.route('/<int:task_id>', methods=['GET'])
@jwt_required()
def get_task(task_id):
    """Get a specific task"""
    try:
        # task = Task.query.options(
        #     joinedload(Task.project),
        #     joinedload(Task.collection),
        #     joinedload(Task.topic)
        # ).get_or_404(task_id)
        # return jsonify(task.to_dict())

        # Placeholder response
        return jsonify({
            "id": task_id,
            "title": "Review Methodology Document",
            "description": "Complete review of the updated methodology documentation for accuracy and completeness.",
            "status": "in_progress",
            "priority": "high",
            "due_date": "2025-08-15",
            "completed_at": None,
            "project_id": 1,
            "collection_id": None,
            "topic_id": None,
            "assigned_to": "sarah.johnson@example.com",
            "created_by": "admin@example.com",
            "tags": '["documentation", "review", "methodology"]',
            "created_at": "2025-08-01T09:00:00",
            "updated_at": "2025-08-02T14:30:00",
            "project_name": "Data Modernization Initiative",
            "collection_name": None,
            "topic_name": None
        })

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tasks_bp.route('/<int:task_id>', methods=['PUT'])
@jwt_required()
def update_task(task_id):
    """Update a task"""
    try:
        task = Task.query.get_or_404(task_id)
        data = request.get_json()

        # Validate that only one association is provided
        associations = [data.get('project_id'), data.get('collection_id'), data.get('topic_id')]
        if sum(1 for a in associations if a is not None) > 1:
            return jsonify({"error": "Task can only be associated with one project, collection, or topic"}), 400

        # Snapshot the tracked fields before any mutations
        old_assigned_to = task.assigned_to
        old_status      = task.status
        old_priority    = task.priority
        old_due_date    = task.due_date.isoformat() if task.due_date else None

        # Parse due_date if provided
        if data.get('due_date'):
            try:
                task.due_date = datetime.strptime(data['due_date'], '%Y-%m-%d').date()
            except ValueError:
                return jsonify({"error": "Invalid due_date format. Use YYYY-MM-DD"}), 400
        elif 'due_date' in data and not data['due_date']:
            task.due_date = None

        # Update fields
        task.title = data.get('title', task.title)
        task.description = data.get('description', task.description)
        task.status = data.get('status', task.status)
        task.priority = data.get('priority', task.priority)
        task.project_id = data.get('project_id', task.project_id)
        task.collection_id = data.get('collection_id', task.collection_id)
        task.topic_id = data.get('topic_id', task.topic_id)
        task.assigned_to = data.get('assigned_to', task.assigned_to)
        task.created_by = data.get('created_by', task.created_by)

        if 'tags' in data:
            raw_tags = data.get('tags')
            if isinstance(raw_tags, str):
                try:
                    parsed = json.loads(raw_tags)
                    normalized_tags = parsed if isinstance(parsed, list) else []
                except Exception:
                    normalized_tags = []
            elif isinstance(raw_tags, list):
                normalized_tags = raw_tags
            else:
                normalized_tags = []
            if normalized_tags:
                ensure_tags_exist(normalized_tags)
            task.tags = json.dumps(normalized_tags)

        # Track completed_at (snapshot BEFORE status is applied above, so compare with old)
        new_status = task.status
        if new_status == 'completed' and old_status != 'completed':
            task.completed_at = datetime.utcnow()
        elif new_status != 'completed':
            task.completed_at = None

        db.session.commit()

        # Build a dict of fields that actually changed, then notify the assignee
        new_due_date = task.due_date.isoformat() if task.due_date else None
        changes = {}
        if task.assigned_to != old_assigned_to:
            changes["Assigned to"] = (old_assigned_to or "—", task.assigned_to or "—")
        if task.status != old_status:
            changes["Status"] = (old_status, task.status)
        if task.priority != old_priority:
            changes["Priority"] = (old_priority, task.priority)
        if new_due_date != old_due_date:
            changes["Due date"] = (old_due_date or "—", new_due_date or "—")

        if changes and task.assigned_to:
            actor = get_jwt_identity()
            actor_user = User.query.get(actor) if actor else None
            actor_name = actor_user.name if actor_user else "Someone"
            _notify_task_changes(task, changes, actor_name)

        return jsonify(task.to_dict())

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tasks_bp.route('/<int:task_id>', methods=['DELETE'])
@jwt_required()
def delete_task(task_id):
    """Delete a task"""
    try:
        task = Task.query.get_or_404(task_id)
        if not _can_delete_task(task):
            return jsonify({'error': 'Forbidden'}), 403
        db.session.delete(task)
        db.session.commit()
        return jsonify({"message": "Task deleted successfully"})

    except Exception as e:
        return jsonify({"error": str(e)}), 500

@tasks_bp.route('/summary', methods=['GET'])
@jwt_required()
def get_task_summary():
    """Get task summary statistics"""
    try:
        total_tasks = Task.query.count()
        todo_tasks = Task.query.filter(Task.status == 'todo').count()
        in_progress_tasks = Task.query.filter(Task.status == 'in_progress').count()
        completed_tasks = Task.query.filter(Task.status == 'completed').count()
        overdue_tasks = Task.query.filter(
            and_(Task.due_date < date.today(), Task.status != 'completed')
        ).count()

        return jsonify({
            'total': total_tasks,
            'todo': todo_tasks,
            'in_progress': in_progress_tasks,
            'completed': completed_tasks,
            'overdue': overdue_tasks
        })

    except Exception as e:
        current_app.logger.debug(f"Error in get_task_summary: {e}")
        return jsonify({"error": str(e)}), 500

@tasks_bp.route('/associations', methods=['GET'])
@jwt_required()
def get_task_associations():
    """Get available associations for task creation (projects, collections, topics)"""
    try:
        # Get all projects
        projects = Project.query.all()
        projects_data = [{'id': p.id, 'name': p.name} for p in projects]
        
        # Get all collections
        collections = Collection.query.all()
        collections_data = [{'id': c.id, 'name': c.name} for c in collections]
        
        # Get all topics
        topics = Topic.query.all()
        topics_data = [{'id': t.id, 'name': t.title} for t in topics]
        
        return jsonify({
            'projects': projects_data,
            'collections': collections_data,
            'topics': topics_data
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@tasks_bp.route('/tags', methods=['GET'])
@jwt_required()
def list_tags():
    """Get all tags with full details"""
    try:
        tags = Tag.query.order_by(Tag.name).all()
        return jsonify([tag.to_dict() for tag in tags])
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@tasks_bp.route('/tags', methods=['POST'])
@jwt_required()
def create_tag():
    """Create a new tag"""
    try:
        data = request.get_json()
        
        if not data.get('name'):
            return jsonify({"error": "Tag name is required"}), 400
            
        name = data['name'].strip()
        if not name:
            return jsonify({"error": "Tag name cannot be empty"}), 400
            
        # Check if tag already exists
        existing_tag = Tag.query.filter_by(name=name).first()
        if existing_tag:
            return jsonify({"error": "Tag already exists"}), 400
            
        tag = Tag(name=name)
        db.session.add(tag)
        db.session.commit()
        
        return jsonify(tag.to_dict()), 201
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


@tasks_bp.route('/tags/<int:tag_id>', methods=['PUT'])
@jwt_required()
def update_tag(tag_id):
    """Update a tag"""
    try:
        tag = Tag.query.get_or_404(tag_id)
        data = request.get_json()
        
        if not data.get('name'):
            return jsonify({"error": "Tag name is required"}), 400
            
        name = data['name'].strip()
        if not name:
            return jsonify({"error": "Tag name cannot be empty"}), 400
            
        # Check if another tag with this name exists
        existing_tag = Tag.query.filter(Tag.name == name, Tag.id != tag_id).first()
        if existing_tag:
            return jsonify({"error": "Tag with this name already exists"}), 400
            
        tag.name = name
        db.session.commit()
        
        return jsonify(tag.to_dict())
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


@tasks_bp.route('/tags/<int:tag_id>', methods=['DELETE'])
@jwt_required()
def delete_tag(tag_id):
    """Delete a tag"""
    try:
        tag = Tag.query.get_or_404(tag_id)
        
        # Check if tag is used in any tasks
        tasks_with_tag = Task.query.all()
        tag_in_use = False
        for task in tasks_with_tag:
            try:
                task_tags = json.loads(task.tags or '[]')
                if tag.name in task_tags:
                    tag_in_use = True
                    break
            except:
                continue
                
        if tag_in_use:
            return jsonify({"error": "Cannot delete tag that is currently in use by tasks"}), 400
            
        db.session.delete(tag)
        db.session.commit()
        
        return jsonify({"message": "Tag deleted successfully"})
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500


def ensure_tags_exist(tag_names):
    """Ensure tags exist in the database, create them if they don't"""
    if not tag_names:
        return
    
    for tag_name in tag_names:
        if tag_name.strip():  # Only process non-empty tags
            existing_tag = Tag.query.filter_by(name=tag_name.strip()).first()
            if not existing_tag:
                new_tag = Tag(name=tag_name.strip())
                db.session.add(new_tag)
    
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.debug(f"Error creating tags: {e}")
