// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotesession.h"
#include "vncfixture.h"
#include <QDataStream>
#include <QElapsedTimer>
#include <QSignalSpy>
#include <QLocalServer>
#include <QLocalSocket>
#include <QStandardPaths>
#include <QTemporaryDir>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTest>
#include <QtEndian>

// A scripted RFB 3.3 peer on the test thread. Its blocking socket calls do not
// run the event loop, so the session's queued notifications stay undelivered.
class ScriptedVncPeer {
public:
    enum ClientMessage : quint8 { SetPixelFormat = 0, SetEncodings = 2, UpdateRequest = 3, KeyEvent = 4, PointerEvent = 5 };
    bool listen() { return m_server.listen(QHostAddress::LocalHost); }
    quint16 port() const { return m_server.serverPort(); }
    bool contacted() const { return m_server.hasPendingConnections(); }
    bool handshake() {
        m_socket = m_server.nextPendingConnection();
        if (!m_socket || !write("RFB 003.003\n") || read(12).size() != 12) return false;
        if (!write(QByteArray::fromHex("00000001")) || read(1).size() != 1) return false; // No authentication.
        QByteArray init;
        QDataStream out(&init, QIODevice::WriteOnly);
        out << quint16(side) << quint16(side) << quint8(32) << quint8(24) << quint8(0) << quint8(1)
            << quint16(255) << quint16(255) << quint16(255) << quint8(16) << quint8(8) << quint8(0)
            << quint8(0) << quint16(0) << quint32(4);
        out.writeRawData("test", 4);
        return write(init);
    }
    bool sendFrame(const QColor &color) {
        QImage image(side, side, QImage::Format_RGB32);
        image.fill(color);
        reinterpret_cast<QRgb *>(image.scanLine(8))[8] &= 0x00ffffffu;
        QByteArray update;
        QDataStream out(&update, QIODevice::WriteOnly);
        out << quint8(0) << quint8(0) << quint16(1) << quint16(0) << quint16(0)
            << quint16(side) << quint16(side) << qint32(0); // One raw rectangle.
        out.writeRawData(reinterpret_cast<const char *>(image.constBits()), int(image.sizeInBytes()));
        return write(update);
    }
    bool receive(ClientMessage wanted) {
        for (;;) {
            const auto type = read(1);
            if (type.isEmpty()) return false;
            int remaining = 0;
            switch (quint8(type.at(0))) {
            case SetPixelFormat: remaining = 19; break;
            case SetEncodings: {
                const auto header = read(3);
                if (header.size() != 3) return false;
                remaining = 4 * qFromBigEndian<quint16>(header.constData() + 1);
                break;
            }
            case UpdateRequest: remaining = 9; break;
            case KeyEvent: remaining = 7; break;
            case PointerEvent: remaining = 5; break;
            default: return false;
            }
            if (read(remaining).size() != remaining) return false;
            if (quint8(type.at(0)) == wanted) return true;
        }
    }
private:
    static constexpr int side = 16;
    QByteArray read(int size) {
        while (m_socket->bytesAvailable() < size)
            if (!m_socket->waitForReadyRead(3000)) return {};
        return m_socket->read(size);
    }
    bool write(const QByteArray &data) {
        if (m_socket->write(data) != data.size()) return false;
        while (m_socket->bytesToWrite())
            if (!m_socket->waitForBytesWritten(3000)) return false;
        return true;
    }
    QTcpServer m_server;
    QTcpSocket *m_socket = nullptr;
};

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
    void undeliveredFramesCoalesceToLatest() {
        ScriptedVncPeer peer;
        QVERIFY(peer.listen());
        RemoteSession session;
        QSignalSpy frames(&session, &RemoteSession::frameChanged);
        RemoteOptions value;
        value.host = QStringLiteral("127.0.0.1");
        value.port = peer.port();
        QVERIFY(session.start(value));
        QTRY_VERIFY(peer.contacted());
        QVERIFY(peer.handshake());
        QTRY_COMPARE(session.state(), RemoteSession::State::Connected);
        QVERIFY(peer.receive(ScriptedVncPeer::UpdateRequest));
        const QColor first(200, 10, 10), middle(10, 200, 10), last(10, 10, 200);
        for (const auto &color : {first, middle, last}) {
            QVERIFY(peer.sendFrame(color));
            QVERIFY(peer.receive(ScriptedVncPeer::UpdateRequest));
        }
        // Input is sent between server messages, so this key proves that the
        // worker has finished the last frame.
        session.key(0x61, true);
        QVERIFY(peer.receive(ScriptedVncPeer::KeyEvent));
        QCOMPARE(frames.size(), 0);
        QTRY_COMPARE(frames.size(), 1);
        const auto delivered = qvariant_cast<QImage>(frames.first().at(0));
        QCOMPARE(delivered.pixelColor(8, 8), last);
        QCOMPARE(qAlpha(reinterpret_cast<const QRgb *>(delivered.constScanLine(8))[8]), 255);

        // Later updates are still announced and never alter a delivered image.
        QVERIFY(peer.sendFrame(first));
        QTRY_COMPARE(frames.size(), 2);
        QCOMPARE(qvariant_cast<QImage>(frames.last().at(0)).pixelColor(8, 8), first);
        QCOMPARE(delivered.pixelColor(8, 8), last);
        QCOMPARE(qAlpha(reinterpret_cast<const QRgb *>(delivered.constScanLine(8))[8]), 255);
        session.stop();
        QTRY_VERIFY(!session.active());
    }
    void offlineClipboardIsDroppedNotDeferred() {
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        RemoteSession session;
        for (int connection = 1; connection <= 2; ++connection) {
            const auto text = QStringLiteral("Copied offline %1").arg(connection);
            QVERIFY(!session.sendClipboard(text));
            QVERIFY(session.start(options(server)));
            QTRY_COMPARE_WITH_TIMEOUT(session.state(), RemoteSession::State::Connected, 8000);
            // Input is ordered: deferred text would arrive before this key.
            session.key(0x61, true);
            QTRY_COMPARE(server.keyDown.load(), connection);
            QVERIFY(server.clipboard() != text);
            QVERIFY(session.sendClipboard(text));
            QTRY_COMPARE(server.clipboard(), text);
            session.stop();
            QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 3000);
        }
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
    void localDisplayIsExplicitAndCancellable() {
        QTemporaryDir directory(QStandardPaths::writableLocation(QStandardPaths::RuntimeLocation)
                                + QStringLiteral("/karyo-remote-XXXXXX"));
        QVERIFY(directory.isValid());
        QLocalServer server;
        QVERIFY(server.listen(directory.path() + QStringLiteral("/display")));
        RemoteSession session;
        RemoteOptions options;
        options.host = QStringLiteral("local");
        options.localDisplay = QStringLiteral("../escape");
        QVERIFY(!session.start(options));
        options.localDisplay = directory.path().right(6);
        options.shareClipboard = true;
        QVERIFY(!session.start(options));
        options.shareClipboard = false;
        QVERIFY(session.start(options));
        QTRY_VERIFY_WITH_TIMEOUT(server.hasPendingConnections(), 3000);
        auto *socket = server.nextPendingConnection();
        QVERIFY(socket);
        session.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 2000);
        QCOMPARE(session.state(), RemoteSession::State::Idle);
        delete socket;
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
