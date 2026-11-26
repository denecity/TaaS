-- Known contents of containers (StockService, IMPLEMENTATION_PLAN 5.8): item name -> count, per container.
CREATE TABLE container_stock (
    id         TEXT PRIMARY KEY,
    updated_at INTEGER NOT NULL,
    data       TEXT NOT NULL
);
