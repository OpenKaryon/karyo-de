// SPDX-License-Identifier: GPL-3.0-or-later
#include "terminalwindow.h"
#include <qtermwidget.h>
#include <QDesktopServices>
#include <QDir>
#include <QClipboard>
#include <QFile>
#include <QMenu>
#include <QMessageBox>
#include <QPointer>
#include <QPushButton>
#include <QTemporaryDir>
#include <QTimer>
#include <QUrl>
#include <QtTest>

class TerminalLinkTest : public QObject
{
    Q_OBJECT
    QList<QUrl> opened;

    static QWidget *textArea(QTermWidget *terminal)
    {
        for (auto *child:terminal->findChildren<QWidget *>())
            if (QByteArray(child->metaObject()->className()).endsWith("TerminalDisplay")) return child;
        return nullptr;
    }
public Q_SLOTS:
    void open(const QUrl &url) { opened.append(url); }
private Q_SLOTS:
    void clicksClearSelectionThenPaste()
    {
        QTemporaryDir directory; QVERIFY(directory.isValid());
        const QString path=directory.filePath("received.txt");
        TerminalWindow window;
        // cat records what reaches the program, with bracketed paste on as in Bash.
        window.newTab(directory.path(), "/bin/sh", {"-c",
            "stty -echo; printf '\\033[?2004hcopy-target\\r\\n'; exec cat > \"$1\"", "sh",path});
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        auto *terminal=window.findChild<QTermWidget *>(); QVERIFY(terminal);
        auto *display=textArea(terminal); QVERIFY(display);
        const auto received=[&path] {
            QFile file(path);
            return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
        };
        // Events sent to the window make Qt add the context event after the press, as on Linux.
        const auto at=[&](const QPoint &pos) { return display->mapTo(&window,pos); };
        const QPoint first(9,12), last(70,12), empty=display->rect().center();
        const auto click=[&](Qt::MouseButton button,const QPoint &pos,Qt::KeyboardModifiers modifiers={}) {
            QTest::mouseMove(window.windowHandle(),at(pos));
            QTest::mouseClick(window.windowHandle(),button,modifiers,at(pos));
            // Let a copy scheduled by the release happen.
            QTest::qWait(20);
        };
        const auto drag=[&] {
            QTest::mousePress(window.windowHandle(),Qt::LeftButton,{},at(first));
            QTest::mouseMove(window.windowHandle(),at(last));
            QTest::mouseRelease(window.windowHandle(),Qt::LeftButton,{},at(last));
        };
        // Exclude the blinking cursor in column zero, including before the
        // shell's first output arrives. Compare the same glyphs throughout.
        const auto row=[display](int y) { return display->grab(QRect(26,y,36,7)).toImage(); };
        QTRY_VERIFY(row(8)!=row(empty.y()));
        const QImage plain=row(8);

        QSignalSpy requests(terminal,&QWidget::customContextMenuRequested);
        int dialogs=0;
        auto reply=QMessageBox::No;
        QTimer answer;
        connect(&answer,&QTimer::timeout,this,[&] {
            if (auto *box=qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                ++dialogs;
                box->button(reply)->click();
            }
        });
        answer.start(10);

        auto *clipboard=QGuiApplication::clipboard();
        const struct { Qt::MouseButton button; QPoint pos; } clears[]={
            {Qt::RightButton,first}, {Qt::RightButton,empty}, {Qt::LeftButton,first}, {Qt::LeftButton,empty}};
        for (const auto &clear:clears) {
            clipboard->setText("before selecting");
            drag();
            QTRY_VERIFY(clipboard->text().startsWith("copy"));
            QCOMPARE(clipboard->text(),terminal->selectedText());
            QTRY_VERIFY(row(8)!=plain);
            clipboard->setText("must survive\nthe click");
            requests.clear();
            click(clear.button,clear.pos);
            QCOMPARE(requests.size(),qsizetype(clear.button==Qt::RightButton ? 1 : 0));
            QVERIFY(terminal->selectedText().isEmpty());
            QTRY_VERIFY_WITH_TIMEOUT(row(8)==plain,2000);
            QCOMPARE(clipboard->text(),QString("must survive\nthe click"));
            QCOMPARE(dialogs,0);
        }

        // Nothing sent by the clicks above may precede the token.
        drag();
        QTRY_VERIFY(clipboard->text().startsWith("copy"));
        const auto copied=clipboard->text();
        click(Qt::RightButton,first);
        QCOMPARE(clipboard->text(),copied);
        QVERIFY(terminal->selectedText().isEmpty());
        QTRY_VERIFY_WITH_TIMEOUT(row(8)==plain,2000);
        click(Qt::RightButton,empty);
        QVERIFY(terminal->selectedText().isEmpty());
        QTest::keyClick(display,Qt::Key_Return);
        QByteArray expected="\033[200~"+copied.toUtf8()+"\033[201~\n";
        QTRY_COMPARE(received(),expected);
        QCOMPARE(dialogs,0);

        clipboard->setText("cancelled\nlines");
        click(Qt::RightButton,empty);
        QCOMPARE(dialogs,1);
        // The offscreen plugin can leave the window inactive after a modal dialog.
        window.activateWindow();
        QVERIFY(QTest::qWaitForWindowActive(&window));
        clipboard->setText("accepted\nlines");
        reply=QMessageBox::Yes;
        click(Qt::RightButton,first);
        QCOMPARE(dialogs,2);
        QTest::keyClick(display,Qt::Key_Return);
        expected+="\033[200~accepted\nlines\033[201~\n";
        QTRY_COMPARE(received(),expected);

        // The keyboard paste goes on without a question.
        clipboard->setText("keyboard\npaste");
        window.activateWindow();
        QVERIFY(QTest::qWaitForWindowActive(&window));
        QTest::keyClick(window.windowHandle(),Qt::Key_V,Qt::ControlModifier|Qt::ShiftModifier);
        QTest::keyClick(display,Qt::Key_Return);
        expected+="\033[200~keyboard\npaste\033[201~\n";
        QTRY_COMPARE(received(),expected);
        QCOMPARE(dialogs,2);

        QTest::mouseMove(window.windowHandle(),at(first));
        drag();
        QTRY_VERIFY(clipboard->text().startsWith("copy"));
        click(Qt::RightButton,empty,Qt::ShiftModifier);
        QVERIFY(!terminal->selectedText().isEmpty());
        QTRY_VERIFY(!window.findChildren<QMenu *>().isEmpty());
        auto *menu=window.findChildren<QMenu *>().last();
        QVERIFY(menu->isVisible()); menu->close();
    }

