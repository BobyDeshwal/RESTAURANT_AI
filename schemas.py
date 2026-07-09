from pydantic import BaseModel

# === shared fields ===
class Order(BaseModel):
    order_id : int
    item_id: int
    quantity: int
    customer_thread_id: str
    status: str
    created_at: str
    updated_at: str

class Item(BaseModel):
    name: str
    item_id: str
    price: int
    available_qty: int
    is_active: bool = True

class Customer(BaseModel):
    customer_thread_id: str
    customer_name: str


class StatusResponse(BaseModel):
    status: str
    order_id : int

class checkItemAvailabilityResponse(BaseModel):
    is_active: bool = True
    message: str | None = None


class modifyOrderResponse(Order):
    new_items: list[dict]
    status: str

class getOrderStatusResponse(BaseModel):
    order_id: int
    status: str

class updateOrderStatusResponse(BaseModel):
    order_id: int
    status: str