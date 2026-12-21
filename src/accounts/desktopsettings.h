// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QString>
namespace Karyo::Accounts
{
class DesktopSettings
{
public:
    static DesktopSettings parse(const QString &text);
    static DesktopSettings load(const QString &login,
        const QString &configuration = QStringLiteral("/etc/karyo"),
        const QString &legacy = QStringLiteral("/etc/openkaryon"));
    // Resolve the real process UID, never USER/LOGNAME or a session override.
    static DesktopSettings current(const QString &configuration = QStringLiteral("/etc/karyo"),
        const QString &legacy = QStringLiteral("/etc/openkaryon"));
    bool valid() const { return m_valid; }
    bool protectedEntry() const { return !m_valid || m_password != QLatin1String("none"); }
    QString passwordMode() const { return m_password; }
    QString vpn() const { return m_vpn; }
    QString vpnExitGroup() const { return m_vpnExitGroup; }
    QString nextOuterLoss() const { return m_nextOuterLoss; }
    QString vpnOuterLoss() const { return m_vpnOuterLoss; }
    QString applicationRole() const { return m_applicationRole; }
    QString homeEncryption() const { return m_homeEncryption; }
    QString onLeave() const { return m_onLeave; }
    bool workstation() const { return m_workstation; }

private:
    bool m_valid = true;
    QString m_password = QStringLiteral("none");
    QString m_vpn = QStringLiteral("none");
    QString m_vpnExitGroup;
    QString m_vpnOuterLoss;
    QString m_nextOuterLoss;
    bool m_workstation = false;
    QString m_homeEncryption = QStringLiteral("none");
    QString m_onLeave = QStringLiteral("keep");
    QString m_applicationRole;
};
} // namespace Karyo::Accounts
