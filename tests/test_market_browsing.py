"""Market browsing UX: enriched buttons, back chain, offers
sort/filter, ad card helpers and the price-deviation warning."""

import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from src.handlers.keyboards import market_keyboards as mkb
from src.system.message_system import _messages


def _offer(**kw):
    base = dict(
        id=7,
        id_user=555,
        crypto="GRAM",
        currency="RUB",
        crypto_rates=Decimal("80"),
        count=Decimal("104"),
        limit_deals_min=Decimal("2000"),
        limit_deals_max=Decimal("8341.26"),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _all_callbacks(markup):
    return [b.callback_data for r in markup.inline_keyboard for b in r]


class FormattingTests(unittest.TestCase):
    def test_coin_display_names(self):
        self.assertEqual(mkb._coin_display_name("BTC"), "Bitcoin (BTC)")
        self.assertEqual(mkb._coin_display_name("gram"), "Gram (GRAM)")
        self.assertEqual(mkb._coin_display_name("DOGE"), "DOGE")

    def test_price_grouping(self):
        self.assertEqual(mkb._fmt_price(Decimal("3900027.5")), "3 900 027.50")
        self.assertEqual(mkb._fmt_price(Decimal("1234.56")), "1 234.56")
        # Fiat rates render as money: two decimals, truncated not rounded up.
        self.assertEqual(mkb._fmt_price(Decimal("64.4077")), "64.40")
        self.assertEqual(mkb._fmt_price(Decimal("6383.1")), "6 383.10")
        self.assertEqual(mkb._fmt_price(Decimal("26.10926")), "26.10")
        self.assertEqual(mkb._fmt_price(Decimal("6.94")), "6.94")
        self.assertEqual(mkb._fmt_price(Decimal("62.40350000")), "62.40")
        self.assertEqual(mkb._price_with_currency(Decimal("64.4"), "RUB"), "64.40₽")
        self.assertEqual(mkb._price_with_currency(Decimal("64.4"), "USD"), "$64.40")

    def test_compact_money_and_range(self):
        self.assertEqual(mkb._compact_money(Decimal("500")), "500")
        self.assertEqual(mkb._compact_money(Decimal("3970")), "3.97K")
        self.assertEqual(mkb._compact_money(Decimal("2000")), "2K")
        self.assertEqual(mkb._fmt_range(Decimal("500"), Decimal("3970")), "500-3.97K")


class OffersKeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_offer_button_name_price_limits_and_ctx_callback(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.offers_for_deal(
            "en",
            [_offer()],
            "buy",
            page=1,
            page_base="offersPage_GRAM_3_buy_price_asc",
            coin="GRAM",
            payment_id="3",
            sort="price_asc",
            seller_names={555: "fastp2porder"},
        )
        offer_buttons = [
            b
            for r in markup.inline_keyboard
            for b in r
            if b.callback_data.startswith("viewOffer_")
        ]
        self.assertEqual(len(offer_buttons), 1)
        self.assertEqual(offer_buttons[0].text, "fastp2porder • 80₽ • 2K-8.34K")
        self.assertEqual(
            offer_buttons[0].callback_data, "viewOffer_7_3_buy_price_asc_1"
        )
        # Back walks one step: offers -> payment-method selection.
        self.assertIn("p2pBuyType_GRAM", _all_callbacks(markup))
        # Sort button cycles to the next mode.
        self.assertIn("offersPage_GRAM_3_buy_price_desc_1", _all_callbacks(markup))

    async def test_reset_filter_on_top_only_when_filter_active(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        plain = await ikb.offers_for_deal(
            "en",
            [_offer()],
            "buy",
            coin="GRAM",
            payment_id="3",
        )
        self.assertNotIn("offersResetFilter", _all_callbacks(plain))

        filtered = await ikb.offers_for_deal(
            "en",
            [_offer()],
            "buy",
            coin="GRAM",
            payment_id="3",
            filter_amount=Decimal("5000"),
        )
        self.assertEqual(
            filtered.inline_keyboard[0][0].callback_data, "offersResetFilter"
        )
        self.assertIn("offersFilter", _all_callbacks(filtered))

    async def test_sell_side_back_goes_to_sell_payment_methods(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.offers_for_deal(
            "en", [_offer()], "sell", coin="LTC", payment_id="9"
        )
        self.assertIn("p2pSellType_LTC", _all_callbacks(markup))


class SortFilterHelperTests(unittest.TestCase):
    def test_sort_offers(self):
        from src.handlers.user.sell import _sort_offers

        offers = [
            _offer(id=1, crypto_rates=Decimal("90")),
            _offer(id=2, crypto_rates=Decimal("80")),
            _offer(id=3, crypto_rates=Decimal("85")),
        ]
        self.assertEqual([o.id for o in _sort_offers(offers, "price_asc")], [2, 3, 1])
        self.assertEqual([o.id for o in _sort_offers(offers, "price_desc")], [1, 3, 2])
        self.assertEqual([o.id for o in _sort_offers(offers, "new")], [3, 2, 1])

    def test_filter_by_amount_respects_limits_and_volume(self):
        from src.handlers.user.sell import _filter_offers_by_amount

        offers = [
            _offer(id=1),  # 2000..8341.26 RUB, 104 GRAM @80
            _offer(id=2, limit_deals_min=Decimal("9000")),
            _offer(id=3, count=Decimal("10")),  # 5000 RUB = 62.5 > 10
        ]
        kept = _filter_offers_by_amount(offers, Decimal("5000"))
        self.assertEqual([o.id for o in kept], [1])
        below = _filter_offers_by_amount(offers, Decimal("1000"))
        self.assertEqual(below, [])


class DealCardHelperTests(unittest.TestCase):
    def test_price_deviation_warning_rule(self):
        from src.handlers.user.deals import _price_deviation

        # User's example: ad 80 vs market 57.86 -> +38.26% warns.
        pct = _price_deviation(Decimal("80"), Decimal("57.86"))
        self.assertIsNotNone(pct)
        self.assertEqual(pct, Decimal("38.26"))
        # Close to market: no warning.
        self.assertIsNone(_price_deviation(Decimal("64"), Decimal("64.4")))
        # Underpriced far below market also warns (signed negative).
        pct_low = _price_deviation(Decimal("40"), Decimal("57.86"))
        self.assertIsNotNone(pct_low)
        self.assertLess(pct_low, 0)
        # Tiny absolute differences never warn.
        self.assertIsNone(_price_deviation(Decimal("0.5"), Decimal("0.45")))
        # Missing market rate: no warning.
        self.assertIsNone(_price_deviation(Decimal("80"), None))
        self.assertIsNone(_price_deviation(Decimal("80"), Decimal("0")))

    def test_fmt_rate_grouping(self):
        from src.handlers.user.deals import _fmt_rate

        self.assertEqual(_fmt_rate(Decimal("6150000")), "6 150 000")
        self.assertEqual(_fmt_rate(Decimal("80")), "80")
        self.assertEqual(_fmt_rate(Decimal("57.86")), "57.86")

    def test_offer_ctx_roundtrip(self):
        from src.handlers.user.deals import _offer_ctx_suffix, _parse_offer_ctx

        ctx = _parse_offer_ctx("viewOffer_7_3_buy_price_desc_2".split("_"))
        self.assertEqual(
            ctx,
            {"payment": "3", "side": "buy", "sort": "price_desc", "page": 2},
        )
        self.assertEqual(_offer_ctx_suffix(ctx), "_3_buy_price_desc_2")
        self.assertEqual(_offer_ctx_suffix({}), "")
        self.assertEqual(_parse_offer_ctx(["viewOffer", "7"]), {})


class DealKeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def test_ad_card_keyboard_buttons_and_back(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.deal_offer_view(
            "en",
            7,
            back_callback="offersPage_GRAM_3_buy_price_asc_1",
            primary_text="Buy GRAM",
            reviews_text="Reviews - 33 - 👍 100%",
        )
        callbacks = _all_callbacks(markup)
        self.assertIn("acceptOffer_7", callbacks)
        self.assertIn("offerReviews_7", callbacks)
        self.assertIn("reportOffer_7", callbacks)
        self.assertIn("offersPage_GRAM_3_buy_price_asc_1", callbacks)
        texts = [b.text for r in markup.inline_keyboard for b in r]
        self.assertIn("Buy GRAM", texts)
        self.assertIn("Reviews - 33 - 👍 100%", texts)

    async def test_payment_selection_back_to_offer(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.deal_payment_keyboard(
            "en",
            [(3, "Sberbank ****1234")],
            back_callback="viewOffer_7_3_buy_price_asc_1",
            back_text_key="back_to_offer",
        )
        callbacks = _all_callbacks(markup)
        self.assertIn("viewOffer_7_3_buy_price_asc_1", callbacks)
        texts = [b.text for r in markup.inline_keyboard for b in r]
        self.assertIn("<- Back to offer", texts)

    async def test_amount_mode_back_changes_payment_method(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.amount_mode_keyboard(
            "en",
            "RUB",
            "GRAM",
            back_callback="dealBackToPayment",
            back_text_key="back_to_payment_method",
        )
        self.assertIn("dealBackToPayment", _all_callbacks(markup))
        texts = [b.text for r in markup.inline_keyboard for b in r]
        self.assertIn("<- Change payment method", texts)


class MessageTemplateTests(unittest.TestCase):
    def test_new_keys_exist_in_all_locales(self):
        msg_keys = [
            "amount_action_buy",
            "amount_action_sell",
            "deal_amount_prompt_fiat",
            "deal_amount_prompt_crypto",
            "offers_found_info_buy",
            "offers_found_info_sell",
            "offers_sort_line_asc",
            "offers_sort_line_desc",
            "offers_sort_line_new",
            "filter_amount_prompt",
            "ad_card_info_sell",
            "ad_card_info_buy",
            "ad_card_stats",
            "ad_card_fast_minute",
            "ad_card_fast_minutes",
            "ad_card_payment_time",
            "price_deviation_warning",
            "p2p_offer_reviews",
            "report_offer_stub",
        ]
        btn_keys = [
            "switch_amount_button",
            "max_amount_button",
            "sort_offers",
            "filter_amount",
            "filter_amount_button",
            "filter_reset",
            "back_to_payment_method",
            "back_to_offer",
            "back_to_offers",
            "buy_offer_button",
            "sell_offer_button",
            "report_offer",
            "offer_reviews",
        ]
        for loc, messages in _messages["message"].items():
            for key in msg_keys:
                self.assertIn(key, messages, f"{loc}:{key}")
        for loc, buttons in _messages["button"].items():
            for key in btn_keys:
                self.assertIn(key, buttons, f"{loc}:{key}")

    def test_templates_format_in_russian(self):
        messages = _messages["message"]["ru"]
        card = messages["ad_card_info_sell"].format(
            offer_ref='<a href="https://t.me/bot?start=O2755520">#O2755520</a>',
            seller_link='<a href="https://t.me/bot?start=u42o2755520">risks</a>',
            crypto="GRAM",
            currency="RUB",
            stats=messages["ad_card_stats"].format(
                deals=33, percent="100", volume="51"
            ),
            fast_line="",
            rate="80",
            usd_segment=" · $0.9764",
            count="104",
            min_fiat="2 000",
            max_fiat="8 341.26",
            min_crypto="25",
            max_crypto="104",
            payment_line="Сбербанк",
            time_line=messages["ad_card_payment_time"].format(minutes=15),
            terms_block="",
        )
        self.assertIn(">risks</a> продаёт GRAM за RUB", card)
        self.assertIn("33 сделок · 100% выполнено · $51", card)
        self.assertIn("Цена за 1 GRAM</b>: 80 RUB · $0.9764", card)
        self.assertIn("Способ оплаты</b>: Сбербанк", card)
        self.assertNotIn("*", card.split("Способ оплаты")[1].splitlines()[0])
        self.assertIn("Срок оплаты", card)

        warning = messages["price_deviation_warning"].format(
            pct="38.26", market="57.86", currency="RUB", rate="80"
        )
        self.assertIn("38.26%", warning)
        self.assertIn("57.86 RUB", warning)

    def test_card_helpers(self):
        from types import SimpleNamespace

        from src.handlers.user.deals import (
            _fast_line,
            _fiat_per_usd,
            _terms_block,
        )

        messages = _messages["message"]["ru"]
        offer = SimpleNamespace(terms="комм покупка Not")
        block = _terms_block(messages, offer)
        self.assertIn("<b>Условия сделки</b>:", block)
        self.assertIn("<blockquote expandable>комм покупка Not</blockquote>", block)
        self.assertEqual(_terms_block(messages, SimpleNamespace()), "")

        self.assertIn("в течение минуты", _fast_line(messages, 30))
        self.assertIn("в течение 5 мин", _fast_line(messages, 300))
        self.assertEqual(_fast_line(messages, 7200), "")
        self.assertEqual(_fast_line(messages, None), "")

        rates = {"USDTRUB": Decimal("92")}
        self.assertEqual(_fiat_per_usd("RUB", rates), Decimal("92"))
        self.assertEqual(_fiat_per_usd("USD", rates), Decimal("1"))
        self.assertIsNone(_fiat_per_usd("EUR", rates))


class AmountEntryScreenTests(unittest.TestCase):
    def _example_offer(self, **kw):
        base = dict(
            id=7,
            id_user=555,
            crypto="GRAM",
            currency="RUB",
            type_add="sell",
            crypto_rates=Decimal("83"),
            count=Decimal("1000"),
            limit_deals_min=Decimal("3000"),
            limit_deals_max=Decimal("46589.79"),
        )
        base.update(kw)
        return SimpleNamespace(**base)

    def test_fmt_grouped(self):
        from src.handlers.user.deals import _fmt_grouped

        self.assertEqual(_fmt_grouped(Decimal("46589.79")), "46 589.79")
        self.assertEqual(_fmt_grouped(Decimal("3000")), "3 000")
        self.assertEqual(_fmt_grouped(Decimal("83")), "83")
        self.assertEqual(_fmt_grouped(Decimal("0.5")), "0.5")
        self.assertEqual(_fmt_grouped(Decimal("-1234.5")), "-1 234.5")

    def test_offer_amount_bounds_use_effective_max(self):
        from src.handlers.user.deals import _offer_amount_bounds

        min_fiat, max_fiat, min_crypto, max_crypto = _offer_amount_bounds(
            self._example_offer()
        )
        self.assertEqual(min_fiat, Decimal("3000"))
        self.assertEqual(max_fiat, Decimal("46589.79"))
        self.assertTrue(str(min_crypto).startswith("36.14457"))
        self.assertTrue(str(max_crypto).startswith("561.3227"))

    def test_prompt_fiat_matches_cryptobot_layout(self):
        from src.handlers.user.deals import _amount_prompt_text

        messages = _messages["message"]["ru"]
        offer = self._example_offer()
        text = _amount_prompt_text(messages, offer, "fiat")
        self.assertIn("Пришлите сумму <b>RUB</b>, которую вы хотите купить.", text)
        self.assertIn("Цена за 🪙 1 GRAM: 🪙 83 RUB", text)
        self.assertIn("Минимум: 🪙 3 000 RUB", text)
        self.assertIn("Максимум: 🪙 46 589.79 RUB", text)

        # Buy-side offer: the visitor sells instead.
        sell_text = _amount_prompt_text(
            messages, self._example_offer(type_add="buy"), "fiat"
        )
        self.assertIn("хотите продать.", sell_text)

    def test_prompt_crypto_layout(self):
        from src.handlers.user.deals import _amount_prompt_text

        messages = _messages["message"]["ru"]
        text = _amount_prompt_text(messages, self._example_offer(), "crypto")
        self.assertIn("Пришлите сумму <b>GRAM</b>, которую вы хотите купить.", text)
        self.assertIn("Минимум: 🪙 36.14457", text)
        self.assertIn(" GRAM", text)
        self.assertIn("Максимум: 🪙 561.3227", text)

    def test_prompt_templates_format_in_all_locales(self):
        for loc, messages in _messages["message"].items():
            for key in ("deal_amount_prompt_fiat", "deal_amount_prompt_crypto"):
                rendered = messages[key].format(
                    currency="RUB",
                    crypto="GRAM",
                    action=messages["amount_action_buy"],
                    rate="83",
                    min="3 000",
                    max="46 589.79",
                )
                self.assertIn("GRAM", rendered, f"{loc}:{key}")


class AmountEntryKeyboardTests(unittest.TestCase):
    def _example_offer(self):
        return SimpleNamespace(
            id=7,
            crypto="GRAM",
            currency="RUB",
            type_add="sell",
            crypto_rates=Decimal("83"),
            count=Decimal("1000"),
            limit_deals_min=Decimal("3000"),
            limit_deals_max=Decimal("46589.79"),
        )

    def test_fiat_mode_keyboard(self):
        from src.handlers.user.deals import _amount_entry_keyboard

        markup = _amount_entry_keyboard(
            "en", self._example_offer(), "fiat", "viewOffer_7_3_buy_price_asc_1"
        )
        flat = [b for row in markup.inline_keyboard for b in row]
        self.assertEqual(
            [b.callback_data for b in flat],
            ["amountModeCrypto", "amountMax", "viewOffer_7_3_buy_price_asc_1"],
        )
        self.assertEqual(flat[0].text, "Enter in GRAM")
        self.assertEqual(flat[1].text, "Max 46 589.79 RUB")
        self.assertEqual(flat[2].text, "<- Back to offer")

    def test_crypto_mode_keyboard_swaps_toggle_and_max(self):
        from src.handlers.user.deals import _amount_entry_keyboard

        markup = _amount_entry_keyboard(
            "en", self._example_offer(), "crypto", "viewOffer_7"
        )
        flat = [b for row in markup.inline_keyboard for b in row]
        self.assertEqual(flat[0].callback_data, "amountModeFiat")
        self.assertEqual(flat[0].text, "Enter in RUB")
        self.assertEqual(flat[1].callback_data, "amountMax")
        self.assertTrue(flat[1].text.startswith("Max 561.3227"))


class AmountEntryScreenTests(unittest.TestCase):
    def _example_offer(self, **kw):
        base = dict(
            id=7,
            id_user=555,
            crypto="GRAM",
            currency="RUB",
            type_add="sell",
            crypto_rates=Decimal("83"),
            count=Decimal("1000"),
            limit_deals_min=Decimal("3000"),
            limit_deals_max=Decimal("46589.79"),
        )
        base.update(kw)
        return SimpleNamespace(**base)

    def test_fmt_grouped(self):
        from src.handlers.user.deals import _fmt_grouped

        self.assertEqual(_fmt_grouped(Decimal("46589.79")), "46 589.79")
        self.assertEqual(_fmt_grouped(Decimal("3000")), "3 000")
        self.assertEqual(_fmt_grouped(Decimal("83")), "83")
        self.assertEqual(_fmt_grouped(Decimal("0.5")), "0.5")
        self.assertEqual(_fmt_grouped(Decimal("-1234.5")), "-1 234.5")

    def test_offer_amount_bounds_use_effective_max(self):
        from src.handlers.user.deals import _offer_amount_bounds

        min_fiat, max_fiat, min_crypto, max_crypto = _offer_amount_bounds(
            self._example_offer()
        )
        self.assertEqual(min_fiat, Decimal("3000"))
        self.assertEqual(max_fiat, Decimal("46589.79"))
        self.assertTrue(str(min_crypto).startswith("36.14457"))
        self.assertTrue(str(max_crypto).startswith("561.3227"))

    def test_prompt_fiat_matches_cryptobot_layout(self):
        from src.handlers.user.deals import _amount_prompt_text

        messages = _messages["message"]["ru"]
        offer = self._example_offer()
        text = _amount_prompt_text(messages, offer, "fiat")
        self.assertIn("Пришлите сумму <b>RUB</b>, которую вы хотите купить.", text)
        self.assertIn("Цена за 🪙 1 GRAM: 🪙 83 RUB", text)
        self.assertIn("Минимум: 🪙 3 000 RUB", text)
        self.assertIn("Максимум: 🪙 46 589.79 RUB", text)

        # Buy-side offer: the visitor sells instead.
        sell_text = _amount_prompt_text(
            messages, self._example_offer(type_add="buy"), "fiat"
        )
        self.assertIn("хотите продать.", sell_text)

    def test_prompt_crypto_layout(self):
        from src.handlers.user.deals import _amount_prompt_text

        messages = _messages["message"]["ru"]
        text = _amount_prompt_text(messages, self._example_offer(), "crypto")
        self.assertIn("Пришлите сумму <b>GRAM</b>, которую вы хотите купить.", text)
        self.assertIn("Минимум: 🪙 36.14457", text)
        self.assertIn(" GRAM", text)
        self.assertIn("Максимум: 🪙 561.3227", text)

    def test_prompt_templates_format_in_all_locales(self):
        for loc, messages in _messages["message"].items():
            for key in ("deal_amount_prompt_fiat", "deal_amount_prompt_crypto"):
                rendered = messages[key].format(
                    currency="RUB",
                    crypto="GRAM",
                    action=messages["amount_action_buy"],
                    rate="83",
                    min="3 000",
                    max="46 589.79",
                )
                self.assertIn("GRAM", rendered, f"{loc}:{key}")


class AmountEntryKeyboardTests(unittest.TestCase):
    def _example_offer(self):
        return SimpleNamespace(
            id=7,
            crypto="GRAM",
            currency="RUB",
            type_add="sell",
            crypto_rates=Decimal("83"),
            count=Decimal("1000"),
            limit_deals_min=Decimal("3000"),
            limit_deals_max=Decimal("46589.79"),
        )

    def test_fiat_mode_keyboard(self):
        from src.handlers.user.deals import _amount_entry_keyboard

        markup = _amount_entry_keyboard(
            "en", self._example_offer(), "fiat", "viewOffer_7_3_buy_price_asc_1"
        )
        flat = [b for row in markup.inline_keyboard for b in row]
        self.assertEqual(
            [b.callback_data for b in flat],
            ["amountModeCrypto", "amountMax", "viewOffer_7_3_buy_price_asc_1"],
        )
        self.assertEqual(flat[0].text, "Enter in GRAM")
        self.assertEqual(flat[1].text, "Max 46 589.79 RUB")
        self.assertEqual(flat[2].text, "<- Back to offer")

    def test_crypto_mode_keyboard_swaps_toggle_and_max(self):
        from src.handlers.user.deals import _amount_entry_keyboard

        markup = _amount_entry_keyboard(
            "en", self._example_offer(), "crypto", "viewOffer_7"
        )
        flat = [b for row in markup.inline_keyboard for b in row]
        self.assertEqual(flat[0].callback_data, "amountModeFiat")
        self.assertEqual(flat[0].text, "Enter in RUB")
        self.assertEqual(flat[1].callback_data, "amountMax")
        self.assertTrue(flat[1].text.startswith("Max 561.3227"))


if __name__ == "__main__":
    unittest.main()
