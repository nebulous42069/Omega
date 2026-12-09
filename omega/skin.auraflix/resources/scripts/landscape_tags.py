"""Show metadata for the focused Landscape Poster widget item."""
import json
import re
import sys
from time import monotonic
from urllib.parse import urlencode
from urllib.request import urlopen

import xbmc
import xbmcgui


HELPER = "plugin.video.themoviedb.helper"
KEY_SETTING = "AuraFlix.LandscapeTags.TMDbKey"
FIELDS = {
    "Type": "DBType",
    "Title": "Title",
    "Year": "Year",
    "ProviderId": "Property(tmdb_id)",
    "LibraryId": "UniqueID(tmdb)",
    "Path": "FileNameAndPath",
}
MEDIA_TYPES = {"movie": "movie", "tvshow": "tv"}
SEPARATOR = " • "
POLL_INTERVAL = 0.12
FOCUS_GRACE = 0.85


def format_tags(names, limit=3):
    tags = {}
    for name in names:
        if isinstance(name, str):
            name = " ".join(name.split()).replace("[", "(").replace("]", ")")
            if name:
                tags.setdefault(name.casefold(), name[0].upper() + name[1:])
                if limit is not None and len(tags) >= limit:
                    break
    return SEPARATOR.join(tags.values())


def helper_movie_keywords(tmdb_id, limit=3):
    params = urlencode({"info": "movie_keywords", "tmdb_id": tmdb_id})
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "Files.GetDirectory",
        "params": {"directory": f"plugin://{HELPER}/?{params}", "media": "files"},
    }
    result = json.loads(xbmc.executeJSONRPC(json.dumps(request))).get("result", {})
    return format_tags(
        (item.get("label") for item in result.get("files", [])
         if "with_keywords=" in item.get("file", "")),
        limit=limit,
    )


def keywords(media_type, tmdb_id, api_key, limit=3):
    if re.fullmatch(r"[0-9a-fA-F]{32}", api_key):
        endpoint = f"https://api.themoviedb.org/3/{media_type}/{tmdb_id}/keywords"
        try:
            with urlopen(f"{endpoint}?{urlencode({'api_key': api_key})}", timeout=4) as response:
                data = json.load(response)
            return format_tags(
                (item.get("name") for item in data.get("keywords" if media_type == "movie" else "results", [])),
                limit=limit,
            )
        except (OSError, ValueError):
            pass
    if media_type == "movie" and xbmc.getCondVisibility(f"System.AddonIsEnabled({HELPER})"):
        try:
            return helper_movie_keywords(tmdb_id, limit=limit)
        except ValueError:
            pass
    return ""


def item_fields(container):
    return {name: xbmc.getInfoLabel(f"{container}.ListItem.{label}") for name, label in FIELDS.items()}


def publish(window, prefix, item, tags, source):
    window.clearProperty(prefix + "Text")
    window.setProperty(prefix + "Source", source)
    for name, value in item.items():
        window.setProperty(prefix + name, value)
    window.setProperty(prefix + "Text", tags)


class SpotlightRotation:
    HOLD_SECONDS = 3.5
    FADE_SECONDS = 0.35

    def __init__(self, window):
        self.window = window
        self.prefix = None

    def clear(self):
        if self.prefix:
            self.window.clearProperty(self.prefix + "Text")
            self.window.clearProperty(self.prefix + "Fading")
        self.prefix = None

    def start(self, prefix, item, tags, source):
        self.clear()
        self.tags = tags.split(SEPARATOR) if tags else []
        if not self.tags:
            return
        self.prefix = prefix
        self.index = 0
        self.fading = False
        self.deadline = monotonic() + self.HOLD_SECONDS
        publish(self.window, prefix, item, self.tags[0], source)

    def tick(self, now):
        if not self.prefix or len(self.tags) <= 1 or now < self.deadline:
            return
        if not self.fading:
            self.window.setProperty(self.prefix + "Fading", "true")
            self.deadline = now + self.FADE_SECONDS
        else:
            self.index = (self.index + 1) % len(self.tags)
            self.window.setProperty(self.prefix + "Text", self.tags[self.index])
            self.window.clearProperty(self.prefix + "Fading")
            self.deadline = now + self.HOLD_SECONDS + self.FADE_SECONDS
        self.fading = not self.fading


