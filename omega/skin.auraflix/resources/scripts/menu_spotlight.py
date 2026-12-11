"""Resolve a Spotlight source for each Skin Shortcuts Home item."""
from hashlib import sha256
from time import monotonic
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import xbmc
import xbmcgui

from home_widget_loading import PROPERTY_PREFIX, SPOTLIGHT_READY, widget_rows


PREFIX = "AuraFlix.MenuSpotlight."
HOME_ITEM = "Container(17002).ListItem"
TYPES = {"movies": "Movie", "tvshows": "TV", "channels": "Channel"}


def info(label):
    return xbmc.getInfoLabel(label)


def setting_key(item):
    identity = info(f"{item}.Property(labelID)")
    if not identity:
        return None
    profile = info("System.ProfileName")
    digest = sha256(f"{profile}\0{identity}".encode("utf-8")).hexdigest()[:24]
    return "auraflix.spotlight.item." + digest


def skin_string(name):
    return info(f"Skin.String({name})")


def update_property(window, name, value):
    key = PREFIX + name
    if window.getProperty(key) != value:
        if value:
            window.setProperty(key, value)
        else:
            window.clearProperty(key)


def stable_trending_source(path, media):
    """Keep playback-triggered directory refreshes from drawing another random title."""
    try:
        url = urlsplit(path)
    except ValueError:
        return path
    if url.scheme != "plugin" or url.netloc != "plugin.video.themoviedb.helper":
        return path
    query = parse_qsl(url.query, keep_blank_values=True)
    if ("info", "random_trending") not in query:
        return path
    # The daily list is stable across immediate directory refreshes. Retain
    # the widget's other options and use the selected item's media type.
    kind = "movie" if media == "Movie" else "tv"
    query = [(key, value) for key, value in query if key not in {"info", "tmdb_type"}]
    query = [("info", "trending_day"), ("tmdb_type", kind), *query]
    return urlunsplit(url._replace(query=urlencode(query)))


def selected_source(item=HOME_ITEM):
    if info(f"{item}.Property(widgetspotlight)").lower() != "true":
        return "", "", ""
    media = TYPES.get(info(f"{item}.Property(widgetSpotlighttype)").lower())
    if not media:
        return "", "", ""
    path = info(f"{item}.Property(widgetPath.spotlight)")
    label = info(f"{item}.Property(widgetLabel.spotlight)")
    if not path:
        key = setting_key(item)
        if key:
            path = skin_string(key + ".path")
            label = skin_string(key + ".label")
    if media == "Channel":
        return media, path, label
    autoplay = not xbmc.getCondVisibility("Skin.HasSetting(DisableSpotlightAutoplay)")
    if path:
        if autoplay:
            path = stable_trending_source(path, media)
        return media, path, label
    if autoplay:
        legacy = "spotlightmovies" if media == "Movie" else "spotlighttvshows"
        path = skin_string(legacy + ".path")
        label = skin_string(legacy + ".label")
        if label not in ("Spotlight Movies", "Spotlight TV"):
            stable = stable_trending_source(path, media)
            if stable != path:
                return media, stable, label
    legacy = "spotlightmovies" if media == "Movie" else "spotlighttvshows"
    path = skin_string(legacy + ".path")
    label = skin_string(legacy + ".label")
    if label in ("Spotlight Movies", "Spotlight TV"):
        control = 34450 if media == "Movie" else 34449
        path = info(f"Control.GetLabel({control})")
    return (media, path, label) if path else ("", "", "")


def bind_source(window, media, path, label):
    update_property(window, "Label", label)
    update_property(window, "MoviePath", path if media == "Movie" else "")
    update_property(window, "TVPath", path if media == "TV" else "")
    update_property(window, "ChannelPath", path if media == "Channel" else "")


