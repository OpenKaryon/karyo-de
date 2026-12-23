// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <QObject>
#include <QPointer>
#include <QString>
#include <QTimer>

class QWindow;
struct wl_display;
struct wl_registry;
struct karyo_temporary_desktop_manager_v1;
struct karyo_temporary_desktop_v1;

// Controls only the caller's own native toplevel. The compositor owns desktop
// creation, origin selection and occupancy checks; IDs are observations.
class TemporaryDesktop : public QObject {
    Q_OBJECT
public:
    explicit TemporaryDesktop(QObject *parent = nullptr);
    ~TemporaryDesktop() override;
    bool available() const { return m_manager != nullptr; }
    bool entered() const { return m_entered; }
    bool pending() const { return m_pending; }
    bool enter(QWindow *window, const QString &name);
    bool leave();
    QString desktopId() const { return m_desktopId; }
    QString originId() const { return m_originId; }
Q_SIGNALS:
    void availableChanged();
    void enteredDesktop();
    // Also emitted, before failed(), when control of an entered desktop is lost.
    void returnedToWindow(bool desktopRetained);
    void failed(const QString &message);
private:
    friend struct TemporaryDesktopListeners;
    // Returns whether the window was on its temporary desktop.
    bool release();
    wl_display *m_display = nullptr;
    wl_registry *m_registry = nullptr;
    karyo_temporary_desktop_manager_v1 *m_manager = nullptr;
    karyo_temporary_desktop_v1 *m_controller = nullptr;
    QPointer<QWindow> m_window;
    QMetaObject::Connection m_windowDestroyed;
    QString m_desktopId;
    QString m_originId;
    QTimer m_timeout{this};
    quint32 m_managerName = 0;
    bool m_entered = false;
    bool m_pending = false;
};
