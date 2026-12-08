from flask import Blueprint, request, jsonify, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from datetime import datetime, timedelta
from ..models import db, Topic, Collection, ImportDocument, Review, Stakeholder, ProjectStakeholder, ReviewToken, User
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    # For type checking only to help Pylance understand names
    from ..models import ReviewSequence  # noqa: F401
from sqlalchemy import or_, and_
from ..services.review_sequences import apply_topic_status_for_review, advance_sequence_for_review
from ..utils.email_service import email_service
from ..utils.review_identity import current_review_stakeholder
import secrets
import logging

# Set up logging
logger = logging.getLogger(__name__)

reviews_bp = Blueprint('reviews', __name__, url_prefix='/api/reviews')

def _current_user():
    identity = get_jwt_identity()
    try:
        return db.session.get(User, int(identity))
    except (TypeError, ValueError):
        return None

def _is_admin(user):
    return bool(
        user
        and getattr(user, 'active', False)
        and getattr(user, 'role', None) == 'admin'
    )

def _can_access_review(review, user, stakeholder):
    if _is_admin(user):
        return True
    if stakeholder is None:
        return False
    return stakeholder.id in (review.reviewer_id, review.requested_by)

def _can_manage_review(review, user, stakeholder):
    if _is_admin(user):
        return True
    return bool(stakeholder and stakeholder.id == review.reviewer_id)

def _can_manage_request(review, user, stakeholder):
    return _is_admin(user) or bool(stakeholder and stakeholder.id == review.requested_by)

def _visible_review(review, user, stakeholder):
    data = review.to_dict()
    if not _is_admin(user) and (not stakeholder or review.reviewer_id != stakeholder.id):
        data.pop('review_notes', None)
    return data

# Base GET endpoint for /api/reviews
@reviews_bp.route('/', methods=['GET'])
@jwt_required()
def reviews_root():
    """Return only reviews involving the authenticated stakeholder."""
    try:
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        user = _current_user()
        if _is_admin(user):
            reviews = Review.query.order_by(Review.requested_at.desc()).all()
        elif stakeholder:
            reviews = Review.query.filter(
                or_(Review.reviewer_id == stakeholder.id, Review.requested_by == stakeholder.id)
            ).order_by(Review.requested_at.desc()).all()
        else:
            reviews = []

        result = []
        for review in reviews:
            data = review.to_dict()
            if not _is_admin(user) and review.reviewer_id != stakeholder.id:
                data.pop('review_notes', None)
            result.append(data)
        return jsonify(result)
    except Exception:
        current_app.logger.exception('Failed to load reviews')
        return jsonify({'error': 'Failed to load reviews'}), 500


@reviews_bp.route('/tasks', methods=['GET'])
@jwt_required()
def review_tasks():
    """Return review work involving the authenticated user."""
    try:
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        result = {'assigned': [], 'sent': [], 'completed': [], 'stakeholder_linked': bool(stakeholder)}
        if stakeholder:
            reviews = Review.query.filter(
                or_(Review.reviewer_id == stakeholder.id, Review.requested_by == stakeholder.id)
            ).order_by(Review.requested_at.desc()).all()
            for review in reviews:
                data = review.to_dict()
                if review.reviewer_id != stakeholder.id:
                    data.pop('review_notes', None)
                if review.status == 'completed':
                    result['completed'].append(data)
                elif review.reviewer_id == stakeholder.id and review.status in ('pending', 'in_progress'):
                    result['assigned'].append(data)
                    if review.requested_by == stakeholder.id:
                        result['sent'].append(data)
                elif review.requested_by == stakeholder.id and review.status in ('pending', 'in_progress', 'declined'):
                    result['sent'].append(data)
        return jsonify(result)
    except Exception:
        current_app.logger.exception('Failed to load review tasks')
        return jsonify({'error': 'Failed to load review tasks'}), 500


@reviews_bp.route('/<int:review_id>', methods=['GET'])
@jwt_required()
def get_review_details(review_id):
    """Get details for a specific review"""
    try:
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        user = _current_user()
        if not _can_access_review(review, user, stakeholder):
            return jsonify({'error': 'Forbidden'}), 403
        data = review.to_dict()
        if not _is_admin(user) and review.reviewer_id != stakeholder.id:
            data.pop('review_notes', None)
        data['feedback_items'] = [item.to_dict() for item in review.feedback_items]
        return jsonify(data)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/reviewers', methods=['GET'])
