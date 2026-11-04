# Creates the schema, or upgrades it to the latest Alembic migration.
# Same as running `alembic upgrade head` from the project root.
from alembic import command
from alembic.config import Config

if __name__ == "__main__":
    command.upgrade(Config("alembic.ini"), "head")
