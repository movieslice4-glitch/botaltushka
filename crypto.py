import aiohttp

from config import CRYPTOBOT_TOKEN

API = "https://pay.crypt.bot/api"


async def _call(method: str, http: str = "POST", **params):
    headers = {"Crypto-Pay-API-Token": CRYPTOBOT_TOKEN}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
        if http == "GET":
            r = await s.get(f"{API}/{method}", headers=headers, params=params)
        else:
            r = await s.post(f"{API}/{method}", headers=headers, json=params)
        data = await r.json()
    if not data.get("ok"):
        raise RuntimeError(str(data))
    return data["result"]


async def create_invoice(amount_usd: float, description: str, payload: str):
    return await _call(
        "createInvoice",
        currency_type="fiat",
        fiat="USD",
        amount=str(amount_usd),
        accepted_assets="USDT,TON,BTC,ETH,LTC,TRX,USDC",
        description=description[:1000],
        payload=payload,
        expires_in=3600,
    )


async def get_invoice(invoice_id: str):
    res = await _call("getInvoices", "GET", invoice_ids=str(invoice_id))
    items = res.get("items", []) if isinstance(res, dict) else res
    return items[0] if items else None