    void programEndsDuringConfirmation()
    {
        QTemporaryDir directory; QVERIFY(directory.isValid());
        const QString path=directory.filePath("stop");
        TerminalWindow window;
        window.newTab(directory.path(), "/bin/sh",
            {"-c", "while [ ! -e \"$1\" ]; do sleep 0.05; done", "sh",path});
        window.show();
        QVERIFY(QTest::qWaitForWindowExposed(&window));
        QPointer<QTermWidget> terminal=window.findChild<QTermWidget *>(); QVERIFY(terminal);
        window.activateWindow();
        QVERIFY(QTest::qWaitForWindowActive(&window));
        auto *display=textArea(terminal); QVERIFY(display);
        bool asked=false;
        QTimer stop;
        connect(&stop,&QTimer::timeout,this,[&] {
            if (!asked && qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                asked=true;
                QFile file(path);
                QVERIFY(file.open(QIODevice::WriteOnly));
            }
        });
        stop.start(10);
        QGuiApplication::clipboard()->setText("two\nlines");
        const auto pos=display->mapTo(&window,QPoint(16,12));
        QTest::mouseMove(window.windowHandle(),pos);
        QTest::mouseClick(window.windowHandle(),Qt::RightButton,{},pos);
        QTRY_VERIFY_WITH_TIMEOUT(asked,2000);
        QTRY_VERIFY(!window.isVisible());
        QTRY_VERIFY(!terminal);
    }

    void controlClickOnly()
    {
        QDesktopServices::setUrlHandler("https", this, "open");
        QDesktopServices::setUrlHandler("http", this, "open");
        TerminalWindow window;
        window.newTab(QDir::tempPath(), "/bin/sh", {"-c", "sleep 30"});
        window.show();
        auto *terminal = window.findChild<QTermWidget *>();
        QVERIFY(terminal);
        const QUrl url("https://example.org/path?q=1");
        terminal->urlActivated(url, false);
        QVERIFY(opened.isEmpty());
        QTest::keyPress(window.windowHandle(), Qt::Key_Control, Qt::ControlModifier);
        QCoreApplication::processEvents();
        QCOMPARE(QGuiApplication::keyboardModifiers(), Qt::ControlModifier);
        terminal->urlActivated(url, false);
        QCOMPARE(opened, QList<QUrl>{url});
        terminal->urlActivated(QUrl("file:///tmp/not-a-web-link"), false);
        QCOMPARE(opened.size(), 1);
        QTest::keyRelease(window.windowHandle(), Qt::Key_Control);
        terminal->urlActivated(url, false);
        QCOMPARE(opened.size(), 1);
        QDesktopServices::unsetUrlHandler("https");
        QDesktopServices::unsetUrlHandler("http");
    }
};
QTEST_MAIN(TerminalLinkTest)
#include "linktest.moc"
