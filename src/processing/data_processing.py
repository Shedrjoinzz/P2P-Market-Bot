import asyncio

from src.database.dbase import DExecute
from src.system import wallet_hd


async def processing_select_all_info_user(id_user: int) -> tuple:
    is_user_true = await DExecute.select_user_all_info(id_user)
    return is_user_true


async def processing_insert_new_user(*args: tuple) -> None:
    await DExecute.add_new_user(args=args)


async def processing_insert_new_ref(*args: tuple) -> None:
    await DExecute.add_new_ref(args=args)


async def processing_select_info_ban_user(id_user: int) -> tuple:
    info_ban = await DExecute.is_user_ban(id_user)
    return info_ban


async def processing_update_currency(currency: dict) -> None:
    await DExecute.update_currency(currency)


async def processing_select_all_currency() -> tuple:
    crypto_currency_rates = await DExecute.select_all_crypto_rates()
    return crypto_currency_rates


async def processing_select_one_crypto_rates(cryptocurrency_rate):
    crypto_rate = await DExecute.select_one_crypto_rates(cryptocurrency_rate)
    return crypto_rate


async def processing_select_listing_crypto() -> tuple:
    crypto_name = await DExecute.select_listing_crypto()
    return crypto_name


async def processing_select_crypto_balances(id_user: int) -> list:
    wallet_active = await DExecute.select_all_balances(id_user)
    return wallet_active


async def processing_select_one_balance_user(id_user: int, crypto: str):
    balance_user = await DExecute.select_one_balance_user(id_user, crypto)
    return balance_user


async def processing_select_all_referrals(id_user: int) -> int:
    referrals = await DExecute.select_all_referrals(id_user)
    return referrals


async def processing_update_language_bot(id_user: int, lang_code: str) -> None:
    await DExecute.update_language_bot(id_user, lang_code)


async def processing_update_currency_bot(id_user: int, currency: str) -> None:
    await DExecute.update_currency_user_bot(id_user, currency)


async def processing_select_payments_method(id_user: int, _all=True) -> tuple:
    user_payment = await DExecute.select_payments_method(id_user, _all)
    return user_payment


async def processing_select_payments() -> tuple:
    payments = await DExecute.select_payments()
    return payments


async def processing_select_count_payments_user(id_user) -> int | None:
    count_payments_user = await DExecute.select_count_payments_user(id_user)
    return count_payments_user


async def processing_add_payments_user(
    id_user: int,
    payment_method: str,
    payment_type: str,
    payment_data: str,
    payment_title: None | str,
    payment_currency: str,
) -> None:
    await DExecute.add_payments_user(
        id_user,
        payment_method,
        payment_type,
        payment_data,
        payment_title,
        payment_currency,
    )


async def processing_select_user_p2p_market(id_user: int) -> tuple:
    user_market = await DExecute.select_user_p2p_market(id_user)
    return user_market


async def processing_add_user_p2p_market(
    id_user: int, agreement: bool, currency_p2p: str
) -> None:
    await DExecute.add_user_p2p_market(id_user, agreement, currency_p2p)


async def processing_update_p2p_currency(id_user: int, currency_market: str) -> None:
    await DExecute.update_p2p_currency(id_user, currency_market)


async def processing_select_payment_info(id_user: int, _id: int) -> tuple | None:
    payment_info = await DExecute.select_payment_info(id_user, _id)
    return payment_info


async def processing_select_payments_by_ids(id_user: int, payment_ids) -> dict:
    return await DExecute.select_payments_by_ids(id_user, payment_ids)


async def processing_update_payment_title(
    id_user: int, _id: int, payment_title: str
) -> None:
    await DExecute.update_payment_title(id_user, _id, payment_title)


async def processing_delete_payment(id_user: int, _id: int) -> bool:
    return await DExecute.delete_payment(id_user, _id)


async def processing_unban_user(id_user: int) -> None:
    await DExecute.delete_in_ban_user(id_user)


async def processing_add_advertisement(
    crypto: str,
    currency: str,
    crypto_rates: float,
    count,
    payment_method: list,
    amount_time: int,
    date: str,
    advertisement: bool,
    status: bool,
    id_user: int,
    type_add: str,
    limit_deals: list,
    idempotency_key: str | None = None,
) -> bool:
    return await DExecute.add_advertisement(
        crypto,
        currency,
        crypto_rates,
        count,
        payment_method,
        amount_time,
        date,
        advertisement,
        status,
        id_user,
        type_add,
        limit_deals,
        idempotency_key,
    )


