# backend/routes/review_tokens.py

import secrets
from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify, render_template_string, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from ..models import db, ReviewToken, Review, ReviewFeedback, Topic, User
from sqlalchemy.exc import IntegrityError
from ..extensions import limiter
from ..services.review_sequences import apply_topic_status_for_review, advance_sequence_for_review
from ..utils.settings import get_setting
from ..utils.review_identity import current_review_stakeholder
from ..utils.sanitization import clean_plain_text
from ..utils.email_service import email_service
from .topics import _sanitize_content

review_tokens_bp = Blueprint('review_tokens_api', __name__)
ACCESS_COUNT_WINDOW = timedelta(minutes=15)

def _token_rate_limit():
    return get_setting('review_token_rate_limit', '10 per hour')

def _feedback_rate_limit():
    return get_setting('review_feedback_rate_limit', '30 per hour')

def _current_user():
    try:
        return db.session.get(User, int(get_jwt_identity()))
    except (TypeError, ValueError):
        return None

def _is_admin(user):
    return bool(
        user
        and getattr(user, 'active', False)
        and getattr(user, 'role', None) == 'admin'
    )

def _can_manage_review(review, user, stakeholder):
    if _is_admin(user):
        return True
    return bool(stakeholder and stakeholder.id in (review.reviewer_id, review.requested_by))

@review_tokens_bp.route('/api/reviews/<int:review_id>/generate-token', methods=['POST'])
@jwt_required()
@limiter.limit(_token_rate_limit)
def generate_review_token(review_id):
    """Generate a secure token for external reviewer access"""
    try:
        # Get the review
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        user = _current_user()
        if not _is_admin(user) and not (stakeholder and stakeholder.id == review.reviewer_id):
            return jsonify({'error': 'Forbidden'}), 403
        if review.status not in ('pending', 'in_progress'):
            return jsonify({'error': 'Review is no longer accepting feedback'}), 409
        
        data = request.get_json() or {}
        
        # Generate secure token
        token = secrets.token_urlsafe(32)
        
        # Set expiration (default 30 days)
        try:
            expires_in_days = int(data.get('expires_in_days', 30))
            max_access_count = int(data.get('max_access_count', ReviewToken.DEFAULT_MAX_ACCESS_COUNT))
        except (TypeError, ValueError):
            return jsonify({'error': 'Token expiry and access limit must be integers'}), 400
        if expires_in_days < 1 or max_access_count < 1:
            return jsonify({'error': 'Token expiry and access limit must be positive'}), 400
        expires_at = datetime.now() + timedelta(days=expires_in_days)

        now = datetime.now()
        existing_tokens = ReviewToken.query.filter_by(review_id=review_id, is_active=True).all()
        for existing in existing_tokens:
            existing.is_active = False
            existing.used_at = existing.used_at or now

        review_token = ReviewToken(
            token=token,
            review_id=review_id,
            reviewer_email=review.reviewer.email if review.reviewer else data.get('reviewer_email'),
            expires_at=expires_at,
            max_access_count=max_access_count
        )
        
        db.session.add(review_token)
        db.session.commit()

        email_sent = email_service.send_review_notification(
            reviewer_email=review_token.reviewer_email,
            reviewer_name=review.reviewer.name if review.reviewer else review_token.reviewer_email,
            topic_title=review.topic.title,
            topic_id=review.topic_id,
            author_message=review.author_message,
            due_date=review.due_date,
            priority=review.priority,
            review_token=review_token.token,
        )
        review.email_delivery_unavailable = not email_sent
        db.session.commit()

        return jsonify({
            'success': True,
            'token_id': review_token.id,
            'expires_at': expires_at.isoformat(),
            'max_access_count': review_token.max_access_count,
            'email_sent': bool(email_sent),
        }), 201
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


