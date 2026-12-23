// SPDX-License-Identifier: GPL-3.0-or-later
#include "codeeditor.h"

#include "buffer.h"
#include "highlighter.h"

#include <karyo/ui/menu.h>
#include <karyo/ui/theme.h>

#include <QKeyEvent>
#include <QApplication>
#include <QClipboard>
#include <QDropEvent>
#include <QInputMethodEvent>
#include <QMenu>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>
#include <QScrollBar>
#include <QTextBlock>
#include <QTextLayout>
#include <QTimer>

namespace Ui = Karyo::Ui;

namespace {

constexpr int GutterWidth = 64;
constexpr int GutterPadding = 20;  // between the numbers and the text
constexpr int VerticalPadding = 16;

class Gutter : public QWidget
{
public:
    explicit Gutter(CodeEditor *editor)
        : QWidget(editor)
        , m_editor(editor)
    {
    }

protected:
    void paintEvent(QPaintEvent *event) override { m_editor->paintGutter(event); }

private:
    CodeEditor *m_editor;
};

int leadingWidth(const QString &text)
{
    int i = 0;
    while (i < text.size() && (text.at(i) == QLatin1Char(' ') || text.at(i) == QLatin1Char('\t')))
        ++i;
    return i;
}

// Keys that only prepare the next character: modifiers and locks, AltGr,
// Compose, dead keys, and layout switches Qt has no name for.
bool preparesInput(const QKeyEvent *event)
{
    switch (event->key()) {
    case Qt::Key_Control:
    case Qt::Key_Shift:
    case Qt::Key_Alt:
    case Qt::Key_Meta:
    case Qt::Key_CapsLock:
    case Qt::Key_NumLock:
    case Qt::Key_ScrollLock:
        return true;
    case 0:
    case Qt::Key_unknown:
        return event->text().isEmpty();
    default:
        return event->text().isEmpty() && event->key() >= Qt::Key_AltGr
               && event->key() <= Qt::Key_Dead_Longsolidusoverlay;
    }
}

} // namespace

CodeEditor::CodeEditor(Buffer *buffer, QWidget *parent)
    : QPlainTextEdit(parent)
    , m_buffer(buffer)
    , m_highlighter(new Highlighter(buffer->document()))
    , m_gutter(new Gutter(this))
{
    setDocument(buffer->document());
    setFrameShape(QFrame::NoFrame);
    setLineWrapMode(QPlainTextEdit::NoWrap);
    setAutoFillBackground(false);
    viewport()->setAutoFillBackground(false);
    setViewportMargins(GutterWidth, VerticalPadding, 0, VerticalPadding);
    // The accent caret is drawn in paintEvent; Qt's would take the text color.
    setCursorWidth(0);
    setFontPixels(14.5);

    connect(this, &QPlainTextEdit::updateRequest, this, [this](const QRect &rect, int dy) {
        if (dy)
            m_gutter->scroll(0, dy);
        else
            m_gutter->update(0, rect.y(), m_gutter->width(), rect.height());
    });
    connect(this, &QPlainTextEdit::cursorPositionChanged, this, [this] {
        if (!m_updatingColumns && !m_editingColumns)
            clearColumnSelection();
        highlightCurrentLine();
        m_gutter->update();
        m_caretOn = true;
        const QTextCursor cursor = textCursor();
        Q_EMIT positionChanged(cursor.blockNumber() + 1, cursor.positionInBlock() + 1);
    });
    // Buffer filters out syntax-highlighter format notifications that replace
    // text by itself. Only an actual external edit invalidates the rectangle.
    connect(m_buffer, &Buffer::dirtied, this, [this] {
        if (!m_editingColumns)
            clearColumnSelection();
    });
    m_columnScroll = new QTimer(this);
    m_columnScroll->setInterval(40);
    connect(m_columnScroll, &QTimer::timeout, this, [this] {
        if (!m_columnDragging)
            return;
        const auto scroll = [](QScrollBar *bar, int point, int extent) {
            if (point < 0)
                bar->setValue(bar->value() - bar->singleStep());
            else if (point >= extent)
                bar->setValue(bar->value() + bar->singleStep());
        };
        scroll(verticalScrollBar(), m_columnMouse.y(), viewport()->height());
        scroll(horizontalScrollBar(), m_columnMouse.x(), viewport()->width());
        updateColumnSelection(m_columnMouse);
    });
    m_blink = new QTimer(this);
    m_blink->setInterval(530);
    connect(m_blink, &QTimer::timeout, this, [this] {
        m_caretOn = !m_caretOn;
        if (m_columns.isEmpty())
            viewport()->update(cursorRect().adjusted(-2, 0, 2, 0));
        else
            viewport()->update();
    });
    updateColors();
}

