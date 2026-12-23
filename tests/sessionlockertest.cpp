// SPDX-License-Identifier: GPL-3.0-or-later
// Drives SessionLocker with a scripted karyo-lock. No compositor, PAM or logind
// takes part: the script only reproduces the output and exits of the real one.
#include "sessionlocker.h"

#include <QFile>
#include <QTemporaryDir>
#include <QtTest>

#include <memory>

namespace {

// Run n logs its argument count, then follows the files the test creates.
const char Script[] = R"(#!/bin/sh
dir=$KARYO_LOCK_FIXTURE
echo "$#" >> "$dir/runs"
n=$(($(wc -l < "$dir/runs")))
[ -e "$dir/refuse" ] && exit 1
echo KARYO_LOCKED
: > "$dir/locked-$n"
until [ -e "$dir/crash-$n" ] || [ -e "$dir/unlock-$n" ]; do sleep 0.02; done
[ -e "$dir/crash-$n" ] && kill -KILL $$
echo KARYO_UNLOCKING
: > "$dir/unlocking-$n"
until [ -e "$dir/exit-$n" ] || [ -e "$dir/crash-$n" ]; do sleep 0.02; done
[ -e "$dir/crash-$n" ] && kill -KILL $$
exit 0
)";

constexpr int SettleMs = 400; // Long enough for an unwanted locker to appear.

} // namespace

class SessionLockerTest : public QObject
{
    Q_OBJECT

    std::unique_ptr<QTemporaryDir> m_dir;
    QByteArray m_path;

    QString file(const char *name) const { return m_dir->filePath(QString::fromLatin1(name)); }
    bool exists(const char *name) const { return QFile::exists(file(name)); }
    bool touch(const char *name) const { return QFile(file(name)).open(QIODevice::WriteOnly); }
    // One "0" per run: the shell never asks for initial sign-in.
    QByteArray runs() const
    {
        QFile log(file("runs"));
        return log.open(QIODevice::ReadOnly) ? log.readAll() : QByteArray();
    }

private Q_SLOTS:
    void initTestCase()
    {
        // Keep the host's logind, its sleep inhibitors and Lock signals out.
        qputenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/karyo-test-bus");
        m_path = qgetenv("PATH");
    }

    void init()
    {
        m_dir = std::make_unique<QTemporaryDir>();
        QVERIFY(m_dir->isValid());
        QFile script(file("karyo-lock"));
        QVERIFY(script.open(QIODevice::WriteOnly));
        QCOMPARE(script.write(Script), qint64(sizeof(Script) - 1));
        script.close();
        QVERIFY(script.setPermissions(QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        qputenv("KARYO_LOCK_FIXTURE", QFile::encodeName(m_dir->path()));
        qputenv("PATH", QFile::encodeName(m_dir->path()) + ':' + m_path);
    }

    void requestWhileLockedIsAlreadyServed()
    {
        SessionLocker locker;
        SessionLocker::lock();
        QTRY_VERIFY(exists("locked-1"));
        SessionLocker::lock();
        QVERIFY(touch("exit-1"));
        QVERIFY(touch("unlock-1"));
        QTRY_VERIFY(exists("unlocking-1"));
        QTest::qWait(SettleMs);
        QCOMPARE(runs(), QByteArray("0\n"));

        SessionLocker::lock();
        QTRY_VERIFY(exists("locked-2"));
        QCOMPARE(runs(), QByteArray("0\n0\n"));
    }

    void requestDuringTeardownLocksAgain_data()
    {
        QTest::addColumn<bool>("sleep");
        QTest::newRow("lock") << false;
        QTest::newRow("sleep") << true;
    }

    void requestDuringTeardownLocksAgain()
    {
        QFETCH(bool, sleep);
        SessionLocker locker;
        const auto request = [&] {
            if (sleep)
                return QMetaObject::invokeMethod(&locker, "onPrepareForSleep", Qt::DirectConnection, Q_ARG(bool, true));
            SessionLocker::lock();
            return true;
        };
        SessionLocker::lock();
        QTRY_VERIFY(exists("locked-1"));
        QVERIFY(touch("unlock-1"));
        // Without the event loop, the notice is still unread when the request comes.
        for (int i = 0; i < 250 && !exists("unlocking-1"); ++i)
            QTest::qSleep(20);
        QVERIFY(exists("unlocking-1"));
        QVERIFY(request());
        QVERIFY(request());
        QTest::qWait(SettleMs);
        QCOMPARE(runs(), QByteArray("0\n")); // The first locker has not left yet.

        QVERIFY(touch("exit-1"));
        QTRY_VERIFY(exists("locked-2"));
        QVERIFY(touch("exit-2"));
        QVERIFY(touch("unlock-2"));
        QTRY_VERIFY(exists("unlocking-2"));
        QTest::qWait(SettleMs);
        QCOMPARE(runs(), QByteArray("0\n0\n")); // Two requests, one more lock.
    }

    void crashedLockerIsReplacedOnce_data()
    {
        QTest::addColumn<bool>("unlocking");
        QTest::newRow("held") << false;
        QTest::newRow("unlock-pending") << true;
    }

    void crashedLockerIsReplacedOnce()
    {
        QFETCH(bool, unlocking);
        SessionLocker locker;
        SessionLocker::lock();
        QTRY_VERIFY(exists("locked-1"));
        if (unlocking) {
            QVERIFY(touch("unlock-1"));
            QTRY_VERIFY(exists("unlocking-1"));
        }
        QVERIFY(touch("crash-1"));
        QTRY_VERIFY(exists("locked-2"));
        QVERIFY(touch("crash-2"));
        QTest::qWait(SettleMs);
        QCOMPARE(runs(), QByteArray("0\n0\n"));

        // The dead locker left no ready state behind: a new request starts one.
        SessionLocker::lock();
        QTRY_VERIFY(exists("locked-3"));
        QCOMPARE(runs(), QByteArray("0\n0\n0\n"));
    }

    void refusedLockIsNotRetried()
    {
        SessionLocker locker;
        QVERIFY(touch("refuse"));
        SessionLocker::lock();
        QTRY_COMPARE(runs(), QByteArray("0\n"));
        QTest::qWait(SettleMs);
        QCOMPARE(runs(), QByteArray("0\n"));

        QVERIFY(QFile::remove(file("refuse")));
        SessionLocker::lock();
        QTRY_VERIFY(exists("locked-2"));
    }

    void destructionDoesNotStartAnotherLocker()
    {
        {
            SessionLocker locker;
            SessionLocker::lock();
            QTRY_VERIFY(exists("locked-1"));
        }
        QTest::qWait(SettleMs);
        QCOMPARE(runs(), QByteArray("0\n"));
    }
};

QTEST_GUILESS_MAIN(SessionLockerTest)
#include "sessionlockertest.moc"
