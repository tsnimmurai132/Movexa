"""Upgrade/downgrade and database-enforced Sprint 2 invariants."""

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import MetaData, create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError


def test_sprint2_migration_preserves_accounts_and_enforces_payment_uniqueness(tmp_path):
    project = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{(tmp_path / 'sprint2-migration.db').as_posix()}"
    environment = {
        **os.environ,
        "DATABASE_URL": url,
        "SECRET_KEY": "migration-test-only-secret-key-with-at-least-32-bytes",
    }

    def migrate(*arguments):
        result = subprocess.run(
            [sys.executable, "-m", "alembic", *arguments],
            cwd=project,
            env=environment,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    migrate("upgrade", "1b7d26c98a40")
    engine = create_engine(url)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (user_id, full_name, email, phone, password_hash, role, created_at) "
                    "VALUES (1, 'Existing Customer', 'existing@example.com', '12345678', "
                    "'existing-hash', 'CUSTOMER', '2026-01-01 00:00:00')"
                )
            )
        migrate("upgrade", "head")
        inspector = inspect(engine)
        assert {"shipments", "status_logs", "payment_transactions"} <= set(
            inspector.get_table_names()
        )
        payment_indexes = {
            item["name"]: item for item in inspector.get_indexes("payment_transactions")
        }
        assert payment_indexes["uq_payment_success_per_shipment"]["unique"]
        assert "SUCCESS" in str(
            payment_indexes["uq_payment_success_per_shipment"]["dialect_options"][
                "sqlite_where"
            ]
        )
        assert {
            item["name"] for item in inspector.get_unique_constraints("shipments")
        } >= {"uq_shipments_tracking_id"}
        assert {
            item["name"]
            for item in inspector.get_unique_constraints("payment_transactions")
        } >= {"uq_payment_transactions_reference"}
        assert {
            item["name"] for item in inspector.get_check_constraints("shipments")
        } >= {"ck_shipments_weight_kg", "ck_shipments_cost_positive"}
        metadata = MetaData()
        metadata.reflect(engine)
        shipments = metadata.tables["shipments"]
        payments = metadata.tables["payment_transactions"]
        logs = metadata.tables["status_logs"]
        shipment_fields = {
            "shipment_id": 1,
            "tracking_id": "MVX-MIGRATION-1",
            "customer_id": 1,
            "sender_name": "Sender",
            "sender_phone": "+971501234567",
            "receiver_name": "Receiver",
            "receiver_phone": "+971509876543",
            "pickup_address": "Dubai Marina",
            "delivery_address": "Business Bay",
            "origin_region": "Dubai",
            "destination_region": "Dubai",
            "weight_kg": Decimal(2),
            "shipment_type": "STANDARD",
            "cost": Decimal("30.00"),
            "currency": "AED",
        }
        with engine.begin() as connection:
            connection.execute(shipments.insert().values(**shipment_fields))
            connection.execute(
                logs.insert().values(
                    shipment_id=1,
                    old_status=None,
                    new_status="CREATED",
                    changed_by=1,
                    event="CREATED",
                )
            )
            for number, status in enumerate(("FAILED", "FAILED", "SUCCESS"), 1):
                connection.execute(
                    payments.insert().values(
                        shipment_id=1,
                        amount=Decimal("30.00"),
                        currency="AED",
                        status=status,
                        reference=f"MOCK-MIGRATION-{number}",
                    )
                )

        invalid_shipments = [
            {"shipment_id": 2},  # Duplicate tracking ID.
            {"shipment_id": 2, "tracking_id": "INVALID-WEIGHT", "weight_kg": 0},
            {"shipment_id": 2, "tracking_id": "INVALID-COST", "cost": 0},
            {
                "shipment_id": 2,
                "tracking_id": "MISSING-CUSTOMER",
                "customer_id": 999999,
            },
            {
                "shipment_id": 2,
                "tracking_id": "INVALID-STATUS",
                "current_status": "UNKNOWN",
            },
        ]
        for changes in invalid_shipments:
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(
                    shipments.insert().values(**{**shipment_fields, **changes})
                )
        invalid_payments = [
            {"status": "SUCCESS", "reference": "DUPLICATE-SUCCESS"},
            {"status": "FAILED", "reference": "MOCK-MIGRATION-1"},
            {"status": "FAILED", "reference": "INVALID-AMOUNT", "amount": 0},
            {
                "status": "FAILED",
                "reference": "MISSING-SHIPMENT",
                "shipment_id": 999999,
            },
        ]
        for changes in invalid_payments:
            fields = {
                "shipment_id": 1,
                "amount": Decimal("30.00"),
                "currency": "AED",
                **changes,
            }
            with pytest.raises(IntegrityError), engine.begin() as connection:
                connection.execute(payments.insert().values(**fields))
        with engine.connect() as connection:
            assert connection.execute(select(payments.c.status)).scalars().all() == [
                "FAILED",
                "FAILED",
                "SUCCESS",
            ]
            assert (
                connection.scalar(text("SELECT status FROM users WHERE user_id = 1"))
                == "ACTIVE"
            )

        migrate("check")
        migrate("downgrade", "1b7d26c98a40")
        assert not {"shipments", "status_logs", "payment_transactions"} & set(
            inspect(engine).get_table_names()
        )
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT email, status FROM users")
            ).one() == ("existing@example.com", "ACTIVE")
        migrate("upgrade", "head")
    finally:
        engine.dispose()
