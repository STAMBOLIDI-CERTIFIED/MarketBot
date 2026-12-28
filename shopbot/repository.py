from __future__ import annotations

import json
from typing import Any

from .db import Database
from .errors import CartError, StockError
from .models import (
    CartLine,
    Category,
    Customer,
    DeliverySize,
    Order,
    OrderItem,
    Product,
    Session,
    Totals,
)
from .utils import now_ts


PRODUCT_FIELDS = {
    "category_id",
    "title",
    "description",
    "price_kopecks",
    "discount_percent",
    "stock",
    "photo_file_id",
    "colors_note",
    "option_kind",
    "option_choices",
    "option_prices",
    "photo_paths",
    "delivery_size",
    "is_active",
}


def _json_list(value: Any) -> str:
    if isinstance(value, str):
        return value
    if value is None:
        return "[]"
    return json.dumps([str(item) for item in value], ensure_ascii=False)


def _json_prices(value: Any) -> str:
    if isinstance(value, str):
        return value
    if not value:
        return "{}"
    return json.dumps(
        {str(key): int(price) for key, price in value.items()},
        ensure_ascii=False,
    )


class Repository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---------- categories ----------

    def categories(self, active_only: bool = False) -> list[Category]:
        where = "WHERE is_active = 1" if active_only else ""
        rows = self.db.fetchall(
            f"SELECT * FROM categories {where} ORDER BY sort_order, id"
        )
        return [Category.from_row(row) for row in rows]

    def buyer_categories(self) -> list[Category]:
        rows = self.db.fetchall(
            """
            SELECT c.* FROM categories c
            WHERE c.is_active = 1
              AND EXISTS (
                SELECT 1 FROM products p
                WHERE p.category_id = c.id AND p.is_active = 1
              )
            ORDER BY c.sort_order, c.id
            """
        )
        return [Category.from_row(row) for row in rows]

    def get_category(self, category_id: int) -> Category | None:
        row = self.db.fetchone("SELECT * FROM categories WHERE id = ?", (category_id,))
        return Category.from_row(row) if row else None

    def add_category(self, title: str) -> Category:
        now = now_ts()
        cur = self.db.execute(
            "INSERT INTO categories(title, sort_order, is_active) VALUES(?, ?, 1) RETURNING id",
            (title, now),
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("category was not created")
        return Category(id=int(row["id"]), title=title, sort_order=now)

    # ---------- products ----------

    def products(
        self,
        category_id: int | None = None,
        *,
        page: int = 1,
        per_page: int = 8,
        active_only: bool = True,
    ) -> list[Product]:
        params: list[Any] = []
        where = []
        if category_id is not None:
            where.append("p.category_id = ?")
            params.append(category_id)
        if active_only:
            where.append("p.is_active = 1")
        sql = (
            "SELECT p.*, c.title AS category_title "
            "FROM products p LEFT JOIN categories c ON c.id = p.category_id "
        )
        if where:
            sql += "WHERE " + " AND ".join(where) + " "
        sql += "ORDER BY p.id LIMIT ? OFFSET ?"
        params.extend([per_page, max(0, page - 1) * per_page])
        rows = self.db.fetchall(sql, tuple(params))
        return [Product.from_row(row) for row in rows]

    def products_page(
        self,
        category_id: int | None = None,
        *,
        page: int = 1,
        per_page: int = 8,
        active_only: bool = True,
    ) -> tuple[list[Product], int]:
        """Return one product page and the total count in a single query."""
        params: list[Any] = []
        where = []
        if category_id is not None:
            where.append("p.category_id = ?")
            params.append(category_id)
        if active_only:
            where.append("p.is_active = 1")
        sql = (
            "SELECT p.*, c.title AS category_title, COUNT(*) OVER() AS total_count "
            "FROM products p LEFT JOIN categories c ON c.id = p.category_id "
        )
        if where:
            sql += "WHERE " + " AND ".join(where) + " "
        sql += "ORDER BY p.id LIMIT ? OFFSET ?"
        params.extend([per_page, max(0, page - 1) * per_page])
        rows = self.db.fetchall(sql, tuple(params))
        if rows:
            total = int(rows[0]["total_count"])
        else:
            count_sql = "SELECT COUNT(*) FROM products p"
            if where:
                count_sql += " WHERE " + " AND ".join(where)
            count_params = params[: len(params) - 2]
            total = int(self.db.scalar(count_sql, tuple(count_params)) or 0)
        return [Product.from_row(row) for row in rows], total

    def count_products(self, category_id: int | None = None, *, active_only: bool = True) -> int:
        where = []
        params: list[Any] = []
        if category_id is not None:
            where.append("category_id = ?")
            params.append(category_id)
        if active_only:
            where.append("is_active = 1")
        sql = "SELECT COUNT(*) FROM products"
        if where:
            sql += " WHERE " + " AND ".join(where)
        return int(self.db.scalar(sql, tuple(params)) or 0)

    def get_product(self, product_id: int) -> Product | None:
        row = self.db.fetchone(
            "SELECT p.*, c.title AS category_title "
            "FROM products p LEFT JOIN categories c ON c.id = p.category_id "
            "WHERE p.id = ?",
            (product_id,),
        )
        return Product.from_row(row) if row else None

    def get_product_for_update(self, product_id: int) -> Product | None:
        row = self.db.fetchone("SELECT * FROM products WHERE id = ?", (product_id,))
        return Product.from_row(row) if row else None

    def create_product(
        self,
        *,
        category_id: int,
        title: str,
        description: str,
        price_kopecks: int,
        discount_percent: int,
        stock: int,
        photo_file_id: str | None,
        colors_note: str = "",
        option_kind: str = "",
        option_choices: list[str] | None = None,
        option_prices: dict[str, int] | None = None,
        photo_paths: list[str] | None = None,
        delivery_size: str = DeliverySize.MEDIUM.value,
    ) -> Product:
        now = now_ts()
        cur = self.db.execute(
            """
            INSERT INTO products(
                category_id, title, description, price_kopecks, discount_percent,
                stock, reserved, photo_file_id, colors_note, option_kind,
                option_choices, option_prices, photo_paths, delivery_size,
                is_active, created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            RETURNING id
            """,
            (
                category_id,
                title,
                description,
                price_kopecks,
                discount_percent,
                stock,
                photo_file_id,
                colors_note,
                option_kind,
                _json_list(option_choices),
                _json_prices(option_prices),
                _json_list(photo_paths),
                delivery_size,
                now,
                now,
            ),
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("product was not created")
        product = self.get_product(int(row["id"]))
        if product is None:
            raise RuntimeError("product was not created")
        return product

    def update_product(self, product_id: int, **fields: Any) -> Product:
        unknown = set(fields) - PRODUCT_FIELDS
        if unknown:
            raise ValueError(f"unknown product fields: {sorted(unknown)}")
        if not fields:
            product = self.get_product(product_id)
            if product is None:
                raise ValueError("product not found")
            return product
        for key in ("option_choices", "photo_paths"):
            if key in fields:
                fields[key] = _json_list(fields[key])
        if "option_prices" in fields:
            fields["option_prices"] = _json_prices(fields["option_prices"])
        fields["updated_at"] = now_ts()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        params = list(fields.values()) + [product_id]
        self.db.execute(f"UPDATE products SET {assignments} WHERE id = ?", tuple(params))
        product = self.get_product(product_id)
        if product is None:
            raise ValueError("product not found")
        return product

    def set_product_active(self, product_id: int, active: bool) -> None:
        self.db.execute(
            "UPDATE products SET is_active = ?, updated_at = ? WHERE id = ?",
            (1 if active else 0, now_ts(), product_id),
        )

    # ---------- cart ----------

    def cart_lines(self, user_id: int) -> list[CartLine]:
        rows = self.db.fetchall(
            """
            SELECT p.*, c.title AS category_title, ci.qty AS cart_qty,
                   ci.selected_option AS cart_option
            FROM cart_items ci
            JOIN products p ON p.id = ci.product_id
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE ci.user_id = ?
            ORDER BY ci.added_at, p.id
            """,
            (user_id,),
        )
        return [
            CartLine(
                product=Product.from_row(row),
                qty=row["cart_qty"],
                selected_option=row["cart_option"] or "",
            )
            for row in rows
        ]

    def cart_count(self, user_id: int) -> int:
        return int(self.db.scalar("SELECT COALESCE(SUM(qty), 0) FROM cart_items WHERE user_id = ?", (user_id,)) or 0)

    def add_to_cart(
        self,
        user_id: int,
        product_id: int,
        qty: int = 1,
        *,
        selected_option: str = "",
    ) -> tuple[int, int]:
        """Return (new_qty, available). Returns (0, 0) when unavailable."""
        now = now_ts()
        with self.db.transaction():
            product = self.get_product_for_update(product_id)
            if product is None or not product.is_active:
                return 0, 0
            available = product.available
            if available <= 0:
                return 0, 0
            option = (selected_option or "").strip()
            if product.requires_option:
                if option not in product.option_choices:
                    raise CartError(f"Сначала выберите {product.option_label}.")
            else:
                option = ""
            row = self.db.fetchone(
                "SELECT qty FROM cart_items WHERE user_id = ? AND product_id = ?",
                (user_id, product_id),
            )
            current = int(row["qty"]) if row else 0
            new_qty = min(99, available, current + max(1, qty))
            self.db.execute(
                """
                INSERT INTO cart_items(user_id, product_id, qty, selected_option, added_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(user_id, product_id)
                DO UPDATE SET qty = excluded.qty,
                              selected_option = excluded.selected_option,
                              added_at = excluded.added_at
                """,
                (user_id, product_id, new_qty, option, now),
            )
            return new_qty, available

    def set_cart_qty(self, user_id: int, product_id: int, qty: int) -> int:
        if qty <= 0:
            self.remove_cart_item(user_id, product_id)
            return 0
        with self.db.transaction():
            product = self.get_product_for_update(product_id)
            if product is None or not product.is_active:
                self.remove_cart_item(user_id, product_id)
                return 0
            new_qty = min(99, product.available, qty)
            if new_qty <= 0:
                self.db.execute(
                    "DELETE FROM cart_items WHERE user_id = ? AND product_id = ?",
                    (user_id, product_id),
                )
                return 0
            self.db.execute(
                "UPDATE cart_items SET qty = ? WHERE user_id = ? AND product_id = ?",
                (new_qty, user_id, product_id),
            )
            return new_qty

    def remove_cart_item(self, user_id: int, product_id: int) -> None:
        self.db.execute(
            "DELETE FROM cart_items WHERE user_id = ? AND product_id = ?",
            (user_id, product_id),
        )

    def clear_cart(self, user_id: int) -> None:
        self.db.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))

    # ---------- sessions ----------

    def get_session(self, user_id: int) -> Session | None:
        row = self.db.fetchone("SELECT * FROM sessions WHERE user_id = ?", (user_id,))
        return Session.from_row(row) if row else None

    def save_session(
        self,
        *,
        user_id: int,
        chat_id: int,
        topic_id: int | None,
        state: str,
        data: dict[str, Any],
        message_id: int | None,
    ) -> Session:
        now = now_ts()
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        row = self.db.fetchone(
            """
            INSERT INTO sessions(user_id, chat_id, topic_id, state, data, message_id, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                chat_id = excluded.chat_id,
                topic_id = excluded.topic_id,
                state = excluded.state,
                data = excluded.data,
                message_id = excluded.message_id,
                updated_at = excluded.updated_at
            RETURNING *
            """,
            (user_id, chat_id, topic_id, state, payload, message_id, now),
        )
        if row is None:
            raise RuntimeError("session was not saved")
        return Session.from_row(row)

    def clear_session(self, user_id: int) -> None:
        self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    # ---------- consent ----------

    def has_consent(self, user_id: int, version: str) -> bool:
        row = self.db.fetchone(
            "SELECT 1 FROM consents WHERE user_id = ? AND version = ?",
            (user_id, version),
        )
        return row is not None

    def save_consent(self, user_id: int, version: str) -> int:
        now = now_ts()
        self.db.execute(
            """
            INSERT INTO consents(user_id, version, accepted_at) VALUES(?, ?, ?)
            ON CONFLICT(user_id, version) DO UPDATE SET accepted_at = excluded.accepted_at
            """,
            (user_id, version, now),
        )
        return now

    def get_consent_at(self, user_id: int, version: str) -> int | None:
        row = self.db.fetchone(
            "SELECT accepted_at FROM consents WHERE user_id = ? AND version = ?",
            (user_id, version),
        )
        return int(row["accepted_at"]) if row else None

    # ---------- orders ----------

    def get_order(self, order_id: int) -> Order | None:
        row = self.db.fetchone("SELECT * FROM orders WHERE id = ?", (order_id,))
        return Order.from_row(row) if row else None

    def get_order_by_idempotency(self, key: str) -> Order | None:
        row = self.db.fetchone("SELECT * FROM orders WHERE idempotency_key = ?", (key,))
        return Order.from_row(row) if row else None

    def get_order_items(self, order_id: int) -> list[OrderItem]:
        rows = self.db.fetchall(
            "SELECT * FROM order_items WHERE order_id = ? ORDER BY id",
            (order_id,),
        )
        return [OrderItem.from_row(row) for row in rows]

    def get_user_orders(self, user_id: int, *, page: int = 1, per_page: int = 5) -> list[Order]:
        rows = self.db.fetchall(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (user_id, per_page, max(0, page - 1) * per_page),
        )
        return [Order.from_row(row) for row in rows]

    def count_user_orders(self, user_id: int) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM orders WHERE user_id = ?", (user_id,)) or 0)

    def _orders_where(
        self,
        status: str | None = None,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> tuple[str, list[Any]]:
        where: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            where.append("status = ?")
            params.append(status)
        if date_from is not None:
            where.append("created_at >= ?")
            params.append(date_from)
        if date_to is not None:
            where.append("created_at < ?")
            params.append(date_to)
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        return clause, params

    def get_orders(
        self,
        *,
        status: str | None = None,
        page: int = 1,
        per_page: int = 8,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> list[Order]:
        where, params = self._orders_where(
            status, date_from=date_from, date_to=date_to
        )
        params.extend([per_page, max(0, page - 1) * per_page])
        rows = self.db.fetchall(
            f"SELECT * FROM orders {where} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            tuple(params),
        )
        return [Order.from_row(row) for row in rows]

    def get_orders_between(self, date_from: int, date_to: int) -> list[Order]:
        where, params = self._orders_where(date_from=date_from, date_to=date_to)
        rows = self.db.fetchall(
            f"SELECT * FROM orders {where} ORDER BY created_at ASC, id ASC",
            tuple(params),
        )
        return [Order.from_row(row) for row in rows]

    def count_orders(
        self,
        status: str | None = None,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> int:
        where, params = self._orders_where(
            status, date_from=date_from, date_to=date_to
        )
        return int(
            self.db.scalar(f"SELECT COUNT(*) FROM orders {where}", tuple(params)) or 0
        )

    def sum_orders(
        self,
        status: str | None = None,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> int:
        where, params = self._orders_where(
            status, date_from=date_from, date_to=date_to
        )
        return int(
            self.db.scalar(
                f"SELECT COALESCE(SUM(total_kopecks), 0) FROM orders {where}",
                tuple(params),
            )
            or 0
        )

    def insert_order(
        self,
        *,
        user_id: int,
        chat_id: int,
        topic_id: int | None,
        username: str | None,
        customer: Customer,
        totals: Totals,
        lines: list[CartLine],
        idempotency_key: str,
        reserve_expires_at: int,
        consent_version: str,
        consent_at: int | None,
        now: int,
    ) -> Order:
        cur = self.db.execute(
            """
            INSERT INTO orders(
                public_number, user_id, chat_id, topic_id, username,
                customer_name, phone, city, address, delivery_method, comment,
                birthday, subtotal_kopecks, discount_kopecks, delivery_kopecks, total_kopecks,
                status, reserve_expires_at, created_at, updated_at,
                idempotency_key, consent_version, consent_at
            ) VALUES(
                NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'awaiting_payment', ?, ?, ?, ?, ?, ?
            )
            RETURNING id
            """,
            (
                user_id,
                chat_id,
                topic_id,
                username,
                customer.name,
                customer.phone,
                customer.city,
                customer.address,
                customer.delivery,
                customer.comment,
                customer.birthday,
                totals.subtotal,
                totals.discount,
                totals.delivery,
                totals.total,
                reserve_expires_at,
                now,
                now,
                idempotency_key,
                consent_version,
                consent_at,
            ),
        )
        row = cur.fetchone()
        if row is None:
            raise RuntimeError("order was not created")
        order_id = int(row["id"])
        public_number = f"ORD-{order_id:06d}"
        self.db.execute(
            "UPDATE orders SET public_number = ? WHERE id = ?",
            (public_number, order_id),
        )
        for line in lines:
            self.db.execute(
                """
                INSERT INTO order_items(
                    order_id, product_id, title, price_kopecks, discount_percent,
                    unit_price_kopecks, qty, line_subtotal_kopecks, line_total_kopecks,
                    selected_option
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    line.product.id,
                    line.product.title,
                    line.base_price,
                    line.product.discount_percent,
                    line.unit_price,
                    line.qty,
                    line.subtotal,
                    line.total,
                    line.selected_option,
                ),
            )
            update = self.db.execute(
                """
                UPDATE products
                SET reserved = reserved + ?, updated_at = ?
                WHERE id = ? AND is_active = 1 AND (stock - reserved) >= ?
                """,
                (line.qty, now, line.product.id, line.qty),
            )
            if update.rowcount != 1:
                raise StockError(
                    f"Недостаточно остатка для «{line.product.title}»",
                    line.product.title,
                )
        self.db.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
        self.db.execute(
            """
            INSERT INTO order_events(order_id, from_status, to_status, actor, note, created_at)
            VALUES(?, NULL, 'awaiting_payment', 'user', 'order created', ?)
            """,
            (order_id, now),
        )
        order = self.get_order(order_id)
        if order is None:
            raise RuntimeError("order was not created")
        return order

    def update_status(
        self,
        order_id: int,
        *,
        expected: set[str],
        new_status: str,
        actor: str,
        note: str,
        now: int,
        extra: dict[str, Any] | None = None,
    ) -> bool:
        if not expected:
            return False
        order = self.get_order(order_id)
        if order is None:
            return False
        extra = dict(extra or {})
        assignments = ["status = ?", "updated_at = ?"]
        params: list[Any] = [new_status, now]
        for key, value in extra.items():
            if key not in {
                "paid_claimed_at",
                "confirmed_at",
                "shipped_at",
                "delivered_at",
                "cancelled_at",
                "cancel_reason",
                "track_number",
            }:
                raise ValueError(f"unknown order field: {key}")
            assignments.append(f"{key} = ?")
            params.append(value)
        placeholders = ", ".join("?" for _ in expected)
        params.extend([order_id])
        params.extend(sorted(expected))
        cur = self.db.execute(
            f"UPDATE orders SET {', '.join(assignments)} WHERE id = ? AND status IN ({placeholders})",
            tuple(params),
        )
        if cur.rowcount != 1:
            return False
        self.db.execute(
            """
            INSERT INTO order_events(order_id, from_status, to_status, actor, note, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (order_id, order.status, new_status, actor, note, now),
        )
        return True

    def set_owner_message_id(self, order_id: int, message_id: int) -> None:
        self.db.execute("UPDATE orders SET owner_message_id = ? WHERE id = ?", (message_id, order_id))

    def set_user_message_id(self, order_id: int, message_id: int) -> None:
        self.db.execute("UPDATE orders SET user_message_id = ? WHERE id = ?", (message_id, order_id))

    def set_payment_payer(
        self,
        order_id: int,
        *,
        payer_full_name: str,
        matches_recipient: bool,
        now: int,
    ) -> None:
        self.db.execute(
            """
            UPDATE orders
            SET payer_full_name = ?, payer_matches_recipient = ?, updated_at = ?
            WHERE id = ?
            """,
            (payer_full_name, 1 if matches_recipient else 0, now, order_id),
        )

    def attach_receipt(
        self,
        order_id: int,
        *,
        file_id: str,
        file_type: str,
        now: int,
    ) -> None:
        self.db.execute(
            """
            UPDATE orders
            SET receipt_file_id = ?, receipt_type = ?, receipt_added_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (file_id, file_type, now, now, order_id),
        )

    def expired_order_ids(self, now: int) -> list[int]:
        rows = self.db.fetchall(
            """
            SELECT id FROM orders
            WHERE status IN ('awaiting_payment', 'payment_failed')
              AND reserve_expires_at IS NOT NULL
              AND reserve_expires_at <= ?
            """,
            (now,),
        )
        return [int(row["id"]) for row in rows]

    def order_events(self, order_id: int) -> list[Any]:
        return self.db.fetchall(
            "SELECT * FROM order_events WHERE order_id = ? ORDER BY id",
            (order_id,),
        )

    def status_counts(
        self,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> dict[str, int]:
        where, params = self._orders_where(date_from=date_from, date_to=date_to)
        rows = self.db.fetchall(
            f"SELECT status, COUNT(*) AS n FROM orders {where} GROUP BY status",
            tuple(params),
        )
        return {row["status"]: int(row["n"]) for row in rows}

    # ---------- update deduplication ----------

    def is_update_processed(self, update_id: int) -> bool:
        row = self.db.fetchone(
            "SELECT 1 FROM processed_updates WHERE update_id = ?",
            (update_id,),
        )
        return row is not None

    def mark_update_processed(self, update_id: int) -> None:
        self.db.execute(
            """
            INSERT INTO processed_updates(update_id, processed_at) VALUES(?, ?)
            ON CONFLICT(update_id) DO UPDATE SET processed_at = excluded.processed_at
            """,
            (update_id, now_ts()),
        )
        if update_id % 1000 == 0:
            self.db.execute(
                "DELETE FROM processed_updates WHERE update_id < ?",
                (update_id - 50_000,),
            )

    # ---------- demo data ----------

    def seed_demo(self) -> int:
        if int(self.db.scalar("SELECT COUNT(*) FROM products") or 0) > 0:
            return 0
        now = now_ts()
        categories = {category.title: category for category in self.categories()}
        for title, order in (("Смартфоны", 10), ("Ноутбуки", 20), ("Аксессуары", 30)):
            if title not in categories:
                cur = self.db.execute(
                    "INSERT INTO categories(title, sort_order, is_active) VALUES(?, ?, 1) RETURNING id",
                    (title, order),
                )
                row = cur.fetchone()
                if row is None:
                    raise RuntimeError("category was not created")
                categories[title] = Category(id=int(row["id"]), title=title, sort_order=order)
        demo = [
            (
                "Смартфоны",
                "iPhone 15 128 ГБ",
                "Смартфон Apple с OLED-экраном 6,1\", чипом A16 Bionic и камерой 48 Мп. "
                "Подходит для повседневных задач, съёмки и работы.",
                79_990_00,
                10,
                5,
            ),
            (
                "Ноутбуки",
                "MacBook Air 13 M3",
                "Лёгкий ноутбук для работы и учёбы: чип Apple M3, 8 ГБ памяти, "
                "SSD 256 ГБ, дисплей Liquid Retina.",
                129_990_00,
                5,
                3,
            ),
            (
                "Аксессуары",
                "Наушники Sony WH-1000XM5",
                "Беспроводные наушники с активным шумоподавлением, "
                "до 30 часов работы и быстрой зарядкой.",
                34_990_00,
                15,
                10,
            ),
        ]
        for category_title, title, description, price, discount, stock in demo:
            category = categories[category_title]
            self.db.execute(
                """
                INSERT INTO products(
                    category_id, title, description, price_kopecks, discount_percent,
                    stock, reserved, photo_file_id, is_active, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, 0, NULL, 1, ?, ?)
                """,
                (category.id, title, description, price, discount, stock, now, now),
            )
        return len(demo)
