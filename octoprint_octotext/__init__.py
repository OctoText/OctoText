# This is the working branch - changes to this version include:
# Redoing how notifications are sent.
#
# The current plan is to implement a thread-queue method
#  New notifications will be put on a queue, which feeds a thread that is running
#  consuming FIFO events to be sent
#  The reason to do it this way is to allow for retries when the network goes away
#  Network (internet interruptions) happen frequently on Starlink, so this should be
#  easy to test.
#
import datetime
import json
import os
import re
import smtplib
import tempfile
import threading
import time
from email.message import EmailMessage
from email.utils import formatdate
from queue import Queue
from threading import Thread
from urllib.parse import urlparse

import flask
import octoprint.events
import octoprint.plugin
import requests
from flask_login import current_user

try:
    from PIL import Image, ImageOps
except ImportError:  # Pillow is optional, snapshots then stay unprocessed
    Image = None
    ImageOps = None

try:
    from octoprint.webcams import get_snapshot_webcam
except ImportError:  # OctoPrint < 1.9.0
    get_snapshot_webcam = None

WIREPUSHER_SEND_URL = "https://wirepusher.com/send"
WIREPUSHER_MAX_IDS = 5
DELIVERY_MODES = ("email", "wirepusher", "both")
RETRYABLE_SEND_ERRORS = ("SMTP_E", "LOGIN_E", "SENDM_E", "PUSH_E")


def validate_wirepusher_ids(raw):
    """Return the WirePusher ID string if valid, otherwise None.

    Valid input is 1 to 5 non-empty IDs separated by commas, with no spaces or
    line breaks. The string is returned unchanged for the API id parameter.
    """
    if not isinstance(raw, str) or not raw:
        return None
    if re.search(r"\s", raw):
        return None
    ids = raw.split(",")
    if not (1 <= len(ids) <= WIREPUSHER_MAX_IDS):
        return None
    if any(not item for item in ids):
        return None
    return raw

# a few globals to save time checking for the existence of plugins


