"""Release Home widget directory paths in menu order."""
from time import monotonic
import re
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui
import xbmcvfs


POLL = 0.2
MENU_BUILD_TIMEOUT = 75
SPOTLIGHT_TIMEOUT = 15
GROUP_TIMEOUT = 8
GUARD = "AuraFlix.WidgetSchedulerRunning"
DISPLAYED_ITEM = "Container(17002).ListItem"
SPOTLIGHT_READY = "AuraFlix.StartupSpotlightReady"
PVR_PATH = "AuraFlix.StartupPVRPath"
WARMUP_PATH = "AuraFlix.StartupSpotlightWarmup"
WARMUP_CONTROL = 17991
SPOTLIGHT_CONTROLS = {"Movie": 1506, "TV": 1505, "Channel": 1510}
CONFIG = "special://skin/1080i/script-skinshortcuts-includes.xml"
PROPERTY_PREFIX = "AuraFlix.WidgetPath."
PRIMING_PREFIX = "AuraFlix.WidgetPriming."
PRIMING_TIMEOUT = 8
LOADING_PROPERTY = "AuraFlix.StartupWidgetsPending"
REQUEST = "AuraFlix.WidgetTrailerRequest"
ACTIVE = "AuraFlix.WidgetTrailerActive"
RELOAD_LABEL = "Window(Home).Property(TMDbHelper.Widgets.Reload)"
RELOAD_TOKEN = f"$INFO[{RELOAD_LABEL}]"


def widget_rows(name="skinshortcuts-template-vertical-submenu", row_types=("Widget", "Channel_Spotlight_Row")):
    source = xbmcvfs.File(CONFIG)
    try:
        root = ET.fromstring(source.read())
    finally:
        source.close()
    sections = {section.get("name"): section for section in root.findall("include")}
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
        if row.get("content") not in row_types:
            continue
        yield {param.get("name"): param.get("value", "") for param in row.findall("param")}


def read_widgets():
    groups = {}
    for params in widget_rows():
        menu_id = params.get("startupMenuId")
        path = params.get("widgetContent", "")
        control = params.get("id", "")
        if menu_id and control.isdecimal() and params.get("deferWidgetPath") == "true" and path not in {"", "noop", "x11"}:
            groups.setdefault(menu_id, {})[control] = path
    return groups


def info(label):
    return xbmc.getInfoLabel(label)


def item_count(control):
    return int(info(f"Container({control}).NumItems") or "0")


def set_path(window, control, path, reload_value, priming):
    value = path.replace(RELOAD_TOKEN, reload_value)
    key = PROPERTY_PREFIX + control
    if window.getProperty(key) == value:
        return
    if item_count(control) == 0:
        window.setProperty(PRIMING_PREFIX + control, "true")
        priming[control] = None
    window.setProperty(key, value)


def check_priming(window, priming):
    now = monotonic()
    for control, deadline in tuple(priming.items()):
        if not xbmc.getCondVisibility(f"Control.IsVisible({control})"):
            priming[control] = None
            continue
        if (item_count(control) or xbmc.getCondVisibility(f"Container({control}).IsUpdating")
                or (deadline is not None and now >= deadline)):
            window.clearProperty(PRIMING_PREFIX + control)
            del priming[control]
        elif deadline is None:
            priming[control] = now + PRIMING_TIMEOUT


def home_visible():
    return xbmcgui.getCurrentWindowId() == 10000 and xbmcgui.getCurrentWindowDialogId() == 9999


def wait_for_widgets(window, monitor, controls, timeout, pending=None):
    """Give Kodi a frame to submit requests, then wait for the directories."""
    if not controls or monitor.waitForAbort(POLL * 2):
        return
    deadline = monotonic() + timeout
    while home_visible() and monotonic() < deadline:
        if pending:
            check_priming(window, pending)
        if not any(
                xbmc.getCondVisibility(f"Container({control}).IsUpdating")
                or (pending and control in pending and xbmc.getCondVisibility(f"Control.IsVisible({control})"))
                for control in controls):
            return
        if monitor.waitForAbort(POLL):
            return


def wait_for_home(monitor):
    while not monitor.abortRequested():
        if home_visible():
            return True
        if monitor.waitForAbort(POLL):
            return False
    return False


def read_startup_menu(monitor):
    deadline = monotonic() + MENU_BUILD_TIMEOUT
    while not monitor.abortRequested():
        if home_visible():
            selected = info(f"{DISPLAYED_ITEM}.Property(id)")
            position = info("Container(300).ListItem.Property(id)")
            if selected and selected == position and item_count(300):
                return selected
            if monotonic() >= deadline:
                return ""
        else:
            # The first-run setup window can remain open as long as the user needs.
            deadline = monotonic() + MENU_BUILD_TIMEOUT
        if monitor.waitForAbort(POLL):
            return ""
    return ""


