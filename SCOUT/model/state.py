from dataclasses import dataclass, field
from typing import Dict, List, Optional, Any


@dataclass
class ColumnState:
    name: str
    type: str
    nullable: bool = True
    comment: Optional[str] = None
    position: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "type": self.type,
            "nullable": self.nullable,
            "comment": self.comment,
            "position": self.position,
        }


@dataclass
class TableState:
    catalog: str
    schema: str
    name: str
    columns: List[ColumnState] = field(default_factory=list)
    properties: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "catalog": self.catalog,
            "schema": self.schema,
            "name": self.name,
            "columns": [c.to_dict() for c in self.columns],
            "properties": self.properties,
        }


@dataclass
class SchemaState:
    catalog: str
    name: str
    properties: Dict[str, str] = field(default_factory=dict)
    tables: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "catalog": self.catalog,
            "name": self.name,
            "properties": self.properties,
            "tables": self.tables,
        }
