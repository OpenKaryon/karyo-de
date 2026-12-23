// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <karyo/ui/desktopentry.h>
#include <QObject>
#include <QPoint>
#include <QPointer>
#include <QUrl>
#include <functional>
#include <optional>
class QWidget;
class QWindow;
struct wl_data_offer;

// A copy-only Open With destination. Hover never dispatches an application.
class TaskbarFileDrop : public QObject
{
    Q_OBJECT
public:
    using EntryAt = std::function<std::optional<DesktopEntry>(QPoint)>;
    TaskbarFileDrop(QWidget *panel, EntryAt entryAt);
    static QStringList arguments(const DesktopEntry &entry, const QList<QUrl> &urls);
    // Call after the panel layout changes: withdraws acceptance when another
    // launcher is now under a stationary pointer. Compares identities only.
    void revalidate();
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
    // Desktop entry ID highlighted as accepting, and where it was hovered.
    std::optional<QString> m_target;
    QPoint m_position;
    quint64 m_revision = 0;
    wl_data_offer *m_copyOffer = nullptr; // Identity only, owned by Qt.
};
