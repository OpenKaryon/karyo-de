// SPDX-License-Identifier: GPL-3.0-or-later
#include "notify/notificationbanner.h"
#include "notify/notificationserver.h"
#include "polkit/authdialog.h"
#include "wifi.h"
#include "integrations.h"
#include <QGuiApplication>
#include <QLabel>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QFile>
#include <QtTest>

class ShellServiceTest : public QObject
{
    Q_OBJECT
private slots:
    void notificationPolicy()
    {
        NotificationServer server;
        QSignalSpy banners(&server, &NotificationServer::bannerRequested);
        QSignalSpy closed(&server, &NotificationServer::NotificationClosed);
        const auto notify = [&](uint replaces, const QVariantMap &hints = {}) {
            return server.Notify("fixture", replaces, {}, "Summary", "<b>Body</b>", {}, hints, 0);
        };
        const uint id = notify(0);
        QCOMPARE(banners.size(), 1);
        QCOMPARE(server.notifications().first().body, QStringLiteral("Body"));
        QCOMPARE(notify(id), id);
        QCOMPARE(server.notifications().size(), 1);
        server.setDoNotDisturb(true);
        notify(0);
        QCOMPARE(banners.size(), 2);
        notify(0, {{"urgency", 2}});
        QCOMPARE(banners.size(), 3);
        notify(0, {{"transient", true}});
        QCOMPARE(server.notifications().size(), 3);
        server.CloseNotification(id);
        QCOMPARE(closed.size(), 1);
        server.dismissAll();
        QVERIFY(server.notifications().isEmpty());
    }
    void closedNotificationHidesOnlyItsBanner_data()
    {
        QTest::addColumn<QVariantMap>("hints");
        QTest::newRow("ordinary") << QVariantMap();
        QTest::newRow("transient") << QVariantMap{{"transient", true}};
    }
    void closedNotificationHidesOnlyItsBanner()
    {
        QFETCH(QVariantMap, hints);
        NotificationServer server;
        NotificationBanner banner(&server, QGuiApplication::primaryScreen());
        connect(&server, &NotificationServer::bannerRequested, &banner, &NotificationBanner::showNotification);
        // A zero timeout is sticky: nothing but closing can hide the banner.
        const auto notify = [&] { return server.Notify("fixture", 0, {}, "Summary", "Body", {}, hints, 0); };
        const uint older = notify();
        const uint shown = notify();
        QVERIFY(banner.isVisible());
        server.CloseNotification(older);
        QVERIFY(banner.isVisible());
        server.CloseNotification(shown);
        QVERIFY(!banner.isVisible());
        notify();
        QVERIFY(banner.isVisible());
    }
    void authenticationTextIsLiteral()
    {
        const QString message = "Authentication is needed to run <b>/usr/bin/tool</b>";
        const QString command = "/usr/bin/tool  --name <font color=white>--force</font><br>&amp;";
        const QString account = "<u>Fixture User</u> (fixture)";
        const QString reply = "<a href='https://example.invalid'>Literal PAM text</a>";
        AuthDialog dialog(message, command, {account}, QGuiApplication::primaryScreen());
        const auto labelWith = [&dialog](const QString &text) -> QLabel * {
            for (auto *label : dialog.findChildren<QLabel *>())
                if (label->text() == text)
                    return label;
            return nullptr;
        };
        dialog.showInfo(reply);
        for (const QString &text : {message, command, AuthDialog::tr("As %1").arg(account), reply}) {
            const QLabel *label = labelWith(text);
            QVERIFY2(label, qPrintable(text));
            QCOMPARE(label->textFormat(), Qt::PlainText);
        }
        // The selection holds what the label displays, not what it was given.
        QLabel *shown = labelWith(command);
        shown->setSelection(0, int(command.size()));
        QCOMPARE(shown->selectedText(), command);
    }
    void wifiPasswordPolicy()
    {
        using namespace Karyo::Ui;
        QCOMPARE(wifiSecurity("WPA2"), WifiSecurity::Personal);
        QVERIFY(!validWifiPassword(WifiSecurity::Personal, "short"));
        QVERIFY(validWifiPassword(WifiSecurity::Personal, "eight888"));
        QVERIFY(!validWifiPassword(WifiSecurity::Personal, QString(64, 'z')));
        QVERIFY(validWifiPassword(WifiSecurity::Personal, QString(64, 'a')));
    }
    void optionalSettings()
    {
        const QByteArray before = qgetenv("PATH");
        QTemporaryDir directory;
        QVERIFY(directory.isValid());
        qputenv("PATH", directory.path().toUtf8());
        QVERIFY(Integrations::settingsProgram(false).isEmpty());
        QVERIFY(!Integrations::openSettings());
        QFile executable(directory.filePath("nm-connection-editor"));
        QVERIFY(executable.open(QIODevice::WriteOnly));
        executable.write("#!/bin/sh\nexit 0\n");
        executable.close();
        executable.setPermissions(QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner);
        QCOMPARE(Integrations::settingsProgram(true), executable.fileName());
        QVERIFY(Integrations::settingsProgram(false).isEmpty());
        qputenv("PATH", before);
    }
};
QTEST_MAIN(ShellServiceTest)
#include "shellservicetest.moc"
