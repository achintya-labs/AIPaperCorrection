"""Procrastinate's job-queue tables (Postgres only; the SQLite test/dev mode polls the domain tables instead)

Applies the schema bundled with the installed procrastinate (pinned to 3.12.x in api/pyproject.toml). Upgrading procrastinate means a
NEW revision that applies its sql/migrations/*.sql, never an edit of this one (tests/test_dispatch.py fails when the pin moves).

Revision ID: 0013
Revises: 0012
"""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

PROCRASTINATE_SCHEMA = "3.12"  # the schema.sql this revision applies


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    from procrastinate.schema import SchemaManager

    # Straight to the driver: the script has several statements and `%` / `:` characters that SQLAlchemy would read as parameters.
    bind.connection.driver_connection.execute(SchemaManager.get_schema())


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    bind.connection.driver_connection.execute(
        """
        DO $$
        DECLARE f record;
        BEGIN
            FOR f IN SELECT p.oid::regprocedure AS sig FROM pg_proc p
                      WHERE p.proname LIKE 'procrastinate\\_%' AND pg_function_is_visible(p.oid)
            LOOP
                EXECUTE 'DROP FUNCTION IF EXISTS ' || f.sig || ' CASCADE';
            END LOOP;
        END $$;
        DROP TABLE IF EXISTS procrastinate_events, procrastinate_periodic_defers, procrastinate_jobs, procrastinate_workers CASCADE;
        DROP TYPE IF EXISTS procrastinate_job_to_defer_v2, procrastinate_job_event_type, procrastinate_job_status, procrastinate_lock_mode CASCADE;
        """
    )