Language CodeEditor::language() const { return m_highlighter->language(); }

void CodeEditor::setLanguage(Language language)
{
    m_highlighter->setLanguage(language);
    if (Languages::usesTabs(language))
        setIndentation(true, m_indentWidth);
}

void CodeEditor::setIndentation(bool tabs, int width)
{
    m_tabs = tabs;
    m_indentWidth = qBound(1, width, 8);
    setTabStopDistance(fontMetrics().horizontalAdvance(QLatin1Char(' ')) * m_indentWidth);
}

void CodeEditor::detectIndentation()
{
    int tabLines = 0;
    int spaceLines = 0;
    bool twoWide = false;
    int checked = 0;
    for (QTextBlock block = document()->begin(); block.isValid() && checked < 500; block = block.next(), ++checked) {
        const QString text = block.text();
        if (text.startsWith(QLatin1Char('\t'))) {
            ++tabLines;
        } else if (text.startsWith(QLatin1String("  "))) {
            ++spaceLines;
            int spaces = 0;
            while (spaces < text.size() && text.at(spaces) == QLatin1Char(' '))
                ++spaces;
            if (spaces % 4 != 0 && spaces % 2 == 0)
                twoWide = true;
        }
    }
    setIndentation(tabLines > spaceLines || Languages::usesTabs(language()), twoWide ? 2 : 4);
}

QString CodeEditor::indentUnit() const
{
    return m_tabs ? QStringLiteral("\t") : QString(m_indentWidth, QLatin1Char(' '));
}

void CodeEditor::setFontPixels(qreal pixels)
{
    setFont(Ui::monoFont(pixels));
    setTabStopDistance(fontMetrics().horizontalAdvance(QLatin1Char(' ')) * m_indentWidth);
    m_gutter->update();
}

void CodeEditor::updateColors()
{
    const Ui::Theme &t = Ui::Theme::current();
    QPalette p = palette();
    p.setColor(QPalette::Base, Qt::transparent);
    p.setColor(QPalette::Text, t.text);
    p.setColor(QPalette::Highlight, t.sel);
    p.setColor(QPalette::HighlightedText, t.text);
    setPalette(p);
    viewport()->setPalette(p);
    m_highlighter->updateColors();
    highlightCurrentLine();
    m_gutter->update();
}

void CodeEditor::highlightCurrentLine()
{
    QTextEdit::ExtraSelection line;
    line.format.setBackground(Ui::Theme::current().hover);
    line.format.setProperty(QTextFormat::FullWidthSelection, true);
    line.cursor = textCursor();
    line.cursor.clearSelection();
    QList<QTextEdit::ExtraSelection> selections{line};
    for (const QTextCursor &cursor : m_columns) {
        QTextEdit::ExtraSelection column;
        column.cursor = cursor;
        column.format.setBackground(Ui::Theme::current().sel);
        column.format.setForeground(Ui::Theme::current().text);
        selections.append(column);
    }
    setExtraSelections(selections);
}

int CodeEditor::gutterWidth() const { return GutterWidth; }

