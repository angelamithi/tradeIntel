"""People added by hand: a temporary password on the screen instead of a link by email"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("invitations", sa.Column("by_hand", sa.Boolean(), server_default="false", nullable=False))


def downgrade() -> None:
    op.drop_column("invitations", "by_hand")
