"""Start the focused Home Spotlight trailer and track its playback."""

import re
import sys
from time import monotonic
import uuid
from urllib.parse import urlencode

import xbmc
import xbmcgui


SESSION = 'AuraFlix.SpotlightTrailerSession'
REQUEST = 'AuraFlix.SpotlightTrailerRequest'
ACTIVE = 'AuraFlix.SpotlightTrailer'
FOCUS_DELAY = 3.0
FOCUS_POLL = 0.1
PLAYBACK_FOCUS_GRACE = 1.5


def trailer_path(container, offset=None):
    item = f'Container({container}).ListItem'
    if offset is not None:
        item = f'Container({container}).ListItemNoWrap({offset})'
    if xbmc.getInfoLabel(f'{item}.DBType') not in {'movie', 'tvshow'}:
        return None
    for field in ('Property(imdb_id)', 'UniqueID(imdb)', 'IMDBNumber'):
        imdb_id = xbmc.getInfoLabel(f'{item}.{field}').strip()
        if re.fullmatch(r'tt[0-9]+', imdb_id):
            season = xbmc.getInfoLabel(f'{item}.Season').strip()
            return 'plugin://plugin.video.imdb.trailers/?' + urlencode({
                'action': 'play_id', 'imdb': imdb_id, 'season': season,
            })
    return None


def restore_title(container, path):
    """Restore the same title by identity after the widget list is refreshed."""
    count = xbmc.getInfoLabel(f'Container({container}).NumItems')
    if not count.isdecimal():
        return False
    # Search outward from the current position. Relative offsets work for
    # both the list and wraplist Spotlight layouts without taking focus.
    for offset in range(1, int(count)):
        for step in (offset, -offset):
            if trailer_path(container, step) == path:
                xbmc.executebuiltin(f'Control.Move({container},{step})')
                if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                    xbmc.log('AuraFlix: restored Spotlight title after widget refresh', xbmc.LOGINFO)
                return True
    return False


def play_trailer(group):
    container = {'505': 1505, '506': 1506}.get(group)
    if container is None:
        return
    ready = (
        'Window.IsActive(Home) + !Skin.HasSetting(DisableSpotlightAutoplay) '
        '+ [Control.HasFocus(%s1) | Control.HasFocus(%s2)]' % (group, group)
    )
    home = xbmcgui.Window(10000)
    monitor = xbmc.Monitor()
    for _ in range(20):
        if not xbmc.getCondVisibility(ready):
            return
        previous = home.getProperty(SESSION)
        if not previous:
            break
        if previous.startswith(group + ':') or monitor.waitForAbort(FOCUS_POLL):
            return
    else:
        return

    token = group + ':' + uuid.uuid4().hex
    home.setProperty(SESSION, token)
    attempted = None
    candidate = None
    focused_since = monotonic()
    try:
        while xbmc.getCondVisibility(ready):
            path = trailer_path(container)
            if path != candidate:
                candidate = path
                focused_since = monotonic()
            if path is None:
                attempted = None
            elif path != attempted:
                home.setProperty(REQUEST, token)
                if monotonic() - focused_since >= FOCUS_DELAY:
                    attempted = path
                    try:
                        if play_preview(path, container, ready, home, monitor, token) is False:
                            return
                    finally:
                        for key in (ACTIVE, REQUEST):
                            if home.getProperty(key) == token:
                                home.clearProperty(key)
            if (path is None or path == attempted) and home.getProperty(REQUEST) == token:
                home.clearProperty(REQUEST)
            if monitor.waitForAbort(FOCUS_POLL):
                return
    finally:
        for key in (ACTIVE, REQUEST, SESSION):
            if home.getProperty(key) == token:
                home.clearProperty(key)


def play_preview(path, container, ready, home, monitor, token):
    player = xbmc.Player()
    try:
        if player.isPlaying():
            player.stop()
            for _ in range(30):
                if not player.isPlaying():
                    break
                if monitor.waitForAbort(FOCUS_POLL):
                    return
            else:
                return
        if not xbmc.getCondVisibility(ready) or trailer_path(container) != path:
            return

        xbmc.executebuiltin('PlayMedia("%s",false,1)' % path)
        for _ in range(120):
            if monitor.waitForAbort(0.25):
                return
            if player.isPlayingVideo():
                break
        else:
            return

        trailer_file = player.getPlayingFile()
        home.setProperty(ACTIVE, token)
        focus_lost_at = None
        selection_lost_at = None
        restore_attempted = False
        was_updating = False
        while player.isPlayingVideo() and player.getPlayingFile() == trailer_file:
            if xbmc.getCondVisibility(ready):
                focus_lost_at = None
                current_path = trailer_path(container)
                updating = xbmc.getCondVisibility(f'Container({container}).IsUpdating')
                if current_path == path:
                    selection_lost_at = None
                    restore_attempted = False
                elif updating:
                    # Wait for the directory result before searching its items.
                    selection_lost_at = None
                    restore_attempted = False
                else:
                    if selection_lost_at is None or was_updating:
                        selection_lost_at = monotonic()
                    if current_path and not restore_attempted:
                        restore_attempted = True
                        restore_title(container, path)
                    if monotonic() - selection_lost_at >= PLAYBACK_FOCUS_GRACE:
                        if xbmc.getCondVisibility("Skin.HasSetting(LogHomeWidgets)"):
                            xbmc.log('AuraFlix: Spotlight title unavailable after widget refresh', xbmc.LOGINFO)
                        player.stop()
                        return False
                was_updating = updating
            elif focus_lost_at is None:
                focus_lost_at = monotonic()
            elif monotonic() - focus_lost_at >= PLAYBACK_FOCUS_GRACE:
                player.stop()
                break
            if monitor.waitForAbort(0.25):
                return
    except RuntimeError:
        # Playback can end between Kodi's player state and file queries.
        return


if __name__ == '__main__' and len(sys.argv) == 2:
    play_trailer(sys.argv[1])
