"""Atomic commands reuse the same permission and business rules as single saves."""
from typing import Literal

from fastapi import HTTPException
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .collaboration import finish_shop_mutations
from .security import assert_master_data_write
from .routers import conditions, issues, nodes


class Operation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["node_create", "node_update", "node_delete", "condition_create",
                    "condition_update", "issue_create", "issue_update"]
    key: str | None = None
    body: dict


class ShopCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operations: list[Operation] = Field(min_length=1, max_length=200)


class NodeDelete(BaseModel):
    version: int
    layer: str


HANDLERS = {
    "node_create": (nodes.NodeCreate, nodes.insert_node),
    "node_update": (nodes.NodePatch, nodes.mutate_node),
    "condition_create": (conditions.CondCreate, conditions.insert_condition),
    "condition_update": (conditions.CondPatch, conditions.mutate_condition),
    "issue_create": (issues.IssueCreate, issues.insert_issue),
    "issue_update": (issues.IssuePatch, issues.mutate_issue),
    "node_delete": (NodeDelete, nodes.remove_node),
}


def apply_shop_command(db, user, uid, command, request):
    parsed = []
    for index, operation in enumerate(command.operations):
        assert_master_data_write(user, operation.body)
        schema, handler = HANDLERS[operation.action]
        unknown = set(operation.body) - set(schema.model_fields)
        if unknown:
            raise HTTPException(422, detail={"code": "UNKNOWN_FIELDS", "message": "Unsupported command fields",
                                             "details": sorted(unknown)})
        if not operation.action.endswith("_create") and not operation.key:
            raise HTTPException(422, detail={"code": "RECORD_REQUIRED", "message": "Command record key is required"})
        try:
            body = schema.model_validate(operation.body)
        except ValidationError as exc:
            errors = [{**error, "loc": ("body", "operations", index, "body", *error["loc"])}
                      for error in exc.errors()]
            raise RequestValidationError(errors) from exc
        parsed.append((operation, body, handler))
    results = []
    for operation, body, handler in parsed:
        if operation.action == "node_delete":
            result = handler(uid, operation.key, body.version, body.layer, request, user, db)
        elif operation.action.endswith("_create"):
            result = handler(uid, body, request, user, db)
        else:
            result = handler(uid, operation.key, body, request, user, db)
        db.flush()
        results.append(result)
    finish_shop_mutations(db, user, [uid])
    return {"results": results}
