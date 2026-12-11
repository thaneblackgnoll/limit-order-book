"""Tests for the limit order book. Run with: python3 -m unittest test_orderbook -v"""

import unittest

from orderbook import BUY, SELL, OrderBook


class TestOrderBook(unittest.TestCase):
    def setUp(self):
        self.book = OrderBook()

    def test_empty_book(self):
        self.assertIsNone(self.book.best_bid())
        self.assertIsNone(self.book.best_ask())
        self.assertIsNone(self.book.spread())
        self.assertEqual(len(self.book), 0)

    def test_add_limit_sets_best(self):
        self.book.add_limit(BUY, 100, 10)
        self.book.add_limit(BUY, 101, 5)
        self.assertEqual(self.book.best_bid(), 101)
        self.book.add_limit(SELL, 102, 10)
        self.assertEqual(self.book.best_ask(), 102)
        self.assertEqual(self.book.spread(), 1)

    def test_limit_crosses_and_trades_at_resting_price(self):
        self.book.add_limit(SELL, 100, 10)
        _, trades = self.book.add_limit(BUY, 101, 10)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0].price, 100)  # trade at the resting price
        self.assertEqual(trades[0].qty, 10)
        self.assertIsNone(self.book.best_ask())
        self.assertEqual(len(self.book), 0)

    def test_partial_fill_leaves_remainder(self):
        self.book.add_limit(SELL, 100, 10)
        _, trades = self.book.add_limit(BUY, 100, 4)
        self.assertEqual(trades[0].qty, 4)
        self.assertEqual(self.book.best_ask(), 100)
        self.assertEqual(self.book.depth()["asks"], [(100, 6)])

    def test_price_time_priority_fifo(self):
        id1, _ = self.book.add_limit(SELL, 100, 5)
        id2, _ = self.book.add_limit(SELL, 100, 5)
        _, trades = self.book.add_limit(BUY, 100, 7)
        self.assertEqual(len(trades), 2)
        self.assertEqual(trades[0].sell_id, id1)  # earlier order first
        self.assertEqual(trades[0].qty, 5)
        self.assertEqual(trades[1].sell_id, id2)
        self.assertEqual(trades[1].qty, 2)

    def test_cancel_removes_order(self):
        oid, _ = self.book.add_limit(BUY, 100, 10)
        self.assertTrue(self.book.cancel(oid))
        self.assertIsNone(self.book.best_bid())
        self.assertFalse(self.book.cancel(oid))  # already gone

    def test_market_sweeps_multiple_levels(self):
        self.book.add_limit(SELL, 100, 5)
        self.book.add_limit(SELL, 101, 5)
        self.book.add_limit(SELL, 102, 5)
        _, trades, remaining = self.book.add_market(BUY, 12)
        self.assertEqual(remaining, 0)
        self.assertEqual([t.price for t in trades], [100, 101, 102])
        self.assertEqual([t.qty for t in trades], [5, 5, 2])
        self.assertEqual(self.book.best_ask(), 102)  # 3 left at 102

    def test_market_partial_when_book_thin(self):
        self.book.add_limit(SELL, 100, 3)
        _, trades, remaining = self.book.add_market(BUY, 10)
        self.assertEqual(len(trades), 1)
        self.assertEqual(remaining, 7)

    def test_no_trade_when_not_crossed(self):
        self.book.add_limit(SELL, 102, 10)
        _, trades = self.book.add_limit(BUY, 100, 10)
        self.assertEqual(trades, [])
        self.assertEqual(self.book.best_bid(), 100)
        self.assertEqual(self.book.best_ask(), 102)

    def test_depth_snapshot(self):
        self.book.add_limit(BUY, 100, 10)
        self.book.add_limit(BUY, 99, 5)
        self.book.add_limit(SELL, 102, 7)
        d = self.book.depth(2)
        self.assertEqual(d["bids"], [(100, 10), (99, 5)])
        self.assertEqual(d["asks"], [(102, 7)])

    def test_orders_lists_resting_limit_orders(self):
        id1, _ = self.book.add_limit(BUY, 100, 10)
        id2, _ = self.book.add_limit(BUY, 101, 5)
        id3, _ = self.book.add_limit(BUY, 100, 3)
        id4, _ = self.book.add_limit(SELL, 102, 7)
        id5, _ = self.book.add_limit(SELL, 103, 2)
        # Bids best first (price desc), then asks best first (price asc),
        # FIFO within a level.
        self.assertEqual(
            [o.order_id for o in self.book.orders()],
            [id2, id1, id3, id4, id5],
        )
        # show() prints every resting order.
        shown = self.book.show()
        for oid in (id1, id2, id3, id4, id5):
            self.assertIn(f"#{oid}", shown)
        # A cancelled order disappears from the listing.
        self.book.cancel(id3)
        self.assertEqual(
            [o.order_id for o in self.book.orders()],
            [id2, id1, id4, id5],
        )

    def test_ioc_fills_what_it_can_then_cancels(self):
        self.book.add_limit(SELL, 100, 5)
        oid, trades = self.book.add_limit(BUY, 100, 10, tif="IOC")
        self.assertEqual([t.qty for t in trades], [5])  # filled what it could
        self.assertIsNone(self.book.get_order(oid))  # remainder cancelled
        self.assertEqual(len(self.book), 0)

    def test_ioc_with_no_cross_rests_nothing(self):
        oid, trades = self.book.add_limit(BUY, 100, 10, tif="IOC")
        self.assertEqual(trades, [])
        self.assertIsNone(self.book.get_order(oid))

    def test_fok_fills_in_full_or_not_at_all(self):
        self.book.add_limit(SELL, 100, 5)
        # Only 5 available at 100; a 10-lot FOK is killed with zero fills.
        oid, trades = self.book.add_limit(BUY, 100, 10, tif="FOK")
        self.assertEqual(trades, [])
        self.assertIsNone(self.book.get_order(oid))
        self.assertEqual(self.book.best_ask(), 100)  # resting ask untouched
        # A 5-lot FOK fills in full.
        _, trades = self.book.add_limit(BUY, 100, 5, tif="FOK")
        self.assertEqual([t.qty for t in trades], [5])

    def test_post_only_rejects_crossing(self):
        self.book.add_limit(SELL, 100, 10)
        # A buy at 100 would cross, so post-only rejects it: no trade, no rest.
        oid, trades = self.book.add_limit(BUY, 100, 5, post_only=True)
        self.assertEqual(trades, [])
        self.assertIsNone(self.book.get_order(oid))
        self.assertEqual(self.book.best_ask(), 100)
        # A buy below the ask rests normally as a maker.
        oid2, trades = self.book.add_limit(BUY, 99, 5, post_only=True)
        self.assertEqual(trades, [])
        self.assertIsNotNone(self.book.get_order(oid2))
        self.assertEqual(self.book.best_bid(), 99)

    def test_modify_qty_decrease_keeps_position(self):
        id1, _ = self.book.add_limit(SELL, 100, 5)
        id2, _ = self.book.add_limit(SELL, 100, 5)
        self.assertTrue(self.book.modify(id1, qty=3))  # decrease, keeps place
        _, trades = self.book.add_limit(BUY, 100, 4)
        self.assertEqual(trades[0].sell_id, id1)  # still first
        self.assertEqual(trades[0].qty, 3)

    def test_modify_qty_increase_loses_position(self):
        id1, _ = self.book.add_limit(SELL, 100, 5)
        id2, _ = self.book.add_limit(SELL, 100, 5)
        self.assertTrue(self.book.modify(id1, qty=8))  # increase, goes to back
        _, trades = self.book.add_limit(BUY, 100, 6)
        self.assertEqual(trades[0].sell_id, id2)  # id2 now first
        self.assertEqual(trades[1].sell_id, id1)

    def test_modify_price_change_moves_level_and_loses_position(self):
        id1, _ = self.book.add_limit(SELL, 100, 5)
        id2, _ = self.book.add_limit(SELL, 101, 5)
        self.assertTrue(self.book.modify(id1, price=101))
        self.assertEqual(self.book.depth()["asks"], [(101, 10)])
        # id2 was at 101 first, so it still trades before id1.
        _, trades = self.book.add_limit(BUY, 101, 6)
        self.assertEqual(trades[0].sell_id, id2)
        self.assertEqual(trades[1].sell_id, id1)

    def test_modify_rejects_crossing_and_missing(self):
        self.book.add_limit(SELL, 100, 5)
        oid, _ = self.book.add_limit(BUY, 99, 5)
        # A modify to a crossing price is rejected; the order is unchanged.
        self.assertFalse(self.book.modify(oid, price=100))
        self.assertEqual(self.book.get_order(oid).price, 99)
        self.assertFalse(self.book.modify(99999, price=98))

    def test_invalid_qty_raises(self):
        with self.assertRaises(ValueError):
            self.book.add_limit(BUY, 100, 0)
        with self.assertRaises(ValueError):
            self.book.add_market(SELL, -5)


if __name__ == "__main__":
    unittest.main()
