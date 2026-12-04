"""Add per-user JWT revocation version.

Revision ID: 20261204_add_user_auth_version
Revises: 20261202_public_publication_hosting
Create Date: 2026-12-04
"""

from alembic import op
import sqlalchemy as sa


revision = '20261204_add_user_auth_version'
down_revision = '20261202_public_publication_hosting'
branch_labels = None
depends_on = None


def upgrade():
    columns = {
        column['name']
        for column in sa.inspect(op.get_bind()).get_columns('users')
    }
    if 'auth_version' not in columns:
        op.add_column(
            'users',
            sa.Column(
                'auth_version',
                sa.Integer(),
                nullable=False,
                server_default='0',
            ),
        )


def downgrade():
    columns = {
        column['name']
        for column in sa.inspect(op.get_bind()).get_columns('users')
    }
    if 'auth_version' in columns:
        op.drop_column('users', 'auth_version')
