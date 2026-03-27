import logging
from typing import Any, Dict, List, Optional

import requests

from sonar.config import GravitinoConfig
from sonar.federation.base import FederationAdapter
from sonar.model.types import FEDERATION_TYPES

logger = logging.getLogger(__name__)


class GravitinoAdapter(FederationAdapter):
    """Gravitino REST API adapter."""

    # Default Hive serde properties for table creation
    HIVE_TABLE_PROPERTIES = {
        "input-format": "org.apache.hadoop.hive.ql.io.orc.OrcInputFormat",
        "output-format": "org.apache.hadoop.hive.ql.io.orc.OrcOutputFormat",
        "serde-lib": "org.apache.hadoop.hive.ql.io.orc.OrcSerde",
    }

    def __init__(self, config: GravitinoConfig) -> None:
        self.base_url = config.base_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Content-Type": "application/json",
            # NOTE: Gravitino's Jetty/Jersey server returns HTTP 406 when
            # Accept: application/json is set. Omit the Accept header so the
            # default Accept: */* is used instead.
        })

    def _url(self, path: str) -> str:
        return f"{self.base_url}{path}"

    def _handle_response(self, resp: requests.Response) -> dict:
        try:
            body = resp.json()
        except ValueError:
            body = {"code": resp.status_code, "message": resp.text}
        if isinstance(body, dict) and "code" not in body:
            body["code"] = 0 if resp.ok else resp.status_code
        return body

    # ── Catalog operations ────────────────────────────────────────────

    def get_catalogs(self) -> list:
        resp = self.session.get(self._url("/catalogs"))
        body = self._handle_response(resp)
        if body.get("code", 0) == 0:
            return [c["name"] for c in body.get("catalogs", [])]
        return []

    def get_supported_types(self) -> list:
        return list(FEDERATION_TYPES)

    # ── Schema operations ─────────────────────────────────────────────

    def create_schema(self, catalog: str, schema: str,
                      properties: Optional[Dict[str, str]] = None) -> dict:
        url = self._url(f"/catalogs/{catalog}/schemas")
        payload: Dict[str, Any] = {
            "name": schema,
            "comment": f"SONAR test schema",
        }
        if properties:
            payload["properties"] = properties
        resp = self.session.post(url, json=payload)
        return self._handle_response(resp)

    def drop_schema(self, catalog: str, schema: str,
                    cascade: bool = False) -> dict:
        url = self._url(f"/catalogs/{catalog}/schemas/{schema}")
        params = {"cascade": "true"} if cascade else {}
        resp = self.session.delete(url, params=params)
        return self._handle_response(resp)

    # ── Table operations ──────────────────────────────────────────────

    def _prepare_columns(self, columns: List[Dict[str, Any]],
                         catalog: str) -> List[Dict[str, Any]]:
        """Ensure columns have the right shape for Gravitino API.
        Hive catalogs require nullable=True."""
        prepared = []
        for i, col in enumerate(columns):
            c: Dict[str, Any] = {
                "name": col["name"],
                "type": col["type"],
                "nullable": True if "hive" in catalog else col.get("nullable", True),
                "comment": col.get("comment", ""),
            }
            prepared.append(c)
        return prepared

    def create_table(self, catalog: str, schema: str, table: str,
                     columns: List[Dict[str, Any]],
                     properties: Optional[Dict[str, str]] = None) -> dict:
        url = self._url(
            f"/catalogs/{catalog}/schemas/{schema}/tables"
        )
        cols = self._prepare_columns(columns, catalog)
        props = dict(properties) if properties else {}
        if "hive" in catalog and "input-format" not in props:
            props.update(self.HIVE_TABLE_PROPERTIES)

        payload: Dict[str, Any] = {
            "name": table,
            "columns": cols,
            "comment": "SONAR probe table",
            "properties": props,
        }

        # Doris requires a HASH distribution with an explicit INT key column.
        # The Duplicate Key model auto-promotes all leading key-compatible
        # columns; inserting a FLOAT spacer (_doris_sep) stops promotion after
        # pk_id so test_col remains a value column and ALTER COLUMN TYPE works.
        if "doris" in catalog:
            pk_col: Dict[str, Any] = {
                "name": "pk_id",
                "type": "integer",
                "nullable": False,
                "comment": "Doris DUPLICATE KEY column",
            }
            sep_col: Dict[str, Any] = {
                "name": "_doris_sep",
                "type": "float",
                "nullable": True,
                "comment": "key-promotion stopper (FLOAT is not a valid key type)",
            }
            cols = [pk_col, sep_col] + cols
            payload["columns"] = cols
            payload["distribution"] = {
                "strategy": "hash",
                "number": 4,
                "funcArgs": [{"type": "field", "fieldName": ["pk_id"]}],
            }

        logger.debug("CREATE TABLE %s.%s.%s payload=%s", catalog, schema, table, payload)
        resp = self.session.post(url, json=payload)
        return self._handle_response(resp)

    def drop_table(self, catalog: str, schema: str, table: str,
                   purge: bool = False) -> dict:
        url = self._url(
            f"/catalogs/{catalog}/schemas/{schema}/tables/{table}"
        )
        # Paimon requires purge=true (dropTable is unsupported, only purgeTable)
        if "paimon" in catalog:
            purge = True
        params = {"purge": "true"} if purge else {}
        resp = self.session.delete(url, params=params)
        return self._handle_response(resp)

    def load_table(self, catalog: str, schema: str, table: str) -> dict:
        url = self._url(
            f"/catalogs/{catalog}/schemas/{schema}/tables/{table}"
        )
        resp = self.session.get(url)
        return self._handle_response(resp)

    def list_tables(self, catalog: str, schema: str) -> list:
        url = self._url(
            f"/catalogs/{catalog}/schemas/{schema}/tables"
        )
        resp = self.session.get(url)
        body = self._handle_response(resp)
        if body.get("code", 0) == 0:
            return body.get("identifiers", [])
        return []

    def alter_table(self, catalog: str, schema: str, table: str,
                    updates: List[Dict[str, Any]]) -> dict:
        url = self._url(
            f"/catalogs/{catalog}/schemas/{schema}/tables/{table}"
        )
        payload = {"updates": updates}
        logger.debug("ALTER TABLE %s.%s.%s updates=%s", catalog, schema, table, updates)
        resp = self.session.put(url, json=payload)
        return self._handle_response(resp)
