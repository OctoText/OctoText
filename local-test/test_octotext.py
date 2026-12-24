import http.server
import io
import json
import os
import socketserver
import threading
import time
from queue import Queue
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flask
import pytest
import requests
from PIL import Image

import octoprint_octotext
from octoprint_octotext import OctoTextPlugin, validate_wirepusher_ids


def make_test_image(mode="RGB", size=(40, 20), fmt="JPEG"):
    img = Image.new(mode, size, (0, 0, 0, 255) if mode == "RGBA" else (0, 0, 0))
    for x in range(10):
        for y in range(10):
            img.putpixel((x, y), (255, 0, 0, 255) if mode == "RGBA" else (255, 0, 0))
            img.putpixel((size[0] - 1 - x, y), (0, 255, 0, 255) if mode == "RGBA" else (0, 255, 0))
            img.putpixel((x, size[1] - 1 - y), (0, 0, 255, 255) if mode == "RGBA" else (0, 0, 255))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def make_plugin(settings_overrides=None, global_overrides=None):
    plugin = OctoTextPlugin()
    plugin._identifier = "OctoText"
    plugin._plugin_version = "0.3.3.1"
    plugin._basefolder = os.path.dirname(octoprint_octotext.__file__)
    plugin._logger = MagicMock()

    defaults = plugin.get_settings_defaults()
    if settings_overrides:
        defaults.update(settings_overrides)
    global_settings = {
        ("appearance", "name"): "TestPrinter",
        ("webcam", "snapshot"): "",
        ("webcam", "flipH"): False,
        ("webcam", "flipV"): False,
        ("webcam", "rotate90"): False,
    }
    if global_overrides:
        global_settings.update(global_overrides)

    settings = MagicMock()
    settings.get.side_effect = lambda path, **kw: defaults.get(path[0])
    settings.global_get.side_effect = lambda path, **kw: global_settings.get(tuple(path))
    settings.global_get_boolean.side_effect = lambda path, **kw: bool(global_settings.get(tuple(path), False))
    plugin._settings = settings
    return plugin


def test_metadata_and_security_mixins():
    plugin = make_plugin()
    assert octoprint_octotext.__plugin_name__ == "OctoText"
    assert octoprint_octotext.__plugin_pythoncompat__ == ">=3.7,<4"
    assert plugin.is_template_autoescaped() is True
    assert plugin.is_api_protected() is True
    assert plugin.get_api_commands() == {"test": []}
    assert "on_api_get" not in OctoTextPlugin.__dict__


def test_snapshot_source_new_webcam_system_iter_chunks():
    plugin = make_plugin()
    jpeg_bytes = make_test_image("RGB", (40, 20), "JPEG")

    def fake_take_snapshot(name):
        assert name == "classic"
        yield jpeg_bytes[:100]
        yield jpeg_bytes[100:]

    fake_webcam = SimpleNamespace(
        config=SimpleNamespace(name="classic", canSnapshot=True, flipH=False, flipV=False, rotate90=False),
        providerPlugin=SimpleNamespace(take_webcam_snapshot=fake_take_snapshot),
    )

    with patch.object(octoprint_octotext, "get_snapshot_webcam", return_value=fake_webcam):
        res = plugin._create_image_path_from_snapshot()

    assert res["result"] == "DELETE_IMAGE_AFTER_SENT"
    assert res["path"].endswith(".jpg")
    with Image.open(res["path"]) as img:
        assert img.size == (40, 20)
    os.remove(res["path"])


def test_snapshot_source_no_webcam_or_cannot_snapshot():
    plugin = make_plugin()

    with patch.object(octoprint_octotext, "get_snapshot_webcam", return_value=None):
        assert plugin._create_image_path_from_snapshot() is None

    fake_webcam = SimpleNamespace(
        config=SimpleNamespace(name="classic", canSnapshot=False, flipH=False, flipV=False, rotate90=False),
        providerPlugin=MagicMock(),
    )
    with patch.object(octoprint_octotext, "get_snapshot_webcam", return_value=fake_webcam):
        assert plugin._create_image_path_from_snapshot() is None


def test_snapshot_source_exception_falls_back_to_offline_jpg():
    plugin = make_plugin()

    with patch.object(octoprint_octotext, "get_snapshot_webcam", side_effect=RuntimeError("no webcam provider")):
        res = plugin._create_image_path_from_snapshot()

    assert res["result"] == "SNAP"
    assert res["path"].endswith("/static/img/offline.jpg")
    assert os.path.exists(res["path"])


