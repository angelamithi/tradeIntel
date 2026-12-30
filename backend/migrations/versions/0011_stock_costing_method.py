"""Each organisation chooses how stock is costed (ADR-0007)"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("stock_costing", sa.String(), server_default="fifo", nullable=False))
    op.create_check_constraint(
        op.f("ck_tenants_stock_costing"), "tenants", "stock_costing IN ('fifo', 'weighted_average')"
    )
    op.execute("GRANT UPDATE (stock_costing) ON tenants TO ti_app")


def downgrade() -> None:
    op.drop_column("tenants", "stock_costing")