def run():
    # The Spotlight watcher imports the row reader for its diagnostics.
    from menu_spotlight import bind_source, selected_source

    monitor = xbmc.Monitor()
    window = xbmcgui.Window(10000)
    if window.getProperty(GUARD):
        return
    window.setProperty(GUARD, "true")
    priming = {}
    try:
        selected = read_startup_menu(monitor)
        if monitor.abortRequested():
            return
        if not selected:
            window.setProperty(SPOTLIGHT_READY, "true")
            window.setProperty(PVR_PATH, "pvr://channels/tv/*")
            return

        try:
            groups = read_widgets()
        except (OSError, RuntimeError, ET.ParseError) as exc:
            xbmc.log(f"AuraFlix Home: could not read ordered widget rows: {exc}", xbmc.LOGWARNING)
            groups = {}

        entries = {}
        for index in range(item_count(300)):
            item = f"Container(300).ListItemAbsolute({index})"
            menu = info(f"{item}.Property(id)")
            if menu:
                entries[menu] = item
        if selected not in entries:
            entries[selected] = DISPLAYED_ITEM
        order = list(entries)
        start = order.index(selected)
        order = order[start:] + order[:start]
        paths = {control: path for rows in groups.values() for control, path in rows.items()}
        released = set()
        warmed = set()
        reload_value = info(RELOAD_LABEL)
        if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
            xbmc.log(f"AuraFlix Home: widget startup order {', '.join(order)}", xbmc.LOGINFO)

        existing_rows = all(window.getProperty(PROPERTY_PREFIX + control) for control in paths)
        startup_complete = window.getProperty(PVR_PATH) and existing_rows
        for menu in () if startup_complete else order:
            if not wait_for_home(monitor):
                return
            current = info(f"{DISPLAYED_ITEM}.Property(id)")
            item = DISPLAYED_ITEM if menu == current else entries[menu]
            media, path, label = selected_source(item)
            if menu == current:
                bind_source(window, media, path, label)
                window.setProperty(SPOTLIGHT_READY, "true")
                if path:
                    if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                        xbmc.log(f"AuraFlix Home: menu {menu} foreground {media} Spotlight", xbmc.LOGINFO)
                    wait_for_widgets(window, monitor, (SPOTLIGHT_CONTROLS[media],), SPOTLIGHT_TIMEOUT)
                    warmed.add(path)
            elif path and path not in warmed:
                if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                    xbmc.log(f"AuraFlix Home: menu {menu} background {media} Spotlight", xbmc.LOGINFO)
                window.setProperty(WARMUP_PATH, resolve_info(path))
                wait_for_widgets(window, monitor, (WARMUP_CONTROL,), SPOTLIGHT_TIMEOUT)
                window.clearProperty(WARMUP_PATH)
                warmed.add(path)
            if not wait_for_home(monitor):
                return
            rows = groups.get(menu, {})
            if rows:
                if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                    xbmc.log(f"AuraFlix Home: menu {menu} widget rows {', '.join(rows)}", xbmc.LOGINFO)
                reload_value = info(RELOAD_LABEL)
                for control, path in rows.items():
                    set_path(window, control, path, reload_value, priming)
                released.update(rows)
            if menu == selected:
                window.clearProperty(LOADING_PROPERTY)
            wait_for_widgets(window, monitor, rows, GROUP_TIMEOUT, priming)
            if home_visible():
                check_priming(window, priming)

        # Release any generated rows that have no matching visible menu item.
        for control, path in paths.items():
            if control not in released and not startup_complete:
                set_path(window, control, path, info(RELOAD_LABEL), priming)
        window.setProperty(PVR_PATH, "pvr://channels/tv/*")
        window.setProperty(SPOTLIGHT_READY, "true")
        window.clearProperty(LOADING_PROPERTY)

        # Preserve the existing TMDb Helper reload token handling after startup.
        dynamic = {control: path for control, path in paths.items() if RELOAD_TOKEN in path}
        for control, path in dynamic.items():
            set_path(window, control, path, reload_value, priming)
        while (dynamic or priming) and not monitor.waitForAbort(1):
            if not home_visible():
                continue
            check_priming(window, priming)
            if window.getProperty(REQUEST) or window.getProperty(ACTIVE):
                continue
            current_reload = info(RELOAD_LABEL)
            if current_reload != reload_value:
                for control, path in dynamic.items():
                    set_path(window, control, path, current_reload, priming)
                reload_value = current_reload
    finally:
        for control in priming:
            window.clearProperty(PRIMING_PREFIX + control)
        window.clearProperty(WARMUP_PATH)
        window.clearProperty(LOADING_PROPERTY)
        window.clearProperty(GUARD)


def resolve_info(path):
    return re.sub(r"\$INFO\[([^\[\]]+)\]", lambda token: info(token.group(1)), path)


if __name__ == "__main__":
    run()
