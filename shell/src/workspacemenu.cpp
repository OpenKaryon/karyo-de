// SPDX-License-Identifier: GPL-3.0-or-later
#include "workspacemenu.h"
#include <karyo/ui/menu.h>
#include <QMouseEvent>
#include <QContextMenuEvent>
#include <QGuiApplication>
#include <QScreen>
#include <QWindow>

QPoint WorkspaceMenu::boundedPosition(const QPoint &position, const QSize &size, const QRect &screen)
{
    const int right = qMax(screen.left(), screen.right() - size.width() + 1);
    const int bottom = qMax(screen.top(), screen.bottom() - size.height() + 1);
    return {qBound(screen.left(), position.x(), right), qBound(screen.top(), position.y(), bottom)};
}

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
    connect(menu, &QMenu::aboutToHide, this, [this, target = QPointer<QAction>(action)] {
        if (isVisible() && target && actions().contains(target.data()) && target->isEnabled() && target->isVisible())
            setActiveAction(target);
    });
    menu->installEventFilter(this);
    m_renameMenu = menu;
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
    // QMenu picks the screen under the requested point, which may be a neighbour.
    menu->popup(boundedPosition(mapToGlobal(offset), menu->sizeHint(), screen()->geometry()));
    menu->setActiveAction(rename);
}

void WorkspaceMenu::mousePressEvent(QMouseEvent *event)
{
    // QMenu dismisses itself on presses outside its rectangle.
    if (event->button() == Qt::RightButton && rect().contains(event->position().toPoint())) {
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

void WorkspaceMenu::leaveEvent(QEvent *event)
{
    // Keep the parent row while the pointer moves into the rename popup.
    if (m_renameMenu && m_renameMenu->isVisible())
        return;
    QMenu::leaveEvent(event);
}

bool WorkspaceMenu::eventFilter(QObject *watched, QEvent *event)
{
    // The rename menu is not a QAction submenu, so QMenu would dismiss it alone.
    if (m_renameMenu && watched == m_renameMenu.data() && event->type() == QEvent::MouseButtonPress) {
        const QPoint point = static_cast<QMouseEvent *>(event)->globalPosition().toPoint();
        if (!m_renameMenu->geometry().contains(point) && !geometry().contains(point)) {
            // Wayland requires the topmost popup to be closed first.
            m_renameMenu->close();
            close();
            return true;
        }
    }
    return QMenu::eventFilter(watched, event);
}
