"""Market membership shared by the issuer archive and the chat chart reader."""

UNIONS = {"CROSS": ("HK", "US"), "GLOBAL": ("CN", "HK", "US")}


def market_for(info):
    # A renminbi benchmark can include listings in different time zones.
    if info.get("code") in ("H30533", "930604", "H11136"):
        return "CROSS"
    if info.get("code") == "930796":
        return "GLOBAL"
    if (info.get("currency") in ("HKD", "CNY") and
            (info.get("full") or "").startswith(("中证港股通", "中证香港", "中证国新港股通"))):
        return "HK"
    return "CN"
