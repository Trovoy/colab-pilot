import json

from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate

import contract as c


def test_artifacts():
    validate(c.spec)
    for name, value in c.artifacts().items():
        assert json.loads((c.ROOT / name).read_text(encoding="utf8")) == value


def check(schema, value):
    Draft202012Validator(
        {"components": c.spec["components"], **schema}, format_checker=FormatChecker()
    ).validate(value)


def test_examples():
    for path, methods in c.paths.items():
        assert path.startswith("/api/v1/")
        for method, op in methods.items():
            if method != "get" and not path.startswith(
                ("/api/v1/auth/session", "/api/v1/auth/passkey")
            ):
                assert any(
                    p["name"] == "Idempotency-Key" and p["required"]
                    for p in op["parameters"]
                )
            for section in [
                op["responses"]["200"],
                op.get("requestBody"),
                *c.errors.values(),
            ]:
                if section:
                    media = section["content"]["application/json"]
                    check(media["schema"], media["example"])
    check(c.ref("Event"), c.artifacts()["examples/event.json"])