def watch(control=None, window_id=None, spotlight=False):
    hub = control is None and not spotlight
    if window_id is None:
        window_id = xbmcgui.getCurrentWindowId()
    try:
        active_window = xbmcgui.Window(window_id)
    except RuntimeError:
        # Kodi may have closed the window before the onload script runs.
        return
    lock = "AuraFlix.CardTags.HubWorker" if hub else f"AuraFlix.CardTags.{control}.Worker"
    if spotlight:
        lock = "AuraFlix.CardTags.SpotlightWorker"
    monitor = xbmc.Monitor()

    def focused_control():
        if xbmcgui.getCurrentWindowId() != window_id:
            return None
        if spotlight:
            # Read the selected menu type. The Play buttons have their own
            # visibility and focus rules, separate from the item containers.
            if xbmc.getCondVisibility("ControlGroup(330).HasFocus"):
                return None
            menu_item = "Container(17002).ListItem.Property"
            if xbmc.getInfoLabel(f"{menu_item}(widgetspotlight)").lower() != "true":
                return None
            spotlight_type = xbmc.getInfoLabel(f"{menu_item}(widgetspotlighttype)").lower()
            row = {"movies": 1506, "tvshows": 1505}.get(spotlight_type)
            if row and xbmc.getCondVisibility(f"Integer.IsGreater(Container({row}).NumItems,0)"):
                return row
            return None
        if hub:
            # The category hub can focus its first widget while binding the row.
            # Read the actual focused child instead of waiting for its onfocus action.
            if xbmc.getCondVisibility("ControlGroup(5055).HasFocus"):
                value = xbmc.getInfoLabel("System.CurrentControlId")
                if value.isdecimal():
                    return int(value)
        elif xbmc.getCondVisibility(f"Control.HasFocus({control})"):
            return control
        return None

    if active_window.getProperty(lock):
        return
    active_window.setProperty(lock, "true")
    current = None
    published_prefix = None
    rotation = SpotlightRotation(active_window) if spotlight else None
    limit = None if spotlight else 3
    cache = {}
    focus_deadline = monotonic() + FOCUS_GRACE

    last_trace = None

    def trace(event, row=None, item=None, **details):
        if not xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
            return
        if item is not None:
            details.update({name: value[:160] for name, value in item.items() if name != "Path"})
        if row is not None:
            details["position"] = xbmc.getInfoLabel(f"Container({row}).CurrentItem")
            details["genre"] = xbmc.getInfoLabel(f"Container({row}).ListItem.Genre")[:160]
            details["focusedTitle"] = xbmc.getInfoLabel("ListItem.Title")[:160]
        xbmc.log(
            f"AuraFlix card tags window={window_id} row={row} {event} "
            + json.dumps(details, ensure_ascii=False),
            xbmc.LOGINFO,
        )

    def selected_item():
        control_id = focused_control()
        if control_id is None:
            return None
        container = f"Container({control_id})"
        if xbmc.getCondVisibility(f"{container}.IsUpdating"):
            return None
        item = item_fields(container)
        # List positions can be reused after a sort or refresh. Read the identity
        # twice, because each InfoLabel is a separate Kodi query.
        if (focused_control() != control_id
                or xbmc.getCondVisibility(f"{container}.IsUpdating")
                or item_fields(container) != item):
            return None
        return control_id, item

    try:
        while not monitor.abortRequested():
            now = monotonic()
            if focused_control() is None:
                if xbmcgui.getCurrentWindowId() != window_id or (not (hub or spotlight) and now >= focus_deadline):
                    break
            else:
                focus_deadline = now + FOCUS_GRACE

            snapshot = selected_item()
            if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                observed_row = focused_control()
                observed_item = snapshot[1] if snapshot else None
                status = "stable" if snapshot else (
                    "updating" if observed_row and xbmc.getCondVisibility(f"Container({observed_row}).IsUpdating")
                    else "unstable" if observed_row else "no-row-focus"
                )
                sample = observed_row, observed_item, status
                if sample != last_trace:
                    trace("selection", observed_row, observed_item, status=status)
                    last_trace = sample
            if snapshot != current:
                if rotation:
                    rotation.clear()
                if published_prefix:
                    active_window.clearProperty(published_prefix + "Text")
                    published_prefix = None
                current = snapshot
                changed = now
                requested = False
                if current and current[1]["Type"].lower() != "episode":
                    selected_control, item = current
                    genre = xbmc.getInfoLabel(f"Container({selected_control}).ListItem.Genre(pipe)")
                    if spotlight and not genre:
                        genre = xbmc.getInfoLabel(f"Container({selected_control}).ListItem.Genre")
                    if genre and selected_item() == current:
                        published_prefix = f"AuraFlix.CardTags.{selected_control}."
                        fallback = format_tags(genre.split("|"), limit=limit)
                        if rotation:
                            rotation.start(published_prefix, item, fallback, "genre")
                        else:
                            publish(active_window, published_prefix, item, fallback, "genre")

            if current and not requested and now - changed >= 0.45:
                requested = True
                selected_control, item = current
                media_type = MEDIA_TYPES.get(item["Type"].lower())
                tmdb_id = item["ProviderId"] or item["LibraryId"]
                if media_type and re.fullmatch(r"[1-9][0-9]*", tmdb_id):
                    key = media_type, tmdb_id
                    cached = key in cache
                    trace("lookup", selected_control, item, media=media_type, tmdb=tmdb_id, cached=cached)
                    if key not in cache:
                        cache[key] = keywords(
                            *key, xbmc.getInfoLabel(f"Skin.String({KEY_SETTING})").strip(), limit=limit
                        )
                    still_selected = bool(cache[key]) and selected_item() == current
                    trace("result", selected_control, item, tmdb=tmdb_id, tags=cache[key],
                          outcome="published" if still_selected else "discarded" if cache[key] else "empty")
                    if still_selected:
                        published_prefix = f"AuraFlix.CardTags.{selected_control}."
                        if rotation:
                            rotation.start(published_prefix, item, cache[key], "keywords")
                        else:
                            publish(active_window, published_prefix, item, cache[key], "keywords")
                else:
                    trace("skipped", selected_control, item, reason="unsupported-type-or-missing-id")
            if rotation:
                rotation.tick(now)
            if monitor.waitForAbort(POLL_INTERVAL):
                break
    finally:
        if rotation:
            rotation.clear()
        if published_prefix:
            active_window.clearProperty(published_prefix + "Text")
        active_window.clearProperty(lock)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "hub" and sys.argv[2].isdecimal():
        watch(window_id=int(sys.argv[2]))
    elif len(sys.argv) > 1 and sys.argv[1] == "spotlight":
        watch(window_id=10000, spotlight=True)
    elif len(sys.argv) > 1 and sys.argv[1].isdecimal():
        watch(int(sys.argv[1]))
