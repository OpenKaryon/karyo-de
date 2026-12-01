// SPDX-License-Identifier: GPL-3.0-or-later
#include "terminalwindow.h"
#include <qtermwidget.h>
#include <QDesktopServices>
#include <QDir>
#include <QClipboard>
#include <QFile>
#include <QMenu>
#include <QTemporaryDir>
#include <QContextMenuEvent>
#include <QUrl>
#include <QtTest>

class TerminalLinkTest : public QObject
{
    Q_OBJECT
    QList<QUrl> opened;
public Q_SLOTS:
    void open(const QUrl &url) { opened.append(url); }
private Q_SLOTS:
    void rightClickCopiesSelectionOrPastes()
    {
        QTemporaryDir directory; QVERIFY(directory.isValid());
        const QString path=directory.filePath("received.txt");
        TerminalWindow window;
        window.newTab(directory.path(), "/bin/sh", {"-c",
            "printf 'copy-target\\r\\n'; stty -echo; IFS= read -r answer; printf '%s' \"$answer\" > \"$1\"; sleep 30",
            "sh",path});
        window.show();
        auto *terminal=window.findChild<QTermWidget *>(); QVERIFY(terminal);
        QWidget *display=nullptr;
        for (auto *child:terminal->findChildren<QWidget *>())
            if (QByteArray(child->metaObject()->className()).endsWith("TerminalDisplay")) display=child;
        QVERIFY(display);
        auto selectOutput=[terminal] {
            terminal->setSelectionStart(0,0); terminal->setSelectionEnd(0,10);
            return terminal->selectedText().startsWith("copy");
        };
        QTRY_VERIFY(selectOutput());
        const auto rightClick=[display](Qt::KeyboardModifiers modifiers=Qt::NoModifier) {
            QTest::mouseClick(display,Qt::RightButton,modifiers,display->rect().center());
            // Offscreen QTest mouse events do not synthesize the platform's context event.
            QContextMenuEvent event(QContextMenuEvent::Mouse,display->rect().center(),
                display->mapToGlobal(display->rect().center()),modifiers);
            QApplication::sendEvent(display,&event);
        };
        const auto selected=terminal->selectedText();
        auto *clipboard=QGuiApplication::clipboard();
        clipboard->setText("must-not-be-pasted");
        rightClick();
        QTRY_COMPARE(clipboard->text(),selected);
        QVERIFY(!QFile::exists(path));

        terminal->clear(); QTRY_VERIFY(terminal->selectedText().isEmpty());
        clipboard->setText("pasted-token");
        rightClick();
        QTest::keyClick(display,Qt::Key_Return);
        QTRY_VERIFY(QFile::exists(path));
        QFile received(path); QVERIFY(received.open(QIODevice::ReadOnly));
        QCOMPARE(received.readAll(),QByteArray("pasted-token"));

        QTest::keyPress(window.windowHandle(),Qt::Key_Shift,Qt::ShiftModifier);
        rightClick(Qt::ShiftModifier);
        QTest::keyRelease(window.windowHandle(),Qt::Key_Shift);
        QTRY_VERIFY(!window.findChildren<QMenu *>().isEmpty());
        auto *menu=window.findChildren<QMenu *>().last();
        QVERIFY(menu->isVisible()); menu->close();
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