class OctoTextPlugin(
    octoprint.plugin.EventHandlerPlugin,
    octoprint.plugin.ProgressPlugin,
    octoprint.plugin.StartupPlugin,
    octoprint.plugin.SettingsPlugin,
    octoprint.plugin.AssetPlugin,
    octoprint.plugin.SimpleApiPlugin,
    octoprint.plugin.TemplatePlugin,
):
    last_fired = None
    prusa_folder = ""
    cura_folder = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.emailQ = Queue()
        self.wirepusherQ = Queue()

    def _run_queue_worker(self, queue, send_once, label):
        """
        Process jobs for one delivery channel. Each channel has its own thread and
        queue, so a slow or failing SMTP server cannot delay WirePusher notifications.
        Each job is retried up to 5 times for retryable errors.
        Retry-able error codes:
            SMTP_E - for errors setting up the SMTP connection
            LOGIN_E - for errors logging into the host email account
            SENDM_E - error sending email from server
            PUSH_E - connection or server error talking to WirePusher
        A None job stops the worker.
        :return: None
        """
        while True:
            job = queue.get()
            if job is None:
                queue.task_done()
                return
            result = False
            attempts = 0
            first_time = datetime.datetime.now()
            try:
                for attempt in range(6):
                    attempts = attempt + 1
                    result = send_once(job, attempt)
                    if not self._is_retryable_send_error(result):
                        break
                    if attempt == 5:
                        break
                    self._logger.debug(
                        "Retrying %s notification, error %s", label, result
                    )
                    time.sleep(30)
            except Exception:
                self._logger.exception(
                    "Unexpected error while sending %s notification", label
                )
                result = False
            finally:
                queue.task_done()
            elapsed_time = datetime.datetime.now() - first_time
            retries = max(0, attempts - 1)
            if (
                elapsed_time.seconds > 29
            ):  # >= time.sleep(30) says we had at least one delayed notice
                self._logger.debug(
                    "Retries sending message: %s. Time message delayed: %s",
                    retries,
                    elapsed_time,
                )
            self._logger.debug("Send Message result: %s", result)
            throttle = max(
                0, int(self._settings.get(["notification_throttle"]) or 0)
            )
            if throttle > 0:
                time.sleep(throttle)

    def email_message_queue_worker(self):
        """Send queued email notifications, with retries."""

        def send_once(job, retries):
            email_message = job["message"]
            if retries == 0:
                job["_orig_subject"] = email_message["Subject"]
                self._logger.debug(
                    "processing email  %s", email_message["Subject"]
                )
            retry_str = " retries: " + str(retries) if retries > 0 else ""
            del email_message["Subject"]
            email_message["Subject"] = job["_orig_subject"] + retry_str
            return self._send_email_message(email_message)

        self._run_queue_worker(self.emailQ, send_once, "email")

    def wirepusher_queue_worker(self):
        """Send queued WirePusher notifications, with retries."""

        def send_once(job, retries):
            if retries == 0:
                self._logger.debug(
                    "processing WirePusher notification  %s", job.get("title")
                )
            return self._send_wirepusher_notification(job)

        self._run_queue_worker(self.wirepusherQ, send_once, "WirePusher")

    ##~~ SettingsPlugin mixin

    def get_settings_defaults(self):
        return {
            "smtp_port": 587,
            "smtp_name": "smtp.office365.com",
            "smtp_alert": "*ALERT from your PRINTER*",
            "smtp_message": "Your printer is creating something wonderful!",
            "from_address": "",
            "username": "YourEmail",
            "servername": "outlook.com",
            "server_login": "YourEmail@outlook.com",  # obsoleted
            "validate_username": False,
            "server_pass": "not a valid password",
            "phone_numb": "8675309",
            "carrier_address": "example.com",
            "push_message": None,
            "progress_interval": 10,
            "en_progress_time": False,
            "en_progress_fixed_time": False,
            "progress_fixed_minutes": 60,
            "en_progress": False,
            "en_webcam": True,
            "en_printstart": True,
            "en_printend": True,
            "en_upload": True,
            "en_error": True,
            "en_error_printing_only": False,
            "en_printfail": False,
            "en_printpaused": True,
            "en_printresumed": False,
            "subject_prefix": "",
            "include_appearance_prefix": True,
            "show_navbar_button": True,
            "show_fail_cancel": False,
            "mmu_timeout": 0,
            "notification_throttle": 60,
            "use_ssl": False,
            "delivery_mode": "email",
            "wirepusher_ids": "",
            "wirepusher_action_url": "",
        }

    def get_printer_name(self):
        a_name = self._settings.global_get(["appearance", "name"])
        if a_name == "":
            a_name = "OctoText"
        return a_name

    # ~~ PrintProgressPlugin

    current_path = ""
    _last_progress_sent = None
    _is_printing = False

    def on_print_progress(self, storage, path, progress):

        self.current_path = path
        if not self._settings.get(["en_progress"]):
            return

        if progress == 0:
            self._last_progress_sent = None
            return

        if self._settings.get(["en_progress_time"]) or self._settings.get(
            ["en_progress_fixed_time"]
        ):
            return

        # if these two events fire at the same time (printend and progress at 100%) we have two threads that are async
        # to each other that try to send notifications at the same time. This has caused both of these threads to fail
        # on a Pi 4 (not so much on a fast laptop). We default to letting the printend message do the work
        if progress == 100 and self._settings.get(["en_printend"]):
            return
        # occasionally we don't get 99% messages from progress intervals (might be on short prints)
        if progress % int(self._settings.get(["progress_interval"])) == 0:
            if progress == self._last_progress_sent:
                return
            self._last_progress_sent = progress
            printer_name = self.get_printer_name()
            title = f"Print Progress {progress}% finished."
            description = path
            self._prepare_email_message_and_send(
                title, description, printer_name, None, self._settings.get(["en_webcam"])
            )

    ##~~ AssetPlugin mixin

    def get_assets(self):
        # Define your plugin's asset files to automatically include in the
        # core UI here.
        return {"js": ["js/OctoText.js"]}

    def get_template_configs(self):
        return [
            {"type": "navbar", "name": "OctoText", "custom_bindings": True},
            {"type": "settings", "name": "OctoText", "custom_bindings": True},
        ]

    def is_template_autoescaped(self):
        return True

    # access restrictions for sensitive data
    def on_settings_load(self):
        data = octoprint.plugin.SettingsPlugin.on_settings_load(self)

        # only return our restricted settings to admin users - this is only needed for OctoPrint <= 1.2.16
        restricted = ("server_pass", "username", "servername", "wirepusher_ids")
        for r in restricted:
            if r in data and (
                current_user is None
                or current_user.is_anonymous
                or not current_user.has_permission
            ):
                data[r] = None

        return data

    def get_settings_restricted_paths(self):
        # only used in OctoPrint versions > 1.2.16
        return {
            "admin": [
                ["server_pass"],
                ["username"],
                ["servername"],
                ["wirepusher_ids"],
            ]
        }

    def on_settings_save(self, data):

        if "server_pass" in data and not data["server_pass"]:
            data["server_pass"] = None

        if "servername" in data and not data["servername"]:
            data["servername"] = None

        if "username" in data and not data["username"]:
            data["username"] = None

        mode = data.get("delivery_mode", self._settings.get(["delivery_mode"]))
        if mode in ("wirepusher", "both"):
            ids = data.get("wirepusher_ids", self._settings.get(["wirepusher_ids"]))
            if validate_wirepusher_ids(ids) is None:
                self._logger.warning(
                    "Not saving WirePusher settings: IDs must be 1 to 5 "
                    "comma-separated values with no spaces or line breaks"
                )
                # Drop both keys so the last valid mode and IDs stay in place.
                data = dict(data)
                data.pop("wirepusher_ids", None)
                data.pop("delivery_mode", None)

        octoprint.plugin.SettingsPlugin.on_settings_save(self, data)

    def smtp_login_server(self):
        """
        Login to the mail server

        :return:
            first position:
                SMTP_E for errors setting up the SMTP connection
                LOGIN_E for errors logging into the host email account
                None for no error found.
            second position:
                email address of the recipient when there is no error, None otherwise
        """
        global SMTP_server
        name = self._settings.get(["smtp_name"])
        port = self._settings.get(["smtp_port"])
        # message = self._settings.get(["smtp_message"])
        validate = self._settings.get(["validate_username"])
        if validate:
            login = self._settings.get(["username"]) or ""
        else:
            login = self._format_address(
                self._settings.get(["username"]),
                self._settings.get(["servername"]),
            )

        passw = self._settings.get(["server_pass"])
        if passw and (name or "").strip().lower() == "smtp.gmail.com":
            passw = passw.replace(" ", "")
        phone_numb = self._settings.get(["phone_numb"])
        carrier_addr = self._settings.get(["carrier_address"])
        # alert = self._settings.get(["smtp_alert"])
        self._logger.debug(name)
        self._logger.debug(port)

        # setup the server with the SMTP address/port
        try:
            self._logger.debug("before server smtplib")
            if self._settings.get(["use_ssl"]):
                SMTP_server = smtplib.SMTP_SSL(name, port, timeout=5)
                SMTP_server.ehlo()
            else:
                SMTP_server = smtplib.SMTP(name, port, timeout=5)
                error = SMTP_server.starttls()
                self._logger.debug("startttls() %s", error)
            self._logger.debug("SMTP_server %s", SMTP_server)
        except Exception as e:
            self._logger.exception("Exception while talking to your mail server %s", e)
            return ["SMTP_E", None]

        # login to the mail account
        self._logger.debug("Attempting SMTP login as: %s", login)
        if (
            passw
        ):  # Only use SMTP auth if the password has been supplied, skip if blank - issue #91
            self._logger.debug("Password supplied, attempting to log into mail server")
            try:
                SMTP_server.login(login, passw)
            except Exception as e:
                self._logger.exception(
                    "Exception while logging into mail server as '%s': %s", login, e
                )
                SMTP_server.quit()
                return ["LOGIN_E", None]
        else:
            self._logger.debug(
                "Password not supplied, proceeding without SMTP authentication."
            )

        email_addr = f"{phone_numb}@{carrier_addr}"
        return [None, email_addr]

    @staticmethod
    def _format_address(local_part, domain):
        local_part = local_part or ""
        domain = domain or ""
        if local_part and domain:
            return f"{local_part}@{domain}"
        return local_part

    def _get_from_address(self):
        from_addr = (self._settings.get(["from_address"]) or "").strip()
        if from_addr:
            return from_addr
        if self._settings.get(["validate_username"]):
            return self._settings.get(["username"]) or ""
        return self._format_address(
            self._settings.get(["username"]),
            self._settings.get(["servername"]),
        )

    def _get_delivery_mode(self):
        mode = (self._settings.get(["delivery_mode"]) or "email").strip().lower()
        if mode not in DELIVERY_MODES:
            mode = "email"
        return mode

    def _email_enabled(self):
        return self._get_delivery_mode() in ("email", "both")

    def _wirepusher_enabled(self):
        return self._get_delivery_mode() in ("wirepusher", "both")

    @staticmethod
    def _is_retryable_send_error(result):
        return result in RETRYABLE_SEND_ERRORS

    def _get_wirepusher_action_url(self):
        raw = self._settings.get(["wirepusher_action_url"])
        if raw is None:
            return None
        if not isinstance(raw, str):
            self._logger.warning(
                "Ignoring WirePusher action URL: it is not a string"
            )
            return None
        action = raw.strip()
        if not action:
            return None
        try:
            parsed = urlparse(action)
        except ValueError:
            parsed = None
        if (
            parsed is not None
            and parsed.scheme.lower() in ("http", "https")
            and parsed.netloc
        ):
            return action
        self._logger.warning(
            "Ignoring WirePusher action URL: it must start with http:// or https://"
        )
        return None

    def _build_wirepusher_job(self, title, message):
        return {
            "title": title,
            "message": message,
            "action": self._get_wirepusher_action_url(),
            "ids": validate_wirepusher_ids(
                self._settings.get(["wirepusher_ids"])
            ),
        }

    def _build_email_message(self, subject, content, image_path=""):
        email_message = EmailMessage()

        cc_set = self._settings.get(["cc_field"])
        if cc_set is not None:
            cc_set = cc_set.replace("\n", "")
            cc_set = cc_set.replace(" ", "")
            cc_set = cc_set.split(",")
            self._logger.debug("Cc: settings - %s", cc_set)
            email_message["Cc"] = cc_set

        phone_numb = self._settings.get(["phone_numb"])
        carrier_addr = self._settings.get(["carrier_address"])
        email_message["Subject"] = subject
        email_message["From"] = self._get_from_address()
        email_message["To"] = f"{phone_numb}@{carrier_addr}"
        email_message["Date"] = formatdate(localtime=True)
        email_message.set_content(content, charset="utf-8")
        if image_path != "":
            try:
                with open(image_path, "rb") as fp:
                    filename = (
                        datetime.datetime.now().isoformat(timespec="minutes") + ".jpg"
                    )
                    email_message.add_attachment(
                        fp.read(), maintype="image", subtype="jpg", filename=filename
                    )
            except Exception as e:
                self._logger.exception(
                    "Exception while opening file for snapshot, %s", e
                )
        return email_message

    def _prepare_email_message_and_send(
        self, title, body, sender=None, thumbnail=None, send_image=True, direct_send=False
    ):
        """
        Prepare a notification and put one job per enabled channel into the queue,
        or send the enabled channels directly (for the test button).

        Email uses the SMTP account and can attach a webcam snapshot.
        WirePusher sends the title as the notification title and the body as the message.

        :param title: notification title
        :param body: notification body
        :param sender: sender label added to the body
        :param thumbnail: thumbnail image path (email only)
        :param send_image: boolean True to allow a webcam snapshot (email only)
        :param direct_send: boolean True to send now instead of queueing
        :return: for queued sends, True or "SNAP"; for direct sends, a dict of
                 channel name to True or an error code
        """
        mode = self._get_delivery_mode()
        send_email = mode in ("email", "both")
        send_wirepusher = mode in ("wirepusher", "both")
        self._logger.debug(
            "Preparing notification '%s' and adding to Notification-Queue", title
        )
        self._logger.debug(
            "Delivery mode %s, enable webcam setting %s",
            mode,
            self._settings.get(["en_webcam"]),
        )

        result = True
        delete_image_after_sent = False
        if sender is None:
            sender = "OctoText"

        image_path = ""
        if send_email:
            if thumbnail is not None:
                image_path = thumbnail
            elif self._settings.get(["en_webcam"]) is False or send_image is False:
                image_path = ""
            else:
                image_path_dict = (
                    self._create_image_path_from_snapshot() if send_image else None
                )
                if image_path_dict:
                    image_path = image_path_dict["path"]
                    result = image_path_dict["result"]
                    if result == "DELETE_IMAGE_AFTER_SENT":
                        delete_image_after_sent = True

        appearance_name_prefix = ""
        if self._settings.get(["include_appearance_prefix"]):
            appearance_name = self.get_printer_name()
            appearance_name_prefix = appearance_name + ": "
            self._logger.debug("Appearance name (subject): %s", appearance_name)

        if body is None:
            body = ""

        title_text = (
            (self._settings.get(["subject_prefix"]) or "")
            + appearance_name_prefix
            + title
        )
        # Email and push use the same text: title is the subject, body is the message.
        message_text = body + " Message sent from: " + sender
        email_message = None
        if send_email:
            email_message = self._build_email_message(
                title_text, message_text, image_path
            )
            if delete_image_after_sent and image_path:
                try:
                    os.remove(image_path)
                except Exception as e:
                    self._logger.exception(
                        "Could not remove temporary snapshot file %s e:%s",
                        image_path,
                        e,
                    )
        wirepusher_job = (
            self._build_wirepusher_job(title_text, message_text)
            if send_wirepusher
            else None
        )

        if direct_send:
            results = {}
            if email_message is not None:
                results["email"] = self._send_email_message(email_message)
            if wirepusher_job is not None:
                results["wirepusher"] = self._send_wirepusher_notification(
                    wirepusher_job
                )
            return results

        if email_message is not None:
            self.emailQ.put({"message": email_message})
        if wirepusher_job is not None:
            self.wirepusherQ.put(wirepusher_job)
        return result

    def _send_wirepusher_notification(self, job):
        """Send one WirePusher API call with the ID string as configured.

        Returns True on success, "PUSH_E" for retryable connection or server errors,
        "PUSH_R" for rejected requests, and "PUSH_C" for missing or invalid IDs.
        """
        ids = job.get("ids")
        if not ids:
            self._logger.warning(
                "WirePusher IDs are missing or invalid; use 1 to 5 IDs "
                "separated by commas, with no spaces or line breaks"
            )
            return "PUSH_C"
        data = {
            "id": ids,
            "title": job.get("title") or "",
            "message": job.get("message") or "",
        }
        action = job.get("action")
        if action:
            data["action"] = action
        try:
            # POST keeps the IDs in the form body, not in a URL or request logs.
            response = requests.post(
                WIREPUSHER_SEND_URL,
                data=data,
                headers={"User-Agent": "OctoText"},
                timeout=10,
            )
        except requests.RequestException as e:
            self._logger.warning(
                "WirePusher connection error: %s", e.__class__.__name__
            )
            return "PUSH_E"
        if response.status_code >= 500 or response.status_code == 408:
            self._logger.warning(
                "WirePusher server error: HTTP %s", response.status_code
            )
            return "PUSH_E"
        if response.status_code != 200:
            self._logger.warning(
                "WirePusher rejected the request: HTTP %s", response.status_code
            )
            return "PUSH_R"
        try:
            payload = json.loads(response.content)
        except (TypeError, ValueError):
            payload = None
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, dict):
            self._logger.warning("WirePusher returned an unexpected response")
            return "PUSH_R"
        failed_statuses = [
            str(results.get(target))
            for target in ids.split(",")
            if results.get(target) != "success"
        ]
        if failed_statuses:
            self._logger.warning(
                "WirePusher did not confirm all notifications: %s",
                ", ".join(failed_statuses),
            )
            return "PUSH_R"
        return True

    @staticmethod
    def _extract_email_body(email_message):
        try:
            if email_message.is_multipart():
                for part in email_message.walk():
                    if part.get_content_type() != "text/plain":
                        continue
                    if "attachment" in str(part.get("Content-Disposition", "")):
                        continue
                    content = part.get_content()
                    return content if isinstance(content, str) else str(content)
                return ""
            content = email_message.get_content()
            return content if isinstance(content, str) else str(content)
        except Exception:
            payload = email_message.get_payload(decode=True)
            if isinstance(payload, bytes):
                return payload.decode("utf-8", errors="replace")
            return ""

    def _get_snapshot_source(self):
        if get_snapshot_webcam is None:  # OctoPrint < 1.9.0
            snapshot_url = self._settings.global_get(["webcam", "snapshot"])
            if not snapshot_url:
                return None

            def take_snapshot():
                response = requests.get(
                    snapshot_url, verify=False, stream=True, timeout=5
                )
                response.raise_for_status()
                return response.iter_content(chunk_size=1024)

            return (
                take_snapshot,
                self._settings.global_get_boolean(["webcam", "flipH"]),
                self._settings.global_get_boolean(["webcam", "flipV"]),
                self._settings.global_get_boolean(["webcam", "rotate90"]),
            )

        webcam = get_snapshot_webcam()
        if webcam is None or not webcam.config.canSnapshot:
            return None

        return (
            lambda: webcam.providerPlugin.take_webcam_snapshot(webcam.config.name),
            webcam.config.flipH,
            webcam.config.flipV,
            webcam.config.rotate90,
        )

    # load the snapshot image from camera, rotate and store the image into the filesystem. return the image path
    # location return dict( path:thePath, result:"SNAP")
    def _create_image_path_from_snapshot(self):
        try:
            snapshot_source = self._get_snapshot_source()
            if snapshot_source is None:
                return None

            take_snapshot, hflip, vflip, rotate = snapshot_source

            # reading webcam snapshot image
            tempFile = tempfile.NamedTemporaryFile(delete=False, suffix=".jpg")
            for chunk in take_snapshot():
                tempFile.write(chunk)
            tempFile.close()

            self._logger.debug("Webcam tempfile %s", tempFile.name)

            # flip or rotate as needed
            self._process_snapshot(tempFile.name, hflip, vflip, rotate)

            return {"path": tempFile.name, "result": "DELETE_IMAGE_AFTER_SENT"}
        except Exception as e:
            self._logger.exception("Exception while fetching snapshot from webcam: %s", e)
            # send message without webcam snapshot (enabled but not available)
            path = self._basefolder + "/static/img/offline.jpg"
            return {"path": path, "result": "SNAP"}

    # Send the email to the smtp-server
    def _send_email_message(self, email_message):
        # login to the SMTP account and mail server
        error, email_addr = self.smtp_login_server()

        if error is not None:
            return error

        try:
            SMTP_server.send_message(email_message)
            # SMTP_server.sendmail(
            #     email_message["From"], email_message["To"], email_message.as_string()
            # )
            SMTP_server.quit()
        except Exception as e:
            self._logger.exception(
                "Exception while logging into SMTP server(send_email_message) %s", e
            )
            return "SENDM_E"
        return True

    # this code will rotate or flip the image based on the webcam settings
    def _process_snapshot(self, snapshot_path, hflip, vflip, rotate):
        if not hflip and not vflip and not rotate:
            return

        if Image is None:
            self._logger.warning("Pillow is not installed, sending the snapshot unprocessed")
            return

        try:
            with Image.open(snapshot_path) as image:
                processed = image
                if hflip:
                    processed = ImageOps.mirror(processed)
                if vflip:
                    processed = ImageOps.flip(processed)
                if rotate:
                    processed = processed.rotate(90, expand=True)

                if processed.mode not in ("L", "RGB"):
                    processed = processed.convert("RGB")

                processed.save(snapshot_path)
        except Exception:
            self._logger.exception(
                "Could not rotate/flip the snapshot, sending it unprocessed"
            )

    def is_api_protected(self):
        return True

    def get_api_commands(self):
        return {"test": []}  # dictionary of acceptable commands

    # Called by OctoPrint upon a POST request to /api/plugin/<plugin identifier>.
    # command will contain one of the commands as specified via get_api_commands(),
    # data will contain the full request body parsed from JSON into a Python dictionary.
    #
    # format of post request from the frontend:
    # OctoPrint.simpleApiCommand("OctoText", "test", {});
    def on_api_command(self, command, data):
        self._logger.debug("Got an API command: %s, data: %s", command, data)

        if command == "test":
            self._logger.debug("The test button was pressed...")

            try:
                self._logger.debug("Sending text with image")

                result = self._prepare_email_message_and_send(
                    "Test from the OctoText Plugin.",
                    self._settings.get(["smtp_message"]),
                    sender="OctoText",
                    direct_send=True,
                )
            except Exception as e:
                self._logger.exception("Exception while sending text, %s", e)
                return flask.make_response(flask.jsonify(result=False, error="SMTP_E"))

            self._logger.debug("Result returned from notification send %s", result)
            failed = {
                name: code for name, code in result.items() if code is not True
            }
            success = not failed
            error = next(iter(failed.values()), None)

            payload = {"result": success, "error": error, "channels": result}
            if error == "LOGIN_E":
                payload["login"] = (
                    (self._settings.get(["username"]) or "")
                    if self._settings.get(["validate_username"])
                    else self._format_address(
                        self._settings.get(["username"]),
                        self._settings.get(["servername"]),
                    )
                )

            return flask.make_response(flask.jsonify(**payload))

    def receive_api_command(self, command, data, permissions=None):
        """
        Api messages from other plugins are received on this callback. A properly formatted EmailMessage is expected
        as a data parameter.

        :param command: "OctoText" string
        :param data: EmailMessage()
        :param permissions: None
        :return: True/False
        """

        if command != self._identifier:
            return

        self._logger.debug("received a message command: %s", command)

        # TODO check the data before we put it on the queue
        # there is no way to notify the caller that there was an error so just log the
        # issues
        # subject and to are required!

        email_message = data

        subject = email_message["Subject"]
        if subject is None:
            return False

        if self._email_enabled():
            if email_message["From"] is None:
                email_message["From"] = self._get_from_address()

            if email_message["To"] is None:
                email_message["To"] = self._format_address(
                    self._settings.get(["phone_numb"]),
                    self._settings.get(["carrier_address"]),
                )
            self.emailQ.put({"message": email_message})

        if self._wirepusher_enabled():
            self.wirepusherQ.put(
                self._build_wirepusher_job(
                    str(subject), self._extract_email_body(email_message)
                )
            )

        return True

    # testing logging and proper startup of passed values in settings forms
    def on_after_startup(self):

        self._logger.info("--------------------------------------------")
        self._logger.info("OctoText started: %s", self._plugin_version)
        self._logger.info(
            "SMTP Name: %s, SMTP port: %s, SMTP message: %s, server login: %s",
            self._settings.get(["smtp_name"]),
            self._settings.get(["smtp_port"]),
            self._settings.get(["smtp_message"]),
            self._format_address(
                self._settings.get(["username"]),
                self._settings.get(["servername"]),
            ),
        )
        # on loading of plugin look for the existence of the prusa or cura thumbnail plugins

        self.prusa_folder = self.get_plugin_data_folder().replace(
            "OctoText", "prusaslicerthumbnails"
        )
        self.cura_folder = self.get_plugin_data_folder().replace(
            "OctoText", "UltimakerFormatPackage"
        )
        if os.path.exists(self.prusa_folder):
            self._logger.info("Prusa thumbnail loaded: %s", self.prusa_folder)
        if os.path.exists(self.cura_folder):
            self._logger.info("Cura thumbnails loaded: %s", self.cura_folder)
        self._logger.info("--------------------------------------------")
        Thread(target=self.email_message_queue_worker, daemon=True).start()
        Thread(target=self.wirepusher_queue_worker, daemon=True).start()

        # TODO Not needed,  only helper-function allowed: self._plugin_manager.register_message_receiver(self.receive_api_command)

    # ~~ callback for pause initiated by the printer (very specific to Prusa)
    # to test the strings being received by the Pi put this in the console: !!DEBUG:send echo:busy: paused for user

    def AlertWaitingForUser(self, comm, line, *args, **kwargs):
        if self.last_fired is not None:
            right_now = datetime.datetime.now()
            how_long = right_now - self.last_fired
            # self._logger.debug(
            #    f"last fired {last_fired}, right_now {right_now} seconds {how_long.seconds}"
            # )
            mmutimeout = int(self._settings.get(["mmu_timeout"]))
            # any setting less than 30 seconds disables the check
            if mmutimeout < 30:
                return line
            if how_long.seconds < mmutimeout:
                return line
        if "echo:busy: paused for user" in line:
            self._logger.info("State ID: %s", self._printer.get_state_id())
            if self._printer.get_state_id() == "PRINTING":
                self.last_fired = datetime.datetime.now()
                payload = dict([("name", "printer"), ("user", "system")])
                self.on_event(octoprint.events.Events.PRINT_PAUSED, payload)
        return line

    def find_thumbnail(self, filename):

        thumb_filename = None
        prusa_thumb_filename = (
            self.prusa_folder + "/" + filename.replace(".gcode", ".png")
        )
        cura_thumb_filename = self.cura_folder + "/" + filename.replace(".gcode", ".png")

        if os.path.exists(prusa_thumb_filename):
            thumb_filename = prusa_thumb_filename
        elif os.path.exists(cura_thumb_filename):
            thumb_filename = cura_thumb_filename
        self._logger.debug("thumbnail filename path is: %s", thumb_filename)
        if thumb_filename is not None and os.path.exists(thumb_filename):
            self._logger.debug("thumbnail exists! using image in notifications")
        return thumb_filename

    # ~~ thread for time based notification
    # setting the flag stopme will cause the thread to exit
    def _uses_progress_thread(self):
        return bool(
            self._settings.get(["en_progress_time"])
            or self._settings.get(["en_progress_fixed_time"])
        )

    def time_thread(self, stopme):
        if self._settings.get(["en_progress_fixed_time"]):
            minutes = int(self._settings.get(["progress_fixed_minutes"]) or 60)
            interval = max(60, minutes * 60)
            self._logger.debug("Fixed progress interval: %s seconds", interval)
            while not stopme.is_set():
                if stopme.wait(interval):
                    return
                progr = self._printer.get_current_data()["progress"]
                pt_current = progr.get("printTimeLeft")
                printer_name = self.get_printer_name()
                if pt_current is not None and pt_current > 0:
                    time_left = datetime.timedelta(seconds=int(pt_current))
                    title = "Print Progress " + str(time_left) + " time to finish."
                else:
                    title = "Print Progress update."
                description = self.current_path
                self._prepare_email_message_and_send(
                    title,
                    description,
                    printer_name,
                    None,
                    self._settings.get(["en_webcam"]),
                )
            return

        ptl = None
        while ptl is None:
            if stopme.wait(1):
                return
            progr = self._printer.get_current_data()["progress"]
            ptl = progr.get("printTimeLeft")
        self._logger.debug("progress: %s", ptl)
        while not stopme.is_set():
            progr = self._printer.get_current_data()["progress"]
            print_time = progr.get("printTime") or 0
            print_time_left = progr.get("printTimeLeft")
            if print_time_left is None or print_time_left <= 0:
                self._logger.debug("Exiting time thread!")
                return
            total_time = print_time + print_time_left
            interval = (
                int(self._settings.get(["progress_interval"])) / 100 * int(total_time)
            )
            interval = max(1, int(interval))
            self._logger.debug("interval: %s", interval)
            if stopme.wait(interval):
                return

            # send the message to the queue
            progr = self._printer.get_current_data()["progress"]
            pt_current = progr.get("printTimeLeft")
            if pt_current is None or pt_current <= 0 or stopme.is_set():
                self._logger.debug("Exiting time thread!")
                return
            # progress = int((pt_current / ptl) * 100)
            time_left = datetime.timedelta(seconds=int(pt_current))
            self._logger.debug("Print time left %s", time_left)
            printer_name = self.get_printer_name()
            # title = "Print Progress " + str(progress) + " percent left."
            title = "Print Progress " + str(time_left) + " time to finish."
            description = self.current_path

            self._prepare_email_message_and_send(
                title, description, printer_name, None, self._settings.get(["en_webcam"])
            )
        return

    # ~~ Simple function to start and stop the time thread
    stopme = threading.Event()

    def manage_progress_thread(self, stop=False):
        self.stopme.set()
        if stop:
            return
        self.stopme = threading.Event()
        Thread(target=self.time_thread, daemon=True, args=(self.stopme,)).start()
        return

    # ~~ EventPlugin API

    def on_event(self, event, payload):

        noteType = title = description = None
        do_cam_snapshot = True
        thumbnail_filename = None

        if event == octoprint.events.Events.UPLOAD:

            if not self._settings.get(["en_upload"]):
                return

            file = payload["name"]
            target = payload["path"]
            path_to_thumbnail = self.find_thumbnail(file)
            self._logger.debug("Upload event - thumbnail filename %s", path_to_thumbnail)
            noteType = True
            title = "A file was uploaded "
            description = "{file} was uploaded {targetString}".format(
                file=file, targetString="to SD" if target == "sd" else "locally"
            )
            do_cam_snapshot = False  # don't really want a snapshot for this

        elif event == octoprint.events.Events.PRINT_STARTED:

            self._is_printing = True
            self._last_progress_sent = None
            # Start time-based progress thread regardless of whether print-start email is enabled
            if self._settings.get(["en_progress"]) and self._uses_progress_thread():
                self.manage_progress_thread()

            if not self._settings.get(["en_printstart"]):
                return

            self._logger.debug("Print started event: %s", payload)
            file = os.path.basename(payload["name"])
            origin = payload["origin"]

            noteType = True
            title = "Print job started"
            description = "{file} has started printing {originString}.".format(
                file=file, originString="from SD" if origin == "sd" else "locally"
            )
            thumbnail_filename = self.find_thumbnail(file)

        elif event == octoprint.events.Events.PRINT_DONE:

            self._is_printing = False
            if self._uses_progress_thread():
                self.manage_progress_thread(stop=True)

            if not self._settings.get(["en_printend"]):
                return

            file = os.path.basename(payload["name"])
            elapsed_time = datetime.timedelta(seconds=int(payload["time"]))

            self._logger.debug("Event received: %s, print done: %s", event, file)
            noteType = True
            title = "Print job finished"
            description = (
                f"{file} \n\rfinished printing, elapsed time: {elapsed_time}."
            )

        elif event == octoprint.events.Events.ERROR:

            was_printing = (
                self._is_printing
                or self._printer.is_printing()
                or self._printer.is_paused()
            )
            self._is_printing = False
            if self._uses_progress_thread():
                self.manage_progress_thread(stop=True)

            if not self._settings.get(["en_error"]):
                return

            if self._settings.get(["en_error_printing_only"]) and not was_printing:
                self._logger.debug(
                    "Ignoring printer error while not printing: %s",
                    payload.get("error"),
                )
                return

            error = payload["error"]

            noteType = True
            title = "Printer ERROR!"
            description = f" {error}"
            self._logger.debug("Event received: %s, print error: %s", event, error)

        elif event == octoprint.events.Events.PRINT_CANCELLED:

            self._is_printing = False
            if self._uses_progress_thread():
                self.manage_progress_thread(stop=True)

            if not self._settings.get(["show_fail_cancel"]):
                return
            if self._settings.get(["en_printfail"]) == "Fail":
                return

            settingf = self._settings.get(["en_printfail"])
            self._logger.debug("Event received: %s, print fail: %s", event, settingf)
            name = payload["name"]
            try:
                user = payload["user"]
            except Exception:
                user = "system"

            noteType = True
            title = "Print canceled by " + user
            description = f"file: {name}"

        elif event == octoprint.events.Events.PRINT_FAILED:

            self._is_printing = False
            if self._uses_progress_thread():
                self.manage_progress_thread(stop=True)

            if not self._settings.get(["show_fail_cancel"]):
                return
            if self._settings.get(["en_printfail"]) == "Cancel":
                return

            settingf = self._settings.get(["en_printfail"])
            self._logger.debug("Event received: %s, print fail: %s", event, settingf)
            reason = payload["reason"]
            name = payload["name"]
            time = payload["time"]
            time = str(int(time))  # time is a float

            noteType = True
            title = "Print Fail after " + time + " seconds"
            description = f"{reason} file: {name}"

        elif event == octoprint.events.Events.PRINT_PAUSED:

            if not self._settings.get(["en_printpaused"]):
                return

            pay_name = payload["name"]
            # when a plugin initiates a pause, there is no user and an exception is thrown
            # when accessing the keyword
            try:
                user = payload["user"]
            except Exception:
                try:
                    user = payload["owner"]
                except Exception:
                    user = "System"

            time = datetime.datetime.now().isoformat(sep=" ", timespec="minutes")

            noteType = True
            title = "Print Paused by " + user + " at " + time
            if pay_name == "printer":
                description = "Pause for user detected. Out of Filament?"
            else:
                description = f"file: {pay_name}"
            self._logger.debug(
                "Print paused args notetype: %s, name:%s, title %s, description %s",
                noteType,
                pay_name,
                title,
                description,
            )

        elif event == octoprint.events.Events.PRINT_RESUMED:

            if not self._settings.get(["en_printresumed"]):
                return

            pay_name = payload["name"]
            try:
                user = payload["user"]
            except Exception:
                try:
                    user = payload["owner"]
                except Exception:
                    user = "System"

            time = datetime.datetime.now().isoformat(sep=" ", timespec="minutes")

            noteType = True
            title = "Resumed by " + user + " at " + time
            description = f"file: {pay_name}"
            self._logger.debug(
                "Print resumed args notetype: %s, name:%s, title %s, description %s",
                noteType,
                pay_name,
                title,
                description,
            )

        if noteType is None:
            return

        printer_name = self.get_printer_name()

        self._prepare_email_message_and_send(
            title, description, printer_name, thumbnail_filename, do_cam_snapshot
        )

    ##~~ Softwareupdate hook

    def get_update_information(self):
        # Define the configuration for your plugin to use with the Software Update
        # Plugin here. See https://docs.octoprint.org/en/master/bundledplugins/softwareupdate.html
        # for details.
        return {
            "OctoText": {
                "displayName": "OctoText",
                "displayVersion": self._plugin_version,
                "type": "github_release",
                "user": "OctoText",
                "repo": "Octotext",
                "current": self._plugin_version,
                "stable_branch": {
                    "name": "Stable",
                    "branch": "main",
                    "comittish": ["main"],
                },
                "prerelease_branches": [
                    {
                        "name": "Release Candidate",
                        "branch": "rc",
                        "comittish": ["rc", "main"],
                    }
                ],
                "pip": "https://github.com/OctoText/OctoText/archive/{target_version}.zip",
            }
        }


__plugin_name__ = "OctoText"

__plugin_pythoncompat__ = ">=3.7,<4"


def __plugin_load__():
    global __plugin_implementation__
    __plugin_implementation__ = OctoTextPlugin()

    # https://docs.octoprint.org/en/master/plugins/helpers.html#helpers
    global __plugin_helpers__
    __plugin_helpers__ = dict(send_email=__plugin_implementation__.receive_api_command)

    global __plugin_hooks__
    __plugin_hooks__ = {
        "octoprint.plugin.softwareupdate.check_config": __plugin_implementation__.get_update_information,
        "octoprint.comm.protocol.gcode.received": __plugin_implementation__.AlertWaitingForUser,
    }