def test_snapshot_take_exception_falls_back_to_offline_jpg():
    plugin = make_plugin()

    def failing_snapshot(name):
        raise ConnectionError("camera unreachable")

    fake_webcam = SimpleNamespace(
        config=SimpleNamespace(name="classic", canSnapshot=True, flipH=False, flipV=False, rotate90=False),
        providerPlugin=SimpleNamespace(take_webcam_snapshot=failing_snapshot),
    )
    with patch.object(octoprint_octotext, "get_snapshot_webcam", return_value=fake_webcam):
        res = plugin._create_image_path_from_snapshot()

    assert res["result"] == "SNAP"
    assert os.path.exists(res["path"])


@pytest.mark.parametrize(
    "hflip,vflip,rotate,expected_size",
    [
        (True, False, False, (40, 20)),
        (False, True, False, (40, 20)),
        (False, False, True, (20, 40)),
        (True, True, True, (20, 40)),
    ],
)
def test_process_snapshot_transforms(tmp_path, hflip, vflip, rotate, expected_size):
    plugin = make_plugin()

    jpg_path = str(tmp_path / "snap.jpg")
    with open(jpg_path, "wb") as f:
        f.write(make_test_image("RGB", (40, 20), "JPEG"))
    plugin._process_snapshot(jpg_path, hflip, vflip, rotate)
    plugin._logger.exception.assert_not_called()
    with Image.open(jpg_path) as img:
        assert img.size == expected_size

    rgba_path = str(tmp_path / "snap_rgba.jpg")
    with open(rgba_path, "wb") as f:
        f.write(make_test_image("RGBA", (40, 20), "PNG"))
    plugin._process_snapshot(rgba_path, hflip, vflip, rotate)
    plugin._logger.exception.assert_not_called()
    with Image.open(rgba_path) as img:
        assert img.size == expected_size
        assert img.mode == "RGB"


def test_legacy_octoprint_lt_1_9_snapshot_http():
    jpeg_bytes = make_test_image("RGB", (40, 20), "JPEG")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.end_headers()
            self.wfile.write(jpeg_bytes)

        def log_message(self, *args):
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        plugin = make_plugin(
            global_overrides={
                ("webcam", "snapshot"): f"http://127.0.0.1:{port}/snapshot",
                ("webcam", "rotate90"): True,
            }
        )
        with patch.object(octoprint_octotext, "get_snapshot_webcam", None):
            res = plugin._create_image_path_from_snapshot()
        assert res["result"] == "DELETE_IMAGE_AFTER_SENT"
        with Image.open(res["path"]) as img:
            assert img.size == (20, 40)
        os.remove(res["path"])
    finally:
        server.shutdown()


def test_on_api_command_test_success_and_errors():
    app = flask.Flask(__name__)
    plugin = make_plugin()

    with app.app_context():
        with patch.object(
            plugin,
            "_prepare_email_message_and_send",
            return_value={"email": True},
        ):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {
                "result": True,
                "error": None,
                "channels": {"email": True},
            }

        with patch.object(
            plugin,
            "_prepare_email_message_and_send",
            return_value={"email": "LOGIN_E"},
        ):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {
                "result": False,
                "error": "LOGIN_E",
                "channels": {"email": "LOGIN_E"},
                "login": "YourEmail@outlook.com",
            }

        with patch.object(plugin, "_prepare_email_message_and_send", side_effect=RuntimeError("boom")):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {"result": False, "error": "SMTP_E"}


def test_classicwebcam_integration():
    try:
        from octoprint.plugins.classicwebcam import ClassicWebcamPlugin
    except ImportError:
        pytest.skip("classicwebcam not present on OctoPrint < 1.9")

    jpeg_bytes = make_test_image("RGB", (40, 20), "JPEG")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.end_headers()
            self.wfile.write(jpeg_bytes)

        def log_message(self, *args):
            pass

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cw = ClassicWebcamPlugin()
        cw._logger = MagicMock()
        cw_settings = MagicMock()
        cw_vals = {
            "snapshot": f"http://127.0.0.1:{port}/snapshot",
            "snapshotTimeout": 5,
            "snapshotSslValidation": False,
            "flipH": False,
            "flipV": False,
            "rotate90": True,
        }
        cw_settings.get.side_effect = lambda p, **kw: cw_vals.get(p[0])
        cw_settings.get_int.side_effect = lambda p, **kw: int(cw_vals.get(p[0]))
        cw_settings.get_boolean.side_effect = lambda p, **kw: bool(cw_vals.get(p[0]))
        cw._settings = cw_settings

        fake_webcam = SimpleNamespace(
            config=SimpleNamespace(name="classic", canSnapshot=True, flipH=False, flipV=False, rotate90=True),
            providerPlugin=cw,
        )
        plugin = make_plugin()
        with patch.object(octoprint_octotext, "get_snapshot_webcam", return_value=fake_webcam):
            res = plugin._create_image_path_from_snapshot()

        assert res["result"] == "DELETE_IMAGE_AFTER_SENT"
        with Image.open(res["path"]) as img:
            assert img.size == (20, 40)
        os.remove(res["path"])
    finally:
        server.shutdown()


