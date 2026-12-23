from __future__ import annotations

import secrets
from dataclasses import dataclass

from .config import Settings
from .errors import CartError, OrderError, StockError, ValidationError
from .models import (
    ACTIVE_RESERVE_STATUSES,
    ALLOWED_TRANSITIONS,
    CANCELLABLE_AFTER_CONFIRM,
    CANCELLABLE_BEFORE_CONFIRM,
    DELIVERY_SIZE_ORDER,
    CartView,
    Customer,
    DeliveryMethod,
    DeliverySize,
    Order,
    OrderItem,
    OrderStatus,
    Totals,
)
from .money import delivery_total_cost
from .repository import Repository
from .utils import now_ts, plural
from .validation import (
    validate_customer,
    validate_delivery,
    validate_payer_name,
    validate_track,
)


@dataclass(slots=True)
class Summary:
    cart: CartView
    totals: Totals


class ShopService:
    def __init__(self, repo: Repository, settings: Settings) -> None:
        self.repo = repo
        self.settings = settings
        self.db = repo.db

    # ---------- cart and totals ----------

    def get_cart(self, user_id: int) -> CartView:
        lines = self.repo.cart_lines(user_id)
        issues: list[str] = []
        subtotal = 0
        total_after_discount = 0
        count = 0
        for line in lines:
            subtotal += line.subtotal
            total_after_discount += line.total
            count += line.qty
            if not line.product.is_active:
                issues.append(f"«{line.product.title}» снят с продажи")
            elif line.qty > line.product.available:
                left = line.product.available
                issues.append(
                    f"«{line.product.title}»: в наличии {left} {plural(left, 'штука', 'штуки', 'штук')}"
                )
        return CartView(
            lines=lines,
            subtotal=subtotal,
            discount=subtotal - total_after_discount,
            goods_total=total_after_discount,
            count=count,
            issues=issues,
        )

    def delivery_sizes(self, cart: CartView) -> list[str]:
        sizes: list[str] = []
        for line in cart.lines:
            size = (
                line.product.delivery_size
                if line.product.delivery_size in DELIVERY_SIZE_ORDER
                else DeliverySize.MEDIUM.value
            )
            sizes.extend([size] * line.qty)
        return sizes

    def delivery_price(self, method: str, cart: CartView) -> int:
        try:
            validate_delivery(method)
            if method == DeliveryMethod.CDEK.value:
                return 0
            return delivery_total_cost(
                self.delivery_sizes(cart),
                cart.goods_total,
                self.settings.delivery_size_prices,
                self.settings.free_delivery_from_kopecks,
            )
        except ValueError as exc:
            raise ValidationError("delivery", "Выберите способ доставки кнопкой.") from exc

    def summary(self, user_id: int, delivery_method: str) -> Summary:
        cart = self.get_cart(user_id)
        if cart.is_empty:
            raise CartError("Корзина пуста.")
        delivery = self.delivery_price(delivery_method, cart)
        return Summary(
            cart=cart,
            totals=Totals(
                subtotal=cart.subtotal,
                discount=cart.discount,
                delivery=delivery,
                total=cart.goods_total + delivery,
            ),
        )

    # ---------- order creation ----------

    def create_order(
        self,
        *,
        user_id: int,
        chat_id: int,
        topic_id: int | None,
        username: str | None,
        data: dict,
    ) -> tuple[Order, bool, str]:
        customer_raw = data.get("customer") or {}
        token = str(data.get("checkout_token") or "").strip() or secrets.token_hex(8)
        customer = Customer.from_dict(customer_raw)
        now = now_ts()

        with self.db.transaction():
            existing = self.repo.get_order_by_idempotency(token)
            if existing is not None:
                return existing, False, token

            cart = self.get_cart(user_id)
            if cart.is_empty:
                raise CartError("Корзина пуста.")
            if cart.issues:
                raise CartError("; ".join(cart.issues))

            normalized = validate_customer(customer.as_dict())
            consent_at = self.repo.get_consent_at(user_id, self.settings.consent_version)
            if consent_at is None:
                raise ValidationError(
                    "consent",
                    "Нужно согласие на обработку персональных данных.",
                )
            delivery = self.delivery_price(normalized["delivery"], cart)
            totals = Totals(
                subtotal=cart.subtotal,
                discount=cart.discount,
                delivery=delivery,
                total=cart.goods_total + delivery,
            )
            order = self.repo.insert_order(
                user_id=user_id,
                chat_id=chat_id,
                topic_id=topic_id,
                username=username,
                customer=Customer.from_dict(normalized),
                totals=totals,
                lines=cart.lines,
                idempotency_key=token,
                reserve_expires_at=now + self.settings.reserve_minutes * 60,
                consent_version=self.settings.consent_version,
                consent_at=consent_at,
                now=now,
            )
            return order, True, token

    # ---------- user actions ----------

    def set_payment_payer(
        self,
        order_id: int,
        user_id: int,
        *,
        payer_full_name: str,
        matches_recipient: bool,
    ) -> Order:
        payer = validate_payer_name(payer_full_name)
        now = now_ts()
        expired = False
        with self.db.transaction():
            order = self._require_user_order(order_id, user_id)
            if order.status in {
                OrderStatus.CONFIRMED.value,
                OrderStatus.ASSEMBLING.value,
                OrderStatus.SHIPPED.value,
                OrderStatus.DELIVERED.value,
            }:
                raise OrderError("Заказ уже подтверждён, плательщика изменить нельзя.")
            if order.status == OrderStatus.CANCELLED.value:
                raise OrderError("Заказ уже отменён. Оформите новый заказ.")
            if order.status not in {
                OrderStatus.AWAITING_PAYMENT.value,
                OrderStatus.AWAITING_CONFIRMATION.value,
                OrderStatus.PAYMENT_FAILED.value,
            }:
                raise OrderError("Для этого заказа нельзя указать плательщика.")
            if order.status in ACTIVE_RESERVE_STATUSES and self._is_expired(order, now):
                self._cancel_expired(order, now)
                expired = True
            else:
                self.repo.set_payment_payer(
                    order_id,
                    payer_full_name=payer,
                    matches_recipient=matches_recipient,
                    now=now,
                )
                result = self._require_order(order_id)
        if expired:
            raise OrderError("Время брони истекло. Оформите заказ заново.")
        return result

    def claim_payment(self, order_id: int, user_id: int) -> tuple[Order, bool]:
        now = now_ts()
        expired = False
        result: tuple[Order, bool] | None = None
        with self.db.transaction():
            order = self._require_user_order(order_id, user_id)
            if order.status in {
                OrderStatus.AWAITING_CONFIRMATION.value,
                OrderStatus.CONFIRMED.value,
                OrderStatus.ASSEMBLING.value,
                OrderStatus.SHIPPED.value,
                OrderStatus.DELIVERED.value,
            }:
                result = (order, False)
            elif order.status in ACTIVE_RESERVE_STATUSES:
                if self._is_expired(order, now):
                    self._cancel_expired(order, now)
                    expired = True
                else:
                    changed = self.repo.update_status(
                        order_id,
                        expected=set(ACTIVE_RESERVE_STATUSES),
                        new_status=OrderStatus.AWAITING_CONFIRMATION.value,
                        actor="user",
                        note="payment claimed",
                        now=now,
                        extra={"paid_claimed_at": now},
                    )
                    result = (self._require_order(order_id), changed)
            elif order.status == OrderStatus.CANCELLED.value:
                raise OrderError("Заказ уже отменён. Оформите новый заказ.")
            else:
                raise OrderError("Этот заказ нельзя перевести в оплату.")
        if expired:
            raise OrderError("Время брони истекло. Оформите заказ заново.")
        if result is None:
            raise OrderError("Не удалось изменить заказ.")
        return result

    def attach_receipt(
        self,
        order_id: int,
        user_id: int,
        *,
        file_id: str,
        file_type: str,
    ) -> tuple[Order, bool]:
        now = now_ts()
        expired = False
        result: tuple[Order, bool] | None = None
        with self.db.transaction():
            order = self._require_user_order(order_id, user_id)
            if order.status not in {
                OrderStatus.AWAITING_PAYMENT.value,
                OrderStatus.AWAITING_CONFIRMATION.value,
                OrderStatus.PAYMENT_FAILED.value,
            }:
                raise OrderError("Чек можно приложить только к неоплаченному заказу.")
            if not order.payer_full_name:
                raise OrderError("Сначала укажите ФИО плательщика и пришлите скрин оплаты.")
            if order.status in ACTIVE_RESERVE_STATUSES and self._is_expired(order, now):
                self._cancel_expired(order, now)
                expired = True
            else:
                self.repo.attach_receipt(order_id, file_id=file_id, file_type=file_type, now=now)
                claimed = False
                if order.status in ACTIVE_RESERVE_STATUSES:
                    claimed = self.repo.update_status(
                        order_id,
                        expected=set(ACTIVE_RESERVE_STATUSES),
                        new_status=OrderStatus.AWAITING_CONFIRMATION.value,
                        actor="user",
                        note="receipt attached",
                        now=now,
                        extra={"paid_claimed_at": now},
                    )
                result = (self._require_order(order_id), claimed)
        if expired:
            raise OrderError("Время брони истекло. Оформите заказ заново.")
        if result is None:
            raise OrderError("Не удалось приложить чек.")
        return result

    # ---------- owner actions ----------

    def owner_confirm(self, order_id: int, actor: str = "owner") -> tuple[Order, bool]:
        now = now_ts()
        expired = False
        result: tuple[Order, bool] | None = None
        with self.db.transaction():
            order = self._require_order(order_id)
            if order.status in {
                OrderStatus.CONFIRMED.value,
                OrderStatus.ASSEMBLING.value,
                OrderStatus.SHIPPED.value,
                OrderStatus.DELIVERED.value,
            }:
                result = (order, False)
            elif order.status not in {
                OrderStatus.AWAITING_CONFIRMATION.value,
                OrderStatus.PAYMENT_FAILED.value,
            }:
                raise OrderError("Оплату можно подтвердить только после отметки покупателя.")
            elif order.status == OrderStatus.PAYMENT_FAILED.value and self._is_expired(order, now):
                self._cancel_expired(order, now)
                expired = True
            else:
                items = self.repo.get_order_items(order_id)
                changed = self.repo.update_status(
                    order_id,
                    expected={
                        OrderStatus.AWAITING_CONFIRMATION.value,
                        OrderStatus.PAYMENT_FAILED.value,
                    },
                    new_status=OrderStatus.CONFIRMED.value,
                    actor=actor,
                    note="payment confirmed",
                    now=now,
                    extra={"confirmed_at": now},
                )
                if not changed:
                    result = (self._require_order(order_id), False)
                else:
                    for item in items:
                        cur = self.db.execute(
                            """
                            UPDATE products
                            SET reserved = CASE WHEN reserved >= ? THEN reserved - ? ELSE 0 END,
                                stock = stock - ?,
                                updated_at = ?
                            WHERE id = ? AND stock >= ?
                            """,
                            (item.qty, item.qty, item.qty, now, item.product_id, item.qty),
                        )
                        if cur.rowcount != 1:
                            raise StockError(
                                f"Не хватает остатка для «{item.title}»",
                                item.title,
                            )
                    result = (self._require_order(order_id), True)
        if expired:
            raise OrderError("Время брони истекло. Заказ отменён.")
        if result is None:
            raise OrderError("Не удалось подтвердить оплату.")
        return result

    def owner_reject(self, order_id: int, actor: str = "owner") -> tuple[Order, bool]:
        now = now_ts()
        with self.db.transaction():
            order = self._require_order(order_id)
            if order.status == OrderStatus.PAYMENT_FAILED.value:
                return order, False
            if order.status != OrderStatus.AWAITING_CONFIRMATION.value:
                raise OrderError("Сейчас нельзя отметить, что оплата не пришла.")
            changed = self.repo.update_status(
                order_id,
                expected={OrderStatus.AWAITING_CONFIRMATION.value},
                new_status=OrderStatus.PAYMENT_FAILED.value,
                actor=actor,
                note="payment not found",
                now=now,
            )
            return self._require_order(order_id), changed

    def owner_start_assembling(self, order_id: int, actor: str = "owner") -> tuple[Order, bool]:
        return self._owner_transition(
            order_id,
            from_status=OrderStatus.CONFIRMED.value,
            to_status=OrderStatus.ASSEMBLING.value,
            actor=actor,
            note="assembling",
        )

    def owner_ship(self, order_id: int, track_number: str, actor: str = "owner") -> tuple[Order, bool]:
        track = validate_track(track_number)
        return self._owner_transition(
            order_id,
            from_status=OrderStatus.ASSEMBLING.value,
            to_status=OrderStatus.SHIPPED.value,
            actor=actor,
            note=f"shipped: {track}",
            extra={"shipped_at": now_ts(), "track_number": track},
        )

    def owner_deliver(self, order_id: int, actor: str = "owner") -> tuple[Order, bool]:
        return self._owner_transition(
            order_id,
            from_status=OrderStatus.SHIPPED.value,
            to_status=OrderStatus.DELIVERED.value,
            actor=actor,
            note="delivered",
            extra={"delivered_at": now_ts()},
        )

    def _owner_transition(
        self,
        order_id: int,
        *,
        from_status: str,
        to_status: str,
        actor: str,
        note: str,
        extra: dict | None = None,
    ) -> tuple[Order, bool]:
        now = now_ts()
        with self.db.transaction():
            order = self._require_order(order_id)
            if order.status == to_status:
                return order, False
            if order.status != from_status:
                raise OrderError(
                    f"Нельзя перевести заказ из «{order.status_label}» в этот статус."
                )
            changed = self.repo.update_status(
                order_id,
                expected={from_status},
                new_status=to_status,
                actor=actor,
                note=note,
                now=now,
                extra=extra,
            )
            return self._require_order(order_id), changed

    def owner_cancel(self, order_id: int, reason: str = "", actor: str = "owner") -> tuple[Order, bool]:
        now = now_ts()
        with self.db.transaction():
            order = self._require_order(order_id)
            if order.status == OrderStatus.CANCELLED.value:
                return order, False
            if order.status in CANCELLABLE_BEFORE_CONFIRM:
                changed = self.repo.update_status(
                    order_id,
                    expected=set(CANCELLABLE_BEFORE_CONFIRM),
                    new_status=OrderStatus.CANCELLED.value,
                    actor=actor,
                    note=reason or "cancelled",
                    now=now,
                    extra={"cancelled_at": now, "cancel_reason": reason},
                )
                if changed:
                    self._release_reserved(order_id)
                return self._require_order(order_id), changed
            if order.status in CANCELLABLE_AFTER_CONFIRM:
                changed = self.repo.update_status(
                    order_id,
                    expected=set(CANCELLABLE_AFTER_CONFIRM),
                    new_status=OrderStatus.CANCELLED.value,
                    actor=actor,
                    note=reason or "cancelled",
                    now=now,
                    extra={"cancelled_at": now, "cancel_reason": reason},
                )
                if changed:
                    self._return_stock(order_id)
                return self._require_order(order_id), changed
            raise OrderError("Отменить заказ на этом этапе нельзя. Свяжитесь с покупателем.")

    # ---------- expiry ----------

    def expire_orders(self, now: int | None = None) -> list[Order]:
        now = now or now_ts()
        expired: list[Order] = []
        for order_id in self.repo.expired_order_ids(now):
            with self.db.transaction():
                order = self.repo.get_order(order_id)
                if order is None:
                    continue
                if (
                    order.status not in ACTIVE_RESERVE_STATUSES
                    or not order.reserve_expires_at
                    or order.reserve_expires_at > now
                ):
                    continue
                changed = self.repo.update_status(
                    order_id,
                    expected=set(ACTIVE_RESERVE_STATUSES),
                    new_status=OrderStatus.CANCELLED.value,
                    actor="system",
                    note="reservation expired",
                    now=now,
                    extra={
                        "cancelled_at": now,
                        "cancel_reason": "Истекло время брони",
                    },
                )
                if not changed:
                    continue
                self._release_reserved(order_id)
                updated = self.repo.get_order(order_id)
                if updated is not None:
                    expired.append(updated)
        return expired

    # ---------- reads ----------

    def get_order_for_user(self, order_id: int, user_id: int) -> Order:
        return self._require_user_order(order_id, user_id)

    def get_order_view(self, order_id: int) -> tuple[Order, list[OrderItem]]:
        order = self._require_order(order_id)
        return order, self.repo.get_order_items(order_id)

    def user_orders(self, user_id: int, page: int = 1, per_page: int = 5) -> list[Order]:
        return self.repo.get_user_orders(user_id, page=page, per_page=per_page)

    def count_user_orders(self, user_id: int) -> int:
        return self.repo.count_user_orders(user_id)

    def admin_orders(
        self,
        status: str,
        page: int = 1,
        per_page: int = 8,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> list[Order]:
        return self.repo.get_orders(
            status=status,
            page=page,
            per_page=per_page,
            date_from=date_from,
            date_to=date_to,
        )

    def count_admin_orders(
        self,
        status: str,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> int:
        return self.repo.count_orders(status, date_from=date_from, date_to=date_to)

    def admin_orders_sum(
        self,
        status: str,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> int:
        return self.repo.sum_orders(status, date_from=date_from, date_to=date_to)

    def status_counts(
        self,
        *,
        date_from: int | None = None,
        date_to: int | None = None,
    ) -> dict[str, int]:
        return self.repo.status_counts(date_from=date_from, date_to=date_to)

    # ---------- internals ----------

    def _require_order(self, order_id: int) -> Order:
        order = self.repo.get_order(order_id)
        if order is None:
            raise OrderError("Заказ не найден.")
        return order

    def _require_user_order(self, order_id: int, user_id: int) -> Order:
        order = self._require_order(order_id)
        if order.user_id != user_id:
            raise OrderError("Это не ваш заказ.")
        return order

    def _is_expired(self, order: Order, now: int) -> bool:
        return bool(
            order.status in ACTIVE_RESERVE_STATUSES
            and order.reserve_expires_at
            and order.reserve_expires_at <= now
        )

    def _cancel_expired(self, order: Order, now: int) -> None:
        changed = self.repo.update_status(
            order.id,
            expected=set(ACTIVE_RESERVE_STATUSES),
            new_status=OrderStatus.CANCELLED.value,
            actor="system",
            note="reservation expired",
            now=now,
            extra={
                "cancelled_at": now,
                "cancel_reason": "Истекло время брони",
            },
        )
        if changed:
            self._release_reserved(order.id)

    def _release_reserved(self, order_id: int) -> None:
        now = now_ts()
        for item in self.repo.get_order_items(order_id):
            self.db.execute(
                """
                UPDATE products
                SET reserved = CASE WHEN reserved >= ? THEN reserved - ? ELSE 0 END,
                    updated_at = ?
                WHERE id = ?
                """,
                (item.qty, item.qty, now, item.product_id),
            )

    def _return_stock(self, order_id: int) -> None:
        now = now_ts()
        for item in self.repo.get_order_items(order_id):
            self.db.execute(
                "UPDATE products SET stock = stock + ?, updated_at = ? WHERE id = ?",
                (item.qty, now, item.product_id),
            )
