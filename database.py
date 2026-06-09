"""
Модуль работы с локальной базой данных SQLite.
Хранит кассиров, товарный каталог, чеки и журнал событий.
"""
import sqlite3
import json
from datetime import datetime
from pathlib import Path
from contextlib import contextmanager
from typing import Any, Optional


class Database:

    def __init__(self, db_path: str = "kkm_log.db") -> None:
        self.db_path = Path(db_path)
        self._init_db()

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            cur = conn.cursor()

            # ---- Кассиры ----
            cur.execute("""
                CREATE TABLE IF NOT EXISTS cashiers (
                    id      INTEGER PRIMARY KEY AUTOINCREMENT,
                    name    TEXT    NOT NULL UNIQUE,
                    pin     TEXT    DEFAULT '',
                    role    TEXT    DEFAULT 'cashier',
                    active  INTEGER DEFAULT 1
                )
            """)
            # Гарантируем администратора по умолчанию
            cur.execute("""
                INSERT OR IGNORE INTO cashiers (name, role) VALUES ('Администратор', 'admin')
            """)

            # ---- Товарный каталог ----
            cur.execute("""
                CREATE TABLE IF NOT EXISTS goods (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    name        TEXT    NOT NULL,
                    price       REAL    NOT NULL DEFAULT 0,
                    vat         TEXT    NOT NULL DEFAULT 'none',
                    department  INTEGER NOT NULL DEFAULT 1,
                    barcode     TEXT    DEFAULT '',
                    unit        TEXT    DEFAULT 'шт',
                    code        TEXT    DEFAULT '',
                    item_type   TEXT    DEFAULT 'Товар',
                    active      INTEGER DEFAULT 1
                )
            """)

            # Миграция: добавляем новые колонки если ещё нет
            for col, defval in [("code", "''"), ("item_type", "'Товар'")]:
                try:
                    cur.execute(f"ALTER TABLE goods ADD COLUMN {col} TEXT DEFAULT {defval}")
                except Exception:
                    pass
            # Миграция: добавляем position и inn для кассиров
            for col, defval in [("position", "''"), ("inn", "''")]:
                try:
                    cur.execute(f"ALTER TABLE cashiers ADD COLUMN {col} TEXT DEFAULT {defval}")
                except Exception:
                    pass

            # ---- Чеки (для истории и возвратов) ----
            cur.execute("""
                CREATE TABLE IF NOT EXISTS receipts (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at      TEXT    NOT NULL,
                    cashier         TEXT,
                    shift_no        INTEGER DEFAULT 0,
                    receipt_no      INTEGER DEFAULT 0,
                    doc_no          INTEGER DEFAULT 0,
                    receipt_type    INTEGER DEFAULT 0,
                    total           REAL    DEFAULT 0,
                    payment_cash    REAL    DEFAULT 0,
                    payment_elec    REAL    DEFAULT 0,
                    items_json      TEXT    DEFAULT '[]',
                    is_returned     INTEGER DEFAULT 0,
                    return_id       INTEGER DEFAULT NULL
                )
            """)

            # ---- Журнал операций ----
            cur.execute("""
                CREATE TABLE IF NOT EXISTS operations (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp   TEXT NOT NULL,
                    op_type     TEXT NOT NULL,
                    op_subtype  TEXT,
                    amount      REAL DEFAULT 0,
                    payment_type TEXT,
                    details     TEXT,
                    cashier     TEXT,
                    receipt_no  INTEGER,
                    doc_no      INTEGER,
                    result      TEXT,
                    error_text  TEXT
                )
            """)

            # ---- Журнал событий / лог ----
            cur.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id        INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    level     TEXT NOT NULL,
                    source    TEXT,
                    message   TEXT
                )
            """)

            # ---- Смены ----
            cur.execute("""
                CREATE TABLE IF NOT EXISTS shifts (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    shift_no        INTEGER,
                    opened_at       TEXT,
                    closed_at       TEXT,
                    opened_by       TEXT,
                    total_receipts  INTEGER DEFAULT 0,
                    total_sell      REAL    DEFAULT 0,
                    total_return    REAL    DEFAULT 0
                )
            """)

            conn.commit()

    # ================================================================
    # Кассиры
    # ================================================================

    def get_cashiers(self, active_only: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM cashiers"
        if active_only:
            sql += " WHERE active=1"
        sql += " ORDER BY name"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def add_cashier(self, name: str, pin: str = "", role: str = "cashier", position: str = "", inn: str = "") -> int:
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO cashiers (name, pin, role, position, inn) VALUES (?,?,?,?,?)",
                (name.strip(), pin.strip(), role, position.strip(), inn.strip())
            )
            conn.commit()
            return cur.lastrowid or 0

    def update_cashier(self, cashier_id: int, name: str, pin: str, role: str, position: str = "", inn: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE cashiers SET name=?, pin=?, role=?, position=?, inn=? WHERE id=?",
                (name.strip(), pin.strip(), role, position.strip(), inn.strip(), cashier_id)
            )
            conn.commit()

    def delete_cashier(self, cashier_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE cashiers SET active=0 WHERE id=?", (cashier_id,))
            conn.commit()

    # ================================================================
    # Товары
    # ================================================================

    def get_goods(self, active_only: bool = True, search: str = "") -> list[dict[str, Any]]:
        params: list[str] = []
        sql = "SELECT * FROM goods WHERE 1=1"
        if active_only:
            sql += " AND active=1"
        if search:
            sql += " AND (name LIKE ? OR barcode LIKE ?)"
            params += [f"%{search}%", f"%{search}%"]
        sql += " ORDER BY name"
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_good_by_barcode(self, barcode: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM goods WHERE barcode=? AND active=1 LIMIT 1",
                (barcode,)
            ).fetchone()
            return dict(row) if row else None

    def add_good(self, name: str, price: float, vat: str = "НДС не обл.", department: int = 1, barcode: str = "", unit: str = "шт", code: str = "", item_type: str = "Товар") -> int:
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO goods (name, price, vat, department, barcode, unit, code, item_type) VALUES (?,?,?,?,?,?,?,?)",
                (name.strip(), float(price), vat, int(department), barcode.strip(), unit.strip(), code.strip(), item_type)
            )
            conn.commit()
            return cur.lastrowid or 0

    def update_good(self, good_id: int, name: str, price: float, vat: str, department: int, barcode: str, unit: str, code: str = "", item_type: str = "Товар") -> None:
        with self._connect() as conn:
            conn.execute("""
                UPDATE goods SET name=?, price=?, vat=?, department=?, barcode=?, unit=?, code=?, item_type=?
                WHERE id=?
            """, (name.strip(), float(price), vat, int(department),
                  barcode.strip(), unit.strip(), code.strip(), item_type, good_id))
            conn.commit()

    def delete_good(self, good_id: int) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE goods SET active=0 WHERE id=?", (good_id,))
            conn.commit()

    # ================================================================
    # Чеки
    # ================================================================

    def save_receipt(self, cashier: str, shift_no: int, receipt_no: int, doc_no: int, receipt_type: int,
                     total: float, payment_cash: float, payment_elec: float, items: list[dict[str, Any]]) -> int:
        ts = datetime.now().isoformat(sep=" ", timespec="seconds")
        items_json = json.dumps(items, ensure_ascii=False)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO receipts
                (created_at, cashier, shift_no, receipt_no, doc_no, receipt_type,
                 total, payment_cash, payment_elec, items_json)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            """, (ts, cashier, shift_no, receipt_no, doc_no, receipt_type,
                  total, payment_cash, payment_elec, items_json))
            conn.commit()
            return cur.lastrowid or 0

    def get_receipts(self, limit: int = 200, date_from: Optional[str] = None, date_to: Optional[str] = None, cashier: Optional[str] = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM receipts WHERE 1=1"
        params: list[Any] = []
        if date_from:
            sql += " AND created_at >= ?"
            params.append(date_from)
        if date_to:
            sql += " AND created_at <= ?"
            params.append(date_to)
        if cashier:
            sql += " AND cashier = ?"
            params.append(cashier)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            result: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["items"] = json.loads(d.get("items_json") or "[]")
                result.append(d)
            return result

    def get_receipt(self, receipt_id: int) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM receipts WHERE id=?", (receipt_id,)
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["items"] = json.loads(d.get("items_json") or "[]")
            return d

    def mark_receipt_returned(self, receipt_id: int, return_id: Optional[int] = None) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE receipts SET is_returned=1, return_id=? WHERE id=?",
                (return_id, receipt_id)
            )
            conn.commit()

    # ================================================================
    # Операции (журнал)
    # ================================================================

    def add_operation(self, op_type: str, op_subtype: Optional[str] = None, amount: float = 0.0, payment_type: Optional[str] = None,
                      details: Optional[str] = None, cashier: Optional[str] = None, receipt_no: Optional[int] = None, doc_no: Optional[int] = None,
                      result: str = "OK", error_text: Optional[str] = None) -> int:
        ts = datetime.now().isoformat(sep=" ", timespec="seconds")
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO operations
                (timestamp, op_type, op_subtype, amount, payment_type, details,
                 cashier, receipt_no, doc_no, result, error_text)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
            """, (ts, op_type, op_subtype, amount, payment_type,
                  details if isinstance(details, str) else json.dumps(details, ensure_ascii=False),
                  cashier, receipt_no, doc_no, result, error_text))
            conn.commit()
            return cur.lastrowid or 0

    def get_operations(self, limit: int = 200, op_type: Optional[str] = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM operations WHERE 1=1"
        params: list[Any] = []
        if op_type:
            sql += " AND op_type=?"
            params.append(op_type)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    # ================================================================
    # События (лог)
    # ================================================================

    def add_event(self, level: str, message: str, source: str = "KKM") -> None:
        ts = datetime.now().isoformat(sep=" ", timespec="seconds")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO events (timestamp, level, source, message) VALUES (?,?,?,?)",
                (ts, level, source, message)
            )
            conn.commit()

    def get_events(self, limit: int = 300) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ================================================================
    # Смены
    # ================================================================

    def open_shift_record(self, shift_no: int, opened_by: str) -> int:
        ts = datetime.now().isoformat(sep=" ", timespec="seconds")
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO shifts (shift_no, opened_at, opened_by) VALUES (?,?,?)",
                (shift_no, ts, opened_by)
            )
            conn.commit()
            return cur.lastrowid or 0

    def close_shift_record(self, shift_no: int, totals: dict[str, Any]) -> None:
        ts = datetime.now().isoformat(sep=" ", timespec="seconds")
        with self._connect() as conn:
            conn.execute("""
                UPDATE shifts SET closed_at=?, total_receipts=?, total_sell=?, total_return=?
                WHERE shift_no=? AND closed_at IS NULL
            """, (ts, totals.get("receipts", 0), totals.get("sell", 0.0),
                  totals.get("return", 0.0), shift_no))
            conn.commit()

    def get_shifts(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM shifts ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()]