import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Iterator

from config import DATABASE_PATH


@dataclass
class Trip:
    id: int
    user_id: int
    name: str
    from_country: str
    to_country: str
    home_currency: str
    dest_currency: str
    rate_dest_per_home: float
    balance_home: float
    balance_dest: float
    created_at: str


@dataclass
class Expense:
    id: int
    trip_id: int
    amount_dest: float
    amount_home: float
    created_at: str


def _row_to_trip(row: sqlite3.Row) -> Trip:
    return Trip(
        id=row["id"],
        user_id=row["user_id"],
        name=row["name"],
        from_country=row["from_country"],
        to_country=row["to_country"],
        home_currency=row["home_currency"],
        dest_currency=row["dest_currency"],
        rate_dest_per_home=row["rate_dest_per_home"],
        balance_home=row["balance_home"],
        balance_dest=row["balance_dest"],
        created_at=row["created_at"],
    )


def _row_to_expense(row: sqlite3.Row) -> Expense:
    return Expense(
        id=row["id"],
        trip_id=row["trip_id"],
        amount_dest=row["amount_dest"],
        amount_home=row["amount_home"],
        created_at=row["created_at"],
    )


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                active_trip_id INTEGER
            );

            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                from_country TEXT NOT NULL,
                to_country TEXT NOT NULL,
                home_currency TEXT NOT NULL,
                dest_currency TEXT NOT NULL,
                rate_dest_per_home REAL NOT NULL,
                balance_home REAL NOT NULL,
                balance_dest REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS expenses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trip_id INTEGER NOT NULL,
                amount_dest REAL NOT NULL,
                amount_home REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (trip_id) REFERENCES trips(id)
            );
            """
        )


def ensure_user(user_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO users (user_id, active_trip_id) VALUES (?, NULL)",
            (user_id,),
        )


def get_active_trip_id(user_id: int) -> int | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT active_trip_id FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if row and row["active_trip_id"]:
            return int(row["active_trip_id"])
    return None


def set_active_trip(user_id: int, trip_id: int | None) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET active_trip_id = ? WHERE user_id = ?",
            (trip_id, user_id),
        )


def create_trip(
    user_id: int,
    name: str,
    from_country: str,
    to_country: str,
    home_currency: str,
    dest_currency: str,
    rate_dest_per_home: float,
    balance_home: float,
    balance_dest: float,
) -> Trip:
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO trips (
                user_id, name, from_country, to_country,
                home_currency, dest_currency, rate_dest_per_home,
                balance_home, balance_dest, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                name,
                from_country,
                to_country,
                home_currency,
                dest_currency,
                rate_dest_per_home,
                balance_home,
                balance_dest,
                created_at,
            ),
        )
        trip_id = cursor.lastrowid
        conn.execute(
            "UPDATE users SET active_trip_id = ? WHERE user_id = ?",
            (trip_id, user_id),
        )
    return get_trip(trip_id)


def get_trip(trip_id: int) -> Trip | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
        return _row_to_trip(row) if row else None


def get_user_trips(user_id: int) -> list[Trip]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM trips WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
        return [_row_to_trip(row) for row in rows]


def get_active_trip(user_id: int) -> Trip | None:
    trip_id = get_active_trip_id(user_id)
    if trip_id is None:
        return None
    return get_trip(trip_id)


def update_trip_rate(trip_id: int, rate_dest_per_home: float) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE trips SET rate_dest_per_home = ? WHERE id = ?",
            (rate_dest_per_home, trip_id),
        )


def update_trip_balances(
    trip_id: int, balance_home: float, balance_dest: float
) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE trips SET balance_home = ?, balance_dest = ? WHERE id = ?",
            (balance_home, balance_dest, trip_id),
        )


def add_expense(
    trip_id: int, amount_dest: float, amount_home: float
) -> Expense:
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO expenses (trip_id, amount_dest, amount_home, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (trip_id, amount_dest, amount_home, created_at),
        )
        expense_id = cursor.lastrowid
        row = conn.execute(
            "SELECT * FROM expenses WHERE id = ?", (expense_id,)
        ).fetchone()
        return _row_to_expense(row)


def get_trip_expenses(trip_id: int, limit: int = 50) -> list[Expense]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM expenses
            WHERE trip_id = ?
            ORDER BY created_at DESC
            LIMIT ?
            """,
            (trip_id, limit),
        ).fetchall()
        return [_row_to_expense(row) for row in rows]
