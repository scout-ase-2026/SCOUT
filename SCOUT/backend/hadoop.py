import logging
import subprocess
from typing import Any, Dict, List, Optional

from sonar.backend.base import BackendInspector
from sonar.config import HDFSConfig

logger = logging.getLogger(__name__)


class HadoopInspector(BackendInspector):
    """Inspect Hadoop/HDFS metadata via WebHDFS REST API."""

    def __init__(self, config: HDFSConfig) -> None:
        self.host = config.host
        self.port = config.port
        self.webhdfs_port = 9870  # default WebHDFS port

    def _webhdfs_url(self, path: str) -> str:
        return (
            f"http://{self.host}:{self.webhdfs_port}"
            f"/webhdfs/v1{path}?op=LISTSTATUS"
        )

    def get_table_state(self, schema: str, table: str) -> Optional[Dict[str, Any]]:
        # HDFS doesn't have table schema — just check path existence
        import requests
        path = f"/user/hive/warehouse/{schema}.db/{table}"
        try:
            resp = requests.get(self._webhdfs_url(path))
            if resp.ok:
                return {
                    "name": table,
                    "schema": schema,
                    "hdfs_path": path,
                    "files": resp.json().get("FileStatuses", {}).get("FileStatus", []),
                }
        except Exception as e:
            logger.warning("HDFS inspection failed for %s: %s", path, e)
        return None

    def get_schema_state(self, schema: str) -> Optional[Dict[str, Any]]:
        import requests
        path = f"/user/hive/warehouse/{schema}.db"
        try:
            resp = requests.get(self._webhdfs_url(path))
            if resp.ok:
                return {"name": schema, "hdfs_path": path}
        except Exception as e:
            logger.warning("HDFS inspection failed for %s: %s", path, e)
        return None

    def list_tables(self, schema: str) -> List[str]:
        import requests
        path = f"/user/hive/warehouse/{schema}.db"
        try:
            resp = requests.get(self._webhdfs_url(path))
            if resp.ok:
                statuses = resp.json().get("FileStatuses", {}).get("FileStatus", [])
                return [
                    s["pathSuffix"] for s in statuses
                    if s.get("type") == "DIRECTORY"
                ]
        except Exception as e:
            logger.warning("HDFS list failed for %s: %s", path, e)
        return []

    def close(self) -> None:
        pass
