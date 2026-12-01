// SPDX-License-Identifier: GPL-3.0-or-later
#include "launcherbadges.h"
#include <QMetaType>
#include <QRegularExpression>
#include <algorithm>

namespace {
const QString Interface = QStringLiteral("com.canonical.Unity.LauncherEntry");
const QString CompatibilityName = QStringLiteral("com.canonical.Unity");

bool countValue(const QVariant &value, qint64 &result)
{
    switch (value.metaType().id()) {
    case QMetaType::Int:
    case QMetaType::UInt:
    case QMetaType::LongLong:
    case QMetaType::ULongLong:
        break;
    default:
        return false;
    }
    bool ok = false;
    const auto number = value.toLongLong(&ok);
    if (!ok || number < 0) return false;
    result = number;
    return true;
}
}

LauncherBadges::LauncherBadges(QObject *parent, const QDBusConnection &bus)
    : QObject(parent), m_bus(bus)
{
    // Watch sender retirement before accepting updates. Nothing crosses the
    // current workspace's session bus. Only badge metadata is retained.
    m_bus.connect(QStringLiteral("org.freedesktop.DBus"), QStringLiteral("/org/freedesktop/DBus"),
        QStringLiteral("org.freedesktop.DBus"), QStringLiteral("NameOwnerChanged"),
        this, SLOT(ownerChanged(QString,QString,QString)));
    m_bus.connect(QString(), QString(), Interface, QStringLiteral("Update"),
        this, SLOT(updateEntry(QString,QVariantMap,QDBusMessage)));
    // Older clients check for this compatibility name before sending updates.
    // Do not change XDG_CURRENT_DESKTOP or replace an existing name owner.
    m_ownsCompatibilityName = m_bus.registerService(CompatibilityName);
}

LauncherBadges::~LauncherBadges()
{
    if (m_ownsCompatibilityName) m_bus.unregisterService(CompatibilityName);
}

QMap<QString, int> LauncherBadges::badges() const
{
    QMap<QString, int> result;
    for (const auto &entry : m_entries) {
        const bool numbered = entry.countVisible && entry.count > 0;
        if (!entry.urgent && !numbered) continue;
        const int count = numbered ? int(qMin<qint64>(entry.count, 99)) : 0;
        // Multiple senders can report the same application-wide total.
        // Preserve independent senders without counting that total twice.
        result[entry.desktopId] = qMax(result.value(entry.desktopId, 0), count);
    }
    return result;
}

QStringList LauncherBadges::attentionDesktopIds() const { return badges().keys(); }

void LauncherBadges::updateEntry(const QString &uri, const QVariantMap &properties, const QDBusMessage &message)
{
    const auto sender = message.service();
    const QString prefix = QStringLiteral("application://");
    if (!sender.startsWith(QLatin1Char(':')) || !uri.startsWith(prefix)) return;
    const QString id = uri.mid(prefix.size());
    static const QRegularExpression desktopId(QStringLiteral("^[A-Za-z0-9][A-Za-z0-9_.+-]*\\.desktop$"));
    if (id.size() > 255 || !desktopId.match(id).hasMatch()) return;
    const auto key = sender + QLatin1Char('\n') + id;
    if (!m_entries.contains(key) && m_entries.size() >= 1024) return;
    Entry entry = m_entries.value(key, Entry{sender, id});
    bool recognized = false;
    if (const auto value = properties.value(QStringLiteral("count")); countValue(value, entry.count)) recognized = true;
    if (const auto value = properties.value(QStringLiteral("count-visible")); value.metaType().id() == QMetaType::Bool) {
        entry.countVisible = value.toBool(); recognized = true;
    }
    if (const auto value = properties.value(QStringLiteral("urgent")); value.metaType().id() == QMetaType::Bool) {
        entry.urgent = value.toBool(); recognized = true;
    }
    if (!recognized) return; // A progress update is not an unread message.
    const auto before = badges();
    m_entries.insert(key, entry);
    if (badges() != before) Q_EMIT changed();
}

void LauncherBadges::ownerChanged(const QString &name, const QString &, const QString &newOwner)
{
    if (!name.startsWith(QLatin1Char(':')) || !newOwner.isEmpty()) return;
    const auto before = badges();
    for (auto it = m_entries.begin(); it != m_entries.end(); )
        if (it->sender == name) it = m_entries.erase(it);
        else ++it;
    if (badges() != before) Q_EMIT changed();
}
