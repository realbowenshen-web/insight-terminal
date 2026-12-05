"""DuckDB 连接与迁移。迁移按版本号顺序执行、失败即报错，不静默跳过。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import duckdb

APP_NAME = "InsightTerminal"


def data_dir() -> Path:
    """程序目录与数据目录分离：更新/重装不碰用户数据。"""
    env = os.environ.get("INSIGHT_DATA_DIR")
    if env:
        p = Path(env)
    elif os.name == "nt":
        p = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME
    elif sys_darwin := (os.uname().sysname == "Darwin"):
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        p = Path.home() / ".local" / "share" / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "insight.duckdb"


def connect() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(db_path()))


def migrations_dir() -> Path:
    # PyInstaller onefile：解包目录在 sys._MEIPASS，migrations 由 --add-data 打进去
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "migrations"
    return Path(__file__).resolve().parent.parent / "migrations"


def migrate(conn: duckdb.DuckDBPyConnection) -> list[int]:
    """按版本号顺序执行未应用的迁移；任一失败立即抛出。"""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    applied = {
        r[0] for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
    }
    files = sorted(migrations_dir().glob("*.sql"))
    done: list[int] = []
    for f in files:
        version = int(f.name.split("_")[0])
        if version in applied:
            continue
        sql = f.read_text(encoding="utf-8")
        conn.execute("BEGIN TRANSACTION")
        try:
            conn.execute(sql)
            conn.execute(
                "INSERT INTO schema_migrations VALUES (?, now())", [version]
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise RuntimeError(f"migration {version} ({f.name}) failed") from None
        done.append(version)
    return done
