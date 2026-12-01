import os
import httpx


async def get_48h_forecast() -> dict:
    """
    Calls the free Open-Meteo API (no API key needed) and returns
    the current temperature plus the min/max temperatures over the next 48 hours.
    """
    # Read coordinates from .env (defaults to Helsinki, Finland)
    lat = float(os.getenv("LATITUDE", "60.1699"))
    lon = float(os.getenv("LONGITUDE", "24.9384"))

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