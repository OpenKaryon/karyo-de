// SPDX-License-Identifier: GPL-3.0-or-later
#include "buffer.h"
#include "codeeditor.h"
#include "highlighter.h"
#include <QClipboard>
#include <QDropEvent>
#include <QInputMethodEvent>
#include <QKeyEvent>
#include <QMimeData>
#include <QMouseEvent>
#include <QScrollBar>
#include <QTextBlock>
#include <QTextLayout>
#include <QtTest>

class DropEditor : public CodeEditor
{
public:
    using CodeEditor::CodeEditor;
    using CodeEditor::dropEvent;
};

class ControlsTest : public QObject
{
    Q_OBJECT
    void press(CodeEditor &editor, int key, Qt::KeyboardModifiers modifiers, const QString &text = {})
    {
        QKeyEvent event(QEvent::KeyPress, key, modifiers, text);
        QApplication::sendEvent(&editor, &event);
    }
    QPoint at(CodeEditor &editor, int row, int column)
    {
        QTextCursor cursor(editor.document()->findBlockByNumber(row));
        cursor.setPosition(cursor.block().position() + column);
        const QRect rect = editor.cursorRect(cursor);
        return QPoint(rect.left(), rect.center().y());
    }
    void rectangle(CodeEditor &editor, QPoint first, QPoint last)
    {
        auto send = [&](QEvent::Type type, QPoint position, Qt::MouseButton button, Qt::MouseButtons buttons) {
            QMouseEvent event(type, position, editor.viewport()->mapToGlobal(position), button, buttons, Qt::NoModifier);
            QApplication::sendEvent(editor.viewport(), &event);
        };
        send(QEvent::MouseButtonPress, first, Qt::MiddleButton, Qt::MiddleButton);
        send(QEvent::MouseMove, last, Qt::NoButton, Qt::MiddleButton);
        send(QEvent::MouseButtonRelease, last, Qt::MiddleButton, Qt::NoButton);
    }
private Q_SLOTS:
    void rectangleCopiesCutsAndUndoesAsOneStep()
    {
        Buffer buffer("rectangle");
        CodeEditor editor(&buffer);
        const QString original = QStringLiteral("012345\nabcdef\nABCDEF");
        editor.setPlainText(original);
        editor.resize(600, 300);
        editor.show();
        QTest::qWait(1);
        QApplication::clipboard()->setText("must not be pasted");
        rectangle(editor, at(editor, 0, 1), at(editor, 2, 4));
        QCOMPARE(buffer.text(), original);
        QTest::keyClick(&editor, Qt::Key_C, Qt::ControlModifier);
        QCOMPARE(QApplication::clipboard()->text(), QStringLiteral("123\nbcd\nBCD"));
        QTest::keyClick(&editor, Qt::Key_X, Qt::ControlModifier);
        QCOMPARE(buffer.text(), QStringLiteral("045\naef\nAEF"));
        editor.undo();
        QCOMPARE(buffer.text(), original);
        editor.redo();
        QCOMPARE(buffer.text(), QStringLiteral("045\naef\nAEF"));
        editor.undo();
        rectangle(editor, at(editor, 2, 4), at(editor, 0, 1));
        editor.copy();
        QCOMPARE(QApplication::clipboard()->text(), QStringLiteral("123\nbcd\nBCD"));
    }
    void rectangleReplacesAndPastesRows()
    {
        Buffer buffer("replacement");
        CodeEditor editor(&buffer);
        const QString original = QStringLiteral("012345\nabcdef\nABCDEF");
        editor.setPlainText(original);
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 0, 1), at(editor, 2, 4));
        QTest::keyClicks(&editor, "x");
        editor.highlighter()->rehighlight();
        QCoreApplication::processEvents();
        QCOMPARE(buffer.text(), QStringLiteral("0x45\naxef\nAxEF"));
        QTest::keyClicks(&editor, "y");
        QCOMPARE(buffer.text(), QStringLiteral("0xy45\naxyef\nAxyEF"));
        editor.undo();
        QCOMPARE(buffer.text(), QStringLiteral("0x45\naxef\nAxEF"));
        editor.undo();
        QCOMPARE(buffer.text(), original);
        rectangle(editor, at(editor, 0, 1), at(editor, 2, 4));
        QApplication::clipboard()->setText("x\r\ny\r\nz");
        editor.paste();
        QCOMPARE(buffer.text(), QStringLiteral("0x45\nayef\nAzEF"));
        editor.undo();
        QCOMPARE(buffer.text(), original);
    }
    void rectangleClipsShortRowsWithoutJoiningLines()
    {
        Buffer buffer("short-rows");
        CodeEditor editor(&buffer);
        editor.setPlainText("abcdef\nx\n\nabcdef");
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 0, 2), at(editor, 3, 4));
        editor.copy();
        QCOMPARE(QApplication::clipboard()->text(), QStringLiteral("cd\n\n\ncd"));
        QTest::keyClick(&editor, Qt::Key_Delete);
        QCOMPARE(buffer.text(), QStringLiteral("abef\nx\n\nabef"));
        QTest::keyClick(&editor, Qt::Key_Backspace);
        QCOMPARE(buffer.text(), QStringLiteral("aef\n\n\naef"));
        editor.undo();
        QCOMPARE(buffer.text(), QStringLiteral("abef\nx\n\nabef"));
    }
    void rectangleUsesVisualTabColumnsAndUnicode()
    {
        Buffer buffer("tabs");
        CodeEditor editor(&buffer);
        editor.setPlainText("a\tBCDEF\n0123456789");
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 1, 4), at(editor, 0, 4));
        editor.copy();
        QCOMPARE(QApplication::clipboard()->text(), QStringLiteral("BC\n45"));
        editor.setPlainText(QString::fromUtf8("абвгде\nабвгде"));
        rectangle(editor, at(editor, 0, 1), at(editor, 1, 3));
        editor.copy();
        QCOMPARE(QApplication::clipboard()->text(), QString::fromUtf8("бв\nбв"));
    }
    void rectangleRespectsScrollReadOnlyAndNormalSelection()
    {
        Buffer buffer("scroll");
        CodeEditor editor(&buffer);
        const QString line = QString(100, QLatin1Char('a'));
        editor.setPlainText(line + '\n' + line);
        editor.resize(320, 220);
        editor.show();
        editor.horizontalScrollBar()->setValue(120);
        rectangle(editor, at(editor, 0, 20), at(editor, 1, 24));
        editor.copy();
        QCOMPARE(QApplication::clipboard()->text(), QStringLiteral("aaaa\naaaa"));
        editor.setReadOnly(true);
        editor.cut();
        QTest::keyClick(&editor, Qt::Key_Delete);
        QCOMPARE(buffer.text(), line + '\n' + line);
        editor.setReadOnly(false);
        QTest::keyClick(&editor, Qt::Key_Escape);
        editor.selectAll();
        editor.copy();
        QCOMPARE(QApplication::clipboard()->text(), buffer.text());
    }
    void rectangleKeepsRowsForComposedInput()
    {
        Buffer buffer("composed");
        CodeEditor editor(&buffer);
        const QString original = QStringLiteral("012345\nabcdef\nABCDEF");
        editor.setPlainText(original);
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 0, 1), at(editor, 2, 4));
        QInputMethodEvent compose(QString::fromUtf8("´"), {});
        QApplication::sendEvent(&editor, &compose);
        QCOMPARE(buffer.text(), original);
        // One syllable is committed while the next one is composed.
        QInputMethodEvent commit(QString::fromUtf8("´"), {});
        commit.setCommitString(QString::fromUtf8("é"));
        QApplication::sendEvent(&editor, &commit);
        QCOMPARE(buffer.text(), QString::fromUtf8("0é45\naéef\nAéEF"));
        QCOMPARE(editor.textCursor().block().layout()->preeditAreaText(), QString::fromUtf8("´"));
        QInputMethodEvent cancel;
        QApplication::sendEvent(&editor, &cancel);
        for (const int key : {int(Qt::Key_AltGr), int(Qt::Key_Multi_key), int(Qt::Key_Dead_Acute),
                              int(Qt::Key_CapsLock), int(Qt::Key_unknown)})
            press(editor, key, Qt::NoModifier);
        press(editor, 0x20ac, Qt::GroupSwitchModifier, QString::fromUtf8("€"));
        QCOMPARE(buffer.text(), QString::fromUtf8("0é€45\naé€ef\nAé€EF"));
        editor.undo();
        QCOMPARE(buffer.text(), QString::fromUtf8("0é45\naéef\nAéEF"));
        editor.undo();
        QCOMPARE(buffer.text(), original);
        editor.redo();
        QCOMPARE(buffer.text(), QString::fromUtf8("0é45\naéef\nAéEF"));
    }
    void rectangleNeverInsertsControlCharacters()
    {
        Buffer buffer("control");
        CodeEditor editor(&buffer);
        editor.setPlainText("012345\nabcdef");
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 0, 1), at(editor, 1, 4));
        press(editor, Qt::Key_Backspace, Qt::ShiftModifier, QStringLiteral("\b"));
        QCOMPARE(buffer.text(), QStringLiteral("045\naef"));
        rectangle(editor, at(editor, 0, 1), at(editor, 1, 2));
        press(editor, Qt::Key_Backtab, Qt::ShiftModifier, QStringLiteral("\t"));
        QCOMPARE(buffer.text(), QStringLiteral("045\naef"));
    }
    void rectanglePastesWholeLines()
    {
        Buffer buffer("lines");
        CodeEditor editor(&buffer);
        const QString original = QStringLiteral("012345\nabcdef\nABCDEF");
        editor.setPlainText(original);
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 0, 1), at(editor, 2, 4));
        QApplication::clipboard()->setText("x\ny\nz\n");
        editor.paste();
        QCOMPARE(buffer.text(), QStringLiteral("0x45\nayef\nAzEF"));
        editor.undo();
        QCOMPARE(buffer.text(), original);
    }
    void dropKeepsTheRectangle()
    {
        Buffer buffer("drop");
        DropEditor editor(&buffer);
        editor.setPlainText("012345\nabcdef\nABCDEF");
        editor.resize(600, 300);
        editor.show();
        rectangle(editor, at(editor, 0, 1), at(editor, 1, 4));
        QMimeData data;
        data.setText("new");
        QDropEvent drop(at(editor, 2, 6), Qt::CopyAction, &data, Qt::LeftButton, Qt::NoModifier);
        editor.dropEvent(&drop);
        QCOMPARE(buffer.text(), QStringLiteral("012345\nabcdef\nABCDEFnew"));
    }
    void outdentWithoutSelectionKeepsTheCaret()
    {
        Buffer buffer("outdent");
        CodeEditor editor(&buffer);
        editor.setPlainText("    value\n    next");
        editor.show();
        QTextCursor cursor = editor.textCursor();
        cursor.movePosition(QTextCursor::EndOfBlock);
        editor.setTextCursor(cursor);
        press(editor, Qt::Key_Backtab, Qt::ShiftModifier);
        QCOMPARE(buffer.text(), QStringLiteral("value\n    next"));
        QTest::keyClicks(&editor, "s");
        QCOMPARE(buffer.text(), QStringLiteral("values\n    next"));
    }
    void commentAndDuplicateRemainUndoable()
    {
        Buffer buffer("fixture");
        CodeEditor editor(&buffer);
        editor.setLanguage(Language::Python);
        editor.setPlainText("value = 1");
        editor.show();
        editor.toggleComment();
        QCOMPARE(buffer.text(), QStringLiteral("# value = 1"));
        editor.undo();
        QCOMPARE(buffer.text(), QStringLiteral("value = 1"));
        editor.redo();
        QCOMPARE(buffer.text(), QStringLiteral("# value = 1"));
        editor.undo();
        editor.duplicateLine();
        QCOMPARE(buffer.text(), QStringLiteral("value = 1\nvalue = 1"));
        editor.undo();
        QCOMPARE(buffer.text(), QStringLiteral("value = 1"));
    }
    void universalFormatsStayAvailable()
    {
        QCOMPARE(Languages::detect("notes.md", {}), Language::Markdown);
        QCOMPARE(Languages::detect("table.csv", {}), Language::Table);
        QCOMPARE(Languages::detect("variants.vcf", {}), Language::Table);
        QCOMPARE(Languages::detect("sequences.fasta", {}), Language::Sequence);
        QCOMPARE(Languages::detect("analysis.py", {}), Language::Python);
    }
};
QTEST_MAIN(ControlsTest)
#include "controlstest.moc"