async def processing_minus_crypto_balance(
    id_user: int, crypto: str, amount, method=True
) -> bool:
    return await DExecute.update_crypto_balance(id_user, crypto, amount, method)


async def processing_select_advertisement_crypto(
    id_user: int, crypto: str
) -> tuple | None:
    amount = await DExecute.select_advertisement_crypto(id_user, crypto)
    return amount


async def processing_select_advertisement(id_user: int) -> tuple | None:
    advertisement = await DExecute.select_advertisement(id_user)
    return advertisement


async def processing_select_advertisement_user_method(
    crypto: str, currency: str, payment_method: str, type_add: str
) -> tuple | None:
    advertisement_method = await DExecute.select_advertisement_user_method(
        crypto, currency, payment_method, type_add
    )
    return advertisement_method


async def processing_select_order_by_max_sell() -> tuple | None:
    sell_max_rates = await DExecute.select_order_by_max_sell()
    return sell_max_rates


async def processing_select_offer(id_offer: int, id_user: int = None) -> tuple | None:
    offer = await DExecute.select_offer(id_offer, id_user)
    return offer


async def processing_update_status_offer(
    id_user: int, id_offer: int, status_offer: bool
) -> None:
    await DExecute.update_status_offer(id_user, id_offer, status_offer)


async def processing_update_crypto_rates_offer(
    id_user: int, id_offer: int, new_crypto_rate
) -> bool:
    return await DExecute.update_crypto_rates_offer(id_user, id_offer, new_crypto_rate)


async def processing_update_crypto_volume_offer(
    id_user: int, id_offer: int, new_crypto_volume
) -> bool:
    return await DExecute.update_crypto_volume(id_user, id_offer, new_crypto_volume)


async def processing_update_limit_offer(
    id_user: int, id_offer: int, new_min_limit, new_max_limit
) -> bool:
    return await DExecute.update_crypto_limit(
        id_user, id_offer, new_min_limit, new_max_limit
    )


async def processing_update_payment_offer(
    id_user: int, id_offer: int, new_payment
) -> bool:
    return await DExecute.update_crypto_payment(id_user, id_offer, new_payment)


async def processing_update_time_offer(id_user: int, id_offer: int, new_time) -> bool:
    return await DExecute.update_crypto_time(id_user, id_offer, new_time)


async def processing_delete_offer(id_user: int, id_offer: int) -> None:
    await DExecute.delete_offer(id_user, id_offer)


async def processing_delete_offer_with_refund(id_user: int, id_offer: int) -> bool:
    return await DExecute.delete_offer_with_refund(id_user, id_offer)


async def processing_create_order(
    offer_id: int, actor_id: int, amount, payment_id, idempotency_key=None
):
    return await DExecute.create_order(
        offer_id, actor_id, amount, payment_id, idempotency_key=idempotency_key
    )


async def processing_transition_order(
    order_id: int, actor_id: int, action: str
) -> bool:
    return await DExecute.transition_order(order_id, actor_id, action)


async def processing_select_order(order_id: int, id_user: int = None):
    return await DExecute.select_order(order_id, id_user=id_user)


async def processing_select_user_orders(id_user: int) -> list:
    return await DExecute.select_user_orders(id_user)


async def processing_expire_orders(limit: int = 100) -> list:
    return await DExecute.expire_orders(limit=limit)


async def processing_select_disputed_orders() -> list:
    return await DExecute.select_disputed_orders()


async def processing_resolve_dispute(order_id: int, outcome: str):
    return await DExecute.resolve_dispute(order_id, outcome)


async def processing_add_listing_crypto(name: str) -> bool:
    return await DExecute.add_listing_crypto(name)


async def processing_update_listing_status(name: str, status: bool) -> bool:
    return await DExecute.update_listing_status(name, status)


async def processing_select_all_listing_crypto() -> list:
    return await DExecute.select_all_listing_crypto()


async def processing_select_limitations_crypto(name: str) -> tuple | None:
    limits = await DExecute.select_limitations_crypto(name)
    return limits


async def processing_select_count_create_type_crypto_advertisement(
    cryptocurrency: str,
) -> int | None:
    countCreateTypeCryptoAdvertisement = (
        await DExecute.select_count_create_type_crypto_advertisement(cryptocurrency)
    )
    return countCreateTypeCryptoAdvertisement


