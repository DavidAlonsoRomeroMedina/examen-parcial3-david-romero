"""Pruebas del estudiante — David Alonso Romero Medina (TODO EXAMEN 5)."""

from __future__ import annotations

from decimal import Decimal

from fastapi.testclient import TestClient

from app.store import store

from .conftest import graphql


SERIE = """
query Serie($accountId: ID!, $fromDate: Date!, $toDate: Date!) {
  accountFinancialSeries(accountId: $accountId, fromDate: $fromDate, toDate: $toDate) {
    openingBalance
    closingBalance
    points { date totalIncome totalExpense net balance }
  }
}
"""

CUENTAS = "query { accounts { id name } }"

CREAR = """
mutation Crear($input: CreateTransactionInput!) {
  createTransaction(input: $input) { id amount }
}
"""


def _movimiento(**cambios: str) -> dict:
    datos = {
        "accountId": "account-a-bank",
        "transactionDate": "2026-11-05",
        "transactionType": "EXPENSE",
        "amount": "2000.00",
        "idempotencyKey": "david-rojo",
    }
    datos.update(cambios)
    return {"input": datos}


def test_large_expense_turns_bank_negative_and_last_balance_equals_opening_plus_nets(
    client: TestClient,
) -> None:
    """Un egreso grande nuevo deja Banco en números rojos desde ese día.

    Además verifica la invariante general con Decimal:
    closingBalance == openingBalance + suma(net) == último balance.
    """
    creado = graphql(client, "admin-empresa-a", CREAR, _movimiento())
    assert "errors" not in creado

    payload = graphql(
        client,
        "admin-empresa-a",
        SERIE,
        {"accountId": "account-a-bank", "fromDate": "2026-11-03", "toDate": "2026-11-06"},
    )
    assert "errors" not in payload
    serie = payload["data"]["accountFinancialSeries"]

    assert serie["openingBalance"] == "1400.00"
    assert [p["date"] for p in serie["points"]] == [
        "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06",
    ]
    # El 3 de noviembre solo tiene el movimiento inactivo: debe quedar en cero.
    assert serie["points"][0]["totalIncome"] == "0.00"
    assert serie["points"][2]["net"] == "-2000.00"
    assert serie["points"][2]["balance"] == "-550.00"
    assert serie["closingBalance"] == "-550.00"

    suma_net = sum((Decimal(p["net"]) for p in serie["points"]), Decimal("0"))
    assert Decimal(serie["openingBalance"]) + suma_net == Decimal(serie["closingBalance"])
    assert serie["points"][-1]["balance"] == serie["closingBalance"]


def test_valid_token_without_permissions_gets_permission_error_not_account_data(
    client: TestClient,
) -> None:
    """sin-lectura-empresa-a tiene token válido: recibe "Permiso insuficiente"
    (no "No autorizado") en la lista de cuentas y en la serie, y Empresa B
    tampoco puede ver la cuenta Banco de Empresa A."""
    cuentas = graphql(client, "sin-lectura-empresa-a", CUENTAS)
    assert cuentas["data"] is None
    assert cuentas["errors"][0]["message"] == "Permiso insuficiente"

    serie = graphql(
        client,
        "sin-lectura-empresa-a",
        SERIE,
        {"accountId": "account-a-bank", "fromDate": "2026-11-01", "toDate": "2026-11-07"},
    )
    assert serie["data"] is None
    assert serie["errors"][0]["message"] == "Permiso insuficiente"
    assert "1450.00" not in str(serie)

    ajena = graphql(
        client,
        "admin-empresa-b",
        SERIE,
        {"accountId": "account-a-bank", "fromDate": "2026-11-01", "toDate": "2026-11-07"},
    )
    assert ajena["data"] is None
    assert ajena["errors"][0]["message"] == "Cuenta no disponible"
    assert "Banco" not in str(ajena)


def test_retries_with_normalized_type_reuse_id_and_key_on_other_account_is_rejected(
    client: TestClient,
) -> None:
    """Tres reintentos (uno con el tipo en minúsculas, que se normaliza a
    EXPENSE) devuelven el mismo id. Usar la llave con otra cuenta de la misma
    empresa es "otros datos" y se rechaza sin insertar."""
    ids = {
        graphql(client, "admin-empresa-a", CREAR, _movimiento(transactionType=tipo))[
            "data"
        ]["createTransaction"]["id"]
        for tipo in ("EXPENSE", "expense", "EXPENSE")
    }
    assert len(ids) == 1

    otra_cuenta = graphql(
        client, "admin-empresa-a", CREAR, _movimiento(accountId="account-a-cash")
    )
    assert otra_cuenta["data"] is None
    assert "otros datos" in otra_cuenta["errors"][0]["message"].lower()
    assert sum(t.idempotency_key == "david-rojo" for t in store.transactions) == 1