def test_gmail_app_password_strips_spaces_only_for_gmail():
    import smtplib

    gmail_plugin = make_plugin(
        settings_overrides={
            "smtp_name": "smtp.gmail.com",
            "smtp_port": 587,
            "username": "user",
            "servername": "gmail.com",
            "server_pass": "abcd efgh ijkl mnop",
        }
    )
    mock_smtp = MagicMock()
    with patch.object(smtplib, "SMTP", return_value=mock_smtp):
        err, _ = gmail_plugin.smtp_login_server()
    assert err is None
    mock_smtp.login.assert_called_once_with("user@gmail.com", "abcdefghijklmnop")

    other_plugin = make_plugin(
        settings_overrides={
            "smtp_name": "smtp.office365.com",
            "smtp_port": 587,
            "username": "user",
            "servername": "outlook.com",
            "server_pass": "pass with spaces",
        }
    )
    mock_smtp_other = MagicMock()
    with patch.object(smtplib, "SMTP", return_value=mock_smtp_other):
        err, _ = other_plugin.smtp_login_server()
    assert err is None
    mock_smtp_other.login.assert_called_once_with("user@outlook.com", "pass with spaces")
def test_duplicate_progress_emails_deduplicated():
    plugin = make_plugin(
        settings_overrides={
            "en_progress": True,
            "en_progress_time": False,
            "progress_interval": 25,
        }
    )
    with patch.object(plugin, "_prepare_email_message_and_send") as mock_send:
        for _ in range(4):
            plugin.on_print_progress("local", "benchy.gcode", 25)
        assert mock_send.call_count == 1

        plugin.on_print_progress("local", "benchy.gcode", 50)
        assert mock_send.call_count == 2

        # New print resets last progress sent
        plugin.on_print_progress("local", "benchy.gcode", 0)
        plugin.on_print_progress("local", "benchy.gcode", 25)
        assert mock_send.call_count == 3

def test_time_progress_starts_and_stops_independently_of_other_events():
    import octoprint.events

    plugin = make_plugin(
        settings_overrides={
            "en_progress": True,
            "en_progress_time": True,
            "en_printstart": False,
            "en_printend": False,
        }
    )
    with patch.object(plugin, "manage_progress_thread") as mock_mgr:
        plugin.on_event(
            octoprint.events.Events.PRINT_STARTED,
            {"name": "test.gcode", "origin": "local"},
        )
        mock_mgr.assert_called_once_with()

        mock_mgr.reset_mock()
        plugin.on_event(
            octoprint.events.Events.PRINT_DONE,
            {"name": "test.gcode", "time": 120},
        )
        mock_mgr.assert_called_once_with(stop=True)


def test_time_thread_handles_none_print_time():
    import threading

    plugin = make_plugin(
        settings_overrides={
            "en_progress": True,
            "en_progress_time": True,
            "progress_interval": 1,
        }
    )
    plugin._printer = MagicMock()
    # First poll: printTime is None, printTimeLeft is 100; second poll: printTimeLeft is 0 -> clean exit
    plugin._printer.get_current_data.side_effect = [
        {"progress": {"printTime": None, "printTimeLeft": 100}},
        {"progress": {"printTime": None, "printTimeLeft": 100}},
        {"progress": {"printTime": 100, "printTimeLeft": 0}},
    ]
    stop_event = threading.Event()
    # Should not raise TypeError when printTime is None
    with patch.object(stop_event, "wait", return_value=False):
        plugin.time_thread(stop_event)

