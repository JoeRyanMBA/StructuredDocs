from flask import Blueprint, Flask, request, jsonify, render_template_string, make_response, current_app
from flask_jwt_extended import jwt_required, get_jwt_identity
from ..models import (
    db, Publication, PublicationNode, Topic, Snippet, EntityTag, User, Collection,
    ProjectStakeholder, Stakeholder,
)
from datetime import datetime
import re
import os
import base64
import mimetypes
import io
import json
import traceback
import tempfile
import shutil
import unicodedata
import requests as _http
from bs4 import BeautifulSoup
import mistune
from sqlalchemy.exc import IntegrityError
from markupsafe import escape

from ..services.pdf_generator import generate_pdf
from ..services.kb_generator import generate_mobile_kb_html
from .topics import _sanitize_content
from .users import _require_admin



def resolve_snippets(content, selected_tag_ids, include_all=False):
    """Replace <div class="sd-snippet-ref" data-snippet-id="X"> placeholders.

    Snippets with no tags are universal and always included.
    Snippets with tags are only included when at least one of their tags
    appears in selected_tag_ids; otherwise the placeholder is removed.
    """
    if not content:
        return content
    soup = BeautifulSoup(content, 'html.parser')
    placeholders = soup.find_all('div', class_='sd-snippet-ref')
    if not placeholders:
        return content

    selected = set(int(t) for t in selected_tag_ids if str(t).isdigit()) if selected_tag_ids else set()

    def remove_adjacent_brs(element):
        """Remove <br> siblings (and blank text nodes) immediately before/after element."""
        nxt = element.next_sibling
        while nxt and (getattr(nxt, 'name', None) == 'br' or (isinstance(nxt, str) and not nxt.strip())):
            to_remove = nxt
            nxt = nxt.next_sibling
            to_remove.extract()
        prev = element.previous_sibling
        while prev and (getattr(prev, 'name', None) == 'br' or (isinstance(prev, str) and not prev.strip())):
            to_remove = prev
            prev = prev.previous_sibling
            to_remove.extract()

    for placeholder in placeholders:
        raw_id = placeholder.get('data-snippet-id')
        if not raw_id or not str(raw_id).isdigit():
            remove_adjacent_brs(placeholder)
            placeholder.decompose()
            continue

        embedded_content = placeholder.get('data-snapshot-content')
        embedded_tag_ids = placeholder.get('data-snapshot-tag-ids')
        if embedded_content is not None:
            try:
                snippet_html = base64.urlsafe_b64decode(
                    embedded_content.encode('ascii')
                ).decode('utf-8')
                snippet_tag_ids = {
                    int(tag_id)
                    for tag_id in (embedded_tag_ids or '').split(',')
                    if tag_id
                }
            except (UnicodeError, ValueError):
                remove_adjacent_brs(placeholder)
                placeholder.decompose()
                continue
        else:
            # Unsnapshotted legacy placeholders fail closed until republished.
            remove_adjacent_brs(placeholder)
            placeholder.decompose()
            continue

        # Untagged snippets are universal — always include.
        # Tagged snippets only appear when at least one of their tags is selected.
        if snippet_tag_ids and not include_all and not (snippet_tag_ids & selected):
            remove_adjacent_brs(placeholder)
            placeholder.decompose()
            continue

        placeholder.replace_with(BeautifulSoup(snippet_html, 'html.parser'))

    return str(soup)