void CodeEditor::paintGutter(QPaintEvent *event)
{
    const Ui::Theme &t = Ui::Theme::current();
    QPainter painter(m_gutter);
    painter.setFont(font());
    QTextBlock block = firstVisibleBlock();
    int number = block.blockNumber();
    qreal top = blockBoundingGeometry(block).translated(contentOffset()).top();
    const int current = textCursor().blockNumber();
    const int lineHeight = fontMetrics().height();
    while (block.isValid() && top <= event->rect().bottom()) {
        const qreal height = blockBoundingRect(block).height();
        if (block.isVisible() && top + height >= event->rect().top()) {
            if (number == current)
                painter.fillRect(QRectF(0, top, m_gutter->width(), height), t.hover);
            painter.setPen(number == current ? t.text : t.muted);
            painter.drawText(QRectF(0, top, GutterWidth - GutterPadding, lineHeight),
                             Qt::AlignRight | Qt::AlignVCenter, QString::number(number + 1));
        }
        block = block.next();
        top += height;
        ++number;
    }
}

void CodeEditor::resizeEvent(QResizeEvent *event)
{
    QPlainTextEdit::resizeEvent(event);
    const QRect r = contentsRect();
    m_gutter->setGeometry(r.left(), r.top() + VerticalPadding, GutterWidth, r.height() - 2 * VerticalPadding);
}

void CodeEditor::paintEvent(QPaintEvent *event)
{
    QPlainTextEdit::paintEvent(event);
    if (!hasFocus() || !m_caretOn)
        return;
    QPainter painter(viewport());
    const auto caret = [this, &painter](const QTextCursor &cursor) {
        const QRect r = cursorRect(cursor);
        painter.fillRect(QRect(r.left(), r.top(), 2, r.height()), Ui::Theme::current().accent);
    };
    if (m_columns.isEmpty())
        caret(textCursor());
    else
        for (const auto &cursor : m_columns)
            caret(cursor);
}

void CodeEditor::focusInEvent(QFocusEvent *event)
{
    QPlainTextEdit::focusInEvent(event);
    m_caretOn = true;
    m_blink->start();
}

void CodeEditor::focusOutEvent(QFocusEvent *event)
{
    QPlainTextEdit::focusOutEvent(event);
    m_blink->stop();
    viewport()->update();
}

void CodeEditor::undo()
{
    clearColumnSelection();
    const int position = m_buffer->undo();
    if (position < 0)
        return;
    QTextCursor cursor = textCursor();
    cursor.setPosition(qMin(position, document()->characterCount() - 1));
    setTextCursor(cursor);
    ensureCursorVisible();
}

void CodeEditor::redo()
{
    clearColumnSelection();
    const int position = m_buffer->redo();
    if (position < 0)
        return;
    QTextCursor cursor = textCursor();
    cursor.setPosition(qMin(position, document()->characterCount() - 1));
    setTextCursor(cursor);
    ensureCursorVisible();
}

void CodeEditor::mousePressEvent(QMouseEvent *event)
{
    m_buffer->breakTyping();
    if (event->button() == Qt::RightButton && !m_columns.isEmpty()) {
        event->accept();
        return;
    }
    clearColumnSelection();
    if (event->button() == Qt::MiddleButton) {
        setFocus(Qt::MouseFocusReason);
        m_columnAnchor = cursorForPosition(event->position().toPoint());
        m_columnAnchorX = event->position().x() + horizontalScrollBar()->value();
        m_columnDragging = true;
        m_columnMouse = event->position().toPoint();
        updateColumnSelection(m_columnMouse);
        m_columnScroll->start();
        event->accept();
        return;
    }
    QPlainTextEdit::mousePressEvent(event);
}

void CodeEditor::mouseMoveEvent(QMouseEvent *event)
{
    if (m_columnDragging) {
        m_columnMouse = event->position().toPoint();
        updateColumnSelection(m_columnMouse);
        event->accept();
        return;
    }
    QPlainTextEdit::mouseMoveEvent(event);
}

void CodeEditor::mouseReleaseEvent(QMouseEvent *event)
{
    if (event->button() == Qt::MiddleButton) {
        if (m_columnDragging)
            updateColumnSelection(event->position().toPoint());
        m_columnDragging = false;
        m_columnScroll->stop();
        // Qt normally pastes PRIMARY on middle release. Column selection must
        // never insert clipboard data, even when the pointer did not move.
        event->accept();
        return;
    }
    QPlainTextEdit::mouseReleaseEvent(event);
}

