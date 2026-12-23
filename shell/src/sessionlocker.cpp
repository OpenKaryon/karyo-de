// SPDX-License-Identifier: GPL-3.0-or-later
#include "sessionlocker.h"
#include "desktopsettings.h"

#include <QDBusConnection>
#include <QDBusObjectPath>
#include <QDBusReply>
#include <QDBusInterface>
#include <QProcess>
#include <QSettings>
#include <QPointer>
#include <cstdio>

#include <unistd.h>

namespace {

QPointer<SessionLocker> locker;
const QString Login1 = QStringLiteral("org.freedesktop.login1");

} // namespace

SessionLocker::SessionLocker(QObject *parent)
    : QObject(parent)
{
    locker = this;
    m_process.setProcessChannelMode(QProcess::SeparateChannels);
    connect(&m_process, &QProcess::readyReadStandardOutput, this, &SessionLocker::readOutput);
    connect(&m_process, &QProcess::finished, this, &SessionLocker::onFinished);
    connect(&m_process, &QProcess::readyReadStandardError, this, [this] {
        std::fputs(m_process.readAllStandardError().constData(), stderr);
    });
    connect(&m_process, &QProcess::errorOccurred, this, [](QProcess::ProcessError error) {
        if (error == QProcess::FailedToStart)
            std::fputs("karyo-shell: could not start the session lock\n", stderr);
    });
    acquireSleepDelay();
    QDBusConnection bus = QDBusConnection::systemBus();
    QDBusInterface manager(Login1, QStringLiteral("/org/freedesktop/login1"), QStringLiteral("org.freedesktop.login1.Manager"),
                           bus);
    const QDBusReply<QDBusObjectPath> session = manager.call(QStringLiteral("GetSessionByPID"), uint(getpid()));
    if (session.isValid()) {
        bus.connect(Login1, session.value().path(), QStringLiteral("org.freedesktop.login1.Session"), QStringLiteral("Lock"),
                    this, SLOT(lock()));
        bus.connect(Login1, session.value().path(), QStringLiteral("org.freedesktop.DBus.Properties"),
                    QStringLiteral("PropertiesChanged"), this,
                    SLOT(onSessionChanged(QString, QVariantMap, QStringList)));
    }
    bus.connect(Login1, QStringLiteral("/org/freedesktop/login1"), QStringLiteral("org.freedesktop.login1.Manager"),
                QStringLiteral("PrepareForSleep"), this, SLOT(onPrepareForSleep(bool)));
}

SessionLocker::~SessionLocker()
{
    // ~QProcess ends a running locker; that exit must not start another one.
    m_process.disconnect(this);
}

void SessionLocker::acquireSleepDelay()
{
    QDBusInterface manager(Login1, QStringLiteral("/org/freedesktop/login1"),
                           QStringLiteral("org.freedesktop.login1.Manager"), QDBusConnection::systemBus());
    const QDBusReply<QDBusUnixFileDescriptor> reply = manager.call(
        QStringLiteral("Inhibit"), QStringLiteral("sleep"), QStringLiteral("Karyo"),
        QStringLiteral("Lock the session before sleep"), QStringLiteral("delay"));
    if (reply.isValid())
        m_sleepDelay = reply.value();
}

void SessionLocker::startLock()
{
    m_recovered = false;
    // Collect an unlock notice or an exit the event loop has not delivered yet,
    // so that a departing locker is not mistaken for a held lock.
    if (m_process.state() != QProcess::NotRunning)
        m_process.waitForReadyRead(0);
    if (m_process.state() == QProcess::NotRunning)
        launch();
    else if (m_unlocking)
        m_pending = true;
}

void SessionLocker::launch()
{
    m_output.clear();
    m_ready = false;
    m_unlocking = false;
    m_pending = false;
    m_process.start(QStringLiteral("karyo-lock"));
}

void SessionLocker::readOutput()
{
    m_output += m_process.readAllStandardOutput();
    for (qsizetype end; (end = m_output.indexOf('\n')) >= 0;) {
        const QByteArray line = m_output.left(end);
        m_output.remove(0, end + 1);
        if (line == "KARYO_LOCKED") {
            m_ready = true;
            if (m_preparingForSleep)
                m_sleepDelay = {};
        } else if (line == "KARYO_UNLOCKING") {
            m_ready = false;
            m_unlocking = true;
        }
    }
    if (m_output.size() > 4096)
        m_output = m_output.right(4096);
}

void SessionLocker::onFinished(int exitCode, QProcess::ExitStatus status)
{
    // A locker that dies holding the lock leaves the compositor locked with no
    // password form. Only a new locker, after PAM, may unlock it.
    // An unlock notice precedes the compositor round trip. A crash in that
    // interval does not confirm that the old lock was released.
    const bool abandoned = (m_ready || m_unlocking) && (status != QProcess::NormalExit || exitCode != 0);
    m_ready = false;
    m_unlocking = false;
    if (m_pending) {
        launch();
    } else if (abandoned) {
        std::fputs("karyo-shell: the session lock ended unexpectedly\n", stderr);
        // One replacement per request: a locker that keeps failing must not loop.
        if (!m_recovered) {
            m_recovered = true;
            launch();
        }
    }
}

void SessionLocker::lock()
{
    if (locker)
        locker->startLock();
    else
        QProcess::startDetached(QStringLiteral("karyo-lock"), {});
}

void SessionLocker::onPrepareForSleep(bool start)
{
    m_preparingForSleep = start;
    if (start) {
        startLock();
        if (m_ready)
            m_sleepDelay = {};
    } else {
        acquireSleepDelay();
    }
}

void SessionLocker::onSessionChanged(const QString &interface, const QVariantMap &changed, const QStringList &)
{
    if (interface != QLatin1String("org.freedesktop.login1.Session") || !changed.contains(QStringLiteral("Active"))
        || changed.value(QStringLiteral("Active")).toBool())
        return;
    const QSettings shell(QSettings::NativeFormat, QSettings::UserScope, QStringLiteral("openkaryon"),
                          QStringLiteral("shell"));
    if (Karyo::Accounts::DesktopSettings::current().protectedEntry()
        || shell.value(QStringLiteral("Desktops/lockOnLeave"), false).toBool())
        lock();
}
