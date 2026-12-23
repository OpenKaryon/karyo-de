// SPDX-License-Identifier: GPL-3.0-or-later
#include "temporarydesktop.h"
#include "wayland-karyo-temporary-desktop-v1-client-protocol.h"

#include <QGuiApplication>
#include <QTimer>
#include <QWindow>
#include <QtWaylandClient/private/qwaylandwindow_p.h>
#include <wayland-client.h>

struct TemporaryDesktopListeners {
    static void global(void *data, wl_registry *registry, uint32_t name,
                       const char *interface, uint32_t) {
        auto *self = static_cast<TemporaryDesktop *>(data);
        if (qstrcmp(interface, karyo_temporary_desktop_manager_v1_interface.name)
                || self->m_manager) return;
        self->m_managerName = name;
        self->m_manager = static_cast<karyo_temporary_desktop_manager_v1 *>(
            wl_registry_bind(registry, name, &karyo_temporary_desktop_manager_v1_interface, 1));
        karyo_temporary_desktop_manager_v1_add_listener(self->m_manager, &manager, self);
        Q_EMIT self->availableChanged();
    }
    static void removed(void *data, wl_registry *, uint32_t name) {
        auto *self = static_cast<TemporaryDesktop *>(data);
        if (name != self->m_managerName) return;
        const bool wasEntered = self->release();
        karyo_temporary_desktop_manager_v1_destroy(self->m_manager);
        self->m_manager = nullptr;
        Q_EMIT self->availableChanged();
        if (wasEntered) Q_EMIT self->returnedToWindow(false);
        Q_EMIT self->failed(TemporaryDesktop::tr("The desktop controller is no longer available."));
    }
    static void snapshotBegin(void *, karyo_temporary_desktop_manager_v1 *) {}
    static void workspace(void *, karyo_temporary_desktop_manager_v1 *, const char *, uint32_t) {}
    static void snapshotDone(void *, karyo_temporary_desktop_manager_v1 *) {}
    static void entered(void *data, karyo_temporary_desktop_v1 *, const char *id, const char *origin) {
        auto *self = static_cast<TemporaryDesktop *>(data);
        self->m_desktopId = QString::fromUtf8(id);
        self->m_originId = QString::fromUtf8(origin);
        self->m_pending = false;
        self->m_entered = true;
        self->m_timeout.stop();
        Q_EMIT self->enteredDesktop();
    }
    static void left(void *data, karyo_temporary_desktop_v1 *, const char *destination, uint32_t retained) {
        auto *self = static_cast<TemporaryDesktop *>(data);
        self->m_originId = QString::fromUtf8(destination);
        self->m_pending = false;
        self->m_entered = false;
        self->m_timeout.stop();
        if (!retained) self->m_desktopId.clear();
        Q_EMIT self->returnedToWindow(retained != 0);
    }
    static void failed(void *data, karyo_temporary_desktop_v1 *, uint32_t reason) {
        auto *self = static_cast<TemporaryDesktop *>(data);
        self->m_pending = false;
        self->m_timeout.stop();
        const QString message = reason == KARYO_TEMPORARY_DESKTOP_V1_FAILURE_LOCKED
            ? TemporaryDesktop::tr("Unlock the workspace before changing the display mode.")
            : reason == KARYO_TEMPORARY_DESKTOP_V1_FAILURE_LIMIT
            ? TemporaryDesktop::tr("The workspace already contains the maximum number of desktops.")
            : TemporaryDesktop::tr("The window could not be moved. Keep it open and try again.");
        Q_EMIT self->failed(message);
    }
    static const wl_registry_listener registry;
    static const karyo_temporary_desktop_manager_v1_listener manager;
    static const karyo_temporary_desktop_v1_listener controller;
};
const wl_registry_listener TemporaryDesktopListeners::registry = {global, removed};
const karyo_temporary_desktop_manager_v1_listener TemporaryDesktopListeners::manager = {
    snapshotBegin, workspace, snapshotDone};
const karyo_temporary_desktop_v1_listener TemporaryDesktopListeners::controller = {entered, left, failed};

TemporaryDesktop::TemporaryDesktop(QObject *parent) : QObject(parent) {
    auto *native = qGuiApp->nativeInterface<QNativeInterface::QWaylandApplication>();
    if (!native || !native->display()) return;
    m_display = native->display();
    m_registry = wl_display_get_registry(m_display);
    wl_registry_add_listener(m_registry, &TemporaryDesktopListeners::registry, this);
    m_timeout.setSingleShot(true);
    m_timeout.setInterval(5000);
    connect(&m_timeout, &QTimer::timeout, this, [this] {
        if (!m_pending) return;
        // Destroying the controller asks the compositor to return the same
        // window and release only its owned temporary desktop.
        if (release()) Q_EMIT returnedToWindow(false);
        Q_EMIT failed(tr("The compositor did not confirm the display change."));
    });
}
TemporaryDesktop::~TemporaryDesktop() {
    release();
    if (m_manager) karyo_temporary_desktop_manager_v1_destroy(m_manager);
    if (m_registry) wl_registry_destroy(m_registry);
}
bool TemporaryDesktop::release() {
    const bool wasEntered = m_entered;
    disconnect(m_windowDestroyed);
    if (m_controller) {
        karyo_temporary_desktop_v1_destroy(m_controller);
        m_controller = nullptr;
        wl_display_flush(m_display);
    }
    m_window.clear();
    m_desktopId.clear();
    m_pending = false;
    m_entered = false;
    m_timeout.stop();
    return wasEntered;
}
bool TemporaryDesktop::enter(QWindow *window, const QString &name) {
    if (!available() || m_pending || !window || !window->isExposed()
            || name.trimmed().isEmpty() || name.size() > 80) return false;
    for (QChar c : name) if (!c.isPrint()) return false;
    if (m_controller && m_window != window) return false;
    if (!m_controller) {
        auto *native = static_cast<QtWaylandClient::QWaylandWindow *>(window->handle());
        if (!native || !native->wlSurface()) return false;
        m_window = window;
        m_controller = karyo_temporary_desktop_manager_v1_acquire(m_manager,
            native->wlSurface(), name.toUtf8().constData());
        karyo_temporary_desktop_v1_add_listener(m_controller,
            &TemporaryDesktopListeners::controller, this);
        m_windowDestroyed = connect(window, &QObject::destroyed, this, [this] { release(); });
    }
    m_pending = true;
    m_timeout.start();
    karyo_temporary_desktop_v1_enter(m_controller);
    wl_display_flush(m_display);
    return true;
}
bool TemporaryDesktop::leave() {
    if (!m_controller || !m_entered || m_pending) return false;
    m_pending = true;
    m_timeout.start();
    karyo_temporary_desktop_v1_leave(m_controller);
    wl_display_flush(m_display);
    return true;
}
