import os
import xbmc
import xbmcgui
import xbmcvfs
import xbmcaddon
import json
from datetime import datetime

from .common import (
    log,
    busy_dialog,
    make_request,
    probe_dialog_controls,
    ProviderRequestError,
)

ADDON = xbmcaddon.Addon()


def _read_settings_dialog_provider_values():
    settings_by_offset = {
        -5: "xtream_host",
        -4: "xtream_port",
        -3: "username",
        -2: "password",
    }
    probe = probe_dialog_controls(
        offsets=range(-8, 1),
        settings_by_offset=settings_by_offset,
    )
    if probe["focused_control_type"] != "ControlButton":
        raise RuntimeError("The focused IPTV settings control is not an action button.")

    values = {}
    for offset, key in settings_by_offset.items():
        control = probe["controls"].get(offset)
        if not control or control["type"] != "ControlEdit":
            raise RuntimeError(f"The {key} setting control is unavailable.")
        if control.get("text") is None:
            raise RuntimeError(f"Could not read the {key} setting value.")
        values[key] = control["text"]

    return values


def test_provider(silent=False, use_settings_dialog=False):
    log("Starting provider test...")
    provider_settings = None
    if use_settings_dialog:
        try:
            provider_settings = _read_settings_dialog_provider_values()
        except RuntimeError as e:
            log(f"[test_provider] could not read pending settings: {e}", xbmc.LOGERROR)
            message = (
                "Could not read the current provider settings from the open settings "
                "screen. No request was sent."
            )
            if not silent:
                xbmcgui.Dialog().ok("IPTV Provider Test failed!", message)
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "configuration",
                "message": message,
                "user_info": {},
            }

    if not silent:
        xbmcgui.Dialog().notification(
            "IPTV Provider", "Testing connection...", time=500, sound=False
        )

    with busy_dialog():
        try:
            data = make_request(timeout=5, provider_settings=provider_settings)
        except ProviderRequestError as e:
            message = str(e)
            if e.status_code == 415:
                message = (
                    "The IPTV provider rejected the request (HTTP 415). "
                    "The account status could not be verified."
                )
            log(
                f"[test_provider] provider request failed: {message}",
                xbmc.LOGERROR,
            )
            if not silent:
                xbmcgui.Dialog().ok("IPTV Provider Test failed!", message)
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "request",
                "message": message,
                "user_info": {"status": "Error"},
            }
        except Exception as e:
            log(
                f"[test_provider] failed to test IPTV Provider: {str(e)}", xbmc.LOGERROR
            )
            if not silent:
                xbmcgui.Dialog().ok("IPTV Provider Test failed!", str(e))
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "connection",
                "message": str(e),
                "user_info": {},
            }

        if not data:
            log(
                "[test_provider] provider request was not sent because account details are missing or invalid",
                xbmc.LOGERROR,
            )
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "configuration",
                "message": "Provider credentials are missing or invalid.",
                "user_info": {},
            }

        try:
            provider_data = json.loads(data)
        except Exception as e:
            log(
                f"[test_provider] invalid provider response: {str(e)}",
                xbmc.LOGERROR,
            )
            if not silent:
                xbmcgui.Dialog().ok(
                    "IPTV Provider Test failed!",
                    "The provider returned an invalid response.",
                )
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "response",
                "message": "The provider returned an invalid response.",
                "user_info": {},
            }

        user_info = provider_data.get("user_info", {})
        if not isinstance(user_info, dict) or not user_info:
            message = "The provider response did not include account status."
            log(message, xbmc.LOGERROR)
            if not silent:
                xbmcgui.Dialog().ok("IPTV Provider Test failed!", message)
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "response",
                "message": message,
                "user_info": {},
            }

        status = str(user_info.get("status", "")).lower()
        exp_date = user_info.get("exp_date")
        has_expiry = exp_date not in (None, "", "0", "null")
        if not status and not has_expiry:
            message = "The provider response did not include account status."
            log(message, xbmc.LOGERROR)
            if not silent:
                xbmcgui.Dialog().ok("IPTV Provider Test failed!", message)
            return {
                "status": "error",
                "expiry": "0",
                "error_type": "response",
                "message": message,
                "user_info": user_info,
            }

        expired = status not in ("", "active")

        if has_expiry:
            try:
                expired = expired or int(exp_date) <= datetime.now().timestamp()
            except (TypeError, ValueError):
                message = "The provider returned an invalid account expiry date."
                log(message, xbmc.LOGERROR)
                if not silent:
                    xbmcgui.Dialog().ok("IPTV Provider Test failed!", message)
                return {
                    "status": "error",
                    "expiry": str(exp_date),
                    "error_type": "response",
                    "message": message,
                    "user_info": user_info,
                }

        if expired:
            message = "The IPTV account is expired or disabled."
            log(message, xbmc.LOGERROR)
            if not silent:
                xbmcgui.Dialog().ok("IPTV Provider Account expired!", message)
            return {
                "status": "error",
                "expiry": str(exp_date or "0"),
                "error_type": "expired",
                "message": message,
                "user_info": user_info,
            }

        if not silent:
            # Show result in dialog, incl. the expiry date converted from epoch to human-readable date
            # If the account has expired, print the expiry in red text!
            xbmcgui.Dialog().ok(
                "IPTV Provider Test passed!", f"Connection test was successful!\nAccount expiry: {datetime.fromtimestamp(int(exp_date)).strftime('%Y-%m-%d %H:%M:%S') if exp_date else 'Unknown'}"
            )
        log("IPTV provider test passed successfully.")
        return provider_data


