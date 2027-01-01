// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotewindow.h"
#include "remotecanvas.h"
#include "desktopspaces.h"
#include "temporarydesktopmenu.h"
#include "vncfixture.h"
#include <karyo/ui/style.h>
#include <QApplication>
#include <QAbstractButton>
#include <QClipboard>
#include <QDeadlineTimer>
#include <QFile>
#include <QFrame>
#include <QLabel>
#include <QLineEdit>
#include <QLocalServer>
#include <QLocalSocket>
#include <QMenu>
#include <QMouseEvent>
#include <QProcess>
#include <QShortcut>
#include <QScreen>
#include <QSignalSpy>
#include <QSpinBox>
#include <QTemporaryDir>
#include <QTest>
#include <QTcpServer>
#include <QWindow>

class RemoteWindowTest : public QObject {
    Q_OBJECT
private:
    static bool capture(const QString &name, const QColor &color) {
        const auto path = qEnvironmentVariable("KARYO_TEST_EVIDENCE") + '/' + name + ".png";
        if (QProcess::execute(QStringLiteral("grim"), {path})) return false;
        QImage image(path);
        int pixels = 0;
        for (int y = 0; y < image.height(); ++y)
            for (int x = 0; x < image.width(); ++x)
                if (image.pixelColor(x, y).rgb() == color.rgb()) ++pixels;
        return pixels > 10000;
    }
    static QRect capturedRemoteBounds(const QString &name, const QColor &color) {
        const QImage image(qEnvironmentVariable("KARYO_TEST_EVIDENCE") + '/' + name + ".png");
        QRect bounds;
        for (int y = 0; y < image.height(); ++y)
            for (int x = 0; x < image.width(); ++x)
                if (image.pixelColor(x, y).rgb() == color.rgb()) bounds |= QRect(x, y, 1, 1);
        return bounds;
    }
    static RemoteOptions options(const TestVncServer &server) {
        RemoteOptions value;
        value.host = QStringLiteral("127.0.0.1");
        value.port = server.port;
        value.password = QStringLiteral("vnc-test");
        value.shareClipboard = true;
        return value;
    }
private Q_SLOTS:
    void windowedShortcutIsAvailableToGuest() {
        RemoteWindow window;
        auto *escape = window.findChild<QShortcut *>();
        QVERIFY(escape);
        QCOMPARE(escape->key(), QKeySequence(Qt::CTRL | Qt::SHIFT | Qt::Key_F12));
        QVERIFY(!escape->isEnabled());
        QVERIFY(!window.returnToWindow());
    }

    void startLocalDisplayOnTemporaryDesktop() {
        DesktopSpaces spaces(nullptr, qEnvironmentVariable("KARYO_TEST_DESKTOPS_HELPER"));
        QTRY_VERIFY(spaces.available() && spaces.entries().size() == 1);
        const auto origin = spaces.entries().first().id;
        // Keep the socket name short even for long build paths.
        QTemporaryDir runtime(QStringLiteral("/tmp/karyo-display-XXXXXX"));
        QTemporaryDir endpoint(runtime.path() + QStringLiteral("/karyo-remote-XXXXXX"));
        QVERIFY(runtime.isValid() && endpoint.isValid());
        QLocalServer server;
        QVERIFY(server.listen(endpoint.filePath(QStringLiteral("display"))));
        auto env = QProcessEnvironment::systemEnvironment();
        const auto display = env.value(QStringLiteral("WAYLAND_DISPLAY"));
        if (!display.startsWith('/'))
            env.insert(QStringLiteral("WAYLAND_DISPLAY"),
                       env.value(QStringLiteral("XDG_RUNTIME_DIR")) + '/' + display);
        env.insert(QStringLiteral("XDG_RUNTIME_DIR"), runtime.path());
        QProcess viewer;
        viewer.setProcessEnvironment(env);
        const QStringList args{QStringLiteral("--local-display"), endpoint.path().right(6)};
        viewer.start(REMOTE_VIEWER, args + QStringList{QStringLiteral("--unexpected")});
        QVERIFY(viewer.waitForFinished(5000));
        QCOMPARE(viewer.exitCode(), 2);
        QVERIFY(!server.hasPendingConnections());
        viewer.start(REMOTE_VIEWER, args + QStringList{QStringLiteral("--separate-desktop")});
        QTRY_VERIFY(server.hasPendingConnections());
        auto *socket = server.nextPendingConnection();
        QVERIFY(socket);
        // The user can return even while waiting for the first RFB response.
        auto current = [&]() -> QString {
            for (const auto &entry : spaces.entries())
                if (entry.active && entry.temporary) return entry.id;
            return {};
        };
        QTRY_VERIFY(!current().isEmpty());
        QCOMPARE(spaces.entries().size(), 2);
        const auto id = current();
        QMenu menu;
        TemporaryDesktopMenu::append(&menu, {{id, QStringLiteral("Local display")}});
        auto *action = menu.findChild<QAction *>(QStringLiteral("temporary-return-") + id);
        QVERIFY(action);
        QTRY_VERIFY(action->isEnabled());
        action->trigger();
        QTRY_COMPARE(spaces.entries().size(), 1);
        QCOMPARE(spaces.entries().first().id, origin);
        QCOMPARE(socket->state(), QLocalSocket::ConnectedState);
        QVERIFY(!server.hasPendingConnections());
        viewer.terminate();
        QVERIFY(viewer.waitForFinished(5000));
    }

