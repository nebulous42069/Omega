"""Load a Movie or TV hub's selected row before its background rows."""
from time import monotonic
import sys
import xml.etree.ElementTree as ET

import xbmc
import xbmcgui

from home_widget_loading import (
    POLL, PRIMING_PREFIX, PROPERTY_PREFIX, check_priming, info, resolve_info,
    set_path, widget_rows,
)


WARMUP_CONTROL = 17992
WARMUP_PATH = "AuraFlix.HubWarmupPath"
GUARD = "AuraFlix.HubWidgetLoading"
ROW_TIMEOUT = 12
FOCUS_SETTLE = 0.4
ROW_TYPES = {"Widget", "Widget_AuraHub", "Widget_Netflixhub"}


def updating(control):
    return xbmc.getCondVisibility(f"Container({control}).IsUpdating")


def read_rows(template, mode):
    rows = {}
    for row in widget_rows("skinshortcuts-template-" + template, ROW_TYPES):
        control = row.get("id", "")
        key = row.get("hubMenuIndex", "") if mode == "category" else control
        path = row.get("widgetContent", "")
        if key.isdecimal() and control.isdecimal() and path and row.get("deferWidgetPath") == "true":
            rows[key] = (control, path, row.get("label") or key)
    return rows


def selected_row(window_id, mode, rows):
    if mode == "category":
        return info("Container(505).ListItem.Property(id)")
    focused = next((key for key in rows if xbmc.getCondVisibility(f"Control.HasFocus({key})")), "")
    if focused:
        return focused
    restore_window = info("Window(Home).Property(AuraFlix.HubChain.RestoreWindow)")
    if restore_window == str(window_id - 10000):
        restored = info("Window(Home).Property(AuraFlix.HubChain.RestoreRow)")
        if restored in rows:
            return restored
    return next(iter(rows))


def run(window_id, template, mode):
    if xbmcgui.getCurrentWindowId() != window_id:
        return
    monitor = xbmc.Monitor()
    window = xbmcgui.Window(window_id)
    if window.getProperty(GUARD):
        return
    window.setProperty(GUARD, "true")
    priming = {}
    bound = set()
    loaded = set()
    warmed = set()
    try:
        try:
            rows = read_rows(template, mode)
        except (OSError, RuntimeError, ET.ParseError) as exc:
            xbmc.log(f"AuraFlix {template}: cannot read widget rows: {exc}", xbmc.LOGERROR)
            return
        if not rows:
            return
        current = ""
        changed_at = monotonic()
        work = None

        def bind(key, path, selected):
            control, _, label = rows[key]
            stage = "loading selected row" if selected else "loading next row"
            if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                xbmc.log(f"AuraFlix {template}: {stage} {control} ({label})", xbmc.LOGINFO)
            set_path(window, control, path, "", priming)
            bound.add(control)

        while xbmcgui.getCurrentWindowId() == window_id and not monitor.waitForAbort(POLL):
            if xbmcgui.getCurrentWindowDialogId() != 9999:
                continue
            now = monotonic()
            selected = selected_row(window_id, mode, rows)
            if selected != current:
                current = selected
                changed_at = now
                if work and work[0] == "warm":
                    window.clearProperty(WARMUP_PATH)
                    work = None
            if not selected or now - changed_at < FOCUS_SETTLE:
                continue
            check_priming(window, priming)

            if current in rows:
                control, source, _ = rows[current]
                path = resolve_info(source)
                if path and path != window.getProperty(PROPERTY_PREFIX + control):
                    window.clearProperty(WARMUP_PATH)
                    bind(current, path, selected=True)
                    work = ("load", control, path, now)
                    continue

            if work:
                kind, control, path, started = work
                if now - started < FOCUS_SETTLE:
                    continue
                if (control in priming or updating(control)) and now - started < ROW_TIMEOUT:
                    continue
                if kind == "warm":
                    window.clearProperty(WARMUP_PATH)
                    warmed.add(path)
                else:
                    loaded.add(control)
                    warmed.add(path)
                work = None
                continue

            for key, (control, source, label) in rows.items():
                path = resolve_info(source)
                if not path:
                    continue
                if mode == "category":
                    if key == current or path in warmed:
                        continue
                    if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                        xbmc.log(f"AuraFlix {template}: warming row {control} ({label})", xbmc.LOGINFO)
                    window.setProperty(WARMUP_PATH, path)
                    work = ("warm", WARMUP_CONTROL, path, now)
                else:
                    if control in loaded or control in bound:
                        continue
                    bind(key, path, selected=False)
                    work = ("load", control, path, now)
                break
    finally:
        window.clearProperty(WARMUP_PATH)
        for control in bound:
            window.clearProperty(PROPERTY_PREFIX + control)
            window.clearProperty(PRIMING_PREFIX + control)
        window.clearProperty(GUARD)


if __name__ == "__main__":
    run(int(sys.argv[1]), sys.argv[2], sys.argv[3])
