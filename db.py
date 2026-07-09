import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DB_PATH = Path(__file__).with_name("restaurant.db")


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    conn = get_connection()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS menu_items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            price REAL NOT NULL,
            available_qty INTEGER NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            order_id INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_thread_id TEXT NOT NULL,
            items TEXT NOT NULL,
            status TEXT NOT NULL,
            manager_note TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()
    seed_default_menu()


def seed_default_menu() -> None:
    conn = get_connection()
    count = conn.execute("SELECT COUNT(*) AS count FROM menu_items").fetchone()["count"]
    if count:
        conn.close()
        return

    default_items = [
        ("burger", 10.99, 5, 1),
        ("fries", 4.5, 8, 1),
        ("coke", 2.0, 10, 1),
        ("salad", 8.75, 4, 1),
        ("pizza", 12.5, 3, 1),
    ]
    conn.executemany(
        "INSERT INTO menu_items (name, price, available_qty, is_active) VALUES (?, ?, ?, ?)",
        default_items,
    )
    conn.commit()
    conn.close()


def normalize_item_name(item_name: str) -> str:
    return item_name.strip().lower()


def get_menu_items() -> list[dict[str, Any]]:
    conn = get_connection()
    rows = conn.execute(
        "SELECT item_id, name, price, available_qty, is_active FROM menu_items WHERE is_active = 1 ORDER BY name"
    ).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_menu_lookup() -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for item in get_menu_items():
        lookup[normalize_item_name(item["name"])] = item
    return lookup


