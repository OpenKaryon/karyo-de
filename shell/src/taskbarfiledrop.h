// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <karyo/ui/desktopentry.h>
#include <QObject>
#include <QPointer>
#include <QUrl>
#include <functional>
#include <optional>
class QWidget;
class QWindow;

// A copy-only Open With destination. Hover never dispatches an application.
class TaskbarFileDrop : public QObject
{
    Q_OBJECT
public:
    using EntryAt = std::function<std::optional<DesktopEntry>(QPoint)>;
    TaskbarFileDrop(QWidget *panel, EntryAt entryAt);
    static QStringList arguments(const DesktopEntry &entry, const QList<QUrl> &urls);
Q_SIGNALS:
    void dispatchFailed(const QString &application);
    void feedbackChanged(QPoint position, bool acceptsFile);
    void feedbackCleared();
protected:
    bool eventFilter(QObject *watched, QEvent *event) override;
private:
    void clear();
    QWidget *m_panel;
    QPointer<QWindow> m_window;
    EntryAt m_entryAt;
    quint64 m_revision = 0;
    bool m_copyOffered = false;
};
