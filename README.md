# Project Summary: Restaurant Ordering System with HITL Approval

This document outlines the system architecture, code walkthrough, design choices, and key technical concepts of the Restaurant Ordering System with Human-in-the-Loop (HITL) approval.

---

## 1. System Architecture & Flow Diagram
The application is structured into a stateful workflow managed by LangGraph, a command-line interface (CLI) that routes interactions between customers and managers, and SQLite databases for storage of business data and execution checkpoints.

### Architecture Topology
```
                      +----------------------------------------------+
                      |                 CLI Console                  |
                      |                  (main.py)                   |
                      +----------------------+-----------------------+
                                             |
                                        Python Calls
                                             v
                      +----------------------------------------------+
                      |              LangGraph Workflow              |
                      |                  (graph.py)                  |
                      +-----+----------------+-----------------+-----+
                            |                |                 |
                   Direct SQL Reads    Agent Message     Decision Resumes
                            |            Invocations           |
                            v                v                 v
                +-----------+-----+   +------+------+   +------+------+
                |   Business DB   |   |   Agent     |   |  LangGraph  |
                |  (restaurant.db)|   |   Node      |   |  Interrupt  |
                |                 |   |  (graph.py) |   |  Resumer    |
                +-----------------+   +------+------+   +------+------+
                                           |                 |
                                        Tool Calls      State Continuation
                                           v                 v
                                     +------+-----------------+------+
                                     |         Agent Tools           |
                                     |         (tools.py)            |
                                     +-------------------------------+
```

### End-to-End Workflow Flowchart Node-to-Code Mapping Reference

