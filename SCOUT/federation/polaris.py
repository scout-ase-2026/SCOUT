import logging
import os
from typing import Any, Dict, List, Optional

import requests

from sonar.config import PolarisConfig
from sonar.federation.base import FederationAdapter

logger = logging.getLogger(__name__)

# Gravitino type -> Iceberg type mapping
_ICEBERG_TYPE_MAP = {
    "integer": "int",
    "long": "long",
    "float": "float",
    "double": "double",
    "string": "string",
    "boolean": "boolean",
    "byte": "int",
    "short": "int",
    "binary": "binary",
    "date": "date",
    "time": "time",
    "timestamp": "timestamp",
    "timestamp_tz": "timestamptz",
}


def _map_type(federation_type: str) -> str:
    lower = federation_type.lower()
    if lower in _ICEBERG_TYPE_MAP:
        return _ICEBERG_TYPE_MAP[lower]
    if lower.startswith("decimal"):
        return federation_type.lower()
    if lower.startswith("varchar") or lower.startswith("char"):
        return "string"
    return lower


class PolarisAdapter(FederationAdapter):
    """Apache Polaris Iceberg REST adapter."""

    def __init__(self, config: PolarisConfig) -> None:
        self.base_url = config.base_url.rstrip("/")
        self.client_id = config.client_id
        self.client_secret = config.client_secret
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json",
        })
        self._access_token: Optional[str] = None

    def _authenticate(self) -> None:
        """Exchange client credentials for an access token."""
        url = f"{self.base_url}/catalog/v1/oauth/tokens"
        resp = requests.post(url, data={
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self.client_secret,
            "scope": "PRINCIPAL_ROLE:ALL",
        }, headers={"Content-Type": "application/x-www-form-urlencoded"})
        resp.raise_for_status()
        self._access_token = resp.json()["access_token"]
        self.session.headers["Authorization"] = f"Bearer {self._access_token}"
        logger.info("Polaris authentication successful")

    def _ensure_auth(self) -> None:
        if self._access_token is None:
            self._authenticate()

    def _mgmt_url(self, path: str) -> str:
        return f"{self.base_url}/management/v1{path}"

    def _catalog_url(self, catalog: str, path: str) -> str:
        return f"{self.base_url}/catalog/v1/{catalog}{path}"

    def _handle_response(self, resp: requests.Response) -> dict:
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if "code" not in body:
            body["code"] = 0 if resp.ok else resp.status_code
        if not resp.ok and "message" not in body:
            body["message"] = resp.text
        return body

    # ── Catalog management ────────────────────────────────────────────

    def get_catalogs(self) -> list:
        self._ensure_auth()
        resp = self.session.get(self._mgmt_url("/catalogs"))
        body = self._handle_response(resp)
        if body.get("code", 0) == 0:
            return [c["name"] for c in body.get("catalogs", [])]
        return []

    def ensure_catalog(self, catalog: str) -> dict:
        """Create a Polaris catalog if it doesn't exist.

        Uses MinIO (in-cluster at minio-svc:9000) as the backing store so that
        Polaris can actually write Iceberg metadata files without real AWS credentials.
        The endpoint and path-style access settings are required for MinIO compatibility.
        """
        self._ensure_auth()
        existing = self.get_catalogs()
        if catalog in existing:
            return {"code": 0, "message": "already exists"}
        # Use MinIO endpoint for S3-compatible local storage
        minio_endpoint = os.environ.get("POLARIS_MINIO_ENDPOINT", "http://minio-svc:9000")
        s3_bucket = os.environ.get("POLARIS_S3_BUCKET", "polaris-test")
        payload = {
            "catalog": {
                "name": catalog,
                "type": "INTERNAL",
                "properties": {
                    "default-base-location": f"s3://{s3_bucket}/warehouse/{catalog}",
                },
                "storageConfigInfo": {
                    "storageType": "S3",
                    "region": "us-east-1",
                    "allowedLocations": [f"s3://{s3_bucket}/"],
                    "pathStyleAccess": True,
                    "endpoint": minio_endpoint,
                    "endpointInternal": minio_endpoint,
                },
            },
        }
        resp = self.session.post(self._mgmt_url("/catalogs"), json=payload)
        return self._handle_response(resp)

    def get_supported_types(self) -> list:
        return [
            "int", "long", "float", "double", "string",
            "boolean", "binary", "date", "time",
            "timestamp", "timestamptz", "decimal",
        ]

    # ── Schema (namespace) operations ─────────────────────────────────

    def create_schema(self, catalog: str, schema: str,
                      properties: Optional[Dict[str, str]] = None) -> dict:
        self._ensure_auth()
        self.ensure_catalog(catalog)
        url = self._catalog_url(catalog, "/namespaces")
        payload: Dict[str, Any] = {
            "namespace": [schema],
            "properties": properties or {},
        }
        resp = self.session.post(url, json=payload)
        return self._handle_response(resp)

    def drop_schema(self, catalog: str, schema: str,
                    cascade: bool = False) -> dict:
        self._ensure_auth()
        url = self._catalog_url(catalog, f"/namespaces/{schema}")
        resp = self.session.delete(url)
        return self._handle_response(resp)

    # ── Table operations ──────────────────────────────────────────────

    def _build_iceberg_schema(self, columns: List[Dict[str, Any]]) -> dict:
        """Build an Iceberg table schema (struct with field IDs)."""
        fields = []
        for i, col in enumerate(columns):
            fields.append({
                "id": i + 1,
                "name": col["name"],
                "type": _map_type(col["type"]),
                "required": not col.get("nullable", True),
            })
        return {
            "type": "struct",
            "fields": fields,
            "schema-id": 0,
        }

    def create_table(self, catalog: str, schema: str, table: str,
                     columns: List[Dict[str, Any]],
                     properties: Optional[Dict[str, str]] = None) -> dict:
        self._ensure_auth()
        url = self._catalog_url(catalog, f"/namespaces/{schema}/tables")
        payload: Dict[str, Any] = {
            "name": table,
            "schema": self._build_iceberg_schema(columns),
            "properties": properties or {},
        }
        logger.debug("Polaris CREATE TABLE payload=%s", payload)
        resp = self.session.post(url, json=payload)
        return self._handle_response(resp)

    def drop_table(self, catalog: str, schema: str, table: str,
                   purge: bool = False) -> dict:
        self._ensure_auth()
        url = self._catalog_url(catalog, f"/namespaces/{schema}/tables/{table}")
        params = {"purgeRequested": "true"} if purge else {}
        resp = self.session.delete(url, params=params)
        return self._handle_response(resp)

    def load_table(self, catalog: str, schema: str, table: str) -> dict:
        self._ensure_auth()
        url = self._catalog_url(catalog, f"/namespaces/{schema}/tables/{table}")
        resp = self.session.get(url)
        return self._handle_response(resp)

    def list_tables(self, catalog: str, schema: str) -> list:
        self._ensure_auth()
        url = self._catalog_url(catalog, f"/namespaces/{schema}/tables")
        resp = self.session.get(url)
        body = self._handle_response(resp)
        if body.get("code", 0) == 0:
            return body.get("identifiers", [])
        return []

    def alter_table(self, catalog: str, schema: str, table: str,
                    updates: List[Dict[str, Any]]) -> dict:
        """Commit a table update using Iceberg REST CommitTable protocol.

        For column-level changes (add, drop, rename, type update, comment),
        this method translates the logical update into an add-schema +
        set-current-schema pair so that Polaris can process them via the
        standard Iceberg REST metadata update path.
        """
        self._ensure_auth()
        # Load current metadata to get table UUID and current schema
        current = self.load_table(catalog, schema, table)
        table_uuid = current.get("metadata", {}).get("table-uuid", "")
        metadata = current.get("metadata", {})
        current_schema_id = metadata.get("current-schema-id", 0)

        # Find the current schema struct
        schemas = metadata.get("schemas", [])
        current_schema = next(
            (s for s in schemas if s.get("schema-id") == current_schema_id),
            schemas[0] if schemas else {"type": "struct", "fields": []},
        )
        fields: List[Dict[str, Any]] = list(current_schema.get("fields", []))
        last_col_id: int = metadata.get("last-column-id", len(fields))

        # Apply each logical update to the field list in-memory
        for upd in updates:
            action = upd.get("action", upd.get("_sonar_action", ""))
            if action == "_addColumn":
                last_col_id += 1
                fields.append({
                    "id": last_col_id,
                    "name": upd["name"],
                    "type": _map_type(upd.get("type", "string")),
                    "required": not upd.get("nullable", True),
                    "doc": upd.get("doc", ""),
                })
            elif action == "_dropColumn":
                col_name = upd["name"]
                fields = [f for f in fields if f["name"] != col_name]
            elif action == "_renameColumn":
                old_name = upd["old_name"]
                new_name = upd["new_name"]
                for f in fields:
                    if f["name"] == old_name:
                        f["name"] = new_name
            elif action == "_updateColumnType":
                col_name = upd["name"]
                new_type = _map_type(upd["new_type"])
                for f in fields:
                    if f["name"] == col_name:
                        f["type"] = new_type
            elif action == "_updateColumnComment":
                col_name = upd["name"]
                new_doc = upd.get("doc", "")
                for f in fields:
                    if f["name"] == col_name:
                        f["doc"] = new_doc
            elif action == "_updateColumnNullability":
                col_name = upd["name"]
                nullable = upd.get("nullable", True)
                for f in fields:
                    if f["name"] == col_name:
                        f["required"] = not nullable
            elif action == "_updateColumnPosition":
                # Column position changes are not enforced by Polaris REST; record as no-op
                pass
            else:
                # Unknown action — pass through as-is (may be an already-built update)
                logger.warning("Unknown Polaris alter action: %s — passing through", action)
                url = self._catalog_url(catalog, f"/namespaces/{schema}/tables/{table}")
                payload: Dict[str, Any] = {
                    "requirements": [{"type": "assert-table-uuid", "uuid": table_uuid}],
                    "updates": updates,
                }
                resp = self.session.post(url, json=payload)
                return self._handle_response(resp)

        # Build the new schema with an incremented schema-id
        new_schema_id = current_schema_id + 1
        new_schema: Dict[str, Any] = {
            "type": "struct",
            "schema-id": new_schema_id,
            "fields": fields,
        }

        url = self._catalog_url(catalog, f"/namespaces/{schema}/tables/{table}")
        payload = {
            "requirements": [{"type": "assert-table-uuid", "uuid": table_uuid}],
            "updates": [
                {
                    "action": "add-schema",
                    "schema": new_schema,
                    "last-column-id": last_col_id,
                },
                {
                    "action": "set-current-schema",
                    "schema-id": -1,  # -1 means "use the last added schema"
                },
            ],
        }
        logger.debug("Polaris CommitTable payload=%s", payload)
        resp = self.session.post(url, json=payload)
        return self._handle_response(resp)

    def _build_alter_updates(self, op_name: str,
                             params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Build Polaris/Iceberg alter updates using internal action markers.

        These use '_'-prefixed action names that alter_table() interprets to
        perform schema evolution via add-schema + set-current-schema.
        This is different from the Gravitino REST format used in the base class.
        """
        if op_name == "addColumn":
            return [{"action": "_addColumn",
                     "name": params["column"],
                     "type": params.get("type", "string"),
                     "nullable": params.get("nullable", True),
                     "doc": params.get("comment", "")}]
        elif op_name == "dropColumn":
            return [{"action": "_dropColumn",
                     "name": params["column"]}]
        elif op_name == "renameColumn":
            return [{"action": "_renameColumn",
                     "old_name": params["old_name"],
                     "new_name": params["new_name"]}]
        elif op_name == "updateColumnType":
            return [{"action": "_updateColumnType",
                     "name": params["column"],
                     "new_type": params["to_type"]}]
        elif op_name == "updateColumnComment":
            return [{"action": "_updateColumnComment",
                     "name": params["column"],
                     "doc": params.get("comment", "")}]
        elif op_name == "updateColumnNullability":
            return [{"action": "_updateColumnNullability",
                     "name": params["column"],
                     "nullable": params.get("nullable", True)}]
        elif op_name == "updateColumnPosition":
            return [{"action": "_updateColumnPosition",
                     "name": params["column"],
                     "position": params.get("position", "default")}]
        return []
