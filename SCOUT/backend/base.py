from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional


class BackendInspector(ABC):
    """Interface for directly inspecting a catalog backend store."""

    @abstractmethod
    def get_table_state(self, schema: str, table: str) -> Optional[Dict[str, Any]]:
        """Return the backend's view of a table (columns, types, properties)."""
        pass

    @abstractmethod
    def get_schema_state(self, schema: str) -> Optional[Dict[str, Any]]:
        """Return the backend's view of a schema."""
        pass

    @abstractmethod
    def list_tables(self, schema: str) -> List[str]:
        """List tables visible in the backend for a given schema."""
        pass

    @abstractmethod
    def close(self) -> None:
        """Release resources."""
        pass
