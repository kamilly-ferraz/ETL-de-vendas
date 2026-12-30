"""API de consulta das vendas processadas pelo pipeline (main.py)."""
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from main import extract_data, generate_sample_data, load_data, transform_data

PASTA = Path(__file__).parent


def caminho_do_banco() -> str:
    return os.getenv("SALES_DB", str(PASTA / "sales.db"))


@asynccontextmanager
async def preparar_banco(_: FastAPI):
    """Na primeira execução, roda o pipeline para criar o banco."""
    if not os.path.exists(caminho_do_banco()):
        csv = str(PASTA / "sales_data.csv")
        generate_sample_data(csv)
        load_data(*transform_data(extract_data(csv)), db_name=caminho_do_banco())
    yield


app = FastAPI(title="Vendas API", version="1.0.0", lifespan=preparar_banco)


def conexao():
    # check_same_thread: o FastAPI pode abrir e fechar a conexão em threads diferentes.
    con = sqlite3.connect(caminho_do_banco(), check_same_thread=False)
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


Banco = Annotated[sqlite3.Connection, Depends(conexao)]


class NovaVenda(BaseModel):
    order_id: int = Field(gt=0)
    product: str = Field(min_length=1, max_length=80)
    quantity: int = Field(gt=0)
    price: float = Field(gt=0, allow_inf_nan=False)
    order_date: date


class Venda(NovaVenda):
    total_sales: float


class Resumo(BaseModel):
    product: str
    orders: int
    total_sales: float


COLUNAS = "order_id, product, quantity, price, date(order_date) AS order_date, total_sales"


@app.get("/vendas", response_model=list[Venda])
def listar_vendas(
    banco: Banco,
    produto: str | None = None,
    inicio: date | None = None,
    fim: date | None = None,
    limite: Annotated[int, Query(ge=1, le=100)] = 50,
    pular: Annotated[int, Query(ge=0)] = 0,
):
    if inicio and fim and inicio > fim:
        raise HTTPException(422, "A data inicial precisa ser anterior à final.")
    filtros, valores = [], []
    if produto:
        filtros.append("product = ? COLLATE NOCASE")
        valores.append(produto)
    if inicio:
        filtros.append("date(order_date) >= ?")
        valores.append(inicio.isoformat())
    if fim:
        filtros.append("date(order_date) <= ?")
        valores.append(fim.isoformat())
    onde = f"WHERE {' AND '.join(filtros)}" if filtros else ""
    linhas = banco.execute(
        f"SELECT {COLUNAS} FROM sales_raw {onde} ORDER BY order_date, order_id LIMIT ? OFFSET ?",
        [*valores, limite, pular],
    )
    return [dict(linha) for linha in linhas]


@app.get("/vendas/resumo", response_model=list[Resumo])
def resumir_por_produto(banco: Banco):
    linhas = banco.execute(
        """SELECT product, COUNT(*) AS orders, ROUND(SUM(total_sales), 2) AS total_sales
           FROM sales_raw GROUP BY product ORDER BY total_sales DESC"""
    )
    return [dict(linha) for linha in linhas]


@app.get("/vendas/{order_id}", response_model=Venda)
def buscar_venda(order_id: int, banco: Banco):
    linha = banco.execute(f"SELECT {COLUNAS} FROM sales_raw WHERE order_id = ?", [order_id]).fetchone()
    if linha is None:
        raise HTTPException(404, "Venda não encontrada.")
    return dict(linha)


@app.post("/vendas", response_model=Venda, status_code=201)
def registrar_venda(venda: NovaVenda, banco: Banco):
    total = round(venda.quantity * venda.price, 2)
    # Verificação e gravação em um só comando: dois pedidos iguais não duplicam a venda.
    gravadas = banco.execute(
        """INSERT INTO sales_raw (order_id, product, quantity, price, order_date, total_sales)
           SELECT ?, ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM sales_raw WHERE order_id = ?)""",
        [venda.order_id, venda.product, venda.quantity, venda.price,
         f"{venda.order_date.isoformat()} 00:00:00", total, venda.order_id],
    ).rowcount
    banco.commit()
    if not gravadas:
        raise HTTPException(409, "Já existe uma venda com esse número.")
    return {**venda.model_dump(), "total_sales": total}
