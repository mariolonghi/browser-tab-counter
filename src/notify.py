"""Notifications through UserNotifications.

Replaces rumps' notifications, which use NSUserNotificationCenter (deprecated
since macOS 11) and fail without a word. Here the app knows whether it is
allowed to notify, so the UI never claims an alert is armed when it can't show.

Only works from the .app bundle; from source everything is a quiet no-op.
"""

from __future__ import annotations

import appinfo

_center = None
_delegate = None


def _get_center():
    global _center, _delegate
    if _center is None and appinfo.is_frozen():
        import objc
        import UserNotifications as UN
        from Foundation import NSObject

        class BTCNotificationDelegate(
                NSObject, protocols=[objc.protocolNamed("UNUserNotificationCenterDelegate")]):
            # Without this, macOS hides our banners while our own dialog is open.
            def userNotificationCenter_willPresentNotification_withCompletionHandler_(
                    self, center, notification, handler):
                handler(UN.UNNotificationPresentationOptionBanner)

        _center = UN.UNUserNotificationCenter.currentNotificationCenter()
        _delegate = BTCNotificationDelegate.alloc().init()     # the center holds it weakly
        _center.setDelegate_(_delegate)
    return _center


def request(done) -> None:
    """Ask permission if macOS hasn't yet; done(allowed) — on ANY thread."""
    center = _get_center()
    if center is None:
        done(True)
        return
    import UserNotifications as UN
    center.requestAuthorizationWithOptions_completionHandler_(
        UN.UNAuthorizationOptionAlert, lambda granted, error: done(bool(granted)))


def send(title: str, body: str) -> None:
    center = _get_center()
    if center is None:
        return
    import UserNotifications as UN

    def post(allowed):
        if not allowed:
            return
        content = UN.UNMutableNotificationContent.alloc().init()
        content.setTitle_(title)
        content.setBody_(body)
        center.addNotificationRequest_withCompletionHandler_(
            UN.UNNotificationRequest.requestWithIdentifier_content_trigger_(
                title, content, None), None)

    request(post)
