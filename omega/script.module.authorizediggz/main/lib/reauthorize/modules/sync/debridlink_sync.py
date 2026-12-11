from reauthorize.modules import control, sync_support
from reauthorize.modules.sync import salts_sync


class Auth:
    def debridlink_auth(self):
        if not control.wiping() and sync_support.installed('plugin.video.seren'):
            sync_support.warning('plugin.video.seren', 'sign in inside Seren; this receiver requires its own renewable Debrid-Link grant')
        return salts_sync.send('debridlink')
