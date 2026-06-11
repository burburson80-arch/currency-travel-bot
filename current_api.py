import requests

from config import ACCESS_KEY

CONVERT_URL = "https://api.exchangerate.host/convert"
LIVE_URL = "https://api.exchangerate.host/live"
LATEST_URL = "https://api.exchangerate.host/latest"


class ExchangeRateError(Exception):
    """Ошибка при обращении к api.exchangerate.host."""

    def __init__(self, message: str, api_error: str | None = None):
        super().__init__(message)
        self.api_error = api_error


def _check_response(data: dict) -> dict:
    if not data.get("success", False):
        error = data.get("error", {})
        if isinstance(error, dict):
            api_error = error.get("info") or error.get("code") or str(error)
        else:
            api_error = str(error) if error else "Неизвестная ошибка API"
        raise ExchangeRateError(f"API вернул ошибку: {api_error}", api_error=api_error)
    return data


def get_current_rate(
    default: str = "USD",
    currencies: list[str] | None = None,
) -> dict:
    """Получить актуальные курсы через /live."""
    if currencies is None:
        currencies = ["EUR", "GBP", "JPY"]

    params = {
        "access_key": ACCESS_KEY,
        "source": default.upper(),
        "currencies": ",".join(c.upper() for c in currencies),
    }

    try:
        response = requests.get(LIVE_URL, params=params, timeout=15)
        response.raise_for_status()
        return _check_response(response.json())
    except ExchangeRateError:
        raise
    except requests.RequestException as exc:
        raise ExchangeRateError(
            "Не удалось связаться с сервисом курсов валют. Попробуйте позже."
        ) from exc


def get_latest_rate(base: str, symbols: list[str]) -> dict:
    """Получить курсы через /latest."""
    params = {
        "access_key": ACCESS_KEY,
        "base": base.upper(),
        "symbols": ",".join(s.upper() for s in symbols),
    }

    try:
        response = requests.get(LATEST_URL, params=params, timeout=15)
        response.raise_for_status()
        return _check_response(response.json())
    except ExchangeRateError:
        raise
    except requests.RequestException as exc:
        raise ExchangeRateError(
            "Не удалось связаться с сервисом курсов валют. Попробуйте позже."
        ) from exc


def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict:
    """Конвертировать сумму через /convert."""
    params = {
        "access_key": ACCESS_KEY,
        "from": from_currency.upper(),
        "to": to_currency.upper(),
        "amount": amount,
    }

    try:
        response = requests.get(CONVERT_URL, params=params, timeout=15)
        response.raise_for_status()
        return _check_response(response.json())
    except ExchangeRateError:
        raise
    except requests.RequestException as exc:
        raise ExchangeRateError(
            "Не удалось выполнить конвертацию. Проверьте подключение и попробуйте снова."
        ) from exc


def get_exchange_rate(from_currency: str, to_currency: str) -> float:
    """Курс: сколько единиц to_currency за 1 from_currency."""
    from_currency = from_currency.upper()
    to_currency = to_currency.upper()

    if from_currency == to_currency:
        return 1.0

    data = convert_currency(1.0, from_currency, to_currency)
    result = data.get("result")
    if result is None:
        raise ExchangeRateError("API не вернул результат конвертации.")
    return float(result)


def convert_amount(amount: float, from_currency: str, to_currency: str) -> float:
    """Конвертировать сумму и вернуть числовой результат."""
    data = convert_currency(amount, from_currency, to_currency)
    result = data.get("result")
    if result is None:
        raise ExchangeRateError("API не вернул результат конвертации.")
    return float(result)


if __name__ == "__main__":
    data = get_current_rate(default="RUB", currencies=["USD", "EUR", "GBP", "JPY", "CNY"])
    print(data.get("quotes", data))
