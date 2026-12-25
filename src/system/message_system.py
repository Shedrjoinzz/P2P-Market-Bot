_messages = {
    "message": {
        "ru": {
            "new_user": "<b>Добро пожаловать!</b>\n\n<a href='https://t.me/Vagif0'>Мультивалютный криптокошелёк.</a> Покупайте и продавайте погда хотите\n\nПодписывайтесь на наш канал и вступайте в общий чат.",
            "old_user": "<a href='https://t.me/Vagif0'>Мультивалютный криптокошелёк.</a> Покупайте и продавайте когда хотите\n\nПодписывайтесь на наш канал и вступайте в общий чат.",
            "new_ref": "У вас новый реферал!",
            "ref_amount": "Вы получили реферальное вознаграждение",
            "ban": "<b>Вы заблокированы Администрацией!</b>",
            "p2p": "💠 Здесь вы можете купить или продать криптовалюту переводом на карту или электронным кошельком",
            "wallet": "👛 <b>Кошелёк</b>\n\n{}",
            "none_balances": "<i>Здесь пока пусто</i>",
            "selection_deposit_message": "Выберите криптовалюту для пополнения баланса.",
            "deposit_more_network": "Выберите сеть для пополнения баланса {}.",
            "get_deposit_cryptocurrency": "Используйте адрес ниже для пополнения баланса.\n\nМонета: <b>{}</b>\nСеть: <b>{}</b>\n\n<code>{}</code>\n\nОтправляйте только <b>{}</b> через сеть <b>{}</b>, иначе монеты будут утеряны.",
            "war_deposit_crypto": "Для пополнения криптовалютой {} обратитесь в поддержку @Vagif0",
            "setting": "👤 <b>{} {}</b>\n\nЛокальная валюта: {}",
            "referrals_information": """
👥 Приглашайте активных пользователей в бот и зарабатывайте криптовалюту.

Вы получаете следующие вознаграждения за приглашённых пользователей:
• 30% от комиссии их сделок в P2P Маркете, созданных ими в качестве тейкера.

Скопируйте одну из ссылок ниже, чтобы пригласить рефералов:
• t.me/CoinsiP2PBot?start={id_user}
• t.me/CoinsiP2PBot?start={id_user}-market для перехода в P2P Маркет

Статистика за всё время:
Вы пригласили: {referrals}""",
            "select_language_bot": "Выберите язык бота.",
            "select_currency_bot": "Выберите локальную валюту.",
            "time_take_user": "Не торопитесь",
            "select_type_ad": "Выберите тип объявления.",
            "select_cryptocurrency_ad": "Выберите криптовалюту, которую вы хотите {}.",
            "select_cryptocurrency_ad_type_message_sell": "продать",
            "select_cryptocurrency_ad_type_message_buy": "купить",
            "select_currency_ad_type_message": "За какую валюту вы хотите {} {}?",
            "select_currency_ad_rate_message": """
Пришлите фиксированную цену в {} что бы {} {}.

<b>Биржевой курс:</b> {}
<b>Источник курса:</b> Binance

<b>Цена за 1 {}:</b> = {}

⚠️ <i>Мы не несём ответственности за ошибки в предоставляемых третьими лицами биржевых курсах.</i>""",
            "message_ad_min_and_max_crypto_rate": "Фиксированная цена должна быть в диапазоне от {} до {}.",
            "error_ad_crypto_rate": "К сожалению, вы прислали некорректную цену",
            "offer_not_found": "Объявление не найдено или уже удалено.",
            "no_offers_found": "По выбранному способу оплаты объявлений не найдено.",
            "offers_found_title": "🧾 Найденные объявления:\n\nНажмите на объявление, чтобы открыть сделку:",
            "select_payment_buy": "Выберите способ оплаты для покупки криптовалюты за {}.",
            "orders_empty": "У вас пока нет сделок.",
            "orders_title": "🗳 <b>Мои сделки</b>\n\nВыберите сделку:",
            "order_not_found": "Сделка не найдена или уже обработана.",
            "error_deal_own_offer": "Нельзя принять собственное объявление.",
            "error_deal_create": "Не удалось создать сделку: недостаточно средств, объявление недоступно или остаток объёма слишком мал.",
            "error_deal_state": "Действие недоступно: сделка уже в другом статусе.",
            "error_deal_amount_limits": "Сумма должна быть от {} до {} {}.",
            "enter_deal_amount": "Введите сумму в {} (от {} до {}):",
            "select_deal_payment": "Выберите способ оплаты по сделке:",
            "deal_side_sell": "Продажа",
            "deal_side_buy": "Покупка",
            "deal_offer_info": "🧾 <b>Объявление #{offer_id}</b>\n\n<b>Тип:</b> {side}\n<b>Цена:</b> {rate} {currency}\n<b>Доступно:</b> {count} {crypto}\n<b>Лимиты:</b> {min} ~ {max} {currency}\n<b>Способы оплаты:</b>\n{payment_lines}",
            "order_info": "🧾 <b>Сделка #{order_id}</b>\n\n<b>Статус:</b> {status}\n<b>{side}:</b> {count} {crypto}\n<b>Сумма:</b> {fiat} {currency}\n<b>Курс:</b> {rate}\n<b>Оплата:</b> {payment_method} <code>{payment_data}</code>\n<b>Контрагент:</b> <code>{counterparty}</code>{expires_line}\n{hint}",
            "order_expires_line": "\n<b>Оплатить до:</b> <code>{expires}</code>",
            "deal_status_created": "⏳ Ожидает оплаты",
            "deal_status_paid": "💸 Оплачено, ожидает подтверждения",
            "deal_status_completed": "✅ Завершена",
            "deal_status_cancelled": "❌ Отменена",
            "deal_status_expired": "⌛ Истекла",
            "deal_status_disputed": "⚠️ Открыт спор",
            "order_hint_buyer_created": "💡 Оплатите по реквизитам выше и нажмите «Я оплатил».",
            "order_hint_seller_created": "💡 Ожидаем оплату от покупателя.",
            "order_hint_buyer_paid": "💡 Ожидаем, пока продавец подтвердит получение оплаты.",
            "order_hint_seller_paid": "💡 Проверьте поступление оплаты и нажмите «Я получил оплату».",
            "order_hint_disputed": "⚠️ Эскроу заморожено. Разрешение спора — вручную через поддержку.",
            "order_hint_final": "Сделка закрыта.",
            "payment_confirmed_alert": "✅ Оплата отмечена. Ожидаем подтверждения продавца.",
            "deal_completed_alert": "✅ Сделка завершена, криптовалюта зачислена покупателю.",
            "cancel_deal_alert": "Сделка отменена, резерв возвращён.",
            "dispute_opened_alert": "⚠️ Спор открыт. Эскроу заморожено до разрешения вручную.",
            "payment_not_found": "Способ оплаты не найден или уже удалён.",
            "error_insufficient_balance": "Недостаточно средств на балансе для создания объявления.\n\nВаш баланс: {} {}",
            "message_count_ad_crypto_sell": "Пришлите общий объём {}, который вы хотите {}.\n\nВаш баланс: {} {} ({})",
            "message_count_ad_crypto_buy": "Пришлите общий объём {}, который вы хотите {}.",
            "error_message_total_buy_max": "Общий объём не может быть больше чем {:.1f} {}",
            "error_message_total_sell_max": "Общий объём не может быть больше чем {:.8f} {}",
            "error_invalid_value": "Некорректное значение.",
            "error_message_total_buy_min": "Общий объём не может быть меньше чем {:.1f} {}",
            "error_message_total_balance_max": "Общий объём не может быть больше чем {} {}",
            "error_message_total_balance_min": "Общий объём не может быть меньше чем {:.8f} {}\nМинимум: {}",
            "error_show_alert_message_balance": "У вас не достаточно монет. Пополните баланс.\n\nМинимум: {:.8f} {} ({} {})\nВаш баланс: {} {}",
            "message_limit_ad_orders": """
Пришлите лимиты сделки в {} через дефис, которые определяют минимальную и максимальную сумму одной сделки (например, <code>{}-{}</code> или <code>{}-{}</code>).

<b>Текущий объем:</b> {} {} {}

<b>Минимум:</b> {} {}
<b>Максимум:</b> {} {}""",
            "error_ad_limit": "Некорректные лимиты. Пришлите лимиты сделки в {} через дефис",
            "error_min_limit": "Минимальный лимит не может быть меньше {} {}.",
            "error_min_max_limit": "Минимальный лимит не может быть больше максимального лимита.",
            "error_max_limit": "Максимальный лимит не может быть больше {} {}.",
            "error_payment_ad": "У вас нет платёжных реквизитов для получения оплаты в {}. Добавьте реквизиты или смените валюту в P2P → Оплата и валюта.",
            "p2p_payment": "Здесь вы можете управлять своими платёжными реквизитами, которые используются в P2P Маркете.",
            "p2p_currency_payment_message": "Здесь вы можете выбрать валюту отображаемых объявлений или управлять своими способами оплаты.",
            "select_p2p_currency": "Выберите локальную валюту для покупки и продажи монет в P2P Маркете.",
            "message_select_p2p_payments_currency": "Выберите валюту.",
            "message_select_payments": "Выберите способ оплаты для принятия платежей в {}.",
            "message_payments_data": "Пришлите реквизиты для получения платежей через {}.",
            "message_add_title_payments": "По желанию добавьте название для реквизитов, которое поможет вам отличить их от других (до 20 символов).",
            "message_min_characters": "Минимум 5 символов",
            "message_max_characters": "Максимум 150 символов",
            "message_successfully_add_payments": "✅ Реквизиты успешно добавлены.",
            "error_max_count_payments": "Ограничение в {} реквизитов",
            "payment_info": """
<b>Платёжные реквизиты</b>

<b>Название:</b> {}
<b>Тип:</b> {}
<b>Валюты:</b> {}
<b>Способ оплаты:</b> {}
<b>Реквизиты:</b> <code>{}</code>""",
            "not_specific_title_payment": "<i>не указано</i>",
            "message_new_add_title_payments": "Пришлите новое название для реквизитов, которое поможет вам отличить их от других (до 20 символов).",
            "message_delete_payment": "❌ Вы уверены, что хотите удалить эти реквизиты?",
            "alert_success_delete_payment": "✅ Реквизиты успешно удалены",
            "select_payments_method_sell": "Выберите от 1 до 5 платёжных реквизитов, которые вы хотите использовать в качестве способов оплаты.",
            "select_time_deals": "Выберите количество времени, в течение которого должна быть отправлена оплата.",
            "verification_and_confirmation": """
<b>Проверка и подтверждение</b>

{} {} за {}.

<b>Цена:</b> {} {}

<b>Общий объём:</b> {} {}
<b>Лимиты:</b> {} {} ~ {} {}

<b>Способы оплаты:</b>
{}

<b>Срок оплаты:</b> {}""",
            "alert_success_create_offer": "✅ Объявление успешно создано",
            "select_cryptocurrency_sell": "Выберите криптовалюту, которую вы хотите продать",
            "select_cryptocurrency_buy": "Выберите криптовалюту, которую вы хотите купить",
            "offers_manager": "🔋 Здесь вы можете управлять своими объявлениями.",
            "offer_info": """

🧾 <b>Объявление</b> <a href='http://t.me/CoinsiP2PBot?start=C{}'>#C{}</a>

{} {} за {}.

<b>Цена:</b> {} {}

<b>Общий объём:</b> {} {}
<b>Лимиты:</b> {} {} ~ {} {}

<b>Способы оплаты:</b>
{}
<b>Срок оплаты:</b> {}

{}
""",
            "active_ad": "👌 <b>Активно.</b> Объявление показывается в общем списке.",
            "deactive_ad": "🙈 <b>Неактивно.</b> Объявление не показывается в общем списке.",
            "max_offer": "Максимум вы можете создать 15 объявлений",
            "success_edit_volume": "✅ Объём успешно изменён.",
            "success_edit_limit": "✅ Лимиты успешно изменены",
            "success_edit_payment": "✅ Реквизиты успешно изменены",
            "delete_offer": "❌ Вы уверены, что хотите удалить это объявление?",
            "success_delete_offer": "✅ Объявление было успешно удалено",
            "select_payment_sell": "Выберите способ оплаты для продажи криптовалюты за {}.",
            "unsupported_language": "❌ Этот язык не поддерживается.",
            "error_generic": "⚠️ Произошла ошибка. Попробуйте позже.",
            "admin_addcoin_usage": "Использование: /addcoin <СИМВОЛ> (например: /addcoin SOL)",
            "admin_coin_already_listed": "Монета {coin} уже в листинге.",
            "admin_coin_reenabled": "✅ Монета {coin} снова включена в листинг.",
            "admin_coin_enable_failed": "Не удалось включить монету {coin}.",
            "admin_coin_added": "✅ Монета {coin} добавлена в листинг. Курсы подтянутся в течение ~10 секунд.",
            "admin_coin_not_on_binance": "❌ Монета {coin} не найдена на Binance (нет пары USDT/RUB) или произошла ошибка.",
            "admin_delcoin_usage": "Использование: /delcoin <СИМВОЛ>",
            "admin_coin_delisted": "⏸ Монета {coin} снята с листинга.",
            "admin_coin_not_listed": "Монета {coin} не найдена в листинге.",
            "admin_coins_empty": "Листинг пуст.",
            "admin_coins_title": "🧾 <b>Листинг монет</b>",
        },
        "en": {
            "new_user": "<b>Welcome!</b>\n\nBuy, sell and pay with cryptocurrency whenever you want.\n\n Join our channel and our chat",
            "old_user": "Buy, sell and pay with cryptocurrency whenever you want.\n\n Join our channel and our chat",
            "new_ref": "You have a new referral!",
            "ref_amount": "You recevied a referral reward",
            "ban": "<b>You are blocked by the Administration!</b>",
            "p2p": "💠 Here you can buy or sell cryptocurrency by transfer to a card or e-wallet.",
            "wallet": "👛 <b>Wallet</b>\n\n{}",
            "none_balances": "<i>It`s empty here yet</i>",
            "selection_deposit_message": "Choose a cryptocurrency you want to deposit.",
            "deposit_more_network": "Choose a network to deposit {}.",
            "get_deposit_cryptocurrency": "Use address to deposit coins.\n\nCoin: <b>{}</b>\nNetwork: <b>{}</b>\n\n<code>{}</code>\n\nSend only <b>{}</b> via <b>{}</b> to this address, otherwise coins will be lost.",
            "war_deposit_crypto": "To top up with cryptocurrency {}, contact support @Vagif0",
            "setting": "👤 <b>{} {}</b>\n\nLocal currency: {}",
            "referrals_information": """
👥 Invite active users and earn rewards in cryptocurrency.

You are earning these rewards for invited users:
• 30% commission of orders created as a taker in the Market.

Use these links below, to invite users:
• t.me/CoinsiP2PBot?start={id_user}
• t.me/CoinsiP2PBot?start={id_user}-market

Statistics for all time:
You have invited: {referrals}""",
            "select_language_bot": "Choose a language.",
            "select_currency_bot": "Choose a fiat currency used to display equivalent amounts of cryptocurrencies.",
            "time_take_user": "Take your time",
            "select_type_ad": "Choose an offer type.",
            "select_cryptocurrency_ad": "Choose a cryptocurrency you want to {}.",
            "select_cryptocurrency_ad_type_message_sell": "sell",
            "select_cryptocurrency_ad_type_message_buy": "buy",
            "select_currency_ad_type_message": "Choose a fiat currency to {} {}.",
            "select_currency_ad_rate_message": """
Send a price in {} used to {} {}.

<b>Market price:</b> {}
<b>Provider:</b> Binance

<b>Price for 1 {}:</b>  {}

⚠️ <i>We do not guarantee that market prices provided by third parties will always be correct.</i>""",
            "message_ad_min_and_max_crypto_rate": "Fixed price must be more than {} and less than {}.",
            "error_ad_crypto_rate": "This price is incorrect.",
            "error_message_total_buy_max": "Total volume must be less than {:.1f} {}",
            "error_message_total_buy_min": "Total volume must be more than {:.1f} {}",
            "error_message_total_sell_max": "Total volume must be less than {:.8f} {}",
            "error_invalid_value": "Invalid value.",
            "offer_not_found": "Advertisement not found or already deleted.",
            "no_offers_found": "No offers found for the selected payment method.",
            "offers_found_title": "🧾 Found offers:\n\nTap an offer to open a deal:",
            "select_payment_buy": "Select a payment method for buying crypto with {}.",
            "orders_empty": "You have no deals yet.",
            "orders_title": "🗳 <b>My deals</b>\n\nSelect a deal:",
            "order_not_found": "Deal not found or already processed.",
            "error_deal_own_offer": "You cannot accept your own offer.",
            "error_deal_create": "Could not create the deal: insufficient funds, offer unavailable, or remaining volume too small.",
            "error_deal_state": "Action unavailable: the deal is already in another status.",
            "error_deal_amount_limits": "Amount must be between {} and {} {}.",
            "enter_deal_amount": "Enter the amount in {} (from {} to {}):",
            "select_deal_payment": "Select the payment method for this deal:",
            "deal_side_sell": "Sell",
            "deal_side_buy": "Buy",
            "deal_offer_info": "🧾 <b>Offer #{offer_id}</b>\n\n<b>Type:</b> {side}\n<b>Price:</b> {rate} {currency}\n<b>Available:</b> {count} {crypto}\n<b>Limits:</b> {min} ~ {max} {currency}\n<b>Payment methods:</b>\n{payment_lines}",
            "order_info": "🧾 <b>Deal #{order_id}</b>\n\n<b>Status:</b> {status}\n<b>{side}:</b> {count} {crypto}\n<b>Amount:</b> {fiat} {currency}\n<b>Rate:</b> {rate}\n<b>Payment:</b> {payment_method} <code>{payment_data}</code>\n<b>Counterparty:</b> <code>{counterparty}</code>{expires_line}\n{hint}",
            "order_expires_line": "\n<b>Pay by:</b> <code>{expires}</code>",
            "deal_status_created": "⏳ Awaiting payment",
            "deal_status_paid": "💸 Paid, awaiting confirmation",
            "deal_status_completed": "✅ Completed",
            "deal_status_cancelled": "❌ Cancelled",
            "deal_status_expired": "⌛ Expired",
            "deal_status_disputed": "⚠️ Dispute open",
            "order_hint_buyer_created": '💡 Pay using the details above, then tap "I have paid".',
            "order_hint_seller_created": "💡 Waiting for payment from the buyer.",
            "order_hint_buyer_paid": "💡 Waiting for the seller to confirm receipt.",
            "order_hint_seller_paid": '💡 Check the payment arrived, then tap "I received payment".',
            "order_hint_disputed": "⚠️ Escrow is frozen. Dispute resolution is handled manually via support.",
            "order_hint_final": "This deal is closed.",
            "payment_confirmed_alert": "✅ Payment marked. Waiting for the seller to confirm.",
            "deal_completed_alert": "✅ Deal completed, crypto credited to the buyer.",
            "cancel_deal_alert": "Deal cancelled, reservation released.",
            "dispute_opened_alert": "⚠️ Dispute opened. Escrow is frozen until manual resolution.",
            "payment_not_found": "Payment method not found or already deleted.",
            "error_insufficient_balance": "Insufficient balance to create this advertisement.\n\nYour balance: {} {}",
            "message_count_ad_crypto_sell": "Send a total volume of {} you want to {}.\n\nYour balance: {} {} ({})",
            "message_count_ad_crypto_buy": "Send a total volume of {} you want to {}.",
            "error_message_total_balance_max": "Total volume must be less than {} {}",
            "error_message_total_balance_min": "Total volume must be more than {:.8f} {}\nMin: {}",
            "error_show_alert_message_balance": "Not enough coins to create a new offer.\n\nMin: {:.8f} {} ({} {})\nYour balance: {} {}",
            "message_limit_ad_orders": """
Send order limits in {} separated by a hyphen (e.g. {}-{} or {}-{}).

Current volume: {} {} {}

Min: {} {}
Max: {} {}""",
            "error_ad_limit": "These order limits are incorrect. Send order limits in {} separated by a hyphen.",
            "error_min_limit": "Minimum order limit must be more than {} {}.",
            "error_min_max_limit": "Minimum order limit must be less than the maximum order limit.",
            "error_max_limit": "Maximum order limit must be less than {} {}.",
            "error_payment_ad": "You have no added payment details for {}. Add new payment details or change your Market currency in <i>P2P → Payment & Currency</i>.",
            "p2p_payment": "Here you can manage your payment details used to receive money via the Market.",
            "p2p_currency_payment_message": "Here you can change your P2P Market currency used to display offers and manage your payment details.",
            "select_p2p_currency": "Choose a fiat currency used to display offers in the P2P Market.",
            "message_select_p2p_payments_currency": "Choose a fiat currency of a payment method.",
            "message_select_payments": "Choose a payment method to sell coins for {}.",
            "message_payments_data": "Enter payment info to receive money via {}..",
            "message_add_title_payments": "Enter a display name that will help you identify these payment details among others (up to 20 characters).",
            "message_min_characters": "Minimum of 5 characters",
            "message_max_characters": "Maximum of 150 characters",
            "message_successfully_add_payments": "✅ Payment details added successfully.",
            "error_max_count_payments": "Limit of {} details",
            "payment_info": """
<b>Payment Details</b>

<b>Name:</b> {}
<b>Type:</b> {}
<b>Supported currencies:</b> {}
<b>Payment method:</b> {}
<b>Payment details:</b> <code>{}</code>""",
            "not_specific_title_payment": "<i>not specified</i>",
            "message_new_add_title_payments": "Send a new display name that will help you identify these payment details among others (up to 20 characters).",
            "message_delete_payment": "❌ Are you sure you want to delete these payment details?",
            "alert_success_delete_payment": "✅ Payment details deleted successfully.",
            "select_payments_method_sell": "Choose up to 5 payment methods used to receive money..",
            "select_time_deals": "Choose a period of time given to send money.",
            "verification_and_confirmation": """
<b>Confirmation</b>

Selling {} for {}.

<b>Price:</b> {} {}

<b>Total volume:</b> {} {}
<b>Order limits:</b> {} {} ~ {} {}

<b>Payment methods:</b>
{}

<b>Payment time limit:</b> {}""",
            "alert_success_create_offer": "✅ Created offer successfully",
            "select_cryptocurrency_sell": "Choose a cryptocurrency you want to sell",
            "select_cryptocurrency_buy": "Choose a cryptocurrency you want to buy",
            "offers_manager": "🔋 Here you can manage your offers.",
            "offer_info": """
🧾 <b>Offer</b> <a href='http://t.me/CoinsiP2pBot?start=O{}'>#C{}</a>

{} {} for {}.

<b>Price:</b> {} {}

<b>Total volume:</b> {} {}
<b>Order limits:</b> {} {} ~ {} {}

<b>Payment methods:</b>
{}
<b>Payment time limit:</b> {}

{}
""",
            "active_ad": "👌 <b>Active.</b> Offer is available to all users.",
            "deactive_ad": "🙈 <b>Inactive.</b> Offer is hidden from other users.",
            "max_offer": "You can create a maximum of 15 ads",
            "success_edit_volume": "✅ The volume has been successfully changed.",
            "success_edit_limit": "✅ Limits have been successfully changed.",
            "success_edit_payment": "✅ Details have been successfully changed",
            "delete_offer": "❌ Are sure you want to delete this offer?",
            "success_delete_offer": "✅ The offer was successfully deleted",
            "select_payment_sell": "Choose a payment method to sell coins for {}.",
            "unsupported_language": "❌ This language is not supported.",
            "error_generic": "⚠️ An error occurred. Please try again later.",
            "admin_addcoin_usage": "Usage: /addcoin <SYMBOL> (e.g. /addcoin SOL)",
            "admin_coin_already_listed": "Coin {coin} is already listed.",
            "admin_coin_reenabled": "✅ Coin {coin} has been re-listed.",
            "admin_coin_enable_failed": "Failed to enable coin {coin}.",
            "admin_coin_added": "✅ Coin {coin} added to the listing. Rates will appear within ~10 seconds.",
            "admin_coin_not_on_binance": "❌ Coin {coin} was not found on Binance (no USDT/RUB pair) or an error occurred.",
            "admin_delcoin_usage": "Usage: /delcoin <SYMBOL>",
            "admin_coin_delisted": "⏸ Coin {coin} has been delisted.",
            "admin_coin_not_listed": "Coin {coin} is not in the listing.",
            "admin_coins_empty": "The listing is empty.",
            "admin_coins_title": "🧾 <b>Coin listing</b>",
        },
    },
    "button": {
        "ru": {
            "back": "← Назад",
            "cancel_state": "Отмена",
            "wallet": "👛 Кошелёк",
            "p2p": "💠 P2P",
            "setting": "⚙️ Настройки",
            "support": "👨‍💻 Поддержка",
            "p2p_buy": "📈 Купить",
            "p2p_sell": "📉 Продать",
            "p2p_order": "🗳 Мои сделки",
            "i_paid": "✅ Я оплатил",
            "i_received": "✅ Я получил оплату",
            "cancel_deal": "❌ Отменить сделку",
            "open_dispute": "⚠️ Открыть спор",
            "accept_offer": "🤝 Принять объявление",
            "p2p_offer": "💸 Создать объявление",
            "p2p_payment": "⚙️ Оплата и валюта",
            "p2p_profile": "👤 Мой профиль",
            "deposit": "Пополнить",
            "withdraw": "Вывести",
            "referral_program": "👤 Рефералы",
            "bot_language": "🇷🇺 Язык бота",
            "currency_bot": "🤑 Валюта бота · {}",
            "contac_us": "Написать в поддержку",
            "currency_ad_rate": "Фиксированный",
            "continue": "Дальше →",
            "message_max_amount_ad_user": "Макс • {} {}",
            "add_new_payment": "Добавить реквизиты",
            "currency_p2p_market": "Валюта P2P Маркета: {}",
            "method_payment": "Способы оплаты",
            "skip": "Пропустить →",
            "edit_title_payment": "Переименовать",
            "delete_payment": "Удалить",
            "yes": "Да",
            "no": "Нет",
            "time_min": "{} мин",
            "time_hour": "{} ч",
            "advertisement_market": "🔋 Объявления • {}/{}",
            "active_trades": "🚀 Возобновить торги",
            "sell": "Продажа",
            "buy": "Покупка",
            "turn_offer_off": "🔘 Опубликовать",
            "turn_offer_on": "🟢 Снять с публикации",
            "offer_edit_price_rate": "Цена",
            "offer_edit_volume": "Объём",
            "offer_edit_limits": "Лимиты",
            "offer_edit_payment_methods": "Способы оплаты",
            "offer_edit_payment_time": "Срок оплаты",
            "offer_delete": "Удалить объявление",
            "save_edit": "Сохранить изменения →",
        },
        "en": {
            "back": "← Back",
            "cancel_state": "Cancel",
            "wallet": "👛 Wallet",
            "p2p": "💠 P2P",
            "setting": "⚙️ Setting",
            "support": "👨‍💻 Support",
            "p2p_buy": "📈 Buy",
            "p2p_sell": "📉 Sell",
            "p2p_order": "🗳 Order History",
            "i_paid": "✅ I have paid",
            "i_received": "✅ I received payment",
            "cancel_deal": "❌ Cancel deal",
            "open_dispute": "⚠️ Open dispute",
            "accept_offer": "🤝 Accept offer",
            "p2p_offer": "💸 Create offer",
            "p2p_payment": "⚙️ Payment & Currency",
            "p2p_profile": "👤 My profile",
            "deposit": "Deposit",
            "withdraw": "Withdraw",
            "referral_program": "👤 Referral Program",
            "bot_language": "🇺🇸 Language",
            "currency_bot": "🤑 Local Currency · {}",
            "contac_us": "Contact Us",
            "currency_ad_rate": "Fixed",
            "continue": "Continue →",
            "message_max_amount_ad_user": "Max • {} {}",
            "add_new_payment": "Add Payment Detalis",
            "currency_p2p_market": "P2P Market Currency: {}",
            "method_payment": "Payment Methods",
            "skip": "Skip →",
            "edit_title_payment": "Edit Name",
            "delete_payment": "Delete",
            "yes": "Yes",
            "no": "No",
            "time_min": "{} min",
            "time_hour": "{} h",
            "advertisement_market": "🔋 My Offers • {}/{}",
            "active_trades": "🚀 Resume Trades",
            "sell": "Selling",
            "buy": "Buying",
            "turn_offer_off": "🔘 Turn Online",
            "turn_offer_on": "🟢 Turn Online",
            "offer_edit_price_rate": "Edit Price",
            "offer_edit_volume": "Edit Volume",
            "offer_edit_limits": "Edit Limits",
            "offer_edit_payment_methods": "Edit Payment Methods",
            "offer_edit_payment_time": "Edit Payment Time",
            "offer_delete": "Deletee Offer",
            "save_edit": "Save Changes →",
        },
    },
    "commands": {
        "ru": {
            "start": "▶️ Запустить бота",
        },
        "en": {
            "start": "▶️ Start the bot",
        },
    },
}
