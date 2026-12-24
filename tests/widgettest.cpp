// SPDX-License-Identifier: GPL-3.0-or-later
#include <karyo/ui/window.h>
#include <karyo/ui/navigation.h>
#include <karyo/ui/password.h>
#include <karyo/ui/menu.h>
#include <karyo/ui/theme.h>
#include <QContextMenuEvent>
#include <QKeyEvent>
#include <QLineEdit>
#include <QMenu>
#include <QScrollArea>
#include <QShortcut>
#include <QSignalBlocker>
#include <QSignalSpy>
#include <QVBoxLayout>
#include <QtTest>

using namespace Karyo::Ui;

class WidgetTest : public QObject
{
    Q_OBJECT
private slots:
    void passwordSubmissionAndBusyState()
    {
        PasswordField field;
        QSignalSpy submitted(&field, &PasswordField::submitted);
        QCOMPARE(field.lineEdit()->echoMode(), QLineEdit::Password);
        field.lineEdit()->setText(QStringLiteral("test password"));
        QTest::keyClick(field.lineEdit(), Qt::Key_Return);
        QCOMPARE(submitted.count(), 1);
        field.setBusy(true);
        QVERIFY(field.lineEdit()->isReadOnly());
        QTest::keyClick(field.lineEdit(), Qt::Key_Return);
        QCOMPARE(submitted.count(), 1);
        field.setBusy(false);
        QVERIFY(!field.lineEdit()->isReadOnly());
        field.showError();
        field.clear();
        QVERIFY(field.text().isEmpty());
    }

    void tabsKeepTheirSelection()
    {
        TitleTabs tabs;
        tabs.addTab(QStringLiteral("folder"), QStringLiteral("Home"));
        tabs.addTab(QStringLiteral("file"), QStringLiteral("Work"));
        tabs.setCurrentIndex(1);
        tabs.removeTab(0);
        QCOMPARE(tabs.count(), 1);
        QCOMPARE(tabs.currentIndex(), 0);
        tabs.removeTab(99);
        QCOMPARE(tabs.count(), 1);
        tabs.removeTab(0);
        QCOMPARE(tabs.currentIndex(), -1);
    }

    void navigationRespectsHiddenRows()
    {
        NavList list;
        const int home = list.addItem(QStringLiteral("home"), QStringLiteral("Home"));
        const int work = list.addItem(QStringLiteral("folder"), QStringLiteral("Work"));
        QSignalSpy activated(&list, &NavList::activated);
        list.setItemVisible(home, false);
        list.resize(list.sizeHint());
        QVERIFY(!list.isItemVisible(home));
        QTest::mouseClick(&list, Qt::LeftButton, Qt::NoModifier, QPoint(60, 12));
        QCOMPARE(list.currentIndex(), work);
        QCOMPARE(activated.count(), 1);
        QCOMPARE(activated.first().first().toInt(), work);
        list.clear();
        QCOMPARE(list.currentIndex(), -1);
    }

    void navigationKeysReachOnlyVisibleItems()
    {
        NavList list;
        QKeyEvent unused(QEvent::KeyPress, Qt::Key_Down, Qt::NoModifier);
        QCoreApplication::sendEvent(&list, &unused);
        QVERIFY(!unused.isAccepted());

        list.addHeading(QStringLiteral("Quick access"));
        const int home = list.addItem(QStringLiteral("home"), QStringLiteral("Home"));
        const int filtered = list.addItem(QStringLiteral("folder"), QStringLiteral("Filtered"));
        list.addSeparator();
        const int work = list.addItem(QStringLiteral("folder"), QStringLiteral("Work"));
        const int music = list.addItem(QStringLiteral("music"), QStringLiteral("Music"));
        list.addHeading(QStringLiteral("Not installed"));
        list.setItemVisible(filtered, false);
        list.resize(list.sizeHint());
        QSignalSpy changed(&list, &NavList::currentChanged);
        QSignalSpy activated(&list, &NavList::activated);
        const struct { Qt::Key key; int row; } steps[] = {
            {Qt::Key_Up, home}, {Qt::Key_Down, work}, {Qt::Key_End, music}, {Qt::Key_Down, music},
            {Qt::Key_Up, work}, {Qt::Key_Home, home}, {Qt::Key_Up, home},
        };
        for (const auto &step : steps) {
            QTest::keyClick(&list, step.key);
            QCOMPARE(keyboardRow(list), step.row);
        }
        // A row that is filtered out leaves the ring to its neighbor.
        list.setItemVisible(home, false);
        QCOMPARE(keyboardRow(list), work);
        // Alt with an arrow is left to the window, which uses it in Files.
        QTest::keyClick(&list, Qt::Key_Down, Qt::AltModifier);
        QCOMPARE(keyboardRow(list), work);
        QTest::keyClick(&list, Qt::Key_Down, Qt::KeypadModifier);
        QCOMPARE(keyboardRow(list), music);
        QCOMPARE(changed.count(), 0);
        QCOMPARE(activated.count(), 0);
    }

