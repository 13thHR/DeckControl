"""Owner-authored feed plugins: dynamic icon+label deck keys.

A plugin is a single Python script in ``plugins/`` next to config.json. The
engine runs it in-process with the binding's ``CONFIG`` dict in its namespace
and captures exactly one JSON line from stdout::

    {"icon": "⛅", "label": "London\n14°C Partly cloudy"}

Trust model mirrors the command allow-list: only scripts the owner placed in
the plugins folder can ever run, and the tablet only ever sends page+key —
never plugin code or config. Each run gets a private ``print`` (injected into
its namespace — never the process-global stdout, which a windowed build does
not even have) and a hard timeout; an abandoned run simply writes into its
own dead buffer. Runs are serialised to keep plugin execution predictable;
plugin scripts should set their own network timeouts on top.
"""
from __future__ import annotations

import ast
import io
import json
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

DEFAULT_INTERVAL = 600          # seconds — the agreed weather default
MIN_INTERVAL = 10               # floor so a fat-fingered value can't hot-loop
RUN_TIMEOUT = 30                # seconds before a run is abandoned

_PLUGIN_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_RUN_LOCK = threading.Lock()
_APPLIER: Optional[Callable[[str, Dict[str, Any], Dict[str, str]], None]] = None


class FeedError(Exception):
    """A plugin could not be run, or returned something unusable."""


def plugins_dir(cfg: Dict[str, Any]) -> Path:
    return Path(cfg.get("_path", ".")).parent / "plugins"


def discover(cfg: Dict[str, Any]) -> List[str]:
    """Plugin ids (file stems) present in the plugins folder, sorted."""
    d = plugins_dir(cfg)
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob("*.py"))


def ensure_plugins_dir(cfg: Dict[str, Any]) -> Path:
    """Create the plugins folder and seed the example weather plugin."""
    d = plugins_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    weather = d / "weather.py"
    if not weather.is_file():
        weather.write_text(WEATHER_TEMPLATE, encoding="utf-8")
    return d


def set_applier(
        fn: Optional[Callable[[str, Dict[str, Any], Dict[str, str]], None]]
) -> None:
    """Register the callback receiving (plugin_id, config, result).

    The UI registers a thread-safe emitter here so results always land on
    the main thread regardless of which worker produced them.
    """
    global _APPLIER
    _APPLIER = fn


def run_plugin(cfg: Dict[str, Any], plugin_id: str,
               config: Optional[Dict[str, Any]] = None,
               timeout: int = RUN_TIMEOUT) -> Dict[str, str]:
    """Run one plugin; return ``{"icon", "label"}`` or raise FeedError."""
    plugin_id = str(plugin_id or "").strip()
    if not _PLUGIN_ID_RE.match(plugin_id):
        raise FeedError(f"invalid plugin id {plugin_id!r}")
    path = plugins_dir(cfg) / f"{plugin_id}.py"
    if not path.is_file():
        raise FeedError(f"no plugin '{plugin_id}' in {path.parent}")
    try:
        source = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FeedError(f"cannot read plugin: {exc}") from exc

    box = io.StringIO()

    def _print(*args: Any, sep: str = " ", end: str = "\n") -> None:
        """Per-run print: the plugin's only output channel (see module
        docstring — the global stdout must never be touched)."""
        try:
            box.write(sep.join(str(a) for a in args) + end)
        except Exception:  # noqa: BLE001 - a dead box must not kill the run
            pass

    ns: Dict[str, Any] = {"__name__": "__feed__", "__file__": str(path),
                          "CONFIG": config if isinstance(config, dict) else {},
                          "print": _print}
    errors: List[BaseException] = []

    def _run() -> None:
        try:
            exec(compile(source, str(path), "exec"), ns)
        except BaseException as exc:  # noqa: BLE001 - reported to the caller
            errors.append(exc)

    with _RUN_LOCK:
        t = threading.Thread(target=_run, daemon=True)
        t.start()
        t.join(timeout)
    if t.is_alive():
        raise FeedError(f"plugin '{plugin_id}' timed out after {timeout}s")
    if errors:
        exc = errors[0]
        raise FeedError(f"{type(exc).__name__}: {exc}")

    out = box.getvalue().strip()
    line = out.splitlines()[-1] if out else ""
    try:
        data = json.loads(line)
    except ValueError:
        raise FeedError(f"plugin '{plugin_id}' did not print one JSON line: "
                        f"{out[:120]!r}") from None
    if (not isinstance(data, dict)
            or not isinstance(data.get("icon"), str)
            or not isinstance(data.get("label"), str)):
        raise FeedError(f"plugin '{plugin_id}' JSON needs string 'icon' "
                        "and 'label'")
    return {"icon": data["icon"], "label": data["label"]}


