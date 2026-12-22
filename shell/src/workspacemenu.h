// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QMenu>
#include <QJsonObject>
// Secondary click edits a workspace and must never activate it.
class WorkspaceMenu : public QMenu
{
    Q_OBJECT
public:
    using QMenu::QMenu;
Q_SIGNALS:
    void renameRequested(QJsonObject workspace);
protected:
    void mousePressEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void contextMenuEvent(QContextMenuEvent *event) override;
private:
    void showRename(QAction *action);
};
