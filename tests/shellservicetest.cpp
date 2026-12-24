// SPDX-License-Identifier: GPL-3.0-or-later
#include "notify/notificationbanner.h"
#include "notify/notificationserver.h"
#include "polkit/authdialog.h"
#include "polkit/polkitagent.h"
#include "wifi.h"
#include "integrations.h"
#include <polkitqt1-agent-session.h>
#include <polkitqt1-details.h>
#include <QComboBox>
#include <QGuiApplication>
#include <QLabel>
#include <QPointer>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QFile>
#include <QWindow>
#include <QtTest>

using PolkitQt1::Agent::AsyncResult;
using PolkitQt1::Agent::Session;

namespace {

// What the agent asked of polkit-qt, in order.
struct PolkitCalls
{
    QList<QPointer<Session>> started;
    QList<AsyncResult *> refused, completed;
    bool helperStarts = true;
} polkit;

// The library reports the end of a conversation once, also from inside cancel().
void endConversation(Session *session, bool gained)
{
    if (session->property("ended").toBool())
        return;
    session->setProperty("ended", true);
    Q_EMIT session->completed(gained);
}

} // namespace

// The agent is linked to these instead of the library's definitions: no polkit
// helper, PAM conversation or D-Bus reply takes part.
void PolkitQt1::Agent::Session::initiate()
{
    polkit.started.append(this);
    // Bounded: an endless restart fails the test instead of the stack.
    if (!polkit.helperStarts && polkit.started.size() < 5)
        endConversation(this, false);
}
void PolkitQt1::Agent::Session::cancel() { endConversation(this, false); }
void PolkitQt1::Agent::Session::setResponse(const QString &) { }
void PolkitQt1::Agent::AsyncResult::setError(const QString &) { polkit.refused.append(this); }
void PolkitQt1::Agent::AsyncResult::setCompleted() { polkit.completed.append(this); }

class ShellServiceTest : public QObject
{
    Q_OBJECT
    static void request(PolkitPrompt &agent, AsyncResult *result)
    {
        const PolkitQt1::Identity::List accounts{PolkitQt1::UnixUserIdentity(uid_t(0)),
                                                 PolkitQt1::UnixUserIdentity(uid_t(1))};
        agent.begin("org.example.fixture", "Fixture request", PolkitQt1::Details(),
                    "fixture-cookie", accounts, result);
    }
    static AuthDialog *prompt()
    {
        for (QWidget *window : QApplication::topLevelWidgets()) {
            auto *dialog = qobject_cast<AuthDialog *>(window);
            if (dialog && dialog->isVisible())
                return dialog;
        }
        return nullptr;
    }
    static bool saysWrongPassword(const AuthDialog *dialog)
    {
        for (const QLabel *label : dialog->findChildren<QLabel *>()) {
            if (label->text().contains("password didn't work"))
                return true;
        }
        return false;
    }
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
    void dismissedPromptMakesRoomForTheNext_data()
    {
        QTest::addColumn<int>("way");
        QTest::newRow("escape") << 0;
        QTest::newRow("window-closed") << 1;
        QTest::newRow("hidden") << 2;
        QTest::newRow("polkit-cancels") << 3;
        QTest::newRow("destroyed") << 4;
    }
    void dismissedPromptMakesRoomForTheNext()
    {
        QFETCH(int, way);
        polkit = {};
        PolkitPrompt agent;
        AsyncResult first(nullptr), second(nullptr);
        request(agent, &first);
        const QPointer<AuthDialog> dialog = prompt();
        QVERIFY(dialog);
        QCOMPARE(polkit.started.size(), 1);
        const QPointer<Session> session = polkit.started.first();

        // Nothing was typed. LayerShellQt closes the QWindow when the
        // compositor takes the surface away, as it does with a monitor.
        if (way == 0) QTest::keyPress(dialog.data(), Qt::Key_Escape);
        else if (way == 1) dialog->windowHandle()->close();
        else if (way == 2) dialog->hide();
        else if (way == 3) agent.cancel();
        else delete dialog.data();
        QVERIFY(session && session->property("ended").toBool());
        QCOMPARE(polkit.started.size(), 1); // Not asked again.
        QCOMPARE(polkit.completed, QList<AsyncResult *>{&first});
        QCOMPARE(polkit.refused, polkit.completed);
        QVERIFY(!agent.gained());

        // The old dialog and session still wait for the event loop. Neither
        // their signals nor their deletion may reach the next prompt.
        QVERIFY(session);
        request(agent, &second);
        const QPointer<AuthDialog> next = prompt();
        QVERIFY(next && next != dialog);
        if (dialog) {
            dialog->identityChanged();
            dialog->cancelled();
        }
        session->completed(false);
        session->completed(true);
        QTRY_VERIFY(!dialog && !session);
        QVERIFY(next->isVisible());
        QVERIFY(!saysWrongPassword(next));
        QCOMPARE(polkit.started.size(), 2);
        QCOMPARE(polkit.completed.size(), 1);

        endConversation(polkit.started.last(), true);
        QCOMPARE(polkit.completed, (QList<AsyncResult *>{&first, &second}));
        QCOMPARE(polkit.refused.size(), 1);
        QVERIFY(agent.gained());
        QTRY_VERIFY(!next);
    }

