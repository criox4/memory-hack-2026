"""Initial schema.

Revision ID: 0001
"""
from alembic import op

from models import Base

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # ponytail: built from the models while the schema is still moving; freeze into explicit ops later.
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
