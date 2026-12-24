// SPDX-License-Identifier: GPL-3.0-or-later
#include "workspacemenu.h"
#include "workspaceopening.h"

#include <QApplication>
#include <QContextMenuEvent>
#include <QScreen>
#include <QStyle>
#include <QtTest>

class WorkspaceMenuTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void coverOnlyForColdStart()
    {
        QVERIFY(WorkspaceOpening::needed({{"running", false}, {"current", false}}));
        QVERIFY(!WorkspaceOpening::needed({{"running", true}, {"current", false}}));
        QVERIFY(!WorkspaceOpening::needed({{"running", false}, {"current", true}}));
        QVERIFY(!WorkspaceOpening::needed({}));
    }

    void openingProgressChangesButKeepsItsCaption()
    {
        WorkspaceOpening::Cover cover("Sample");
        cover.resize(800, 480);
        cover.show();
        const auto first = cover.grab().toImage();
        QTest::qWait(150);
        const auto second = cover.grab().toImage();
        const QRect caption(0, 262, 800, 60);
        QVERIFY(first != second);
        QCOMPARE(first.copy(caption), second.copy(caption));
        cover.setLabel("Another workspace");
        QVERIFY(cover.grab().toImage().copy(caption) != second.copy(caption));
    }

    void secondaryClickSkipsNonWorkspaceRows()
    {
        WorkspaceMenu menu;
        auto *action = menu.addAction("Unavailable");
        action->setData(QJsonObject{{"user", "sample"}});
        action->setEnabled(false);
        auto *add = menu.addAction("Add");
        menu.popup(QPoint(10, 10));
        for (auto *row : {action, add}) {
            QTest::mouseClick(&menu, Qt::RightButton, Qt::NoModifier, menu.actionGeometry(row).center());
            QCOMPARE(QApplication::activePopupWidget(), &menu);
        }
    }

    void keyboardRename()
    {
        WorkspaceMenu menu;
        auto *action = menu.addAction("Sample");
        action->setData(QJsonObject{{"user", "sample"}});
        auto *add = menu.addAction("Add");
        QSignalSpy switches(action, &QAction::triggered);
        QSignalSpy edits(&menu, &WorkspaceMenu::renameRequested);
        menu.popup(QPoint(10, 10));
        QContextMenuEvent keyboard(QContextMenuEvent::Keyboard, QPoint(), QPoint());
        menu.setActiveAction(add);
        QApplication::sendEvent(&menu, &keyboard);
        QCOMPARE(QApplication::activePopupWidget(), &menu);
        menu.setActiveAction(action);
        QApplication::sendEvent(&menu, &keyboard);
        auto *popup = qobject_cast<QMenu *>(QApplication::activePopupWidget());
        QVERIFY(popup && popup != &menu);
        QTest::keyClick(popup, Qt::Key_Return);
        QCOMPARE(edits.size(), 1);
        QCOMPARE(edits.first().first().toJsonObject(), action->data().toJsonObject());
        QVERIFY(switches.isEmpty());
    }

    void cancellationRestoresKeyboardTarget()
    {
        // A popup without an active owner can close on application deactivation.
        QWidget panel;
        panel.show();
        QVERIFY(QTest::qWaitForWindowActive(&panel));
        WorkspaceMenu menu(&panel);
        auto *action = addWorkspace(menu);
        menu.addAction("Add");
        QSignalSpy switches(action, &QAction::triggered);
        QSignalSpy edits(&menu, &WorkspaceMenu::renameRequested);
        menu.popup(QPoint(10, 10));
        QVERIFY(QTest::qWaitForWindowExposed(&menu));
        auto *popup = openRename(menu, action);
        QVERIFY(popup);
        QVERIFY(QTest::qWaitForWindowExposed(popup));
        QCOMPARE(QApplication::activePopupWidget(), popup);
        QEvent leave(QEvent::Leave);
        QApplication::sendEvent(&menu, &leave);
        menu.setActiveAction(nullptr);
        QTest::keyClick(popup, Qt::Key_Escape);
        QCOMPARE(QApplication::activePopupWidget(), &menu);
        QCOMPARE(menu.activeAction(), action);

        // Outlast the delayed reset that QMenu schedules on Leave.
        QTest::qWait(menu.style()->styleHint(QStyle::SH_Menu_SubMenuSloppyCloseTimeout, nullptr, &menu) + 100);
        QVERIFY(menu.isVisible());
        QCOMPARE(menu.activeAction(), action);
        QContextMenuEvent keyboard(QContextMenuEvent::Keyboard, QPoint(), QPoint());
        QApplication::sendEvent(&menu, &keyboard);
        QVERIFY(renamePopup(menu));
        QVERIFY(edits.isEmpty());
        QVERIFY(switches.isEmpty());
    }

    void cancellationSkipsUnavailableTarget_data()
    {
        QTest::addColumn<QString>("change");
        QTest::newRow("disabled") << "disabled";
        QTest::newRow("hidden") << "hidden";
        QTest::newRow("removed") << "removed";
        QTest::newRow("deleted") << "deleted";
    }

    void cancellationSkipsUnavailableTarget()
    {
        QFETCH(QString, change);
        WorkspaceMenu menu;
        auto *action = addWorkspace(menu);
        menu.addAction("Add");
        menu.popup(QPoint(10, 10));
        auto *popup = openRename(menu, action);
        QVERIFY(popup);
        menu.setActiveAction(nullptr);
        if (change == "disabled")
            action->setEnabled(false);
        else if (change == "hidden")
            action->setVisible(false);
        else if (change == "removed")
            menu.removeAction(action);
        else
            delete action;
        QTest::keyClick(popup, Qt::Key_Escape);
        QCOMPARE(QApplication::activePopupWidget(), &menu);
        QVERIFY(!menu.activeAction());
    }

    void outsideRightPressDismisses()
    {
        WorkspaceMenu menu;
        auto *action = addWorkspace(menu);
        QSignalSpy switches(action, &QAction::triggered);
        QSignalSpy edits(&menu, &WorkspaceMenu::renameRequested);
        menu.popup(QPoint(10, 10));
        rightPress(&menu, menu.geometry().bottomRight() + QPoint(20, 20));
        QVERIFY(!menu.isVisible());
        QVERIFY(!QApplication::activePopupWidget());
        QVERIFY(edits.isEmpty());
        QVERIFY(switches.isEmpty());
    }

    void outsideRightPressDismissesNestedMenus()
    {
        WorkspaceMenu menu;
        auto *action = addWorkspace(menu);
        menu.popup(QPoint(10, 10));
        auto *popup = openRename(menu, action);
        QVERIFY(popup);
        // A press on the parent only cancels the rename menu.
        rightPress(popup, menu.mapToGlobal(menu.actionGeometry(action).center()));
        QCOMPARE(QApplication::activePopupWidget(), &menu);

        popup = openRename(menu, action);
        QVERIFY(popup);
        rightPress(popup, menu.geometry().united(popup->geometry()).bottomRight() + QPoint(20, 20));
        QVERIFY(!menu.isVisible());
        QVERIFY(!QApplication::activePopupWidget());
    }

    void boundedPosition()
    {
        const QSize size(100, 50);
        const QRect left(-1920, -200, 1920, 1080);
        // Past the right edge is the neighbouring screen at x >= 0.
        QCOMPARE(WorkspaceMenu::boundedPosition({2, 100}, size, left), QPoint(-100, 100));
        QCOMPARE(WorkspaceMenu::boundedPosition({-2000, -300}, size, left), QPoint(-1920, -200));
        QCOMPARE(WorkspaceMenu::boundedPosition({-500, 2000}, size, left), QPoint(-500, 830));
        QCOMPARE(WorkspaceMenu::boundedPosition({-500, -100}, size, left), QPoint(-500, -100));
        QCOMPARE(WorkspaceMenu::boundedPosition({5, 5}, {3000, 2000}, left), left.topLeft());
    }

    void renameStaysOnParentScreen()
    {
        for (const auto *screen : QGuiApplication::screens()) {
            const QRect area = screen->availableGeometry();
            for (const QPoint &corner : {area.topLeft(), area.topRight(), area.bottomLeft(), area.bottomRight()}) {
                WorkspaceMenu menu;
                auto *action = addWorkspace(menu);
                menu.popup(corner);
                auto *popup = openRename(menu, action);
                QVERIFY(popup);
                QVERIFY(screen->geometry().contains(popup->geometry()));
                popup->close();
                menu.close();
            }
        }
    }

private:
    static QAction *addWorkspace(QMenu &menu)
    {
        auto *action = menu.addAction("Sample");
        action->setData(QJsonObject{{"user", "sample"}});
        return action;
    }

    static QMenu *renamePopup(const WorkspaceMenu &menu)
    {
        auto *popup = qobject_cast<QMenu *>(QApplication::activePopupWidget());
        return popup == &menu ? nullptr : popup;
    }

    static QMenu *openRename(WorkspaceMenu &menu, QAction *action)
    {
        QTest::mouseClick(&menu, Qt::RightButton, Qt::NoModifier, menu.actionGeometry(action).center());
        return renamePopup(menu);
    }

    // Popups receive presses outside their own rectangle while they grab input.
    static void rightPress(QWidget *target, const QPoint &global)
    {
        QMouseEvent press(QEvent::MouseButtonPress, target->mapFromGlobal(global), global,
                          Qt::RightButton, Qt::RightButton, Qt::NoModifier);
        QApplication::sendEvent(target, &press);
    }
};

QTEST_MAIN(WorkspaceMenuTest)
#include "workspacemenutest.moc"