@jwt_required()
def get_available_reviewers():
    """Get list of available reviewers from stakeholders"""
    try:
        # Include stakeholders with global review permissions OR project-level review permissions.
        reviewers = (
            db.session.query(Stakeholder)
            .outerjoin(ProjectStakeholder, ProjectStakeholder.stakeholder_id == Stakeholder.id)
            .filter(
                or_(
                    Stakeholder.can_review == True,
                    ProjectStakeholder.can_review == True
                )
            )
            .distinct()
            .all()
        )
        
        return jsonify([{
            'id': reviewer.id,
            'name': reviewer.name,
            'email': reviewer.email,
            'role': reviewer.role,
            'division': reviewer.division
        } for reviewer in reviewers])
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/request', methods=['POST'])
@jwt_required()
def request_review():
    """Request a review for a topic"""
    try:
        data = request.get_json()
        
        # Validate required fields
        required_fields = ['topic_id', 'reviewer_id']
        for field in required_fields:
            if field not in data:
                return jsonify({'error': f'Missing required field: {field}'}), 400
        
        # Check if topic exists
        topic = Topic.query.get_or_404(data['topic_id'])
        
        # Check if reviewer exists and can review
        reviewer = Stakeholder.query.get_or_404(data['reviewer_id'])
        if not reviewer.active or not reviewer.can_review:
            return jsonify({'error': 'Selected stakeholder cannot perform reviews'}), 400
            
        requester, error = current_review_stakeholder(create=True)
        if error:
            return error
        if requester is None:
            raise RuntimeError('Requester stakeholder was not resolved')
        if reviewer.id == requester.id:
            return jsonify({'error': 'The requester cannot review their own topic'}), 403
        
        # Calculate due date (default to 7 days from now if not specified)
        due_date = None
        if data.get('due_date'):
            due_date = datetime.fromisoformat(data['due_date'].replace('Z', '+00:00'))
        else:
            due_date = datetime.utcnow() + timedelta(days=7)
        
        # Create review request
        review = Review(
            topic_id=data['topic_id'],
            requested_by=requester.id,
            reviewer_id=data['reviewer_id'],
            priority=data.get('priority', 'medium'),
            due_date=due_date,
            author_message=data.get('message', '')
        )
        
        # Update topic status to pending_review
        topic.status = 'pending_review'
        topic.updated_at = datetime.utcnow()
        
        db.session.add(review)
        db.session.commit()
        
        # Create secure token for external reviewer access
        token = ReviewToken(
            token=secrets.token_urlsafe(32),
            review_id=review.id,
            reviewer_email=reviewer.email,
            expires_at=due_date + timedelta(days=7)  # Token expires 7 days after due date
        )
        
        db.session.add(token)
        db.session.commit()
        
        # Send email notification to reviewer
        logger.info(f"Starting email notification process for review {review.id}")
        logger.info(f"Reviewer: {reviewer.name} ({reviewer.email})")
        logger.info(f"Topic: {topic.title}")
        
        try:
            logger.info(f"Attempting to send email to {reviewer.email} for topic '{topic.title}'")
            email_sent = email_service.send_review_notification(
                reviewer_email=reviewer.email,
                reviewer_name=reviewer.name,
                topic_title=topic.title,
                topic_id=topic.id,
                author_message=review.author_message,
                due_date=review.due_date,
                priority=review.priority,
                review_token=token.token
            )
            
            if email_sent:
                review.email_delivery_unavailable = False
                db.session.commit()
                current_app.logger.info(f" Email notification sent successfully to {reviewer.email}")
            else:
                review.email_delivery_unavailable = True
                db.session.commit()
                current_app.logger.warning(f" Failed to send email notification to {reviewer.email}")
                
        except Exception as email_error:
            review.email_delivery_unavailable = True
            db.session.commit()
            current_app.logger.error(f" Email notification error: {str(email_error)}")
            import traceback
            current_app.logger.debug(f"🔍 Full traceback: {traceback.format_exc()}")
            # Don't fail the entire request if email fails
        
        return jsonify({
            'message': 'Review requested successfully',
            'review': review.to_dict()
        }), 201
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/<int:review_id>/start', methods=['POST'])
@jwt_required()
def start_review(review_id):
    """Mark a review as started"""
    try:
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        if not _can_manage_review(review, _current_user(), stakeholder):
            return jsonify({'error': 'Forbidden'}), 403
        
        if review.status != 'pending':
            return jsonify({'error': 'Review is not in pending status'}), 400
            
        updated = Review.query.filter_by(id=review.id, status='pending').update(
            {'status': 'in_progress', 'started_at': datetime.utcnow()}, synchronize_session='fetch'
        )
        if not updated:
            db.session.rollback()
            return jsonify({'error': 'Review is not in pending status'}), 409
        
        db.session.commit()
        
        return jsonify({
            'message': 'Review started',
            'review': review.to_dict()
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/<int:review_id>/submit', methods=['POST'])
@jwt_required()
def submit_review(review_id):
    """Submit completed review with feedback"""
    try:
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        if not _can_manage_review(review, _current_user(), stakeholder):
            return jsonify({'error': 'Forbidden'}), 403
        data = request.get_json()
        
        if review.status not in ['pending', 'in_progress']:
            return jsonify({'error': 'Review cannot be modified in current status'}), 400
        
        # Validate required fields
        if 'recommendation' not in data:
            return jsonify({'error': 'Recommendation is required'}), 400
            
        if data['recommendation'] not in ['approve', 'approve_with_changes', 'reject', 'needs_more_info']:
            return jsonify({'error': 'Invalid recommendation'}), 400
        
        updated = Review.query.filter(
            Review.id == review.id,
            Review.status.in_(('pending', 'in_progress')),
        ).update({
            'status': 'completed',
            'completed_at': datetime.utcnow(),
            'feedback': data.get('feedback', ''),
            'recommendation': data['recommendation'],
            'review_notes': data.get('review_notes', ''),
        }, synchronize_session='fetch')
        if not updated:
            db.session.rollback()
            return jsonify({'error': 'Review cannot be modified in current status'}), 409
        
        # Handle sequence advancement if this is part of a sequence
        sequence_advanced = False
        sequence = review.sequence
        if review.sequence_id:
            sequence_advanced, sequence = advance_sequence_for_review(review, data['recommendation'])
        
        apply_topic_status_for_review(review, data['recommendation'], sequence)
        
        db.session.commit()
        
        response_data = {
            'message': 'Review sent successfully',
            'review': review.to_dict()
        }
        
        if sequence_advanced:
            response_data['sequence_advanced'] = True
            response_data['message'] += ' and sequence advanced to next reviewer'
        
        return jsonify(response_data)
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/<int:review_id>/follow-up', methods=['POST'])
@jwt_required()
def follow_up_review(review_id):
    """Send a follow-up reminder for a pending review"""
    try:
        # Get the review
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        if not _can_manage_request(review, _current_user(), stakeholder):
            return jsonify({'error': 'Forbidden'}), 403
        
        # Check if review is still pending
        if review.status != 'pending':
            return jsonify({'error': 'Can only send follow-ups for pending reviews'}), 400
        
        # Get reviewer, topic, and review token
        reviewer = review.reviewer
        topic = review.topic
        
        # Select the newest usable token; regenerate rather than mailing an
        # expired, exhausted, or deactivated invitation.
        candidates = ReviewToken.query.filter_by(review_id=review.id).order_by(
            ReviewToken.id.desc()
        ).all()
        review_token = next(
            (candidate for candidate in candidates if candidate.is_valid()[0]),
            None,
        )
        if not review_token:
            # Create a new token if one doesn't exist
            current_app.logger.warning("No usable token found for review %s; creating one", review_id)
            import secrets
            from datetime import timedelta
            
            for candidate in candidates:
                if candidate.is_active:
                    candidate.is_active = False
                    candidate.used_at = candidate.used_at or datetime.utcnow()

            review_token = ReviewToken(
                token=secrets.token_urlsafe(32),
                review_id=review.id,
                reviewer_email=reviewer.email,
                expires_at=max(
                    review.due_date + timedelta(days=7)
                    if review.due_date else datetime.utcnow() + timedelta(days=14),
                    datetime.utcnow() + timedelta(days=14),
                )
            )
            db.session.add(review_token)
            db.session.commit()
            current_app.logger.info("Created a replacement token for review %s", review_id)
        
        # Send follow-up reminder email
        current_app.logger.debug(f" Sending follow-up reminder for review {review_id}")
        current_app.logger.debug(f"📧 Reviewer: {reviewer.name} ({reviewer.email})")
        current_app.logger.debug(f"📝 Topic: {topic.title}")
        
        try:
            # Use existing reminder email service, but with "Second Request:" prefix
            email_sent = email_service.send_review_reminder(
                reviewer_email=reviewer.email,
                reviewer_name=reviewer.name,
                topic_title=topic.title,
                due_date=review.due_date,
                review_token=review_token.token,
                is_follow_up=True  # This will modify the subject line
            )
            
            # Always record follow-up attempt so UI reflects action.
            review.follow_up_sent_at = datetime.utcnow()
            review.email_delivery_unavailable = not email_sent
            db.session.commit()

            if email_sent:
                current_app.logger.info(f" Follow-up reminder sent successfully to {reviewer.email}")
                return jsonify({
                    'message': 'Follow-up reminder sent successfully',
                    'review': _visible_review(review, _current_user(), stakeholder),
                    'email_sent': True
                }), 200

            current_app.logger.warning(f" Follow-up recorded but email delivery failed for {reviewer.email}")
            return jsonify({
                'message': 'Follow-up recorded, but email delivery failed',
                'review': _visible_review(review, _current_user(), stakeholder),
                'email_sent': False,
                'warning': 'Email delivery is unavailable. Check email service configuration.'
            }), 200
                
        except Exception as email_error:
            current_app.logger.exception("Follow-up email error")
            # Preserve action result even if email transport fails.
            review.follow_up_sent_at = datetime.utcnow()
            review.email_delivery_unavailable = True
            db.session.commit()
            return jsonify({
                'message': 'Follow-up recorded, but email delivery failed',
                'review': _visible_review(review, _current_user(), stakeholder),
                'email_sent': False,
                'warning': 'Email delivery is unavailable. Check email service configuration.'
            }), 200
        
    except Exception:
        current_app.logger.exception("Unexpected error while sending follow-up review reminder")
        return jsonify({'error': 'An internal error has occurred.'}), 500


@reviews_bp.route('/<int:review_id>/cancel', methods=['POST'])
@jwt_required()
def cancel_or_reassign_review(review_id):
    """Cancel an in-flight review, optionally reassigning to a new reviewer."""
    try:
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        if not _can_manage_request(review, _current_user(), stakeholder):
            return jsonify({'error': 'Forbidden'}), 403
        data = request.get_json(silent=True) or {}

        if review.status not in ['pending', 'in_progress']:
            return jsonify({'error': 'Only pending or in-progress reviews can be canceled or reassigned'}), 400

        if review.sequence_id:
            return jsonify({'error': 'This review belongs to a sequence. Use sequence controls to advance or reassign reviewers.'}), 400

        if review.batch_id:
            return jsonify({'error': 'This review belongs to a bulk batch. Use batch controls to manage reviewer changes.'}), 400

        replacement_reviewer_id = data.get('replacement_reviewer_id')
        notify_cancelled_reviewer = bool(data.get('notify_cancelled_reviewer', True))
        cancellation_message = (data.get('cancellation_message') or '').strip()
        reassign_message = (data.get('reassign_message') or '').strip()

        replacement_reviewer = None
        if replacement_reviewer_id is not None:
            try:
                replacement_reviewer_id = int(replacement_reviewer_id)
            except (TypeError, ValueError):
                return jsonify({'error': 'replacement_reviewer_id must be an integer'}), 400

            if replacement_reviewer_id == review.reviewer_id:
                return jsonify({'error': 'Replacement reviewer must be different from the current reviewer'}), 400

            replacement_reviewer = Stakeholder.query.get_or_404(replacement_reviewer_id)
            if stakeholder and replacement_reviewer.id == stakeholder.id:
                return jsonify({'error': 'A requester cannot assign a review to themselves'}), 400
            if not replacement_reviewer.can_review:
                return jsonify({'error': 'Selected replacement reviewer cannot perform reviews'}), 400

        now = datetime.utcnow()
        actor_id = get_jwt_identity()
        notes = (
            f"Canceled by requester (user_id={actor_id})"
            + (f". Reason: {cancellation_message}" if cancellation_message else '')
        )
        updated = Review.query.filter(
            Review.id == review.id,
            Review.status.in_(('pending', 'in_progress')),
        ).update({'status': 'declined', 'completed_at': now, 'review_notes': notes},
                 synchronize_session='fetch')
        if not updated:
            db.session.rollback()
            return jsonify({'error': 'Review is no longer available for cancellation'}), 409

        # Deactivate any outstanding review links so old invitations cannot be used.
        active_tokens = ReviewToken.query.filter_by(review_id=review.id, is_active=True).all()
        for token in active_tokens:
            token.is_active = False
            token.used_at = token.used_at or now

        previous_reviewer = review.reviewer
        previous_reviewer_name = previous_reviewer.name if previous_reviewer else None

        created_review = None
        created_token = None
        reassigned = replacement_reviewer is not None

        if reassigned:
            created_review = Review(
                topic_id=review.topic_id,
                requested_by=review.requested_by,
                reviewer_id=replacement_reviewer.id,
                priority=review.priority,
                due_date=review.due_date,
                author_message=reassign_message or review.author_message
            )
            db.session.add(created_review)
            db.session.flush()

            expires_at = (created_review.due_date + timedelta(days=7)) if created_review.due_date else (now + timedelta(days=14))
            created_token = ReviewToken(
                token=secrets.token_urlsafe(32),
                review_id=created_review.id,
                reviewer_email=replacement_reviewer.email,
                expires_at=expires_at,
            )
            db.session.add(created_token)

            if review.topic:
                review.topic.status = 'pending_review'
                review.topic.updated_at = now
        else:
            # If no other active review remains for this topic, return the topic to draft.
            remaining_active_reviews = Review.query.filter(
                Review.topic_id == review.topic_id,
                Review.id != review.id,
                Review.status.in_(['pending', 'in_progress'])
            ).count()
            if review.topic and remaining_active_reviews == 0:
                review.topic.status = 'draft'
                review.topic.updated_at = now

        db.session.commit()

        cancellation_email_sent = None
        reassignment_email_sent = None

        if notify_cancelled_reviewer and previous_reviewer and previous_reviewer.email:
            try:
                cancellation_email_sent = email_service.send_review_cancellation(
                    reviewer_email=previous_reviewer.email,
                    reviewer_name=previous_reviewer.name,
                    topic_title=review.topic.title if review.topic else f'Topic #{review.topic_id}',
                    topic_id=review.topic_id,
                    reason=cancellation_message or None,
                    replacement_reviewer_name=replacement_reviewer.name if replacement_reviewer else None,
                )
            except Exception:
                current_app.logger.exception('Failed to send cancellation notice for review_id=%s', review.id)
                cancellation_email_sent = False

        if created_review and created_token and replacement_reviewer:
            try:
                reassignment_email_sent = email_service.send_review_notification(
                    reviewer_email=replacement_reviewer.email,
                    reviewer_name=replacement_reviewer.name,
                    topic_title=review.topic.title if review.topic else f'Topic #{review.topic_id}',
                    topic_id=review.topic_id,
                    author_message=created_review.author_message,
                    due_date=created_review.due_date,
                    priority=created_review.priority,
                    review_token=created_token.token,
                )
                if not reassignment_email_sent:
                    created_review.email_delivery_unavailable = True
                    db.session.commit()
            except Exception:
                created_review.email_delivery_unavailable = True
                db.session.commit()
                current_app.logger.exception('Failed to send reassignment notice for review_id=%s', created_review.id)
                reassignment_email_sent = False

        return jsonify({
            'message': 'Review reassigned successfully' if reassigned else 'Review canceled successfully',
            'canceled_review': _visible_review(review, _current_user(), stakeholder),
            'replacement_review': created_review.to_dict() if created_review else None,
            'emails': {
                'notify_cancelled_reviewer_requested': notify_cancelled_reviewer,
                'cancelled_reviewer_email_sent': cancellation_email_sent,
                'replacement_reviewer_email_sent': reassignment_email_sent,
            },
            'meta': {
                'cancelled_reviewer_name': previous_reviewer_name,
                'replacement_reviewer_name': replacement_reviewer.name if replacement_reviewer else None,
                'deactivated_token_count': len(active_tokens),
            }
        }), 200

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('Failed to cancel/reassign review_id=%s', review_id)
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/pending', methods=['GET'])
@jwt_required()
def get_pending_reviews():
    """Get all pending reviews for the current user"""
    try:
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        user = _current_user()
        reviewer_id = request.args.get('reviewer_id', type=int)
        query = Review.query.filter(Review.status.in_(['pending', 'in_progress']))
        if not _is_admin(user):
            if not stakeholder:
                return jsonify([])
            if reviewer_id and reviewer_id != stakeholder.id:
                return jsonify({'error': 'Forbidden'}), 403
            query = query.filter(Review.reviewer_id == stakeholder.id)
        elif reviewer_id:
            query = query.filter(Review.reviewer_id == reviewer_id)
        reviews = query.order_by(Review.due_date.asc()).all()
        return jsonify([_visible_review(review, user, stakeholder) for review in reviews])
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/my-reviews', methods=['GET'])
@jwt_required()
def get_my_reviews():
    """Get reviews requested by the current user"""
    try:
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        user = _current_user()
        requester_id = request.args.get('requester_id', type=int)
        if not _is_admin(user):
            if not stakeholder:
                return jsonify([])
            if requester_id and requester_id != stakeholder.id:
                return jsonify({'error': 'Forbidden'}), 403
            requester_id = stakeholder.id
        elif not requester_id:
            if not stakeholder:
                return jsonify([])
            requester_id = stakeholder.id
            
        reviews = Review.query.filter(
            Review.requested_by == requester_id
        ).order_by(Review.requested_at.desc()).all()
        
        return jsonify([_visible_review(review, user, stakeholder) for review in reviews])
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/topic/<int:topic_id>/reviews', methods=['GET'])
@jwt_required()
def get_topic_reviews(topic_id):
    """Get all reviews for a specific topic"""
    try:
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        user = _current_user()
        query = Review.query.filter(Review.topic_id == topic_id)
        if not _is_admin(user):
            if not stakeholder:
                return jsonify([])
            query = query.filter(or_(Review.reviewer_id == stakeholder.id, Review.requested_by == stakeholder.id))
        reviews = query.order_by(Review.requested_at.desc()).all()
        return jsonify([_visible_review(review, user, stakeholder) for review in reviews])
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/stats', methods=['GET'])
@jwt_required()
def get_review_stats():
    """Get review statistics"""
    try:
        # Get overall stats
        total_reviews = Review.query.count()
        pending_reviews = Review.query.filter(Review.status == 'pending').count()
        in_progress_reviews = Review.query.filter(Review.status == 'in_progress').count()
        completed_reviews = Review.query.filter(Review.status == 'completed').count()
        
        # Calculate average completion time for completed reviews
        completed_with_times = Review.query.filter(
            and_(
                Review.status == 'completed',
                Review.completed_at.isnot(None),
                Review.requested_at.isnot(None)
            )
        ).all()
        
        avg_completion_days = 0
        if completed_with_times:
            total_days = sum([
                (review.completed_at - review.requested_at).days 
                for review in completed_with_times
            ])
            avg_completion_days = round(total_days / len(completed_with_times), 1)
        
        # Get overdue reviews
        overdue_reviews = Review.query.filter(
            and_(
                Review.status.in_(['pending', 'in_progress']),
                Review.due_date < datetime.utcnow()
            )
        ).count()
        
        return jsonify({
            'total': total_reviews,
            'pending': pending_reviews,
            'in_progress': in_progress_reviews,
            'completed': completed_reviews,
            'overdue': overdue_reviews,
            'avg_completion_days': avg_completion_days,
            'topics': {
                'total': total_reviews,  # Using review count as proxy
                'pending_review': pending_reviews,
                'draft': 0,  # Placeholder
                'published': completed_reviews
            },
            'imports': {
                'total': 0,
                'pending': 0,
                'sme_approved': 0,
                'final_approved': 0
            }
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# Legacy endpoints for backward compatibility
@reviews_bp.route('/topics/pending', methods=['GET'])
@jwt_required()
def get_pending_topic_reviews():
    """Get topics that need review (legacy endpoint)"""
    try:
        # Get topics with pending reviews
        pending_reviews = Review.query.filter(
            Review.status.in_(['pending', 'in_progress'])
        ).all()
        
        result = []
        for review in pending_reviews:
            topic_dict = review.topic.to_dict()
            topic_dict['review_id'] = review.id
            topic_dict['reviewer_name'] = review.reviewer.name
            topic_dict['due_date'] = review.due_date.isoformat() if review.due_date else None
            topic_dict['priority'] = review.priority
            result.append(topic_dict)
        
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/collections/pending', methods=['GET'])
@jwt_required()
def get_pending_collection_reviews():
    """Get collections that need review"""
    try:
        # For now, return empty array - collections review system can be implemented later
        return jsonify([])
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@reviews_bp.route('/imports/pending', methods=['GET'])
@jwt_required()
def get_pending_import_reviews():
    """Get imports that need review"""
    try:
        # For now, return empty array - imports review system can be implemented later
        return jsonify([])
    except Exception as e:
        return jsonify({'error': str(e)}), 500
