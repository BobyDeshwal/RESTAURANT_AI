from typing import Any

from db import (
    cancel_order as db_cancel_order,
    check_item_availability as db_check_item_availability,
    check_order_feasibility as db_check_order_feasibility,
    create_order as db_create_order,
    get_order_status as db_get_order_status,
    modify_order as db_modify_order,
    update_order_status as db_update_order_status,
)


def check_item_availability(item_name: str, qty: int) -> dict[str, Any]:
    return db_check_item_availability(item_name, qty)


def check_order_feasibility(items: list[dict[str, Any]]) -> dict[str, Any]:
    return db_check_order_feasibility(items)


def create_order(items: list[dict[str, Any]], thread_id: str) -> dict[str, Any]:
    return db_create_order(thread_id, items)


def modify_order(order_id: int, new_items: list[dict[str, Any]]) -> dict[str, Any]:
    return db_modify_order(order_id, new_items)


def get_order_status(order_id: int) -> dict[str, Any]:
    return db_get_order_status(order_id)


def update_order_status(order_id: int, decision: str, note: str | None = None) -> dict[str, Any]:
    return db_update_order_status(order_id, decision, note)


def cancel_order(order_id: int) -> dict[str, Any]:
    return db_cancel_order(order_id)
