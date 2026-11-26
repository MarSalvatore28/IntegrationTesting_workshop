"""Pruebas de integración de OrderSystem — Marlo Valle.

Prueba 1 y 2: de abajo hacia arriba (bottom-up).
Prueba 3 y 4: de arriba hacia abajo (top-down).
"""

import pytest

from app import cli
from app.order_service import OrderService, PaymentRejectedError
from app.payment_gateway import PaymentGateway
from tests.support.fake_db import FakeDb


# --- PRUEBA 1 (bottom-up) ------------------------------------------------------
# OrderService real + FakeDb; la pasarela se sustituye por un mock con pago aprobado.
def test_pedido_aprobado_registra_pedido_y_descuenta_stock(mocker):
    # Preparación: 9 tazas a 7.50 en la base en memoria; la pasarela aprueba el cobro.
    db = FakeDb(stock={"TAZA": 9}, prices={"TAZA": 7.5})
    pasarela = mocker.Mock(spec=PaymentGateway)
    pasarela.charge.return_value = {"approved": True, "transaction_id": "tx_100"}
    servicio = OrderService(db, pasarela)

    # Ejecución: se piden 2 tazas.
    resultado = servicio.place_order("TAZA", 2, "tok_visa")

    # Comprobaciones: total con IVA 16 % = 2 x 7.50 x 1.16 = 17.40
    assert resultado == {"order_id": "ORD-1", "total": 17.4, "status": "CONFIRMED"}
    pasarela.charge.assert_called_once_with("tok_visa", 17.4)
    assert db.orders["ORD-1"] == {
        "product_id": "TAZA",
        "quantity": 2,
        "total": 17.4,
        "transaction_id": "tx_100",
    }
    # Quedan 9 - 2 = 7 tazas en inventario.
    assert db.get_stock("TAZA") == 7


# --- PRUEBA 2 (bottom-up) ------------------------------------------------------
# PaymentGateway real + OrderService real + FakeDb; requests_mock simula el HTTP 402.
def test_pago_rechazado_no_registra_pedido_ni_toca_stock(requests_mock):
    # Preparación: el proveedor responde 402 por fondos insuficientes.
    pasarela = PaymentGateway()
    requests_mock.post(
        f"{pasarela.base_url}/charges",
        status_code=402,
        json={"reason": "insufficient_funds"},
    )
    db = FakeDb(stock={"CUADERNO": 5}, prices={"CUADERNO": 2.5})
    servicio = OrderService(db, pasarela)

    # Ejecución y comprobación: el servicio debe informar el rechazo.
    with pytest.raises(PaymentRejectedError):
        servicio.place_order("CUADERNO", 2, "tok_sin_fondos")

    # La pasarela real sí envió el cobro correcto al proveedor (2 x 2.50 x 1.16 = 5.80).
    assert requests_mock.call_count == 1
    assert requests_mock.last_request.json() == {"card_token": "tok_sin_fondos", "amount": 5.8}
    # El pedido no se registró y el inventario se conservó.
    assert db.orders == {}
    assert db.get_stock("CUADERNO") == 5


# --- PRUEBA 3 (top-down) -------------------------------------------------------
# CLI real -> OrderService real; FakeDb y pasarela simulada en las capas inferiores.
def test_cli_informa_sin_stock_y_no_cobra(mocker, capsys):
    # Preparación: solo hay 3 lápices y el usuario pide 10.
    db = FakeDb(stock={"LAPIZ": 3}, prices={"LAPIZ": 0.5})
    pasarela = mocker.Mock(spec=PaymentGateway)
    servicio = OrderService(db, pasarela)
    mocker.patch("app.cli.build_service", return_value=servicio)
    mocker.patch("builtins.input", side_effect=["lapiz", "10", "tok_123"])

    # Ejecución: el flujo completo empieza en main(), como si lo usara una persona.
    codigo = cli.main()

    # Comprobaciones: la CLI informa el error y termina con código 1.
    assert codigo == 1
    assert capsys.readouterr().out == (
        "ERROR: sin stock (Stock insuficiente para 'LAPIZ': solicitado=10, disponible=3.)\n"
    )
    # No se intentó cobrar, no se registró el pedido y el inventario sigue igual.
    pasarela.charge.assert_not_called()
    assert db.orders == {}
    assert db.get_stock("LAPIZ") == 3


# --- PRUEBA 4 (top-down) -------------------------------------------------------
# CLI real -> OrderService real -> PaymentGateway real; FakeDb y requests_mock (HTTP 500).
def test_cli_informa_falla_de_la_pasarela_sin_registrar_pedido(mocker, capsys, requests_mock):
    # Preparación: el proveedor de pagos está caído y responde HTTP 500.
    pasarela = PaymentGateway()
    requests_mock.post(f"{pasarela.base_url}/charges", status_code=500)
    db = FakeDb(stock={"MOCHILA": 4}, prices={"MOCHILA": 25.0})
    servicio = OrderService(db, pasarela)
    mocker.patch("app.cli.build_service", return_value=servicio)
    mocker.patch("builtins.input", side_effect=["MOCHILA", "1", "tok_456"])

    # Ejecución.
    codigo = cli.main()

    # Comprobaciones: la CLI no revienta, muestra el error de la pasarela y sale con 1.
    assert codigo == 1
    assert capsys.readouterr().out == (
        "ERROR: inesperado (Respuesta inesperada de la pasarela: HTTP 500.)\n"
    )
    # Se intentó cobrar 1 x 25.00 x 1.16 = 29.00 y nada quedó registrado.
    assert requests_mock.last_request.json() == {"card_token": "tok_456", "amount": 29.0}
    assert db.orders == {}
    assert db.get_stock("MOCHILA") == 4
