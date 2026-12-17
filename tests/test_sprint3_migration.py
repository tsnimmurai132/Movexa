"""Populated Sprint 2 upgrade preservation and data-safe downgrade behavior."""

import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import MetaData, create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError


@pytest.fixture
def legacy_database(tmp_path):
    project = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{(tmp_path / 'sprint3-migration.db').as_posix()}"
    environment = {
        **os.environ,
        "DATABASE_URL": url,
        "SECRET_KEY": "sprint3-migration-test-key-with-at-least-32-bytes",
    }

    def migrate(*arguments, success=True):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *arguments],
            cwd=project,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        if success:
            assert result.returncode == 0, result.stdout + result.stderr
        else:
            assert result.returncode != 0
        return result

    migrate("upgrade", "94e2c17ab603")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    metadata = MetaData()
    metadata.reflect(engine)
    with engine.begin() as connection:
        connection.execute(
            metadata.tables["branches"]
            .insert()
            .values(
                branch_id=1,
                name="Legacy Hub",
                location="Dubai",
                created_at=datetime(2026, 1, 1),
            )
        )
        connection.execute(
            metadata.tables["users"]
            .insert()
            .values(
                user_id=1,
                full_name="Existing Customer",
                email="existing@example.com",
                phone="12345678",
                password_hash="preserved-hash",
                role="CUSTOMER",
                created_at=datetime(2026, 1, 1),
            )
        )
        connection.execute(
            metadata.tables["shipments"]
            .insert()
            .values(
                shipment_id=1,
                tracking_id="MVX-LEGACY",
                customer_id=1,
                sender_name="Sender",
                sender_phone="12345678",
                receiver_name="Receiver",
                receiver_phone="87654321",
                pickup_address="Old pickup",
                delivery_address="Old delivery",
                origin_region="Dubai",
                destination_region="Dubai",
                weight_kg=2,
                shipment_type="STANDARD",
                cost=30,
                currency="AED",
                current_status="IN_TRANSIT",
                payment_state="PAID",
                version_id=7,
            )
        )
        connection.execute(
            metadata.tables["status_logs"]
            .insert()
            .values(
                log_id=1,
                shipment_id=1,
                old_status="CREATED",
                new_status="PICKED_UP",
                changed_by=1,
                event="EDITED",
            )
        )
        connection.execute(
            metadata.tables["payment_transactions"]
            .insert()
            .values(
                payment_id=1,
                shipment_id=1,
                amount=30,
                currency="AED",
                status="SUCCESS",
                reference="LEGACY-PAYMENT",
            )
        )
    try:
        yield engine, metadata, migrate
    finally:
        engine.dispose()


def test_sprint3_upgrade_preserves_populated_sprint2_and_downgrade_roundtrip(
    legacy_database,
):
    engine, old_metadata, migrate = legacy_database
    with engine.connect() as connection:
        before = {
            name: connection.execute(select(table)).all()
            for name, table in old_metadata.tables.items()
        }
    migrate("upgrade", "head")
    migrate("check")
    with engine.connect() as connection:
        for name, table in old_metadata.tables.items():
            if name != "alembic_version":
                assert connection.execute(select(table)).all() == before[name]
        assert connection.execute(
            text("SELECT region, is_active FROM branches")
        ).one() == ("", 1)
        assert connection.execute(
            text(
                "SELECT current_branch_id, assigned_driver_id, version_id FROM shipments"
            )
        ).one() == (None, None, 7)
        assert connection.scalar(text("SELECT note FROM status_logs")) is None
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    assert {item["name"] for item in inspect(engine).get_indexes("shipments")} >= {
        "ix_shipments_current_branch_id",
        "ix_shipments_assigned_driver_id",
    }
    for status in ("RECEIVED_AT_BRANCH", "OUT_FOR_DELIVERY", "RETURNED"):
        with engine.begin() as connection:
            connection.execute(
                text("UPDATE shipments SET current_status=:status"), {"status": status}
            )
            connection.execute(
                text("UPDATE status_logs SET old_status=:status, new_status=:status"),
                {"status": status},
            )
    for invalid in (
        "UPDATE shipments SET current_status='UNKNOWN'",
        "UPDATE status_logs SET new_status='UNKNOWN'",
        "UPDATE status_logs SET old_status='UNKNOWN'",
        "UPDATE status_logs SET event='UNKNOWN'",
        "UPDATE shipments SET current_branch_id=999999",
        "UPDATE shipments SET assigned_driver_id=999999",
    ):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(text(invalid))
    with engine.begin() as connection:
        connection.execute(text("UPDATE shipments SET current_status='IN_TRANSIT'"))
        connection.execute(
            text("UPDATE status_logs SET old_status='CREATED', new_status='PICKED_UP'")
        )
    migrate("downgrade", "94e2c17ab603")
    assert "region" not in {
        item["name"] for item in inspect(engine).get_columns("branches")
    }
    assert "current_branch_id" not in {
        item["name"] for item in inspect(engine).get_columns("shipments")
    }
    with engine.connect() as connection:
        for name, table in old_metadata.tables.items():
            assert connection.execute(select(table)).all() == before[name]
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    migrate("upgrade", "head")
    migrate("check")


@pytest.mark.parametrize("new_data", ["shipment", "history"])
def test_downgrade_refuses_incompatible_data_before_altering_schema(
    legacy_database, new_data
):
    engine, _metadata, migrate = legacy_database
    migrate("upgrade", "head")
    with engine.begin() as connection:
        statement = (
            "UPDATE shipments SET current_status='RECEIVED_AT_BRANCH'"
            if new_data == "shipment"
            else "UPDATE status_logs SET event='TRANSFERRED'"
        )
        connection.execute(text(statement))
    result = migrate("downgrade", "94e2c17ab603", success=False)
    assert "Sprint 3 shipment statuses or history would be lost" in result.stderr
    assert "note" in {
        item["name"] for item in inspect(engine).get_columns("status_logs")
    }
    assert "is_active" in {
        item["name"] for item in inspect(engine).get_columns("branches")
    }
    with engine.connect() as connection:
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "c7a32e19d804"
        )
    migrate("check")


def test_postgres_upgrade_sql_replaces_checks_and_widens_enum_columns():
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "94e2c17ab603:head", "--sql"],
        cwd=project,
        env={
            **os.environ,
            "DATABASE_URL": "postgresql+psycopg://unused:unused@localhost/unused",
            "SECRET_KEY": "sprint3-postgres-sql-test-key-with-at-least-32-bytes",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    sql = result.stdout
    for table, column, constraint, length in (
        ("shipments", "current_status", "shipment_status", 18),
        ("status_logs", "old_status", "status_log_old_status", 18),
        ("status_logs", "new_status", "status_log_new_status", 18),
        ("status_logs", "event", "shipment_event", 15),
    ):
        drop = f"ALTER TABLE {table} DROP CONSTRAINT {constraint}"
        alter = f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR({length})"
        add = f"ALTER TABLE {table} ADD CONSTRAINT {constraint} CHECK"
        assert sql.index(drop) < sql.index(alter) < sql.index(add)
    assert "FOREIGN KEY(current_branch_id) REFERENCES branches (branch_id)" in sql
    assert "FOREIGN KEY(assigned_driver_id) REFERENCES users (user_id)" in sql
    assert "DROP TABLE" not in sql
    assert "ADD COLUMN version_id" not in sql
    assert "ADD COLUMN updated_at" not in sql
