"""Release Home widget directory paths in menu order."""
from time import monotonic
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
import xbmcvfs


POLL = 0.2
MENU_BUILD_TIMEOUT = 75
STARTUP_TIMEOUT = 12
SPOTLIGHT_TIMEOUT = 8
GROUP_TIMEOUT = 8
MIN_GROUP_INTERVAL = 2
CONFIG = "special://skin/1080i/script-skinshortcuts-includes.xml"
PROPERTY_PREFIX = "AuraFlix.WidgetPath."
LOADING_PROPERTY = "AuraFlix.StartupWidgetsPending"
REQUEST = "AuraFlix.WidgetTrailerRequest"
ACTIVE = "AuraFlix.WidgetTrailerActive"
RELOAD_LABEL = "Window(Home).Property(TMDbHelper.Widgets.Reload)"
RELOAD_TOKEN = f"$INFO[{RELOAD_LABEL}]"


def widget_rows():
    source = xbmcvfs.File(CONFIG)
    try:
        root = ET.fromstring(source.read())
    finally:
        source.close()
    sections = {section.get("name"): section for section in root.findall("include")}
    name = "skinshortcuts-template-vertical-submenu"
    section = sections.get(name)
    if section is None:
        return
    profile_section = sections.get(f"{name}-{xbmc.getInfoLabel('System.ProfileName')}")
    if profile_section is not None:
        section = profile_section
    else:
        for include in section.findall("include"):
            condition = include.get("condition")
            target = (include.text or "").strip()
            if target in sections and (not condition or xbmc.getCondVisibility(condition)):
                section = sections[target]
                break
    for row in section.iterfind(".//include"):
        if row.get("content") not in {"Widget", "Channel_Spotlight_Row"}:
            continue
        yield {param.get("name"): param.get("value", "") for param in row.findall("param")}


def read_widgets():
    groups = {}
    direct_startup_rows = []
    for params in widget_rows():
        menu_id = params.get("startupMenuId")
        path = params.get("widgetContent", "")
        control = params.get("id", "")
        if not menu_id or not control.isdecimal() or not path or path in {"noop", "x11"}:
            continue
        if params.get("deferWidgetPath") == "true":
            groups.setdefault(menu_id, {})[control] = path
        elif menu_id == "1":
            direct_startup_rows.append(control)
    return groups, tuple(direct_startup_rows)


def info(label):
    return xbmc.getInfoLabel(label)


def item_count(control):
    return int(info(f"Container({control}).NumItems") or "0")


def selected_spotlight():
    item = "Container(300).ListItem.Property"
    if info(f"{item}(widgetspotlight)").lower() != "true":
        return None

    spotlight_type = info(f"{item}(widgetspotlighttype)").lower()
    if spotlight_type == "movies" and (info("Window(Home).Property(AuraFlix.MenuSpotlight.MoviePath)") or info("Skin.String(spotlightmovies.path)")):
        return 1506
    if spotlight_type == "tvshows" and (info("Window(Home).Property(AuraFlix.MenuSpotlight.TVPath)") or info("Skin.String(spotlighttvshows.path)")):
        return 1505
    return None


def menu_order(groups):
    count = item_count(300)
    order = [info(f"Container(300).ListItemAbsolute({index}).Property(id)") for index in range(count)]
    return list(dict.fromkeys(key for key in order + list(groups) if key in groups))


def set_path(window, control, path, reload_value):
    window.setProperty(PROPERTY_PREFIX + control, path.replace(RELOAD_TOKEN, reload_value))


