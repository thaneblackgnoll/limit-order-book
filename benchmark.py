"""Benchmark the order book: throughput and latency percentiles.

Seeds the book, then runs a mix of limit adds, market orders and
cancels, timing only the book call itself (random generation and
bookkeeping sit outside the timed region).

Run with: python3 benchmark.py
"""

import random
import statistics
import time

from orderbook import BUY, SELL, OrderBook


def main(seed: int = 42, n_seed: int = 20000, n_ops: int = 100000) -> None:
    rng = random.Random(seed)
    book = OrderBook()
    mid = 10000  # $100.00 in cents

    for _ in range(n_seed):
        side = BUY if rng.random() < 0.5 else SELL
        price = mid - rng.randint(1, 50) if side == BUY else mid + rng.randint(1, 50)
        book.add_limit(side, price, rng.randint(1, 100))

    latencies: list[float] = []
    live_ids: list[int] = []

    for _ in range(n_ops):
        r = rng.random()
        if r < 0.6:  # limit add
            side = BUY if rng.random() < 0.5 else SELL
            price = mid - rng.randint(0, 60) if side == BUY else mid + rng.randint(0, 60)
            qty = rng.randint(1, 100)
            t0 = time.perf_counter_ns()
            oid, _ = book.add_limit(side, price, qty)
            t1 = time.perf_counter_ns()
            live_ids.append(oid)
        elif r < 0.8:  # market order
            side = BUY if rng.random() < 0.5 else SELL
            qty = rng.randint(1, 50)
            t0 = time.perf_counter_ns()
            book.add_market(side, qty)
            t1 = time.perf_counter_ns()
        else:  # cancel
            if not live_ids:
                continue
            oid = live_ids.pop()
            t0 = time.perf_counter_ns()
            book.cancel(oid)
            t1 = time.perf_counter_ns()
        latencies.append((t1 - t0) / 1000.0)  # microseconds

    latencies.sort()
    n = len(latencies)

    def pct(p: float) -> float:
        return latencies[min(n - 1, int(p * n))]

    total_s = sum(latencies) / 1e6
    print(f"ops:            {n:,}")
    print(f"throughput:     {n / total_s:,.0f} ops/sec")
    print(f"mean latency:   {statistics.mean(latencies):.2f} us")
    print(f"p50:            {pct(0.50):.2f} us")
    print(f"p90:            {pct(0.90):.2f} us")
    print(f"p99:            {pct(0.99):.2f} us")
    print(f"p999:           {pct(0.999):.2f} us")
    print(f"best bid:       {book.best_bid()}")
    print(f"best ask:       {book.best_ask()}")
    print(f"spread:         {book.spread()}")
    print(f"resting orders: {len(book):,}")
    print(f"total trades:   {len(book.trades):,}")


if __name__ == "__main__":
    main()