def debug_state(window):
    menu_id = info(f"{HOME_ITEM}.Property(id)")
    saved_slots = sum(
        bool(info(f"{HOME_ITEM}.Property(widgetPath{suffix})"))
        for suffix in ("", *(f".{slot}" for slot in range(2, 9)))
    )
    try:
        rows = [
            (row["id"], row.get("deferWidgetPath") == "true")
            for row in widget_rows()
            if menu_id and row.get("startupMenuId") == menu_id
            and row.get("id", "").isdecimal()
        ]
        generated = str(len(rows))
    except (OSError, RuntimeError, ValueError, SyntaxError):
        rows = []
        generated = "unreadable"

    def container_state(control):
        count = info(f"Container({control}).NumItems")
        updating = xbmc.getCondVisibility(f"Container({control}).IsUpdating")
        visible = xbmc.getCondVisibility(f"Control.IsVisible({control})")
        return (
            f"{control}:items={count if count.isdecimal() else '?'}"
            f",visible={int(visible)},updating={int(updating)}"
        )

    media = TYPES.get(info(f"{HOME_ITEM}.Property(widgetSpotlighttype)").lower(), "")
    layout = "netflix" if xbmc.getCondVisibility("true") else "aura"
    spotlight_item = info(f"{HOME_ITEM}.Property(widgetspotlight)").lower() == "true"
    spotlight_saved = bool(info(f"{HOME_ITEM}.Property(widgetPath.spotlight)"))
    spotlight_active = bool(window.getProperty(PREFIX + media + "Path")) if media else False
    focus = f"menu={menu_id if menu_id.isdecimal() else '?'} layout={layout}"
    detail = (
        f"{focus} normal_slots={saved_slots} generated_rows={generated} "
        f"spotlight_item={int(spotlight_item)} "
        f"spotlight_type={media or 'none'} spotlight_saved={int(spotlight_saved)} "
        f"spotlight_active={int(spotlight_active)}"
    )
    if media:
        detail += " spotlight_control=" + container_state({"Movie": 1506, "TV": 1505, "Channel": 1510}[media])
    for control, deferred in rows:
        ready = not deferred or bool(window.getProperty(PROPERTY_PREFIX + control))
        detail += f" row={container_state(control)},ready={int(ready)}"
    return detail


def watch(window):
    guard = PREFIX + "Watching"
    if window.getProperty(guard):
        return
    monitor = xbmc.Monitor()
    window.setProperty(guard, "true")
    try:
        # A window onload action can start before Home reports visibility.
        for _ in range(20):
            if xbmc.getCondVisibility("Window.IsVisible(Home)"):
                break
            if monitor.waitForAbort(0.25):
                return
        last_debug = None
        next_debug = 0
        tv_menu_layout = False
        while not monitor.abortRequested():
            dialog = xbmcgui.getCurrentWindowDialogId()
            home = xbmcgui.getCurrentWindowId() == 10000
            if home and dialog == 9999:
                tv_menu_layout = xbmc.getCondVisibility(
                    "true + true "
                    "+ !ControlGroup(330).HasFocus "
                    "+ Integer.IsGreater(Container(1505).NumItems,0) "
                    "+ String.IsEqual(Container(17002).ListItem.Property(widgetSpotlighttype),TVShows)"
                )
            hold_layout = home and dialog != 9999 and tv_menu_layout
            update_property(window, "HoldTVLayout", "true" if hold_layout else "")
            if not xbmc.getCondVisibility("Window.IsVisible(Home)"):
                break
            # Modal dialogs can make the Home list's info labels read as empty.
            # Leave the bound source in place until Home can resolve it again.
            if home and dialog == 9999 and not window.getProperty("AuraFlix.SpotlightTrailerRequest"):
                if window.getProperty(SPOTLIGHT_READY):
                    bind_source(window, *selected_source())
            if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                now = monotonic()
                if now >= next_debug:
                    detail = debug_state(window) + f" dialog={dialog} hold_tv_layout={int(hold_layout)}"
                    detail += f" bound_tv_source={int(bool(window.getProperty(PREFIX + 'TVPath')))}"
                    if detail != last_debug:
                        xbmc.log("Auraflix Home widgets: " + detail, xbmc.LOGINFO)
                        last_debug = detail
                    next_debug = now + 1
            else:
                last_debug = None
            if monitor.waitForAbort(0.25):
                break
    finally:
        update_property(window, "HoldTVLayout", "")
        window.clearProperty(guard)


if __name__ == "__main__":
    watch(xbmcgui.Window(10000))
