import logging

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

logger = logging.getLogger(__name__)

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

WMO = {
    0: ("Clear sky", "☀️"), 1: ("Mainly clear", "🌤️"), 2: ("Partly cloudy", "⛅"), 3: ("Overcast", "☁️"),
    45: ("Fog", "🌫️"), 48: ("Depositing rime fog", "🌫️"),
    51: ("Light drizzle", "🌦️"), 53: ("Moderate drizzle", "🌦️"), 55: ("Dense drizzle", "🌦️"),
    56: ("Freezing drizzle", "🌧️"), 57: ("Freezing drizzle", "🌧️"),
    61: ("Slight rain", "🌧️"), 63: ("Moderate rain", "🌧️"), 65: ("Heavy rain", "🌧️"),
    66: ("Freezing rain", "🌧️"), 67: ("Freezing rain", "🌧️"),
    71: ("Slight snow", "🌨️"), 73: ("Moderate snow", "🌨️"), 75: ("Heavy snow", "🌨️"), 77: ("Snow grains", "🌨️"),
    80: ("Slight rain showers", "🌦️"), 81: ("Moderate rain showers", "🌧️"), 82: ("Violent rain showers", "⛈️"),
    85: ("Slight snow showers", "🌨️"), 86: ("Heavy snow showers", "🌨️"),
    95: ("Thunderstorm", "⛈️"), 96: ("Thunderstorm with slight hail", "⛈️"), 99: ("Thunderstorm with heavy hail", "⛈️"),
}


class WeatherCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _geocode(self, query):
        params = {"name": query, "count": 1, "language": "en", "format": "json"}
        async with aiohttp.ClientSession() as session:
            async with session.get(GEO_URL, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
        results = data.get("results")
        if not results:
            return None
        r = results[0]
        return {
            "lat": r["latitude"],
            "lon": r["longitude"],
            "name": r.get("name", query),
            "country": r.get("country", ""),
            "region": r.get("admin1", ""),
        }

    async def _forecast(self, lat, lon):
        params = {
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m,precipitation",
            "daily": "temperature_2m_max,temperature_2m_min,sunrise,sunset",
            "timezone": "auto",
            "forecast_days": 1,
        }
        async with aiohttp.ClientSession() as session:
            async with session.get(FORECAST_URL, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                return await resp.json()

    @commands.hybrid_command(name="weather", description="🌤️ Current weather for a city")
    @app_commands.describe(city="City name (e.g. Madrid, New York)")
    async def weather(self, ctx: commands.Context, city: str):
        await ctx.defer()
        loc = await self._geocode(city)
        if not loc:
            await ctx.send(embed=discord.Embed(
                title="❌ Weather", description=f"No location found for `{city}`.", color=discord.Color.red()
            ))
            return

        data = await self._forecast(loc["lat"], loc["lon"])
        if not data or "current" not in data:
            await ctx.send(embed=discord.Embed(
                title="❌ Weather", description="Weather API error. Try again later.", color=discord.Color.red()
            ))
            return

        current = data["current"]
        daily = data.get("daily", {})
        code = current.get("weather_code", 0)
        desc, emoji = WMO.get(code, ("Unknown", "🌡️"))

        title = f"{emoji} {loc['name']}"
        if loc.get("region") and loc["region"] != loc["name"]:
            title += f", {loc['region']}"
        if loc.get("country"):
            title += f" — {loc['country']}"

        embed = discord.Embed(
            title=title,
            description=f"**{desc}**\n🌡️ **{current['temperature_2m']}°C** (feels like {current['apparent_temperature']}°C)",
            color=discord.Color.from_rgb(0, 156, 255),
        )
        embed.add_field(name="💧 Humidity", value=f"{current['relative_humidity_2m']}%", inline=True)
        embed.add_field(name="💨 Wind", value=f"{current['wind_speed_10m']} km/h", inline=True)
        embed.add_field(name="🌧️ Precipitation", value=f"{current['precipitation']} mm", inline=True)
        if daily.get("temperature_2m_max") and daily.get("temperature_2m_min"):
            embed.add_field(name="📈 High", value=f"{daily['temperature_2m_max'][0]}°C", inline=True)
            embed.add_field(name="📉 Low", value=f"{daily['temperature_2m_min'][0]}°C", inline=True)
        if daily.get("sunrise") and daily.get("sunset"):
            embed.add_field(name="🌅 Sunrise / 🌇 Sunset", value=f"{daily['sunrise'][0][-5:]} / {daily['sunset'][0][-5:]}", inline=False)
        embed.set_footer(text="🌍 Data: Open-Meteo (open-meteo.com)")
        await ctx.send(embed=embed)


async def setup(bot):
    await bot.add_cog(WeatherCog(bot))
