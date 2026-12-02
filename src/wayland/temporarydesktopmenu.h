// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QDBusConnection>
#include <QObject>
#include <QPair>
#include <functional>

class QMenu;
class TemporaryDesktop;

// Session-local presentation control only. The compositor still checks the
// actual surface and desktop lifetime when the application requests return.
class TemporaryDesktopExport final : public QObject {
    Q_OBJECT
    Q_CLASSINFO("D-Bus Interface", "org.karyo.TemporaryDesktop1")
public:
    TemporaryDesktopExport(TemporaryDesktop *desktop, std::function<bool()> restore,
        QObject *parent = nullptr, QDBusConnection bus = QDBusConnection::sessionBus());
    ~TemporaryDesktopExport() override;
    QString service() const { return m_service; }
public Q_SLOTS:
    Q_SCRIPTABLE QString DesktopId() const;
    Q_SCRIPTABLE bool ReturnToWindow(const QString &desktopId);
private:
    TemporaryDesktop *m_desktop;
    std::function<bool()> m_restore;
    QDBusConnection m_bus;
    QString m_service;
    QString m_path;
};

class TemporaryDesktopMenu final {
public:
    // Pairs are stable compositor ID and display label. Calls are asynchronous
    // and bound to the current session bus's resolved unique service owner.
    static void append(QMenu *menu, const QList<QPair<QString, QString>> &desktops,
        QDBusConnection bus = QDBusConnection::sessionBus());
};
