from pydantic import BaseModel, Field


class Restaurant(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class UserProfile(BaseModel):
    diet: str | None = None
    allergens: list[str] = Field(default_factory=list)
    city: str


class CartLine(BaseModel):
    dish_id: str
    quantity: int


class Cart(BaseModel):
    id: str
    lines: list[CartLine] = Field(default_factory=list)
    subtotal: int


class Order(BaseModel):
    id: str
    cart: Cart
    status: str


class Confirmation(BaseModel):
    order_id: str
    confirmed: bool
