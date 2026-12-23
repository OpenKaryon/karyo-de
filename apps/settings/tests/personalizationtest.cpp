// SPDX-License-Identifier: GPL-3.0-or-later
#include "config.h"
#include "pages.h"
#include "widgets.h"
#include <karyo/ui/theme.h>
#include <QAbstractButton>
#include <QApplication>
#include <QColorDialog>
#include <QLabel>
#include <QTemporaryDir>
#include <QTimer>
#include <QtTest>
#include <memory>

class PersonalizationTest : public QObject {
    Q_OBJECT
    static SettingRow *row(SettingsPage *page, const QString &title) {
        for (auto *candidate : page->findChildren<SettingRow *>())
            if (candidate->property("settingTitle").toString() == title) return candidate;
        return nullptr;
    }
    static QAbstractButton *button(SettingsPage *page, const QString &text) {
        for (auto *candidate : page->findChildren<QAbstractButton *>())
            if (candidate->text() == text) return candidate;
        return nullptr;
    }
    static std::unique_ptr<SettingsPage> openSubPage(SettingsPage *page, const QString &title) {
        SettingsPage *opened = nullptr;
        const auto connection = connect(page, &SettingsPage::subPageRequested, page,
                                        [&opened](SettingsPage *child) { opened = child; });
        if (auto *link = row(page, title)) Q_EMIT link->clicked();
        disconnect(connection);
        return std::unique_ptr<SettingsPage>(opened);
    }
    static bool shows(SettingRow *row, const QString &text) {
        for (auto *label : row->findChildren<QLabel *>())
            if (label->text() == text) return true;
        return false;
    }
    // One directory for all tests: QSettings keeps the first path it resolves.
    QTemporaryDir m_root;
private Q_SLOTS:
    void initTestCase() {
        QVERIFY(m_root.isValid());
        qputenv("XDG_CONFIG_HOME", m_root.path().toUtf8());
        QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
        QVERIFY(Config::desktop().fileName().startsWith(m_root.path()));
        QVERIFY(Config::shell().fileName().startsWith(m_root.path()));
    }
    void init() {
        Config::desktop().clear();
        Config::shell().clear();
    }
    void constructionAndRefreshDoNotWrite() {
        std::unique_ptr<SettingsPage> page(createPersonalizationPage(nullptr));
        page->refresh();
        QVERIFY(openSubPage(page.get(), "Background"));
        QVERIFY(openSubPage(page.get(), "Taskbar"));
        QCOMPARE(Config::desktop().allKeys(), QStringList());
        QCOMPARE(Config::shell().allKeys(), QStringList());
    }
    void refreshShowsSubpageChanges() {
        Config::desktop().setValue("Background/color", "#123456");
        std::unique_ptr<SettingsPage> page(createPersonalizationPage(nullptr));
        auto *background = row(page.get(), "Background"); QVERIFY(background);
        auto *taskbar = row(page.get(), "Taskbar"); QVERIFY(taskbar);
        auto *language = row(page.get(), "Show input language in tray"); QVERIFY(language);
        auto *toggle = language->findChild<ToggleSwitch *>(); QVERIFY(toggle);
        QVERIFY(shows(background, "Organic shapes"));
        QVERIFY(shows(taskbar, "Centered"));
        QVERIFY(toggle->isChecked());

        auto backgroundPage = openSubPage(page.get(), "Background"); QVERIFY(backgroundPage);
        row(backgroundPage.get(), "Personalize your background")->findChild<Segmented *>()->setCurrentIndex(1);
        auto taskbarPage = openSubPage(page.get(), "Taskbar"); QVERIFY(taskbarPage);
        row(taskbarPage.get(), "Taskbar alignment")->findChild<Segmented *>()->setCurrentIndex(1);
        row(taskbarPage.get(), "Show input language in tray")->findChild<ToggleSwitch *>()->click();

        // SettingsWindow calls this when it shows the kept page again.
        page->refresh();
        QVERIFY(shows(background, "Solid color"));
        QVERIFY(shows(taskbar, "Left"));
        QVERIFY(!toggle->isChecked());
        QVERIFY(shows(language, "Off"));
        QWidget *preview = nullptr;
        for (auto *candidate : page->findChildren<QWidget *>())
            if (candidate->minimumSize() == QSize(300, 186)) preview = candidate;
        QVERIFY(preview);
        QCOMPARE(preview->grab().toImage().pixelColor(10, 90), QColor("#123456"));

        QCOMPARE(Config::desktop().value("Background/mode").toString(), QString("solid"));
        QCOMPARE(Config::desktop().value("Background/color").toString(), QString("#123456"));
        QCOMPARE(Config::shell().value("Taskbar/alignment").toString(), QString("left"));
        QCOMPARE(Config::shell().value("Taskbar/showLanguage").toBool(), false);
        toggle->click();
        QCOMPARE(Config::shell().value("Taskbar/showLanguage").toBool(), true);
    }
    void customColorStartsFromStoredColor() {
        Config::desktop().setValue("Background/mode", "solid");
        Config::desktop().setValue("Background/color", "#123456");
        std::unique_ptr<SettingsPage> page(createPersonalizationPage(nullptr));
        auto background = openSubPage(page.get(), "Background"); QVERIFY(background);
        background->show();
        auto *color = row(background.get(), "Color"); QVERIFY(color);
        auto *swatch = color->findChild<QAbstractButton *>(); QVERIFY(swatch);
        swatch->click();
        const QString chosen = Config::desktop().value("Background/color").toString();
        QCOMPARE(chosen, QString("#f5ead8"));
        // Accepting the dialog as it opened keeps the color just chosen.
        QColor initial;
        QTimer::singleShot(0, this, [&initial] {
            auto *dialog = qobject_cast<QColorDialog *>(QApplication::activeModalWidget());
            QVERIFY(dialog);
            initial = dialog->currentColor();
            dialog->accept();
        });
        auto *custom = button(background.get(), QString::fromUtf8("Custom…")); QVERIFY(custom);
        custom->click();
        QCOMPARE(initial.name(), chosen);
        QCOMPARE(Config::desktop().value("Background/color").toString(), chosen);
    }
    void changesPersistAndSubpagesRemainAvailable() {
        std::unique_ptr<SettingsPage> page(createPersonalizationPage(nullptr));
        page->resize(1250, 1000); page->show();
        QVERIFY(button(page.get(), "Dark")); button(page.get(), "Dark")->click();
        QCOMPARE(Config::desktop().value("Appearance/theme").toString(), QString("dark"));
        button(page.get(), "Light")->click();
        QCOMPARE(Config::desktop().value("Appearance/theme").toString(), QString("light"));
        auto *language = row(page.get(), "Show input language in tray"); QVERIFY(language);
        auto *toggle = language->findChild<ToggleSwitch *>(); QVERIFY(toggle); toggle->click();
        QCOMPARE(Config::shell().value("Taskbar/showLanguage").toBool(), false);
        auto *layout = row(page.get(), "Start layout"); QVERIFY(layout);
        auto *segments = layout->findChild<Segmented *>(); QVERIFY(segments);
        segments->setCurrentIndex(2);
        QCOMPARE(Config::shell().value("Start/layout").toString(), QString("search"));
        SettingsPage *opened = nullptr;
        connect(page.get(), &SettingsPage::subPageRequested, this, [&](SettingsPage *child) { opened = child; });
        row(page.get(), "Taskbar")->clicked(); QVERIFY(opened);
        std::unique_ptr<SettingsPage> taskbar(opened); opened = nullptr;
        QVERIFY(taskbar->keywords().contains("Taskbar"));
        row(page.get(), "Background")->clicked(); QVERIFY(opened);
        std::unique_ptr<SettingsPage> background(opened); opened = nullptr;
        auto *backgroundMode = row(background.get(), "Personalize your background"); QVERIFY(backgroundMode);
        auto *mode = backgroundMode->findChild<Segmented *>(); QVERIFY(mode);
        mode->setCurrentIndex(1);
        QCOMPARE(Config::desktop().value("Background/mode").toString(), QString("solid"));
        row(page.get(), "Fonts")->clicked(); QVERIFY(opened);
        std::unique_ptr<SettingsPage> fonts(opened);
        QVERIFY(!fonts->findChildren<QLabel *>().isEmpty());
        QVERIFY(Config::desktop().fileName().startsWith(m_root.path()));
    }
};
QTEST_MAIN(PersonalizationTest)
#include "personalizationtest.moc"
