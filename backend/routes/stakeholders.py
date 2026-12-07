"""
Stakeholder management routes for StructuredDocs
Handles CRUD operations for stakeholders
"""

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required
from sqlalchemy.orm import joinedload
from sqlalchemy import desc, func as sa_func
import json
from ..models import db, Stakeholder, Project, ProjectStakeholder, Review, ReviewToken, ReviewBatch, ReviewBatchToken

stakeholders_bp = Blueprint('stakeholders', __name__, url_prefix='/api/stakeholders')

def _admin_access_error():
    from .users import _require_admin
    _, error = _require_admin()
    return error

def parse_expertise_areas(expertise_data):
    """Helper function to parse expertise areas from various input formats"""
    if isinstance(expertise_data, str):
        # If it's a string, assume it's newline-separated areas
        return [area.strip() for area in expertise_data.split('\n') if area.strip()]
    elif isinstance(expertise_data, list):
        return expertise_data
    else:
        return []


def _deactivate_review_access(stakeholder_id):
    active_review_tokens = (
        ReviewToken.query.join(Review, ReviewToken.review_id == Review.id)
        .filter(
            Review.reviewer_id == stakeholder_id,
            ReviewToken.is_active.is_(True),
        )
        .all()
    )
    active_batch_tokens = (
        ReviewBatchToken.query.join(ReviewBatch, ReviewBatchToken.batch_id == ReviewBatch.id)
        .filter(
            ReviewBatch.reviewer_id == stakeholder_id,
            ReviewBatchToken.is_active.is_(True),
        )
        .all()
    )
    for token in active_review_tokens + active_batch_tokens:
        token.is_active = False


@stakeholders_bp.route('/', methods=['GET'])
@jwt_required()
def list_stakeholders():
    """Get all stakeholders"""
    error = _admin_access_error()
    if error:
        return error
    try:
        stakeholders = Stakeholder.query.order_by(Stakeholder.name).all()

        # Build a map of stakeholder_id -> most recent last_accessed_at across all token types.
        # Wrapped in a nested try so a missing column (pre-migration) degrades gracefully.
        last_active_map: dict = {}
        try:
            review_token_rows = (
                db.session.query(Review.reviewer_id, sa_func.max(ReviewToken.last_accessed_at))
                .join(ReviewToken, ReviewToken.review_id == Review.id)
                .filter(ReviewToken.last_accessed_at.isnot(None))
                .group_by(Review.reviewer_id)
                .all()
            )
            batch_token_rows = (
                db.session.query(ReviewBatch.reviewer_id, sa_func.max(ReviewBatchToken.last_accessed_at))
                .join(ReviewBatchToken, ReviewBatchToken.batch_id == ReviewBatch.id)
                .filter(ReviewBatchToken.last_accessed_at.isnot(None))
                .group_by(ReviewBatch.reviewer_id)
                .all()
            )
            for sid, ts in review_token_rows + batch_token_rows:
                if sid not in last_active_map or (ts and ts > last_active_map[sid]):
                    last_active_map[sid] = ts
        except Exception:
            # Column may not exist yet on older deployments; fall back to no activity data.
            db.session.rollback()

        def serialize(s):
            d = s.to_dict()
            ts = last_active_map.get(s.id)
            d['last_active'] = ts.isoformat() if ts else None
            return d

        return jsonify([serialize(s) for s in stakeholders])
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stakeholders_bp.route('/', methods=['POST'])
@jwt_required()
def create_stakeholder():
    """Create a new stakeholder"""
    error = _admin_access_error()
    if error:
        return error
    try:
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['name', 'email']
        for field in required_fields:
            if not data.get(field):
                return jsonify({"error": f"Missing required field: {field}"}), 400
        
        # Check if stakeholder already exists
        existing = Stakeholder.query.filter_by(email=data['email']).first()
        if existing:
            return jsonify({"error": "Stakeholder with this email already exists"}), 409

        # Create new stakeholder
        stakeholder = Stakeholder(
            name=data['name'],
            email=data['email'],
            title=data.get('title'),
            organization=data.get('organization'),
            division=data.get('division'),
            department=data.get('department'),
            phone=data.get('phone'),
            expertise_areas=json.dumps(data.get('expertise_areas', [])),
            bio=data.get('bio'),
            active=data.get('active', True)
        )
        db.session.add(stakeholder)
        db.session.commit()
        return jsonify(stakeholder.to_dict()), 201
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stakeholders_bp.route('/<int:stakeholder_id>', methods=['GET'])
@jwt_required()
def get_stakeholder(stakeholder_id):
    """Get a specific stakeholder"""
    error = _admin_access_error()
    if error:
        return error
    try:
        # stakeholder = Stakeholder.query.get_or_404(stakeholder_id)
        # return jsonify(stakeholder.to_dict())
        
        # Placeholder response
        return jsonify({
            "id": stakeholder_id,
            "name": "Dr. Sarah Johnson",
            "email": "sarah.johnson@example.com",
            "title": "Senior Project Manager",
            "organization": "Data Services Organization",
            "department": "Data Collection Operations",
            "phone": "(301) 555-0101",
            "expertise_areas": ["Project Management", "Data Collection", "Survey Design"],
            "bio": "15+ years experience managing large-scale data and survey operations.",
            "active": True,
            "created_at": "2025-01-15T10:00:00",
            "updated_at": "2025-07-25T14:30:00"
        })
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@stakeholders_bp.route('/<int:stakeholder_id>', methods=['PUT', 'PATCH'])
@stakeholders_bp.route('/<int:stakeholder_id>/update', methods=['POST'])
@jwt_required()
def update_stakeholder(stakeholder_id):
    """Update a stakeholder"""
    error = _admin_access_error()
    if error:
        return error
    try:
        stakeholder = Stakeholder.query.get_or_404(stakeholder_id)
        data = request.get_json()
        
        # Validate required fields if they're provided
        if 'email' in data:
            existing = Stakeholder.query.filter(
                Stakeholder.email == data['email'],
                Stakeholder.id != stakeholder_id
            ).first()
            if existing:
                return jsonify({"error": "Another stakeholder with this email already exists"}), 409
        
        # Update fields
        stakeholder.name = data.get('name', stakeholder.name)
        stakeholder.email = data.get('email', stakeholder.email)
        stakeholder.title = data.get('title', stakeholder.title)
        stakeholder.organization = data.get('organization', stakeholder.organization)
        stakeholder.division = data.get('division', stakeholder.division)
        stakeholder.department = data.get('department', stakeholder.department)
        stakeholder.phone = data.get('phone', stakeholder.phone)
        stakeholder.bio = data.get('bio', stakeholder.bio)
        previous_active = stakeholder.active
        stakeholder.active = data.get('active', stakeholder.active)
        if previous_active and not stakeholder.active:
            _deactivate_review_access(stakeholder.id)
        
        if 'expertise_areas' in data:
            parsed_expertise = parse_expertise_areas(data['expertise_areas'])
            if parsed_expertise is not None:
                stakeholder.expertise_areas = json.dumps(parsed_expertise)
        
        db.session.commit()
        return jsonify(stakeholder.to_dict())
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

