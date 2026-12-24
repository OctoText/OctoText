/*
 * View model for OctoPrint-Octotext
 *
 * Author: Stephen Berry
 * License: AGPLv3
 */
$(document).ready(function(){
    $('[tool-tip-toggle="tooltip"]').tooltip({
        placement : 'bottom'
    });
});

$(function() {
    function OctoTextViewModel(parameters) {
        var self = this;

        self.settings = parameters[0];

        self.busy = ko.observable(false);

        self.isValidWirePusherIds = function (ids) {
            if (typeof ids !== "string" || ids.length === 0) {
                return false;
            }
            if (/\s/.test(ids)) {
                return false;
            }
            var parts = ids.split(",");
            if (parts.length > 5) {
                return false;
            }
            return parts.every(function (part) {
                return part.length > 0;
            });
        };

        self.onSettingsBeforeSave = function () {
            if (!self.settings || !self.settings.settings) {
                return;
            }
            var settingsContainer = self.settings.settings;
            var allSettings =
                typeof settingsContainer === "function"
                    ? settingsContainer()
                    : settingsContainer;
            var pluginSettings =
                allSettings && allSettings.plugins && allSettings.plugins.OctoText;
            if (!pluginSettings) {
                return;
            }
            var settingValue = function (value) {
                return typeof value === "function" ? value() : value;
            };
            var mode = settingValue(pluginSettings.delivery_mode);
            if (mode !== "wirepusher" && mode !== "both") {
                return;
            }
            var ids = settingValue(pluginSettings.wirepusher_ids) || "";
            if (!self.isValidWirePusherIds(ids)) {
                new PNotify({
                    title: gettext("WirePusher IDs not saved"),
                    title_escape: true,
                    text: gettext("Enter 1 to 5 WirePusher IDs separated by commas, with no spaces or line breaks. The previous delivery mode and IDs were kept."),
                    text_escape: true,
                    type: "error"
                });
            }
        };

        self.sendTestMessage = function() {
            self.busy(true);
            OctoPrint.simpleApiCommand("OctoText", "test", {})
                .done(function(response) {
                    self.busy(false);
                    if (response.result) {
                        new PNotify({
                            title: gettext("Congratulations!"),
                            title_escape: true,
                            text: gettext("A test message was sent to OctoText, everything appears good on our side. Give your service a minute to route the text, email, or push notification to you!"),
                            text_escape: true,
                            type: "success"
                        });
                    } else {
                        var text, notice_type;
                        notice_type = "error";
                        if (response.error === "SNAP") {
                            text = gettext("Test failure in opening your webcam, check your settings!");
                            notice_type = "notice";
                        } else if (response.error === "LOGIN_E") {
                            text = gettext("Failure to login to your email account!");
                            if (response.login) {
                                text += " (" + gettext("Login used:") + " " + response.login + ")";
                            }
                        } else if (response.error === "SENDM_E"){
                            text = gettext("Exception while logging into mail server. Check your login and password.");
                        } else if (response.error === "SMTP_E"){
                            text = gettext("Exception while talking to your mail server, check your SMTP settings.");
                        } else if (response.error === "PUSH_C") {
                            text = gettext("WirePusher is selected, but the WirePusher IDs are missing or invalid. Enter 1 to 5 IDs separated by commas, with no spaces or line breaks.");
                        } else if (response.error === "PUSH_R") {
                            text = gettext("WirePusher rejected the test notification. Check your WirePusher IDs and the daily limit.");
                        } else if (response.error === "PUSH_E") {
                            text = gettext("Could not connect to WirePusher, check the network and your WirePusher IDs.");
                        } else {
                            text = gettext("Test message could not be sent, check log & your settings");
                        }
                        if (response.channels) {
                            if (response.channels.email === true && response.channels.wirepusher !== true) {
                                text = gettext("The email test was sent, but the WirePusher test failed.") + " " + text;
                            } else if (response.channels.wirepusher === true && response.channels.email !== true) {
                                text = gettext("The WirePusher test was sent, but the email test failed.") + " " + text;
                            } else if (response.channels.email !== true && response.channels.wirepusher !== true && response.channels.email !== undefined && response.channels.wirepusher !== undefined) {
                                text = gettext("Both the email and WirePusher tests failed.") + " " + text;
                            }
                        }
                        new PNotify({
                            title: gettext("Test message problem!"),
                            title_escape: true,
                            text: text,
                            text_escape: true,
                            type: notice_type
                        });
                    }
                })
                .fail(function() {
                    self.busy(false);
                });
        };
        // assign the injected parameters, e.g.:
        // self.loginStateViewModel = parameters[0];
        // self.settingsViewModel = parameters[1];

        // TODO: Implement your plugin's view model here.
    }

    /* view model class, parameters for constructor, container to bind to
     * Please see http://docs.octoprint.org/en/master/plugins/viewmodels.html#registering-custom-viewmodels for more details
     * and a full list of the available options.
     */
    OCTOPRINT_VIEWMODELS.push({
        construct: OctoTextViewModel,
        // ViewModels your plugin depends on, e.g. loginStateViewModel, settingsViewModel, ...
        dependencies: [ /* "loginStateViewModel",*/ "settingsViewModel", "navigationViewModel"],
        // Elements to bind to, e.g. #settings_plugin_OctoText, #tab_plugin_OctoText, ...
        elements: ["#settings_plugin_OctoText", "#navbar_plugin_OctoText"]
    });
});
