"""A simple, correct limit order book and matching engine.

Pure Python, standard library only.

Design
------
* Prices are integers (ticks / cents). No floats anywhere, so there are
  no rounding surprises in matching or in the book.
* Bids live in a max-heap of prices (negated, since heapq is a min-heap);
  asks live in a min-heap of prices.
* Each price level is an insertion-ordered dict (order_id -> Order).
  Dicts preserve insertion order, so the first entry is always the
  oldest order at that price -- which is exactly what price-time
  priority needs. And because the level is keyed by order id, cancel
  is O(1): no scan, no linked list to maintain.
* Orders are indexed by id in a dict, so cancel is O(1) to find.
* Empty price levels are dropped from the heaps lazily (on access),
  which keeps add/cancel cheap and best-bid/ask lookup amortised O(1).

Matching
--------
A new order first trades against the opposite side while it is crossed
(buy price >= best ask, sell price <= best bid). Trades happen at the
resting order's price, FIFO within the level. Whatever is left over
rests on the book as a limit order. Market orders never rest: any
unfilled quantity is reported back to the caller.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

BUY = 1
SELL = -1


@dataclass(slots=True)
class Order:
    order_id: int
    side: int          # BUY or SELL
    price: int         # integer ticks
    qty: int
    seq: int           # arrival sequence (time priority)


@dataclass(slots=True)
class Trade:
    price: int
    qty: int
    buy_id: int
    sell_id: int
    seq: int


class OrderBook:
    """A limit order book with price-time priority matching."""

    def __init__(self) -> None:
        # price -> {order_id: Order}, insertion-ordered (FIFO within level)
        self._bids: dict[int, dict[int, Order]] = {}
        self._asks: dict[int, dict[int, Order]] = {}
        self._bid_prices: list[int] = []  # max-heap via negation
        self._ask_prices: list[int] = []  # min-heap
        self._orders: dict[int, Order] = {}
        self._next_id = 1
        self._seq = 0
        self.trades: list[Trade] = []

    # -- book state ---------------------------------------------------

    def best_bid(self) -> int | None:
        while self._bid_prices:
            price = -self._bid_prices[0]
            if self._bids.get(price):
                return price
            heapq.heappop(self._bid_prices)  # stale level, drop it
        return None

    def best_ask(self) -> int | None:
        while self._ask_prices:
            price = self._ask_prices[0]
            if self._asks.get(price):
                return price
            heapq.heappop(self._ask_prices)
        return None

    def spread(self) -> int | None:
        bid, ask = self.best_bid(), self.best_ask()
        if bid is None or ask is None:
            return None
        return ask - bid

    def mid(self) -> float | None:
        bid, ask = self.best_bid(), self.best_ask()
        if bid is None or ask is None:
            return None
        return (bid + ask) / 2

    def depth(self, levels: int = 5) -> dict:
        bids = sorted(self._bids.items(), reverse=True)[:levels]
        asks = sorted(self._asks.items())[:levels]
        return {
            "bids": [(p, sum(o.qty for o in q.values())) for p, q in bids],
            "asks": [(p, sum(o.qty for o in q.values())) for p, q in asks],
        }

    def orders(self) -> list[Order]:
        """All resting limit orders, best first: bids by price desc,
        then asks by price asc, FIFO (arrival seq) within a level."""
        out: list[Order] = []
        for price in sorted(self._bids, reverse=True):
            out.extend(sorted(self._bids[price].values(), key=lambda o: o.seq))
        for price in sorted(self._asks):
            out.extend(sorted(self._asks[price].values(), key=lambda o: o.seq))
        return out

    def show(self) -> str:
        """A readable snapshot of the resting limit orders."""
        lines = ["BIDS (best first):"]
        for price in sorted(self._bids, reverse=True):
            for o in sorted(self._bids[price].values(), key=lambda x: x.seq):
                lines.append(f"  #{o.order_id} BUY  {o.qty} @ {o.price}")
        lines.append("ASKS (best first):")
        for price in sorted(self._asks):
            for o in sorted(self._asks[price].values(), key=lambda x: x.seq):
                lines.append(f"  #{o.order_id} SELL {o.qty} @ {o.price}")
        return "\n".join(lines)

    def __len__(self) -> int:
        return len(self._orders)

    # -- orders -------------------------------------------------------

    def add_limit(self, side: int, price: int, qty: int):
        """Add a limit order. Returns (order_id, trades)."""
        if qty <= 0:
            raise ValueError("qty must be positive")
        if price <= 0:
            raise ValueError("price must be positive")
        order_id = self._next_id
        self._next_id += 1
        trades, remaining = self._match(side, price, qty, order_id)
        self.trades.extend(trades)
        if remaining > 0:
            order = Order(order_id, side, price, remaining, self._next_seq())
            self._rest(order)
        return order_id, trades

    def add_market(self, side: int, qty: int):
        """Add a market order. Returns (order_id, trades, unfilled_qty)."""
        if qty <= 0:
            raise ValueError("qty must be positive")
        order_id = self._next_id
        self._next_id += 1
        trades, remaining = self._match(side, None, qty, order_id)
        self.trades.extend(trades)
        return order_id, trades, remaining

    def cancel(self, order_id: int) -> bool:
        """Cancel a resting order. Returns True if it was on the book."""
        order = self._orders.get(order_id)
        if order is None:
            return False
        book = self._bids if order.side == BUY else self._asks
        level = book[order.price]
        del level[order_id]  # O(1): level is keyed by order id
        del self._orders[order_id]
        if not level:
            del book[order.price]
        return True

    # -- internals ----------------------------------------------------

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _rest(self, order: Order) -> None:
        book = self._bids if order.side == BUY else self._asks
        heap = self._bid_prices if order.side == BUY else self._ask_prices
        level = book.get(order.price)
        if level is None:
            book[order.price] = {order.order_id: order}
            heapq.heappush(heap, -order.price if order.side == BUY else order.price)
        else:
            level[order.order_id] = order
        self._orders[order.order_id] = order

    def _match(self, side: int, price: int | None, qty: int, aggressor_id: int):
        trades = []
        if side == BUY:
            book, best = self._asks, self.best_ask
            crosses = lambda b: price is None or b <= price
        else:
            book, best = self._bids, self.best_bid
            crosses = lambda b: price is None or b >= price
        while qty > 0:
            best_price = best()
            if best_price is None or not crosses(best_price):
                break
            level = book[best_price]
            # First inserted = oldest = first in FIFO order.
            resting = next(iter(level.values()))
            trade_qty = min(qty, resting.qty)
            if side == BUY:
                buy_id, sell_id = aggressor_id, resting.order_id
            else:
                buy_id, sell_id = resting.order_id, aggressor_id
            trades.append(Trade(best_price, trade_qty, buy_id, sell_id, self._next_seq()))
            qty -= trade_qty
            resting.qty -= trade_qty
            if resting.qty == 0:
                del level[resting.order_id]
                del self._orders[resting.order_id]
                if not level:
                    del book[best_price]
        return trades, qty
