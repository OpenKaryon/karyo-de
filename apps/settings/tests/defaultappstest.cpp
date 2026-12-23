// SPDX-License-Identifier: GPL-3.0-or-later
#include "defaultapps.h"
#include "vpnloss.h"
#include "profilecontrol.h"
#include <QMessageBox>
#include <QTimer>
#include "pages.h"
#include "widgets.h"
#include <QComboBox>
#include <QAbstractButton>
#include <QDir>
#include <QFile>
#include <QSettings>
#include <QTemporaryDir>
#include <QtTest>
#include <memory>

class DefaultAppsTest : public QObject {
    Q_OBJECT
    static void put(const QString &path, const QByteArray &data) {
        QVERIFY(QDir().mkpath(QFileInfo(path).absolutePath()));
        QFile file(path); QVERIFY(file.open(QIODevice::WriteOnly)); QCOMPARE(file.write(data), data.size());
    }
    static QByteArray read(const QString &path) {
        QFile file(path); if (!file.open(QIODevice::ReadOnly)) return {}; return file.readAll();
    }
private Q_SLOTS:
    void atomicEntriesPreserveOtherSections() {
        QTemporaryDir root; qputenv("XDG_CONFIG_HOME", root.path().toUtf8());
        const QString path = root.filePath("mimeapps.list");
        put(path, "# comment\n[Default Applications]\ntext/plain=old.desktop;\nimage/png=viewer.desktop;\n[Added Associations]\ntext/plain=other.desktop;\n[Default Applications]\ntext/plain=duplicate.desktop;\n");
        QString error;
        QVERIFY2(DefaultApps::set({"text/plain", "x-scheme-handler/https"}, "new.desktop", &error), qPrintable(error));
        const auto data = read(path); QVERIFY(data.contains("# comment"));
        QVERIFY(data.contains("image/png=viewer.desktop;")); QVERIFY(data.contains("text/plain=other.desktop;"));
        QCOMPARE(data.count("text/plain=new.desktop;"), 1); QVERIFY(!data.contains("old.desktop")); QVERIFY(!data.contains("duplicate.desktop"));
        QVERIFY(data.contains("x-scheme-handler/https=new.desktop;"));
        const auto original = data;
        QVERIFY(!DefaultApps::set({"text/plain\ninjected"}, "new.desktop", &error));
        QVERIFY(!DefaultApps::set({"text/plain\n"}, "new.desktop", &error));
        QVERIFY(!DefaultApps::set({"text/plain"}, "../bad.desktop", &error)); QCOMPARE(read(path), original);
        QVERIFY(QFile::remove(path)); QVERIFY(QDir().mkdir(path));
        QVERIFY(!DefaultApps::set({"text/plain"}, "new.desktop", &error)); QVERIFY(!error.isEmpty());
    }
    void unrelatedBytesSurvive() {
        QTemporaryDir root; qputenv("XDG_CONFIG_HOME", root.path().toUtf8());
        const QString path = root.filePath("mimeapps.list");
        put(path, "# caf\xe9\n[Default Applications]\ntext/plain=old.desktop;\n\n[Added Associations]\ntext/plain=\xff.desktop;\n");
        QString error;
        QVERIFY2(DefaultApps::set({"text/plain"}, "new.desktop", &error), qPrintable(error));
        QCOMPARE(read(path), QByteArray("# caf\xe9\n[Default Applications]\ntext/plain=new.desktop;\n\n[Added Associations]\ntext/plain=\xff.desktop;\n"));
    }
    void accountProtectionIgnoresUserEnvironment() {
        const bool wasSet = qEnvironmentVariableIsSet("OPENKARYON_DESKTOP_PASSWORD");
        const QByteArray previous = qgetenv("OPENKARYON_DESKTOP_PASSWORD");
        const auto snapshot = [] {
            std::unique_ptr<SettingsPage> page(createAccountsPage(nullptr));
            for (auto *row : page->findChildren<SettingRow *>()) {
                if (row->property("settingTitle").toString() != "Ask for the password when switching here") continue;
                if (auto *toggle = row->findChild<QAbstractButton *>())
                    return QPair<int, int>(toggle->isChecked(), toggle->isEnabled());
            }
            return QPair<int, int>(-1, -1);
        };
        qunsetenv("OPENKARYON_DESKTOP_PASSWORD");
        const auto baseline = snapshot();
        QList<QPair<int, int>> values;
        for (const QByteArray &spoof : {QByteArray("home"), QByteArray("separate"), QByteArray("none")}) {
            qputenv("OPENKARYON_DESKTOP_PASSWORD", spoof); values.append(snapshot());
        }
        if (wasSet) qputenv("OPENKARYON_DESKTOP_PASSWORD", previous); else qunsetenv("OPENKARYON_DESKTOP_PASSWORD");
        QVERIFY(baseline.first >= 0);
        for (const auto &value : values) QCOMPARE(value, baseline);
    }
    void pendingLossChoiceAndCancellation() {
        QTemporaryDir root;
        const QString command = root.filePath("karyo-desktops");
        const QString config = root.filePath("desktops.d/work.conf");
        put(command, R"PY(#!/usr/bin/python3
import pathlib, sys, json
root = pathlib.Path(__file__).parent
if sys.argv[1:] != ['chain-loss', 'direct-inner-only']:
    sys.exit(126)
path = root/'desktops.d/work.conf'
path.write_text(path.read_text().replace('NEXT_OUTER_LOSS=block', 'NEXT_OUTER_LOSS=direct-inner-only'))
print(json.dumps({'user':'work','current':'block','next':'direct-inner-only'}))
)PY");
        QVERIFY(QFile::setPermissions(command, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        ProfileControl control(nullptr, command, 4000);
        const QByteArray policy =
            "VPN=chain\nVPN_OUTER=org.example.Outer\nVPN_INNER=org.example.Inner\nVPN_EXIT_GROUP=qa\n";
        auto settings = [&] { return Karyo::Accounts::DesktopSettings::parse(QString::fromUtf8(read(config))); };
        put(config, policy);
        QVERIFY(!createVpnLossRow(nullptr, &control, "work", settings));
        put(config, policy + "VPN_NEXT_OUTER_LOSS=block\n");
        std::unique_ptr<QWidget> row(createVpnLossRow(nullptr, &control, "work", settings));
        QVERIFY(row);
        auto *choice = row->findChild<QComboBox *>();
        QVERIFY(choice && choice->isEnabled());
        QCOMPARE(choice->count(), 2);
        QCOMPARE(choice->currentData().toString(), "block");
        choice->setCurrentIndex(1);
        choice->activated(1);
        QVERIFY(!choice->isEnabled());
        QTRY_VERIFY(choice->isEnabled());
        QCOMPARE(choice->currentData().toString(), "direct-inner-only");
        QCOMPARE(settings().vpnOuterLoss(), "block");

        // A cancelled password prompt leaves the earlier choice selected.
        QTimer dismiss;
        bool warned = false;
        connect(&dismiss, &QTimer::timeout, row.get(), [&] {
            if (auto *message = qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                warned = true;
                message->accept();
            }
        });
        dismiss.start(20);
        choice->setCurrentIndex(0);
        choice->activated(0);
        QTRY_VERIFY(warned);
        QCOMPARE(choice->currentData().toString(), "direct-inner-only");
        QVERIFY(choice->isEnabled());
    }
    void applicationPageWritesSelectedDefaults() {
        QTemporaryDir root; const QString config = root.filePath("config"), data = root.filePath("data");
        qputenv("XDG_CONFIG_HOME", config.toUtf8()); qputenv("XDG_DATA_HOME", data.toUtf8()); qputenv("XDG_DATA_DIRS", data.toUtf8());
        for (const QString &name : {QString("Alpha"), QString("Beta")})
            put(data + "/applications/" + name + ".desktop", QString("[Desktop Entry]\nType=Application\nName=%1\nExec=/bin/true %u\nMimeType=x-scheme-handler/http;x-scheme-handler/https;text/html;\n").arg(name).toUtf8());
        std::unique_ptr<SettingsPage> page(createAppsPage(nullptr));
        SettingRow *browser = nullptr;
        for (auto *row : page->findChildren<SettingRow *>())
            if (row->property("settingTitle").toString() == "Web browser") browser = row;
        QVERIFY(browser); auto *choices = browser->findChild<QComboBox *>(); QVERIFY(choices); QCOMPARE(choices->count(), 2);
        const int beta = choices->findData("Beta.desktop"); QVERIFY(beta >= 0);
        choices->setCurrentIndex(beta); choices->activated(beta);
        const auto profile = read(config + "/mimeapps.list");
        QVERIFY(profile.contains("x-scheme-handler/https=Beta.desktop;")); QVERIFY(profile.contains("text/html=Beta.desktop;"));
        std::unique_ptr<SettingsPage> accounts(createAccountsPage(nullptr)); QVERIFY(!accounts->findChildren<FactsCard *>().isEmpty());
    }
    void groupSwitchKeepsUnsupportedTypes() {
        QTemporaryDir root; const QString config = root.filePath("config"), data = root.filePath("data");
        qputenv("XDG_CONFIG_HOME", config.toUtf8()); qputenv("XDG_DATA_HOME", data.toUtf8()); qputenv("XDG_DATA_DIRS", data.toUtf8());
        put(data + "/applications/Vector.desktop", "[Desktop Entry]\nType=Application\nName=Vector\nExec=/bin/true %f\n"
            "MimeType=image/png;image/jpeg;image/gif;image/webp;image/svg+xml;\n");
        put(data + "/applications/Pixel.desktop", "[Desktop Entry]\nType=Application\nName=Pixel\nExec=/bin/true %f\n"
            "MimeType=image/png;image/jpeg;\n");
        const QString path = config + "/mimeapps.list";
        put(path, "# viewers\n[Default Applications]\nimage/png=Vector.desktop;\nimage/jpeg=Vector.desktop;\n"
            "image/svg+xml=Vector.desktop;\ntext/plain=editor.desktop;\n\n[Added Associations]\nimage/png=Vector.desktop;\n");
        const auto viewer = [](SettingsPage *page) -> QComboBox * {
            for (auto *row : page->findChildren<SettingRow *>())
                if (row->property("settingTitle").toString() == "Image viewer") return row->findChild<QComboBox *>();
            return nullptr;
        };
        std::unique_ptr<SettingsPage> page(createAppsPage(nullptr));
        auto *choices = viewer(page.get()); QVERIFY(choices);
        QCOMPARE(choices->currentData().toString(), "Vector.desktop");
        const int pixel = choices->findData("Pixel.desktop"); QVERIFY(pixel >= 0);
        choices->setCurrentIndex(pixel); choices->activated(pixel);
        QCOMPARE(read(path), QByteArray("# viewers\n[Default Applications]\nimage/png=Pixel.desktop;\nimage/jpeg=Pixel.desktop;\n"
            "image/svg+xml=Vector.desktop;\ntext/plain=editor.desktop;\n\n[Added Associations]\nimage/png=Vector.desktop;\n"));

        page.reset(createAppsPage(nullptr));
        choices = viewer(page.get()); QVERIFY(choices);
        QCOMPARE(choices->currentData().toString(), "Pixel.desktop");
        const int vector = choices->findData("Vector.desktop"); QVERIFY(vector >= 0);
        choices->setCurrentIndex(vector); choices->activated(vector);
        const auto restored = read(path);
        QVERIFY(!restored.contains("Pixel.desktop"));
        for (const char *type : {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"})
            QVERIFY(restored.contains('\n' + QByteArray(type) + "=Vector.desktop;\n"));
    }
};
QTEST_MAIN(DefaultAppsTest)
#include "defaultappstest.moc"
