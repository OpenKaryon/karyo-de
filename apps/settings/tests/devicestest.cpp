// SPDX-License-Identifier: GPL-3.0-or-later
#include "blueztypes.h"
#include "pages.h"
#include "widgets.h"
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusMetaType>
#include <QDBusVariant>
#include <QDBusVirtualObject>
#include <QLabel>
#include <QPushButton>
#include <QTimer>
#include <QtTest>
#include <memory>

class FakeBluez : public QDBusVirtualObject
{
    Q_OBJECT
public:
    bool adapter = true, powered = true, connected = false, denied = false;
    bool device = true, failReads = false, holdReads = false;
    int changes = 0, reads = 0;
    QList<QDBusMessage> held;
    QString introspect(const QString &) const override { return { }; }
    bool handleMessage(const QDBusMessage &call, const QDBusConnection &bus) override
    {
        using namespace Karyo::Bluetooth;
        if (call.member() == "GetManagedObjects")
        {
            ++reads;
            if (failReads)
            {
                bus.send(call.createErrorReply("org.bluez.Error.Failed", "Readback failed by QA"));
                return true;
            }
            ObjectMap objects;
            if (adapter)
                objects.insert(QDBusObjectPath("/org/bluez/hci0"),
                    InterfaceMap {
                        { "org.bluez.Adapter1", { { "Powered", powered }, { "Alias", "QA Adapter" } } } });
            if (device)
                objects.insert(QDBusObjectPath("/org/bluez/hci0/dev_01"),
                    InterfaceMap { { "org.bluez.Device1",
                        { { "Paired", true }, { "Connected", connected }, { "Alias", "QA Headset" } } } });
            const QDBusMessage reply = call.createReply({ QVariant::fromValue(objects) });
            if (holdReads)
                held.append(reply);
            else
                bus.send(reply);
            return true;
        }
        if (call.member() == "Set" || call.member() == "Connect" || call.member() == "Disconnect")
        {
            ++changes;
            const bool reject = denied;
            QTimer::singleShot(80, this,
                [this, call, bus, reject]
                {
                    if (reject)
                        bus.send(call.createErrorReply("org.bluez.Error.NotAuthorized", "Denied by QA"));
                    else
                    {
                        if (call.member() == "Set")
                            powered = call.arguments().at(2).value<QDBusVariant>().variant().toBool();
                        else
                            connected = call.member() == "Connect";
                        bus.send(call.createReply());
                    }
                });
            return true;
        }
        return false;
    }
};
class DevicesTest : public QObject
{
    Q_OBJECT
    FakeBluez m_bluez;
    static bool shows(const QWidget *widget, const QString &text)
    {
        for (const auto *label : widget->findChildren<QLabel *>())
            if (label->text() == text)
                return true;
        return false;
    }
private Q_SLOTS:
    void initTestCase()
    {
        qDBusRegisterMetaType<Karyo::Bluetooth::InterfaceMap>();
        qDBusRegisterMetaType<Karyo::Bluetooth::ObjectMap>();
        auto bus = QDBusConnection::connectToBus(qEnvironmentVariable("DBUS_SYSTEM_BUS_ADDRESS"), "qa-bluez");
        QVERIFY(bus.registerService("org.bluez"));
        QVERIFY(bus.registerVirtualObject("/", &m_bluez, QDBusConnection::SubPath));
    }
    void init()
    {
        m_bluez.adapter = true;
        m_bluez.powered = true;
        m_bluez.connected = false;
        m_bluez.denied = false;
        m_bluez.changes = 0;
        m_bluez.device = true;
        m_bluez.failReads = false;
        m_bluez.holdReads = false;
        m_bluez.reads = 0;
        m_bluez.held.clear();
    }
    void poweredStateDenialAndReadback()
    {
        std::unique_ptr<SettingsPage> page(createDevicesPage(nullptr));
        auto *power = page->findChild<ToggleSwitch *>("bluetoothPower");
        auto *status = page->findChild<QLabel *>("bluetoothStatus");
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(power->isChecked());
        QCOMPARE(m_bluez.changes, 0);
        m_bluez.denied = true;
        power->click();
        QVERIFY(!power->isEnabled());
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(power->isChecked());
        QVERIFY(m_bluez.powered);
        QVERIFY(status->text().contains("Denied by QA"));
        m_bluez.denied = false;
        power->click();
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(!power->isChecked());
        QVERIFY(!m_bluez.powered);
        QVERIFY(status->text().isEmpty());
    }
    void pairedDeviceConnectAndAdapterRemoval()
    {
        std::unique_ptr<SettingsPage> page(createDevicesPage(nullptr));
        auto *power = page->findChild<ToggleSwitch *>("bluetoothPower");
        QTRY_VERIFY(power->isEnabled());
        auto *button = page->findChild<QPushButton *>();
        QVERIFY(button);
        QCOMPARE(button->text(), QString("Connect"));
        m_bluez.denied = true;
        button->click();
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(!m_bluez.connected);
        QCOMPARE(page->findChild<QPushButton *>()->text(), QString("Connect"));
        m_bluez.denied = false;
        page->findChild<QPushButton *>()->click();
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(m_bluez.connected);
        QCOMPARE(page->findChild<QPushButton *>()->text(), QString("Disconnect"));
        m_bluez.adapter = false;
        page->refresh();
        QTRY_VERIFY(!page->findChild<QLabel *>("bluetoothStatus")->text().contains("Denied"));
        QTest::qWait(50);
        QVERIFY(!power->isEnabled());
        bool noAdapter = false;
        for (auto *label : page->findChildren<QLabel *>())
            noAdapter |= label->text().contains("No Bluetooth adapter");
        QVERIFY(noAdapter);
    }
    void adapterDisappearanceAndArrival()
    {
        std::unique_ptr<SettingsPage> page(createDevicesPage(nullptr));
        page->refresh(); // The window does this when it opens the page.
        auto *power = page->findChild<ToggleSwitch *>("bluetoothPower");
        QTRY_VERIFY(power->isEnabled());
        QCOMPARE(m_bluez.reads, 1);
        QVERIFY(power->isChecked());
        QVERIFY(shows(power->parentWidget(), "On"));
        QVERIFY(shows(page.get(), "QA Headset"));
        m_bluez.adapter = false;
        m_bluez.device = false;
        page->refresh();
        QTRY_VERIFY(shows(page.get(), "No Bluetooth adapter found"));
        QVERIFY(!power->isEnabled());
        QVERIFY(!power->isChecked());
        QVERIFY(shows(power->parentWidget(), "Off"));
        QVERIFY(!shows(page.get(), "QA Headset"));
        m_bluez.adapter = true;
        m_bluez.device = true;
        page->refresh();
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(power->isChecked());
        QVERIFY(shows(power->parentWidget(), "On"));
        QVERIFY(shows(page.get(), "QA Headset"));
        QCOMPARE(m_bluez.changes, 0);
    }
    void failedConnectReadbackClearsState()
    {
        std::unique_ptr<SettingsPage> page(createDevicesPage(nullptr));
        auto *power = page->findChild<ToggleSwitch *>("bluetoothPower");
        auto *status = page->findChild<QLabel *>("bluetoothStatus");
        QTRY_VERIFY(power->isEnabled());
        m_bluez.failReads = true;
        page->findChild<QPushButton *>()->click();
        QTRY_VERIFY(status->text().contains("Readback failed by QA"));
        QVERIFY(m_bluez.connected);
        QVERIFY(!power->isEnabled());
        QVERIFY(!power->isChecked());
        QVERIFY(shows(power->parentWidget(), "Off"));
        QVERIFY(!shows(page.get(), "QA Headset"));
        m_bluez.failReads = false;
        page->refresh();
        QTRY_VERIFY(power->isEnabled());
        QVERIFY(power->isChecked());
        QVERIFY(status->text().isEmpty());
        QCOMPARE(page->findChild<QPushButton *>()->text(), QString("Disconnect"));
        QCOMPARE(m_bluez.changes, 1);
    }
    void refreshDuringDelayedReadIsNotLost()
    {
        m_bluez.holdReads = true;
        std::unique_ptr<SettingsPage> page(createDevicesPage(nullptr));
        auto *power = page->findChild<ToggleSwitch *>("bluetoothPower");
        QTRY_COMPARE(m_bluez.held.size(), qsizetype(1));
        m_bluez.connected = true; // The held reply still says otherwise.
        page->refresh();
        page->refresh();
        m_bluez.holdReads = false;
        QVERIFY(QDBusConnection("qa-bluez").send(m_bluez.held.takeFirst()));
        QTRY_VERIFY(power->isEnabled());
        QCOMPARE(page->findChild<QPushButton *>()->text(), QString("Disconnect"));
        QCOMPARE(m_bluez.reads, 2);
    }
    void missingServiceRemainsReadable()
    {
        auto bus = QDBusConnection::connectToBus(qEnvironmentVariable("DBUS_SYSTEM_BUS_ADDRESS"), "qa-bluez");
        QVERIFY(bus.unregisterService("org.bluez"));
        std::unique_ptr<SettingsPage> page(createDevicesPage(nullptr));
        QTRY_VERIFY(!page->findChild<QLabel *>("bluetoothStatus")->text().isEmpty());
        QVERIFY(!page->findChild<ToggleSwitch *>("bluetoothPower")->isEnabled());
        QVERIFY(bus.registerService("org.bluez"));
        page->refresh();
        QTRY_VERIFY(page->findChild<ToggleSwitch *>("bluetoothPower")->isEnabled());
    }
};
QTEST_MAIN(DevicesTest)
#include "devicestest.moc"