def snapshot_snippets(content):
    """Embed sanitized snippet content and audience tags into publication HTML."""
    if not content:
        return content
    soup = BeautifulSoup(content, 'html.parser')
    for placeholder in soup.find_all('div', class_='sd-snippet-ref'):
        raw_id = placeholder.get('data-snippet-id')
        if not raw_id or not str(raw_id).isdigit():
            placeholder.decompose()
            continue
        snippet_id = int(raw_id)
        snippet = db.session.get(Snippet, snippet_id)
        if not snippet or not snippet.content:
            placeholder.decompose()
            continue
        snippet_html = _sanitize_content(mistune.html(snippet.content))
        tag_ids = sorted({
            assignment.tag_id
            for assignment in EntityTag.query.filter_by(
                entity_type='snippet', entity_id=snippet_id
            ).all()
        })
        placeholder['data-snapshot-content'] = base64.urlsafe_b64encode(
            snippet_html.encode('utf-8')
        ).decode('ascii')
        placeholder['data-snapshot-tag-ids'] = ','.join(map(str, tag_ids))
    return str(soup)


def _select_publication_content(content_snapshot, topic_content):
    """A snapshot, including an intentionally empty one, is authoritative."""
    return content_snapshot if content_snapshot is not None else (topic_content or '')


def _select_publication_title(title_snapshot, topic_title):
    return title_snapshot if title_snapshot is not None else (topic_title or 'Untitled')


def _export_tree(pub, tag_ids, serialize_node, include_all_topics=False):
    selected = {int(tag_id) for tag_id in tag_ids}
    topic_ids = {node.topic_id for node in pub.nodes}
    topic_tags = {}
    if topic_ids:
        assignments = EntityTag.query.filter(
            EntityTag.entity_type == 'topic', EntityTag.entity_id.in_(topic_ids)
        ).all()
        for assignment in assignments:
            topic_tags.setdefault(assignment.entity_id, set()).add(assignment.tag_id)

    def walk(nodes):
        result = []
        for node in sorted(nodes, key=lambda item: item.position):
            children = walk(node.children)
            assigned = topic_tags.get(node.topic_id, set())
            if assigned and not include_all_topics and not assigned.intersection(selected):
                result.extend(children)
            else:
                result.append(serialize_node(node, children))
        return result

    return walk([node for node in pub.nodes if node.parent_id is None])


def _serialize_mobile_node(node, children, tag_ids, include_all=False):
    title = _select_publication_title(
        node.title_snapshot, node.topic.title if node.topic else 'Untitled'
    )
    content = _select_publication_content(
        node.content_snapshot, node.topic.content if node.topic else ''
    )
    return {
        'id': node.id,
        'topic_id': node.topic_id,
        'title': title or 'Untitled',
        'content': resolve_snippets(content, tag_ids, include_all=include_all) or '',
        'position': node.position,
        'children': children,
    }


pubs_bp = Blueprint(
    'publications',
    __name__,
    url_prefix='/api/publications',
)

public_docs_bp = Blueprint(
    'public_docs',
    __name__,
    url_prefix='/docs',
)


def normalize_public_slug(value):
    """Normalize a publication slug into a portable URL-safe value."""
    if not isinstance(value, str):
        raise ValueError('Public slug must be a string')
    ascii_value = unicodedata.normalize('NFKD', value).encode('ascii', 'ignore').decode('ascii')
    slug = re.sub(r'[^a-z0-9]+', '-', ascii_value.lower()).strip('-')
    if not slug:
        raise ValueError('Public slug must contain at least one letter or number')
    if len(slug) > 200:
        raise ValueError('Public slug must be 200 characters or fewer')
    return slug


def _public_tag_ids():
    return [tag_id for tag_id in request.args.getlist('tag_ids') if str(tag_id).isdigit()]


def _public_export_tree(pub):
    tag_ids = _public_tag_ids()
    include_all = not bool(request.args.getlist('tag_ids'))
    return tag_ids, _export_tree(
        pub,
        tag_ids,
        lambda node, children: _serialize_mobile_node(
            node, children, tag_ids, include_all=include_all
        ),
        include_all_topics=include_all,
    )


