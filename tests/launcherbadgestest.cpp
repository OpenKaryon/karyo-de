// SPDX-License-Identifier: GPL-3.0-or-later
#include "launcherbadges.h"
#include "buttons.h"
#include <QDBusConnectionInterface>
#include <QSignalSpy>
#include <QLibrary>
#include <QtTest>

namespace {
const QString Chat = QStringLiteral("org.example.Chat.desktop");
const QString Mail = QStringLiteral("org.example.Mail.desktop");
bool send(const QDBusConnection &bus, const QString &id, const QVariantMap &properties)
{
    auto message = QDBusMessage::createSignal(QStringLiteral("/com/canonical/unity/launcherentry"),
        QStringLiteral("com.canonical.Unity.LauncherEntry"), QStringLiteral("Update"));
    message << QStringLiteral("application://") + id << properties;
    return bus.send(message);
}
QImage renderButton(DockButton &button)
{
    QImage image(button.size(), QImage::Format_ARGB32_Premultiplied);
    image.fill(Qt::transparent); button.render(&image);
    return image;
}
int cornerRedPixels(DockButton &button)
{
    const auto image = renderButton(button);
    int count = 0;
    for (int y=0; y<22; ++y)
        for (int x=image.width()/2; x<image.width(); ++x) {
            const auto color = image.pixelColor(x,y);
            if (color.alpha()>250 && qAbs(color.red()-224)<4 && qAbs(color.green()-85)<4 && qAbs(color.blue()-85)<4) ++count;
        }
    return count;
}
}

class LauncherBadgesTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void guestIndicatorPreservesBadges()
    {
        DockButton button(AppStyle::fallback("Viewer"));
        button.setState(DockButton::State::Running);
        button.setBadge(99);
        const auto plain = renderButton(button);
        const auto unread = cornerRedPixels(button);
        button.setGuestIndicator(true);
        const auto guest = renderButton(button);
        QVERIFY(plain.copy(0, 20, 17, 15) != guest.copy(0, 20, 17, 15));
        QCOMPARE(cornerRedPixels(button), unread);
        QCOMPARE(plain.copy(0, 35, 40, 5), guest.copy(0, 35, 40, 5));
        button.setGuestIndicator(false);
        QCOMPARE(renderButton(button), plain);
    }

    void nativeCountUpdatesAndSenderLifetime()
    {
        LauncherBadges badges;
        QSignalSpy changed(&badges, &LauncherBadges::changed);
        QVERIFY(QDBusConnection::sessionBus().interface()->isServiceRegistered("com.canonical.Unity").value());
        {
            const auto producer=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"badge-producer");
            QVERIFY(producer.isConnected());
            QVERIFY(send(producer,Chat,{{"count",QVariant::fromValue<qlonglong>(3)},{"count-visible",true}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),QStringList{Chat});
            const auto updates=changed.count();
            QVERIFY(send(producer,Chat,{{"count",QVariant::fromValue<qlonglong>(2)}}));
            QVERIFY(send(producer,Mail,{{"count",QVariant::fromValue<qlonglong>(1)},{"count-visible",true}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),(QStringList{Chat,Mail}));
            QCOMPARE(changed.count(),updates+2); // A changed visible number repaints the badge.
            QCOMPARE(badges.badges().value(Chat),2);
            QVERIFY(send(producer,Chat,{{"count",QVariant::fromValue<qlonglong>(0)}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),QStringList{Mail});
            QVERIFY(send(producer,Chat,{{"urgent",true}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),(QStringList{Chat,Mail}));
            QVERIFY(send(producer,Chat,{{"urgent",false}}));
            QVERIFY(send(producer,Mail,{{"count-visible",false}}));
            QTRY_VERIFY(badges.attentionDesktopIds().isEmpty());
            QVERIFY(send(producer,Chat,{{"progress",0.5},{"progress-visible",true}}));
            QVERIFY(send(producer,Mail,{{"count-visible",true}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),QStringList{Mail});
        }
        QDBusConnection::disconnectFromBus("badge-producer");
        QTRY_VERIFY(badges.attentionDesktopIds().isEmpty());
    }

    void independentSendersKeepTheirOwnState()
    {
        LauncherBadges badges;
        const auto first=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"badge-first");
        {
            const auto second=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"badge-second");
            QVERIFY(send(first,Chat,{{"urgent",true}}));
            QVERIFY(send(second,Chat,{{"urgent",true}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),QStringList{Chat});
            QVERIFY(send(first,Chat,{{"urgent",false}}));
            QVERIFY(send(second,Mail,{{"urgent",true}}));
            QTRY_COMPARE(badges.attentionDesktopIds(),(QStringList{Chat,Mail}));
        }
        QDBusConnection::disconnectFromBus("badge-second");
        QTRY_VERIFY(badges.attentionDesktopIds().isEmpty());
        QDBusConnection::disconnectFromBus("badge-first");
    }

    void twoDigitCapAndPartialVisibility()
    {
        LauncherBadges badges;
        {
            const auto producer=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"badge-counts");
            for (qlonglong count:{1,9,10,98,99,100,1200}) {
                QVERIFY(send(producer,Chat,{{"count",QVariant::fromValue(count)},{"count-visible",true}}));
                QTRY_COMPARE(badges.badges().value(Chat),int(qMin<qlonglong>(count,99)));
            }
            QVERIFY(send(producer,Chat,{{"count-visible",false}}));
            QTRY_VERIFY(badges.badges().isEmpty());
            QVERIFY(send(producer,Chat,{{"urgent",true}}));
            QTRY_VERIFY(badges.badges().contains(Chat));
            QCOMPARE(badges.badges().value(Chat),0); // Attention without a visible number.
            QVERIFY(send(producer,Chat,{{"count-visible",true}}));
            QTRY_COMPARE(badges.badges().value(Chat),99);
            QVERIFY(send(producer,Chat,{{"count",QVariant::fromValue<qlonglong>(12)}}));
            QTRY_COMPARE(badges.badges().value(Chat),12);
            QVERIFY(send(producer,Chat,{{"count",QVariant::fromValue<qlonglong>(0)},{"urgent",false}}));
            QTRY_VERIFY(badges.badges().isEmpty());
        }
        QDBusConnection::disconnectFromBus("badge-counts");
    }

    void duplicateReportsAreNotAddedTogether()
    {
        LauncherBadges badges;
        const auto first=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"count-first");
        QVERIFY(send(first,Chat,{{"count",QVariant::fromValue<qlonglong>(7)},{"count-visible",true}}));
        QTRY_COMPARE(badges.badges().value(Chat),7);
        {
            const auto second=QDBusConnection::connectToBus(QDBusConnection::SessionBus,"count-second");
            QVERIFY(send(second,Chat,{{"count",QVariant::fromValue<qlonglong>(12)},{"count-visible",true}}));
            QTRY_COMPARE(badges.badges().value(Chat),12);
            QVERIFY(send(first,Chat,{{"count",QVariant::fromValue<qlonglong>(9)}}));
        }
        QDBusConnection::disconnectFromBus("count-second");
        QTRY_COMPARE(badges.badges().value(Chat),9);
        QVERIFY(send(first,Chat,{{"count-visible",false}}));
        QTRY_VERIFY(badges.badges().isEmpty());
        QDBusConnection::disconnectFromBus("count-first");
    }

    void stockLegacyClientLibrary()
    {
        LauncherBadges badges;
        QLibrary library(QStringLiteral("libunity.so.9"));
        if (!library.load()) QSKIP("Optional stock legacy-client library is not installed");
        using Object=void *;
        const auto inspector=reinterpret_cast<Object (*)()>(library.resolve("unity_inspector_get_default"));
        const auto running=reinterpret_cast<int (*)(Object)>(library.resolve("unity_inspector_get_unity_running"));
        const auto entryForId=reinterpret_cast<Object (*)(const char *)>(library.resolve("unity_launcher_entry_get_for_desktop_id"));
        const auto setCount=reinterpret_cast<void (*)(Object,qint64)>(library.resolve("unity_launcher_entry_set_count"));
        const auto setVisible=reinterpret_cast<void (*)(Object,int)>(library.resolve("unity_launcher_entry_set_count_visible"));
        QVERIFY(inspector && running && entryForId && setCount && setVisible);
        auto *client=inspector(); QVERIFY(client);
        QTRY_VERIFY(running(client));
        auto *entry=entryForId("org.example.LegacyChat.desktop"); QVERIFY(entry);
        setCount(entry,4); setVisible(entry,true);
        QTRY_COMPARE(badges.attentionDesktopIds(),QStringList{"org.example.LegacyChat.desktop"});
        QCOMPARE(badges.badges().value("org.example.LegacyChat.desktop"),4);
        setCount(entry,0); setVisible(entry,false);
        QTRY_VERIFY(badges.attentionDesktopIds().isEmpty());
        // The library owns the shared inspector and may still have GLib callbacks.
        library.setLoadHints(QLibrary::PreventUnloadHint);
    }

    void cornerBadgePreservesWindowIndicator()
    {
        DockButton button(AppStyle::fallback("org.example.Chat"));
        for (auto state:{DockButton::State::Idle,DockButton::State::Running,DockButton::State::Focused}) {
            button.setState(state); button.setBadge(0);
            const auto original=renderButton(button);
            QCOMPARE(cornerRedPixels(button),0);
            const auto bottom=original.copy(0,33,button.width(),7);
            for (int count:{1,9,10,99,100,1200}) {
                button.setBadge(count);
                QCOMPARE(button.state(),state);
                QCOMPARE(button.badgeCount(),qMin(count,99));
                QCOMPARE(button.badgeText(),QString::number(qMin(count,99)));
                QVERIFY(button.badgeText().size()<=2);
                QVERIFY(!button.badgeText().contains('+'));
                QVERIFY(button.needsAttention());
                // The corner marker must be visible, independently of its chosen diameter.
                QVERIFY(cornerRedPixels(button)>0);
                QCOMPARE(renderButton(button).copy(0,33,button.width(),7),bottom);
            }
            button.setBadge(0,true);
            QVERIFY(button.needsAttention());QVERIFY(button.badgeText().isEmpty());
            QVERIFY(cornerRedPixels(button)>0);
            QCOMPARE(renderButton(button).copy(0,33,button.width(),7),bottom);
            button.setBadge(0);
            QVERIFY(!button.needsAttention());
            QCOMPARE(button.state(),state);
            QCOMPARE(renderButton(button),original);
        }
    }
};
QTEST_MAIN(LauncherBadgesTest)
#include "launcherbadgestest.moc"