    void navigationActivatesOncePerKeyPress()
    {
        NavList list;
        const int home = list.addItem(QStringLiteral("home"), QStringLiteral("Home"));
        const int work = list.addItem(QStringLiteral("folder"), QStringLiteral("Work"));
        list.setCurrentIndex(home);
        QSignalSpy changed(&list, &NavList::currentChanged);
        QSignalSpy activated(&list, &NavList::activated);
        // A held arrow keeps moving the ring, but only a fresh press activates.
        QKeyEvent heldArrow(QEvent::KeyPress, Qt::Key_Down, Qt::NoModifier, QString(), true);
        QCoreApplication::sendEvent(&list, &heldArrow);
        QCOMPARE(keyboardRow(list), work);
        QCOMPARE(list.currentIndex(), home);

        int presses = 0;
        for (const Qt::Key key : {Qt::Key_Space, Qt::Key_Return, Qt::Key_Enter}) {
            QTest::keyClick(&list, key, Qt::ControlModifier);
            QTest::keyClick(&list, key, Qt::ShiftModifier);
            QCOMPARE(activated.count(), presses);
            QTest::keyClick(&list, key);
            QKeyEvent held(QEvent::KeyPress, key, Qt::NoModifier, QString(), true);
            QCoreApplication::sendEvent(&list, &held);
            QVERIFY(held.isAccepted());
            ++presses;
            QCOMPARE(activated.count(), presses);
            QCOMPARE(activated.last().first().toInt(), work);
        }
        QCOMPARE(changed.count(), 1);
        QCOMPARE(list.currentIndex(), work);
    }

    void navigationKeysSurviveRebuilds()
    {
        NavList list;
        bool open = true;
        // Files refills its places from the expander's handler like this.
        const auto rebuild = [&] {
            list.clear();
            list.addItem(QStringLiteral("home"), QStringLiteral("Home"));
            list.setExpander(list.addItem(QStringLiteral("monitor"), QStringLiteral("Computer")), true, open);
            if (open)
                list.addItem(QStringLiteral("hard-drive"), QStringLiteral("Disk"));
            list.addItem(QStringLiteral("globe"), QStringLiteral("Network"));
        };
        rebuild();
        list.resize(list.sizeHint());
        QSignalSpy toggled(&list, &NavList::expanderToggled);
        QSignalSpy activated(&list, &NavList::activated);
        connect(&list, &NavList::expanderToggled, this, [&] {
            open = !open;
            rebuild();
        });

        QTest::keyClick(&list, Qt::Key_Home);
        QTest::keyClick(&list, Qt::Key_Down);
        QTest::keyClick(&list, Qt::Key_Right);
        QCOMPARE(toggled.count(), 0);
        QTest::keyClick(&list, Qt::Key_Left);
        QTest::keyClick(&list, Qt::Key_Left);
        QCOMPARE(toggled.count(), 1);
        QVERIFY(!open);
        QCOMPARE(keyboardRow(list), 1);
        QTest::keyClick(&list, Qt::Key_End);
        QCOMPARE(keyboardRow(list), 2);
        QTest::keyClick(&list, Qt::Key_Up);
        QTest::keyClick(&list, Qt::Key_Right);
        QCOMPARE(toggled.count(), 2);
        QVERIFY(open);
        QTest::mouseClick(&list, Qt::LeftButton, Qt::NoModifier, QPoint(20, 36 + 18));
        QCOMPARE(toggled.count(), 3);
        QCOMPARE(activated.count(), 0);

        // A row that its own handler removed is not activated.
        connect(&list, &NavList::currentChanged, this, [&] {
            list.clear();
            list.addItem(QStringLiteral("home"), QStringLiteral("Home"));
        });
        QTest::keyClick(&list, Qt::Key_End);
        QTest::keyClick(&list, Qt::Key_Return);
        QCOMPARE(activated.count(), 0);
        QCOMPARE(keyboardRow(list), 0);
    }

    void navigationDoesNotActivateAReplacementAtTheSameIndex()
    {
        NavList list;
        list.addItem(QStringLiteral("home"), QStringLiteral("Home"));
        list.resize(list.sizeHint());
        QSignalSpy activated(&list, &NavList::activated);
        connect(&list, &NavList::currentChanged, &list, [&] {
            const QSignalBlocker block(&list);
            list.clear();
            list.setCurrentIndex(list.addItem(QStringLiteral("folder"), QStringLiteral("Replacement")));
        });
        QTest::keyClick(&list, Qt::Key_Home);
        QTest::keyClick(&list, Qt::Key_Return);
        QCOMPARE(activated.count(), 0);
        QTest::keyClick(&list, Qt::Key_Return);
        QCOMPARE(activated.count(), 1);
    }

