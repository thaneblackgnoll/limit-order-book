# Limit Order Book

A simple, correct limit order book and matching engine in pure Python
(standard library only). Built as a small demonstration of market
microstructure and performance engineering for quantitative trading.

## What it does

- Limit orders (buy/sell) and market orders
- Time-in-force: GTC (rest, default), IOC (fill what you can, cancel the
  rest), FOK (fill in full or not at all)
- Post-only (maker-only): rejected rather than trading as a taker
- Modify / cancel-replace: change a resting order's price or qty; a
  price change or qty increase loses time priority, a qty decrease
  keeps its place; a modify that would cross is rejected
- Price-time priority matching: trades happen at the resting order's
  price, earliest order at the best price first
- Cancel by order id (O(1))
- Best bid/ask, spread, mid-price, depth snapshot
- Show the resting limit orders: `orders()` lists every resting order
  (bids best first, then asks best first, FIFO within a level) and
  `show()` prints a readable snapshot of the book

## Design

- **Prices are integers** (ticks / cents). No floats, so no rounding
  surprises in matching.
- **Bids** in a max-heap of prices, **asks** in a min-heap.
- **Each price level is an insertion-ordered dict** (order id -> order).
  Dicts preserve insertion order, so the first entry is always the
  oldest order at that price — which is exactly what price-time
  priority needs. And because the level is keyed by order id, cancel
  is O(1): no scan, no linked list to maintain.
- **Orders indexed by id** in a dict, so cancel is O(1) to find.
- **Empty price levels are dropped lazily** from the heaps on access.
- **Orders and trades use `__slots__`** to cut allocation overhead.

## The bottleneck, found and fixed

Profiling a sustained 100,000-operation mixed workload showed cancel
was the bottleneck: it averaged ~114 microseconds, ~30x slower than
every other operation. The cause was `deque.remove`, which scans the
price level with a dataclass `__eq__` comparison per order — O(level
size) with an expensive comparison.

The fix was to key each price level by order id (insertion-ordered
dict). Cancel went from ~114 microseconds to ~0.8 microseconds, and
overall throughput went from ~21k to ~430k ops/sec. Same 11/11 tests
pass; the matching logic is unchanged.

## Measured

100,000 mixed operations (60% limit adds, 20% market orders, 20%
cancels) after seeding a 20,000-order book, timing only the book call
itself. Three runs:

- Throughput: ~430k ops/sec (420k–443k)
- Mean latency: ~2.3 microseconds
- p50: ~1.8 microseconds
- p90: ~2.6–3.4 microseconds
- p99: ~7–8 microseconds
- p999: ~49–57 microseconds

## Run it

```bash
python3 -m unittest test_orderbook -v   # correctness tests
python3 benchmark.py                     # throughput + latency percentiles
python3 profile.py                       # per-operation breakdown
```

## Files

- `orderbook.py` — the engine
- `test_orderbook.py` — 11 correctness tests
- `benchmark.py` — throughput and p50/p90/p99/p999 latency
- `profile.py` — per-operation latency and bottleneck analysis

## Limitations (deliberate)

- Single-threaded, no persistence, no network / FIX feed.
- No self-trade prevention, iceberg orders, or auction phases.
- Python, not C++ — the point here is a correct, readable reference
  design, not production latency. A C++ port would keep the same
  structure (heaps + ordered levels + id index) and the same tests.
