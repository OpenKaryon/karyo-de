// SPDX-License-Identifier: GPL-3.0-or-later
// Starts the lock screen (karyo-lock) for Start, and when
// logind asks: "loginctl lock-session" and going to sleep. Root desktop
// protection policy or the optional Desktops/lockOnLeave preference also
// locks on deactivation. The session switch controller must additionally
// wait for a confirmed lock before activating a protected target.
// Initial sign-in ("karyo-lock --on-start") belongs to the session autostart,
// which reads its exit status; this class only runs the ordinary lock.
#pragma once

#include <QObject>
#include <QDBusUnixFileDescriptor>
#include <QProcess>
#include <QStringList>
#include <QVariantMap>

class SessionLocker : public QObject
{
    Q_OBJECT
public:
    explicit SessionLocker(QObject *parent = nullptr);
    ~SessionLocker() override;

public Q_SLOTS:
    static void lock();

private Q_SLOTS:
    void onPrepareForSleep(bool start);
    void onSessionChanged(const QString &interface, const QVariantMap &changed, const QStringList &invalidated);
private:
    void acquireSleepDelay();
    // Handles one lock request; launch() starts the process itself.
    void startLock();
    void launch();
    void readOutput();
    void onFinished(int exitCode, QProcess::ExitStatus status);
    QProcess m_process;
    QDBusUnixFileDescriptor m_sleepDelay;
    QByteArray m_output;
    bool m_ready = false; // The compositor confirmed the lock and it still holds.
    bool m_unlocking = false; // Authenticated; the process is on its way out.
    bool m_pending = false; // A request arrived while unlocking.
    bool m_recovered = false; // The one restart since the last request is spent.
    bool m_preparingForSleep = false;
};