void CodeEditor::clearColumnSelection()
{
    m_columnDragging = false;
    if (m_columnScroll)
        m_columnScroll->stop();
    if (m_columns.isEmpty())
        return;
    m_columns.clear();
    highlightCurrentLine();
    viewport()->update();
}

void CodeEditor::updateColumnSelection(const QPoint &position)
{
    const QPoint bounded(position.x(), qBound(0, position.y(), viewport()->height() - 1));
    const QTextCursor end = cursorForPosition(bounded);
    const QTextCursor first = m_columnAnchor.position() <= end.position() ? m_columnAnchor : end;
    const QTextCursor last = m_columnAnchor.position() <= end.position() ? end : m_columnAnchor;
    m_columns.clear();
    const qreal left = qMin(m_columnAnchorX, qreal(position.x() + horizontalScrollBar()->value()));
    const qreal right = qMax(m_columnAnchorX, qreal(position.x() + horizontalScrollBar()->value()));
    for (QTextBlock block = first.block(); block.isValid(); block = block.next()) {
        blockBoundingRect(block); // Ensure text layout, including off-screen rows.
        QTextLayout *layout = block.layout();
        for (int i = 0; i < layout->lineCount(); ++i) {
            const QTextLine line = layout->lineAt(i);
            if (block == first.block() && i < layout->lineForTextPosition(first.positionInBlock()).lineNumber())
                continue;
            if (block == last.block() && i > layout->lineForTextPosition(last.positionInBlock()).lineNumber())
                break;
            QTextCursor start(block);
            start.setPosition(block.position() + line.textStart());
            const qreal origin = cursorRect(start).left() - line.cursorToX(line.textStart());
            QTextCursor selected(block);
            selected.setPosition(block.position() + line.xToCursor(left - horizontalScrollBar()->value() - origin));
            selected.setPosition(block.position() + line.xToCursor(right - horizontalScrollBar()->value() - origin),
                                 QTextCursor::KeepAnchor);
            m_columns.append(selected);
        }
        if (block == last.block())
            break;
    }
    m_updatingColumns = true;
    setTextCursor(end);
    m_updatingColumns = false;
    highlightCurrentLine();
    viewport()->update();
}

bool CodeEditor::columnsHaveText() const
{
    for (const auto &cursor : m_columns) {
        if (cursor.hasSelection())
            return true;
    }
    return false;
}

void CodeEditor::copy()
{
    if (m_columns.isEmpty()) {
        QPlainTextEdit::copy();
        return;
    }
    if (!columnsHaveText())
        return;
    QStringList rows;
    for (const auto &cursor : m_columns)
        rows.append(cursor.selectedText());
    QApplication::clipboard()->setText(rows.join(QLatin1Char('\n')));
}

void CodeEditor::cut()
{
    if (m_columns.isEmpty()) {
        QPlainTextEdit::cut();
        return;
    }
    if (isReadOnly() || !columnsHaveText())
        return;
    copy();
    replaceColumns({});
}

void CodeEditor::paste() { QPlainTextEdit::paste(); }

void CodeEditor::selectAll()
{
    clearColumnSelection();
    QPlainTextEdit::selectAll();
}

void CodeEditor::replaceColumns(const QString &text)
{
    if (isReadOnly() || m_columns.isEmpty())
        return;
    QString normalized = text;
    normalized.replace(QStringLiteral("\r\n"), QStringLiteral("\n"));
    QStringList rows = normalized.split(QLatin1Char('\n'));
    // Copied whole lines end with a newline, which is not one more row.
    if (m_columns.size() > 1 && rows.size() == m_columns.size() + 1 && rows.last().isEmpty())
        rows.removeLast();
    m_editingColumns = true;
    m_buffer->beginGroup();
    for (int i = m_columns.size() - 1; i >= 0; --i)
        m_columns[i].insertText(rows.size() == m_columns.size() ? rows.at(i) : normalized);
    m_buffer->endGroup();
    setTextCursor(m_columns.last());
    m_editingColumns = false;
    if (rows.size() > 1)
        clearColumnSelection();
    highlightCurrentLine();
    ensureCursorVisible();
    viewport()->update();
}