    void wrongPasswordAsksAgainInTheSamePrompt()
    {
        polkit = {};
        PolkitPrompt agent;
        AsyncResult first(nullptr), early(nullptr), later(nullptr);
        request(agent, &first);
        const QPointer<AuthDialog> dialog = prompt();
        QVERIFY(dialog);
        request(agent, &early); // One prompt at a time.
        QCOMPARE(polkit.completed, QList<AsyncResult *>{&early});
        QCOMPARE(polkit.refused, polkit.completed);

        endConversation(polkit.started.first(), false);
        QCOMPARE(polkit.started.size(), 2);
        QVERIFY(dialog->isVisible());
        QVERIFY(saysWrongPassword(dialog));
        QCOMPARE(polkit.completed.size(), 1);

        endConversation(polkit.started.last(), true);
        QCOMPARE(polkit.completed, (QList<AsyncResult *>{&early, &first}));
        QCOMPARE(polkit.refused.size(), 1);

        QVERIFY(agent.gained());
        request(agent, &later);
        QVERIFY(!agent.gained());
        agent.cancel();
        QVERIFY(!agent.gained());
        QCOMPARE(polkit.completed, (QList<AsyncResult *>{&early, &first, &later}));
        QTRY_VERIFY(!dialog);
    }

    void accountChangeStartsOneConversation()
    {
        polkit = {};
        PolkitPrompt agent;
        AsyncResult result(nullptr);
        request(agent, &result);
        const QPointer<AuthDialog> dialog = prompt();
        QVERIFY(dialog);
        auto *accounts = dialog->findChild<QComboBox *>();
        QVERIFY(accounts);
        QCOMPARE(accounts->count(), 2);
        const QPointer<Session> previous = polkit.started.first();
        accounts->setCurrentIndex(1);
        QCOMPARE(polkit.started.size(), 2);
        QVERIFY(previous->property("ended").toBool());
        QVERIFY(!polkit.started.last()->property("ended").toBool());
        QVERIFY(!saysWrongPassword(dialog)); // Nobody typed one.

        previous->completed(true); // Too late: another account answers now.
        QVERIFY(polkit.completed.isEmpty());
        QVERIFY(dialog->isVisible());
        endConversation(polkit.started.last(), true);
        QCOMPARE(polkit.completed, QList<AsyncResult *>{&result});
        QVERIFY(polkit.refused.isEmpty());
        QTRY_VERIFY(!dialog);
    }

    void helperThatCannotStartEndsTheRequest()
    {
        polkit = {};
        polkit.helperStarts = false;
        PolkitPrompt agent;
        AsyncResult first(nullptr), second(nullptr);
        request(agent, &first);
        QCOMPARE(polkit.started.size(), 1);
        QCOMPARE(polkit.completed, QList<AsyncResult *>{&first});
        QCOMPARE(polkit.refused, polkit.completed);
        QVERIFY(!prompt());

        polkit.helperStarts = true;
        request(agent, &second);
        QVERIFY(prompt());
        QCOMPARE(polkit.completed.size(), 1);
        agent.cancel();
        QCOMPARE(polkit.completed, (QList<AsyncResult *>{&first, &second}));
    }
};
QTEST_MAIN(ShellServiceTest)
#include "shellservicetest.moc"