    void nativeConnectedPresentation() {
        Karyo::Ui::applyStyle();
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        DesktopSpaces spaces(nullptr, qEnvironmentVariable("KARYO_TEST_DESKTOPS_HELPER"));
        RemoteWindow window;
        window.show();
        QTRY_VERIFY_WITH_TIMEOUT(window.windowHandle()->isExposed()
            && window.desktopController()->available() && spaces.available(), 5000);
        QCOMPARE(spaces.entries().size(), 1);
        auto *nativeWindow = window.windowHandle();
        window.findChild<QLineEdit *>(QStringLiteral("remote-host"))->setText(QStringLiteral("127.0.0.1"));
        window.findChild<QSpinBox *>(QStringLiteral("remote-port"))->setValue(server.port);
        window.findChild<QLineEdit *>(QStringLiteral("remote-password"))->setText(QStringLiteral("vnc-test"));
        auto *connectButton = window.findChild<QAbstractButton *>(QStringLiteral("remote-connect"));
        QVERIFY(connectButton && connectButton->isEnabled());
        QSignalSpy frames(window.session(), &RemoteSession::frameChanged);
        QTest::mouseClick(connectButton, Qt::LeftButton);
        QTRY_COMPARE_WITH_TIMEOUT(window.session()->state(), RemoteSession::State::Connected, 8000);
        QTRY_VERIFY(!frames.isEmpty());
        QTRY_VERIFY(capture(QStringLiteral("vnc-window-connected"), server.color));
        QProcess pointer;
        pointer.start(QStringLiteral(REMOTE_POINTER_PROBE));
        QVERIFY(pointer.waitForStarted(2000));
        auto lineReady = [&] {
            QDeadlineTimer deadline(2000);
            while (!pointer.canReadLine()) {
                if (deadline.hasExpired() || !pointer.waitForReadyRead(deadline.remainingTime())) return false;
            }
            return true;
        };
        QVERIFY(lineReady());
        QCOMPARE(pointer.readLine().trimmed(), QByteArray("READY"));
        // The helper has created the seat's first real pointer. Let Qt receive
        // its capabilities and bind wl_pointer before sending input events.
        QGuiApplication::sync();
        QTest::qWait(100);
        auto send = [&](const QByteArray &command) {
            pointer.write(command + '\n');
            if (pointer.bytesToWrite() && !pointer.waitForBytesWritten(2000)) return false;
            if (!lineReady()) return false;
            const auto response = pointer.readLine().trimmed();
            if (response != "OK") qWarning() << command << response << pointer.readAllStandardError();
            return response == "OK";
        };
        auto move = [&](const QPoint &point) {
            const auto screen = QGuiApplication::primaryScreen()->size();
            return send("move " + QByteArray::number(point.x()) + ' ' + QByteArray::number(point.y())
                + ' ' + QByteArray::number(screen.width()) + ' ' + QByteArray::number(screen.height()));
        };
        // A normal Wayland client cannot infer its compositor's global window
        // placement. Use the actual captured remote image for absolute input.
        const auto target = capturedRemoteBounds(QStringLiteral("vnc-window-connected"), server.color);
        QVERIFY(!target.isEmpty());
        QVERIFY(move(target.center()));
        QVERIFY(send("button 1"));
        QVERIFY(send("button 0"));
        QTest::keyClick(window.canvas(), Qt::Key_A);
        QTRY_VERIFY2(qAbs(server.pointerX.load() - 160) <= 1,
            qPrintable(QStringLiteral("Actual remote X: %1").arg(server.pointerX.load())));
        QTRY_VERIFY2(qAbs(server.pointerY.load() - 100) <= 1,
            qPrintable(QStringLiteral("Actual remote Y: %1").arg(server.pointerY.load())));
        QTRY_COMPARE(server.keyDown.load(), 1);
        QTRY_COMPARE(server.keyUp.load(), 1);
        QTest::keyPress(window.canvas(), Qt::Key_Control);
        QTRY_COMPARE(server.keyDown.load(), 2);
        QVERIFY(window.showOnDesktop());
        QTRY_VERIFY_WITH_TIMEOUT(window.isFullScreen() && window.desktopController()->entered(), 5000);
        QTRY_COMPARE(spaces.entries().size(), 2);
        QVERIFY(window.findChild<QShortcut *>()->isEnabled());
        QTRY_VERIFY(spaces.entries().last().temporary);
        QCOMPARE(window.windowHandle(), nativeWindow);
        QCOMPARE(server.connections.load(), 1);
        QTRY_COMPARE(server.keyUp.load(), 2);
        QTest::keyRelease(window.canvas(), Qt::Key_Control);
        QVERIFY(QProcess::execute(QStringLiteral("wtype"), {QStringLiteral("-M"), QStringLiteral("logo"),
            QStringLiteral("-k"), QStringLiteral("Tab"), QStringLiteral("-m"), QStringLiteral("logo")}) == 0);
        QTRY_VERIFY(spaces.entries().first().active);
        QCOMPARE(server.connections.load(), 1);
        QVERIFY(!capture(QStringLiteral("vnc-hidden-on-local-desktop"), server.color));
        QVERIFY(QProcess::execute(QStringLiteral("wtype"), {QStringLiteral("-M"), QStringLiteral("logo"),
            QStringLiteral("-M"), QStringLiteral("shift"), QStringLiteral("-k"), QStringLiteral("Tab"),
            QStringLiteral("-m"), QStringLiteral("shift"), QStringLiteral("-m"), QStringLiteral("logo")}) == 0);
        QTRY_VERIFY(spaces.entries().last().active);
        QTRY_VERIFY(capture(QStringLiteral("vnc-desktop-controls"), server.color));
        auto *controls = window.findChild<QFrame *>(QStringLiteral("remote-local-controls"));
        QVERIFY(controls);
        QTRY_VERIFY_WITH_TIMEOUT(!controls->isVisible(), 5000);
        // Fullscreen covers the headless output; Qt's global-origin estimate
        // may still describe the earlier normal window on some Qt versions.
        QVERIFY(move(QPoint(QGuiApplication::primaryScreen()->size().width() / 2, 1)));
        QTRY_VERIFY(controls->isVisible());
        QTest::qWait(150); // Let the newly exposed local overlay reach the output.
        QVERIFY(capture(QStringLiteral("vnc-desktop-revealed-controls"), server.color));
        auto *restore = window.findChild<QAbstractButton *>(QStringLiteral("remote-return-window"));
        QVERIFY(restore && restore->isVisible());
        QVERIFY(move(restore->mapTo(&window, restore->rect().center())));
        QVERIFY(send("button 1"));
        QVERIFY(send("button 0"));
        QTRY_VERIFY_WITH_TIMEOUT(!window.isFullScreen() && !window.desktopController()->entered(), 5000);
        QTRY_COMPARE(spaces.entries().size(), 1);
        QCOMPARE(window.windowHandle(), nativeWindow);
        QCOMPARE(server.connections.load(), 1);
        QCOMPARE(window.session()->state(), RemoteSession::State::Connected);
        QVERIFY(!window.findChild<QShortcut *>()->isEnabled());
        QTRY_VERIFY(capture(QStringLiteral("vnc-returned-same-connection"), server.color));

        // The local escape remains available after the remote server drops
        // this client. Reconnecting does not reset the remote application.
        QVERIFY(window.showOnDesktop());
        QTRY_VERIFY(window.desktopController()->entered());
        server.disconnectClients();
        QTRY_COMPARE_WITH_TIMEOUT(window.session()->state(), RemoteSession::State::Error, 5000);
        QVERIFY(!window.session()->message().isEmpty());
        QVERIFY(window.returnToWindow());
        QTRY_COMPARE(spaces.entries().size(), 1);
        auto *retry = window.findChild<QAbstractButton *>(QStringLiteral("remote-reconnect"));
        QVERIFY(retry && retry->isVisible());
        QTest::mouseClick(retry, Qt::LeftButton);
        QTRY_COMPARE_WITH_TIMEOUT(window.session()->state(), RemoteSession::State::Connected, 8000);
        QCOMPARE(server.connections.load(), 2);
        QCOMPARE(server.keyDown.load(), 2);
        QTRY_VERIFY(capture(QStringLiteral("vnc-reconnected"), server.color));
        // The panel's menu discovers the actual live viewer on this private
        // session bus and addresses its unique owner and current desktop ID.
        QVERIFY(window.showOnDesktop());
        QTRY_VERIFY(window.desktopController()->entered());
        const auto id = window.desktopController()->desktopId();
        QMenu menu;
        TemporaryDesktopMenu::append(&menu, {{id, QStringLiteral("Remote test")},
            {QStringLiteral("no-such-desktop"), QStringLiteral("Stale entry")}});
        auto *returnAction = menu.findChild<QAction *>(QStringLiteral("temporary-return-") + id);
        auto *staleAction = menu.findChild<QAction *>(QStringLiteral("temporary-return-no-such-desktop"));
        QVERIFY(returnAction && staleAction);
        QTRY_VERIFY(returnAction->isEnabled());
        QVERIFY(!staleAction->isEnabled());
        returnAction->trigger();
        QTRY_VERIFY(!window.desktopController()->entered() && !window.isFullScreen());
        QTRY_COMPARE(spaces.entries().size(), 1);
        QCOMPARE(server.connections.load(), 2);
        QCOMPARE(window.windowHandle(), nativeWindow);
        window.disconnectRemote();
        QTRY_VERIFY(!window.session()->active());
        QTRY_COMPARE(server.departures.load(), 2);
        QCOMPARE(spaces.entries().size(), 1);
        window.close();
        pointer.write("quit\n");
        QVERIFY(pointer.waitForFinished(2000));
        QCOMPARE(pointer.exitCode(), 0);
    }
    void sameClipboardTextReachesEachConnection() {
        RemoteWindow window;
        window.show();
        QTRY_VERIFY(window.windowHandle()->isExposed());
        const auto text = QStringLiteral("Copied before connecting");
        for (int connection = 0; connection < 2; ++connection) {
            TestVncServer server; // A new peer that has not seen the text.
            server.start();
            QTRY_VERIFY(server.ready.load());
            QApplication::clipboard()->setText(text);
            QVERIFY(window.connectTo(options(server)));
            QTRY_COMPARE_WITH_TIMEOUT(window.session()->state(), RemoteSession::State::Connected, 8000);
            Q_EMIT QApplication::clipboard()->dataChanged();
            window.session()->key(0x61, true);
            QTRY_COMPARE(server.keyDown.load(), 1);
            QVERIFY(server.clipboard().isEmpty());
            QApplication::clipboard()->setText(text);
            QTRY_COMPARE(server.clipboard(), text);
            window.disconnectRemote();
            QTRY_VERIFY_WITH_TIMEOUT(!window.session()->active(), 3000);
        }
    }
    void desktopLossRestoresControlsAndKeepsConnection() {
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        RemoteWindow window;
        window.show();
        QTRY_VERIFY(window.windowHandle()->isExposed());
        QVERIFY(window.connectTo(options(server)));
        QTRY_COMPARE_WITH_TIMEOUT(window.session()->state(), RemoteSession::State::Connected, 8000);
        auto *regular = window.findChild<QAbstractButton *>(QStringLiteral("remote-disconnect"));
        auto *overlay = window.findChild<QFrame *>(QStringLiteral("remote-local-controls"));
        QVERIFY(regular && overlay);
        auto *desktop = window.desktopController();
        QTRY_VERIFY(desktop->available());
        QVERIFY(window.showOnDesktop());
        QTRY_VERIFY(desktop->entered() && window.isFullScreen() && !regular->isVisible());
        QSignalSpy failure(desktop, &TemporaryDesktop::failed);
        QVERIFY(window.returnToWindow());
        auto *timer = desktop->findChild<QTimer *>();
        QVERIFY(timer && timer->isActive());
        QVERIFY(QMetaObject::invokeMethod(timer, "timeout", Qt::DirectConnection));
        QCOMPARE(failure.size(), 1);
        const auto message = failure.first().first().toString();
        QVERIFY(!message.isEmpty());
        QTRY_VERIFY(!window.isFullScreen() && regular->isVisible());
        QVERIFY(!overlay->isVisible());
        bool shown = false;
        for (auto *label : window.findChildren<QLabel *>()) shown |= label->isVisible() && label->text() == message;
        QVERIFY(shown);
        QCOMPARE(window.session()->state(), RemoteSession::State::Connected);
        QCOMPARE(server.connections.load(), 1);
        window.disconnectRemote();
        QTRY_VERIFY_WITH_TIMEOUT(!window.session()->active(), 3000);
    }
    void dragReleasedAtRevealEdgeReachesRemote() {
        TestVncServer server;
        server.start();
        QTRY_VERIFY(server.ready.load());
        RemoteSession session;
        QVERIFY(session.start(options(server)));
        QTRY_COMPARE_WITH_TIMEOUT(session.state(), RemoteSession::State::Connected, 8000);
        RemoteCanvas canvas(&session); // Never shown; events are delivered directly.
        canvas.resize(640, 400);
        canvas.setFrame(QImage(320, 200, QImage::Format_RGB32));
        canvas.setStatus(true, {});
        canvas.setRevealEdge(true);
        QCOMPARE(canvas.imageRect(), QRect(0, 0, 640, 400));
        QSignalSpy reveals(&canvas, &RemoteCanvas::revealControls);
        auto mouse = [&canvas](QEvent::Type type, const QPointF &position, Qt::MouseButton button, Qt::MouseButtons held) {
            QMouseEvent event(type, position, position, button, held, Qt::NoModifier);
            QApplication::sendEvent(&canvas, &event);
        };
        mouse(QEvent::MouseButtonPress, {320, 200}, Qt::LeftButton, Qt::LeftButton);
        QTRY_COMPARE(server.pointerY.load(), 100);
        QTRY_COMPARE(server.pointerPress.load(), 1);
        mouse(QEvent::MouseMove, {320, 6}, Qt::NoButton, Qt::LeftButton);
        QTRY_COMPARE(server.pointerY.load(), 3);
        QTRY_COMPARE(server.pointerPress.load(), 2);
        mouse(QEvent::MouseButtonRelease, {320, 2}, Qt::LeftButton, Qt::NoButton);
        QTRY_COMPARE(server.pointerY.load(), 1);
        QCOMPARE(server.pointerX.load(), 160);
        QCOMPARE(reveals.size(), 0);

        // Without a remote drag, hovering and clicking the edge stay local.
        mouse(QEvent::MouseMove, {320, 6}, Qt::NoButton, Qt::NoButton);
        mouse(QEvent::MouseButtonPress, {320, 6}, Qt::LeftButton, Qt::LeftButton);
        mouse(QEvent::MouseButtonRelease, {320, 6}, Qt::LeftButton, Qt::NoButton);
        QCOMPARE(reveals.size(), 3);
        // Input is ordered: any forwarded pointer event would precede this key.
        session.key(0x61, true);
        QTRY_COMPARE(server.keyDown.load(), 1);
        QCOMPARE(server.pointerY.load(), 1);
        QCOMPARE(server.pointerPress.load(), 2); // The release carried no buttons.
        session.stop();
        QTRY_VERIFY_WITH_TIMEOUT(!session.active(), 3000);
    }
    void closeDuringHandshake() {
        QTcpServer server;
        QVERIFY(server.listen(QHostAddress::LocalHost));
        RemoteWindow window;
        window.show();
        QTRY_VERIFY(window.windowHandle()->isExposed());
        RemoteOptions options;
        options.host = QStringLiteral("127.0.0.1");
        options.port = server.serverPort();
        QVERIFY(window.connectTo(options));
        QTRY_VERIFY(server.hasPendingConnections());
        window.close();
        QTRY_VERIFY_WITH_TIMEOUT(!window.session()->active() && !window.isVisible(), 3000);
        QCOMPARE(window.session()->state(), RemoteSession::State::Idle);
    }
};
int main(int argc, char **argv) {
    QApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("karyo-remote-test"));
    app.setDesktopFileName(QStringLiteral("karyo-remote"));
    app.setQuitOnLastWindowClosed(false);
    RemoteWindowTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "remotewindowtest.moc"
