import os
import re
import inspect
import xbmc
import xbmcgui
import xbmcaddon
import xbmcvfs
import urllib.request
import urllib.error
from contextlib import contextmanager
import threading
import sqlite3
from urllib.parse import urlparse

ADDON = xbmcaddon.Addon()

class ProviderRequestError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def db_exec(db_name=None, query="", params=None):
    if params is None:
        params = ()
    elif not isinstance(params, (tuple, list)):
        # Automatically wrap single values in a tuple for sqlite3
        params = (params,)

    # Safety check: Match '?' placeholders with param count
    placeholder_count = query.count("?")
    if placeholder_count != len(params):
        log(f"Parameter mismatch: Query has {placeholder_count} placeholders but {len(params)} params were provided.", xbmc.LOGERROR)
        return None

    db_dir = xbmcvfs.translatePath("special://profile/Database/")
    
    # 1. Regex to match the DB name (case-insensitive)
    pattern = re.compile(f"^{db_name}.*\\.db$", re.IGNORECASE)
    
    # 2. List and SORT the files so the highest number (latest version) is at the end
    try:
        files = [f for f in os.listdir(db_dir) if pattern.match(f)]
        files.sort() # Alphabetical sort: TV45.db, TV46.db...
    except Exception as e:
        log(f"Error listing directory {db_dir}: {str(e)}", xbmc.LOGERROR)
        return None

    if not files:
        log(f"No database file found for name [{db_name}]", xbmc.LOGERROR)
        return None

    path = os.path.join(db_dir, files[-1])

    try:
        # Use 'with' for the connection to handle transactions
        with sqlite3.connect(path) as conn:
            conn.set_trace_callback(log)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(query, params)
            conn.set_trace_callback(None)

            # If it's a SELECT query, return the results
            if query.strip().upper().startswith("SELECT"):
                log("Fetching data from DB...")
                rows = cursor.fetchall()
                if rows:
                    return [dict(row) for row in rows]
                else:
                    log("No data to return for SELECT...")
                    return []
            
            # For DELETE/UPDATE/INSERT, commit is handled by the 'with' block
            conn.commit()
            log(f"Query executed. Affected rows: {cursor.rowcount}")
            return cursor.rowcount

    except Exception as e:
        log(f"Error executing query on {path}: {str(e)}", xbmc.LOGERROR)
        return None


def log(message, level=xbmc.LOGINFO):
    # Mask both Kodi's current setting and any newer session-cached value.
    # Generic check for 'password=' and 'password:' in string - replace any word that follows the '=' with '********'
    if "password=" in message:
        message = re.sub(r"password=\w+", "password=********", message)
    if "password:" in message:
        message = re.sub(r"password:\w+", "password:********", message)

    frame = inspect.currentframe()
    caller = frame.f_back if frame else None
    try:
        filename = caller.f_code.co_filename if caller else ""
        module = os.path.splitext(os.path.basename(filename))[0] or "unknown"
        function = caller.f_code.co_name if caller else "unknown"
        source = f"{module}.{function}"
        line_no = caller.f_lineno if caller else "unknown"
    finally:
        del caller, frame

    xbmc.log(f"[script.iptv.xtream-to-m3u] [{source}:{line_no}] {message}", level)


@contextmanager
def busy_dialog(caller=None, active=True):
    if active:
        xbmc.executebuiltin("ActivateWindow(busydialognocancel)")
        try:
            yield
        finally:
            xbmc.executebuiltin("Dialog.Close(busydialognocancel)")
    else:
        yield

def get_setting(key, prefer="session"):
    """
    Returns the cached session value when preferred, otherwise Kodi's setting.

    Kodi may not write settings edited in its settings dialog to disk until the
    dialog is confirmed, so values written to the Home window must remain
    available to scripts during that session.
    """
    if prefer not in ("session", "addon"):
        raise ValueError("prefer must be 'session' or 'addon'")

    WINDOW = xbmcgui.Window(10000)
    session_value = WINDOW.getProperty(f"script.iptv.xtream-to-m3u.{key}") or None
    addon_value = ADDON.getSetting(key) or None

    if prefer == "session":
        preferred_value, fallback_value = session_value, addon_value
        value = preferred_value or fallback_value
    else:
        value = addon_value

    return value


