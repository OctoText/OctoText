# OctoText - Simple, Easy to use, Free text, email, or push notifications

OctoText will notify you via text, email, or WirePusher push notification on common printer events. The current list of events are:
<ul>
   <li> File uploaded</li>
   <li> Print started</li>
   <li> Print finished</li>
   <li> Print failure </li>
   <li> Print cancel </li>
   <li> Print pause </li>
   <li> Print resume </li>
   <li> Periodic progress updates </li>
   <li> Error (unrecoverable)</li>
</ul>

OctoText will also include a thumbnail of your print if <b> you have loaded [PrusaSlicer Thumbnails](https://github.com/jneilliii/OctoPrint-PrusaSlicerThumbnails)
or [Cura Thumbnails](https://github.com/jneilliii/OctoPrint-UltimakerFormatPackage) plugins</b>.
**This is a change from previous OctoText revisions where OctoText was handling the thumbnails directly.** 
Loading these plugins allows for a better interface with Cura and less redundancy for those that already use the
Prusa and Cura plugins. Just search for 'thumbnail' in the plugin manager to find them.

The thumbnail will only be sent on a print START event.

This release also introduces retries for network outages, where messages will retry for up to 5 minutes. 

An API was introduced in revision 0.3.1, but has been changed drastically. Please use the new API if you would like your
plugins to send custom messages through OctoText. An example plugin that shows how this works can be found 
here: [TextAPI](https://github.com/berrystephenw/OctoPrint-Textapi).

Print Pausing detects "waiting for user messages" that are sent by Prusa printers
on filament run out conditions.

A bug was fixed when webcams are enabled in OctoText, but the cam isn't working (for whatever reason) OctoText didn't send
any notifications. This has been changed so the text portion of the message is still sent along with
a friendly image telling you your webcam is down.

<img width="128" alt="OctoText" src="assets/img/iconfinder_13_1236350.png">
<p>

## Setup

Install via the bundled [Plugin Manager](https://docs.octoprint.org/en/master/bundledplugins/pluginmanager.html)
or manually using this URL:

    https://github.com/OctoText/OctoText/archive/refs/heads/main.zip

The plugin <b><i>requires a Python 3 installation in OctoPrint. </i></b>
If you have an older OctoPrint install and would like to upgrade (after checking to be sure your other plugins are Python 3 compatible) then you can do that by following the instructions here: https://community.octoprint.org/t/upgrade-your-octoprint-install-to-python-3/23973

## Configuration

OctoText can send notifications by email, by WirePusher push notification, or by both. Select the delivery method in the settings page. Email settings appear for email modes, and WirePusher settings appear for WirePusher modes.

### Delivery Method

Use the **Delivery** drop-down in the OctoText settings to choose:

- **Email only:** send notifications by email or carrier email-to-SMS. You need an email account and SMTP settings.
- **WirePusher only:** send push notifications through the WirePusher app. You do not need an email account.
- **Email + WirePusher:** send each notification to both channels.

### Email Setup

In order to send notifications by email, you have to use an email account to send the messages from.
I use the free email service from Microsoft - Outlook.com. I created the email address octotext@outlook.com for the development of the plugin
and it works well. You should NOT use an email account that you care about - the plugin may not be secure and while that will change in the future,
right now your password could be exposed to anyone that knows what to look for and has access to your machine.

Once you have the email account you want to use, you will need the SMTP server settings of that account. For Outlook you can find that under
Settings->sync settings:

<img width="735" alt="Outlook settings" src="https://user-images.githubusercontent.com/44931130/111056048-df5fab00-8449-11eb-8aa8-4807493750d9.png">

### WirePusher Push Notifications

[WirePusher](https://wirepusher.com/) is an app for Android and iPhone that receives push notifications from a web request. OctoText can send its notifications directly to WirePusher.

1. Install the WirePusher app on your phone and open it. The app shows your WirePusher ID on its home screen.
2. Open the OctoText settings and set **Delivery** to **WirePusher only** or **Email + WirePusher**.
3. Enter 1 to 5 WirePusher IDs in the **WirePusher IDs** field, separated by commas. Do not use spaces or line breaks. OctoText sends all IDs in one request.
4. Optional: enter an **Action URL**, such as your OctoPrint URL. When you tap the notification, the phone opens this URL. It must start with `http://` or `https://`.

The notification title is the message subject, and the notification message is the message body.
The free WirePusher plan allows 100 notifications per day.
Webcam snapshots are not sent to WirePusher. If you enable **Email + WirePusher**, snapshots are sent in the email only.
Message titles and text pass through the WirePusher service at wirepusher.com.

### SMS Gateway Addresses

When email delivery is enabled, you also need the destination address for email or text alerts. OctoText sends alerts as standard SMTP email to the address you configure.

> **Note:** Many mobile carriers have shut down or plan to shut down public email-to-SMS gateways. AT&T shut down its email-to-text service on June 17, 2025 ([notice](https://www.att.com/support/article/wireless/KM1061254)). Verizon plans to complete the shutdown of its email-to-text gateways by March 31, 2027 ([notice](https://www.verizon.com/support/vtext-vzwpix-shutdown)). T-Mobile still names its gateway, but users report that messages often fail. Other carriers have closed their gateways too. A gateway can stop working without notice.

* **Carrier gateways:** Check your mobile provider's support pages to see whether your plan still has a working email-to-SMS or email-to-MMS address. Send a test message before you rely on it.

You can also send email notifications only. See "Email setting" below for an example.

SSL and TLS protocols are supported - you must enable SSL if you need to use it for your provider (TLS is the default).

### Gmail Setup
Gmail requires a **Google App Password** (your regular Google account password will not work):

1. Enable **2-Step Verification** at `myaccount.google.com` → **Security**.
2. Open **App passwords** and generate a new App Password (e.g., named `OctoText`).
3. Configure OctoText with:
   - **SMTP gateway:** `smtp.gmail.com`
   - **SMTP port:** `587` (leave SSL unchecked for STARTTLS)
   - **Username and host address:** `<your-gmail-username>` @ `gmail.com`
   - **Email password:** the 16-character App Password (spaces from Google's `xxxx xxxx xxxx xxxx` display format are automatically stripped for `smtp.gmail.com`).

If you would rather receive email notifications in place of a text, then you should simply enter the username and host address in the
destination fields instead of the phone/gateway entries:

<img width="300" alt="Email setting" src="assets/img/email.png">

Once you have entered your settings, use the test button on the settings page to check them. The envelope icon on the OctoPrint front page
also sends a test message. Press it once, wait 30 seconds or so, and you should see your text, email, or push notification (if everything is set correctly).

<img width="313" alt="Test button" src="assets/img/test.png">

### Sample images
<img width="326" alt="OctoText1" src="assets/img/IMG_6024.PNG">
<img width="326" alt="OctoText2" src="assets/img/IMG_6025.PNG">
<br>
<img width="640" alt="Receive Email" src="assets/img/octotext-email.png">
<br>

# Problems?
If you are having trouble with your setup you can post on the discussion board, and I'll get to your question as soon as I can.
Please include a copy of the octoprint log from the logging menu of octoprint after enabling the DEBUG log level. https://github.com/OctoText/OctoText/discussions
# Credits
- Gina Häußge https://github.com/foosel for creating Octoprint and the plugin Pushbullet from which some of this plugin is developed from.
- jneilliii https://github.com/jneilliii for helping me get past some sticky problems in development
- Charlie Powell https://github.com/cp2004 for answering even the dumbest questions on discord.

