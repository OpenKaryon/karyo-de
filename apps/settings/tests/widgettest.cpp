// SPDX-License-Identifier: GPL-3.0-or-later
#include "widgets.h"
#include <QDir>
#include <QFileInfo>
#include <QFile>
#include <QTemporaryDir>
#include <QProcess>
#include <QSignalBlocker>
#include <QSignalSpy>
#include <QTimer>
#include <QVBoxLayout>
#include <QtTest>

class SettingsWidgetsTest : public QObject {
    Q_OBJECT
private Q_SLOTS:
    void controlsAndKeywords() {
        SettingsPage page("Display");
        auto *row = new SettingRow("monitor", "Resolution", "Choose an output", &page);
        auto *toggle = row->addToggle(false); page.column()->addWidget(row);
        row->setLink("1920 × 1080"); page.addKeywords({"screen"}); page.resize(700, 320); page.show();
        QSignalSpy changed(toggle, &QAbstractButton::toggled);
        QTest::mouseClick(toggle, Qt::LeftButton);
        QVERIFY(toggle->isChecked()); QCOMPARE(changed.size(), 1);
        QVERIFY(page.keywords().contains("Resolution")); QVERIFY(page.keywords().contains("screen"));
        auto *segments = new Segmented({"First", "Second"}); page.column()->addWidget(segments);
        segments->setCurrentIndex(1); QCOMPARE(segments->currentIndex(), 1);
        QSignalSpy clicked(row, &SettingRow::clicked);
        QTest::mouseClick(row, Qt::LeftButton, Qt::NoModifier, QPoint(25, 25));
        QCOMPARE(clicked.size(), 1);
    }

    void toggleLabelFollowsBlockedRefreshAndActivation() {
        SettingRow row("bell-off", "Do not disturb", "Synthetic state");
        auto *toggle = row.addToggle(false);
        row.resize(700, 80); row.show();
        const auto state = [&row] {
            QStringList found;
            for (const auto *label : row.findChildren<QLabel *>())
                if (label->text() == "On" || label->text() == "Off") found.append(label->text());
            return found.join(',');
        };
        QCOMPARE(state(), QString("Off"));
        QSignalSpy changed(toggle, &QAbstractButton::toggled);

        // Pages load the system's state this way: disabled, signals blocked.
        for (const bool on : {true, true, false, true}) {
            toggle->setEnabled(false);
            {
                const QSignalBlocker blocker(toggle);
                toggle->setChecked(on);
            }
            toggle->setEnabled(true);
            QCOMPARE(state(), QString(on ? "On" : "Off"));
        }
        QCOMPARE(changed.size(), 0);

        QTest::keyClick(toggle, Qt::Key_Space);
        QCOMPARE(state(), QString("Off")); QCOMPARE(changed.size(), 1);
        QTest::mouseClick(toggle, Qt::LeftButton);
        QCOMPARE(state(), QString("On")); QCOMPARE(changed.size(), 2);
        toggle->setChecked(false);
        QCOMPARE(state(), QString("Off")); QCOMPARE(changed.size(), 3);

        toggle->setEnabled(false);
        QTest::keyClick(toggle, Qt::Key_Space);
        QVERIFY(!toggle->isChecked());
        QCOMPARE(state(), QString("Off")); QCOMPARE(changed.size(), 3);
    }

};
QTEST_MAIN(SettingsWidgetsTest)
#include "widgettest.moc"
