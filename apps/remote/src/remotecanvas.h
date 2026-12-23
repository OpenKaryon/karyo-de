// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QHash>
#include <QImage>
#include <QWidget>
class RemoteSession;

class RemoteCanvas : public QWidget {
    Q_OBJECT
public:
    explicit RemoteCanvas(RemoteSession *session, QWidget *parent = nullptr);
    void setFrame(const QImage &frame);
    void setStatus(bool connected, const QString &message);
    void releaseInput();
    void setRevealEdge(bool on) { m_revealEdge = on; }
    QRect imageRect() const;
Q_SIGNALS:
    void revealControls();
protected:
    void paintEvent(QPaintEvent *) override;
    void mouseMoveEvent(QMouseEvent *) override;
    void mousePressEvent(QMouseEvent *) override;
    void mouseReleaseEvent(QMouseEvent *) override;
    void wheelEvent(QWheelEvent *) override;
    void keyPressEvent(QKeyEvent *) override;
    void keyReleaseEvent(QKeyEvent *) override;
    void focusOutEvent(QFocusEvent *) override;
    void inputMethodEvent(QInputMethodEvent *) override;
private:
    QPoint remotePosition(const QPointF &position) const;
    void pointer(QMouseEvent *event);
    quint32 symbol(QKeyEvent *event) const;
    RemoteSession *m_session;
    QImage m_frame;
    QString m_message;
    QHash<quint64, quint32> m_pressed;
    int m_remoteButtons = 0;
    bool m_connected = false;
    bool m_revealEdge = false;
};
