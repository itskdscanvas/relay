from alembic import command

from tests.integration.conftest import alembic_config


def test_migrations_go_down_and_up_again() -> None:
    config = alembic_config()
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_models_and_migrations_agree() -> None:
    command.check(alembic_config())
