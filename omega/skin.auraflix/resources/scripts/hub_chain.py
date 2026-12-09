"""Navigate the hub chain selected by the Home item that opened it."""
import json
import sys
from time import monotonic

import xbmc
import xbmcgui


PREFIX = "AuraFlix.HubChain."
HUBS = {
    "MovieNetflixHub": 3820,
    "TVNetflixHub": 3810,
    "MovieAuraHub": 3920,
    "TVAuraHub": 3910,
    "Movie Genres Hub": 4010,
    "TV Genres Hub": 4020,
    "TV Networks Hub": 2118,
    "Movie Categories Hub": 2112,
    "TV Categories Hub": 2114,
    **{f"Movie Netflix {slot}": 3819 + slot for slot in range(2, 6)},
    **{f"TV Netflix {slot}": 3809 + slot for slot in range(2, 6)},
}
CATEGORY_WINDOWS = {2112, 2114, 2118, 4010, 4020}
CATEGORY_FOCUS_DELAY = 3.0


def configured_route():
    properties = ["widgethubscrollselect"]
    properties.extend(f"widgethubscrollselect{slot}" for slot in range(2, 6))
    route = []
    for prop in properties:
        value = xbmc.getInfoLabel(f"Container(17002).ListItem.Property({prop})")
        hub = HUBS.get(value)
        if hub and hub not in route:
            route.append(hub)
    return route


def publish(home, route, index, return_rows):
    home.setProperty(PREFIX + "Route", json.dumps([route, index, return_rows]))
    home.setProperty(PREFIX + "Current", str(route[index]))
    next_hub = str(route[index + 1]) if index + 1 < len(route) else ""
    home.setProperty(PREFIX + "Next", next_hub)


def load(home, window_id):
    if home.getProperty(PREFIX + "Current") != str(window_id):
        return None
    try:
        route, index, rows = json.loads(home.getProperty(PREFIX + "Route"))
    except ValueError:
        return None
    if not 0 <= index < len(route) or route[index] != window_id:
        return None
    return route, index, rows


def start(home):
    if not xbmc.getCondVisibility("Window.IsActive(Home)"):
        return
    route = configured_route()
    if route:
        publish(home, route, 0, {})
        prepare_focus(home, route[0], 5055 if route[0] in CATEGORY_WINDOWS else 0, entering=True)
        xbmc.executebuiltin(f"ActivateWindow({route[0]})")


def prepare_focus(home, window_id, row, entering=False):
    home.setProperty(PREFIX + "DelayCategoryFocus", "true" if entering and row == 5055 else "")
    home.setProperty(PREFIX + "RestoreWindow", str(window_id) if row else "")
    home.setProperty(PREFIX + "RestoreRow", str(row) if row else "")


def restore_focus(home, window_id):
    if home.getProperty(PREFIX + "RestoreWindow") != str(window_id):
        return
    row = home.getProperty(PREFIX + "RestoreRow")
    if not row.isdecimal():
        return
    monitor = xbmc.Monitor()
    delay = home.getProperty(PREFIX + "DelayCategoryFocus") == "true"
    sidebar_since = None
    sidebar_item = None
    for _ in range(32):
        if (home.getProperty(PREFIX + "Current") != str(window_id)
                or home.getProperty(PREFIX + "RestoreWindow") != str(window_id)):
            return
        ready = (
            xbmc.getCondVisibility("Integer.IsGreater(Container(5055).NumItems,0)")
            if row == "5055" else xbmc.getCondVisibility(f"Control.IsVisible({row})")
        )
        active = xbmc.getCondVisibility(f"Window.IsActive({window_id})")
        if delay and active:
            in_sidebar = xbmc.getCondVisibility("Control.HasFocus(505)")
            if in_sidebar:
                item = xbmc.getInfoLabel("Container(505).CurrentItem")
                if sidebar_since is None:
                    sidebar_since = monotonic()
                    sidebar_item = item
                elif item and sidebar_item and item != sidebar_item:
                    break
                ready = ready and monotonic() - sidebar_since >= CATEGORY_FOCUS_DELAY
            else:
                break
        elif delay and sidebar_since is not None:
            break
        if ready and active:
            xbmc.executebuiltin(f"SetFocus({row})")
            break
        if monitor.waitForAbort(0.25):
            break
    if (home.getProperty(PREFIX + "Current") == str(window_id)
            and home.getProperty(PREFIX + "RestoreWindow") == str(window_id)):
        prepare_focus(home, window_id, 0)


def move(home, window_id, direction):
    if not xbmc.getCondVisibility(f"Window.IsActive({window_id})"):
        return
    state = load(home, window_id)
    if state is None:
        return
    route, index, rows = state
    if direction == "up" and index == 0:
        home.setProperty("AuraFlix.HubReturnPending", "true")
        home.clearProperty(PREFIX + "Current")
        xbmc.executebuiltin("ActivateWindow(Home)")
        return
    if direction == "down":
        if index + 1 >= len(route):
            return
        active_window = xbmcgui.Window(xbmcgui.getCurrentWindowId())
        try:
            rows[str(index)] = active_window.getFocusId()
        except RuntimeError:
            rows[str(index)] = 5055
        index += 1
        row = 5055 if route[index] in CATEGORY_WINDOWS else 0
    else:
        index -= 1
        row = rows.get(str(index), 5055)
    target = route[index]
    publish(home, route, index, rows)
    prepare_focus(home, target, row, entering=direction == "down")
    xbmc.executebuiltin(f"ReplaceWindow({target})")


if __name__ == "__main__":
    home_window = xbmcgui.Window(10000)
    action = sys.argv[1]
    if action == "start":
        start(home_window)
    elif action == "restore":
        restore_focus(home_window, int(sys.argv[2]))
    elif action in ("up", "down"):
        move(home_window, int(sys.argv[2]), action)
