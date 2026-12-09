def convert_to_home_currency(r_asset: float, r_fx: float) -> float:
    """Convert a foreign-asset return into the investor's home currency.

    r_fx = return of the foreign currency measured in home-currency units
    """

    return (1 + r_asset) * (1 + r_fx) - 1


def cross_rate(per_usd: dict[str, float], base: str, quote: str) -> float:
    """Calculating the exchange rate between any two currencies using USD as an intermediary

    Units of `quote` per 1 `base`, from rates stored as 'units of CCY per 1 USD'.

    Example: per_usd = {"NGN": 1500, "GBP": 0.75}
             cross_rate(per_usd, "GBP", "NGN") -> 2000 NGN per 1 GBP
    """
    rates = {**per_usd, "USD": 1.0}
    return rates[quote] / rates[base]
