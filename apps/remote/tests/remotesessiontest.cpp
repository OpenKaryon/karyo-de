// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotesession.h"
#include "vncfixture.h"
#include <QElapsedTimer>
#include <QSignalSpy>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTest>

class RemoteSessionTest : public QObject {
    Q_OBJECT
private:
    static RemoteOptions options(const TestVncServer &server) {
        RemoteOptions value;
        value.host = QStringLiteral("127.0.0.1");
        value.port = server.port;
        value.password = QStringLiteral("vnc-test");
        value.shareClipboard = true;
        return value;
    }
private Q_SLOTS:
    void pixelsInputAndReconnect() {
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        RemoteSession session;
        QSignalSpy frames(&session, &RemoteSession::frameChanged);
        QSignalSpy clipboard(&session, &RemoteSession::clipboardReceived);
        QVERIFY(session.start(options(server)));
        QTRY_COMPARE_WITH_TIMEOUT(session.state(), RemoteSession::State::Connected, 8000);
        QTRY_VERIFY(!frames.isEmpty());
        // A resize notification can precede the first pixel-bearing update.
        QTRY_COMPARE(qvariant_cast<QImage>(frames.last().at(0)).pixelColor(120, 80), server.color);
        QCOMPARE(qvariant_cast<QImage>(frames.last().at(0)).size(), QSize(320, 200));
        QCOMPARE(server.connections.load(), 1);
        session.pointer({60, 40}, 1);
        session.pointer({60, 40}, 0);
        session.key(0x61, true);
        session.key(0x61, false);
        session.key(0xffe3, true);
        session.releaseInput();
        QTRY_COMPARE(server.pointerX.load(), 60);
        QTRY_COMPARE(server.pointerY.load(), 40);
        QTRY_VERIFY(server.pointerPress.load() > 0);
        QTRY_COMPARE(server.keyDown.load(), 2);
        QTRY_COMPARE(server.keyUp.load(), 2);
        const QString text = QString::fromUtf8("Hello, удалённый компьютер");
        session.sendClipboard(text);
        QTRY_COMPARE(server.clipboard(), text);
        server.offerClipboard(QString::fromUtf8("Text from удалённого компьютера"));
        QTRY_VERIFY(!clipboard.isEmpty());
        QCOMPARE(clipboard.last().at(0).toString(), QString::fromUtf8("Text from удалённого компьютера"));
        session.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 3000);
        QCOMPARE(session.state(), RemoteSession::State::Idle);
        QTRY_COMPARE(server.departures.load(), 1);
        const int before = frames.size();
        QVERIFY(session.start(options(server)));
        QTRY_COMPARE_WITH_TIMEOUT(session.state(), RemoteSession::State::Connected, 8000);
        QTRY_VERIFY(frames.size() > before);
        QCOMPARE(server.connections.load(), 2);
        QCOMPARE(server.keyDown.load(), 2); // Remote application state survived.
        session.stop();
        QTRY_VERIFY(!session.active());
    }
    void wrongPasswordIsVisibleAndRetryWorks() {
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        RemoteSession session;
        auto value = options(server);
        value.password = QStringLiteral("incorrect");
        QVERIFY(session.start(value));
        QTRY_COMPARE_WITH_TIMEOUT(session.state(), RemoteSession::State::Error, 8000);
        QVERIFY(!session.active());
        QVERIFY(!session.message().trimmed().isEmpty());
        QVERIFY(session.start(options(server)));
        QTRY_COMPARE_WITH_TIMEOUT(session.state(), RemoteSession::State::Connected, 8000);
        session.stop();
        QTRY_VERIFY(!session.active());
    }
    void cancelBeforeWorkerStarts() {
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        RemoteSession session;
        connect(&session, &RemoteSession::stateChanged, this, [&] {
            if (session.state() == RemoteSession::State::Connecting) session.stop();
        });
        QVERIFY(session.start(options(server)));
        QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 3000);
        QCOMPARE(session.state(), RemoteSession::State::Idle);
        QCOMPARE(server.connections.load(), 0);
    }
    void cancelWhileResolving() {
        RemoteSession session;
        connect(&session, &RemoteSession::stateChanged, this, [&] {
            if (session.state() == RemoteSession::State::Resolving) session.stop();
        });
        RemoteOptions value;
        value.host = QStringLiteral("127.0.0.1");
        QVERIFY(session.start(value));
        QTRY_VERIFY(!session.active());
        QCOMPARE(session.state(), RemoteSession::State::Idle);
    }
    void cancelDuringHandshake() {
        QTcpServer server;
        QVERIFY(server.listen(QHostAddress::LocalHost));
        RemoteSession session;
        RemoteOptions value;
        value.host = QStringLiteral("127.0.0.1");
        value.port = server.serverPort();
        QVERIFY(session.start(value));
        QTRY_VERIFY_WITH_TIMEOUT(server.hasPendingConnections(), 3000);
        auto *socket = server.nextPendingConnection();
        QVERIFY(socket);
        QElapsedTimer timer;
        timer.start();
        session.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 2000);
        QVERIFY(timer.elapsed() < 2000);
        QCOMPARE(session.state(), RemoteSession::State::Idle);
        socket->deleteLater();
    }
};
QTEST_GUILESS_MAIN(RemoteSessionTest)
#include "remotesessiontest.moc"
