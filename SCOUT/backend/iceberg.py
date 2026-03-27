import json
import logging
from typing import Any, Dict, List, Optional

import pymysql

from sonar.backend.base import BackendInspector
from sonar.config import MySQLConfig

logger = logging.getLogger(__name__)


class IcebergInspector(BackendInspector):
    """Inspect Iceberg JDBC catalog tables directly via MySQL (database 'db')."""

    def __init__(self, config: MySQLConfig) -> None:
        self.conn = pymysql.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database="db",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )

    def _ensure_connected(self) -> None:
        self.conn.ping(reconnect=True)

    def get_table_state(self, schema: str, table: str) -> Optional[Dict[str, Any]]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM iceberg_tables "
                "WHERE catalog_name = 'catalog_iceberg' "
                "AND table_namespace = %s AND table_name = %s",
                (schema, table),
            )
            row = cur.fetchone()
            if not row:
                return None

            metadata = {}
            metadata_location = row.get("metadata_location", "")
            return {
                "name": row["table_name"],
                "schema": row["table_namespace"],
                "metadata_location": metadata_location,
                "previous_metadata_location": row.get("previous_metadata_location"),
            }

    def get_schema_state(self, schema: str) -> Optional[Dict[str, Any]]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM iceberg_namespace_properties "
                "WHERE catalog_name = 'catalog_iceberg' "
                "AND namespace = %s",
                (schema,),
            )
            props = cur.fetchall()
            if not props:
                return None
            return {
                "name": schema,
                "properties": {
                    p["property_key"]: p["property_value"] for p in props
                },
            }

    def list_tables(self, schema: str) -> List[str]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM iceberg_tables "
                "WHERE catalog_name = 'catalog_iceberg' "
                "AND table_namespace = %s",
                (schema,),
            )
            return [row["table_name"] for row in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()