@stakeholders_bp.route('/<int:stakeholder_id>', methods=['DELETE'])
@jwt_required()
def delete_stakeholder(stakeholder_id):
    """Deactivate a stakeholder (soft delete)"""
    error = _admin_access_error()
    if error:
        return error
    try:
        stakeholder = Stakeholder.query.get_or_404(stakeholder_id)
        stakeholder.active = False
        _deactivate_review_access(stakeholder.id)
        db.session.commit()
        return jsonify({"message": "Stakeholder deactivated successfully"})
        
    except Exception as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 500

@stakeholders_bp.route('/search', methods=['GET'])
@jwt_required()
def search_stakeholders():
    """Search stakeholders by various criteria"""
    error = _admin_access_error()
    if error:
        return error
    try:
        search_term = request.args.get('q', '').strip()
        expertise = request.args.get('expertise', '').strip()
        organization = request.args.get('organization', '').strip()
        
        # query = Stakeholder.query.filter(Stakeholder.active == True)
        
        # if search_term:
        #     query = query.filter(
        #         db.or_(
        #             Stakeholder.name.ilike(f'%{search_term}%'),
        #             Stakeholder.email.ilike(f'%{search_term}%'),
        #             Stakeholder.title.ilike(f'%{search_term}%')
        #         )
        #     )
        
        # if expertise:
        #     query = query.filter(Stakeholder.expertise_areas.ilike(f'%{expertise}%'))
        
        # if organization:
        #     query = query.filter(Stakeholder.organization.ilike(f'%{organization}%'))
        
        # stakeholders = query.order_by(Stakeholder.name).limit(20).all()
        # return jsonify([s.to_dict() for s in stakeholders])
        
        # Placeholder response
        return jsonify([
            {
                "id": 1,
                "name": "Dr. Sarah Johnson",
                "email": "sarah.johnson@census.gov",
                "title": "Senior Project Manager",
                "organization": "Data Services Organization"
            },
            {
                "id": 2,
                "name": "Prof. Michael Chen",
                "email": "michael.chen@statistics.gov",
                "title": "Chief Statistician",
                "organization": "Bureau of Labor Statistics"
            }
        ])
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500
