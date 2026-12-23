// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QMenu>
#include <QJsonObject>
#include <QPointer>
// Secondary click edits a workspace and must never activate it.
class WorkspaceMenu : public QMenu
{
    Q_OBJECT
public:
    using QMenu::QMenu;
    // Nearest position that keeps a popup of the given size on the screen.
    static QPoint boundedPosition(const QPoint &position, const QSize &size, const QRect &screen);
Q_SIGNALS:
    void renameRequested(QJsonObject workspace);
protected:
    void mousePressEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void contextMenuEvent(QContextMenuEvent *event) override;
    void leaveEvent(QEvent *event) override;
    bool eventFilter(QObject *watched, QEvent *event) override;
private:
    void showRename(QAction *action);
    QPointer<QMenu> m_renameMenu;
};
