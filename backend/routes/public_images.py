"""
Serve public image paths under /images/imports/<id>/<filename> from backend storage.
This avoids 404s when frontend static host doesn't have post-import files.
"""

import os
import re
from flask import Blueprint, current_app, send_from_directory, abort
from pathlib import Path
from ..utils.url_security import is_public_http_url

public_images_bp = Blueprint('public_images', __name__, url_prefix='/images')

@public_images_bp.route('/imports/<int:doc_id>/<path:filename>', methods=['GET'])
def serve_import_image(doc_id: int, filename: str):
    """Serve an imported image from local storage or redirect to its remote public URL."""
    try:
        # Prevent directory traversal attacks
        if '..' in filename or filename.startswith('/'):
            current_app.logger.warning("Attempted directory traversal on image route")
            abort(400)
        
        current_app.logger.debug("Image request for import document %s", doc_id)

        # Check if this image is in the database with a remote public URL
        from backend.models import ImportImage
        from flask import redirect
        
        db_image = ImportImage.query.filter_by(
            document_id=doc_id,
            filename=filename
        ).first()
        
        if db_image and db_image.public_url:
            # If public_url is a full remote URL, redirect to it
            if is_public_http_url(db_image.public_url):
                current_app.logger.info("Redirecting image to configured public URL")
                return redirect(db_image.public_url, code=302)
        
        # Otherwise, try to serve from local storage
        # Backend storage candidates (configured root first, then repo-local writable fallback)
        configured_root = (os.environ.get('IMAGE_STORAGE_ROOT') or '').strip()
        from backend.utils.storage import resolve_local_storage_root
        backend_roots = []
        if configured_root:
            backend_roots.append(Path(configured_root))
        backend_roots.append(Path(resolve_local_storage_root()))
        backend_roots.append(Path('/app/data/images'))
        backend_roots.append(Path(current_app.root_path) / 'static' / 'images')

        checked_backend_paths = []
        for backend_root in backend_roots:
            backend_dir = backend_root / 'imports' / str(doc_id)
            backend_file = backend_dir / filename
            checked_backend_paths.append(str(backend_file))

            current_app.logger.debug("Checking configured backend image storage")

            if backend_file.exists() and backend_file.is_file():
                file_size = backend_file.stat().st_size
                current_app.logger.debug(f"   ✅ Serving from backend ({file_size} bytes)")
                return send_from_directory(str(backend_dir), filename)

        # Frontend public fallback (secondary)
        public_dir = Path(current_app.root_path).parent / 'frontend' / 'public' / 'images' / 'imports' / str(doc_id)
        public_file = public_dir / filename
        
        current_app.logger.debug("Checking frontend image storage")
        
        if public_file.exists() and public_file.is_file():
            file_size = public_file.stat().st_size
            current_app.logger.debug(f"   ✅ Serving from frontend ({file_size} bytes)")
            return send_from_directory(str(public_dir), filename)

        # Not found - log detailed debugging info
        current_app.logger.warning("Image not found for import document %s", doc_id)
        current_app.logger.warning("Image was absent from configured storage roots")

        # Check if any backend import directory exists
        existing_dirs = []
        for backend_root in backend_roots:
            backend_dir = backend_root / 'imports' / str(doc_id)
            if backend_dir.exists():
                existing_dirs.append(str(backend_dir))
                files_in_dir = list(backend_dir.glob('*'))
                current_app.logger.warning(
                    "Backend import directory exists with %s files", len(files_in_dir)
                )

        if not existing_dirs:
            current_app.logger.warning(f"   Backend dir doesn't exist in any root for doc {doc_id}")
        
        abort(404)
        
    except (ValueError, OSError):
        current_app.logger.error("Error serving import image")
        abort(404)
