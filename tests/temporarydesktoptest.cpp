// SPDX-License-Identifier: GPL-3.0-or-later
#include "desktopspaces.h"
#include "temporarydesktop.h"
#include <QApplication>
#include <QFile>
#include <QImage>
#include <QJsonDocument>
#include <QJsonArray>
#include <QPalette>
#include <QProcess>
#include <QSignalSpy>
#include <QSaveFile>
#include <QTest>
#include <QTextStream>
#include <QTimer>
#include <QWidget>
#include <QWindow>
#include <csignal>
#include <unistd.h>

class TemporaryDesktopTest : public QObject {
    Q_OBJECT
private:
    static void color(QWidget &window, const QColor &value) {
        window.setAutoFillBackground(true);
        auto palette = window.palette();
        palette.setColor(QPalette::Window, value);
        window.setPalette(palette);
        window.resize(320, 220);
    }
    static bool visible(const QString &name, const QColor &color) {
        const QString path = qEnvironmentVariable("KARYO_TEST_EVIDENCE") + '/' + name + ".png";
        if (QProcess::execute(QStringLiteral("grim"), {path})) return false;
        QImage image(path);
        int pixels = 0;
        for (int y = 0; y < image.height(); ++y)
            for (int x = 0; x < image.width(); ++x)
                if (image.pixelColor(x, y).rgb() == color.rgb()) ++pixels;
        return pixels > 10000;
    }
    static QJsonArray savedNames() {
        QFile file(qEnvironmentVariable("XDG_CONFIG_HOME") + "/karyo/desktops.json");
        if (!file.open(QIODevice::ReadOnly)) return {};
        return QJsonDocument::fromJson(file.readAll()).array();
    }
private Q_SLOTS:
    void nativeLifecycle() {
        DesktopSpaces spaces(nullptr, qEnvironmentVariable("KARYO_TEST_DESKTOPS_HELPER"));
        TemporaryDesktop remote;
        QTRY_VERIFY_WITH_TIMEOUT(spaces.available() && remote.available(), 5000);
        QCOMPARE(spaces.entries().size(), 1);
        QVERIFY(spaces.create(QStringLiteral("Local second")));
        QTRY_COMPARE_WITH_TIMEOUT(spaces.entries().size(), 2, 5000);
        QTRY_COMPARE_WITH_TIMEOUT(savedNames().size(), 2, 5000);

        QWidget window;
        window.setWindowTitle(QStringLiteral("Retained remote connection surface"));
        const QColor blue(20, 105, 191), green(30, 160, 80);
        color(window, blue);
        window.show();
        QTRY_VERIFY_WITH_TIMEOUT(window.windowHandle()->isExposed(), 3000);
        QTRY_VERIFY(visible(QStringLiteral("window-before-enter"), blue));
        QSignalSpy entered(&remote, &TemporaryDesktop::enteredDesktop);
        QSignalSpy left(&remote, &TemporaryDesktop::returnedToWindow);
        QSignalSpy failure(&remote, &TemporaryDesktop::failed);
        const auto *sameWindow = window.windowHandle();
        QVERIFY(remote.enter(window.windowHandle(), QStringLiteral("Remote test")));
        QTRY_COMPARE_WITH_TIMEOUT(entered.size(), 1, 5000);
        QTRY_COMPARE(spaces.entries().size(), 3);
        QTRY_VERIFY(spaces.entries().last().temporary);
        QCOMPARE(savedNames().size(), 2);
        QVERIFY(remote.entered());
        QVERIFY(visible(QStringLiteral("remote-entered"), blue));

        // Adding a persistent desktop reloads the same compositor while a
        // temporary desktop and its captured window are still live.
        QVERIFY(spaces.create(QStringLiteral("Local third")));
        QTRY_COMPARE_WITH_TIMEOUT(spaces.entries().size(), 4, 5000);
        QTRY_COMPARE_WITH_TIMEOUT(savedNames().size(), 3, 5000);
        QCOMPARE(savedNames().last().toString(), QStringLiteral("Local third"));
        QVERIFY(remote.entered());
        QVERIFY(visible(QStringLiteral("remote-after-reload"), blue));
        const QString temporaryId = remote.desktopId();

        auto *other = new QWidget;
        color(*other, green);
        other->setWindowTitle(QStringLiteral("Other application on temporary desktop"));
        other->show();
        QTRY_VERIFY(other->windowHandle()->isExposed());
        QTRY_VERIFY(visible(QStringLiteral("other-window-entered"), green));
        QVERIFY(remote.leave());
        QTRY_COMPARE_WITH_TIMEOUT(left.size(), 1, 5000);
        QVERIFY(left.last().at(0).toBool());
        QVERIFY(!remote.entered());
        QCOMPARE(window.windowHandle(), sameWindow);
        QCOMPARE(spaces.entries().size(), 4);
        QTRY_VERIFY(visible(QStringLiteral("window-returned"), blue));
        QVERIFY(!visible(QStringLiteral("other-window-preserved-hidden"), green));

        quint64 temporaryToken = 0;
        for (const auto &entry : spaces.entries())
            if (entry.id == temporaryId) temporaryToken = entry.token;
        QVERIFY(temporaryToken);
        QVERIFY(spaces.activate(temporaryToken));
        QTRY_VERIFY(visible(QStringLiteral("other-window-preserved-visible"), green));
        QVERIFY(!visible(QStringLiteral("remote-window-on-origin"), blue));
        delete other;
        QTRY_COMPARE_WITH_TIMEOUT(spaces.entries().size(), 3, 5000);
        QTRY_VERIFY(visible(QStringLiteral("empty-temporary-retired"), blue));
        QCOMPARE(savedNames().size(), 3);

        // The same mapped window can enter and return again. Empty temporary
        // desktops disappear immediately, with no accumulation in preferences.
        QVERIFY(remote.enter(window.windowHandle(), QStringLiteral("Remote again")));
        QTRY_COMPARE_WITH_TIMEOUT(entered.size(), 2, 5000);
        QTRY_COMPARE(spaces.entries().size(), 4);
        QVERIFY(remote.leave());
        QTRY_COMPARE_WITH_TIMEOUT(left.size(), 2, 5000);
        QVERIFY(!left.last().at(0).toBool());
        QTRY_COMPARE(spaces.entries().size(), 3);
        QCOMPARE(window.windowHandle(), sameWindow);
        QCOMPARE(savedNames().size(), 3);
        QCOMPARE(failure.size(), 0);

        // A real client disconnect must retire its empty desktop without
        // taking focus away from the user's other ordinary desktop.
        QProcess child;
        QByteArray childOutput;
        connect(&child, &QProcess::readyReadStandardOutput, this, [&] {
            childOutput += child.readAllStandardOutput();
        });
        child.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--controller-child")});
        QVERIFY(child.waitForStarted(3000));
        QTRY_VERIFY_WITH_TIMEOUT(childOutput.contains("TEMPORARY_CHILD_READY"), 5000);
        QTRY_COMPARE(spaces.entries().size(), 4);
        const auto elsewhere = spaces.entries()[1];
        QVERIFY(spaces.activate(elsewhere.token));
        QTRY_VERIFY(spaces.entries()[1].active);
        child.terminate();
        QTRY_VERIFY_WITH_TIMEOUT(child.state() == QProcess::NotRunning, 5000);
        QTRY_COMPARE_WITH_TIMEOUT(spaces.entries().size(), 3, 5000);
        QCOMPARE(spaces.entries()[1].id, elsewhere.id);
        QVERIFY(spaces.entries()[1].active);

        // The origin can be removed by a configuration change while the
        // viewer is remote. Return then chooses an existing ordinary desktop.
        const auto lastOrdinary = spaces.entries().last();
        QVERIFY(spaces.activate(lastOrdinary.token));
        QTRY_VERIFY(spaces.entries().last().active);
        QWidget fallbackWindow;
        color(fallbackWindow, green);
        fallbackWindow.show();
        QTRY_VERIFY(fallbackWindow.windowHandle()->isExposed());
        TemporaryDesktop fallback;
        QTRY_VERIFY(fallback.available());
        QSignalSpy fallbackEntered(&fallback, &TemporaryDesktop::enteredDesktop);
        QSignalSpy fallbackLeft(&fallback, &TemporaryDesktop::returnedToWindow);
        QVERIFY(fallback.enter(fallbackWindow.windowHandle(), QStringLiteral("Removed origin")));
        QTRY_COMPARE(fallbackEntered.size(), 1);
        QCOMPARE(fallback.originId(), lastOrdinary.id);
        const QString configuration = qEnvironmentVariable("KARYO_LABWC_CONFIG") + "/rc.xml";
        QFile configurationFile(configuration);
        QVERIFY(configurationFile.open(QIODevice::ReadOnly));
        auto configurationBytes = configurationFile.readAll();
        configurationFile.close();
        const QByteArray remove = "<name>Local third</name>";
        QCOMPARE(configurationBytes.count(remove), 1);
        configurationBytes.replace(remove, "");
        QCOMPARE(configurationBytes.count("number=\"3\""), 1);
        configurationBytes.replace("number=\"3\"", "number=\"2\"");
        QSaveFile replacement(configuration);
        QVERIFY(replacement.open(QIODevice::WriteOnly));
        QCOMPARE(replacement.write(configurationBytes), configurationBytes.size());
        QVERIFY(replacement.commit());
        QCOMPARE(::kill(qEnvironmentVariableIntValue("LABWC_PID"), SIGHUP), 0);
        QTRY_COMPARE_WITH_TIMEOUT(savedNames().size(), 2, 5000);
        QTRY_COMPARE(spaces.entries().size(), 3);
        QVERIFY(fallback.leave());
        QTRY_COMPARE(fallbackLeft.size(), 1);
        QTRY_COMPARE(spaces.entries().size(), 2);
        QCOMPARE(fallback.originId(), spaces.entries().first().id);
        QTRY_VERIFY(visible(QStringLiteral("removed-origin-fallback"), green));
    }
    void leaveTimeoutReportsReturn() {
        DesktopSpaces spaces(nullptr, qEnvironmentVariable("KARYO_TEST_DESKTOPS_HELPER"));
        TemporaryDesktop remote;
        QTRY_VERIFY_WITH_TIMEOUT(spaces.available() && remote.available(), 5000);
        QWidget window;
        color(window, QColor(20, 105, 191));
        window.show();
        QTRY_VERIFY_WITH_TIMEOUT(window.windowHandle()->isExposed(), 3000);
        const auto before = spaces.entries().size();
        QSignalSpy entered(&remote, &TemporaryDesktop::enteredDesktop);
        QSignalSpy left(&remote, &TemporaryDesktop::returnedToWindow);
        QSignalSpy failure(&remote, &TemporaryDesktop::failed);
        QVERIFY(remote.enter(window.windowHandle(), QStringLiteral("Unanswered leave")));
        QTRY_COMPARE_WITH_TIMEOUT(entered.size(), 1, 5000);
        QTRY_COMPARE(spaces.entries().size(), before + 1);
        QVERIFY(remote.leave());
        // Expire the request before the event loop can dispatch its reply.
        auto *timer = remote.findChild<QTimer *>();
        QVERIFY(timer && timer->isActive());
        QVERIFY(QMetaObject::invokeMethod(timer, "timeout", Qt::DirectConnection));
        QCOMPARE(failure.size(), 1);
        QCOMPARE(left.size(), 1);
        QVERIFY(!left.last().at(0).toBool());
        QVERIFY(!remote.entered() && !remote.pending());
        QVERIFY(remote.desktopId().isEmpty());
        QVERIFY(!remote.leave());
        // The compositor now handles both the late leave and the released
        // controller; only the one temporary desktop may disappear.
        QTRY_COMPARE_WITH_TIMEOUT(spaces.entries().size(), before, 5000);
        QTRY_VERIFY_WITH_TIMEOUT(window.windowHandle()->isExposed(), 3000);
        QVERIFY(remote.enter(window.windowHandle(), QStringLiteral("After timeout")));
        QTRY_COMPARE_WITH_TIMEOUT(entered.size(), 2, 5000);
        QTRY_COMPARE(spaces.entries().size(), before + 1);
        QVERIFY(remote.leave());
        QTRY_COMPARE_WITH_TIMEOUT(left.size(), 2, 5000);
        QTRY_COMPARE(spaces.entries().size(), before);
        QCOMPARE(failure.size(), 1);
    }
};
int main(int argc, char **argv) {
    QApplication app(argc, argv);
    if (app.arguments().contains(QStringLiteral("--controller-child"))) {
        QWidget window;
        window.resize(320, 220);
        window.show();
        TemporaryDesktop controller;
        QObject::connect(&controller, &TemporaryDesktop::enteredDesktop, &app, [] {
            QTextStream(stdout) << "TEMPORARY_CHILD_READY\n" << Qt::flush;
        });
        QObject::connect(&controller, &TemporaryDesktop::failed, &app, [&] { app.exit(2); });
        QTimer retry;
        QObject::connect(&retry, &QTimer::timeout, &app, [&] {
            if (controller.available() && window.windowHandle()->isExposed()) {
                if (!controller.enter(window.windowHandle(), QStringLiteral("Interrupted client"))) app.exit(3);
                retry.stop();
            }
        });
        retry.start(50);
        QTimer::singleShot(15000, &app, [&] { app.exit(4); });
        return app.exec();
    }
    TemporaryDesktopTest test;
    return QTest::qExec(&test, argc, argv);
}
#include "temporarydesktoptest.moc"
