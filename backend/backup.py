"""Create a consistent SQLite snapshot or restore into a new file."""

import argparse
import sqlite3
from contextlib import closing
from pathlib import Path


def snapshot(source: Path, destination: Path):
    source = source.resolve(strict=True)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src:
        if src.execute("SELECT version_num FROM alembic_version").fetchone() != (
            "001",
        ):
            raise ValueError("Unknown migration revision")
        with destination.open("xb"):
            pass
        try:
            destination.chmod(0o600)
            with closing(sqlite3.connect(destination)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("Snapshot integrity check failed")
                if dst.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("Foreign key check failed")
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    snapshot(args.source, args.destination)
