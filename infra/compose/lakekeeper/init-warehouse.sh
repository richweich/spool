#!/bin/sh
# One-shot setup for Lakekeeper: bootstrap the server, then create the `payguard` warehouse
# backed by the `lakehouse` bucket. Safe to re-run: each step checks before acting.
set -eu

API="http://lakekeeper:8181/management/v1"
WAREHOUSE="payguard"

if curl -fsS "$API/info" | grep -q '"bootstrapped":true'; then
    echo "Lakekeeper already bootstrapped"
else
    echo "Bootstrapping Lakekeeper"
    curl -fsS -o /dev/null -X POST "$API/bootstrap" \
        -H "Content-Type: application/json" \
        --data '{"accept-terms-of-use": true}'
fi

if curl -fsS "$API/warehouse" | grep -q "\"name\":\"$WAREHOUSE\""; then
    echo "Warehouse $WAREHOUSE already exists"
    exit 0
fi

echo "Creating warehouse $WAREHOUSE"
curl -fsS -o /dev/null -X POST "$API/warehouse" \
    -H "Content-Type: application/json" \
    --data @- <<JSON
{
  "warehouse-name": "$WAREHOUSE",
  "storage-profile": {
    "type": "s3",
    "bucket": "lakehouse",
    "key-prefix": "warehouse",
    "endpoint": "http://objectstore:8333",
    "region": "$OBJECTSTORE_REGION",
    "path-style-access": true,
    "flavor": "s3-compat",
    "sts-enabled": false
  },
  "storage-credential": {
    "type": "s3",
    "credential-type": "access-key",
    "access-key-id": "$OBJECTSTORE_ACCESS_KEY",
    "secret-access-key": "$OBJECTSTORE_SECRET_KEY"
  }
}
JSON
echo "Warehouse $WAREHOUSE created"
