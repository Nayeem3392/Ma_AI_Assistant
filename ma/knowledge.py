"""Knowledge layer: Gemini (optional) -> DuckDuckGo -> Wikipedia -> honest offline."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

from .config import Settings

UA = {"User-Agent": "MaAI/2.0 (personal assistant)"}


def _get_json(url: str, timeout: float = 6.0) -> dict | None:
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def gemini_answer(settings: Settings, prompt: str,
                  history: list[tuple[str, str]], facts: list[tuple[str, str]],
                  detailed: bool = False) -> str | None:
    if not settings.gemini_api_key:
        return None
    try:
        from google import genai  # lazy: optional dependency
    except ImportError:
        return None
    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        fact_text = "; ".join(f"{k}: {v}" for k, v in facts[:20]) or "none"
        convo = "\n".join(f"{r}: {t}" for r, t in history[-8:])
        length_rule = (
            "Give a detailed answer: several paragraphs, clear structure, "
            "examples where useful. The user explicitly asked for detail."
            if detailed else
            "Keep the answer SHORT: at most two short paragraphs, about "
            "30-60 words total, 2-3 sentences, because it will be read aloud. No lists, "
            "no headings. The user can say 'more details' for a long answer.")
        system = (
            f"You are {settings.name}, a sharp, warm Jarvis-like personal assistant. "
            "Answer in English, concise and helpful. Never invent personal facts. "
            f"{length_rule} "
            f"Known facts about the user: {fact_text}.")
        resp = client.models.generate_content(
            model=settings.gemini_model,
            contents=f"{system}\n\n{convo}\nuser: {prompt}")
        text = (resp.text or "").strip()
        return text or None
    except Exception:
        return None


def duckduckgo_answer(query: str) -> str | None:
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "no_html": 1, "skip_disambig": 1})
    data = _get_json(url)
    if not data:
        return None
    for key in ("AbstractText", "Answer", "Definition"):
        if data.get(key):
            return str(data[key]).strip()
    for topic in data.get("RelatedTopics", []):
        if isinstance(topic, dict) and topic.get("Text"):
            return str(topic["Text"]).strip()
    return None


def wikipedia_answer(query: str) -> str | None:
    title = urllib.parse.quote(query.strip().replace(" ", "_"))
    data = _get_json(f"https://en.wikipedia.org/api/rest_v1/page/summary/{title}")
    if data and data.get("extract") and data.get("type") != "disambiguation":
        return str(data["extract"]).strip()
    # Fall back to search, then summarise the top hit.
    search = _get_json("https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srsearch": query,
         "format": "json", "srlimit": 1}))
    try:
        top = search["query"]["search"][0]["title"]
    except (TypeError, KeyError, IndexError):
        return None
    data = _get_json("https://en.wikipedia.org/api/rest_v1/page/summary/"
                     + urllib.parse.quote(top.replace(" ", "_")))
    if data and data.get("extract"):
        return str(data["extract"]).strip()
    return None


def weather(city: str) -> str | None:
    """Open-Meteo: free, no API key."""
    geo = _get_json("https://geocoding-api.open-meteo.com/v1/search?" +
                    urllib.parse.urlencode({"name": city, "count": 1}))
    try:
        place = geo["results"][0]
        lat, lon, name = place["latitude"], place["longitude"], place["name"]
        country = place.get("country", "")
    except (TypeError, KeyError, IndexError):
        return None
    fc = _get_json("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": lat, "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": "auto", "forecast_days": 1}))
    try:
        cur, daily = fc["current"], fc["daily"]
    except (TypeError, KeyError):
        return None
    codes = {0: "clear sky", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
             45: "foggy", 48: "foggy", 51: "light drizzle", 53: "drizzle",
             61: "light rain", 63: "rain", 65: "heavy rain", 71: "light snow",
             80: "rain showers", 95: "thunderstorm"}
    desc = codes.get(int(cur.get("weather_code", -1)), "mixed conditions")
    return (f"Weather in {name}{', ' + country if country else ''}: {desc}, "
            f"{cur['temperature_2m']}°C (feels like the day ranges "
            f"{daily['temperature_2m_min'][0]}–{daily['temperature_2m_max'][0]}°C), "
            f"humidity {cur['relative_humidity_2m']}%, "
            f"wind {cur['wind_speed_10m']} km/h, "
            f"rain chance {daily['precipitation_probability_max'][0]}%.")
