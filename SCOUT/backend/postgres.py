import logging
from typing import Any, Dict, List, Optional

from sonar.backend.base import BackendInspector
from sonar.config import PostgreSQLConfig

logger = logging.getLogger(__name__)


class PostgresInspector(BackendInspector):
    """Inspect PostgreSQL catalogs via pg_catalog / information_schema."""

    def __init__(self, config: PostgreSQLConfig, database: str = "postgres") -> None:
        import psycopg2
        import psycopg2.extras
        self.conn = psycopg2.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            dbname=database,
        )
        self.conn.autocommit = True

    def get_table_state(self, schema: str, table: str) -> Optional[Dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT column_name, data_type, is_nullable, "
                "ordinal_position, udt_name "
                "FROM information_schema.columns "
                "WHERE table_schema = %s AND table_name = %s "
                "ORDER BY ordinal_position",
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
                        "name": c[0],
                        "type": c[1],
                        "nullable": c[2] == "YES",
                        "position": c[3],
                        "udt_name": c[4],
                    }
                    for c in columns
                ],
            }

    def get_schema_state(self, schema: str) -> Optional[Dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name = %s",
                (schema,),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {"name": row[0]}

    def list_tables(self, schema: str) -> List[str]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = %s",
                (schema,),
            )
            return [row[0] for row in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()
