"""Open Skin Shortcuts with an action-only picker for DiggzFlix."""
import json
from pathlib import Path
import sys
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs


ADDON_ID = "script.skinshortcuts"
ACTION_TITLE = "Choose action"
LIST_HUB_SETTINGS = {
    "x1101": "EnableAuraMovie1",
    "x1103": "EnableAuraTV1",
    "x1105": "EnableAuraMy1",
    "x1106": "EnableAuraMy2",
    "x1107": "EnableAuraMy3",
}
SHORTCUT_LISTS = {"x1110", "x1111", "x1112", "x1113"}


def is_shortcut_list(menu):
    setting = LIST_HUB_SETTINGS.get(menu)
    return menu in SHORTCUT_LISTS or bool(
        setting and not xbmc.getCondVisibility(f"Skin.HasSetting({setting})")
    )


def action_for_path(path, target, target_map):
    """Open the chosen folder in the window supplied by the widget picker."""
    if not path or path.lower() == "noop":
        return None
    window = target_map.get(target.lower(), "videos")
    if window in ("tv", "radio"):
        window = "tvchannels" if window == "tv" else "radiochannels"
    quoted = json.dumps(path, ensure_ascii=False)
    return f"ActivateWindow({window},{quoted},return)"


def preset_key(slot, field):
    return f"Auraflix.PresetPath{slot}.{field}"


def preset_value(slot, field):
    return xbmc.getInfoLabel(f"Skin.String({preset_key(slot, field)})")


def write_preset_value(slot, field, value):
    key = preset_key(slot, field)
    if value:
        quoted = json.dumps(value, ensure_ascii=False)
        xbmc.executebuiltin(f"Skin.SetString({key},{quoted})", True)
    else:
        xbmc.executebuiltin(f"Skin.Reset({key})", True)


def with_presets(base, shortcuts):
    class PresetPicker(base):
        def _preset_group(self, *, widget):
            entries = []
            for slot in range(1, 5):
                path = preset_value(slot, "path")
                if not path:
                    continue
                label = preset_value(slot, "label") or f"Preset Path {slot}"
                target = preset_value(slot, "target") or "videos"
                fields = dict(name=f"auraflix-preset-{slot}", label=label, path=path)
                if widget:
                    entry = shortcuts.Widget(
                        **fields, target=target, type=preset_value(slot, "type"), browse=True,
                    )
                else:
                    entry = shortcuts.Shortcut(**fields, browse=target)
                entries.append(entry)
            if not entries:
                return []
            group = shortcuts.WidgetGroup if widget else shortcuts.ShortcutGroup
            return [group(name="auraflix-preset-paths", label="Preset Paths", items=entries)]

        def _pick_widget_from_groups(self, items, item_props, slot="", title=""):
            return super()._pick_widget_from_groups(
                [*self._preset_group(widget=True), *items], item_props, slot, title,
            )

        def _pick_shortcut(self, groups, item_props):
            return super()._pick_shortcut(
                [*self._preset_group(widget=False), *groups], item_props,
            )

    return PresetPicker


def configure_preset(slot, picker, widgets, resolve_label, browse_provider):
    if not 1 <= slot <= 4:
        return
    title = f"Preset Path {slot}"
    if preset_value(slot, "path"):
        action = xbmcgui.Dialog().select(title, ["Change starting folder", "Clear preset"])
        if action == 1:
            for field in ("path", "label", "target", "type"):
                write_preset_value(slot, field, "")
            return
        if action != 0:
            return

    result = picker._pick_widget_from_groups(
        widgets.groupings, {}, title=f"{title}: browse to a folder and use this path",
    )
    if not result or not result.path or result.path.lower() == "noop" or result.type == "custom":
        return
    xbmc.executebuiltin("ActivateWindow(busydialognocancel)")
    try:
        is_folder = browse_provider.list_directory(result.path, include_art=False) is not None
    finally:
        xbmc.executebuiltin("Dialog.Close(busydialognocancel)")
    if not is_folder:
        xbmcgui.Dialog().ok(title, "Choose a browseable folder using Use this path.")
        return

    current_label = preset_value(slot, "label")
    label = current_label or resolve_label(result.label) or title
    keyboard = xbmc.Keyboard(label, f"Name {title}")
    keyboard.doModal()
    if keyboard.isConfirmed():
        label = keyboard.getText().strip() or label
    for field, value in (("label", label), ("target", result.target), ("type", result.type), ("path", result.path)):
        write_preset_value(slot, field, value)


