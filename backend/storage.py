import hashlib
import json
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from math import ceil
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from pydantic import BaseModel
from sqlalchemy import URL, create_engine, event, text

from models import Event, Log, Settings


def now():
    return datetime.now(UTC)


class Problem(Exception):
    def __init__(self, code="conflict", status=409):
        self.code = code
        self.status = status


class Database:
    def __init__(self, path):
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            URL.create("sqlite", database=str(path)),
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def configure(db, _):
            db.execute("PRAGMA busy_timeout=5000")
            db.execute("PRAGMA foreign_keys=ON")

        with self.engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL")
            cfg = Config()
            cfg.set_main_option(
                "script_location", str(Path(__file__).parent / "migrations")
            )
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")

    @contextmanager
    def transaction(self, write=False, request_id=None):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
            yield Store(conn, request_id)

    def reserve(self, request, data):
        # Bind the key before OAuth consumes a code. Never store the authorization URL.
        return self.mutate(request, data, None)

    def replay(self, request, data):
        key = request.headers["idempotency-key"]
        payload = json.dumps(
            [
                request.method,
                request.url.path,
                data.model_dump(mode="json") if data else None,
            ],
            sort_keys=True,
        )
        digest = hashlib.sha256(payload.encode()).hexdigest()
        with self.transaction() as store:
            row = store.sql(
                "SELECT digest,response,expires FROM receipts WHERE key=:key", key=key
            ).first()
            if not row or row.expires <= int(time.time()):
                return None
            if row.digest != digest or row.response == "null":
                raise Problem("idempotency_conflict")
            return json.loads(row.response)

    def mutate(self, request, data, operation, *, finalize=False):
        key = request.headers["idempotency-key"]
        payload = json.dumps(
            [
                request.method,
                request.url.path,
                data.model_dump(mode="json") if data else None,
            ],
            sort_keys=True,
        )
        digest = hashlib.sha256(payload.encode()).hexdigest()
        with self.transaction(True, request.state.request_id) as store:
            timestamp = int(time.time())
            store.sql("DELETE FROM receipts WHERE expires<=:t", t=timestamp)
            row = store.sql(
                "SELECT digest,response FROM receipts WHERE key=:key", key=key
            ).first()
            if row:
                if row.digest != digest:
                    raise Problem("idempotency_conflict")
                if row.response != "null":
                    return json.loads(row.response)
                if not finalize:
                    raise Problem("idempotency_conflict")
                store.sql("DELETE FROM receipts WHERE key=:key", key=key)
            elif finalize:
                raise Problem("idempotency_conflict")
            response = operation(store) if operation else None
            store.sql(
                "INSERT INTO receipts VALUES(:key,:digest,:expires,:response)",
                key=key,
                digest=digest,
                expires=timestamp + 86400,
                response=response.model_dump_json() if response else "null",
            )
            return response


class Cooldown(BaseModel):
    id: str
    until: datetime


class Store:
    def __init__(self, conn, request_id):
        self.conn = conn
        self.request_id = request_id

    def sql(self, query, **kwargs):
        return self.conn.execute(text(query), kwargs)

    def get(self, model, id, required=True):
        raw = self.sql(
            "SELECT payload FROM records WHERE kind=:kind AND id=:id",
            kind=model.__name__,
            id=id,
        ).scalar()
        if raw:
            return model.model_validate_json(raw)
        if required:
            raise Problem("not_found", 404)

    def defer(self, id, seconds):
        try:
            until = now() + timedelta(seconds=max(1, seconds))
        except OverflowError:
            until = datetime.max.replace(tzinfo=UTC)
        old = self.get(Cooldown, id, False)
        if not old or until > old.until:
            self.save(Cooldown(id=id, until=until))

    def retry_at(self, id):
        item = self.get(Cooldown, id, False)
        if item and item.until > now():
            return item.until

    def check_throttle(self, id):
        until = self.retry_at(id)
        if until:
            problem = Problem("rate_limited", 429)
            problem.retry_after = str(max(1, ceil((until - now()).total_seconds())))
            raise problem

    def settings(self):
        return self.get(Settings, "settings", False) or Settings()

    def active(self, model):
        raw = self.sql(
            "SELECT payload FROM records WHERE kind=:kind AND slot=1",
            kind=model.__name__,
        ).scalar()
        return model.model_validate_json(raw) if raw else None

    def all(self, model):
        return [
            model.model_validate_json(raw)
            for raw in self.sql(
                "SELECT payload FROM records WHERE kind=:kind ORDER BY rowid DESC",
                kind=model.__name__,
            ).scalars()
        ]

    def save(self, obj, active=False):
        self.sql(
            """INSERT INTO records(kind,id,slot,payload) VALUES(:kind,:id,:slot,:payload)
            ON CONFLICT(kind,id) DO UPDATE SET slot=excluded.slot,payload=excluded.payload""",
            kind=type(obj).__name__,
            id=getattr(obj, "id", "settings"),
            slot=1 if active else None,
            payload=obj.model_dump_json(),
        )
        return obj

    def emit(self, name, id=None, log=None):
        data = dict(
            type=name, at=now(), resource_id=id, request_id=self.request_id, log=log
        )
        item = Event(sequence=1, **data)
        seq = self.sql(
            "INSERT INTO events(payload) VALUES(:payload)",
            payload=item.model_dump_json(exclude={"sequence"}),
        ).lastrowid
        if seq % 100 == 0:
            self.sql(
                "DELETE FROM records WHERE kind='Log' AND rowid < (SELECT rowid FROM records WHERE kind='Log' ORDER BY rowid DESC LIMIT 1 OFFSET 9999)"
            )
            self.sql("DELETE FROM events WHERE sequence<=:cut", cut=seq - 2000)

    def transition(self, obj, name, active, message=None):
        self.save(obj, active)
        self.emit(name, obj.id)
        error = getattr(obj, "error", None)
        log = Log(
            id=uuid4().hex,
            resource_id=obj.id,
            at=now(),
            level="warning" if error else "info",
            message=message or obj.status,
            gpu=getattr(obj, "current_gpu", None) or getattr(obj, "gpu", None),
            code=error,
        )
        self.save(log)
        self.emit("log.created", obj.id, log)
        return obj
