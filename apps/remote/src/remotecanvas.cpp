// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotecanvas.h"
#include "remotesession.h"
#include <QFocusEvent>
#include <QInputMethodEvent>
#include <QKeyEvent>
#include <QMouseEvent>
#include <QPainter>
#include <QWheelEvent>
#include <xkbcommon/xkbcommon-keysyms.h>

namespace {
int buttons(Qt::MouseButtons value) {
    return (value.testFlag(Qt::LeftButton) ? 1 : 0)
        | (value.testFlag(Qt::MiddleButton) ? 2 : 0)
        | (value.testFlag(Qt::RightButton) ? 4 : 0);
}
quint32 unicodeSymbol(char32_t value) {
    return value < 0x100 ? quint32(value) : 0x01000000u | quint32(value);
}
}
RemoteCanvas::RemoteCanvas(RemoteSession *session, QWidget *parent) : QWidget(parent), m_session(session) {
    setMinimumSize(320, 180);
    setFocusPolicy(Qt::StrongFocus);
    setMouseTracking(true);
    setAttribute(Qt::WA_InputMethodEnabled);
    setAccessibleName(tr("Remote screen"));
}
void RemoteCanvas::setFrame(const QImage &frame) { m_frame = frame; update(); }
void RemoteCanvas::setStatus(bool connected, const QString &message) {
    if (!connected) releaseInput();
    m_connected = connected;
    m_message = message;
    update();
}
QRect RemoteCanvas::imageRect() const {
    if (m_frame.isNull()) return {};
    const auto size = m_frame.size().scaled(this->size(), Qt::KeepAspectRatio);
    return QRect(QPoint((width() - size.width()) / 2, (height() - size.height()) / 2), size);
}
void RemoteCanvas::paintEvent(QPaintEvent *) {
    QPainter painter(this);
    painter.fillRect(rect(), QColor(20, 20, 20));
    if (!m_frame.isNull()) {
        painter.setRenderHint(QPainter::SmoothPixmapTransform);
        painter.drawImage(imageRect(), m_frame);
    }
    if (!m_connected) {
        painter.fillRect(rect(), QColor(0, 0, 0, 175));
        painter.setPen(Qt::white);
        painter.drawText(rect().adjusted(28, 28, -28, -28), Qt::AlignCenter | Qt::TextWordWrap, m_message);
    }
}
QPoint RemoteCanvas::remotePosition(const QPointF &position) const {
    const auto target = imageRect();
    if (target.isEmpty()) return {};
    return {qBound(0, int((position.x() - target.x()) * m_frame.width() / target.width()), m_frame.width() - 1),
            qBound(0, int((position.y() - target.y()) * m_frame.height() / target.height()), m_frame.height() - 1)};
}
void RemoteCanvas::pointer(QMouseEvent *event) {
    const bool held = event->buttons() || event->type() == QEvent::MouseButtonRelease;
    // A drag already sent to the remote keeps the edge until its release;
    // otherwise the remote button would stay pressed.
    if (m_revealEdge && event->position().y() < 8 && !(m_remoteButtons && held)) {
        Q_EMIT revealControls();
        return;
    }
    if (m_connected && !m_frame.isNull() && (held || imageRect().contains(event->position().toPoint()))) {
        m_remoteButtons = buttons(event->buttons());
        m_session->pointer(remotePosition(event->position()), m_remoteButtons);
    }
    event->accept();
}
void RemoteCanvas::mouseMoveEvent(QMouseEvent *event) { pointer(event); }
void RemoteCanvas::mousePressEvent(QMouseEvent *event) { setFocus(); pointer(event); }
void RemoteCanvas::mouseReleaseEvent(QMouseEvent *event) { pointer(event); }
void RemoteCanvas::wheelEvent(QWheelEvent *event) {
    if (!m_connected || !imageRect().contains(event->position().toPoint())) return;
    const auto position = remotePosition(event->position());
    const int held = buttons(event->buttons());
    const QPoint delta = event->angleDelta();
    for (int axis = 0; axis < 2; ++axis) {
        const int value = axis ? delta.x() : delta.y();
        const int mask = axis ? (value > 0 ? 32 : 64) : (value > 0 ? 8 : 16);
        for (int step = 0; step < qMin(10, qAbs(value) / 120); ++step) {
            m_session->pointer(position, held | mask);
            m_session->pointer(position, held);
        }
    }
    event->accept();
}
quint32 RemoteCanvas::symbol(QKeyEvent *event) const {
    if (event->nativeVirtualKey()) return event->nativeVirtualKey();
    if (event->key() >= Qt::Key_F1 && event->key() <= Qt::Key_F35)
        return XKB_KEY_F1 + event->key() - Qt::Key_F1;
    switch (event->key()) {
    case Qt::Key_Return: case Qt::Key_Enter: return XKB_KEY_Return;
    case Qt::Key_Tab: case Qt::Key_Backtab: return XKB_KEY_Tab;
    case Qt::Key_Backspace: return XKB_KEY_BackSpace;
    case Qt::Key_Escape: return XKB_KEY_Escape;
    case Qt::Key_Delete: return XKB_KEY_Delete;
    case Qt::Key_Insert: return XKB_KEY_Insert;
    case Qt::Key_Home: return XKB_KEY_Home;
    case Qt::Key_End: return XKB_KEY_End;
    case Qt::Key_PageUp: return XKB_KEY_Page_Up;
    case Qt::Key_PageDown: return XKB_KEY_Page_Down;
    case Qt::Key_Left: return XKB_KEY_Left;
    case Qt::Key_Right: return XKB_KEY_Right;
    case Qt::Key_Up: return XKB_KEY_Up;
    case Qt::Key_Down: return XKB_KEY_Down;
    case Qt::Key_Shift: return XKB_KEY_Shift_L;
    case Qt::Key_Control: return XKB_KEY_Control_L;
    case Qt::Key_Alt: return XKB_KEY_Alt_L;
    default: break;
    }
    const auto text = event->text().toUcs4();
    return text.isEmpty() ? 0 : unicodeSymbol(text.first());
}
void RemoteCanvas::keyPressEvent(QKeyEvent *event) {
    // Keep the local workspace/desktop escape keys usable; remote system
    // combinations can be sent explicitly from the local controls menu.
    if (event->key() == Qt::Key_Meta || !m_connected) { event->accept(); return; }
    const quint64 physical = (quint64(event->nativeScanCode()) << 32) | quint32(event->key());
    const auto value = m_pressed.value(physical, symbol(event));
    if (value) { m_pressed.insert(physical, value); m_session->key(value, true); }
    event->accept();
}
void RemoteCanvas::keyReleaseEvent(QKeyEvent *event) {
    if (event->isAutoRepeat()) { event->accept(); return; }
    const quint64 physical = (quint64(event->nativeScanCode()) << 32) | quint32(event->key());
    if (m_pressed.contains(physical)) m_session->key(m_pressed.take(physical), false);
    event->accept();
}
void RemoteCanvas::releaseInput() { m_pressed.clear(); m_remoteButtons = 0; m_session->releaseInput(); }
void RemoteCanvas::focusOutEvent(QFocusEvent *event) { releaseInput(); QWidget::focusOutEvent(event); }
void RemoteCanvas::inputMethodEvent(QInputMethodEvent *event) {
    if (m_connected) {
        for (const auto value : event->commitString().toUcs4()) {
            const auto code = unicodeSymbol(value);
            m_session->key(code, true);
            m_session->key(code, false);
        }
    }
    event->accept();
}