def run():
    monitor = xbmc.Monitor()
    window = xbmcgui.Window(10000)
    # Home can reopen during a run. Keep a single scheduler for its lifetime.
    guard = "AuraFlix.WidgetSchedulerRunning"
    if window.getProperty(guard):
        return
    window.setProperty(guard, "true")
    try:
        deadline = monotonic() + MENU_BUILD_TIMEOUT
        groups = {}
        direct_startup_rows = ()
        selected = ""
        while not monitor.abortRequested():
            try:
                groups, direct_startup_rows = read_widgets()
            except (OSError, RuntimeError, ET.ParseError):
                groups, direct_startup_rows = {}, ()
            selected = info("Container(17002).ListItem.Property(id)")
            if (selected and (groups or direct_startup_rows) and item_count(300)) or monotonic() >= deadline:
                break
            if monitor.waitForAbort(POLL):
                return

        xbmc.log(f"Auraflix: widget queue found {len(groups)} menu groups", xbmc.LOGINFO)
        reload_value = info(RELOAD_LABEL)
        paths = {control: path for rows in groups.values() for control, path in rows.items()}
        groups = {
            menu: rows for menu, rows in groups.items()
            if any(not window.getProperty(PROPERTY_PREFIX + row) for row in rows)
        }
        dynamic_paths = {control: path for control, path in paths.items() if RELOAD_TOKEN in path}
        for control, path in paths.items():
            if window.getProperty(PROPERTY_PREFIX + control):
                set_path(window, control, path, reload_value)
        if not groups and not direct_startup_rows:
            window.clearProperty(LOADING_PROPERTY)
        order = menu_order(groups)
        previous = ()
        next_release = monotonic()
        group_deadline = next_release
        direct_deadline = next_release + STARTUP_TIMEOUT
        pending_reload = {}
        spotlight_menu = None
        spotlight_deadline = next_release

        while (groups or dynamic_paths or window.getProperty(LOADING_PROPERTY)) and not monitor.abortRequested():
            if xbmc.getCondVisibility("Window.IsVisible(Home)"):
                selected = info("Container(17002).ListItem.Property(id)")
                now = monotonic()
                current_reload = info(RELOAD_LABEL)
                if current_reload != reload_value:
                    reload_value = current_reload
                    for control, path in dynamic_paths.items():
                        if window.getProperty(PROPERTY_PREFIX + control):
                            pending_reload[control] = path
                for control, path in tuple(pending_reload.items()):
                    if window.getProperty(REQUEST) or window.getProperty(ACTIVE):
                        continue
                    set_path(window, control, path, reload_value)
                    del pending_reload[control]
                if selected != spotlight_menu:
                    spotlight_menu = selected
                    spotlight_deadline = now + SPOTLIGHT_TIMEOUT
                spotlight = selected_spotlight() if groups or window.getProperty(LOADING_PROPERTY) else None
                waiting_for_spotlight = (
                    spotlight is not None
                    and now < spotlight_deadline
                    and item_count(spotlight) == 0
                )
                waiting_for_first_rows = (
                    selected == "1" and direct_startup_rows and not previous
                    and now < direct_deadline
                    and not any(item_count(control) for control in direct_startup_rows)
                )
                if not waiting_for_spotlight and not waiting_for_first_rows:
                    window.clearProperty(LOADING_PROPERTY)
                if waiting_for_spotlight or waiting_for_first_rows:
                    target = None
                elif selected in groups:
                    target = selected
                    timeout = STARTUP_TIMEOUT
                elif groups and now >= next_release and (
                    now >= group_deadline
                    or (previous and all(not xbmc.getCondVisibility(
                        f"Container({control}).IsUpdating") for control in previous))
                ):
                    target = next(key for key in order if key in groups)
                    timeout = GROUP_TIMEOUT
                else:
                    target = None

                if target is not None:
                    if not previous:
                        xbmc.log("Auraflix: releasing the first Home widget group", xbmc.LOGINFO)
                        window.clearProperty(LOADING_PROPERTY)
                    previous = tuple(groups[target])
                    for control, path in groups.pop(target).items():
                        set_path(window, control, path, reload_value)
                    next_release = now + MIN_GROUP_INTERVAL
                    group_deadline = now + timeout

            if not groups and not xbmc.getCondVisibility("Window.IsVisible(Home)"):
                return
            if monitor.waitForAbort(POLL if groups else 1):
                return
    finally:
        window.clearProperty(LOADING_PROPERTY)
        window.clearProperty(guard)


if __name__ == "__main__":
    run()
