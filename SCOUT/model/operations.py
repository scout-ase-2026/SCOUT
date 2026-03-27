from enum import Enum
from dataclasses import dataclass, field
from typing import Dict, Any


class OpClass(Enum):
    LIFECYCLE = "lifecycle"
    ALTER = "alter"
    READ = "read"


@dataclass
class Operation:
    name: str
    op_class: OpClass
    params: Dict[str, Any] = field(default_factory=dict)


LIFECYCLE_OPS = ["createSchema", "dropSchema", "createTable", "dropTable"]
ALTER_OPS = [
    "addColumn", "dropColumn", "renameColumn", "updateColumnType",
    "updateColumnComment", "updateColumnNullability", "updateColumnPosition",
]
READ_OPS = ["listTables", "loadTable", "getSchema"]
