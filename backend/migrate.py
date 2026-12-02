import argparse
import os
from pathlib import Path

from alembic import command
from alembic.config import Config

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument("action", choices=["upgrade"])
    args = parser.parse_args()
    target = Path(args.database).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    os.environ["GIP_PLUGIN_DATABASE"] = str(target)
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