def with_action_picker(base, shortcuts):
    class ActionPickerDialog(with_presets(base, shortcuts)):
        def _add_item(self):
            if not is_shortcut_list(self.menu_id):
                return super()._add_item()
            if not self.manager:
                return

            groups = shortcuts.load_groupings(Path(self.shortcuts_path) / "menus.xml", self.menu_id)
            selected = self._get_selected_item()
            item_props = self._get_item_properties(selected) if selected else {}
            picked = self._pick_shortcut(groups, item_props)
            if not picked:
                return

            item = shortcuts.MenuItem(
                name=self._make_unique_item_name(picked.name or "shortcut"),
                label=picked.label,
                icon=picked.icon or "DefaultShortcut.png",
                visible=picked.item_visible,
            )
            if picked.source_media:
                action = self._source_playlist_action(picked, item)
                actions = [shortcuts.Action(action=action)] if action else None
            else:
                actions = self._get_shortcut_actions(picked)
            if not actions:
                return

            item.actions = [shortcuts.Action(action=a.action, condition=a.condition) for a in actions]
            template = self.manager.config.get_default_menu(picked.name) if picked.name else None
            if template and template.is_submenu:
                item.submenu = picked.name

            index = self._get_selected_index()
            if self.manager.add_item(self.menu_id, after_index=index, item=item):
                self._rebuild_list(focus_index=max(0, index + 1))

        def _set_action(self):
            item = self._get_selected_item()
            if item is None or self.manager is None:
                return
            selected = xbmcgui.Dialog().select(
                ACTION_TITLE,
                ["Browse widget sources", "Choose shortcut", "Enter custom action"],
            )
            if selected == 2:
                super()._set_action()
                return
            if selected not in (0, 1):
                return

            if item.protection and item.protection.protects_action():
                heading = shortcuts.resolve_label(item.protection.heading) or shortcuts.LANGUAGE(32132)
                label = shortcuts.resolve_label(item.label)
                message = shortcuts.resolve_label(item.protection.message) or shortcuts.LANGUAGE(32176) % label
                if not xbmcgui.Dialog().yesno(heading, message):
                    return

            item_props = self._get_item_properties(item)
            folder = Path(self.shortcuts_path)
            if selected == 0:
                config = shortcuts.load_widgets(folder / "widgets.xml")
                widget = self._pick_widget_from_groups(
                    config.groupings, item_props, title=ACTION_TITLE,
                )
                if widget is None or (widget and widget.type == "custom"):
                    return
                if widget is False:
                    action = "noop"
                else:
                    path = widget.path.replace("{menuitem}", item.name)
                    action = action_for_path(path, widget.target, shortcuts.TARGET_MAP)
                actions = [shortcuts.Action(action=action)] if action else None
            else:
                groups = shortcuts.load_groupings(folder / "menus.xml", self.menu_id)
                picked = self._pick_shortcut(groups, item_props)
                if not picked:
                    return
                if picked.source_media:
                    action = self._source_playlist_action(picked, item)
                    actions = [shortcuts.Action(action=action)] if action else None
                else:
                    actions = self._get_shortcut_actions(picked)

            if actions and self.manager.set_action(self.menu_id, item.name, actions):
                item.actions = actions
                self._refresh_selected_item()

    return ActionPickerDialog


def main(menu="mainmenu", *parameters):
    native_addon = xbmcaddon.Addon
    addon = native_addon(ADDON_ID)
    lib = str(Path(xbmcvfs.translatePath(addon.getAddonInfo("path"))) / "resources" / "lib")
    sys.path.insert(0, lib)
    # A script launched from the skin has no Skin Shortcuts add-on context.
    # Supply that context for implicit lookups within this invocation.
    xbmcaddon.Addon = lambda addon_id=None: native_addon(addon_id or ADDON_ID)
    try:
        try:
            from types import SimpleNamespace

            from skinshortcuts import dialog, entry, skinstring
            from skinshortcuts.constants import TARGET_MAP
            from skinshortcuts.dialog.pickers import get_browse_provider
            from skinshortcuts.loaders.menu import load_groupings, load_menus
            from skinshortcuts.loaders.widget import load_widgets
            from skinshortcuts.localize import LANGUAGE, resolve_label
            from skinshortcuts.models.menu import Action, MenuItem, Shortcut, ShortcutGroup
            from skinshortcuts.models.widget import Widget, WidgetGroup
        except (ImportError, AttributeError):
            if menu == "preset":
                xbmcgui.Dialog().ok("Preset Paths", "Update Skin Shortcuts to configure a preset.")
                return
            args = urlencode({"type": "manage", "menu": menu}) if menu != "skinstring" else "&".join(("type=skinstring", *parameters))
            xbmc.executebuiltin(f"RunScript({ADDON_ID},{args})")
            return

        base = dialog.ManagementDialog
        helpers = SimpleNamespace(
            Action=Action, TARGET_MAP=TARGET_MAP, LANGUAGE=LANGUAGE,
            load_groupings=load_groupings, load_widgets=load_widgets,
            resolve_label=resolve_label, MenuItem=MenuItem, Shortcut=Shortcut, ShortcutGroup=ShortcutGroup,
            Widget=Widget, WidgetGroup=WidgetGroup,
        )
        if menu == "preset":
            folder = Path(xbmcvfs.translatePath("special://skin/shortcuts/"))
            if len(parameters) == 1 and parameters[0] in ("1", "2", "3", "4"):
                menus = load_menus(folder / "menus.xml")
                picker = skinstring._StandalonePicker(str(folder), menus.icon_overrides)
                configure_preset(
                    int(parameters[0]), picker, load_widgets(folder / "widgets.xml"),
                    resolve_label, get_browse_provider(),
                )
            return

        standalone = skinstring._StandalonePicker
        dialog.ManagementDialog = with_action_picker(base, helpers)
        skinstring._StandalonePicker = with_presets(standalone, helpers)
        argv = sys.argv[:]
        try:
            sys.argv[1:] = ["type=manage", f"menu={menu}"] if menu != "skinstring" else ["type=skinstring", *parameters]
            entry.main()
        finally:
            sys.argv[:] = argv
            dialog.ManagementDialog = base
            skinstring._StandalonePicker = standalone
    finally:
        xbmcaddon.Addon = native_addon
        sys.path.remove(lib)


if __name__ == "__main__":
    main(*sys.argv[1:])
