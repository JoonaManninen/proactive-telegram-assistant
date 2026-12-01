import httpx
from core.database import get_location


async def get_48h_forecast() -> dict:
    """Fetches the 48-hour forecast using your Telegram-shared location (or Helsinki default)."""
    lat, lon = get_location()

    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "hourly": "temperature_2m,precipitation",
        "forecast_days": 3,
        "timezone": "auto",
    }

    # Async HTTP request so it doesn't freeze the bot while waiting for the weather server
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()

    # Slice the first 48 hourly entries (next 2 days)
    times = data["hourly"]["time"][:48]
    temps = data["hourly"]["temperature_2m"][:48]
    precip = data["hourly"]["precipitation"][:48]

    return {
        "current_temp_c": temps[0],
        "min_temp_next_48h_c": min(temps),
        "max_temp_next_48h_c": max(temps),
        "hourly": [
            {"time": t, "temp_c": temp, "precip_mm": pr}
            for t, temp, pr in zip(times, temps, precip)
        ],
    }