def get_iptv_data(force=False, cron=False, silent=False):
    success = False
    live_categories = None
    live_streams = None

    if not cron:
        xbmcgui.Dialog().notification(
            "Xtream to M3U",
            "Fetching live categories & streams...",
            time=500,
            sound=False,
        )

    user_profile_path = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
    live_categories_path = os.path.join(user_profile_path, "live_categories.json")
    live_streams_path = os.path.join(user_profile_path, "live_streams.json")

    with busy_dialog(active=not cron):
        live_categories = (
            json.load(xbmcvfs.File(live_categories_path))
            if not force and xbmcvfs.exists(live_categories_path)
            else get_live_categories(silent=cron or silent)
        )

        if live_categories:
            live_streams = (
                json.load(xbmcvfs.File(live_streams_path))
                if not force and xbmcvfs.exists(live_streams_path)
                else get_live_streams(silent=cron or silent)
            )

    if live_streams:
        success = True

    if success:
        if not cron and not silent:
            xbmcgui.Dialog().ok(
                "Xtream to M3U",
                "Successfully fetched [{}] Categories and [{}] Streams".format(
                    len(live_categories), len(live_streams)
                ),
            )
        return live_categories, live_streams
    else:
        if not cron and not silent:
            xbmcgui.Dialog().ok("Xtream to M3U", "Failed to fetch Categories and Streams")
        return None, None


def get_live_categories(silent=False):
    try:
        raw_data = make_request(api_action="get_live_categories", timeout=30)

        # Parse JSON and count items
        categories = json.loads(raw_data)
        item_count = len(categories) if isinstance(categories, list) else 0

        log(f"successfully fetched {item_count} live categories")

        profile_path = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
        if not xbmcvfs.exists(profile_path):
            xbmcvfs.mkdir(profile_path)

        output_path = os.path.join(profile_path, "live_categories.json")

        # Save in pretty format
        with xbmcvfs.File(output_path, "w") as f:
            f.write(json.dumps(categories, indent=2))

        log(f"live categories saved to: {output_path}")

        return categories

    except ProviderRequestError as e:
        message = str(e)
        if e.status_code in (401, 403, 415):
            message = (
                "The IPTV provider rejected the credentials or account "
                f"(HTTP {e.status_code}); the account may be invalid, expired, or disabled."
            )
        log(
            f"[get_live_categories] failed to fetch categories: {message}",
            xbmc.LOGERROR,
        )
        if not silent:
            xbmcgui.Dialog().ok("IPTV Provider Error", message)
        return None
    except Exception as e:
        log(
            f"[get_live_categories] failed to fetch xtream live categories: {str(e)}",
            xbmc.LOGERROR,
        )
        return None


def get_live_streams(silent=False):
    try:
        raw_data = make_request(api_action="get_live_streams", timeout=60)

        # Parse JSON and count items
        streams = json.loads(raw_data)
        item_count = len(streams) if isinstance(streams, list) else 0

        log(f"successfully fetched {item_count} live streams")

        profile_path = xbmcvfs.translatePath(ADDON.getAddonInfo("profile"))
        if not xbmcvfs.exists(profile_path):
            xbmcvfs.mkdir(profile_path)

        output_path = os.path.join(profile_path, "live_streams.json")

        # Save in pretty format
        with xbmcvfs.File(output_path, "w") as f:
            f.write(json.dumps(streams, indent=2))

        log(f"live streams saved to: {output_path}")

        return streams

    except ProviderRequestError as e:
        message = str(e)
        if e.status_code in (401, 403, 415):
            message = (
                "The IPTV provider rejected the credentials or account "
                f"(HTTP {e.status_code}); the account may be invalid, expired, or disabled."
            )
        log(
            f"[get_live_streams] failed to fetch streams: {message}",
            xbmc.LOGERROR,
        )
        if not silent:
            xbmcgui.Dialog().ok("IPTV Provider Error", message)
        return None
    except Exception as e:
        log(
            f"[get_live_streams] failed to fetch xtream live streams: {str(e)}",
            xbmc.LOGERROR,
        )
        return None
