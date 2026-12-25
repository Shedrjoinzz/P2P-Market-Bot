import asyncio
import logging
from decimal import Decimal, InvalidOperation

from datetime import datetime, timedelta

from sqlalchemy import select, insert, update, delete, func
from sqlalchemy.exc import IntegrityError

from .dbsession import create_session_pool
from .model import Models
from src.system import check_crypto


logger = logging.getLogger(__name__)


def _to_decimal(value) -> Decimal | None:
    """Convert user/DB numeric input to a finite Decimal, or None if invalid."""
    if isinstance(value, bool):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec.is_finite() else None


class DExecute:
    async def is_user(id_user: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Users).where(Models.Users.id_user == id_user))
                user = result.scalar_one_or_none()
                if user:
                    return True
                return False
            finally:
                await session.aclose()

                
    async def select_user_all_info(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Users).where(Models.Users.id_user == id_user))
                user = result.scalar_one_or_none()
                
                if user:
                    return user.id_user, user.name, user.lastname, user.username, user.positive_reviews, user.negative_reviews, user.date, user.currency, user.lang_code
            finally:
                await session.aclose()

    async def is_user_ban(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.BanSystem).where(Models.BanSystem.id_user == id_user))
                user = result.scalar_one_or_none()

                if user:
                    return user.id_user, user.discription, user.date
            finally:
                await session.aclose()

    async def add_new_user(args: tuple) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(insert(Models.Users).values(id_user=args[0],
                                                            name=args[1],
                                                            lastname=args[2],
                                                            username=args[3],
                                                            positive_reviews=args[4],
                                                            negative_reviews=args[5],
                                                            date=args[6],
                                                            lang_code=args[7],
                                                            currency=args[8]))
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()


    async def add_new_ref(args: tuple) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(insert(Models.RefSystem).values(id_user=args[0],
                                                            id_ref=args[1],
                                                            date=args[2]))
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()


    async def add_in_ban_user(id_user: int, discription: str, days: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(insert(Models.BanSystem).values(id_user=id_user, discription=discription, date=datetime.now().date()+timedelta(days=days)))
                await session.commit()
                return True
            except IntegrityError:
                return False
            finally:
                await session.aclose()
            
    
    async def delete_in_ban_user(id_user: int) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(delete(Models.BanSystem).where(Models.BanSystem.id_user == id_user))
                await session.commit()
            finally:
                await session.aclose()

    async def update_data_in_ban_user(id_user: int, discription: str, days: int) -> bool:
        """Extend a ban: new expiry = max(existing expiry, today) + days.

        The old guard ``user.date <= user.date + timedelta(days=days)`` was
        always true for days >= 0 and simply re-based on the old date.
        Returns False if there is no ban row for the user.
        """
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                select_date = await session.execute(select(Models.BanSystem).where(Models.BanSystem.id_user == id_user))
                user = select_date.scalar_one_or_none()
                if user is None:
                    return False
                today = datetime.now().date()
                current_expiry = user.date if user.date is not None else today
                new_expiry = max(current_expiry, today) + timedelta(days=days)
                await session.execute(update(Models.BanSystem).where(Models.BanSystem.id_user == user.id_user).values(discription=discription, date=new_expiry))
                await session.commit()
                return True
            finally:
                await session.aclose()

    async def update_crypto_balance(id_user: int, crypto: str, amount, method: bool = True) -> bool:
        """Atomically debit (method=True) or credit (method=False) a balance.

        The debit is a single conditional UPDATE guarded by ``balance >= amount``,
        so concurrent debits cannot overdraw the account or lose an update
        (the previous read-modify-write with floats could do both).
        Returns False on insufficient funds / invalid amount / missing row (debit);
        a credit creates the balance row if it does not exist yet.
        """
        amount_dec = _to_decimal(amount)
        if amount_dec is None or amount_dec <= 0:
            return False

        pool = await create_session_pool()
        async with pool.begin() as session:
            if method:
                result = await session.execute(
                    update(Models.CryptoBalance)
                    .where(
                        Models.CryptoBalance.id_user == id_user,
                        Models.CryptoBalance.crypto == crypto,
                        Models.CryptoBalance.balance >= amount_dec,
                    )
                    .values(balance=Models.CryptoBalance.balance - amount_dec)
                )
                return result.rowcount == 1

            result = await session.execute(
                update(Models.CryptoBalance)
                .where(
                    Models.CryptoBalance.id_user == id_user,
                    Models.CryptoBalance.crypto == crypto,
                )
                .values(balance=Models.CryptoBalance.balance + amount_dec)
            )
            if result.rowcount == 1:
                return True

            # No balance row yet: create it with the credited amount.
            try:
                await session.execute(
                    insert(Models.CryptoBalance).values(
                        id_user=id_user, crypto=crypto, balance=amount_dec
                    )
                )
            except IntegrityError:
                # A concurrent transaction created the row first; credit it instead.
                await session.rollback()
                result = await session.execute(
                    update(Models.CryptoBalance)
                    .where(
                        Models.CryptoBalance.id_user == id_user,
                        Models.CryptoBalance.crypto == crypto,
                    )
                    .values(balance=Models.CryptoBalance.balance + amount_dec)
                )
                return result.rowcount == 1
            return True

    async def update_currency(set_list: dict) -> None:
        if set_list:
            pool = await create_session_pool()
            async with pool.begin() as session:
                try:
                    for name, price in set_list.items():
                        selected_data = await session.execute(select(Models.CryptocurreencyRates).where(Models.CryptocurreencyRates.crypto == name))
                        _data = selected_data.scalar_one_or_none()
                        if _data:
                            await session.execute(update(Models.CryptocurreencyRates).where(Models.CryptocurreencyRates.crypto == name).values(crypto=name, price=price))
                        else:
                            await session.merge(Models.CryptocurreencyRates(crypto=name, price=price))
                    await session.commit()
                finally:
                    await session.aclose()


    async def select_listing_crypto() -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Listing).where(Models.Listing.status == True))
                _cryptoname = result.all()
                _list = []
                if _cryptoname:
                    for i in _cryptoname:
                        _list.append(i[0].name)
                    return _list
            finally:
                await session.aclose()


    async def add_listing_crypto(name) -> bool:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Listing.name).where(Models.Listing.name == name)) # берём имя криптовалюты для проверки
                is_cryptoname = result.scalars().first()
                if is_cryptoname: # если есть криптовалюта в бд то НЕ добавляем
                    return False
                currenc = await check_crypto.check_current(name) # Если её нет в бд то проверяем на валидность отправляя запрос {name}RUB по API Binance
                if currenc: # если вернул курс криптовалюты в RUB то подтверждаем что он валидный и добавляем в бд
                    await session.execute(insert(Models.Listing).values(name=name, date=datetime.now().date(), status=True))
                    await session.commit()
                    return True # если всё прошло успешно
                return False # если не прошло проверку на валидность и т.п
            finally:
                await session.aclose() # закрываем ассинхронную сессию


    async def select_all_crypto_rates() -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.CryptocurreencyRates.crypto, Models.CryptocurreencyRates.price))
                crypto_rates = result.fetchall()
                if crypto_rates:
                    return crypto_rates
                
            finally:
                await session.aclose()


    async def select_one_crypto_rates(cryptocurrency_rate):
        """Return the stored price, or None if the symbol is not in the table yet.

        scalar_one() used to raise NoResultFound for a not-yet-listed symbol,
        crashing the handler; callers must handle None.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.CryptocurreencyRates.price).where(Models.CryptocurreencyRates.crypto == cryptocurrency_rate))
                return result.scalar_one_or_none()

            finally:
                await session.aclose()

    async def select_all_balances(id_user: int) -> list:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.CryptoBalance).where(Models.CryptoBalance.id_user == id_user))
                balaces = result.all()
                _list = []
                if balaces:
                    for i in balaces:
                        _list.append((i[0].crypto, i[0].balance))
                    return _list
            finally:
                await session.aclose()


    async def select_one_balance_user(id_user: int, crypto: str):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.CryptoBalance).where(Models.CryptoBalance.id_user == id_user, Models.CryptoBalance.crypto == crypto))
                balance_user = result.scalar_one_or_none()
                if balance_user:
                    return balance_user.balance
                return None
            finally:
                await session.aclose()


    async def select_all_referrals(id_user: int) -> int:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(func.count(Models.RefSystem.id_user)).where(Models.RefSystem.id_ref == id_user))
                referrals = result.scalar_one_or_none()
                if referrals:
                    return referrals
                return 0
            finally:
                await session.aclose()

    async def update_language_bot(id_user: int, lang_code: str) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(update(Models.Users).where(Models.Users.id_user == id_user).values(lang_code=lang_code))
                await session.commit()
            finally:
                await session.aclose()

    
    async def update_currency_user_bot(id_user: int, currency: str) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(update(Models.Users).where(Models.Users.id_user == id_user).values(currency=currency))
                await session.commit()
            finally:
                await session.aclose()


    async def select_orders(type_add: str):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Orders).where(Models.Orders.type_order == type_add))
                orders = result.scalar_one_or_none()
                if orders:
                    return orders
            finally:
                await session.aclose()


    async def add_advertisement(
            crypto: str,
            currency: str,
            crypto_rates: float,
            count,
            payment_method: str,
            amount_time: int,
            date,
            advertisement: bool,
            status: bool,
            id_user: int,
            type_add: str,
            limit_deals: list,
            ) -> bool:
        """Create an advertisement, escrowing the seller's crypto for sell ads.

        For ``type_add == "sell"`` the amount is debited from the seller's
        balance in the *same transaction* as the insert, via a single
        conditional UPDATE (``balance >= count``). If the balance is
        insufficient or the balance row does not exist, nothing is inserted
        and False is returned — closing the race where several sell ads could
        be created against one balance (the debit used to be commented out
        in the handler). Buy ads are not debited: the buyer pays in fiat.

        Returns True only if the advertisement row was committed.
        """
        count_dec = _to_decimal(count)
        rate_dec = _to_decimal(crypto_rates)
        try:
            limit_min_dec = _to_decimal(limit_deals[0])
            limit_max_dec = _to_decimal(limit_deals[1])
        except (TypeError, IndexError, KeyError):
            return False
        if None in (count_dec, rate_dec, limit_min_dec, limit_max_dec):
            return False
        if count_dec <= 0 or rate_dec <= 0 or limit_min_dec <= 0 or limit_max_dec < limit_min_dec:
            return False

        if isinstance(payment_method, (list, tuple)):
            payment_method = ",".join(str(p) for p in payment_method)

        pool = await create_session_pool()
        async with pool.begin() as session:
            if type_add == "sell":
                debit = await session.execute(
                    update(Models.CryptoBalance)
                    .where(
                        Models.CryptoBalance.id_user == id_user,
                        Models.CryptoBalance.crypto == crypto,
                        Models.CryptoBalance.balance >= count_dec,
                    )
                    .values(balance=Models.CryptoBalance.balance - count_dec)
                )
                if debit.rowcount != 1:
                    return False

            await session.execute(insert(Models.Advertisement).values(
                crypto=crypto,
                currency=currency,
                crypto_rates=float(rate_dec),
                count=count_dec,
                payment_method=payment_method,
                amount_time=amount_time,
                date=date,
                advertisement=advertisement,
                status=status,
                id_user=id_user,
                type_add=type_add,
                limit_deals_min=float(limit_min_dec),
                limit_deals_max=float(limit_max_dec)))
            return True

    async def select_payments_method(id_user: int, _all: bool) -> (tuple | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Payments).where(Models.Payments.id_user == id_user))
                if _all:
                    user_payment = result.scalars().first()
                    if user_payment:
                        return user_payment.payment_currency, user_payment.payment_data, user_payment.payment_method, user_payment.payment_title, user_payment.payment_type, user_payment.id

                if _all == False:
                    user_payment = result.fetchall()
                    return user_payment
            finally:
                await session.aclose()


    async def select_payment_info(id_user: int, _id: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Payments).where(Models.Payments.id_user == id_user, Models.Payments.id == _id))
                payment_info = result.scalar_one_or_none()
                # `if result:` was always true (Result object); a deleted or
                # foreign payment id yields payment_info=None — return None.
                if payment_info is not None:
                    return payment_info.payment_title, payment_info.payment_type, payment_info.payment_currency, payment_info.payment_method, payment_info.payment_data

            finally:
                await session.aclose()


    async def select_user_p2p_market(id_user: int) -> tuple:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.P2PMarketUser).where(Models.P2PMarketUser.id_user == id_user))
                p2p_user_market = result.scalars().first()

                if p2p_user_market:
                    return p2p_user_market.agreement, p2p_user_market.currency_market

            finally:
                await session.aclose()
    

    async def add_user_p2p_market(id_user: int, agreement: bool, currency_p2p: str) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(insert(Models.P2PMarketUser).values(id_user=id_user, agreement=agreement, currency_market=currency_p2p))
                await session.commit()
            finally:
                await session.aclose()


    async def update_p2p_currency(id_user: int, currency_p2p: str):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(update(Models.P2PMarketUser).where(Models.P2PMarketUser.id_user == id_user).values(currency_market=currency_p2p))
                await session.commit()
            finally:
                await session.aclose()


    async def select_payments():
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.PaymentsAdmin))
                payments = result.fetchall()
                if payments:
                    return payments
            finally:
                await session.aclose()

    
    async def add_payments_user(id_user: int,
                                payment_method: str,
                                payment_type: str,
                                payment_data: str,
                                payment_title: (None | str),
                                payment_currency: str) -> None:
        
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(insert(Models.Payments).values(
                    id_user=id_user,
                    payment_method=payment_method,
                    payment_type=payment_type,
                    payment_data=payment_data,
                    payment_title=payment_title,
                    payment_currency=payment_currency))
                await session.commit()
            finally:
                await session.aclose()


    async def select_count_payments_user(id_user: int) -> (int | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(func.count()).where(Models.Payments.id_user == id_user))
                payments = result.scalar_one()
                if payments:
                    return payments
            finally:
                await session.aclose()

    
    async def update_payment_title(id_user: int, _id: int, payment_title: str) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(update(Models.Payments).where(Models.Payments.id_user == id_user, Models.Payments.id == _id).values(payment_title=payment_title))
                await session.commit()
            finally:
                await session.aclose()


    async def delete_payment(id_user: int, _id: int) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(delete(Models.Payments).where(Models.Payments.id_user == id_user, Models.Payments.id == _id))
                await session.commit()
            finally:
                await session.aclose()


    async def select_advertisement_crypto(id_user: int, crypto: str) -> (tuple | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Advertisement).where(Models.Advertisement.id_user == id_user,
                                                                                  Models.Advertisement.crypto == crypto))
                amount = result.scalars().first()
                if amount:
                    return amount.count, amount.crypto
                
            finally:
                await session.aclose()

    async def select_advertisement(id_user: int) -> (tuple | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Advertisement).order_by(Models.Advertisement.id).where(Models.Advertisement.id_user == id_user))
                advertisement = result.fetchall()
                if advertisement:
                    return advertisement
            finally:
                await session.aclose()

    async def select_advertisement_user_method(crypto: str, currency: str, payment_method: str, type_add: str) -> (tuple | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Advertisement).order_by(Models.Advertisement.id).where(
                    Models.Advertisement.crypto == crypto,
                    Models.Advertisement.currency == currency,
                    Models.Advertisement.payment_method == payment_method,
                    Models.Advertisement.type_add == type_add
                    ))
                advertisement = result.fetchall()
                if advertisement:
                    return advertisement
            finally:
                await session.aclose()

    async def select_order_by_max_sell() -> (tuple | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Advertisement).order_by(Models.Advertisement.crypto_rates))
                sell_rates_max = result.fetchall()
                if sell_rates_max:
                    return sell_rates_max
            finally:
                await session.aclose()
    
    async def select_count_create_type_crypto_advertisement(cryptocurreny: str) -> (int | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.Advertisement).where(Models.Advertisement.crypto == cryptocurreny))
                count_create_type_crypto = result.fetchall()
                if count_create_type_crypto:
                    return len(count_create_type_crypto)
            finally:
                await session.aclose()
    

    async def select_offer(id_offer: int, id_user: int | None = None) -> tuple | None:
        """Return the offer tuple, or None if it does not exist.

        When ``id_user`` is given the offer must also belong to that user
        (owner-scoped read; prevents enumerating other users' offers by id).
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                stmt = select(Models.Advertisement).where(Models.Advertisement.id == id_offer)
                if id_user is not None:
                    stmt = stmt.where(Models.Advertisement.id_user == id_user)
                result = await session.execute(stmt)
                advertisement = result.scalar_one_or_none()
                if advertisement is not None:
                    return (advertisement.id, advertisement.crypto, advertisement.currency, advertisement.crypto_rates,
                            advertisement.count, advertisement.payment_method, advertisement.amount_time, advertisement.date,
                            advertisement.advertisement, advertisement.status, advertisement.id_user, advertisement.type_add,
                            advertisement.limit_deals_min, advertisement.limit_deals_max)
            finally:
                await session.aclose()

    async def update_status_offer(id_user: int, id_offer: int, status_offer: bool) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                logger.debug("update_status_offer user=%s offer=%s status=%s", id_user, id_offer, status_offer)
                await session.execute(update(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer).values(advertisement=status_offer))
                await session.commit()
            finally:
                await session.aclose()

    async def update_crypto_rates_offer(id_user: int, id_offer: int, new_crypto_rate) -> bool:
        """Update the offer rate; False on invalid rate or foreign/missing offer."""
        rate_dec = _to_decimal(new_crypto_rate)
        if rate_dec is None or rate_dec <= 0:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(update(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer).values(crypto_rates=float(rate_dec)))
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def update_crypto_volume(id_user: int, id_offer: int, new_crypto_volume) -> bool:
        """Change an offer's volume, settling the escrow difference atomically.

        For sell offers: increasing the volume debits the difference from the
        balance (conditional UPDATE, fails cleanly if insufficient), decreasing
        refunds the difference. Returns False if the offer does not exist /
        does not belong to the user / the extra escrow cannot be covered.
        """
        new_dec = _to_decimal(new_crypto_volume)
        if new_dec is None or new_dec <= 0:
            return False

        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement)
                .where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer,
                )
                .with_for_update()
            )
            offer = result.scalar_one_or_none()
            if offer is None:
                return False

            if offer.type_add == "sell":
                old_dec = _to_decimal(offer.count)
                if old_dec is None:
                    return False
                delta = new_dec - old_dec
                if delta > 0:
                    debit = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == offer.crypto,
                            Models.CryptoBalance.balance >= delta,
                        )
                        .values(balance=Models.CryptoBalance.balance - delta)
                    )
                    if debit.rowcount != 1:
                        return False
                elif delta < 0:
                    refund = -delta
                    credited = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == offer.crypto,
                        )
                        .values(balance=Models.CryptoBalance.balance + refund)
                    )
                    if credited.rowcount == 0:
                        await session.execute(
                            insert(Models.CryptoBalance).values(
                                id_user=id_user, crypto=offer.crypto, balance=refund
                            )
                        )

            result = await session.execute(update(Models.Advertisement).where(
                Models.Advertisement.id_user == id_user,
                Models.Advertisement.id == id_offer).values(count=new_dec))
            return result.rowcount == 1

    async def update_crypto_limit(id_user: int, id_offer: int, new_min_limit, new_max_limit) -> bool:
        """Update deal limits; False on invalid range or foreign/missing offer."""
        min_dec = _to_decimal(new_min_limit)
        max_dec = _to_decimal(new_max_limit)
        if min_dec is None or max_dec is None or min_dec <= 0 or max_dec < min_dec:
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(update(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer).values(limit_deals_min=float(min_dec), limit_deals_max=float(max_dec)))
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def update_crypto_payment(id_user: int, id_offer: int, new_payment: str) -> bool:
        """Update payment methods; False on empty value or foreign/missing offer."""
        if not isinstance(new_payment, str) or not new_payment.strip():
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(update(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer).values(payment_method=new_payment))
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def update_crypto_time(id_user: int, id_offer: int, new_time) -> bool:
        """Update deal time (whole minutes > 0); False if invalid or foreign/missing."""
        time_dec = _to_decimal(new_time)
        if time_dec is None or time_dec <= 0 or time_dec != int(time_dec):
            return False
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(update(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer).values(amount_time=int(time_dec)))
                await session.commit()
                return result.rowcount == 1
            finally:
                await session.aclose()

    async def delete_offer(id_user: int, id_offer: int) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                await session.execute(delete(Models.Advertisement).where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer))
                await session.commit()
            finally:
                await session.aclose()


    async def delete_offer_with_refund(id_user: int, id_offer: int) -> bool:
        """Delete an offer and refund its escrow in one transaction.

        Only sell offers hold escrow (debited at creation), so only they are
        refunded — the old handler credited the full volume for *every*
        deleted offer, including buy ads that were never debited.
        Returns False (no refund, no delete) if the offer is missing or
        belongs to another user; a repeated delete is therefore a no-op
        instead of minting money twice.
        """
        pool = await create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement)
                .where(
                    Models.Advertisement.id_user == id_user,
                    Models.Advertisement.id == id_offer,
                )
                .with_for_update()
            )
            offer = result.scalar_one_or_none()
            if offer is None:
                return False

            if offer.type_add == "sell":
                amount = _to_decimal(offer.count) or Decimal("0")
                if amount > 0:
                    credited = await session.execute(
                        update(Models.CryptoBalance)
                        .where(
                            Models.CryptoBalance.id_user == id_user,
                            Models.CryptoBalance.crypto == offer.crypto,
                        )
                        .values(balance=Models.CryptoBalance.balance + amount)
                    )
                    if credited.rowcount == 0:
                        await session.execute(
                            insert(Models.CryptoBalance).values(
                                id_user=id_user, crypto=offer.crypto, balance=amount
                            )
                        )

            deleted = await session.execute(delete(Models.Advertisement).where(
                Models.Advertisement.id_user == id_user,
                Models.Advertisement.id == id_offer))
            return deleted.rowcount == 1

    async def select_limitations_crypto(name: str) -> (tuple | None):
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(select(Models.LimitationsCrypto).where(Models.LimitationsCrypto.name == name))
                limits = result.scalars().first()
                if limits:
                    return limits.limit_buy, limits.limit_sell
            finally:
                await session.aclose()
