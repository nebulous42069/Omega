"""Publish the on-screen keyboard draft after a short typing pause."""
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from time import monotonic
from urllib.parse import quote

import xbmc
import xbmcgui


def result_rows():
    """Read the list control IDs from the active skin's generated Search Lists."""
    path = Path(__file__).resolve().parents[2] / "1080i" / "script-skinshortcuts-includes.xml"
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as error:
        xbmc.log(f"[AuraFlix Search] Unable to read result row IDs: {error}", xbmc.LOGWARNING)
        return set()
    rows = root.findall("./include[@name='skinshortcuts-template-searchlist']/include[@content='Widget']")
    ids = (row.find("./param[@name='id']") for row in rows)
    return {int(param.get("value")) for param in ids
            if param is not None and param.get("value", "").isdecimal()}


def watch():
    window = xbmcgui.Window(xbmcgui.getCurrentWindowId())
    prefix = "AuraFlix.LiveSearch."
    lock = prefix + "Running"
    if window.getProperty(lock):
        return

    monitor = xbmc.Monitor()
    draft_label = "Skin.String(osdCustomSearchTerm)"
    field = window.getControl(1008)
    skin_text = xbmc.getInfoLabel(draft_label)
    # Kodi retains the native edit buffer independently of the skin string.
    field.setText(skin_text)
    field_text = draft = skin_text
    published = draft.strip()
    window.clearProperty(prefix + "Submit")
    changed = monotonic()
    window.setProperty(lock, "true")
    try:
        row_ids = result_rows()
        pending_rows = set(row_ids)
        while xbmc.getCondVisibility("Window.IsActive(1138)") and not monitor.abortRequested():
            text = xbmc.getInfoLabel(draft_label)
            typed = field.getText()
            if text != skin_text:
                # The on-screen keys and suggestions edit the existing skin string.
                field.setText(text)
                field_text = text
                skin_text = text
            elif typed != field_text:
                # Kodi's edit control handles physical typing, paste and deletion.
                text = typed
                field_text = typed
                skin_text = typed
                if typed:
                    value = json.dumps(typed, ensure_ascii=False)
                    xbmc.executebuiltin(f"Skin.SetString(osdCustomSearchTerm,{value})", True)
                else:
                    xbmc.executebuiltin("Skin.Reset(osdCustomSearchTerm)", True)
            if text != draft:
                draft = text
                changed = monotonic()
            query = draft.strip()
            submitted = bool(window.getProperty(prefix + "Submit"))
            if submitted:
                window.clearProperty(prefix + "Submit")
            if submitted or (query != published and (not query or monotonic() - changed >= 0.5)):
                # A manual search may submit one character and record the query in history.
                window.setProperty(prefix + "Confirmed", "true" if submitted else "")
                window.setProperty(prefix + "Query", quote(query, safe="") if submitted or len(query) >= 2 else "")
                window.setProperty(prefix + "Active", "true")
                if query != published:
                    pending_rows = set(row_ids)
                published = query

            # Selecting an item in an empty list is ignored. Wait for each
            # provider to have results, without moving keyboard focus.
            for row_id in tuple(pending_rows):
                if xbmc.getCondVisibility(
                    f"Integer.IsGreater(Container({row_id}).NumItems,0) + !Container({row_id}).IsUpdating"
                ):
                    try:
                        window.getControl(row_id).selectItem(0)
                    except RuntimeError:
                        pass  # A provider control may be omitted by the skin.
                    pending_rows.remove(row_id)
            if monitor.waitForAbort(0.1):
                break
    finally:
        window.clearProperty(prefix + "Submit")
        window.clearProperty(prefix + "Confirmed")
        window.clearProperty(prefix + "Query")
        window.clearProperty(prefix + "Active")
        window.clearProperty(lock)


if __name__ == "__main__":
    watch()
