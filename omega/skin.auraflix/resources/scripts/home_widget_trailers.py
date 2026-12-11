"""Play a windowed trailer after the same Home widget item has focus for a while."""
import sys
from time import monotonic

import xbmc
import xbmcgui

from spotlight_trailer import restore_title, trailer_path


ENABLED = "Skin.HasSetting(AuraFlix.WidgetTrailerAutoplay)"
SETTING = "AuraFlix.WidgetTrailerDelay"
ROW = "AuraFlix.WidgetTrailerRow"
ACTIVE = "AuraFlix.WidgetTrailerActive"
REQUEST = "AuraFlix.WidgetTrailerRequest"
SPOTLIGHT_SPACE = "AuraFlix.WidgetTrailerSpotlightSpace"
LOCK = "AuraFlix.WidgetTrailerRunning"
DELAYS = (2, 3, 5, 8, 10, 15)
DEFAULT_DELAY = 5
HOME = 10000
HUB_WINDOWS = (12111, 12112, 12113, 12114, 12118, 13810, 13811, 13812, 13813, 13814, 13820, 13821, 13822, 13823, 13824, 13910, 13920, 14010, 14020)
POLL = 0.15
STARTUP_GRACE = 1.5
FOCUS_GRACE = 0.45


def configured_delay():
    value = xbmc.getInfoLabel(f"Skin.String({SETTING})")
    return int(value) if value.isdecimal() and int(value) in DELAYS else DEFAULT_DELAY


def choose_delay():
    selected = xbmcgui.Dialog().select(
        "Home widget trailer delay", [f"{seconds} s" for seconds in DELAYS],
        preselect=DELAYS.index(configured_delay()),
    )
    if 0 <= selected < len(DELAYS):
        xbmc.executebuiltin(f"Skin.SetString({SETTING},{DELAYS[selected]})")


def focused_row(home, window_id):
    row = home.getProperty(ROW) if window_id == HOME else xbmc.getInfoLabel("System.CurrentControlId")
    if window_id != HOME and (not row.isdecimal() or int(row) < 5000):
        return None
    if row.isdecimal() and xbmc.getCondVisibility(f"Control.HasFocus({row})"):
        return row
    return None


def candidate(window_id, row):
    if row is None or xbmc.getCondVisibility(f"Container({row}).IsUpdating"):
        return None
    path = trailer_path(row)
    return (window_id, row, path) if path else None



class TrailerPlayer(xbmc.Player):
    """Trace playback and layout transitions under the existing widget debug setting."""

    def __init__(self):
        super().__init__()
        self.trace = None
        self.last_state = None

    def trace_request(self, window_id, row, now):
        if not xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
            self.trace = None
            return
        self.trace = (window_id, row, now, now + 24)
        self.last_state = None
        self.sample("request")

    def sample(self, event=None):
        trace = self.trace
        if trace is None:
            return
        window_id, row, started, expires = trace
        now = monotonic()
        if now >= expires:
            self.trace = None
            return
        if not xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
            self.trace = None
            return
        label = xbmc.getInfoLabel
        condition = xbmc.getCondVisibility

        def numeric(value):
            return value if value.isdecimal() else "-"

        def flags(*conditions):
            return "".join(str(int(condition(test))) for test in conditions)

        home = xbmcgui.Window(HOME)
        focus = numeric(label("System.CurrentControlId"))
        container = f"Container({row})"
        state = (
            f"window={xbmcgui.getCurrentWindowId()} dialog={xbmcgui.getCurrentWindowDialogId()} "
            f"focus={focus} row_focus={flags(f'Control.HasFocus({row})')} "
            f"row_items={numeric(label(f'{container}.NumItems'))} "
            f"row_position={numeric(label(f'{container}.Position'))} "
            f"row_visible_updating={flags(f'Control.IsVisible({row})', f'{container}.IsUpdating')} "
            f"request={numeric(home.getProperty(REQUEST))} active={numeric(home.getProperty(ACTIVE))} "
            f"playing_video={int(self.isPlayingVideo())}"
        )
        if window_id == HOME:
            state += (
                f" menu={numeric(label('Container(17002).ListItem.Property(id)'))}"
                f" group_index={numeric(label('Container(330).CurrentItem'))}"
                f" group_visible_focused={flags('Control.IsVisible(330)', 'ControlGroup(330).HasFocus')}"
                f" spacer={flags('Control.IsVisible(30990)')}"
                f" spotlight_tv_movie={flags('Control.IsVisible(1505)', 'Control.IsVisible(1506)')}"
                f" submenu={flags('Control.IsVisible(3001)', 'Control.IsVisible(30222)', 'Control.IsVisible(30223)')}"
                f" bounce_up_down={flags('Control.IsVisible(430)', 'Control.IsVisible(431)')}"
            )
        if event or state != self.last_state:
            self.last_state = state
            xbmc.log(
                f"AuraFlix trailer trace +{now - started:.3f}s row={row} "
                f"{event or 'state'} {state}", xbmc.LOGINFO,
            )

    def wait_for_poll(self, monitor):
        if self.trace is None:
            return monitor.waitForAbort(POLL)
        until = monotonic() + POLL
        while True:
            remaining = until - monotonic()
            if remaining <= 0:
                return False
            if monitor.waitForAbort(min(0.05, remaining)):
                return True
            if monotonic() < until:
                self.sample()

    def playback_event(self, event):
        # Kodi dispatches callbacks separately from the worker. State is sampled by the worker.
        trace = self.trace
        if trace is not None and xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
            now = monotonic()
            if now < trace[3]:
                xbmc.log(
                    f"AuraFlix trailer trace +{now - trace[2]:.3f}s row={trace[1]} callback={event}",
                    xbmc.LOGINFO,
                )

    def onPlayBackStarted(self):
        self.playback_event("playback-started")

    def onAVStarted(self):
        self.playback_event("av-started")

    def onPlayBackError(self):
        self.playback_event("playback-error")

    def onPlayBackStopped(self):
        self.playback_event("playback-stopped")

    def onPlayBackEnded(self):
        self.playback_event("playback-ended")