void CodeEditor::deleteColumns(bool backward)
{
    if (!columnsHaveText()) {
        for (auto &cursor : m_columns) {
            if (backward && cursor.positionInBlock() > 0)
                cursor.movePosition(QTextCursor::PreviousCharacter, QTextCursor::KeepAnchor);
            else if (!backward && cursor.positionInBlock() < cursor.block().length() - 1)
                cursor.movePosition(QTextCursor::NextCharacter, QTextCursor::KeepAnchor);
        }
    }
    replaceColumns({});
}

void CodeEditor::dropEvent(QDropEvent *event)
{
    // Dropped text goes to the drop position, not over the block.
    clearColumnSelection();
    QPlainTextEdit::dropEvent(event);
}

void CodeEditor::insertFromMimeData(const QMimeData *source)
{
    if (!m_columns.isEmpty() && source->hasText())
        replaceColumns(source->text());
    else
        QPlainTextEdit::insertFromMimeData(source);
}

void CodeEditor::inputMethodEvent(QInputMethodEvent *event)
{
    if (!m_columns.isEmpty() && !event->replacementStart() && !event->replacementLength()) {
        // The caret row shows the composition; only committed text replaces the block.
        if (!event->commitString().isEmpty()) {
            QInputMethodEvent finished;
            QPlainTextEdit::inputMethodEvent(&finished);
            replaceColumns(event->commitString());
        }
        QInputMethodEvent composing(event->preeditString(), event->attributes());
        QPlainTextEdit::inputMethodEvent(&composing);
        event->accept();
        return;
    }
    clearColumnSelection();
    QPlainTextEdit::inputMethodEvent(event);
}

