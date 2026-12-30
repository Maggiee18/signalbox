"""backup models"""

import sqlalchemy as sa
from alembic import op

revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('apps', sa.Column('backup_model', sa.Text(), nullable=True))
    op.add_column('call_records', sa.Column('switched_from', sa.Text(), nullable=True))
    op.add_column('call_records', sa.Column('switch_reason', sa.Text(), nullable=True))


def downgrade():
    op.drop_column('call_records', 'switch_reason')
    op.drop_column('call_records', 'switched_from')
    op.drop_column('apps', 'backup_model')
