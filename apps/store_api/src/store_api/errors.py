"""Every API error in the store's format: {"error": {"code": "...", "message": "..."}}.

That includes what FastAPI and Starlette would otherwise answer in their own shapes: validation
errors (422), unknown routes and methods (404, 405) and unhandled exceptions (500). One shape
means one error path in every client, the web app and the simulator alike.
"""

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail


class FieldError(BaseModel):
    # Dotted path inside the request body ("password", "items.0.quantity"); "body" when the body
    # as a whole is wrong (missing, not JSON). Other locations keep their prefix ("query.page").
    field: str
    message: str


class ValidationErrorDetail(ErrorDetail):
    fields: list[FieldError]


class ValidationErrorResponse(BaseModel):
    error: ValidationErrorDetail


class ApiError(Exception):
    def __init__(
        self, status_code: int, code: str, message: str, headers: dict[str, str] | None = None
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


_HTTP_ERRORS = {
    404: ("not_found", "Not found."),
    405: ("method_not_allowed", "Method not allowed."),
}


def _error(status_code: int, code: str, message: str, **kwargs: Any) -> JSONResponse:
    body = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(body.model_dump(), status_code=status_code, **kwargs)


def _field(location: tuple[int | str, ...]) -> str:
    parts = [str(part) for part in location]
    if parts[:1] == ["body"]:
        parts = parts[1:]
    return ".".join(parts) or "body"


def validation_error_response(exc: RequestValidationError) -> ValidationErrorResponse:
    fields = []
    for error in exc.errors():
        # Malformed JSON: the location is a character offset into the body, not a field.
        location = ("body",) if error["type"] == "json_invalid" else error["loc"]
        # Only where and what. FastAPI's default also returns `input` (the submitted value),
        # which would send a rejected password straight back in the response.
        fields.append(FieldError(field=_field(location), message=error["msg"]))
    return ValidationErrorResponse(
        error=ValidationErrorDetail(
            code="validation_failed", message="Some fields are invalid.", fields=fields
        )
    )


def _use_store_validation_errors(schema: dict[str, Any]) -> None:
    """Document our 422 shape instead of FastAPI's HTTPValidationError, on exactly the
    operations where FastAPI decided a 422 can happen."""
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    if "HTTPValidationError" not in components:
        return  # no route can fail validation
    ours = ValidationErrorResponse.model_json_schema(ref_template="#/components/schemas/{model}")
    components.update(ours.pop("$defs", {}))
    components[ValidationErrorResponse.__name__] = ours
    ref = {"$ref": f"#/components/schemas/{ValidationErrorResponse.__name__}"}
    for path in schema.get("paths", {}).values():
        for operation in path.values():
            response = operation.get("responses", {}).get("422")
            if response:
                response["content"] = {"application/json": {"schema": ref}}
    del components["HTTPValidationError"], components["ValidationError"]


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status_code, exc.code, exc.message, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(validation_error_response(exc).model_dump(), status_code=422)

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = _HTTP_ERRORS.get(
            exc.status_code, (f"http_{exc.status_code}", f"{HTTPStatus(exc.status_code).phrase}.")
        )
        # Keep the headers: a 405 must say which methods are allowed (Allow).
        return _error(exc.status_code, code, message, headers=exc.headers)

    @app.exception_handler(Exception)
    async def handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
        # No details for the client. Starlette re-raises the exception after this response, so
        # the server logs the traceback once, with the request ID; logging here would double it.
        return _error(500, "internal_error", "Something went wrong on our side. Please try again.")

    default_openapi = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:  # FastAPI caches the schema after the first build
            _use_store_validation_errors(default_openapi())
        return app.openapi_schema  # type: ignore[return-value]  # set by default_openapi()

    app.openapi = openapi  # type: ignore[method-assign]
