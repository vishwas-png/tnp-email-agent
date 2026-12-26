"""notice_chunk table with pgvector embeddings

Revision ID: b41c7d2f9a10
Revises: e07289f296d2
Create Date: 2026-12-26

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel
from pgvector.sqlalchemy import Vector


revision: str = 'b41c7d2f9a10'
down_revision: Union[str, Sequence[str], None] = 'e07289f296d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        'notice_chunk',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('email_id', sa.Integer(), nullable=False),
        sa.Column('chunk_index', sa.Integer(), nullable=False),
        sa.Column('content', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('embedding', Vector(384), nullable=False),
        sa.Column('model', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.ForeignKeyConstraint(['email_id'], ['email.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        # Also serves as the index for looking up an email's chunks.
        sa.UniqueConstraint('email_id', 'chunk_index'),
    )
    # No vector index on purpose: with a few hundred rows an exact scan is fast and
    # never misses. Add HNSW when there are tens of thousands of chunks.


def downgrade() -> None:
    op.drop_table('notice_chunk')
    # The extension stays: other tables may use it.
