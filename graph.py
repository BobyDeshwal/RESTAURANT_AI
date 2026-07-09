import re
import sqlite3
from typing import Any, Optional

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import MessagesState, add_messages
from langgraph.types import Command, interrupt

from db import get_menu_items, get_menu_lookup
from tools import (
    cancel_order,
    check_item_availability,
    check_order_feasibility,
    create_order,
    get_order_status,
    modify_order,
    update_order_status,
)


class RestaurantState(MessagesState):
    current_order: Optional[dict[str, Any]]
    pending_approval: bool
    tool_calls: list[dict[str, Any]]
    last_tool_result: Optional[dict[str, Any]]
    manager_decision: Optional[dict[str, Any]]
    thread_id: str


def extract_items_from_text(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    text = text.lower()
    menu_lookup = get_menu_lookup()
    menu_names = sorted(menu_lookup.keys(), key=len, reverse=True)
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    unknown_items: list[str] = []
    seen_unknown: set[str] = set()

    for name in menu_names:
        if name in text:
            qty_match = re.search(rf"(\d+)\s*(?:x\s*)?{re.escape(name)}", text)
            qty = int(qty_match.group(1)) if qty_match else 1
            if name not in seen:
                results.append({"item": menu_lookup[name]["name"], "qty": qty})
                seen.add(name)

    words = re.findall(r"[a-z]+", text)
    stopwords = {"a", "an", "and", "i", "i'd", "i'll", "i'm", "id", "it", "me", "my", "of", "please", "the", "to", "want", "with", "order", "orders"}
    for word in words:
        if word in stopwords or word.isdigit():
            continue
        if word in menu_lookup:
            continue
        if word.endswith("s") and word[:-1] in menu_lookup:
            continue
        if word not in seen_unknown:
            unknown_items.append(word)
            seen_unknown.add(word)

    return results, unknown_items


def build_modified_items(text: str, current_items: list[dict[str, Any]]) -> Optional[list[dict[str, Any]]]:
    lowered = text.lower()
    if not current_items:
        return None

    items_by_name = {item["item"].lower(): item for item in current_items}
    new_items = [dict(item) for item in current_items]

    if "remove" in lowered:
        for item in list(new_items):
            if item["item"].lower() in lowered:
                new_items.remove(item)
        return new_items

    if "add" in lowered:
        added_items, unknown_items = extract_items_from_text(text)
        if not added_items:
            return None
        for entry in added_items:
            existing = next((item for item in new_items if item["item"].lower() == entry["item"].lower()), None)
            if existing:
                existing["qty"] += entry["qty"]
            else:
                new_items.append(entry)
        return new_items

    return None


def agent_node(state: RestaurantState) -> dict[str, Any]:
    messages = state.get("messages", [])
    if not messages:
        return {"messages": [AIMessage(content="Hello! I can take a food order, check status, or help update an existing order.")]}

    human_messages = [m for m in messages if isinstance(m, HumanMessage) or getattr(m, "type", None) == "human"]
    last_message = human_messages[-1] if human_messages else messages[-1]
    user_text = last_message.content if hasattr(last_message, "content") else str(last_message)

    if state.get("last_tool_result"):
        source = state["last_tool_result"].get("source")
        if source == "update_order_status":
            return {
                "messages": [AIMessage(content=state["last_tool_result"].get("message", "Your order status has been updated."))],
                "last_tool_result": None,
            }
        if source == "get_order_status":
            order_status = state["last_tool_result"]
            item_list = ", ".join(f"{item['qty']} {item['item']}" for item in order_status.get("items", []))
            return {
                "messages": [
                    AIMessage(
                        content=order_status.get(
                            "message",
                            f"Order #{order_status.get('order_id')} is {order_status.get('status', 'unknown')}. Items: {item_list}.",
                        )
                    )
                ],
                "last_tool_result": None,
            }
        if source == "cancel_order":
            return {
                "messages": [AIMessage(content=state["last_tool_result"].get("message", "Your order has been cancelled."))],
                "last_tool_result": None,
            }
        if source == "check_order_feasibility":
            feasibility = state["last_tool_result"]
            if feasibility.get("is_feasible"):
                return {
                    "tool_calls": [
                        {
                            "name": "create_order",
                            "args": {"items": feasibility.get("items", []), "thread_id": state.get("thread_id", "default")},
                        }
                    ],
                    "last_tool_result": None,
                }
            return {
                "messages": [AIMessage(content=feasibility.get("message", "That order is not feasible right now."))],
                "last_tool_result": None,
            }
        return {
            "messages": [AIMessage(content=state["last_tool_result"].get("message", "Your request was processed."))],
            "last_tool_result": None,
        }

    lowered = user_text.lower()
    if any(keyword in lowered for keyword in ["cancel", "cancel order", "cancel my order", "abort"]):
        current_order = state.get("current_order") or {}
        order_id = current_order.get("order_id")
        if order_id is None:
            id_match = re.search(r"(?:order\s*#?\s*)(\d+)", user_text)
            if id_match:
                order_id = int(id_match.group(1))
        if order_id is None:
            return {"messages": [AIMessage(content="I don’t see an active order to cancel. Mention an order number or place a new order first.")]}
        return {"tool_calls": [{"name": "cancel_order", "args": {"order_id": order_id}}]}

    if any(keyword in lowered for keyword in ["show me menu", "show menu", "menu", "display menu"]):
        menu_items = get_menu_items()
        menu_text = ", ".join(f"{item['name']} ({item['available_qty']} available)" for item in menu_items)
        return {"messages": [AIMessage(content=f"Menu items: {menu_text}" )]}

    if any(keyword in lowered for keyword in ["status", "what's the status", "what is the status", "check status"]):
        current_order = state.get("current_order") or {}
        order_id = None
        if current_order.get("order_id"):
            order_id = current_order["order_id"]
        else:
            id_match = re.search(r"(\d+)", user_text)
            if id_match:
                order_id = int(id_match.group(1))
        if order_id is None:
            return {"messages": [AIMessage(content="I don’t see an active order to check. Start a new order or mention an order number.")]}
        return {"tool_calls": [{"name": "get_order_status", "args": {"order_id": order_id}}]}

    current_order = state.get("current_order") or {}
    if current_order.get("order_id") and any(keyword in lowered for keyword in ["modify", "remove", "add", "change", "actually"]):
        updated_items = build_modified_items(user_text, current_order.get("items", []))
        if updated_items is None:
            return {"messages": [AIMessage(content="I can help adjust your current order. Try saying, for example, ‘remove the fries’ or ‘add a coke’. ")]}
        return {
            "tool_calls": [
                {
                    "name": "modify_order",
                    "args": {"order_id": current_order["order_id"], "new_items": updated_items},
                }
            ]
        }

    items, unknown_items = extract_items_from_text(user_text)
    if unknown_items:
        return {
            "messages": [
                AIMessage(
                    content=f"I can’t add {', '.join(unknown_items)} because it isn’t on the menu. Please choose from: burger, fries, coke, salad, pizza."
                )
            ]
        }

    if not items:
        return {"messages": [AIMessage(content="I can take an order like ‘2 burgers and 1 coke’. Please tell me what you want.")]}

    return {
        "tool_calls": [
            {
                "name": "check_order_feasibility",
                "args": {"items": items},
            }
        ]
    }


def tools_node(state: RestaurantState) -> dict[str, Any]:
    tool_calls = state.get("tool_calls", [])
    if not tool_calls:
        return {"tool_calls": []}

    tool_call = tool_calls[0]
    tool_name = tool_call["name"]
    args = tool_call.get("args", {})

    if tool_name == "check_item_availability":
        result = check_item_availability(args.get("item_name"), args.get("qty", 1))
    elif tool_name == "check_order_feasibility":
        result = check_order_feasibility(args.get("items", []))
    elif tool_name == "create_order":
        result = create_order(args.get("items", []), args.get("thread_id", state.get("thread_id", "default")))
    elif tool_name == "modify_order":
        result = modify_order(args.get("order_id"), args.get("new_items", []))
    elif tool_name == "get_order_status":
        result = get_order_status(args.get("order_id"))
    elif tool_name == "update_order_status":
        result = update_order_status(args.get("order_id"), args.get("decision", "reject"), args.get("note"))
    elif tool_name == "cancel_order":
        result = cancel_order(args.get("order_id"))
    else:
        result = {"message": f"Unknown tool: {tool_name}"}

    next_state: dict[str, Any] = {
        "tool_calls": [],
        "last_tool_result": {"source": tool_name, **result},
    }

    if tool_name in {"create_order", "modify_order"}:
        next_state["pending_approval"] = True
        next_state["current_order"] = {
            "order_id": result.get("order_id"),
            "items": result.get("items", []),
            "status": result.get("status", "PENDING_APPROVAL"),
        }
    elif tool_name == "get_order_status":
        next_state["current_order"] = {
            "order_id": result.get("order_id"),
            "items": result.get("items", []),
            "status": result.get("status"),
        }
    elif tool_name == "update_order_status":
        next_state["pending_approval"] = False
        next_state["current_order"] = {
            "order_id": result.get("order_id"),
            "items": result.get("items", []),
            "status": result.get("status"),
        }
        next_state["manager_decision"] = None
    elif tool_name == "cancel_order":
        next_state["pending_approval"] = False
        next_state["current_order"] = {
            "order_id": result.get("order_id"),
            "items": result.get("items", []),
            "status": result.get("status"),
        }
    else:
        next_state["pending_approval"] = False

    return next_state


def manager_review_node(state: RestaurantState) -> dict[str, Any]:
    current_order = state.get("current_order") or {}
    order_id = current_order.get("order_id")
    if state.get("manager_decision"):
        decision = state["manager_decision"]
        return {
            "messages": [AIMessage(content=f"Manager {decision['decision']}d order #{order_id}.")],
            "tool_calls": [
                {
                    "name": "update_order_status",
                    "args": {
                        "order_id": order_id,
                        "decision": decision["decision"],
                        "note": decision.get("note"),
                    },
                }
            ],
            "manager_decision": None,
        }

    decision = interrupt({
        "type": "manager_review",
        "order_id": order_id,
        "message": f"Please approve or reject order #{order_id}.",
    })
    return {
        "messages": [AIMessage(content=f"Waiting for manager decision for order #{order_id}.")],
        "manager_decision": decision,
    }


def route_agent(state: RestaurantState) -> str:
    if state.get("tool_calls"):
        return "tools"
    return END


def route_tools(state: RestaurantState) -> str:
    if state.get("pending_approval") and state.get("current_order"):
        return "manager_review"
    return "agent"


def route_manager_review(state: RestaurantState) -> str:
    if state.get("tool_calls") or state.get("manager_decision"):
        return "tools"
    return END


def build_graph() -> Any:
    workflow = StateGraph(RestaurantState)
    workflow.add_node("agent", agent_node)
    workflow.add_node("tools", tools_node)
    workflow.add_node("manager_review", manager_review_node)

    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges("agent", route_agent, {"tools": "tools", END: END})
    workflow.add_conditional_edges("tools", route_tools, {"manager_review": "manager_review", "agent": "agent", END: END})
    workflow.add_conditional_edges("manager_review", route_manager_review, {"tools": "tools", END: END})

    conn = sqlite3.connect("checkpoints.sqlite", check_same_thread=False)
    saver = SqliteSaver(conn)
    return workflow.compile(checkpointer=saver)


def render_mermaid() -> str:
    graph = build_graph()
    return graph.get_graph().draw_mermaid()
