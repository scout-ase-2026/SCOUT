from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional


class FederationAdapter(ABC):
    """Interface for interacting with a catalog federation platform via REST."""

    @abstractmethod
    def create_schema(self, catalog: str, schema: str,
                      properties: Optional[Dict[str, str]] = None) -> dict:
        pass

    @abstractmethod
    def drop_schema(self, catalog: str, schema: str,
                    cascade: bool = False) -> dict:
        pass

    @abstractmethod
    def create_table(self, catalog: str, schema: str, table: str,
                     columns: List[Dict[str, Any]],
                     properties: Optional[Dict[str, str]] = None) -> dict:
        pass

    @abstractmethod
    def drop_table(self, catalog: str, schema: str, table: str,
                   purge: bool = False) -> dict:
        pass

    @abstractmethod
    def load_table(self, catalog: str, schema: str, table: str) -> dict:
        pass

    @abstractmethod
    def list_tables(self, catalog: str, schema: str) -> list:
        pass

    @abstractmethod
    def alter_table(self, catalog: str, schema: str, table: str,
                    updates: List[Dict[str, Any]]) -> dict:
        """Apply schema changes (addColumn, updateType, etc.)."""
        pass

    @abstractmethod
    def get_catalogs(self) -> list:
        """List available catalog backends."""
        pass

    @abstractmethod
    def get_supported_types(self) -> list:
        """Return the type space this platform exposes."""
        pass

    def execute_operation(self, operation: "Operation", catalog: str,
                          schema: str = "sonar_test",
                          table: str = "") -> dict:
        """Dispatch an Operation dataclass to the appropriate method."""
        name = operation.name
        params = operation.params

        if name == "createSchema":
            return self.create_schema(catalog, schema,
                                      params.get("properties"))
        elif name == "dropSchema":
            return self.drop_schema(catalog, schema,
                                    cascade=params.get("cascade", True))
        elif name == "createTable":
            tbl = params.get("table", table)
            return self.create_table(catalog, schema, tbl,
                                     params["columns"],
                                     params.get("properties"))
        elif name == "dropTable":
            tbl = params.get("table", table)
            return self.drop_table(catalog, schema, tbl,
                                   purge=params.get("purge", False))
        elif name == "loadTable":
            tbl = params.get("table", table)
            return self.load_table(catalog, schema, tbl)
        elif name == "listTables":
            return {"tables": self.list_tables(catalog, schema)}
        elif name in ("addColumn", "dropColumn", "renameColumn",
                      "updateColumnType", "updateColumnComment",
                      "updateColumnNullability", "updateColumnPosition"):
            tbl = params.get("table", table)
            updates = self._build_alter_updates(name, params)
            return self.alter_table(catalog, schema, tbl, updates)
        else:
            return {"code": -1, "message": f"Unknown operation: {name}"}

    def _build_alter_updates(self, op_name: str,
                             params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Convert an operation name + params into a list of alter updates."""
        if op_name == "addColumn":
            return [{"@type": "addColumn",
                     "fieldName": [params["column"]],
                     "type": params["type"],
                     "comment": params.get("comment", ""),
                     "position": params.get("position", "default"),
                     "nullable": params.get("nullable", True)}]
        elif op_name == "dropColumn":
            return [{"@type": "deleteColumn",
                     "fieldName": [params["column"]],
                     "ifExists": True}]
        elif op_name == "renameColumn":
            return [{"@type": "renameColumn",
                     "oldFieldName": [params["old_name"]],
                     "newFieldName": params["new_name"]}]
        elif op_name == "updateColumnType":
            return [{"@type": "updateColumnType",
                     "fieldName": [params["column"]],
                     "newType": params["to_type"]}]
        elif op_name == "updateColumnComment":
            return [{"@type": "updateColumnComment",
                     "fieldName": [params["column"]],
                     "newComment": params["comment"]}]
        elif op_name == "updateColumnNullability":
            return [{"@type": "updateColumnNullability",
                     "fieldName": [params["column"]],
                     "nullable": params["nullable"]}]
        elif op_name == "updateColumnPosition":
            return [{"@type": "updateColumnPosition",
                     "fieldName": [params["column"]],
                     "newPosition": params["position"]}]
        return []