@review_tokens_bp.route('/api/review/<token>', methods=['GET'])
def get_review_by_token(token):
    """Get review content using secure token (for external reviewers)"""
    try:
        # Find and validate token
        review_token = ReviewToken.query.filter_by(token=token).first()
        if not review_token:
            return jsonify({'error': 'Invalid review token'}), 404
            
        is_valid, message = review_token.is_valid()
        if not is_valid:
            return jsonify({'error': message}), 403
            
        # Track distinct access sessions instead of counting every reload.
        now = datetime.now()
        if not review_token.last_accessed_at or (now - review_token.last_accessed_at) > ACCESS_COUNT_WINDOW:
            values = {
                'access_count': ReviewToken.access_count + 1,
                'last_accessed_at': now,
            }
            if review_token.accessed_at is None:
                values['accessed_at'] = now
            consumed = ReviewToken.query.filter(
                ReviewToken.id == review_token.id,
                ReviewToken.is_active.is_(True),
                ReviewToken.access_count < ReviewToken.max_access_count,
            ).update(values, synchronize_session=False)
            if not consumed:
                db.session.rollback()
                return jsonify({'error': 'Token access limit exceeded'}), 403
        else:
            review_token.last_accessed_at = now
        db.session.commit()
        
        # Get review and topic data
        review = review_token.review
        topic = review.topic
        
        # Get existing feedback for this review
        feedback_items = ReviewFeedback.query.filter_by(review_id=review.id).all()
        
        return jsonify({
            'success': True,
            'review': {
                'id': review.id,
                'topic_id': topic.id,
                'topic_title': clean_plain_text(topic.title),
                'topic_content': _sanitize_content(topic.content),
                'author_message': clean_plain_text(review.author_message),
                'due_date': review.due_date.isoformat() if review.due_date else None,
                'priority': review.priority,
                'status': review.status
            },
                'feedback_items': [item.to_dict() for item in feedback_items],
            'token_info': {
                'access_count': review_token.access_count,
                'max_access_count': review_token.effective_max_access_count,
                'expires_at': review_token.expires_at.isoformat()
            }
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@review_tokens_bp.route('/api/review/<token>/feedback', methods=['POST'])
@limiter.limit(_feedback_rate_limit)
def submit_review_feedback(token):
    """Submit structured feedback using token authentication"""
    try:
        # Validate token
        review_token = ReviewToken.query.filter_by(token=token).first()
        if not review_token:
            return jsonify({'error': 'Invalid review token'}), 404
            
        is_valid, message = review_token.is_valid(allow_exhausted=True)
        if not is_valid:
            return jsonify({'error': message}), 403
            
        data = request.get_json(silent=True) or {}
        raw_feedback_items = data.get('feedback_items', [])
        overall_recommendation = (data.get('recommendation') or '').strip()
        overall_feedback = data.get('feedback')
        edited_content = data.get('edited_content')

        allowed_recommendations = {'approve', 'approve_with_changes', 'reject', 'needs_more_info'}
        if overall_recommendation not in allowed_recommendations:
            return jsonify({'error': 'A valid recommendation is required'}), 400

        if raw_feedback_items is None:
            raw_feedback_items = []
        if not isinstance(raw_feedback_items, list):
            return jsonify({'error': 'feedback_items must be a list'}), 400

        if edited_content is not None and not isinstance(edited_content, str):
            edited_content = str(edited_content)
        if edited_content is not None:
            edited_content = _sanitize_content(edited_content)

        updated = Review.query.filter(
            Review.id == review_token.review_id,
            Review.status.in_(('pending', 'in_progress')),
        ).update({'status': 'completed', 'completed_at': datetime.now()}, synchronize_session=False)
        if not updated:
            db.session.rollback()
            return jsonify({'error': 'Review is no longer accepting feedback'}), 409
        db.session.expire(review_token, ['review'])
        
        # Create feedback items
        created_items = []
        for item in raw_feedback_items:
            if not isinstance(item, dict):
                continue

            comment = (item.get('comment') or '').strip()
            if not comment:
                continue

            feedback = ReviewFeedback(
                review_id=review_token.review_id,
                feedback_type=item.get('feedback_type', 'general_comment'),
                section_title=item.get('section_title'),
                page_number=item.get('page_number'),
                paragraph_number=item.get('paragraph_number'),
                line_reference=item.get('line_reference'),
                original_text=item.get('original_text'),
                suggested_text=item.get('suggested_text'),
                comment=comment,
                rationale=item.get('rationale'),
                priority=item.get('priority', 'medium'),
                impact=item.get('impact', 'moderate')
            )
            db.session.add(feedback)
            created_items.append(feedback)
        
        # Update review with overall feedback
        review = review_token.review
        review_id = review.id
        review.recommendation = overall_recommendation
        if overall_feedback:
            review.feedback = overall_feedback
            
        # Always store edited content for author review — never apply silently.
        # The author uses the ReviewFeedbackView to accept/reject changes.
        if edited_content:
            review.edited_content = edited_content
        
        review.status = 'completed'
        review.completed_at = datetime.now()

        # Mark token as used
        review_token.used_at = datetime.now()
        review_token.is_active = False
        
        db.session.commit()

        warnings = []
        response_payload = {
            'success': True,
            'message': 'Feedback sent successfully',
            'feedback_items_count': len(created_items),
            'content_updated': edited_content is not None and overall_recommendation == 'approve_with_changes',
            'sequence_advanced': False,
        }

        # Run follow-up workflow in separate transactions so a sequence/topic
        # issue does not invalidate the already-saved review submission.
        review = db.session.get(Review, review_id)
        sequence = review.sequence if review else None

        if review and review.sequence_id:
            try:
                sequence_advanced, sequence = advance_sequence_for_review(review, overall_recommendation)
                db.session.commit()
                response_payload['sequence_advanced'] = sequence_advanced
                review = db.session.get(Review, review_id)
                sequence = review.sequence if review else None
            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    'Sequence advance failed while submitting token feedback for review_id=%s',
                    review_id,
                )
                warnings.append('Review sent, but sequential review progression needs manual verification.')
                review = db.session.get(Review, review_id)
                sequence = None

        if review:
            try:
                apply_topic_status_for_review(review, overall_recommendation, sequence)
                db.session.commit()
            except Exception:
                db.session.rollback()
                current_app.logger.exception(
                    'Topic status update failed while submitting token feedback for review_id=%s',
                    review_id,
                )
                warnings.append('Review sent, but topic status update needs manual verification.')

        if warnings:
            response_payload['warning'] = ' '.join(dict.fromkeys(warnings))

        return jsonify(response_payload), 201
        
    except IntegrityError as e:
        db.session.rollback()
        current_app.logger.warning('Review token feedback integrity error')
        return jsonify({'error': 'Unable to save feedback. Please verify feedback fields and try again.'}), 400
    except Exception as e:
        db.session.rollback()
        current_app.logger.exception('Unexpected error while submitting token feedback')
        return jsonify({'error': 'Internal server error'}), 500


@review_tokens_bp.route('/api/reviews/<int:review_id>/feedback', methods=['GET'])
@jwt_required()
def get_review_feedback(review_id):
    """Get structured feedback for a review (for authors)"""
    try:
        review = Review.query.get_or_404(review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        if not _can_manage_review(review, _current_user(), stakeholder):
            return jsonify({'error': 'Forbidden'}), 403
        feedback_items = ReviewFeedback.query.filter_by(review_id=review_id).order_by(ReviewFeedback.created_at).all()
        
        return jsonify({
            'success': True,
            'review_id': review_id,
            'feedback_items': [item.to_dict() for item in feedback_items],
            'summary': {
                'total_items': len(feedback_items),
                'pending': len([f for f in feedback_items if f.status == 'pending']),
                'accepted': len([f for f in feedback_items if f.status == 'accepted']),
                'rejected': len([f for f in feedback_items if f.status == 'rejected'])
            }
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@review_tokens_bp.route('/api/feedback/<int:feedback_id>/respond', methods=['PUT'])
@jwt_required()
def respond_to_feedback(feedback_id):
    """Author responds to specific feedback item"""
    try:
        feedback = ReviewFeedback.query.get_or_404(feedback_id)
        review = db.session.get(Review, feedback.review_id)
        stakeholder, error = current_review_stakeholder()
        if error:
            return error
        if not review:
            return jsonify({'error': 'Review not found'}), 404
        if not (_is_admin(_current_user()) or (stakeholder and stakeholder.id == review.requested_by)):
            return jsonify({'error': 'Forbidden'}), 403
        data = request.get_json()
        
        feedback.author_response = data.get('author_response')
        feedback.status = data.get('status')  # 'accepted', 'rejected', 'modified'
        feedback.responded_at = datetime.now()
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'feedback': feedback.to_dict()
        })
        
    except Exception as e:
        db.session.rollback()
        return jsonify({'error': str(e)}), 500


def generate_email_template(review, review_token):
    """Generate email template for review request"""
    
    template = """
Subject: Review Request: {{topic_title}} (Topic #{{topic_id}})

Dear {{reviewer_name}},

You have been asked to review the following content:

Topic #{{topic_id}}: {{topic_title}}
Due Date: {{due_date}}
Priority: {{priority}}

{{author_message}}

To access the review material and send your feedback, please click the link below:
{{review_url}}

This secure link will expire on {{expires_at}} and can be accessed up to {{max_access}} times.

Instructions for Review:
1. Click the link above to access the content
2. Read through the material carefully
3. Use the feedback form to send your comments
4. You can provide general feedback or specific suggestions for text changes
5. Please complete your review by the due date

If you have any questions or issues accessing the review, please contact the author directly.

Thank you for your time and expertise!

Best regards,
{{author_name}}
"""
    
    # Format the template
    topic = review.topic
    reviewer = review.reviewer
    author = review.requester
    
    formatted_template = template.replace('{{topic_title}}', topic.title or 'Untitled')
    formatted_template = formatted_template.replace('{{topic_id}}', str(topic.id))
    formatted_template = formatted_template.replace('{{reviewer_name}}', reviewer.name if reviewer else 'Reviewer')
    formatted_template = formatted_template.replace('{{due_date}}', review.due_date.strftime('%B %d, %Y') if review.due_date else 'No specific deadline')
    formatted_template = formatted_template.replace('{{priority}}', review.priority.title())
    formatted_template = formatted_template.replace('{{author_message}}', review.author_message or 'Please review this content and provide your feedback.')
    formatted_template = formatted_template.replace('{{review_url}}', f'http://localhost:5173/review/{review_token.token}')
    formatted_template = formatted_template.replace('{{expires_at}}', review_token.expires_at.strftime('%B %d, %Y'))
    formatted_template = formatted_template.replace('{{max_access}}', str(review_token.max_access_count))
    formatted_template = formatted_template.replace('{{author_name}}', author.name if author else 'Content Author')
    
    return formatted_template
