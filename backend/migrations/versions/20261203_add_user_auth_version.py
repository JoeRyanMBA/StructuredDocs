"""Revoke existing JWTs when an account is deactivated."""

from alembic import op
import sqlalchemy as sa

revision = '20261203_user_auth_version'
down_revision = '20261202_public_publication_hosting'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if 'users' in inspector.get_table_names() and 'auth_version' not in {
        column['name'] for column in inspector.get_columns('users')
    }:
        op.add_column('users', sa.Column('auth_version', sa.Integer(), nullable=False, server_default='0'))


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if 'users' in inspector.get_table_names() and 'auth_version' in {
        column['name'] for column in inspector.get_columns('users')
    }:
        op.drop_column('users', 'auth_version')