    void navigationRingFollowsTheKeyboard()
    {
        QWidget window;
        auto *layout = new QVBoxLayout(&window);
        auto *edit = new QLineEdit;
        auto *list = new NavList;
        layout->addWidget(edit);
        layout->addWidget(list);
        const int home = list->addItem(QStringLiteral("home"), QStringLiteral("Home"));
        const int work = list->addItem(QStringLiteral("folder"), QStringLiteral("Work"));
        QShortcut shortcut(QKeySequence(Qt::Key_Space), &window);
        QSignalSpy shortcuts(&shortcut, &QShortcut::activated);
        QSignalSpy activated(list, &NavList::activated);
        // Whether the top edge of a row's pill has the ring's color.
        const auto ringed = [list](int row) {
            const QImage image = list->grab().toImage();
            const int y = qRound((row * 36 + 3) * image.devicePixelRatio());
            return image.pixel(image.width() / 2, y) == Theme::current().accent.rgba();
        };
        window.show();
        window.activateWindow();
        QVERIFY(QTest::qWaitForWindowActive(&window));

        // A click shows no ring, and the window keeps its shortcut.
        QTest::mouseClick(list, Qt::LeftButton, Qt::NoModifier, QPoint(60, 36 + 18));
        QVERIFY(list->hasFocus());
        QVERIFY(!ringed(work));
        QTest::keyClick(list, Qt::Key_Space);
        QCOMPARE(shortcuts.count(), 1);
        QCOMPARE(activated.count(), 1);

        // Tab brings up the ring, and with it the list's own keys.
        edit->setFocus();
        QTest::keyClick(edit, Qt::Key_Tab);
        QVERIFY(list->hasFocus());
        QVERIFY(ringed(work));
        QTest::keyClick(list, Qt::Key_Up);
        QVERIFY(ringed(home));
        QVERIFY(!ringed(work));
        QCOMPARE(list->currentIndex(), work);
        QTest::keyClick(list, Qt::Key_Space);
        QCOMPARE(shortcuts.count(), 1);
        QCOMPARE(activated.count(), 2);
        QCOMPARE(list->currentIndex(), home);

        QTest::keyClick(list, Qt::Key_Backtab);
        QVERIFY(edit->hasFocus());
        QVERIFY(!ringed(home));
    }

    void navigationKeepsTheRingInView()
    {
        QWidget window;
        auto *layout = new QVBoxLayout(&window);
        auto *area = new QScrollArea;
        auto *list = new NavList;
        auto *edit = new QLineEdit;
        for (int i = 0; i < 20; ++i)
            list->addItem(QStringLiteral("folder"), QString::number(i));
        area->setWidget(list);
        area->setWidgetResizable(true);
        layout->addWidget(area);
        layout->addWidget(edit);
        // Whether a row's whole pill can be seen.
        const auto inView = [list](int row) {
            return list->visibleRegion().boundingRect().contains(QRect(0, row * 36 + 2, 1, 32));
        };
        window.resize(240, 200);
        window.show();
        window.activateWindow();
        QVERIFY(QTest::qWaitForWindowActive(&window));
        QVERIFY(inView(0));
        QVERIFY(!inView(19));

        list->setFocus();
        QTest::keyClick(list, Qt::Key_End);
        QVERIFY(inView(19));
        // Leaving does not scroll to the middle of the list.
        QTest::keyClick(list, Qt::Key_Tab);
        QVERIFY(edit->hasFocus());
        QVERIFY(inView(19));
        QTest::keyClick(edit, Qt::Key_Backtab);
        QVERIFY(list->hasFocus());
        QVERIFY(inView(0));
    }

    void windowCornersFollowWindowState()
    {
        KaryoWindow window;
        window.resize(400, 240);
        window.show();
        QVERIFY(window.cornerRadius() > 0);
        const QImage image = window.grab().toImage();
        QVERIFY(image.pixelColor(0, 0).alpha() < 32);
        QVERIFY(image.pixelColor(0, image.height() - 1).alpha() < 32);
        window.showMaximized();
        QTRY_VERIFY(window.isMaximized());
        QCOMPARE(window.cornerRadius(), 0.0);
        window.showNormal();
        QTRY_VERIFY(!window.isMaximized());
        QVERIFY(window.cornerRadius() > 0);
    }

    void searchAndMenuKeepTheirContent()
    {
        SearchField search(QStringLiteral("Find files"));
        QCOMPARE(search.lineEdit()->placeholderText(), QStringLiteral("Find files"));
        QMenu menu;
        menu.addAction(QStringLiteral("Open"));
        styleMenu(&menu);
        QCOMPARE(menu.actions().size(), 1);
        QVERIFY(!menu.styleSheet().isEmpty());
    }

private:
    // The row that the Menu key opens at, which is the one the other keys act on.
    static int keyboardRow(NavList &list)
    {
        QSignalSpy requested(&list, &NavList::contextMenuRequested);
        const QPoint pos = list.inputMethodQuery(Qt::ImCursorRectangle).toRect().center();
        QContextMenuEvent menu(QContextMenuEvent::Keyboard, pos, list.mapToGlobal(pos));
        QCoreApplication::sendEvent(&list, &menu);
        return requested.isEmpty() ? -1 : requested.first().first().toInt();
    }
};
QTEST_MAIN(WidgetTest)
#include "widgettest.moc"