void CodeEditor::keyPressEvent(QKeyEvent *event)
{
    if (preparesInput(event)) {
        QPlainTextEdit::keyPressEvent(event);
        return;
    }
    if (event->matches(QKeySequence::Copy)) { copy(); return; }
    if (event->matches(QKeySequence::Cut)) { cut(); return; }
    if (event->matches(QKeySequence::Paste)) { paste(); return; }
    if (event->matches(QKeySequence::SelectAll)) { selectAll(); return; }
    if (event->matches(QKeySequence::Undo)) {
        undo();
        return;
    }
    if (event->matches(QKeySequence::Redo)
        || (event->key() == Qt::Key_Y && event->modifiers() == Qt::ControlModifier)) {
        redo();
        return;
    }
    if (!m_columns.isEmpty()) {
        const auto mods = event->modifiers() & ~Qt::KeypadModifier;
        // Shift+Backspace deletes like Backspace, as in normal editing.
        if ((event->key() == Qt::Key_Backspace || event->key() == Qt::Key_Delete) && !(mods & ~Qt::ShiftModifier)) {
            deleteColumns(event->key() == Qt::Key_Backspace);
            return;
        }
        // Keys such as Enter and Escape carry control characters, which are not text.
        if (!event->text().isEmpty() && !(mods & (Qt::ControlModifier | Qt::AltModifier | Qt::MetaModifier))
            && (event->key() == Qt::Key_Tab || event->text().at(0).category() != QChar::Other_Control)) {
            replaceColumns(event->key() == Qt::Key_Tab ? indentUnit() : event->text());
            return;
        }
        clearColumnSelection();
    }
    switch (event->key()) {
    case Qt::Key_Left:
    case Qt::Key_Right:
    case Qt::Key_Up:
    case Qt::Key_Down:
    case Qt::Key_Home:
    case Qt::Key_End:
    case Qt::Key_PageUp:
    case Qt::Key_PageDown:
        m_buffer->breakTyping();
        break;
    default:
        break;
    }
    m_caretOn = true;
    QTextCursor cursor = textCursor();
    const Qt::KeyboardModifiers mods = event->modifiers() & ~Qt::KeypadModifier;

    if (event->key() == Qt::Key_Tab && mods == Qt::NoModifier) {
        if (cursor.hasSelection()
            && document()->findBlock(cursor.selectionStart()) != document()->findBlock(cursor.selectionEnd())) {
            indentSelection(false);
        } else if (m_tabs) {
            cursor.insertText(QStringLiteral("\t"));
        } else {
            cursor.insertText(QString(m_indentWidth - cursor.positionInBlock() % m_indentWidth, QLatin1Char(' ')));
        }
        return;
    }
    if (event->key() == Qt::Key_Backtab) {
        indentSelection(true);
        return;
    }
    if ((event->key() == Qt::Key_Return || event->key() == Qt::Key_Enter) && !(mods & Qt::ControlModifier)) {
        // Keeps the line's indentation, one level deeper after "rule x:" or "{".
        const QString before = cursor.block().text().left(cursor.positionInBlock());
        QString indent = before.left(leadingWidth(before));
        const QString trimmed = before.trimmed();
        const Language lang = language();
        const bool colonBlocks = lang == Language::Snakemake || lang == Language::Python || lang == Language::Yaml;
        if ((colonBlocks && trimmed.endsWith(QLatin1Char(':'))) || trimmed.endsWith(QLatin1Char('{')))
            indent += indentUnit();
        // A newline, never Qt's line separator (Shift+Enter).
        cursor.insertText(QLatin1Char('\n') + indent);
        ensureCursorVisible();
        return;
    }
    if (event->key() == Qt::Key_Backspace && mods == Qt::NoModifier && !cursor.hasSelection() && !m_tabs) {
        // In leading spaces, Backspace goes back one indentation stop.
        const int column = cursor.positionInBlock();
        const QString before = cursor.block().text().left(column);
        if (column > 0 && before.trimmed().isEmpty() && !before.contains(QLatin1Char('\t'))) {
            const int remove = (column - 1) % m_indentWidth + 1;
            cursor.movePosition(QTextCursor::Left, QTextCursor::KeepAnchor, remove);
            cursor.removeSelectedText();
            return;
        }
    }
    QPlainTextEdit::keyPressEvent(event);
}

void CodeEditor::indentSelection(bool outdent)
{
    QTextCursor cursor = textCursor();
    const bool selected = cursor.hasSelection();
    const QTextBlock first = document()->findBlock(cursor.selectionStart());
    int endPosition = cursor.selectionEnd();
    // A selection ending at a line start does not take that line.
    if (cursor.hasSelection() && endPosition > cursor.selectionStart()
        && document()->findBlock(endPosition).position() == endPosition)
        --endPosition;
    const QTextBlock last = document()->findBlock(endPosition);
    m_buffer->beginGroup();
    QTextCursor edit(document());
    for (QTextBlock block = first; block.isValid(); block = block.next()) {
        if (outdent) {
            const QString text = block.text();
            int remove = 0;
            if (text.startsWith(QLatin1Char('\t'))) {
                remove = 1;
            } else {
                while (remove < m_indentWidth && remove < text.size() && text.at(remove) == QLatin1Char(' '))
                    ++remove;
            }
            if (remove > 0) {
                edit.setPosition(block.position());
                edit.setPosition(block.position() + remove, QTextCursor::KeepAnchor);
                edit.removeSelectedText();
            }
        } else if (!block.text().isEmpty()) {
            edit.setPosition(block.position());
            edit.insertText(indentUnit());
        }
        if (block == last)
            break;
    }
    m_buffer->endGroup();
    // Without a selection the caret stays: selecting its line would let the
    // next key replace it.
    if (!selected)
        return;
    QTextCursor selection(document());
    selection.setPosition(first.position());
    selection.setPosition(last.position() + last.length() - 1, QTextCursor::KeepAnchor);
    setTextCursor(selection);
}

