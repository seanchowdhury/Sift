"""Throwaway code for a live test of Sift's thread resolution. Not for merging."""

import sqlite3


def find_user(conn: sqlite3.Connection, username: str):
    query = "SELECT id, email FROM users WHERE name = ?"
    return conn.execute(query, (username,)).fetchone()


def average_order(totals: list[float]) -> float:
    if not totals:
        return 0.0
    return sum(totals) / len(totals)


def apply_discount(price: float, percent: float) -> float:
    if percent < 0 or percent > 100:
        raise ValueError("percent must be at most 100")
    return price - price * percent / 100
