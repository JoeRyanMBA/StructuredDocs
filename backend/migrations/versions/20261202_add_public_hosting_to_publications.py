"""Add opt-in public hosting fields to publications.

Revision ID: 20261202_public_publication_hosting
Revises: 20261112_remove_variable_scope
Create Date: 2026-12-02
"""

from alembic import op
import sqlalchemy as sa


revision = '20261202_public_publication_hosting'
down_revision = '20261112_remove_variable_scope'
branch_labels = None
depends_on = None


def _columns():
    inspector = sa.inspect(op.get_bind())
    if 'publications' not in inspector.get_table_names():
        return None, set()
    return inspector, {
        column['name'] for column in inspector.get_columns('publications')
    }


def upgrade():
    _, columns = _columns()
    if not columns:
        return

    if 'is_public' not in columns:
        op.add_column(
            'publications',
            sa.Column(
                'is_public',
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if 'public_slug' not in columns:
        op.add_column(
            'publications',
            sa.Column('public_slug', sa.String(length=200), nullable=True),
        )

    inspector = sa.inspect(op.get_bind())
    existing_unique_indexes = {
        tuple(index.get('column_names') or ())
        for index in inspector.get_indexes('publications')
        if index.get('unique')
    }
    if ('public_slug',) not in existing_unique_indexes:
        op.create_index(
            'uq_publications_public_slug',
            'publications',
            ['public_slug'],
            unique=True,
        )


def downgrade():
    _, columns = _columns()
    if not columns:
        return

    inspector = sa.inspect(op.get_bind())
    index_names = {
        index['name'] for index in inspector.get_indexes('publications')
    }
    if 'uq_publications_public_slug' in index_names:
        op.drop_index('uq_publications_public_slug', table_name='publications')

    if 'public_slug' in columns:
        op.drop_column('publications', 'public_slug')
    if 'is_public' in columns:
        op.drop_column('publications', 'is_public')
