"""The OpenAPI document, plus every bus topic's payload model (ARCHITECTURE 13.4).

The websocket hub sends bus events; their payloads are pydantic models like the REST bodies. Adding them to
`components.schemas` (and the topic → model map as `x-topics`) lets `scripts/gen_types.py` generate TypeScript for
both from one document.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

REF = "#/components/schemas/{model}"


def topic_schemas(topics: dict[str, type[BaseModel]]) -> tuple[dict[str, Any], dict[str, str]]:
    """The JSON schemas of the topic payload models (with their dependencies) and the topic → model name map."""
    models = sorted(set(topics.values()), key=lambda m: m.__name__)
    names: dict[str, type[BaseModel]] = {}
    for m in models:
        other = names.setdefault(m.__name__, m)
        if other is not m:
            raise ValueError(f"two topic payload models are named {m.__name__}: {other.__module__}, {m.__module__}")
    _, top = models_json_schema([(m, "serialization") for m in models], ref_template=REF)
    return dict(top.get("$defs", {})), {t: m.__name__ for t, m in sorted(topics.items())}


def _shape(schema: Any) -> Any:
    """A schema without `default` annotations (FastAPI leaves out `null` defaults, pydantic doesn't)."""
    if isinstance(schema, dict):
        return {k: _shape(v) for k, v in schema.items() if k != "default"}  # pyright: ignore[reportUnknownVariableType]
    if isinstance(schema, list):
        return [_shape(v) for v in schema]  # pyright: ignore[reportUnknownVariableType]
    return schema


def install_openapi(app: FastAPI) -> None:
    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        doc = get_openapi(title=app.title, version=app.version, routes=app.routes)
        svc = getattr(app.state, "services", None)
        if svc is not None:
            defs, names = topic_schemas(dict(svc.bus.topics))
            schemas = doc.setdefault("components", {}).setdefault("schemas", {})
            for name, schema in defs.items():
                if name in schemas and _shape(schemas[name]) != _shape(schema):
                    raise ValueError(f"the schema {name} means two different models (rename one)")
                schemas.setdefault(name, schema)
            doc["x-topics"] = names
        app.openapi_schema = doc
        return doc

    app.openapi = openapi  # type: ignore[method-assign]


__all__ = ["install_openapi", "topic_schemas"]