def test_blank_smtp_hostname_does_not_crash():
    import smtplib

    plugin = make_plugin(
        settings_overrides={
            "smtp_name": "smtp.example.com",
            "smtp_port": 587,
            "username": "myuser",
            "servername": None,
            "server_pass": "secret",
            "validate_username": False,
            "from_address": "",
        }
    )
    assert plugin._get_from_address() == "myuser"

    mock_smtp = MagicMock()
    with patch.object(smtplib, "SMTP", return_value=mock_smtp):
        err, _ = plugin.smtp_login_server()
    assert err is None
    mock_smtp.login.assert_called_once_with("myuser", "secret")

    # on_after_startup should also not crash when servername is None
    plugin.get_plugin_data_folder = MagicMock(return_value="/tmp/OctoText")
    with patch("octoprint_octotext.Thread") as mock_thread:
        plugin.on_after_startup()
    assert mock_thread.call_count == 2
    targets = {call.kwargs["target"].__name__ for call in mock_thread.call_args_list}
    assert targets == {"email_message_queue_worker", "wirepusher_queue_worker"}



def test_suppress_idle_printer_errors():
    import octoprint.events

    plugin = make_plugin(
        settings_overrides={"en_error": True, "en_error_printing_only": True}
    )
    plugin._printer = MagicMock()
    plugin._printer.is_printing.return_value = False
    plugin._printer.is_paused.return_value = False

    with patch.object(plugin, "_prepare_email_message_and_send") as mock_send:
        plugin.on_event(
            octoprint.events.Events.ERROR, {"error": "Offline after error"}
        )
        mock_send.assert_not_called()

        plugin._printer.is_printing.return_value = True
        plugin.on_event(
            octoprint.events.Events.ERROR, {"error": "Thermal runaway"}
        )
        assert mock_send.call_count == 1

        plugin._printer.is_printing.return_value = False
        plugin._printer.is_paused.return_value = True
        plugin.on_event(
            octoprint.events.Events.ERROR, {"error": "Thermal runaway while paused"}
        )
        assert mock_send.call_count == 2


def test_error_sent_when_octoprint_transitions_to_offline_before_event():
    import octoprint.events

    plugin = make_plugin(
        settings_overrides={
            "en_error": True,
            "en_error_printing_only": True,
            "en_printstart": False,
        }
    )
    plugin._printer = MagicMock()
    plugin._printer.is_printing.return_value = False
    plugin._printer.is_paused.return_value = False

    with patch.object(plugin, "_prepare_email_message_and_send") as mock_send:
        plugin.on_event(
            octoprint.events.Events.PRINT_STARTED,
            {"name": "part.gcode", "origin": "local"},
        )
        # OctoPrint already transitioned to Error/Offline before firing Events.ERROR
        plugin.on_event(
            octoprint.events.Events.ERROR, {"error": "Printer halted"}
        )
        assert mock_send.call_count == 1
        # Subsequent error while now idle should be suppressed
        plugin.on_event(
            octoprint.events.Events.ERROR, {"error": "Offline after error"}
        )
        assert mock_send.call_count == 1
def test_login_error_returns_attempted_login_username():
    app = flask.Flask(__name__)
    plugin = make_plugin(
        settings_overrides={
            "username": "alice",
            "servername": "fastmail.com",
            "validate_username": False,
        }
    )
    with app.app_context():
        with patch.object(
            plugin,
            "_prepare_email_message_and_send",
            return_value={"email": "LOGIN_E"},
        ):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {
                "result": False,
                "error": "LOGIN_E",
                "channels": {"email": "LOGIN_E"},
                "login": "alice@fastmail.com",
            }
        with patch.object(
            plugin,
            "_prepare_email_message_and_send",
            return_value={"email": True},
        ):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {
                "result": True,
                "error": None,
                "channels": {"email": True},
            }

