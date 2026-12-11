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

    def _available(self, side: int, price: int) -> int:
        """Total resting qty on the opposite side that an order at
        `price` could take (used for FOK fillability)."""
        if side == BUY:
            return sum(
                o.qty for p, lvl in self._asks.items() if p <= price
                for o in lvl.values()
            )
        return sum(
            o.qty for p, lvl in self._bids.items() if p >= price
            for o in lvl.values()
        )

    def _would_cross(self, side: int, price: int) -> bool:
        if side == BUY:
            best_ask = self.best_ask()
            return best_ask is not None and price >= best_ask
        best_bid = self.best_bid()
        return best_bid is not None and price <= best_bid

    def get_order(self, order_id: int) -> Order | None:
        """The resting order with this id, or None if it is not on the book."""
        return self._orders.get(order_id)

    # -- orders -------------------------------------------------------

    def add_limit(self, side: int, price: int, qty: int,
                  tif: str = "GTC", post_only: bool = False):
        """Add a limit order. Returns (order_id, trades).

        tif: "GTC" (good-til-cancelled, default — remainder rests),
             "IOC" (immediate-or-cancel — remainder is cancelled, never rests),
             "FOK" (fill-or-kill — fills in full immediately or not at all).
        post_only: if True, the order is rejected (no trades, nothing rests)
             when it would cross the opposite side and trade as a taker.
        """
        if qty <= 0:
            raise ValueError("qty must be positive")
        if price <= 0:
            raise ValueError("price must be positive")
        if tif not in ("GTC", "IOC", "FOK"):
            raise ValueError("tif must be GTC, IOC or FOK")
        order_id = self._next_id
        self._next_id += 1
        # Post-only: never trade as a taker.
        if post_only and self._would_cross(side, price):
            return order_id, []
        # FOK: all or nothing.
        if tif == "FOK" and self._available(side, price) < qty:
            return order_id, []
        trades, remaining = self._match(side, price, qty, order_id)
        self.trades.extend(trades)
        # IOC never rests; GTC rests the remainder.
        if remaining > 0 and tif == "GTC":
            order = Order(order_id, side, price, remaining, self._next_seq())
            self._rest(order)
        return order_id, trades

    def modify(self, order_id: int, price: int | None = None,
               qty: int | None = None) -> bool:
        """Change a resting order's price and/or qty (cancel-replace).
        Returns True on success, False if the order is not resting or
        the new price would cross the opposite side (the order is left
        unchanged). A price change or a qty increase loses time
        priority (the order moves to the back of its level); a qty
        decrease keeps its position."""
        order = self._orders.get(order_id)
        if order is None:
            return False
        new_price = price if price is not None else order.price
        new_qty = qty if qty is not None else order.qty
        if new_qty <= 0 or new_price <= 0:
            return False
        if self._would_cross(order.side, new_price):
            return False
        book = self._bids if order.side == BUY else self._asks
        if new_price != order.price:
            # Move to a new level: back of the queue, new sequence.
            old_level = book[order.price]
            del old_level[order.order_id]
            if not old_level:
                del book[order.price]
            order.price = new_price
            order.qty = new_qty
            order.seq = self._next_seq()
            self._rest(order)
        elif new_qty > order.qty:
            # Same level, qty increase loses priority: re-insert at back.
            level = book[order.price]
            del level[order.order_id]
            order.qty = new_qty
            order.seq = self._next_seq()
            level[order.order_id] = order
        else:
            # Qty decrease (or no change): keep position, update in place.
            order.qty = new_qty
        return True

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
