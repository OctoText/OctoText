---
layout: plugin

id: OctoText
title: OctoPrint-Octotext
description: Send text, email, or push notifications on common printer events
authors:
- Stephen Berry
license: AGPLv3

# TODO
date: 2021-03-26

homepage: https://github.com/OctoText/OctoText
source: https://github.com/OctoText/OctoText
archive: "https://github.com/OctoText/OctoText/archive/refs/heads/main.zip"

# TODO
# Set this to true if your plugin uses the dependency_links setup parameter to include
# library versions not yet published on PyPi. SHOULD ONLY BE USED IF THERE IS NO OTHER OPTION!
#follow_dependency_links: false

# TODO
tags:
- octotext
- printer status
- email
- text
- notification

# TODO
screenshots:
- url: /assets/img/plugins/OctoText/IMG_6025.PNG
  alt: Webcam integration
  caption: Text message received
- url: /assets/img/plugins/OctoText/IMG_6024.PNG
  alt: Touch UI
  caption: Touch UI
- url: /assets/img/plugins/OctoText/settings.PNG
  alt: Settings page
  caption: Settings page


# TODO
featuredimage: /assets/img/plugins/OctoText/octotext-email.PNG

# TODO
# You only need the following if your plugin requires specific OctoPrint versions or
# specific operating systems to function - you can safely remove the whole
# "compatibility" block if this is not the case.

compatibility:

  # List of compatible versions
  #
  # A single version number will be interpretated as a minimum version requirement,
  # e.g. "1.3.1" will show the plugin as compatible to OctoPrint versions 1.3.1 and up.
  # More sophisticated version requirements can be modelled too by using PEP440
  # compatible version specifiers.
  #
  # You can also remove the whole "octoprint" block. Removing it will default to all
  # OctoPrint versions being supported.

  octoprint:
  - 1.4.0

  # List of compatible operating systems
  #
  # Valid values:
  #
  # - windows
  # - linux
  # - macos
  # - freebsd
  #
  # There are also two OS groups defined that get expanded on usage:
  #
  # - posix: linux, macos and freebsd
  # - nix: linux and freebsd
  #
  # You can also remove the whole "os" block. Removing it will default to all
  # operating systems being supported.

  os:
  - linux
  - windows
  - macos
  - freebsd

  # Compatible Python version
  #
  # Plugins should aim for compatibility for Python 2 and 3 for now, in which case the value should be ">=2.7,<4".
  #
  # Plugins that only wish to support Python 3 should set it to ">=3,<4".
  #
  # If your plugin only supports Python 2 (worst case, not recommended for newly developed plugins since Python 2
  # is EOL), leave at ">=2.7,<3" - be aware that your plugin will not be allowed to register on the
  # plugin repository if it only support Python 2.

  python: ">=3.7,<4"

---
# OctoText - Simple, Easy to use, Free text, email, or push notifications
OctoText is a notification plugin that will send you a text, email, or WirePusher push notification on configurable printer events. You can use an email account, the WirePusher app, or both. The printer status - along with a webcam snapshot if configured - will be sent through the channels you select.

OctoText is not a service, you will never be charged and your settings are only stored on the device it is installed on. Notifications are sent through your email provider or the WirePusher service.

## Get optionally notified on the following printer events:
<ul>
   <li> File uploaded</li>
   <li> Print started</li>
   <li> Print done</li>
   <li> Print failure </li>
   <li> Peroidic progress updates </li>
   <li> Error (unrecoverable)</li>
</ul>

# OctoText plugin installation
OctoText can send notifications by email, by WirePusher push notification, or by both.

1. Install the plugin via the [Plugin Manager](https://docs.octoprint.org/en/master/bundledplugins/pluginmanager.html)
2. Open the settings tab in OctoPrint and choose a **Delivery** method: **Email only**, **WirePusher only**, or **Email + WirePusher**.
3. For email: choose an existing email account or set up a new one for the plugin. A free service such as Microsoft Outlook works. The email host must allow SMTP connections. Enter the SMTP gateway and port (Outlook uses smtp.office365.com and 587), the sender email address, and the password. The password is stored securely on the OctoPrint server and is only sent to your email provider.
4. For WirePusher: install the [WirePusher](https://wirepusher.com/) app on your phone, open it, and copy the ID shown on its home screen. Enter 1 to 5 IDs in **WirePusher IDs**, separated by commas. Do not use spaces or line breaks. Optionally enter an **Action URL**, such as your OctoPrint URL. Webcam snapshots are not sent to WirePusher.
5. Optionally modify the "Message" setting for the test.
6. For a text message by email, enter the phone number and the destination address (a carrier email-to-SMS gateway, if your carrier still offers one, or the forwarding address of an email-to-SMS service). Many carriers have shut down their email-to-SMS gateways, so check your provider first. For an email destination enter the username and host.com address.
7. If email is enabled and you are going to use the webcam - test the snapshot setting first!
8. Press the test button!

That's it! You will get feedback relatively quickly if the notification was configured correctly.
The only error case that we cannot detect easily is a bad destination address of a text or email. The test button reports WirePusher errors.

# Problems?
If you are having trouble with your setup, you can post on the discussion board and I'll get to your question as soon as I can. Please include a copy of the octoprint log from the logging menu of octoprint. https://github.com/OctoText/OctoText/discussions

<img width="128" alt="OctoText" src="/assets/img/plugins/OctoText/iconfinder_13_1236350.png">