def test_fixed_time_progress_interval():
    import threading
    import octoprint.events

    plugin = make_plugin(
        settings_overrides={
            "en_progress": True,
            "en_progress_fixed_time": True,
            "en_progress_time": False,
            "progress_fixed_minutes": 45,
            "en_printstart": False,
            "en_printend": False,
        }
    )
    # Percentage progress should be skipped when fixed time mode is active
    with patch.object(plugin, "_prepare_email_message_and_send") as mock_send:
        plugin.on_print_progress("local", "part.gcode", 50)
        mock_send.assert_not_called()

    # PRINT_STARTED / PRINT_DONE start and stop the progress thread
    with patch.object(plugin, "manage_progress_thread") as mock_mgr:
        plugin.on_event(
            octoprint.events.Events.PRINT_STARTED,
            {"name": "part.gcode", "origin": "local"},
        )
        mock_mgr.assert_called_once_with()
        mock_mgr.reset_mock()
        plugin.on_event(
            octoprint.events.Events.PRINT_DONE,
            {"name": "part.gcode", "time": 120},
        )
        mock_mgr.assert_called_once_with(stop=True)

    # time_thread waits for progress_fixed_minutes * 60 seconds and sends update
    plugin._printer = MagicMock()
    plugin._printer.get_current_data.return_value = {
        "progress": {"printTime": 2700, "printTimeLeft": 3600}
    }
    stop_event = threading.Event()
    waits = []

    def fake_wait(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            return False
        stop_event.set()
        return True

    with patch.object(stop_event, "wait", side_effect=fake_wait):
        with patch.object(plugin, "_prepare_email_message_and_send") as mock_send:
            plugin.time_thread(stop_event)
            assert waits[0] == 45 * 60
            assert mock_send.call_count == 1
            assert "1:00:00" in mock_send.call_args[0][0]


def test_notification_throttle_default_and_configurable():
    plugin = make_plugin()
    assert plugin.get_settings_defaults()["notification_throttle"] == 60


def make_wirepusher_response(results, status_code=200):
    response = MagicMock()
    response.status_code = status_code
    response.content = json.dumps({"results": results}).encode("utf-8")
    return response


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("abc123", "abc123"),
        ("id1,id2", "id1,id2"),
        ("id1,id2,id3,id4,id5", "id1,id2,id3,id4,id5"),
        ("", None),
        (None, None),
        ("id1,id2,id3,id4,id5,id6", None),
        ("id1, id2", None),
        ("id1\nid2", None),
        ("id1 id2", None),
        ("id1,,id2", None),
        (",id1", None),
        ("id1,", None),
        (" , \n ", None),
    ],
)
def test_validate_wirepusher_ids(raw, expected):
    assert validate_wirepusher_ids(raw) == expected


def test_wirepusher_only_send_uses_single_request_with_ids_as_entered():
    ids = "id0001,id0002,id0003,id0004,id0005"
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "wirepusher",
            "wirepusher_ids": ids,
            "wirepusher_action_url": "https://octoprint.example.com",
            "en_webcam": True,
            "subject_prefix": "[Octo] ",
            "include_appearance_prefix": True,
        }
    )
    with patch(
        "octoprint_octotext.requests.post",
        return_value=make_wirepusher_response(
            {f"id000{i}": "success" for i in range(1, 6)}
        ),
    ) as mock_post, patch.object(
        plugin, "_create_image_path_from_snapshot"
    ) as mock_snapshot, patch.object(plugin, "smtp_login_server") as mock_smtp:
        result = plugin._prepare_email_message_and_send(
            "Print job finished", "benchy.gcode is done", direct_send=True
        )
    assert result == {"wirepusher": True}
    mock_snapshot.assert_not_called()
    mock_smtp.assert_not_called()
    assert mock_post.call_count == 1
    assert mock_post.call_args.args[0] == "https://wirepusher.com/send"
    data = mock_post.call_args.kwargs["data"]
    assert data["id"] == ids
    assert data["title"] == "[Octo] TestPrinter: Print job finished"
    assert data["message"] == "benchy.gcode is done Message sent from: OctoText"
    assert data["action"] == "https://octoprint.example.com"


def test_wirepusher_uses_post_form_body_for_ids():
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "wirepusher",
            "wirepusher_ids": "id0001,id0002",
        }
    )
    with patch("octoprint_octotext.requests.get") as mock_get, patch(
        "octoprint_octotext.requests.post",
        return_value=make_wirepusher_response(
            {"id0001": "success", "id0002": "success"}
        ),
    ) as mock_post:
        result = plugin._prepare_email_message_and_send(
            "Hello", "World", direct_send=True
        )
    assert result == {"wirepusher": True}
    mock_get.assert_not_called()
    assert mock_post.call_count == 1
    assert "params" not in mock_post.call_args.kwargs
    assert mock_post.call_args.kwargs["data"]["id"] == "id0001,id0002"


@pytest.mark.parametrize(
    "action_url",
    ["octoprint.local", "ftp://example.com", "http://[", "https://[", 123],
)
def test_wirepusher_ignores_invalid_or_malformed_action_url(action_url):
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "wirepusher",
            "wirepusher_ids": "id0001",
            "wirepusher_action_url": action_url,
        }
    )
    with patch(
        "octoprint_octotext.requests.post",
        return_value=make_wirepusher_response({"id0001": "success"}),
    ) as mock_post:
        result = plugin._prepare_email_message_and_send(
            "Title", "Body", direct_send=True
        )
    assert result == {"wirepusher": True}
    assert "action" not in mock_post.call_args.kwargs["data"]


