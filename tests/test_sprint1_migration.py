import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect, text


def test_upgrade_preserves_accounts_and_downgrade_removes_only_new_schema(tmp_path):
    project = Path(__file__).resolve().parents[1]
    url = f"sqlite+pysqlite:///{(tmp_path / 'migration.db').as_posix()}"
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
        assert result.returncode == 0, result.stderr

    migrate("upgrade", "faa01d36d76b")
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO users (full_name, email, phone, password_hash, role, created_at) "
                    "VALUES ('Existing Customer', 'existing@example.com', '12345678', "
                    "'existing-hash', 'CUSTOMER', '2026-01-01 00:00:00')"
                )
            )
        migrate("upgrade", "head")
        columns = {column["name"] for column in inspect(engine).get_columns("users")}
        assert {
            "status",
            "access_level",
            "department",
            "license_number",
            "address",
        } <= columns
        with engine.connect() as connection:
            account = connection.execute(text("SELECT email, status FROM users")).one()
            assert tuple(account) == ("existing@example.com", "ACTIVE")
        constraints = inspect(engine).get_check_constraints("users")
        assert any(item["name"] == "ck_users_staff_branch" for item in constraints)
        migrate("downgrade", "faa01d36d76b")
        columns = {column["name"] for column in inspect(engine).get_columns("users")}
        assert "status" not in columns and "license_number" not in columns
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT email FROM users"))
                == "existing@example.com"
            )
    finally:
        engine.dispose()
