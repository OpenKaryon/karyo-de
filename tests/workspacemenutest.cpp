// SPDX-License-Identifier: GPL-3.0-or-later
#include "workspacemenu.h"

#include <QApplication>
#include <QContextMenuEvent>
#include <QtTest>

class WorkspaceMenuTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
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
};

QTEST_MAIN(WorkspaceMenuTest)
#include "workspacemenutest.moc"
