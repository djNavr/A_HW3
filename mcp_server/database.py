"""
Ukázková SQLite databáze knihkupectví, nad kterou pracuje nástroj `sql_query`.

Databáze se vytvoří automaticky při prvním spuštění MCP serveru
(soubor `data/bookshop.db`). Ručně ji lze znovu vytvořit:

    python -m mcp_server.database
"""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "bookshop.db"

SCHEMA = """
CREATE TABLE authors (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    country     TEXT NOT NULL,
    birth_year  INTEGER
);

CREATE TABLE books (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    author_id   INTEGER NOT NULL REFERENCES authors(id),
    genre       TEXT NOT NULL,
    year        INTEGER NOT NULL,      -- rok prvního vydání
    price       REAL NOT NULL,         -- cena v Kč
    stock       INTEGER NOT NULL       -- počet kusů skladem
);

CREATE TABLE customers (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL,
    city        TEXT NOT NULL
);

CREATE TABLE orders (
    id          INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    book_id     INTEGER NOT NULL REFERENCES books(id),
    quantity    INTEGER NOT NULL,
    order_date  TEXT NOT NULL,         -- ISO datum YYYY-MM-DD
    status      TEXT NOT NULL          -- 'nová' | 'odeslaná' | 'doručená' | 'zrušená'
);
"""

AUTHORS = [
    (1, "Karel Čapek", "Česko", 1890),
    (2, "Bohumil Hrabal", "Česko", 1914),
    (3, "Milan Kundera", "Česko", 1929),
    (4, "Jaroslav Hašek", "Česko", 1883),
    (5, "George Orwell", "Velká Británie", 1903),
    (6, "J. R. R. Tolkien", "Velká Británie", 1892),
    (7, "Franz Kafka", "Rakousko-Uhersko", 1883),
    (8, "Božena Němcová", "Česko", 1820),
]

BOOKS = [
    (1, "R.U.R.", 1, "sci-fi", 1920, 249.0, 12),
    (2, "Válka s mloky", 1, "sci-fi", 1936, 329.0, 8),
    (3, "Bílá nemoc", 1, "drama", 1937, 199.0, 0),
    (4, "Ostře sledované vlaky", 2, "novela", 1965, 279.0, 5),
    (5, "Příliš hlučná samota", 2, "novela", 1976, 299.0, 7),
    (6, "Nesnesitelná lehkost bytí", 3, "román", 1984, 399.0, 10),
    (7, "Žert", 3, "román", 1967, 349.0, 3),
    (8, "Osudy dobrého vojáka Švejka", 4, "satira", 1923, 459.0, 15),
    (9, "1984", 5, "dystopie", 1949, 349.0, 20),
    (10, "Farma zvířat", 5, "satira", 1945, 229.0, 14),
    (11, "Hobit", 6, "fantasy", 1937, 389.0, 9),
    (12, "Pán prstenů: Společenstvo prstenu", 6, "fantasy", 1954, 499.0, 6),
    (13, "Proměna", 7, "novela", 1915, 189.0, 11),
    (14, "Proces", 7, "román", 1925, 319.0, 4),
    (15, "Babička", 8, "román", 1855, 259.0, 18),
]

CUSTOMERS = [
    (1, "Jana Nováková", "jana.novakova@example.com", "Praha"),
    (2, "Petr Svoboda", "petr.svoboda@example.com", "Brno"),
    (3, "Lucie Dvořáková", "lucie.dvorakova@example.com", "Ostrava"),
    (4, "Tomáš Černý", "tomas.cerny@example.com", "Praha"),
    (5, "Eva Procházková", "eva.prochazkova@example.com", "Plzeň"),
    (6, "Martin Kučera", "martin.kucera@example.com", "Olomouc"),
]

ORDERS = [
    (1, 1, 9, 1, "2026-09-02", "doručená"),
    (2, 1, 11, 2, "2026-09-15", "doručená"),
    (3, 2, 8, 1, "2026-09-20", "doručená"),
    (4, 3, 6, 1, "2026-10-01", "doručená"),
    (5, 4, 12, 1, "2026-10-03", "zrušená"),
    (6, 4, 1, 3, "2026-10-10", "doručená"),
    (7, 5, 15, 2, "2026-10-12", "odeslaná"),
    (8, 2, 9, 2, "2026-10-18", "doručená"),
    (9, 6, 13, 1, "2026-10-25", "doručená"),
    (10, 1, 2, 1, "2026-11-02", "odeslaná"),
    (11, 3, 10, 4, "2026-11-05", "doručená"),
    (12, 5, 4, 1, "2026-11-11", "nová"),
    (13, 6, 11, 1, "2026-11-14", "odeslaná"),
    (14, 2, 14, 1, "2026-11-20", "nová"),
    (15, 4, 9, 1, "2026-11-28", "nová"),
]


def create_database(path: Path = DB_PATH) -> Path:
    """(Znovu) vytvoří databázi s ukázkovými daty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO authors VALUES (?, ?, ?, ?)", AUTHORS)
        conn.executemany("INSERT INTO books VALUES (?, ?, ?, ?, ?, ?, ?)", BOOKS)
        conn.executemany("INSERT INTO customers VALUES (?, ?, ?, ?)", CUSTOMERS)
        conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)", ORDERS)
    return path


def ensure_database(path: Path = DB_PATH) -> Path:
    """Vytvoří databázi jen tehdy, když ještě neexistuje."""
    if not path.exists():
        create_database(path)
    return path


if __name__ == "__main__":
    print(f"Databáze vytvořena: {create_database()}")
