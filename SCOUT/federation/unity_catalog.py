import logging
from typing import Any, Dict, List, Optional

import requests

from sonar.config import UnityCatalogConfig
from sonar.federation.base import FederationAdapter

logger = logging.getLogger(__name__)

# Gravitino type -> Unity Catalog type mapping
_TYPE_MAP = {
    "integer": "INT",
    "long": "LONG",
    "float": "FLOAT",
    "double": "DOUBLE",
    "string": "STRING",
    "boolean": "BOOLEAN",
    "byte": "BYTE",
    "short": "SHORT",
    "binary": "BINARY",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
    "timestamp_tz": "TIMESTAMP",
}


def _map_type(federation_type: str) -> str:
    """Convert a federation-level type name to UC type name."""
    lower = federation_type.lower()
    if lower in _TYPE_MAP:
        return _TYPE_MAP[lower]
    if lower.startswith("decimal"):
        return federation_type.upper()
    if lower.startswith("varchar"):
        return federation_type.upper()
    if lower.startswith("char"):
        return federation_type.upper()
    return federation_type.upper()


class UnityCatalogAdapter(FederationAdapter):
    """Unity Catalog OSS REST API adapter."""

    def __init__(self, config: UnityCatalogConfig) -> None:
        self.base_url = config.base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            "Accept": "application/json",
        })

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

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

    # ── Catalog ───────────────────────────────────────────────────────

    def get_catalogs(self) -> list:
        resp = self.session.get(self._url("/catalogs"))
        body = self._handle_response(resp)
        if body.get("code", 0) == 0:
            return [c["name"] for c in body.get("catalogs", [])]
        return []

    def get_supported_types(self) -> list:
        return [
            "INT", "LONG", "FLOAT", "DOUBLE", "STRING",
            "BOOLEAN", "BYTE", "SHORT", "BINARY",
            "DATE", "TIMESTAMP", "DECIMAL", "VARCHAR", "CHAR",
        ]

    # ── Schema ────────────────────────────────────────────────────────

    def create_schema(self, catalog: str, schema: str,
                      properties: Optional[Dict[str, str]] = None) -> dict:
        payload: Dict[str, Any] = {
            "name": schema,
            "catalog_name": catalog,
            "comment": "SONAR test schema",
        }
        if properties:
            payload["properties"] = properties
        resp = self.session.post(self._url("/schemas"), json=payload)
        return self._handle_response(resp)

    def drop_schema(self, catalog: str, schema: str,
                    cascade: bool = False) -> dict:
        full_name = f"{catalog}.{schema}"
        resp = self.session.delete(self._url(f"/schemas/{full_name}"))
        return self._handle_response(resp)

    # ── Table ─────────────────────────────────────────────────────────

    def _prepare_columns(self, columns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        prepared = []
        for i, col in enumerate(columns):
            raw_type = col["type"]
            uc_type = _map_type(raw_type)
            col_def: Dict[str, Any] = {
                "name": col["name"],
                "type_name": uc_type,
                "type_text": raw_type.lower(),
                "type_json": f'{{"type": "{raw_type.lower()}"}}',
                "position": i,
                "nullable": col.get("nullable", True),
                "comment": col.get("comment", ""),
            }
            # Handle DECIMAL with precision/scale
            lower = raw_type.lower()
            if lower.startswith("decimal"):
                # Parse decimal(p,s) or decimal(p) format
                col_def["type_name"] = "DECIMAL"
                import re
                m = re.match(r"decimal\s*\(\s*(\d+)\s*(?:,\s*(\d+))?\s*\)", lower)
                if m:
                    col_def["type_precision"] = int(m.group(1))
                    col_def["type_scale"] = int(m.group(2)) if m.group(2) else 0
                    col_def["type_text"] = lower
                    col_def["type_json"] = f'{{"type": "{lower}"}}'
            prepared.append(col_def)
        return prepared

    def create_table(self, catalog: str, schema: str, table: str,
                     columns: List[Dict[str, Any]],
                     properties: Optional[Dict[str, str]] = None) -> dict:
        payload: Dict[str, Any] = {
            "name": table,
            "catalog_name": catalog,
            "schema_name": schema,
            "table_type": "EXTERNAL",
            "data_source_format": "PARQUET",
            "columns": self._prepare_columns(columns),
            "storage_location": f"/tmp/sonar/{catalog}/{schema}/{table}",
        }
        if properties:
            payload["properties"] = properties
        logger.debug("UC CREATE TABLE payload=%s", payload)
        resp = self.session.post(self._url("/tables"), json=payload)
        return self._handle_response(resp)

    def drop_table(self, catalog: str, schema: str, table: str,
                   purge: bool = False) -> dict:
        full_name = f"{catalog}.{schema}.{table}"
        resp = self.session.delete(self._url(f"/tables/{full_name}"))
        return self._handle_response(resp)

    def load_table(self, catalog: str, schema: str, table: str) -> dict:
        full_name = f"{catalog}.{schema}.{table}"
        resp = self.session.get(self._url(f"/tables/{full_name}"))
        return self._handle_response(resp)

    def list_tables(self, catalog: str, schema: str) -> list:
        resp = self.session.get(
            self._url("/tables"),
            params={"catalog_name": catalog, "schema_name": schema},
        )
        body = self._handle_response(resp)
        if body.get("code", 0) == 0:
            return body.get("tables", [])
        return []

    def alter_table(self, catalog: str, schema: str, table: str,
                    updates: List[Dict[str, Any]]) -> dict:
        full_name = f"{catalog}.{schema}.{table}"
        # UC uses PATCH with column changes
        payload = {"changes": updates}
        resp = self.session.patch(self._url(f"/tables/{full_name}"), json=payload)
        return self._handle_response(resp)