void CodeEditor::toggleComment()
{
    const QString prefix = Languages::commentPrefix(language());
    if (prefix.isEmpty())
        return;
    QTextCursor cursor = textCursor();
    QTextBlock first = document()->findBlock(cursor.selectionStart());
    const QTextBlock last = document()->findBlock(qMax(cursor.selectionStart(),
                                                        cursor.selectionEnd() - (cursor.hasSelection() ? 1 : 0)));
    // Comment out unless every non-empty line is a comment already.
    bool commented = true;
    int indent = INT_MAX;
    for (QTextBlock block = first; block.isValid(); block = block.next()) {
        const QString text = block.text();
        if (!text.trimmed().isEmpty()) {
            commented = commented && text.trimmed().startsWith(prefix);
            indent = qMin(indent, leadingWidth(text));
        }
        if (block == last)
            break;
    }
    if (indent == INT_MAX)
        return;
    m_buffer->beginGroup();
    QTextCursor edit(document());
    for (QTextBlock block = first; block.isValid(); block = block.next()) {
        const QString text = block.text();
        if (!text.trimmed().isEmpty()) {
            if (commented) {
                const int at = int(text.indexOf(prefix));
                const int length = int(prefix.size()) + (text.mid(at + prefix.size(), 1) == QLatin1String(" ") ? 1 : 0);
                edit.setPosition(block.position() + at);
                edit.setPosition(block.position() + at + length, QTextCursor::KeepAnchor);
                edit.removeSelectedText();
            } else {
                edit.setPosition(block.position() + indent);
                edit.insertText(prefix + QLatin1Char(' '));
            }
        }
        if (block == last)
            break;
    }
    m_buffer->endGroup();
}

void CodeEditor::duplicateLine()
{
    QTextCursor cursor = textCursor();
    const QTextBlock block = cursor.block();
    QTextCursor edit(block);
    edit.movePosition(QTextCursor::EndOfBlock);
    m_buffer->breakTyping();
    edit.insertText(QLatin1Char('\n') + block.text());
    m_buffer->breakTyping();
    cursor.setPosition(block.next().position() + cursor.positionInBlock());
    setTextCursor(cursor);
}

void CodeEditor::deleteLine()
{
    QTextCursor cursor = textCursor();
    QTextBlock block = cursor.block();
    QTextCursor edit(document());
    if (block.next().isValid()) {
        edit.setPosition(block.position());
        edit.setPosition(block.next().position(), QTextCursor::KeepAnchor);
    } else {
        // The last line takes the newline before it.
        edit.setPosition(qMax(0, block.position() - 1));
        edit.setPosition(block.position() + block.length() - 1, QTextCursor::KeepAnchor);
    }
    m_buffer->breakTyping();
    edit.removeSelectedText();
    m_buffer->breakTyping();
}

void CodeEditor::contextMenuEvent(QContextMenuEvent *event)
{
    auto *menu = new QMenu(this);
    menu->setAttribute(Qt::WA_DeleteOnClose);
    Ui::styleMenu(menu);
    const bool selection = textCursor().hasSelection() || columnsHaveText();
    menu->addAction(tr("Undo"), QKeySequence::Undo, this, &CodeEditor::undo)->setEnabled(m_buffer->canUndo());
    menu->addAction(tr("Redo"), QKeySequence::Redo, this, &CodeEditor::redo)->setEnabled(m_buffer->canRedo());
    menu->addSeparator();
    menu->addAction(tr("Cut"), QKeySequence::Cut, this, &CodeEditor::cut)->setEnabled(selection && !isReadOnly());
    menu->addAction(tr("Copy"), QKeySequence::Copy, this, &CodeEditor::copy)->setEnabled(selection);
    menu->addAction(tr("Paste"), QKeySequence::Paste, this, &CodeEditor::paste)->setEnabled(canPaste() && !isReadOnly());
    menu->addSeparator();
    menu->addAction(tr("Select all"), QKeySequence::SelectAll, this, &CodeEditor::selectAll);
    if (!Languages::commentPrefix(language()).isEmpty())
        menu->addAction(tr("Toggle comment"), QKeySequence(QStringLiteral("Ctrl+/")), this, &CodeEditor::toggleComment);
    menu->popup(event->globalPos());
}
