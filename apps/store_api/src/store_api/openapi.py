"""Export the API's OpenAPI schema to a file, without a server or a database.

`apps/store_api/openapi.json` is committed: the web app generates its TypeScript types from it, and
a test fails when it no longer matches the code (`make api-client` regenerates it).
"""

import json
import sys
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from store_api.app import create_app
from store_api.settings import Settings

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "openapi.json"


def render_schema() -> str:
    # The schema depends only on the routes. Settings are required to build the app but are
    # never used: the lifespan (which connects to the database) doesn't run here.
    settings = Settings(
        db_host="unused",
        db_password=SecretStr("unused"),
        identifier_hmac_key=SecretStr("unused"),
        payment_provider="fake",
        log_level="WARNING",
    )
    schema: dict[str, Any] = create_app(settings).openapi()
    return json.dumps(schema, indent=2) + "\n"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else SCHEMA_PATH
    out.write_text(render_schema())
