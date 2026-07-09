import uuid

from langchain_core.messages import HumanMessage
from langgraph.types import Command

from graph import build_graph


def chat_loop() -> None:
    graph = build_graph()
    thread_id = f"customer-demo-{uuid.uuid4().hex}"
    config = {"configurable": {"thread_id": thread_id}}

    print("Restaurant agent ready. Type 'quit' to exit.")
    while True:
        try:
            user_input = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nGoodbye!")
            break

        if user_input.lower() in {"quit", "exit"}:
            print("Goodbye!")
            break

        result = graph.invoke(
            {"messages": [HumanMessage(content=user_input)], "thread_id": thread_id},
            config=config,
        )
        if result.get("__interrupt__"):
            try:
                manager_input = input("Manager decision (approve/reject + optional note): ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nGoodbye!")
                break
            parts = manager_input.split(" ", 1)
            decision = parts[0].lower()
            note = parts[1] if len(parts) > 1 else None
            if decision not in {"approve", "reject"}:
                print("Manager decision must be 'approve' or 'reject'.")
                continue
            resumed = graph.invoke(
                Command(resume={"decision": decision, "note": note}),
                config=config,
            )
            result = resumed

        ai_messages = [m for m in result.get("messages", []) if getattr(m, "type", None) == "ai"]
        if ai_messages:
            print(f"Agent: {ai_messages[-1].content}")
        else:
            print("Agent: I’m ready to help.")


if __name__ == "__main__":
    chat_loop()
