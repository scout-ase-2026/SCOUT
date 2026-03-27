import os
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class GravitinoConfig:
    base_url: str = field(default_factory=lambda: os.environ.get(
        "GRAVITINO_BASE_URL",
        "http://gravitino.metalake.svc.cluster.local:8090/api/metalakes/metalake_demo"
    ))
    metalake: str = field(default_factory=lambda: os.environ.get(
        "GRAVITINO_METALAKE", "metalake_demo"
    ))


@dataclass
class UnityCatalogConfig:
    base_url: str = field(default_factory=lambda: os.environ.get(
        "UC_BASE_URL",
        "http://unitycatalog.metalake.svc.cluster.local:8080/api/2.1/unity-catalog"
    ))


@dataclass
class PolarisConfig:
    base_url: str = field(default_factory=lambda: os.environ.get(
        "POLARIS_BASE_URL",
        "http://polaris.metalake.svc.cluster.local:8181/api"
    ))
    client_id: str = field(default_factory=lambda: os.environ.get(
        "POLARIS_CLIENT_ID", ""
    ))
    client_secret: str = field(default_factory=lambda: os.environ.get(
        "POLARIS_CLIENT_SECRET", ""
    ))


@dataclass
class MySQLConfig:
    host: str = field(default_factory=lambda: os.environ.get(
        "MYSQL_HOST", "mysql.metalake.svc.cluster.local"
    ))
    port: int = field(default_factory=lambda: int(os.environ.get("MYSQL_PORT", "3306")))
    user: str = field(default_factory=lambda: os.environ.get("MYSQL_USER", "mysql"))
    password: str = field(default_factory=lambda: os.environ.get("MYSQL_PASSWORD", "mysql"))


@dataclass
class PostgreSQLConfig:
    host: str = field(default_factory=lambda: os.environ.get(
        "POSTGRESQL_HOST", "postgresql.metalake.svc.cluster.local"
    ))
    port: int = field(default_factory=lambda: int(os.environ.get("POSTGRESQL_PORT", "5432")))
    user: str = field(default_factory=lambda: os.environ.get("POSTGRESQL_USER", "postgres"))
    password: str = field(default_factory=lambda: os.environ.get("POSTGRESQL_PASSWORD", "postgres"))


@dataclass
class HDFSConfig:
    host: str = field(default_factory=lambda: os.environ.get(
        "HDFS_HOST", "hdfs.metalake.svc.cluster.local"
    ))
    port: int = field(default_factory=lambda: int(os.environ.get("HDFS_PORT", "9000")))


@dataclass
class SonarConfig:
    gravitino: GravitinoConfig = field(default_factory=GravitinoConfig)
    unity_catalog: UnityCatalogConfig = field(default_factory=UnityCatalogConfig)
    polaris: PolarisConfig = field(default_factory=PolarisConfig)
    mysql: MySQLConfig = field(default_factory=MySQLConfig)
    postgresql: PostgreSQLConfig = field(default_factory=PostgreSQLConfig)
    hdfs: HDFSConfig = field(default_factory=HDFSConfig)

    platform_name: str = field(default_factory=lambda: os.environ.get(
        "SONAR_PLATFORM", "gravitino"
    ))
    output_dir: str = field(default_factory=lambda: os.environ.get(
        "SONAR_OUTPUT_DIR", "results/"
    ))
    catalogs: list = field(default_factory=lambda: os.environ.get(
        "SONAR_CATALOGS", "catalog_hive,catalog_iceberg,catalog_mysql"
    ).split(","))
    strategy: str = field(default_factory=lambda: os.environ.get(
        "SONAR_STRATEGY", "semantic_space"
    ))
