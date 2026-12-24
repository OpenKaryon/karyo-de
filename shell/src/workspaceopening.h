// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QWidget>
#include <QJsonObject>
#include <QElapsedTimer>

namespace WorkspaceOpening {
inline constexpr char ReadyService[] = "org.karyo.Shell.DesktopPainted";

inline bool needed(const QJsonObject &workspace)
{
    return !workspace.value(QStringLiteral("running")).toBool(true)
        && !workspace.value(QStringLiteral("current")).toBool();
}

// A visual transition only. Input ownership and authorization stay with the session.
class Cover : public QWidget {
public:
    explicit Cover(const QString &label);
    void setLabel(const QString &label);
protected:
    void paintEvent(QPaintEvent *) override;
private:
    QString m_caption;
    QElapsedTimer m_clock;
};

class Transition final : public QObject {
    Q_OBJECT
public:
    Transition(QObject *lifetime, const QString &label);
Q_SIGNALS:
    void labelChanged(const QString &label);
};

int run(QApplication &app);
void publishAfterPaint(QWidget *wallpaper, QWidget *panel);
}