def row_to_order(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "order_id": row["order_id"],
        "customer_thread_id": row["customer_thread_id"],
        "items": json.loads(row["items"]),
        "status": row["status"],
        "manager_note": row["manager_note"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_current_time() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    menu_lookup = get_menu_lookup()
    for item in items:
        name = normalize_item_name(str(item.get("item", "")))
        qty = int(item.get("qty", 1) or 1)
        if name not in menu_lookup:
            raise ValueError(f"Item '{item.get('item')}' is not on the menu")
        if qty <= 0:
            raise ValueError("Quantity must be positive")
        normalized.append({"item": menu_lookup[name]["name"], "qty": qty})
    return normalized


def check_item_availability(item_name: str, qty: int) -> dict[str, Any]:
    conn = get_connection()
    name = normalize_item_name(item_name)
    row = conn.execute(
        "SELECT name, available_qty, is_active FROM menu_items WHERE name = ?",
        (name,),
    ).fetchone()
    conn.close()
    if not row:
        return {"available": False, "reason": f"'{item_name}' is not on the menu."}
    if row["is_active"] != 1:
        return {"available": False, "reason": f"'{item_name}' is currently inactive."}
    if row["available_qty"] < qty:
        return {
            "available": False,
            "reason": f"Only {row['available_qty']} units of {row['name']} are available, but {qty} was requested.",
        }
    return {"available": True, "reason": f"{qty} {row['name']}(s) can be prepared."}


def check_order_feasibility(items: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        normalized_items = validate_items(items)
    except ValueError as exc:
        return {"is_feasible": False, "message": str(exc), "items": items}

    details: list[str] = []
    for entry in normalized_items:
        availability = check_item_availability(entry["item"], entry["qty"])
        if not availability["available"]:
            return {
                "is_feasible": False,
                "message": availability["reason"],
                "items": normalized_items,
            }
        details.append(f"{entry['qty']} x {entry['item']}")

    return {
        "is_feasible": True,
        "message": "Order is feasible and ready for approval.",
        "items": normalized_items,
        "details": details,
    }


def deduct_inventory(items: list[dict[str, Any]]) -> None:
    conn = get_connection()
    for entry in items:
        name = normalize_item_name(entry["item"])
        qty = int(entry.get("qty", 1) or 1)
        conn.execute(
            "UPDATE menu_items SET available_qty = available_qty - ? WHERE name = ?",
            (qty, name),
        )
    conn.commit()
    conn.close()


def restore_inventory(items: list[dict[str, Any]]) -> None:
    conn = get_connection()
    for entry in items:
        name = normalize_item_name(entry["item"])
        qty = int(entry.get("qty", 1) or 1)
        conn.execute(
            "UPDATE menu_items SET available_qty = available_qty + ? WHERE name = ?",
            (qty, name),
        )
    conn.commit()
    conn.close()


def create_order(customer_thread_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    validated_items = validate_items(items)
    now = get_current_time()
    conn = get_connection()
    conn.execute(
        """
        INSERT INTO orders (customer_thread_id, items, status, manager_note, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (customer_thread_id, json.dumps(validated_items), "PENDING_APPROVAL", None, now, now),
    )
    order_id = conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    conn.commit()
    conn.close()
    return {
        "order_id": order_id,
        "customer_thread_id": customer_thread_id,
        "items": validated_items,
        "status": "PENDING_APPROVAL",
        "message": f"Your order #{order_id} is pending manager approval.",
    }


def modify_order(order_id: int, new_items: list[dict[str, Any]]) -> dict[str, Any]:
    validated_items = validate_items(new_items)
    conn = get_connection()
    existing = conn.execute("SELECT items, status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if not existing:
        conn.close()
        raise ValueError(f"Order {order_id} does not exist")

    previous_items = json.loads(existing["items"])
    if existing["status"] == "APPROVED":
        restore_inventory(previous_items)

    now = get_current_time()
    conn.execute(
        "UPDATE orders SET items = ?, status = ?, manager_note = ?, updated_at = ? WHERE order_id = ?",
        (json.dumps(validated_items), "PENDING_APPROVAL", None, now, order_id),
    )
    conn.commit()
    conn.close()
    return {
        "order_id": order_id,
        "items": validated_items,
        "status": "PENDING_APPROVAL",
        "message": f"Order #{order_id} has been updated and sent back for manager approval.",
    }


def get_order_status(order_id: int) -> dict[str, Any]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    conn.close()
    if not row:
        raise ValueError(f"Order {order_id} does not exist")
    return row_to_order(row)


def update_order_status(order_id: int, decision: str, note: str | None = None) -> dict[str, Any]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if not row:
        conn.close()
        raise ValueError(f"Order {order_id} does not exist")

    status = "APPROVED" if decision.lower() == "approve" else "REJECTED"
    items = json.loads(row["items"])
    if status == "APPROVED" and row["status"] != "APPROVED":
        deduct_inventory(items)

    now = get_current_time()
    conn.execute(
        "UPDATE orders SET status = ?, manager_note = ?, updated_at = ? WHERE order_id = ?",
        (status, note or "", now, order_id),
    )
    conn.commit()
    conn.close()
    if status == "APPROVED":
        return {
            "order_id": order_id,
            "status": "APPROVED",
            "message": f"Order #{order_id} was approved and is now cooking.",
            "items": items,
        }
    return {
        "order_id": order_id,
        "status": "REJECTED",
        "message": f"Order #{order_id} was rejected. Please try again with a different request.",
        "items": items,
    }


def cancel_order(order_id: int) -> dict[str, Any]:
    conn = get_connection()
    row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
    if not row:
        conn.close()
        raise ValueError(f"Order {order_id} does not exist")

    status = row["status"]
    items = json.loads(row["items"])
    if status == "CANCELLED":
        conn.close()
        return {
            "order_id": order_id,
            "status": "CANCELLED",
            "message": f"Order #{order_id} is already cancelled.",
            "items": items,
        }

    if status == "APPROVED":
        restore_inventory(items)

    now = get_current_time()
    conn.execute(
        "UPDATE orders SET status = ?, updated_at = ? WHERE order_id = ?",
        ("CANCELLED", now, order_id),
    )
    conn.commit()
    conn.close()
    return {
        "order_id": order_id,
        "status": "CANCELLED",
        "message": f"Order #{order_id} has been cancelled.",
        "items": items,
    }


init_db()
