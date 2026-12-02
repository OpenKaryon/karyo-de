// SPDX-License-Identifier: GPL-3.0-or-later
#include "temporarydesktopmenu.h"
#include "temporarydesktop.h"
#include <QAction>
#include <QDBusConnectionInterface>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QHash>
#include <QMenu>
#include <QMessageBox>
#include <QPointer>
#include <QRegularExpression>
#include <QUuid>

namespace {
const QString prefix = QStringLiteral("org.karyo.TemporaryDesktop.i");
const QString interface = QStringLiteral("org.karyo.TemporaryDesktop1");
QString path(const QString &service) {
    return QStringLiteral("/org/karyo/TemporaryDesktop1/i") + service.mid(prefix.size());
}
QDBusMessage call(const QString &owner, const QString &object, const QString &method) {
    return QDBusMessage::createMethodCall(owner, object, interface, method);
}
}
TemporaryDesktopExport::TemporaryDesktopExport(TemporaryDesktop *desktop, std::function<bool()> restore,
        QObject *parent, QDBusConnection bus)
    : QObject(parent), m_desktop(desktop), m_restore(std::move(restore)), m_bus(bus) {
    const auto name = prefix + QUuid::createUuid().toString(QUuid::Id128);
    const auto object = path(name);
    if (!m_bus.registerObject(object, this, QDBusConnection::ExportScriptableSlots)) return;
    if (!m_bus.registerService(name)) { m_bus.unregisterObject(object); return; }
    m_service = name; m_path = object;
}
TemporaryDesktopExport::~TemporaryDesktopExport() {
    if (m_service.isEmpty()) return;
    m_bus.unregisterService(m_service);
    m_bus.unregisterObject(m_path);
}
QString TemporaryDesktopExport::DesktopId() const {
    return m_desktop->entered() && !m_desktop->pending() ? m_desktop->desktopId() : QString();
}
bool TemporaryDesktopExport::ReturnToWindow(const QString &desktopId) {
    return !desktopId.isEmpty() && desktopId == DesktopId() && m_restore();
}

void TemporaryDesktopMenu::append(QMenu *menu, const QList<QPair<QString, QString>> &desktops,
        QDBusConnection bus) {
    if (desktops.isEmpty() || !bus.isConnected() || !bus.interface()) return;
    QHash<QString, QPointer<QAction>> actions;
    for (const auto &desktop : desktops) {
        if (desktop.first.isEmpty() || actions.contains(desktop.first)) continue;
        auto *action = menu->addAction(QObject::tr("Return %1 to window").arg(desktop.second));
        action->setObjectName(QStringLiteral("temporary-return-") + desktop.first);
        action->setEnabled(false);
        actions.insert(desktop.first, action);
    }
    auto list = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
        QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"), QStringLiteral("ListNames"));
    auto *names = new QDBusPendingCallWatcher(bus.asyncCall(list, 1200), menu);
    QObject::connect(names, &QDBusPendingCallWatcher::finished, menu, [=] {
        const QDBusPendingReply<QStringList> reply = *names;
        names->deleteLater();
        if (reply.isError()) return;
        int queried = 0;
        const QRegularExpression allowed(QStringLiteral("^org\\.karyo\\.TemporaryDesktop\\.i[0-9a-f]{32}$"));
        for (const auto &service : reply.value()) {
            if (!allowed.match(service).hasMatch() || ++queried > 64) continue;
            auto resolve = QDBusMessage::createMethodCall(QStringLiteral("org.freedesktop.DBus"),
                QStringLiteral("/org/freedesktop/DBus"), QStringLiteral("org.freedesktop.DBus"), QStringLiteral("GetNameOwner"));
            resolve << service;
            auto *owner = new QDBusPendingCallWatcher(bus.asyncCall(resolve, 1200), menu);
            QObject::connect(owner, &QDBusPendingCallWatcher::finished, menu, [=] {
                const QDBusPendingReply<QString> resolved = *owner;
                owner->deleteLater();
                if (resolved.isError() || !resolved.value().startsWith(':')) return;
                const auto unique = resolved.value();
                const auto object = path(service);
                auto *probe = new QDBusPendingCallWatcher(bus.asyncCall(call(unique, object,
                    QStringLiteral("DesktopId")), 1200), menu);
                QObject::connect(probe, &QDBusPendingCallWatcher::finished, menu, [=] {
                    const QDBusPendingReply<QString> current = *probe;
                    probe->deleteLater();
                    if (current.isError() || !actions.contains(current.value())) return;
                    QPointer<QAction> action = actions.value(current.value());
                    if (!action || action->isEnabled()) return;
                    action->setEnabled(true);
                    QObject::connect(action, &QAction::triggered, menu, [=] {
                        if (!action) return;
                        action->setEnabled(false);
                        auto request = call(unique, object, QStringLiteral("ReturnToWindow"));
                        request << current.value();
                        // Keep the result observer outside the closing popup.
                        auto *pending = new QDBusPendingCallWatcher(bus.asyncCall(request, 1500));
                        QObject::connect(pending, &QDBusPendingCallWatcher::finished, pending, [pending] {
                            const QDBusPendingReply<bool> returned = *pending;
                            pending->deleteLater();
                            if (!returned.isError() && returned.value()) return;
                            auto *error = new QMessageBox(QMessageBox::Warning,
                                QObject::tr("Could not return to window"),
                                QObject::tr("The connection is no longer available or is changing desktops. Try its local controls."),
                                QMessageBox::Ok);
                            error->setAttribute(Qt::WA_DeleteOnClose);
                            error->open();
                        });
                    });
                });
            });
        }
    });
}
