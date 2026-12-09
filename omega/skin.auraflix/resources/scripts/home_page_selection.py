"""Track the displayed Home page independently of the focused shortcut."""
import xbmc
import xbmcgui


MENU = 300
PAGE = 17002
LAST_PAGE = "AuraFlix.HomePage.Name"
RUNNING = "AuraFlix.HomePage.Watching"


def item(index, field):
    return xbmc.getInfoLabel(f"Container({MENU}).ListItemAbsolute({index}).Property({field})")


def number(control, field):
    value = xbmc.getInfoLabel(f"Container({control}).{field}")
    return int(value) if value.isdecimal() else 0


def desired_page(selected, count, previous):
    if item(selected, "keepHomePage").lower() != "true":
        return selected
    first_page = None
    for index in range(count):
        if item(index, "keepHomePage").lower() == "true":
            continue
        if first_page is None:
            first_page = index
        if item(index, "name") == previous:
            return index
    return selected if first_page is None else first_page


def update_page(home):
    count = number(MENU, "NumItems")
    selected = number(MENU, "CurrentItem") - 1
    displayed = number(PAGE, "CurrentItem") - 1
    if count != number(PAGE, "NumItems") or not (0 <= selected < count and 0 <= displayed < count):
        return
    if not item(selected, "name"):
        return
    previous = home.getProperty(LAST_PAGE)
    if (previous and item(selected, "keepHomePage").lower() == "true"
            and item(displayed, "name") == previous
            and item(displayed, "keepHomePage").lower() != "true"):
        return
    target = desired_page(selected, count, previous)
    name = item(target, "name")
    if target != displayed:
        xbmc.executebuiltin(f"Control.Move({PAGE},{target - displayed})", True)
    if name != previous:
        home.setProperty(LAST_PAGE, name)


def watch():
    home = xbmcgui.Window(10000)
    if home.getProperty(RUNNING):
        return
    home.setProperty(RUNNING, "true")
    monitor = xbmc.Monitor()
    try:
        while not monitor.abortRequested():
            if xbmcgui.getCurrentWindowId() != 10000:
                break
            if xbmc.getCondVisibility("Window.IsActive(Home)") and xbmcgui.getCurrentWindowDialogId() == 9999:
                update_page(home)
                background = ""
                for control in (30222, 30223, 3001):
                    if xbmc.getCondVisibility(f"Control.HasFocus({control})"):
                        background = xbmc.getInfoLabel(f"Container({control}).ListItem.Property(backgroundPath)")
                        break
                key = "AuraFlix.HomeSubmenu.Background"
                if home.getProperty(key) != background:
                    if background:
                        home.setProperty(key, background)
                    else:
                        home.clearProperty(key)
            if monitor.waitForAbort(0.05):
                break
    finally:
        home.clearProperty("AuraFlix.HomeSubmenu.Background")
        home.clearProperty(RUNNING)


if __name__ == "__main__":
    watch()
