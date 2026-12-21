from __future__ import annotations


class ShopError(Exception):
    """Base error for expected business failures."""


class ValidationError(ShopError):
    def __init__(self, field: str, message: str) -> None:
        super().__init__(message)
        self.field = field
        self.message = message


class StockError(ShopError):
    def __init__(self, message: str, product_title: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.product_title = product_title


class CartError(ShopError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class OrderError(ShopError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message
