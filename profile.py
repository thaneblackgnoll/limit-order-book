"""Profile the order book bottleneck: which operations are slow, and why.

Times each operation type separately, and measures cancel latency as a
function of price-level size (the suspected bottleneck: deque.remove
scans the level linearly).

Run with: python3 profile.py
"""

import random
import statistics
import time

from orderbook import BUY, SELL, OrderBook


def time_op(fn, n=20000):
    """Run fn n times, return (mean, p50, p99) in microseconds."""
    lat = []
    for _ in range(n):
        t0 = time.perf_counter_ns()
        fn()
        t1 = time.perf_counter_ns()
        lat.append((t1 - t0) / 1000.0)
    lat.sort()
    return statistics.mean(lat), lat[len(lat) // 2], lat[int(len(lat) * 0.99)]


def main():
    rng = random.Random(42)
    mid = 10000

    # --- seed a realistic book ---
    book = OrderBook()
    for _ in range(20000):
        side = BUY if rng.random() < 0.5 else SELL
        price = mid - rng.randint(1, 50) if side == BUY else mid + rng.randint(1, 50)
        book.add_limit(side, price, rng.randint(1, 100))
    # level sizes
    bid_levels = {p: len(q) for p, q in book._bids.items()}
    ask_levels = {p: len(q) for p, q in book._asks.items()}
    all_sizes = sorted(bid_levels.values()) + sorted(ask_levels.values())
    print(f"seeded book: {len(book):,} resting orders, "
          f"{len(bid_levels) + len(ask_levels)} levels, "
          f"mean level size {statistics.mean(all_sizes):.0f}, "
          f"max level size {max(all_sizes)}")
    print()

    # --- per-operation latency ---
    print("Operation latency (us), 20,000 samples each:")
    print(f"{'operation':<28} {'mean':>8} {'p50':>8} {'p99':>8}")

    # limit add, non-crossing (rests on book)
    def limit_rest():
        side = BUY if rng.random() < 0.5 else SELL
        price = mid - rng.randint(60, 200) if side == BUY else mid + rng.randint(60, 200)
        book.add_limit(side, price, rng.randint(1, 100))
    m, p50, p99 = time_op(limit_rest)
    print(f"{'limit add (resting)':<28} {m:>8.2f} {p50:>8.2f} {p99:>8.2f}")

    # limit add, crossing (matches immediately)
    def limit_cross():
        side = BUY if rng.random() < 0.5 else SELL
        price = mid + rng.randint(0, 5) if side == BUY else mid - rng.randint(0, 5)
        book.add_limit(side, price, rng.randint(1, 10))
    m, p50, p99 = time_op(limit_cross)
    print(f"{'limit add (crossing)':<28} {m:>8.2f} {p50:>8.2f} {p99:>8.2f}")

    # market order
    def market():
        side = BUY if rng.random() < 0.5 else SELL
        book.add_market(side, rng.randint(1, 50))
    m, p50, p99 = time_op(market)
    print(f"{'market order':<28} {m:>8.2f} {p50:>8.2f} {p99:>8.2f}")

    # cancel (random live order)
    live = list(book._orders.keys())
    def cancel():
        if live:
            oid = live.pop(rng.randrange(len(live))) if live else None
            if oid is not None:
                book.cancel(oid)
    # rebuild live list each sample is expensive; instead sample from a fixed pool
    pool = list(book._orders.keys())[:5000]
    idx = [0]
    def cancel_pool():
        oid = pool[idx[0] % len(pool)]
        idx[0] += 1
        book.cancel(oid)
    m, p50, p99 = time_op(cancel_pool, n=5000)
    print(f"{'cancel':<28} {m:>8.2f} {p50:>8.2f} {p99:>8.2f}")
    print()

    # --- cancel latency vs level size ---
    print("Cancel latency vs price-level size:")
    print(f"{'level size':>10} {'mean us':>10} {'p99 us':>10}")
    for size in [1, 10, 50, 100, 250, 500, 1000]:
        b = OrderBook()
        ids = []
        for _ in range(size):
            oid, _ = b.add_limit(BUY, 100, 10)
            ids.append(oid)
        # time cancelling the LAST order in the level (worst case scan)
        lat = []
        for oid in ids:
            t0 = time.perf_counter_ns()
            b.cancel(oid)
            t1 = time.perf_counter_ns()
            lat.append((t1 - t0) / 1000.0)
            # re-add to keep the level full for the next sample
            nid, _ = b.add_limit(BUY, 100, 10)
            ids[ids.index(oid)] = nid
        lat.sort()
        print(f"{size:>10} {statistics.mean(lat):>10.2f} {lat[int(len(lat) * 0.99)]:>10.2f}")
    print()

    # --- market sweep vs levels swept ---
    print("Market order latency vs levels swept:")
    print(f"{'levels swept':>12} {'mean us':>10}")
    for n_levels in [1, 3, 5, 10, 20]:
        b = OrderBook()
        for i in range(n_levels):
            b.add_limit(SELL, 100 + i, 10)
        lat = []
        for _ in range(2000):
            # refill the swept levels
            for i in range(n_levels):
                b.add_limit(SELL, 100 + i, 10)
            t0 = time.perf_counter_ns()
            b.add_market(BUY, 10 * n_levels)
            t1 = time.perf_counter_ns()
            lat.append((t1 - t0) / 1000.0)
        print(f"{n_levels:>12} {statistics.mean(lat):>10.2f}")


if __name__ == "__main__":
    main()
