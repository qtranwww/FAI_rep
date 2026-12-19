from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from getpass import getpass
import os
from pathlib import Path
from typing import Iterator

import mysql.connector
from mysql.connector.connection import MySQLConnection


@dataclass(frozen=True)
class DatabaseConfig:
    host: str
    port: int
    database: str
    user: str
    password: str


@lru_cache(maxsize=1)
def read_database_config() -> DatabaseConfig:
    password = os.environ.get("MYSQL_PASSWORD")
    if password is None:
        password = getpass("MySQL root password: ")
    return DatabaseConfig(
        host="127.0.0.1",
        port=3306,
        database="fsu_openalex",
        user="root",
        password=password,
    )


def initialize_database(config: DatabaseConfig) -> None:
    connection = mysql.connector.connect(
        host=config.host,
        port=config.port,
        user=config.user,
        password=config.password,
        autocommit=False,
    )
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"CREATE DATABASE IF NOT EXISTS `{config.database}` "
            "CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
        )
        cursor.execute(f"USE `{config.database}`")
        schema_path = Path(__file__).parent / "sql" / "001_schema.sql"
        statements = [
            statement.strip()
            for statement in schema_path.read_text(encoding="utf-8").split(";")
            if statement.strip()
        ]
        for statement in statements:
            cursor.execute(statement)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
        connection.close()


@contextmanager
def connect(config: DatabaseConfig) -> Iterator[MySQLConnection]:
    connection = mysql.connector.connect(
        host=config.host,
        port=config.port,
        database=config.database,
        user=config.user,
        password=config.password,
        autocommit=False,
    )
    try:
        yield connection
    finally:
        connection.close()
