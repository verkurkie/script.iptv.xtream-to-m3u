import xbmc
import xbmcgui
from urllib.parse import urlparse

from .common import log, get_setting, set_setting
from .provider_utils import test_provider, get_iptv_data
from .pvr_utils import select_pvr_instance, sync_to_pvr
from .xtream_utils import select_categories


def port_check(port):
    return port and port.isdigit() and int(port) >= 1 and int(port) <= 65535


def host_check(host):
    if not host:
        return False
    parsed_url = urlparse(host)
    return parsed_url.scheme in ("http", "https") and bool(parsed_url.netloc)


def setup_provider(host, port, user, password):
    dialog = xbmcgui.Dialog()

    host = dialog.input(
        "Enter Xtream host", defaultt=host or "", type=xbmcgui.INPUT_ALPHANUM
    )
    host = (host or "").strip()
    if host:
        host = host.rstrip("/")
    set_setting("xtream_host", host)

    port = dialog.input(
        "Enter Xtream port", defaultt=port or "80", type=xbmcgui.INPUT_NUMERIC
    )
    set_setting("xtream_port", port)

    user = dialog.input(
        "Enter Xtream username", defaultt=user or "", type=xbmcgui.INPUT_ALPHANUM
    )
    set_setting("username", user)

    password = dialog.input(
        "Enter Xtream password",
        defaultt=password or "",
        type=xbmcgui.INPUT_ALPHANUM,
        option=xbmcgui.ALPHANUM_HIDE_INPUT,
    )
    set_setting("password", password)

    host_valid = host_check(host)
    port_valid = port_check(port)
    username_provided = bool(user)
    password_provided = bool(password)
    log(
        "[setup_provider] input status: "
        f"host_valid={host_valid}, port_valid={port_valid}, "
        f"username_provided={username_provided}, "
        f"password_provided={password_provided}"
    )

    if (
        not host_valid
        or not port_valid
        or not username_provided
        or not password_provided
    ):
        set_setting("xtream_host", "")
        set_setting("xtream_port", "")
        set_setting("username", "")
        set_setting("password", "")
        return False

    # Test the IPTV provider
    provider_info = test_provider()

    if (
        not provider_info
        or provider_info.get("status") == "error"
        or not provider_info.get("user_info", None)
    ):
        set_setting("xtream_host", "")
        set_setting("xtream_port", "")
        set_setting("username", "")
        set_setting("password", "")
        return False

    return True


def first_setup(first_try=True, force_sync=False, include_categories=True):
    """
    Collect any missing provider, PVR instance, or category settings, then sync the PVR.
    """
    # Only get values that are already in the user's addon data
    host = get_setting("xtream_host", prefer="addon") or None
    port = get_setting("xtream_port", prefer="addon") or None
    user = get_setting("username", prefer="addon") or None
    password = get_setting("password", prefer="addon") or None
    pvr_instance_id = get_setting("pvr_instance_id", prefer="addon") or None
    needs_provider = not (host and port and user and password)
    needs_pvr_instance = not pvr_instance_id
    needs_categories = include_categories and not (
        get_setting("user_categories_ids", prefer="addon") or ""
    ).strip()

    if not (needs_provider or needs_pvr_instance or needs_categories or force_sync):
        return True

    log("Starting first-time setup...")
    if first_try:
        xbmcgui.Dialog().ok(
            "First-time Setup",
            "Please provide the requested info in the next few steps.",
        )

    result = True
    result_msg = ""
    provider_updated = False

    if needs_provider:
        if setup_provider(host, port, user, password):
            provider_updated = True
        else:
            result_msg = (
                "Invalid Xtream info - needs host, port, username and password"
            )
            result = False

    if result and needs_pvr_instance:
        selected = select_pvr_instance(sync=False)
        if selected and selected.get("id", None):
            pvr_instance_id = selected.get("id", None)
            set_setting("pvr_instance_id", selected.get("id", None))
            set_setting("pvr_instance_name", selected.get("name", None))
        else:
            result_msg = "No PVR instance selected"
            result = False

    if result and (needs_categories or provider_updated):
        live_categories, live_streams = get_iptv_data(force=provider_updated)
        if not live_categories or not live_streams:
            result_msg = "Failed to fetch IPTV categories and streams"
            result = False

    if result and needs_categories:
        category_selection = select_categories(update_pvr=False)
        if not category_selection:
            result_msg = "No categories selected"
            result = False
        elif not category_selection[1]:
            result_msg = "Failed to save category selection"
            result = False
        elif not category_selection[0]:
            result_msg = "No categories selected"
            result = False

    if result and (
        needs_provider or needs_pvr_instance or needs_categories or force_sync
    ):
        if not sync_to_pvr():
            result_msg = "Failed to configure the selected PVR instance"
            result = False

    if not result:
        log(f"First-time setup failed! {result_msg}", xbmc.LOGERROR)
        if xbmcgui.Dialog().yesno(
            "First-time Setup failed!", result_msg + "\n\nDo you want to try again?"
        ):
            return first_setup(
                first_try=False,
                force_sync=True,
                include_categories=include_categories,
            )

        return False

    return True
