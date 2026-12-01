// SPDX-License-Identifier: GPL-3.0-or-later
// Session-local compatibility with the standard launcher count/urgency signals.
#pragma once
#include <QDBusConnection>
#include <QDBusMessage>
#include <QHash>
#include <QMap>
#include <QObject>
#include <QStringList>
#include <QVariantMap>

class LauncherBadges : public QObject
{
    Q_OBJECT
public:
    explicit LauncherBadges(QObject *parent = nullptr,
        const QDBusConnection &bus = QDBusConnection::sessionBus());
    ~LauncherBadges() override;
    // A positive value is a visible count (capped at 99); zero is an attention dot.
    QMap<QString, int> badges() const;
    QStringList attentionDesktopIds() const;
Q_SIGNALS:
    void changed();
private Q_SLOTS:
    void updateEntry(const QString &uri, const QVariantMap &properties, const QDBusMessage &message);
    void ownerChanged(const QString &name, const QString &oldOwner, const QString &newOwner);
private:
    struct Entry {
        QString sender, desktopId;
        qint64 count = 0;
        bool countVisible = false;
        bool urgent = false;
    };
    QDBusConnection m_bus;
    QHash<QString, Entry> m_entries;
    bool m_ownsCompatibilityName = false;
};
