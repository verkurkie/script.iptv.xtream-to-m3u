import xbmc
import xbmcaddon
import xbmcgui
import sys

from resources.utils.cron_utils import manage_job
from resources.utils.common import log, check_selected, get_setting
from resources.utils.system_check import system_check
from resources.utils.setup import first_setup
from resources.utils.m3u_utils import make_playlist
from resources.utils.pvr_utils import (
    reset_pvr,
    setup_pvr,
    sync_to_pvr,
    select_pvr_instance,
    config_pvr_client
)
from resources.utils.xtream_utils import select_categories
from resources.utils.provider_utils import test_provider, get_iptv_data

# Initialize the addon object
ADDON = xbmcaddon.Addon()

def select_pvr_instance_action():
    current_instance_id = get_setting("pvr_instance_id", prefer="addon")
    categories_selected = bool(
        (get_setting("user_categories_ids", prefer="addon") or "").strip()
    )
    selected = select_pvr_instance(sync=False)
    if not selected:
        return

    instance_changed = str(selected["id"]) != current_instance_id
    if categories_selected:
        if instance_changed:
            sync_to_pvr()
        return

    live_categories, live_streams = get_iptv_data(force=True)
    if not live_categories or not live_streams:
        return

    category_selection = select_categories(update_pvr=False)
    if category_selection and category_selection[1] and category_selection[0]:
        sync_to_pvr()


def main():
    log(f"{"="*80}")
    log(f"XTREAM-TO-M3U - SCRIPT STARTED - args: [{str(sys.argv)}]")
    log(f"{"="*80}")

    # Parse arguments into a dictionary
    # Supports "RunScript(script.id, action=name, param=value)"
    params = {}
    for i, arg in enumerate(sys.argv[1:]):
        if "=" in arg:
            key, value = arg.split("=", 1)
            params[key.lower()] = value
        else:
            # First positional argument is treated as the action if not provided via action=
            if i == 0 and "action" not in params:
                params["action"] = arg

    action = params.get("action")
    old_cron = ADDON.getSettingString("auto_refresh")

    host = get_setting("xtream_host", prefer="addon")
    setup_required = not (
        host
        and get_setting("xtream_port", prefer="addon")
        and get_setting("username", prefer="addon")
        and get_setting("password", prefer="addon")
    )

    log(f"Current Xtream host: {host} - setup required: {setup_required}")

    setup_required = setup_required or not get_setting("pvr_instance_id", prefer="addon")

    settings_were_open = (
        setup_required or action == "select_pvr_instance"
    ) and xbmcgui.getCurrentWindowId() == 10140

    if settings_were_open:
        # Close the stale settings snapshot before setup writes new values.
        xbmc.executebuiltin("SendClick(10140, 28)")
        xbmc.sleep(400)


    if setup_required:
        action = 'first_setup'

    # Mapping actions to their corresponding functions
    actions = {
        "auto_refresh": lambda: sync_to_pvr(cron=True),
        "system_checks": system_check,
        "select_categories": select_categories,
        "setup_pvr": setup_pvr,
        "get_iptv_data": lambda: get_iptv_data(force=True),
        "reset_pvr": lambda: reset_pvr(),
        "select_pvr_instance": select_pvr_instance_action,
        "make_playlist": lambda: make_playlist(silent=False),
        "sync_to_pvr": sync_to_pvr,
        "group_manager": lambda: (check_selected() and xbmc.executebuiltin("ActivateWindow(10603)")),
        "config_pvr_client": config_pvr_client,
    }

    # Execute the action if it exists, otherwise open settings
    if action == "first_setup":
        first_setup_result = first_setup(include_categories=True)
        if not first_setup_result:
            if settings_were_open:
                ADDON.openSettings()
            return
    elif action == "test_provider":
        xbmc.sleep(400)
        win = xbmcgui.Window(xbmcgui.getCurrentWindowId())
        host = win.getProperty('xtream_host')
        log(f"==================>    XTREAM-TO-M3U - Settings window opened. Current host property: {host}")

        test_provider(use_settings_dialog=True)
    else:
        log(f"Running provider test ...")
        result = test_provider(silent=True)
        message = None
        if result.get("error_type") == "expired":
            message = "The IPTV provider account is expired or disabled."
        elif result.get("status") == "error":
            message = result.get(
                "message",
                "The provider could not be verified. Check your credentials, network, or provider status.",
            )
            message = f"Could not verify the IPTV provider: {message}"

        if message:
            log(f"{message}", xbmc.LOGERROR)
            xbmcgui.Dialog().ok("IPTV Provider Unavailable", message)
            return

        if action in actions:
            actions[action]()
        else:
            # Default behavior: open settings if no specific action
            log("XTREAM-TO-M3U - No specific action provided, opening settings.")
            ADDON.openSettings()

    # Final actions go here
    new_cron = ADDON.getSettingString("auto_refresh")
    if old_cron != new_cron:
        # Cron value has changed - update the cron job!
        manage_job(new_cron)

    return

if __name__ == "__main__":
    main()
