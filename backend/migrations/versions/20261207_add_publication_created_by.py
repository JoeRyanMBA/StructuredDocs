"""Add publication creator ownership.

Revision ID: 20261207_publication_owner
Revises: 20261204_add_user_auth_version, 20261203_user_auth_version
Create Date: 2026-12-07
"""

from alembic import op
import sqlalchemy as sa


revision = '20261207_publication_owner'
down_revision = (
    '20261204_add_user_auth_version',
    '20261203_user_auth_version',
)
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'publications' not in inspector.get_table_names():
        return
    columns = {column['name'] for column in inspector.get_columns('publications')}
    if 'created_by' in columns:
        return
    op.add_column(
        'publications',
        sa.Column('created_by', sa.Integer(), nullable=True),
    )
    try:
        op.create_foreign_key(
            'fk_publications_created_by_users',
            'publications',
            'users',
            ['created_by'],
            ['id'],
            ondelete='SET NULL',
        )
    except Exception:
        pass


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if 'publications' not in inspector.get_table_names():
        return
    columns = {column['name'] for column in inspector.get_columns('publications')}
    if 'created_by' not in columns:
        return
    for constraint in inspector.get_foreign_keys('publications'):
        if 'created_by' in (constraint.get('constrained_columns') or []):
            if constraint.get('name'):
                op.drop_constraint(
                    constraint['name'], 'publications', type_='foreignkey'
                )
    op.drop_column('publications', 'created_by')