def test_both_mode_malformed_action_url_still_queues_email():
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "both",
            "wirepusher_ids": "id0001",
            "wirepusher_action_url": "http://[",
        }
    )
    with patch.object(plugin.emailQ, "put") as mock_email_put, patch.object(
        plugin.wirepusherQ, "put"
    ) as mock_push_put:
        result = plugin._prepare_email_message_and_send(
            "Hello", "World", send_image=False
        )
    assert result is True
    assert mock_email_put.call_count == 1
    assert mock_push_put.call_count == 1
    email_job = mock_email_put.call_args.args[0]
    push_job = mock_push_put.call_args.args[0]
    assert "message" in email_job
    assert push_job["action"] is None


@pytest.mark.parametrize(
    "ids",
    [
        "",
        " , \n",
        "id1, id2",
        "id1\nid2",
        "id1,id2,id3,id4,id5,id6",
        "id1,",
    ],
)
def test_wirepusher_invalid_ids_return_config_error_without_api_call(ids):
    plugin = make_plugin(
        settings_overrides={"delivery_mode": "wirepusher", "wirepusher_ids": ids}
    )
    with patch("octoprint_octotext.requests.post") as mock_post:
        result = plugin._prepare_email_message_and_send(
            "Title", "Body", direct_send=True
        )
    assert result == {"wirepusher": "PUSH_C"}
    mock_post.assert_not_called()


def test_both_mode_queues_email_and_wirepusher_jobs():
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "both",
            "wirepusher_ids": "id0001",
            "wirepusher_action_url": "https://octoprint.example.com",
            "include_appearance_prefix": False,
            "subject_prefix": "",
        }
    )
    with patch.object(plugin.emailQ, "put") as mock_email_put, patch.object(
        plugin.wirepusherQ, "put"
    ) as mock_push_put:
        result = plugin._prepare_email_message_and_send(
            "Hello", "World", send_image=False
        )
    assert result is True
    assert mock_email_put.call_count == 1
    assert mock_push_put.call_count == 1
    email_job = mock_email_put.call_args.args[0]
    push_job = mock_push_put.call_args.args[0]
    assert email_job["message"]["Subject"] == "Hello"
    assert push_job["title"] == "Hello"
    assert push_job["message"] == "World Message sent from: OctoText"
    assert email_job["message"].get_content().strip() == push_job["message"]
    assert push_job["action"] == "https://octoprint.example.com"


def test_wirepusher_worker_runs_while_smtp_worker_is_blocked():
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "both",
            "wirepusher_ids": "id0001",
            "include_appearance_prefix": False,
            "subject_prefix": "",
            "notification_throttle": 0,
        }
    )
    plugin.emailQ = Queue()
    plugin.wirepusherQ = Queue()
    email_started = threading.Event()
    release_email = threading.Event()

    def blocking_email(email_message):
        email_started.set()
        release_email.wait(5)
        return True

    with patch.object(
        plugin, "_send_email_message", side_effect=blocking_email
    ), patch(
        "octoprint_octotext.requests.post",
        return_value=make_wirepusher_response({"id0001": "success"}),
    ) as mock_post:
        plugin._prepare_email_message_and_send(
            "Hello", "World", send_image=False
        )
        email_worker = threading.Thread(
            target=plugin.email_message_queue_worker, daemon=True
        )
        push_worker = threading.Thread(
            target=plugin.wirepusher_queue_worker, daemon=True
        )
        email_worker.start()
        push_worker.start()
        try:
            assert email_started.wait(2)
            deadline = time.monotonic() + 2
            while mock_post.call_count == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert mock_post.call_count == 1
        finally:
            release_email.set()
            plugin.emailQ.put(None)
            plugin.wirepusherQ.put(None)
            email_worker.join(timeout=2)
            push_worker.join(timeout=2)
    assert not email_worker.is_alive()
    assert not push_worker.is_alive()


