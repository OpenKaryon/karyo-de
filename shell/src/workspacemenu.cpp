// SPDX-License-Identifier: GPL-3.0-or-later
#include "workspacemenu.h"
#include <karyo/ui/menu.h>
#include <QMouseEvent>
#include <QContextMenuEvent>
#include <QGuiApplication>
#include <QWindow>

void WorkspaceMenu::showRename(QAction *action)
{
    if (!action || !action->isEnabled())
        return;
    const auto workspace = action->data().toJsonObject();
    if (workspace.value(QStringLiteral("user")).toString().isEmpty())
        return;
    auto *menu = new QMenu(this);
    menu->setAttribute(Qt::WA_DeleteOnClose);
    Karyo::Ui::styleMenu(menu);
    auto *rename = menu->addAction(tr("Rename"));
    connect(rename, &QAction::triggered, this, [this, workspace] {
        close();
        Q_EMIT renameRequested(workspace);
    });
    menu->ensurePolished();
    menu->adjustSize();
    const QPoint offset(width() + 2, actionGeometry(action).top() - menu->actionGeometry(rename).top());
    if (QGuiApplication::platformName() == QLatin1String("wayland")) {
        // A bottom layer surface has no real global origin. QMenu clamps its
        // negative synthetic Y to the screen before the Wayland popup is made.
        // Anchor in parent-surface coordinates instead, aligning the two rows
        // including their stylesheet padding. The compositor still constrains it.
        menu->setAttribute(Qt::WA_DontCreateNativeAncestors);
        menu->winId();
        auto *window = menu->windowHandle();
        window->setTransientParent(windowHandle());
        window->setProperty("_q_waylandPopupAnchorRect", QRect(offset, QSize(1, 1)));
        window->setProperty("_q_waylandPopupAnchor", QVariant::fromValue(Qt::Edges(Qt::TopEdge | Qt::LeftEdge)));
        window->setProperty("_q_waylandPopupGravity", QVariant::fromValue(Qt::Edges(Qt::BottomEdge | Qt::RightEdge)));
    }
    menu->popup(mapToGlobal(offset));
    menu->setActiveAction(rename);
}

void WorkspaceMenu::mousePressEvent(QMouseEvent *event)
{
    if (event->button() == Qt::RightButton) {
        event->accept();
        return;
    }
    QMenu::mousePressEvent(event);
}

void WorkspaceMenu::mouseReleaseEvent(QMouseEvent *event)
{
    if (event->button() == Qt::RightButton) {
        showRename(actionAt(event->position().toPoint()));
        event->accept();
        return;
    }
    QMenu::mouseReleaseEvent(event);
}

void WorkspaceMenu::contextMenuEvent(QContextMenuEvent *event)
{
    if (event->reason() == QContextMenuEvent::Keyboard)
        showRename(activeAction());
    event->accept();
}
