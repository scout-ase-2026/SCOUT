import logging
from typing import Any, Dict, List, Optional

import pymysql

from sonar.backend.base import BackendInspector
from sonar.config import MySQLConfig

logger = logging.getLogger(__name__)


class HiveInspector(BackendInspector):
    """Inspect Hive Metastore DB (metastore_db) directly via MySQL."""

    def __init__(self, config: MySQLConfig) -> None:
        self.conn = pymysql.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database="metastore_db",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=True,
        )

    def _ensure_connected(self) -> None:
        """Reconnect if the persistent connection has been dropped."""
        self.conn.ping(reconnect=True)

    def get_table_state(self, schema: str, table: str) -> Optional[Dict[str, Any]]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            # Get table record
            cur.execute(
                "SELECT t.TBL_ID, t.TBL_NAME, t.TBL_TYPE, d.NAME as DB_NAME "
                "FROM TBLS t JOIN DBS d ON t.DB_ID = d.DB_ID "
                "WHERE d.NAME = %s AND t.TBL_NAME = %s",
                (schema, table),
            )
            tbl = cur.fetchone()
            if not tbl:
                return None

            # Get columns
            cur.execute(
                "SELECT COLUMN_NAME, TYPE_NAME, INTEGER_IDX, COMMENT "
                "FROM COLUMNS_V2 WHERE CD_ID = ("
                "  SELECT CD_ID FROM SDS WHERE SD_ID = ("
                "    SELECT SD_ID FROM TBLS WHERE TBL_ID = %s"
                "  )"
                ") ORDER BY INTEGER_IDX",
                (tbl["TBL_ID"],),
            )
            columns = cur.fetchall()

            return {
                "name": tbl["TBL_NAME"],
                "schema": tbl["DB_NAME"],
                "type": tbl["TBL_TYPE"],
                "columns": [
                    {
                        "name": c["COLUMN_NAME"],
                        "type": c["TYPE_NAME"],
                        "position": c["INTEGER_IDX"],
                        "comment": c.get("COMMENT"),
                    }
                    for c in columns
                ],
            }

    def get_schema_state(self, schema: str) -> Optional[Dict[str, Any]]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM DBS WHERE NAME = %s", (schema,))
            db = cur.fetchone()
            if not db:
                return None
            return {
                "name": db["NAME"],
                "description": db.get("DESC"),
                "location": db.get("DB_LOCATION_URI"),
            }

    def list_tables(self, schema: str) -> List[str]:
        self._ensure_connected()
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT t.TBL_NAME FROM TBLS t JOIN DBS d ON t.DB_ID = d.DB_ID "
                "WHERE d.NAME = %s",
                (schema,),
            )
            return [row["TBL_NAME"] for row in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()