def set_setting(key, value, addon=True):
    WINDOW = xbmcgui.Window(10000)
    WINDOW.setProperty(f"script.iptv.xtream-to-m3u.{key}", value)
    if addon:
        string_value = str(value)
        ADDON.setSetting(id=key, value=string_value)


def _gui_probe_sensitive_values(dialog, focus_id, home_window):
    sensitive_values = []
    setting_offsets = {
        "xtream_host": -5,
        "username": -3,
        "password": -2,
    }

    for key, offset in setting_offsets.items():
        addon_value = ADDON.getSetting(key) or ""
        session_value = (
            home_window.getProperty(f"script.iptv.xtream-to-m3u.{key}") or ""
        )
        sensitive_values.extend((addon_value, session_value))

        try:
            control = dialog.getControl(focus_id + offset)
        except RuntimeError:
            continue
        if type(control).__name__ != "ControlEdit":
            continue
        try:
            sensitive_values.append(control.getText())
        except RuntimeError:
            continue

    return [value for value in sensitive_values if value]


def _format_gui_probe_value(value, sensitive_values):
    if isinstance(value, str):
        safe_value = value
        for secret in sorted(set(sensitive_values), key=len, reverse=True):
            if secret in safe_value and (len(secret) >= 4 or safe_value == secret):
                safe_value = safe_value.replace(secret, "<redacted>")
        return repr(safe_value)
    return repr(value)


def probe_dialog_controls(offsets=None, settings_by_offset=None):
    """Log safe metadata for controls near focus and return edit text in memory."""
    if offsets is None:
        offsets = range(-8, 1)
    if settings_by_offset is None:
        settings_by_offset = {}

    window_id = xbmcgui.getCurrentWindowId()
    dialog_id = xbmcgui.getCurrentWindowDialogId()

    if dialog_id in (0, 10000):
        raise RuntimeError("No active dialog is available to inspect.")

    try:
        dialog = xbmcgui.Window(dialog_id)
        focus_id = dialog.getFocusId()
        focused_control = dialog.getControl(focus_id)
    except RuntimeError as e:
        raise RuntimeError("Could not inspect the active dialog controls.") from e

    controls = {}
    home_window = xbmcgui.Window(10000)
    sensitive_values = _gui_probe_sensitive_values(dialog, focus_id, home_window)
    for offset in offsets:
        control_id = focus_id + offset
        try:
            control = dialog.getControl(control_id)
        except RuntimeError:
            continue

        control_type = type(control).__name__
        info = {"id": control_id, "type": control_type, "text": None}
        details = f"offset={offset}, id={control_id}, type={control_type}"
        if control_type == "ControlEdit":
            try:
                info["text"] = control.getText()
            except RuntimeError as e:
                info["read_error"] = True
                details += ", edit text unavailable"
            else:
                setting_key = settings_by_offset.get(offset)
                if setting_key:
                    value = info["text"]
                    addon_value = ADDON.getSetting(setting_key) or ""
                    session_value = (
                        home_window.getProperty(
                            f"script.iptv.xtream-to-m3u.{setting_key}"
                        )
                        or ""
                    )
                    details += (
                        f", candidate={setting_key}, nonempty={bool(value)}, "
                        f"matches_addon={value == addon_value}, "
                        f"matches_session={value == session_value}"
                    )
                    if setting_key == "xtream_host":
                        hostname = urlparse(value or "").hostname or ""
                        suffix = hostname.rsplit(".", 1)[-1] if "." in hostname else ""
                        details += f", host_suffix={suffix or '(none)'}"
                else:
                    details += f", edit_text_available={info['text'] is not None}"

        for method_name in (
            "getLabel",
            "getLabel2",
            "getDescription",
            "getText",
            "isSelected",
        ):
            getter = getattr(control, method_name, None)
            if not callable(getter):
                details += f", {method_name}=<unavailable>"
                continue
            try:
                value = getter()
            except (AttributeError, RuntimeError) as e:
                details += f", {method_name}=<{type(e).__name__}>"
            else:
                details += (
                    f", {method_name}="
                    f"{_format_gui_probe_value(value, sensitive_values)}"
                )

        controls[offset] = info

    return {
        "window_id": window_id,
        "dialog_id": dialog_id,
        "focus_id": focus_id,
        "focused_control_type": type(focused_control).__name__,
        "controls": controls,
    }


