// SPDX-License-Identifier: GPL-3.0-or-later
#include "buttons.h"
#include <QDragEnterEvent>
#include <QDragMoveEvent>
#include <QDragLeaveEvent>
#include <QDropEvent>
#include <QMimeData>
#include <QSignalSpy>
#include <QWindow>
#include <QtTest>

class DockFileDragTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void dwellSurvivesMotionAndFiresOnce_data()
    {
        QTest::addColumn<int>("action");
        QTest::newRow("copy") << int(Qt::CopyAction);
        QTest::newRow("move") << int(Qt::MoveAction);
        QTest::newRow("link") << int(Qt::LinkAction);
    }
    void dwellSurvivesMotionAndFiresOnce()
    {
        QFETCH(int, action);
        DockButton button(AppStyle{});
        button.setState(DockButton::State::Running);
        button.setAcceptDrops(true);
        button.show();
        QSignalSpy hover(&button, &DockButton::fileDragHovered);
        QMimeData file;
        file.setUrls({QUrl::fromLocalFile(QStringLiteral("/tmp/drag-fixture.txt"))});
        QDragEnterEvent enter({10, 10}, Qt::DropAction(action), &file, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(button.windowHandle(), &enter);
        QVERIFY(!enter.isAccepted());
        QTest::qWait(250);
        QCOMPARE(hover.count(), 0);
        QDragMoveEvent move({12, 12}, Qt::DropAction(action), &file, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(button.windowHandle(), &move);
        QVERIFY(!move.isAccepted());
        QTRY_COMPARE_WITH_TIMEOUT(hover.count(), 1, 650);
        QApplication::sendEvent(button.windowHandle(), &move);
        QTest::qWait(700);
        QCOMPARE(hover.count(), 1);
        QDropEvent drop({12, 12}, Qt::DropAction(action), &file, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(button.windowHandle(), &drop);
        QVERIFY(!drop.isAccepted());
        QCOMPARE(file.urls().size(), 1);
    }

    void cancelledDwell_data()
    {
        QTest::addColumn<int>("reason");
        QTest::newRow("leave") << 0;
        QTest::newRow("hide") << 1;
        QTest::newRow("close-last-window") << 2;
        QTest::newRow("disable") << 3;
    }
    void cancelledDwell()
    {
        QFETCH(int, reason);
        DockButton button(AppStyle{});
        button.setState(DockButton::State::Running);
        button.setAcceptDrops(true);
        button.show();
        QSignalSpy hover(&button, &DockButton::fileDragHovered);
        QMimeData file;
        file.setUrls({QUrl::fromLocalFile(QStringLiteral("/tmp/drag-fixture.txt"))});
        QDragEnterEvent enter({10, 10}, Qt::CopyAction, &file, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(button.windowHandle(), &enter);
        QTest::qWait(100);
        if (reason == 0) {
            QDragLeaveEvent leave;
            QApplication::sendEvent(button.windowHandle(), &leave);
        } else if (reason == 1) button.hide();
        else if (reason == 2) button.setState(DockButton::State::Idle);
        else button.setEnabled(false);
        QTest::qWait(700);
        QCOMPARE(hover.count(), 0);
    }

    void ignoresTextAndClosedApplications()
    {
        DockButton button(AppStyle{});
        button.setAcceptDrops(true);
        button.show();
        QMimeData file;
        file.setUrls({QUrl::fromLocalFile(QStringLiteral("/tmp/drag-fixture.txt"))});
        QDragEnterEvent idle({10, 10}, Qt::CopyAction, &file, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(button.windowHandle(), &idle);
        QVERIFY(!idle.isAccepted());
        button.setState(DockButton::State::Running);
        QMimeData text;
        text.setText(QStringLiteral("ordinary text"));
        QDragEnterEvent plain({10, 10}, Qt::CopyAction, &text, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(button.windowHandle(), &plain);
        QVERIFY(!plain.isAccepted());
    }
};
QTEST_MAIN(DockFileDragTest)
#include "dockfiledragtest.moc"
