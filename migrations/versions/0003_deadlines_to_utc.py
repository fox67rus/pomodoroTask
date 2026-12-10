"""shift form deadlines to real UTC

Revision ID: 0003_deadlines_to_utc
Revises: 0002_api_tokens
Create Date: 2026-12-10

Deadlines entered through the form were naive Moscow wall times stored in a
UTC database, so each value is 3 hours ahead of the real instant. Moscow has
had no daylight-saving transition since 2014, so the shift is constant.
Run this before the new app serves traffic: rows written as real UTC must
not be shifted again.
"""
from alembic import op

revision = "0003_deadlines_to_utc"
down_revision = "0002_api_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    _shift(hours=-3)


def downgrade() -> None:
    _shift(hours=3)


def _shift(*, hours: int) -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute(
            "UPDATE tasks SET deadline = deadline "
            f"+ interval '{hours} hours' WHERE deadline IS NOT NULL"
        )
        return
    sign = "+" if hours >= 0 else ""
    op.execute(
        "UPDATE tasks SET deadline = datetime(deadline, "
        f"'{sign}{hours} hours') WHERE deadline IS NOT NULL"
    )
