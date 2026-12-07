from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from .auth import require_permission
from .errors import ValidationError
from .models import (
    Account,
    FinancialPoint,
    FinancialSeries,
    Session,
    Transaction,
    TransactionType,
)
from .store import Store


def get_account_for_session(
    store: Store,
    session: Session,
    account_id: str,
) -> Account:
    require_permission(session, "accounts.read")
    account = store.get_account(account_id)

    # TODO EXAMEN 1 — AISLAMIENTO ENTRE EMPRESAS
    # Los tres rechazos usan el mismo error genérico para no filtrar si la
    # cuenta existe, a qué empresa pertenece, su nombre o su saldo.
    if account is None:
        raise _cuenta_no_disponible()
    if account.company_id != session.company_id:
        # La empresa válida es la de la sesión, nunca un dato del cliente.
        raise _cuenta_no_disponible()
    if not account.is_active:
        raise _cuenta_no_disponible()
    return account


def _cuenta_no_disponible() -> ValidationError:
    return ValidationError("Cuenta no disponible")


def _signed(transaction: Transaction) -> Decimal:
    """Importe con signo: positivo para INCOME, negativo para EXPENSE."""
    if transaction.transaction_type == "INCOME":
        return transaction.amount
    return -transaction.amount


def build_financial_series(
    store: Store,
    session: Session,
    account_id: str,
    from_date: date,
    to_date: date,
) -> FinancialSeries:
    require_permission(session, "transactions.read")
    if from_date > to_date:
        raise ValidationError("El período no es válido")

    account = get_account_for_session(store, session, account_id)

    # TODO EXAMEN 2 — INVARIANTES DE LA SERIE FINANCIERA
    # Solo participan movimientos activos (corrige el defecto de los inactivos).
    active = [t for t in store.list_transactions(account.id) if t.is_active]

    # openingBalance = saldo base + net de los movimientos activos ANTERIORES
    # a from_date (corrige el defecto del saldo inicial).
    opening_balance = account.opening_balance + sum(
        (_signed(t) for t in active if t.transaction_date < from_date),
        Decimal("0.00"),
    )

    # Se crean de antemano TODOS los días del período, inclusivo en ambos
    # extremos, con ceros (corrige el defecto de los días faltantes).
    by_day: dict[date, dict[str, Decimal]] = {}
    current = from_date
    while current <= to_date:
        by_day[current] = {"income": Decimal("0.00"), "expense": Decimal("0.00")}
        current += timedelta(days=1)

    for transaction in active:
        bucket = by_day.get(transaction.transaction_date)
        if bucket is None:
            continue  # fuera del período: antes (ya en el saldo) o después
        if transaction.transaction_type == "INCOME":
            bucket["income"] += transaction.amount
        else:
            bucket["expense"] += transaction.amount

    balance = opening_balance
    points: list[FinancialPoint] = []
    for current_date in sorted(by_day):
        income = by_day[current_date]["income"]
        expense = by_day[current_date]["expense"]
        net = income - expense
        balance += net
        points.append(
            FinancialPoint(
                date=current_date,
                total_income=income,
                total_expense=expense,
                net=net,
                balance=balance,
            )
        )

    return FinancialSeries(
        account=account,
        from_date=from_date,
        to_date=to_date,
        opening_balance=opening_balance,
        closing_balance=balance,
        points=tuple(points),
    )


def create_transaction(
    store: Store,
    session: Session,
    *,
    account_id: str,
    transaction_date: date,
    transaction_type: str,
    amount_text: str,
    idempotency_key: str,
) -> Transaction:
    require_permission(session, "transactions.write")
    account = get_account_for_session(store, session, account_id)

    normalized_type = transaction_type.upper()
    if normalized_type not in {"INCOME", "EXPENSE"}:
        raise ValidationError("Tipo de movimiento inválido")

    try:
        amount = Decimal(amount_text)
    except InvalidOperation as error:
        raise ValidationError("Importe inválido") from error

    if amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValidationError("El importe debe ser positivo y tener máximo dos decimales")
    if not idempotency_key.strip():
        raise ValidationError("La llave de idempotencia es obligatoria")

    return store.create_transaction(
        account_id=account.id,
        transaction_date=transaction_date,
        transaction_type=normalized_type,  # type: ignore[arg-type]
        amount=amount,
        idempotency_key=idempotency_key.strip(),
    )
