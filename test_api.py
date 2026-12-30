import pytest
from fastapi.testclient import TestClient

from api import app

NOVA = {"order_id": 10, "product": "Mouse", "quantity": 4, "price": 25.0, "order_date": "2023-02-01"}


@pytest.fixture
def cliente(tmp_path, monkeypatch):
    monkeypatch.setenv("SALES_DB", str(tmp_path / "teste.db"))
    with TestClient(app) as c:
        yield c


def test_pipeline_cria_o_banco_e_descarta_linha_incompleta(cliente):
    vendas = cliente.get("/vendas").json()
    assert [v["order_id"] for v in vendas] == [1, 2, 3, 5]
    assert vendas[1]["total_sales"] == 50


def test_filtra_por_produto_e_periodo(cliente):
    assert len(cliente.get("/vendas", params={"produto": "mouse"}).json()) == 1
    r = cliente.get("/vendas", params={"inicio": "2023-01-16", "fim": "2023-01-17"}).json()
    assert [v["order_id"] for v in r] == [2, 3]


def test_paginacao(cliente):
    r = cliente.get("/vendas", params={"limite": 2, "pular": 1}).json()
    assert [v["order_id"] for v in r] == [2, 3]


@pytest.mark.parametrize("params", [{"inicio": "2023-02-01", "fim": "2023-01-01"}, {"limite": 0}, {"inicio": "ontem"}])
def test_recusa_consulta_invalida(cliente, params):
    assert cliente.get("/vendas", params=params).status_code == 422


def test_venda_nova_entra_no_resumo(cliente):
    r = cliente.post("/vendas", json=NOVA)
    assert r.status_code == 201 and r.json()["total_sales"] == 100
    assert cliente.get("/vendas/10").json() == r.json()
    mouse = next(p for p in cliente.get("/vendas/resumo").json() if p["product"] == "Mouse")
    assert mouse == {"product": "Mouse", "orders": 2, "total_sales": 150}


def test_nao_duplica_venda(cliente):
    cliente.post("/vendas", json=NOVA)
    assert cliente.post("/vendas", json=NOVA).status_code == 409
    assert len(cliente.get("/vendas", params={"produto": "Mouse"}).json()) == 2


@pytest.mark.parametrize("campo,valor", [("quantity", 0), ("price", -1), ("product", ""), ("order_date", "x")])
def test_recusa_venda_invalida(cliente, campo, valor):
    assert cliente.post("/vendas", json={**NOVA, campo: valor}).status_code == 422


def test_venda_inexistente(cliente):
    assert cliente.get("/vendas/999").status_code == 404


def test_filtro_nao_executa_sql(cliente):
    assert cliente.get("/vendas", params={"produto": "' OR 1=1 --"}).json() == []