def parse_config_text(text: str) -> Dict[str, Any]:
    """Parse the editor's config field, forgivingly.

    Accepts, in order: a JSON object (``{"city": "London"}``), a
    Python-style literal (``{'city': 'London'}``), or friendly pairs —
    ``key=value`` / ``key: value``, one per line, commas and semicolons
    also acting as separators. Pair values are taken as strings unless
    they are JSON literals (``42``, ``true``, ``"quoted"``). Raises
    ValueError with a helpful message when nothing fits.
    """
    text = (text or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    try:
        data = ast.literal_eval(text)
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001 - not a literal; try the pair parser
        pass
    out: Dict[str, Any] = {}
    for segment in re.split(r"[\n,;]+", text):
        segment = segment.strip()
        if not segment:
            continue
        cuts = [p for p in (segment.find("="), segment.find(":")) if p > 0]
        if not cuts:
            raise ValueError(f"'{segment}' is not a key=value pair")
        cut = min(cuts)
        key = segment[:cut].strip()
        raw = segment[cut + 1:].strip()
        if not key:
            raise ValueError(f"'{segment}' has an empty key")
        try:
            out[key] = json.loads(raw)
        except ValueError:
            out[key] = raw
    return out


def execute(action: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """dispatch.execute() entry point for ``{"type": "feed", ...}`` actions."""
    plugin_id = str(action.get("plugin") or "").strip()
    config = (action.get("config")
              if isinstance(action.get("config"), dict) else {})
    try:
        result = run_plugin(cfg, plugin_id, config)
    except FeedError as exc:
        return {"ok": False, "message": str(exc), "data": None}
    if _APPLIER is not None:
        try:
            _APPLIER(plugin_id, config, result)
        except Exception:  # noqa: BLE001 - a broken applier must not lose data
            pass
    return {"ok": True, "message": f"feed '{plugin_id}' refreshed",
            "data": result}


# ---------------------------------------------------------------------------
# The example plugin seeded into plugins/weather.py on first run.
# ---------------------------------------------------------------------------

WEATHER_TEMPLATE = '''"""Weather feed — city name in, icon + label out.

Config (set on the key's feed action, e.g. {"city": "London"}):
    city — city name; geocoded via Open-Meteo (free, no API key)

Run standalone to debug:  python weather.py '{"city": "London"}'
Contract: print exactly one JSON line {"icon": str, "label": str}.
"""
import json
import sys
import urllib.parse
import urllib.request

try:
    config = CONFIG  # provided by the deck engine
except NameError:    # standalone debugging
    config = json.loads(sys.argv[1]) if len(sys.argv) > 1 else {}
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

CITY = str(config.get("city") or "London").strip()   # <-- change me

GEO = ("https://geocoding-api.open-meteo.com/v1/search?name="
       "{}&count=1&language=en&format=json")
FORECAST = ("https://api.open-meteo.com/v1/forecast"
            "?latitude={lat}&longitude={lon}"
            "&current=temperature_2m,weather_code"
            "&daily=temperature_2m_max,temperature_2m_min"
            "&timezone=auto&forecast_days=1")

# WMO weather code -> (emoji, text)
CODES = {
    0: ("☀️", "Clear"), 1: ("🌤️", "Mostly clear"),
    2: ("⛅", "Partly cloudy"), 3: ("☁️", "Overcast"),
    45: ("🌫️", "Fog"), 48: ("🌫️", "Rime fog"),
    51: ("🌦️", "Light drizzle"), 53: ("🌦️", "Drizzle"),
    55: ("🌧️", "Heavy drizzle"), 56: ("🌧️", "Freezing drizzle"),
    57: ("🌧️", "Freezing drizzle"),
    61: ("🌧️", "Light rain"), 63: ("🌧️", "Rain"),
    65: ("🌧️", "Heavy rain"), 66: ("🌧️", "Freezing rain"),
    67: ("🌧️", "Freezing rain"),
    71: ("🌨️", "Light snow"), 73: ("🌨️", "Snow"),
    75: ("❄️", "Heavy snow"), 77: ("❄️", "Snow grains"),
    80: ("🌦️", "Light showers"), 81: ("🌧️", "Showers"),
    82: ("⛈️", "Violent showers"),
    85: ("🌨️", "Snow showers"), 86: ("🌨️", "Snow showers"),
    95: ("⛈️", "Thunderstorm"), 96: ("⛈️", "Thunderstorm+hail"),
    99: ("⛈️", "Thunderstorm+hail"),
}


def _get_json(url):
    req = urllib.request.Request(url,
                                 headers={"User-Agent": "deck-control-feed"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    if not CITY:
        print(json.dumps({"icon": "?", "label": "weather: no city set"}))
        return
    geo = _get_json(GEO.format(urllib.parse.quote(CITY)))
    results = geo.get("results") or []
    if not results:
        print(json.dumps({"icon": "?", "label": CITY + ": city not found"},
                         ensure_ascii=False))
        return
    place = results[0]
    fc = _get_json(FORECAST.format(lat=place["latitude"],
                                   lon=place["longitude"]))
    cur = fc.get("current") or {}
    daily = fc.get("daily") or {}
    try:
        code = int(cur.get("weather_code", -1))
    except (TypeError, ValueError):
        code = -1
    icon, text = CODES.get(code, ("?", "Weather"))
    temp = cur.get("temperature_2m")
    tmax = (daily.get("temperature_2m_max") or [None])[0]
    tmin = (daily.get("temperature_2m_min") or [None])[0]
    label = place.get("name") or CITY
    if temp is not None:
        label += "\\n{}°C {}".format(round(temp), text)
    if tmax is not None and tmin is not None:
        label += "\\nH {}°  L {}°".format(round(tmax), round(tmin))
    print(json.dumps({"icon": icon, "label": label}, ensure_ascii=False))


main()
'''