def watch():
    home = xbmcgui.Window(10000)
    if home.getProperty(LOCK):
        return
    home.setProperty(LOCK, "true")
    monitor = xbmc.Monitor()
    player = TrailerPlayer()
    current = attempted = None
    requested = None
    preview_lost_at = None
    playing_file = None
    focus_lost_at = None
    refresh_until = 0
    restored = False
    exit_after = monotonic() + 1.5
    try:
        while not monitor.abortRequested():
            window_id = xbmcgui.getCurrentWindowId()
            in_scope = (window_id == HOME or window_id in HUB_WINDOWS) and xbmc.getCondVisibility(ENABLED)
            row = focused_row(home, window_id) if in_scope else None
            selected = candidate(window_id, row)
            now = monotonic()
            if in_scope:
                exit_after = now + 1.5
            same_row = requested is not None and (window_id, row) == requested[:2]
            if same_row and xbmc.getCondVisibility(f"Container({row}).IsUpdating"):
                refresh_until = now + 1.5
                restored = False
            if same_row and now < refresh_until and selected not in (None, requested):
                if not restored:
                    restored = True
                    restore_title(row, requested[2])
                # Keep the preview tied to its original card while Kodi settles the selection.
                selected = None

            if row is None:
                if focus_lost_at is None:
                    focus_lost_at = now
            else:
                focus_lost_at = None

            # A directory refresh can temporarily hide the selected item's metadata.
            # Only a new item or an actual focus departure starts a new preview visit.
            if selected is not None and selected != current:
                current = selected
                changed = now
                attempted = None
            elif focus_lost_at is not None and now - focus_lost_at >= 0.75:
                current = attempted = None

            if requested:
                same_window = in_scope and window_id == requested[0]
                matching = same_window and row == requested[1] and selected in (None, requested)
                if matching:
                    preview_lost_at = None
                elif preview_lost_at is None:
                    preview_lost_at = now
                left_preview = not same_window or (
                    preview_lost_at is not None and now >= startup_until
                    and now - preview_lost_at >= FOCUS_GRACE
                )

                if player.isPlayingVideo():
                    try:
                        file_name = player.getPlayingFile()
                    except RuntimeError:
                        # Kodi can report a video before its playing file is available.
                        file_name = None
                    if file_name:
                        if playing_file and file_name != playing_file:
                            requested = playing_file = None
                            home.clearProperty(ACTIVE)
                        elif left_preview:
                            if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                                xbmc.log(f"AuraFlix widget trailer: focus departed (row {requested[1]})", xbmc.LOGDEBUG)
                            player.sample("stop-on-focus-departure")
                            player.stop()
                            requested = playing_file = None
                            home.clearProperty(ACTIVE)
                        elif not playing_file:
                            playing_file = file_name
                            home.setProperty(ACTIVE, requested[1])
                            if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                                xbmc.log(f"AuraFlix widget trailer: video started (row {requested[1]})", xbmc.LOGDEBUG)
                elif playing_file or now >= deadline:
                    player.sample("preview-ended" if playing_file else "startup-timeout")
                    if not playing_file:
                        if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                            xbmc.log(f"AuraFlix widget trailer: start timed out (row {requested[1]})", xbmc.LOGDEBUG)
                    requested = playing_file = None
                    home.clearProperty(ACTIVE)
            if not requested:
                home.clearProperty(REQUEST)
                home.clearProperty(SPOTLIGHT_SPACE)
            if not in_scope and not requested and not playing_file and now >= exit_after:
                break

            if (
                selected and selected != attempted and not requested
                and now - changed >= configured_delay()
                and not player.isPlaying()
                and not home.getProperty("AuraFlix.SpotlightTrailerRequest")
                and not home.getProperty("TrailerPlaying")
                and xbmc.getCondVisibility("System.AddonIsEnabled(plugin.video.imdb.trailers)")
            ):
                attempted = requested = selected
                deadline = now + 18
                startup_until = now + STARTUP_GRACE
                preview_lost_at = None
                refresh_until = 0
                restored = False
                if window_id == HOME:
                    home.setProperty(
                        SPOTLIGHT_SPACE, "yes" if xbmc.getCondVisibility("Control.IsVisible(30990)") else "no"
                    )
                home.setProperty(REQUEST, selected[1])
                player.trace_request(window_id, selected[1], now)
                if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                    xbmc.log(f"AuraFlix widget trailer: requested preview (row {selected[1]})", xbmc.LOGDEBUG)
                xbmc.executebuiltin(f'PlayMedia("{selected[2]}",false,1)')
            player.sample()
            if player.wait_for_poll(monitor):
                break
    except RuntimeError:
        # The video may end between checking playback and reading its filename.
        pass
    finally:
        home.clearProperty(REQUEST)
        home.clearProperty(ACTIVE)
        home.clearProperty(SPOTLIGHT_SPACE)
        home.clearProperty(LOCK)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "delay":
        choose_delay()
    else:
        watch()
