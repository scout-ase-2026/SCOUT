import logging
from typing import Any, Dict, List, Optional

import pymysql

from sonar.backend.base import BackendInspector
from sonar.config import MySQLConfig

logger = logging.getLogger(__name__)


class MySQLInspector(BackendInspector):
    """Inspect MySQL schemas managed by Gravitino catalog_mysql via information_schema."""

    def __init__(self, config: MySQLConfig) -> None:
        self.conn = pymysql.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database="information_schema",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )

    def _ensure_connected(self) -> None:
        self.conn.ping(reconnect=True)

    def get_table_state(self, schema: str, table: str) -> Optional[Dict[str, Any]]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, "
                "COLUMN_COMMENT, ORDINAL_POSITION, COLUMN_TYPE "
                "FROM COLUMNS "
                "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s "
                "ORDER BY ORDINAL_POSITION",
                (schema, table),
            )
            columns = cur.fetchall()
            if not columns:
                return None
            return {
                "name": table,
                "schema": schema,
                "columns": [
                    {
                        "name": c["COLUMN_NAME"],
                        "type": c["COLUMN_TYPE"],
                        "data_type": c["DATA_TYPE"],
                        "nullable": c["IS_NULLABLE"] == "YES",
                        "position": c["ORDINAL_POSITION"],
                        "comment": c["COLUMN_COMMENT"],
                    }
                    for c in columns
                ],
            }

    def get_schema_state(self, schema: str) -> Optional[Dict[str, Any]]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT SCHEMA_NAME, DEFAULT_CHARACTER_SET_NAME "
                "FROM SCHEMATA WHERE SCHEMA_NAME = %s",
                (schema,),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "name": row["SCHEMA_NAME"],
                "charset": row["DEFAULT_CHARACTER_SET_NAME"],
            }

    def list_tables(self, schema: str) -> List[str]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT TABLE_NAME FROM TABLES WHERE TABLE_SCHEMA = %s",
                (schema,),
            )
            return [row["TABLE_NAME"] for row in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()