| Flow Node | Operational Description | File Link | Function / Symbol Link |
| :--- | :--- | :--- | :--- |
| **CLI / Input** | Customer terminal inputs and interaction | [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py) | [chat_loop()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py#L9) |
| **Graph** | Direct invocation of the stateful LangGraph workflow | [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py) | `graph.invoke()` |
| **Agent** | Evaluating rules/heuristics to parse inputs and set up tool invocations | [graph.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py) | [agent_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L95) |
| **Tools** | Routing execution of business tools called by the agent | [graph.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py)<br>[tools.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py) | [tools_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L218)<br>[check_item_availability()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L14)<br>[check_order_feasibility()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L18)<br>[create_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L22)<br>[modify_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L26)<br>[get_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L30)<br>[update_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L34)<br>[cancel_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L38) |
| **HITL / Resume** | Pauses execution with `interrupt()`, waiting for manager response | [graph.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py) | [manager_review_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L283) |
| **CLI Decision** | CLI prompts the manager for a decision when an interrupt is hit | [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py) | [chat_loop()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py#L9) |
| **Resume** | Resumes graph execution at the checkpointer with the decision payload | [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py) | `graph.invoke(Command(resume=...))` |

---

## 2. Core Approach & Rationale
We selected a specific layout and logic to guarantee correctness, auditability, and speed:

*   **CLI loop in `main.py` for routing:** Provides a simple, direct interface to interact with the LLM-backed state machine. It handles both customer dialogue and real-time manager input prompts whenever an interrupt occurs.
*   **LangGraph with SQLite Saver for Checkpointing:** LangGraph manages stateful conversations and decision loops. Using `checkpoints.sqlite` with `SqliteSaver` allows the application to persist conversational frames (including message histories, active orders, and the interrupt cursor) across interactions.
*   **Dual-Database Design:**
    *   `restaurant.db`: Stores transactional business data (menu items, order statuses, created timestamps, manager notes).
    *   `checkpoints.sqlite`: Stores raw serialized graph execution states and frames managed by LangGraph.
    *   *Why?* This separation of concerns ensures that business reporting and auditing can be run on clean, standard tables without reading convoluted binary/JSON blobs inside the graph checkpoint tables.
*   **Privilege Separation (Agent Restrictive Tools):** The AI Agent can invoke tools such as checking item availability, checking order feasibility, requesting order creation, requesting order modification, and retrieving order status. However, it cannot directly invoke `update_order_status` to approve/reject an order. Only a manager decision resumed externally via the CLI can execute the manager review node that updates the order status. This prevents jailbreaking where a customer could prompt the agent to self-approve an order.
*   **Restore-then-Recheck Stock Modification Rule:** When an already approved order is modified, the system temporarily restores the original quantities back to stock, then updates the order with the new items and resets the status to `PENDING_APPROVAL` (meaning it requires re-approval before the new stock is deducted). This prevents inventory leaks and race conditions.

---

## 3. Database Schema & Design Rationale
The system operates using a clean relational model in SQLite (`restaurant.db`), completely decoupled from LangGraph's internal checkpointer database (`checkpoints.sqlite`). Below is the detailed database schema, the architectural approach behind it, and why this design was selected.

### Schema Definitions

#### 1. The `menu_items` Table
Stores the catalog of available dishes and their real-time inventory counts.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| **item_id** | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique identifier for each menu item. |
| **name** | TEXT | UNIQUE NOT NULL | Canonical name of the dish (e.g., "burger", "pizza"). |
| **price** | REAL | NOT NULL | The unit price of the menu item. |
| **available_qty** | INTEGER | NOT NULL | The quantity currently in stock. |
| **is_active** | INTEGER | NOT NULL DEFAULT 1 | Soft-deletion flag to activate/deactivate items without breaking historical orders. |

#### 2. The `orders` Table
Stores business-level order transactions, tracking statuses, item configurations, and updates.

| Column | Data Type | Constraints | Description |
| :--- | :--- | :--- | :--- |
| **order_id** | INTEGER | PRIMARY KEY AUTOINCREMENT | Unique integer identifying the order. |
| **customer_thread_id** | TEXT | NOT NULL | The corresponding LangGraph chat thread identifier, establishing a 1:1 mapping between the chat thread and the business order. |
| **items** | TEXT | NOT NULL | A serialized JSON array of ordered items, formatted as: `[{"item": "burger", "qty": 2}]`. |
| **status** | TEXT | NOT NULL | The current operational state (e.g., `PENDING_APPROVAL`, `APPROVED`, `REJECTED`, `CANCELLED`). |
| **manager_note** | TEXT | NULLABLE | Optional review note provided by the manager during approval/rejection. |
| **created_at** | TEXT | NOT NULL | ISO 8601 UTC timestamp of creation. |
| **updated_at** | TEXT | NOT NULL | ISO 8601 UTC timestamp of the last update. |

---

### Architectural Design Approach
We chose a hybrid document-relational design using SQLite to store both traditional relational structures (like `menu_items`) and semi-structured documents (like the serialized items list in `orders`).

#### Why Store items as a JSON String?
*   **Single-Row Atomicity & Transaction Simplicity:** In traditional relational database designs, items in an order are stored in a separate junction table. To retrieve or update an order, the system must perform multi-row inserts and joins. Storing items as a serialized JSON string in a single column ensures that reading and writing orders are completely atomic, single-row SQLite transactions.
*   **Simplified Rollbacks and Updates:** Reverting or updating order structures with JSON is a single query: updating the JSON string field inside the order row. This reduces query complexity and the surface area for database locks.
*   **Data Mismatch Avoidance (Impedance Mismatch):** The LangGraph state and tools communicate using structured JSON objects. Deserializing a JSON column directly into a list of Python dictionaries reduces boilerplates and ORM mappings.

#### Why Separate the Business Database from the LangGraph Checkpoint Saver?
*   `checkpoints.sqlite` is managed by `SqliteSaver` and stores raw binary/JSON state blobs of the agent execution frame (message histories, interrupt cursor, variables).
*   `restaurant.db` is the source of truth for restaurant transactions.
*   *Why not combine them?* LangGraph checkpoints are large and opaque. Kitchen dashboards or business reporting tools cannot easily parse serialized binary/protobuf data. By separating the transactional business tables, dashboards can query real-time data using indexable SQL queries (e.g. `SELECT * FROM orders WHERE status = 'PENDING_APPROVAL'`) without loading the memory-heavy LangGraph runtime environment.

---

### Comparison: Why Not Other Schema Designs?

| Design Alternative | Why it was Considered | Why it was Rejected |
| :--- | :--- | :--- |
| **Fully Normalized Relational Schema** (Separate `order_items` Table) | Standard relational practice; allows SQL-level aggregations on items (e.g., total burgers sold). | **Complex Updates:** Modifying order items requires executing a multi-statement transaction (delete old items, insert new items), increasing complexity and latency. AI agents natively process nested JSON payloads. |
| **NoSQL Document Database** (e.g., MongoDB) | Naturally stores hierarchical, JSON-like objects (orders with nested items) without manual serialization. | **Lack of Embedded Simplicity:** Requires running an external database daemon, managing connection URIs, and increasing infrastructure complexity for a local CLI application. SQLite provides zero-dependency, local file transactions out of the box. |
| **LangGraph Checkpoint-Only Storage** (No Business Database) | Eliminates duplication; all state is already saved inside LangGraph's checkpointer. | **Reporting Blockers:** Historical order statuses and inventory lists would be locked inside serialized blobs in `checkpoints.sqlite`, making it impossible to query with simple SQL. |

---

## 4. File-by-File Code Walkthrough

### 1. [db.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py) (Database Layer)
Provides direct SQLite CRUD capabilities to the business database.
*   **Import Statements:**
    *   `sqlite3`: Standard library SQL driver used to open database connections and execute queries.
    *   `json`: Serializes item quantity dictionaries into string blobs to store within text fields, and deserializes them back to Python lists.
    *   `Path` (from `pathlib`): Resolves database file locations relative to the file.
    *   `datetime` & `timezone`: Fetches the current UTC time for timestamping database order records with ISO 8601 format.
*   **Key Functions:**
    *   [get_connection()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L10): Establishes a database connection with `sqlite3.Row` formatting.
    *   [init_db()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L17): Creates the tables `menu_items` and `orders` if they do not exist and seeds the database with the default menu.
    *   [check_item_availability()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L120): Checks if a single item has sufficient stock.
    *   [check_order_feasibility()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L140): Checks if a batch of items is valid and in-stock.
    *   [deduct_inventory()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L165): Subtracts ordered items from stock.
    *   [restore_inventory()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L178): Restores item quantities back to stock during cancelation or modification of approved orders.
    *   [create_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L191): Inserts a new order into the database under `PENDING_APPROVAL` status.
    *   [modify_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L214): Restores previous quantities if the order was approved, updates the items list, and resets status to `PENDING_APPROVAL`.
    *   [get_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L241): Retrieves order data and deserializes the JSON item lists.
    *   [update_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L250): Updates order status to `APPROVED` (triggers stock deduction) or `REJECTED`.
    *   [cancel_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L284): Restores stock (if `APPROVED`) and transitions the order to `CANCELLED`.

### 2. [tools.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py) (Agent Tools Layer)
Wraps the database functions, acting as the interface boundary for the agent node execution.
*   **Key Functions:**
    *   [check_item_availability()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L14): Wrapper around `db_check_item_availability`.
    *   [check_order_feasibility()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L18): Wrapper around `db_check_order_feasibility`.
    *   [create_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L22): Wrapper around `db_create_order`.
    *   [modify_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L26): Wrapper around `db_modify_order`.
    *   [get_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L30): Wrapper around `db_get_order_status`.
    *   [update_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L34): Wrapper around `db_update_order_status`.
    *   [cancel_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L38): Wrapper around `db_cancel_order`.

### 3. [graph.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py) (LangGraph Agent Flow)
Defines state schemas, nodes, conditional routing, and checkpointers.
*   **Key Classes & Functions:**
    *   [RestaurantState](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L24): State schema subclassing `MessagesState` that tracks messages, `current_order` information, the `pending_approval` flag, tool calls, and manager decisions.
    *   [extract_items_from_text()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L33): Matches menu item names and quantities in user query text using regular expressions.
    *   [build_modified_items()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L66): Handles text adjustments (like "add" or "remove") to construct an updated list of items.
    *   [agent_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L95): Evaluates user messages to decide whether to output a message or trigger a tool call (e.g. `check_order_feasibility`, `modify_order`, `get_order_status`, or `cancel_order`).
    *   [tools_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L218): Executes the requested tool, updates the `current_order` status, and marks `pending_approval` to `True` if an order is created or modified.
    *   [manager_review_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L283): Suspends execution with `interrupt()` and awaits a resume payload. Upon resuming, it triggers `update_order_status` with the manager's decision.
    *   [build_graph()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L332): Constructs the state graph network, connects nodes, compiles it, and mounts it to `SqliteSaver` using `checkpoints.sqlite`.

### 4. [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py) (CLI Gateway)
Runs the interactive command line prompt for order placing, status updates, and handles interrupts to gather manager approvals.
*   **Key Functions:**
    *   [chat_loop()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py#L9): Initiates a new thread ID, takes user prompts, executes `graph.invoke()`, checks if execution is paused on a manager interrupt, prompts the console for approval decision, and resumes with `Command(resume=...)`.

---

## 5. Execution Flow & Connection Details

### 1. Starting a Chat Session
*   **Connection:** Running `python main.py` calls [chat_loop()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py#L9).
*   **Rationale:** Initiates a unique thread ID `customer-demo-<uuid>` and builds the state graph checkpointer pointing to `checkpoints.sqlite`.

### 2. Customer Order Message Ingestion
*   **Connection:** Direct input is captured and passed to `graph.invoke()`.
*   **Rationale:** The user inputs an order request (e.g., "2 burgers and 1 coke"). [agent_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L95) parses this using [extract_items_from_text()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L33) and initiates a tool call to `check_order_feasibility`.

### 3. Feasibility and Creation Transition
*   **Connection:** If feasible, `agent_node` automatically invokes `create_order` inside [tools_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L218).
*   **Rationale:** [create_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L191) writes the transaction row in `restaurant.db` with status `PENDING_APPROVAL` and updates the state.

### 4. Interrupt Suspension (HITL Step)
*   **Connection:** The conditional router `route_tools` detects `pending_approval` is `True` and routes to `manager_review`.
*   **Rationale:** [manager_review_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L283) invokes `interrupt()`. This serializes the state to `checkpoints.sqlite` and raises a `GraphInterrupt`, stopping execution and yielding control back to [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py).

### 5. Collecting Decision & Resuming State
*   **Connection:** [main.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/main.py) detects the interrupt, prompts the user for decision input ("approve" or "reject"), and resumes the workflow with `graph.invoke(Command(resume=payload), config)`.
*   **Rationale:** The payload is fed into [manager_review_node()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L283) which then calls `update_order_status` via the tools node to either deduct inventory (if approved) and set status to `APPROVED`, or transition the order status to `REJECTED` (with no stock deductions).

---

## 6. Technical Viva Questions

### Q1. Why did we choose SQLite for both business data and checkpoints? Why not PostgreSQL or a NoSQL database like MongoDB?
**Answer:**
*   **Embedded Simplicity:** SQLite is serverless and reads/writes directly to local disk files (`restaurant.db` and `checkpoints.sqlite`). It requires zero infrastructure setup or background daemon processes.
*   **ACID Transactions:** For restaurant ordering, maintaining consistency is critical (e.g. avoiding selling the same items twice when stock runs out). SQLite provides full ACID transaction guarantees out-of-the-box.
*   **Why not PostgreSQL or MongoDB?:** PostgreSQL introduces deployment overhead (connection configurations, credentials, container orchestration) that is unnecessary for a rapid prototype or local CLI demonstration. MongoDB lacks embedded simplicity and requires complex configuration to guarantee thread-safe transactional isolation at the same level.

### Q2. How does LangGraph's interrupt() mechanism work under the hood? What happens to the execution thread during the interrupt?
**Answer:**
*   **Execution Pausing:** When `interrupt()` is called within a node, LangGraph captures the current state dictionary and the node's position in the execution graph.
*   **State Checkpointing:** The checkpointer (`SqliteSaver`) writes this captured state frame to `checkpoints.sqlite`. It then raises a `GraphInterrupt` exception that halts the traversal, returning the interrupt payload to the original `.invoke()` call. The execution thread is released immediately and is not held active or blocked.
*   **State Waking (Resume):** When the manager submits their decision, we call `graph.invoke(Command(resume=payload), config)`. LangGraph loads the saved checkpoint from SQLite using the thread ID, restores the state variables, finds the node that was interrupted, and injects the resume payload as the return value of the `interrupt()` function call. Execution resumes from that exact line.

### Q3. Why did we separate the orders business table from the checkpoints LangGraph saver? Why not merge them?
**Answer:**
*   **Separation of Concerns:** The business database (`restaurant.db`) represents the absolute source of truth for restaurant transactions, audits, and menu item stock. The checkpoint database (`checkpoints.sqlite`) manages agent execution metadata (message histories, model trajectories, and internal graph cursor routes).
*   **Database Size and Schema Stability:** Checkpoint database rows contain large serialized binary/JSON state blobs that grow rapidly with conversation histories. Merging this with business data would bloat the business table and make SQL reporting (e.g., "Calculate total revenue by item") difficult and slow. Keeping them separate maintains clean, indexable SQL tables for business queries.

### Q4. How is inventory correctness maintained during the order modification cycle?
**Answer:**
*   **Pre-Deduction Lock:** Inventory stock is only deducted when an order is officially approved and transitions to `APPROVED` status inside [update_order_status()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L250).
*   **Restore-and-Recheck Logic:** If a user modifies an order that was already approved (has status `APPROVED`):
    1.  The previous items' quantities are added back to the menu catalog (restoring stock) via [restore_inventory()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/db.py#L178).
    2.  The modification is saved to the database, and status goes back to `PENDING_APPROVAL`.
    3.  If the manager subsequently approves the updated order, the new quantities are deducted.
*   **No-Deduction Modify:** If the order was modified while it was still `PENDING_APPROVAL` (not yet approved), no stock is restored (since none was deducted yet). The items are updated and stock is checked upon manager approval.

### Q5. Why is the AI agent not allowed to call the update_order_status tool directly?
**Answer:**
*   **Security (Privilege Separation):** Allowing the agent to call the status update tool directly creates a critical security vulnerability. A customer could jailbreak the agent, prompting it to pretend it is the manager and approve their order.
*   **HITL Integration:** By restricting the agent's tool access to check operations and creation/modification requests, we ensure that transitions out of the `PENDING_APPROVAL` state can only occur when the manager decision is resumed via the CLI interface. This forces an explicit external resume command to invoke `update_order_status`, maintaining absolute system control.

### Q6. What is the role of check_same_thread=False when using SQLite in LangGraph?
**Answer:**
*   **Multi-threaded Access Safety:** LangGraph checkpointer commands may run on different threads during execution turns. By default, SQLite connections restrict usage to the thread that created them, raising a `ProgrammingError` if accessed from another thread.
*   **Threading Safety Option:** Passing `check_same_thread=False` disables this thread affinity check. When coupled with transaction-level locks, it enables safe multi-threaded database operations across different execution frames.

### Q7. How does the system parse natural language order changes (like "add a coke" or "remove the fries") in the CLI console?
**Answer:**
*   **NLP Text Analysis:** In [graph.py](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L66-L92), the function [build_modified_items()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/graph.py#L66) processes the text.
*   **Modification Routing:** If the text contains the word "remove", it filters out the specified items from the active order list. If it contains "add", it extracts item names and quantities using regular expressions and either updates the quantity of existing items in the order or adds new ones. This parsed list is then sent directly to [modify_order()](file:///c:/Users/BOBY%20DESHWAL/Desktop/AI-as9/tools.py#L26) to update the record.

