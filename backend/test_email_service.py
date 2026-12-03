from backend.utils.email_service import EmailService
from datetime import datetime


def test_bulk_review_email_topics_use_bullets_without_number_prefixes():
    html = EmailService()._create_bulk_review_email_html(
        reviewer_name='Reviewer',
        topic_titles=['First topic', 'Second topic'],
        author_message=None,
        due_date=None,
        priority='medium',
        portal_url='https://example.com/review',
    )

    assert '<ul style="margin:0;padding-left:20px;">' in html
    assert '<li style="padding:4px 0;">First topic</li>' in html
    assert '<li style="padding:4px 0;">Second topic</li>' in html
    assert '1. First topic' not in html


def test_review_email_html_escapes_user_content_and_urls():
    service = EmailService()
    payload = '<img src=x onerror=alert(1)>'
    url = 'https://example.com/" onmouseover="alert(1)'
    html_messages = [
        service._create_bulk_review_email_html(payload, [payload], payload, None, 'medium', url),
        service._create_review_email_html(payload, payload, 1, payload, None, 'medium', url),
        service._create_review_request_email_html(payload, payload, payload, None, url, payload),
        service._create_reminder_email_html(payload, payload, datetime(2026, 1, 1), url),
        service._create_review_cancellation_email_html(payload, payload, 1, payload, payload),
        service._create_password_setup_email_html(payload, url, admin_name=payload),
        service._create_password_reset_email_html(payload, url),
        service._create_task_notification_html(payload, payload, 1, {payload: (payload, payload)}, payload, url, False),
    ]
    for html in html_messages:
        assert payload not in html
        assert '&lt;img' in html
        assert '" onmouseover="' not in html
    text = service._create_bulk_review_email_text(payload, [payload], payload, None, 'medium', url)
    assert payload in text