def test_queue_worker_survives_unexpected_exception():
    plugin = make_plugin(settings_overrides={"notification_throttle": 0})
    queue = Queue()
    handled = []

    def send_once(job, retry):
        handled.append(job)
        if job == "boom":
            raise RuntimeError("boom")
        return True

    queue.put("boom")
    queue.put("ok")
    queue.put(None)
    plugin._run_queue_worker(queue, send_once, "Test")
    assert handled == ["boom", "ok"]


def test_both_mode_direct_send_uses_both_channels():
    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "both",
            "wirepusher_ids": "id0001",
            "include_appearance_prefix": False,
            "subject_prefix": "",
        }
    )
    with patch.object(plugin, "_send_email_message", return_value=True) as mock_email, patch(
        "octoprint_octotext.requests.post",
        return_value=make_wirepusher_response({"id0001": "success"}),
    ) as mock_post:
        result = plugin._prepare_email_message_and_send(
            "Hello", "World", send_image=False, direct_send=True
        )
    assert result == {"email": True, "wirepusher": True}
    mock_email.assert_called_once()
    assert mock_post.call_count == 1
    assert mock_post.call_args.kwargs["data"]["title"] == "Hello"
    assert mock_post.call_args.kwargs["data"]["message"] == "World Message sent from: OctoText"


def test_email_only_mode_queues_only_email_job():
    plugin = make_plugin(
        settings_overrides={"delivery_mode": "email", "wirepusher_ids": "id0001"}
    )
    with patch.object(plugin.emailQ, "put") as mock_email_put, patch.object(
        plugin.wirepusherQ, "put"
    ) as mock_push_put, patch("octoprint_octotext.requests.post") as mock_post:
        plugin._prepare_email_message_and_send("Hello", "World", send_image=False)
    assert mock_email_put.call_count == 1
    assert "message" in mock_email_put.call_args.args[0]
    mock_push_put.assert_not_called()
    mock_post.assert_not_called()


def test_receive_api_command_routes_to_both_channels():
    from email.message import EmailMessage

    plugin = make_plugin(
        settings_overrides={
            "delivery_mode": "both",
            "wirepusher_ids": "id0001",
            "subject_prefix": "[X] ",
        }
    )
    message = EmailMessage()
    message["Subject"] = "Custom subject"
    message["From"] = "from@example.com"
    message["To"] = "to@example.com"
    message.set_content("Custom body")
    with patch.object(plugin.emailQ, "put") as mock_email_put, patch.object(
        plugin.wirepusherQ, "put"
    ) as mock_push_put:
        assert plugin.receive_api_command("OctoText", message) is True
    assert mock_email_put.call_count == 1
    assert mock_push_put.call_count == 1
    email_job = mock_email_put.call_args.args[0]
    push_job = mock_push_put.call_args.args[0]
    assert "message" in email_job
    assert push_job["title"] == "Custom subject"
    assert push_job["message"].strip() == "Custom body"


def test_wirepusher_connection_error_is_retryable_then_succeeds():
    plugin = make_plugin(settings_overrides={"delivery_mode": "wirepusher"})
    job = {
        "title": "Title",
        "message": "Body",
        "action": None,
        "ids": "id0001,id0002",
    }
    with patch(
        "octoprint_octotext.requests.post",
        side_effect=requests.exceptions.ConnectionError("offline"),
    ):
        assert plugin._send_wirepusher_notification(job) == "PUSH_E"
    with patch(
        "octoprint_octotext.requests.post",
        return_value=make_wirepusher_response(
            {"id0001": "success", "id0002": "success"}
        ),
    ) as mock_post:
        assert plugin._send_wirepusher_notification(job) is True
    assert mock_post.call_count == 1
    assert mock_post.call_args.kwargs["data"]["id"] == "id0001,id0002"


@pytest.mark.parametrize(
    "status_code,expected",
    [(500, "PUSH_E"), (503, "PUSH_E"), (408, "PUSH_E"), (429, "PUSH_R"), (400, "PUSH_R")],
)
def test_wirepusher_http_error_classification(status_code, expected):
    plugin = make_plugin(settings_overrides={"delivery_mode": "wirepusher"})
    response = MagicMock(status_code=status_code, content=b"error")
    job = {
        "title": "Title",
        "message": "Body",
        "action": None,
        "ids": "id0001",
    }
    with patch("octoprint_octotext.requests.post", return_value=response):
        assert plugin._send_wirepusher_notification(job) == expected