async def processing_select_crypto_ad_counts() -> dict:
    return await DExecute.select_crypto_ad_counts()


def processing_onchain_deposits_enabled() -> bool:
    return wallet_hd.get_wallet() is not None


def processing_deposit_networks(coin: str) -> tuple:
    """Networks (chains) a coin can be deposited on; () = manual only."""
    if wallet_hd.get_wallet() is None:
        return ()
    return wallet_hd.deposit_networks(coin)


async def processing_get_deposit_address(
    id_user: int, coin: str, network: str | None = None
) -> str | None:
    """Per-user HD deposit address for a (coin, network) route, or None.

    None when deposits are disabled, the route is unsupported, or
    (with multiple routes and no network given) the caller must first
    ask the user which network -- handlers use
    ``processing_deposit_networks`` for that. Indices are allocated
    per chain, so ETH and USDT-on-ETH share the user's Ethereum
    address. Allocation + insert retry on the address unique
    constraint keeps concurrent first-deposits for two users from
    ever sharing an address.
    """
    wallet = wallet_hd.get_wallet()
    if wallet is None:
        return None
    routes = wallet_hd.deposit_networks(coin)
    if network is None:
        if len(routes) != 1:
            return None
        network = routes[0]
    if network not in routes:
        return None
    existing = await DExecute.select_deposit_address(id_user, coin, network)
    if existing is not None:
        return existing
    on_chain = await DExecute.select_deposit_address_on_chain(id_user, network)
    if on_chain is not None:
        # Same chain, other coin: the address is shared (ETH coin and
        # USDT-on-ETH receive on one address), so no second row --
        # the monitor routes by asset type, not by row coin.
        return on_chain[0]
    for _attempt in range(3):
        index = await DExecute.allocate_deposit_index(network)
        address = wallet.address(coin, network, index)
        if await DExecute.insert_deposit_address(
            id_user, coin, network, address, index
        ):
            return address
    # Lost every race (or created concurrently): return whatever exists.
    return await DExecute.select_deposit_address(id_user, coin, network)


async def processing_select_all_deposit_addresses() -> list:
    return await DExecute.select_all_deposit_addresses()


async def processing_record_deposit_tx(
    txid: str, network: str, coin: str, address: str, id_user: int, amount
) -> int | None:
    return await DExecute.record_deposit_tx(
        txid, network, coin, address, id_user, amount
    )


async def processing_credit_deposit_tx(deposit_tx_id: int):
    return await DExecute.credit_deposit_tx(deposit_tx_id)


async def processing_create_withdrawal(
    id_user: int, coin: str, network: str, address: str, amount, fee
) -> int | None:
    return await DExecute.create_withdrawal(
        id_user, coin, network, address, amount, fee
    )


async def processing_select_pending_withdrawals() -> list:
    return await DExecute.select_pending_withdrawals()


async def processing_mark_withdrawal_broadcast(withdrawal_id: int, txid: str) -> bool:
    return await DExecute.mark_withdrawal_broadcast(withdrawal_id, txid)


async def processing_complete_withdrawal(withdrawal_id: int) -> bool:
    return await DExecute.complete_withdrawal(withdrawal_id)


async def processing_fail_withdrawal(withdrawal_id: int):
    return await DExecute.fail_withdrawal(withdrawal_id)


async def processing_select_deposit_addresses_for_sweep() -> list:
    return await DExecute.select_deposit_addresses_for_sweep()


async def processing_create_sweep(
    coin: str,
    network: str,
    from_address: str,
    from_index: int,
    id_user: int,
    to_address: str,
    amount,
) -> int | None:
    return await DExecute.create_sweep(
        coin, network, from_address, from_index, id_user, to_address, amount
    )


async def processing_select_pending_sweeps() -> list:
    return await DExecute.select_pending_sweeps()


async def processing_mark_sweep_broadcast(sweep_id: int, txid: str) -> bool:
    return await DExecute.mark_sweep_broadcast(sweep_id, txid)


async def processing_complete_sweep(sweep_id: int) -> bool:
    return await DExecute.complete_sweep(sweep_id)


async def processing_fail_sweep(sweep_id: int) -> bool:
    return await DExecute.fail_sweep(sweep_id)
