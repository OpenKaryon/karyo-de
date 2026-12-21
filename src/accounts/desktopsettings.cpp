// SPDX-License-Identifier: GPL-3.0-or-later
#include "desktopsettings.h"
#include "profileconfig.h"
#include <QHash>
#include <QSet>
#include <QStringList>
#include <QRegularExpression>
#include <pwd.h>
#include <unistd.h>
namespace Karyo::Accounts
{
DesktopSettings DesktopSettings::load(
    const QString &login, const QString &configuration, const QString &legacy)
{
    DesktopSettings result;
    if (!Internal::validLogin(login))
    {
        result.m_valid = false;
        return result;
    }
    const QString relative = QStringLiteral("/desktops.d/") + login + QStringLiteral(".conf");
    const auto input
        = Internal::readConfig(configuration + relative, legacy.isEmpty() ? QString() : legacy + relative);
    if (input.state == Internal::ReadState::Found)
        return parse(input.text);
    result.m_valid = input.state == Internal::ReadState::Missing;
    return result;
}
DesktopSettings DesktopSettings::current(const QString &configuration, const QString &legacy)
{
    const passwd *account = ::getpwuid(::getuid());
    return load(account ? QString::fromLocal8Bit(account->pw_name) : QString(), configuration, legacy);
}
DesktopSettings DesktopSettings::parse(const QString &text)
{
    DesktopSettings result;
    if (!Internal::boundedText(text))
    {
        result.m_valid = false;
        return result;
    }
    const QHash<QString, QSet<QString>> allowed {
        { QStringLiteral("PASSWORD"),
            { QStringLiteral("none"), QStringLiteral("home"), QStringLiteral("separate") } },
        { QStringLiteral("VPN"), { QStringLiteral("none"), QStringLiteral("chain") } },
        { QStringLiteral("VPN_NEXT_OUTER_LOSS"), { QStringLiteral("block"), QStringLiteral("direct-inner-only") } },
        { QStringLiteral("VPN_OUTER_LOSS"), { QStringLiteral("block"), QStringLiteral("direct-inner-only") } },
        { QStringLiteral("WORKSTATION"), { QStringLiteral("yes"), QStringLiteral("no") } },
        { QStringLiteral("HOME_ENCRYPTION"), { QStringLiteral("none"), QStringLiteral("fscrypt") } },
        { QStringLiteral("ON_LEAVE"), { QStringLiteral("keep"), QStringLiteral("close") } }
    };
    QHash<QString, QString> values;
    for (const auto &line : text.split(Internal::lineBreaks()))
    {
        const auto literal = Internal::stripped(line.section(QLatin1Char('#'), 0, 0));
        if (literal.isEmpty())
            continue;
        const auto separator = literal.indexOf(QLatin1Char('='));
        const auto key = Internal::stripped(literal.left(separator));
        auto value = Internal::stripped(literal.mid(separator + 1));
        if (value.size() >= 2 && value.front() == value.back()
            && (value.front() == QLatin1Char('"') || value.front() == QLatin1Char('\'')))
            value = value.mid(1, value.size() - 2);
        if (key == QLatin1String("APPLICATION_ROLE") && separator >= 0 && !values.contains(key)
            && QRegularExpression(QStringLiteral("\\A[a-z][a-z0-9_]{0,31}\\z")).match(value).hasMatch()) {
            values.insert(key, value);
            continue;
        }
        static const QRegularExpression declaration(
            QStringLiteral("\\A[a-z][a-z0-9]*(?:\\.[A-Za-z][A-Za-z0-9_-]*){2,7}\\z"));
        static const QRegularExpression group(QStringLiteral("\\A[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\\z"));
        const bool chainField = ((key == QLatin1String("VPN_OUTER") || key == QLatin1String("VPN_INNER"))
                && value.size() <= 160 && declaration.match(value).hasMatch())
            || (key == QLatin1String("VPN_EXIT_GROUP") && group.match(value).hasMatch());
        if (separator < 0 || values.contains(key) || (!chainField && !allowed.value(key).contains(value)))
        {
            result.m_valid = false;
            return result;
        }
        values.insert(key, value);
    }
    result.m_password = values.value(QStringLiteral("PASSWORD"), QStringLiteral("none"));
    result.m_vpn = values.value(QStringLiteral("VPN"), QStringLiteral("none"));
    const auto outer = values.value(QStringLiteral("VPN_OUTER"));
    const auto inner = values.value(QStringLiteral("VPN_INNER"));
    result.m_vpnExitGroup = values.value(QStringLiteral("VPN_EXIT_GROUP"));
    result.m_nextOuterLoss = values.value(QStringLiteral("VPN_NEXT_OUTER_LOSS"));
    result.m_vpnOuterLoss = values.value(QStringLiteral("VPN_OUTER_LOSS"));
    if (result.m_vpn == QLatin1String("chain"))
    {
        if (outer.isEmpty() || inner.isEmpty() || outer == inner || result.m_vpnExitGroup.isEmpty())
            result.m_valid = false;
        if (result.m_vpnOuterLoss.isEmpty())
            result.m_vpnOuterLoss = QStringLiteral("block");
    }
    else if (!outer.isEmpty() || !inner.isEmpty() || !result.m_vpnExitGroup.isEmpty()
        || !result.m_vpnOuterLoss.isEmpty() || !result.m_nextOuterLoss.isEmpty())
        result.m_valid = false;
    result.m_workstation = values.value(QStringLiteral("WORKSTATION")) == QLatin1String("yes");
    result.m_applicationRole = values.value(QStringLiteral("APPLICATION_ROLE"));
    result.m_homeEncryption = values.value(QStringLiteral("HOME_ENCRYPTION"), QStringLiteral("none"));
    result.m_onLeave = values.value(QStringLiteral("ON_LEAVE"), QStringLiteral("keep"));
    if (result.m_homeEncryption != QLatin1String("none") && result.m_password != QLatin1String("separate"))
        result.m_valid = false;
    return result;
}
} // namespace Karyo::Accounts