def test_wirepusher_rejected_id_and_bad_response_are_not_retryable():
    plugin = make_plugin(settings_overrides={"delivery_mode": "wirepusher"})
    job = {
        "title": "Title",
        "message": "Body",
        "action": None,
        "ids": "id0001,id0002",
    }
    rejected = make_wirepusher_response(
        {"id0001": "success", "id0002": "quota_reached"}
    )
    with patch("octoprint_octotext.requests.post", return_value=rejected):
        assert plugin._send_wirepusher_notification(job) == "PUSH_R"

    bad_response = MagicMock(status_code=200, content=b"not json")
    with patch("octoprint_octotext.requests.post", return_value=bad_response):
        assert plugin._send_wirepusher_notification(job) == "PUSH_R"


def test_retryable_send_errors():
    for code in ("SMTP_E", "LOGIN_E", "SENDM_E", "PUSH_E"):
        assert OctoTextPlugin._is_retryable_send_error(code) is True
    for code in ("PUSH_R", "PUSH_C", True, "SNAP", None, False):
        assert OctoTextPlugin._is_retryable_send_error(code) is False


def test_test_api_reports_partial_channel_failure():
    app = flask.Flask(__name__)
    plugin = make_plugin(settings_overrides={"delivery_mode": "both"})
    with app.app_context():
        with patch.object(
            plugin,
            "_prepare_email_message_and_send",
            return_value={"email": True, "wirepusher": "PUSH_E"},
        ):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {
                "result": False,
                "error": "PUSH_E",
                "channels": {"email": True, "wirepusher": "PUSH_E"},
            }

        with patch.object(
            plugin,
            "_prepare_email_message_and_send",
            return_value={"email": True, "wirepusher": True},
        ):
            resp = plugin.on_api_command("test", {})
            assert resp.get_json() == {
                "result": True,
                "error": None,
                "channels": {"email": True, "wirepusher": True},
            }


@pytest.mark.parametrize(
    "data",
    [
        {"delivery_mode": "wirepusher", "wirepusher_ids": "id1, id2"},
        {"delivery_mode": "both", "wirepusher_ids": "id1,id2,id3,id4,id5,id6"},
        {"delivery_mode": "wirepusher", "wirepusher_ids": ""},
        {"delivery_mode": "wirepusher", "wirepusher_ids": "id1\nid2"},
    ],
)
def test_on_settings_save_rejects_invalid_wirepusher_settings(data):
    plugin = make_plugin()
    with patch("octoprint.plugin.SettingsPlugin.on_settings_save") as mock_save:
        plugin.on_settings_save(dict(data))
    saved_data = mock_save.call_args.args[1]
    assert "delivery_mode" not in saved_data
    assert "wirepusher_ids" not in saved_data


def test_on_settings_save_accepts_valid_wirepusher_settings():
    plugin = make_plugin()
    data = {
        "delivery_mode": "both",
        "wirepusher_ids": "id1,id2",
        "notification_throttle": 30,
    }
    with patch("octoprint.plugin.SettingsPlugin.on_settings_save") as mock_save:
        plugin.on_settings_save(dict(data))
    saved_data = mock_save.call_args.args[1]
    assert saved_data["delivery_mode"] == "both"
    assert saved_data["wirepusher_ids"] == "id1,id2"
    assert saved_data["notification_throttle"] == 30


def test_on_settings_save_allows_email_only_with_empty_ids():
    plugin = make_plugin()
    with patch("octoprint.plugin.SettingsPlugin.on_settings_save") as mock_save:
        plugin.on_settings_save({"delivery_mode": "email", "wirepusher_ids": ""})
    saved_data = mock_save.call_args.args[1]
    assert saved_data["delivery_mode"] == "email"
    assert saved_data["wirepusher_ids"] == ""


def test_delivery_defaults_and_wirepusher_ids_restricted():
    plugin = make_plugin()
    defaults = plugin.get_settings_defaults()
    assert defaults["delivery_mode"] == "email"
    assert defaults["wirepusher_ids"] == ""
    assert defaults["wirepusher_action_url"] == ""
    restricted = plugin.get_settings_restricted_paths()
    assert ["wirepusher_ids"] in restricted["admin"]


def test_on_settings_load_redacts_wirepusher_ids_for_non_admin():
    plugin = make_plugin()
    with patch(
        "octoprint.plugin.SettingsPlugin.on_settings_load",
        return_value={"wirepusher_ids": "secret-id", "delivery_mode": "email"},
    ), patch("octoprint_octotext.current_user", None):
        data = plugin.on_settings_load()
    assert data["wirepusher_ids"] is None
    assert data["delivery_mode"] == "email"