def _can_manage_publication(pub):
    try:
        user_id = int(get_jwt_identity())
    except (TypeError, ValueError):
        return False
    user = db.session.get(User, user_id)
    if not user or not user.active:
        return False
    if user.role == 'admin' or pub.created_by == user.id:
        return True
    if not pub.source_collection_id or not user.email:
        return False
    collection = db.session.get(Collection, pub.source_collection_id)
    if not collection or not collection.project_id:
        return False
    return (
        db.session.query(ProjectStakeholder.id)
        .join(Stakeholder, Stakeholder.id == ProjectStakeholder.stakeholder_id)
        .filter(
            ProjectStakeholder.project_id == collection.project_id,
            ProjectStakeholder.role == 'project_manager',
            Stakeholder.active.is_(True),
            db.func.lower(db.func.trim(Stakeholder.email)) == user.email.strip().lower(),
        )
        .first()
        is not None
    )

@pubs_bp.route('', methods=['GET'])
@jwt_required()
def list_pubs():
    """List publications. Supports ?page=&limit= for pagination."""
    page = max(1, request.args.get('page', 1, type=int))
    limit = min(100, max(1, request.args.get('limit', 50, type=int)))

    all_pubs = Publication.query.order_by(Publication.created_at.desc()).all()

    # Keep only the latest publication for the same source collection. Records
    # without a source remain distinct even when their display titles match.
    latest_pubs = {}
    for pub in all_pubs:
        identity = (
            ('source_collection', pub.source_collection_id)
            if pub.source_collection_id is not None
            else ('publication', pub.id)
        )
        if identity not in latest_pubs:
            latest_pubs[identity] = pub

    result = sorted(latest_pubs.values(), key=lambda p: p.created_at, reverse=True)
    total = len(result)
    paginated = result[(page - 1) * limit : page * limit]

    return jsonify({
        'publications': [p.to_dict() for p in paginated],
        'total': total,
        'page': page,
        'limit': limit,
        'pages': max(1, (total + limit - 1) // limit),
    }), 200

@pubs_bp.route('', methods=['POST'])
@jwt_required()
def create_publication():
    """Create a new publication"""
    data = request.get_json()
    
    pub = Publication(
        title=data.get('title', 'Untitled Publication'),
        description=data.get('description', ''),
        source_collection_id=data.get('source_collection_id'),
        created_by=int(get_jwt_identity()),
    )
    
    db.session.add(pub)
    db.session.commit()
    
    return jsonify(pub.to_dict()), 201

@pubs_bp.route('/<int:pub_id>', methods=['GET'])
@jwt_required()
def get_pub(pub_id):
    p = Publication.query.get_or_404(pub_id)
    def serialize(node):
        # Prefer snapshots so the preview matches what would actually be exported
        title = _select_publication_title(
            node.title_snapshot, node.topic.title if node.topic else 'Untitled'
        )
        content = _select_publication_content(
            node.content_snapshot,
            node.topic.content if node.topic else '',
        )
        return {
            'id': node.id,
            'title': title,
            'content': content,
            'topic': node.topic.to_dict(),
            'position': node.position,
            'children': sorted([serialize(c) for c in node.children],
                               key=lambda x: x['position'])
        }
    top_nodes = [n for n in p.nodes if n.parent_id is None]
    tree = sorted([serialize(n) for n in top_nodes],
                  key=lambda x: x['position'])
    payload = p.to_dict()
    payload['tree'] = tree
    return jsonify(payload), 200


@pubs_bp.route('/<int:pub_id>/public-hosting', methods=['POST', 'PUT', 'PATCH'])
@pubs_bp.route('/<int:pub_id>/public', methods=['POST', 'PUT', 'PATCH'])
@jwt_required()
def set_public_hosting(pub_id):
    """Enable or disable unauthenticated hosting for a publication snapshot."""
    _, error = _require_admin()
    if error:
        return error
    pub = Publication.query.get_or_404(pub_id)
    data = request.get_json(silent=True) or {}

    if not isinstance(data, dict):
        return jsonify({'error': 'Request body must be a JSON object'}), 400
    if 'is_public' in data and not isinstance(data['is_public'], bool):
        return jsonify({'error': 'is_public must be a boolean'}), 400
    if 'clear_slug' in data and not isinstance(data['clear_slug'], bool):
        return jsonify({'error': 'clear_slug must be a boolean'}), 400

    is_public = data.get('is_public', pub.is_public)
    slug_supplied = 'public_slug' in data or 'slug' in data
    raw_slug = data.get('public_slug', data.get('slug'))
    clear_slug = data.get('clear_slug', False)

    if slug_supplied and raw_slug not in (None, '') and not isinstance(raw_slug, str):
        return jsonify({'error': 'public_slug must be a string or null'}), 400
    if clear_slug and is_public:
        return jsonify({'error': 'Public slug cannot be cleared while hosting is enabled'}), 400

    try:
        if slug_supplied and raw_slug not in (None, ''):
            pub.public_slug = normalize_public_slug(raw_slug)
        elif clear_slug or (slug_supplied and not is_public):
            pub.public_slug = None
        elif is_public and not pub.public_slug:
            pub.public_slug = normalize_public_slug(pub.title)

        pub.is_public = is_public

        conflict = Publication.query.filter(
            Publication.public_slug == pub.public_slug,
            Publication.id != pub.id,
        ).first() if pub.public_slug else None
        if conflict:
            db.session.rollback()
            return jsonify({'error': 'Public slug is already in use'}), 409

        db.session.commit()
    except ValueError as exc:
        db.session.rollback()
        return jsonify({'error': str(exc)}), 400
    except IntegrityError:
        db.session.rollback()
        return jsonify({'error': 'Public slug is already in use'}), 409
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Failed to update publication public hosting')
        return jsonify({'error': 'Internal server error'}), 500

    return jsonify(pub.to_dict()), 200

@pubs_bp.route('/<int:pub_id>/nodes', methods=['POST'])
@jwt_required()
def save_nodes(pub_id):
    publication = Publication.query.get_or_404(pub_id)
    if not _can_manage_publication(publication):
        return jsonify({'error': 'Forbidden'}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get('tree'), list):
        return jsonify({'error': 'tree must be a list'}), 400
    PublicationNode.query.filter_by(publication_id=pub_id).delete()

    def walk(nodes, parent_id=None):
        for idx, n in enumerate(nodes):
            # Get the topic to capture snapshot data
            topic = Topic.query.get(n['topic_id'])
            if not topic:
                continue  # Skip if topic doesn't exist
                
            node = PublicationNode(
                publication_id=pub_id,
                topic_id=n['topic_id'],
                parent_id=parent_id,
                position=idx,
                title_snapshot=topic.title,
                content_snapshot=snapshot_snippets(topic.content)
            )
            db.session.add(node)
            db.session.flush()  # assign node.id
            if n.get('children'):
                walk(n['children'], node.id)

    walk(payload['tree'])
    db.session.commit()
    return jsonify({'message': 'saved'}), 200

@pubs_bp.route('/<int:pub_id>/export/mobile-kb', methods=['GET'])
@jwt_required()
def export_mobile_knowledge_base(pub_id):
    """Export publication as mobile-first knowledge base HTML"""
    pub = Publication.query.get_or_404(pub_id)
    tag_ids = [t for t in request.args.getlist('tag_ids') if str(t).isdigit()]

    tree = _export_tree(pub, tag_ids, lambda node, children: _serialize_mobile_node(node, children, tag_ids))
    
    # Generate mobile-optimized HTML
    html_content = generate_mobile_kb_html(pub, tree)
    
    response = make_response(html_content)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    response.headers['Content-Disposition'] = f'attachment; filename="{pub.title}_mobile_kb.html"'
    return response

@pubs_bp.route('/<int:pub_id>/preview/mobile-kb', methods=['GET'])
@jwt_required()
def preview_mobile_knowledge_base(pub_id):
    """Preview publication as mobile-first knowledge base HTML in browser"""
    pub = Publication.query.get_or_404(pub_id)
    tag_ids = [t for t in request.args.getlist('tag_ids') if str(t).isdigit()]

    tree = _export_tree(pub, tag_ids, lambda node, children: _serialize_mobile_node(node, children, tag_ids))
    
    # Generate mobile-optimized HTML
    html_content = generate_mobile_kb_html(pub, tree)
    
    response = make_response(html_content)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    # No attachment header - this will display directly in browser
    return response


def _serialize_pdf_node(node, children, tag_ids, include_all=False):
    title = getattr(node, 'title_snapshot', None)
    content = getattr(node, 'content_snapshot', None)
    if title is None or content is None:
        topic = node.topic if hasattr(node, 'topic') else None
        if topic:
            topic_data = topic.to_dict()
            title = title if title is not None else topic_data.get('title', 'Untitled')
            content = _select_publication_content(content, topic_data.get('content', ''))
        else:
            title = title if title is not None else 'Unknown'
            content = content if content is not None else ''

    return {
        'id': node.id,
        'topic_id': node.topic_id,
        'title': title or 'Untitled',
        'content': resolve_snippets(content, tag_ids, include_all=include_all) or '',
        'position': node.position,
        'children': children,
    }


def _pdf_export_bytes(pub, tag_ids, include_all=False, config_type='default',
                      background_image_path=None):
    tree = _export_tree(
        pub,
        tag_ids,
        lambda node, children: _serialize_pdf_node(
            node, children, tag_ids, include_all=include_all
        ),
        include_all_topics=include_all,
    )
    pdf_buffer = generate_pdf(pub, tree, config_type, background_image_path)
    try:
        return pdf_buffer.getvalue()
    finally:
        try:
            pdf_buffer.close()
        except Exception:
            pass


@pubs_bp.route('/<int:pub_id>/export/pdf', methods=['GET'])
@jwt_required()
def export_pdf(pub_id):
    """Export publication as PDF with optional formatting configuration and background image"""
    pub = Publication.query.get_or_404(pub_id)
    # Define config_type early to avoid unbound in except
    config_type = request.args.get('format', 'default')
    
    try:
        current_app.logger.debug(f"DEBUG: export_pdf start pub_id={pub_id}, config_type={config_type}")
        # Get format configuration from query parameter
        
        # Get optional background image path from query parameter
        background_image = request.args.get('background_image')
        background_image_path = None
        
        if background_image:
            # Build path to background image (assumes images are in a backgrounds folder)
            backgrounds_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'backgrounds')
            background_image_path = os.path.join(backgrounds_dir, background_image)
            
            # Security check: ensure the file exists and is an image
            if not (os.path.exists(background_image_path) and 
                   background_image.lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp'))):
                background_image_path = None
        
        # Validate config type
        valid_configs = ['default', 'corporate', 'academic', 'compact', 'organization']
        if config_type not in valid_configs:
            config_type = 'default'

        # Audience tag IDs for topic and snippet filtering
        tag_ids = [t for t in request.args.getlist('tag_ids') if str(t).isdigit()]

        pdf_bytes = _pdf_export_bytes(pub, tag_ids, config_type=config_type,
                                      background_image_path=background_image_path)
        current_app.logger.debug(f"DEBUG: export_pdf generated bytes={len(pdf_bytes)}")

        # Validate PDF signature
        if not pdf_bytes or not pdf_bytes.startswith(b'%PDF'):
            prefix = pdf_bytes[:128] if pdf_bytes else b''
            current_app.logger.debug(f"ERROR: Invalid PDF output. size={0 if not pdf_bytes else len(pdf_bytes)}, prefix={prefix!r}")
            return make_response(jsonify({'error': 'Invalid PDF output'}), 500)

        response = make_response(pdf_bytes)
        response.headers['Content-Type'] = 'application/pdf'
        # Prefer inline display to help browsers render instead of download only
        response.headers['Content-Disposition'] = f'inline; filename="{pub.title}_{config_type}.pdf"'
        response.headers['Content-Length'] = str(len(pdf_bytes))
        return response
        
    except Exception as e:
        # Fallback to error message if PDF generation fails
        error_html = f"""
        <html>
        <head>
            <title>PDF Export Error - {escape(pub.title)}</title>
            <style>
                body {{ font-family: Arial, sans-serif; padding: 20px; }}
                .error {{ background: #f8d7da; border: 1px solid #f5c6cb; padding: 15px; border-radius: 5px; color: #721c24; }}
                .config-info {{ background: #d1ecf1; border: 1px solid #bee5eb; padding: 15px; border-radius: 5px; color: #0c5460; margin: 15px 0; }}
                .button {{ display: inline-block; margin-top: 15px; padding: 10px 20px; background: #00796B; color: white; text-decoration: none; border-radius: 3px; }}
            </style>
        </head>
        <body>
            <div class="error">
                <h2>PDF Export Error</h2>
                <p>Unable to generate PDF for "<strong>{escape(pub.title)}</strong>" with format "<strong>{escape(config_type or 'default')}</strong>".</p>
                <p>Error: {escape(str(e))}</p>
            </div>
            <div class="config-info">
                <h3>Available PDF Formats:</h3>
                <ul>
                    <li><strong>default</strong> - Standard formatting</li>
                    <li><strong>corporate</strong> - Formal business document style</li>
                    <li><strong>academic</strong> - Academic paper formatting</li>
                    <li><strong>compact</strong> - Condensed layout for dense content</li>
                </ul>
                <p>Usage: Add <code>?format=corporate</code> to the URL</p>
                <p>Example: <code>/api/publications/{pub_id}/export/pdf?format=corporate</code></p>
                <a href="/api/publications/{pub_id}/export/mobile-kb" class="button">Export as Mobile Knowledge Base</a>
            </div>
        </body>
        </html>
        """
        
    response = make_response(error_html, 500)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    return response


def _get_public_publication(slug):
    return Publication.query.filter_by(public_slug=slug, is_public=True).first()


@public_docs_bp.route('/<slug>/', methods=['GET'])
def public_document_html(slug):
    """Serve a public publication snapshot as browser-renderable HTML."""
    pub = _get_public_publication(slug)
    if not pub:
        return jsonify({'error': 'Not found'}), 404

    _, tree = _public_export_tree(pub)
    html_content = generate_mobile_kb_html(pub, tree)
    response = make_response(html_content)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    response.headers.pop('Content-Disposition', None)
    response.headers['Content-Security-Policy'] = "sandbox; default-src 'none'; img-src data: http: https:; style-src 'unsafe-inline'; script-src 'none'"
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@public_docs_bp.route('/<slug>/document.pdf', methods=['GET'])
def public_document_pdf(slug):
    """Serve a public publication snapshot as an inline PDF."""
    pub = _get_public_publication(slug)
    if not pub:
        return jsonify({'error': 'Not found'}), 404

    tag_ids = _public_tag_ids()
    include_all = not bool(request.args.getlist('tag_ids'))
    try:
        pdf_bytes = _pdf_export_bytes(pub, tag_ids, include_all=include_all)
    except Exception:
        current_app.logger.exception('Failed to generate public publication PDF')
        return jsonify({'error': 'Internal server error'}), 500

    if not pdf_bytes or not pdf_bytes.startswith(b'%PDF'):
        return jsonify({'error': 'Invalid PDF output'}), 500

    response = make_response(pdf_bytes)
    response.headers['Content-Type'] = 'application/pdf'
    response.headers['Content-Disposition'] = (
        f'inline; filename="{pub.public_slug}.pdf"'
    )
    response.headers['Content-Length'] = str(len(pdf_bytes))
    return response