def make_request(api_action=None, timeout=10, provider_settings=None):
    # Test provider connection
    api_url = get_api_url(provider_settings=provider_settings)
    if not api_url:
        return

    if api_action:
        api_url += f"&action={api_action}"

    req = urllib.request.Request(api_url, headers={"User-Agent": "Mozilla/5.0"})

    # Log the request URL with masked password
    log(f"Making HTTP request: {api_url}")

    # Enforce strict timeout by running in a separate thread
    # This is necessary because socket timeouts on Windows may not affect DNS resolution or multiple IP retries
    result = [None]
    error = [None]

    def _request_worker():
        try:
            # We still use a socket timeout for the internal operation
            # This helps the thread eventually die if it hangs
            with urllib.request.urlopen(req, timeout=timeout) as response:
                result[0] = response.read().decode("utf-8", errors="ignore")
        except urllib.error.HTTPError as e:
            error[0] = ProviderRequestError(
                f"IPTV provider returned HTTP {e.code}", status_code=e.code
            )
        except Exception as e:
            error[0] = e

    t = threading.Thread(target=_request_worker)
    t.start()
    t.join(timeout=timeout + 0.1)  # Strict wall-clock timeout

    if t.is_alive():
        raise TimeoutError(f"Connection timed out ({timeout}s timeout)")

    if error[0]:
        raise error[0]

    return result[0]


def get_api_url(provider_settings=None):
    if provider_settings is None:
        provider_settings = {
            key: get_setting(key, prefer="addon") or ""
            for key in ("xtream_host", "xtream_port", "username", "password")
        }

    host = (provider_settings["xtream_host"] or "").strip().rstrip("/")
    log(f"Current Xtream host: {host}")
    port = (provider_settings["xtream_port"] or "").strip()
    user = (provider_settings["username"] or "").strip()
    password = provider_settings["password"] or ""

    # Check if the host is a valid URL
    parsed_host = urlparse(host)
    is_valid_url = (
        parsed_host.scheme in ("http", "https") and bool(parsed_host.netloc)
    )

    if not host or not user or not password or not is_valid_url:
        log(
            "Missing or invalid account details for API URL.",
            xbmc.LOGERROR,
        )
        xbmcgui.Dialog().ok(
            "Xtream to M3U",
            "Missing or invalid IPTV Provider account details.\nPlease enter valid settings.",
        )
        return None

    return f"{host}:{port}/player_api.php?username={user}&password={password}"


def get_m3u_file_path():
    from .pvr_utils import check_pvr

    if not check_pvr():
        return None

    m3u_path = get_setting("m3u_path").strip()
    pvr_instance_name = get_setting("pvr_instance_name").strip()

    if not m3u_path:
        m3u_path = "special://home/userdata/playlists"

    # Normalize path by translating special:// to absolute native paths
    full_path = xbmcvfs.translatePath(m3u_path)

    # Convert PVR instance name to lower-kebab case
    pvr_instance_name = pvr_instance_name.lower().replace(" ", "-")

    m3u_file_path = os.path.join(full_path, f"{pvr_instance_name}.m3u8")
    return m3u_file_path


def check_selected(categories=[], cron=False, silent=False):
    # Use passed categories or fallback to settings/properties
    user_categories_ids = ",".join(map(str, categories)) if (categories and len(categories) > 0) else get_setting("user_categories_ids")

    if not user_categories_ids or user_categories_ids.strip() == "":
        if not silent:
            xbmcgui.Dialog().ok(
                "Xtream to M3U",
                "No categories selected.\nPlease select at least one category first.",
            )
        log("no categories selected. Aborting.")
        return None

    log(f"User selected categories: [{user_categories_ids}]")
    return user_categories_ids
