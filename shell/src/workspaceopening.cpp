// SPDX-License-Identifier: GPL-3.0-or-later
#include "workspaceopening.h"
#include "layersurface.h"
#include <karyo/ui/paint.h>
#include <karyo/ui/theme.h>
#include <QApplication>
#include <QDBusConnection>
#include <QDBusConnectionInterface>
#include <QDBusServiceWatcher>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QPainter>
#include <QPointer>
#include <QScreen>
#include <QTimer>

namespace Ui = Karyo::Ui;
namespace WorkspaceOpening {

Cover::Cover(const QString &label)
    : QWidget(nullptr, Qt::FramelessWindowHint | Qt::WindowDoesNotAcceptFocus)
{
    setAttribute(Qt::WA_OpaquePaintEvent);
    setWindowTitle(QStringLiteral("karyo-workspace-opening"));
    setLabel(label);
    m_clock.start();
    auto *timer = new QTimer(this);
    connect(timer, &QTimer::timeout, this, [this] {
        update(QRect(width()/2-50, height()/2-76, 100, 100));
    });
    timer->start(33);
}

void Cover::setLabel(const QString &label)
{
    const auto name = label.simplified();
    m_caption = name.isEmpty() ? QCoreApplication::translate("WorkspaceOpening", "Opening workspace…")
        : QCoreApplication::translate("WorkspaceOpening", "Opening workspace %1…").arg(name);
    update();
}

void Cover::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    const auto &t = Ui::Theme::current();
    p.setRenderHint(QPainter::Antialiasing);
    p.fillRect(rect(), t.desk);
    p.setPen(Qt::NoPen);
    const qreal s = height()/1080.0;
    p.setBrush(t.blobA);
    p.drawEllipse(QRectF(-300*s, height()-720*s, 1180*s, 1180*s));
    p.setBrush(t.blobB);
    p.drawEllipse(QRectF(250*s, height()-460*s, 420*s, 420*s));
    p.setBrush(t.blobD);
    p.drawEllipse(QRectF(width()-520*s, -220*s, 700*s, 700*s));
    p.translate(width()/2, height()/2);
    Ui::drawKaryoMark(p, QRectF(-23, -49, 46, 46));
    const QRectF ring(-35, -61, 70, 70);
    p.setPen(QPen(Ui::alpha(t.accent, 18), 3));
    p.setBrush(Qt::NoBrush);
    p.drawEllipse(ring);
    p.setPen(QPen(t.accent, 3, Qt::SolidLine, Qt::RoundCap));
    p.drawArc(ring, -int((m_clock.elapsed()%1000)*360*16/1000), 96*16);
    p.setPen(t.text);
    p.setFont(Ui::bodyFont(20, QFont::DemiBold));
    const int space = qMax(0, width()-48);
    p.drawText(QRect(-space/2, 28, space, 44), Qt::AlignCenter,
               p.fontMetrics().elidedText(m_caption, Qt::ElideMiddle, space));
}

Transition::Transition(QObject *lifetime, const QString &label)
    : QObject(lifetime)
{
    auto show = [this, label](QScreen *screen) {
        if (!LayerSurface::outputAvailable(screen))
            return;
        auto *cover = new Cover(label);
        LayerSurface::configure(cover, screen, LayerSurface::LayerOverlay,
            LayerSurface::AnchorTop | LayerSurface::AnchorBottom |
            LayerSurface::AnchorLeft | LayerSurface::AnchorRight, -1);
        cover->resize(screen->size());
        connect(this, &QObject::destroyed, cover, &QWidget::close);
        connect(this, &Transition::labelChanged, cover, &Cover::setLabel);
        QObject::connect(screen, &QObject::destroyed, cover, &QWidget::close);
        cover->setAttribute(Qt::WA_DeleteOnClose);
        cover->show();
    };
    QObject::connect(qApp, &QGuiApplication::screenAdded, this, show);
    for (auto *screen : QGuiApplication::screens())
        show(screen);
}

int run(QApplication &app)
{
    const QString ready = QString::fromLatin1(ReadyService);
    const auto bus = QDBusConnection::sessionBus();
    if (!bus.isConnected())
        return 0;
    QDBusServiceWatcher watcher(ready, bus, QDBusServiceWatcher::WatchForRegistration);
    QObject::connect(&watcher, &QDBusServiceWatcher::serviceRegistered, &app, &QCoreApplication::quit);
    if (bus.interface()->isServiceRegistered(ready).value())
        return 0;

    Transition transition(nullptr, {});
    QProcess context;
    QObject::connect(&context, &QProcess::finished, &transition, [&](int rc, QProcess::ExitStatus exit) {
        if (exit == QProcess::NormalExit && rc == 0) {
            const auto data = QJsonDocument::fromJson(context.readAllStandardOutput());
            Q_EMIT transition.labelChanged(data.object().value("label").toString());
        }
    });
    context.start(QStringLiteral("karyo-workspace-context"), QStringList{});
    QTimer::singleShot(15000, &app, &QCoreApplication::quit);
    const int result = app.exec();
    if (context.state() != QProcess::NotRunning) {
        context.kill();
        context.waitForFinished(500);
    }
    return result;
}

// A name on this workspace's session bus is just a presentation hint. The
// regular shell service is registered earlier, before output discovery.
class FirstFrame final : public QObject {
public:
    FirstFrame(QWidget *background, QWidget *bar)
        : QObject(bar), wallpaper(background), panel(bar)
    {
        background->installEventFilter(this);
        bar->installEventFilter(this);
        background->update();
        bar->update();
    }
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (event->type() == QEvent::Paint) {
            if (watched == wallpaper) backgroundPainted = true;
            if (watched == panel) panelPainted = true;
            if (backgroundPainted && panelPainted && !queued) {
                queued = true;
                QTimer::singleShot(0, this, [this] {
                    if (wallpaper && wallpaper->isVisible() && panel->isVisible()) {
                        QGuiApplication::sync();
                        QDBusConnection::sessionBus().registerService(QString::fromLatin1(ReadyService));
                    }
                    deleteLater();
                });
            }
        }
        return false;
    }
private:
    QPointer<QWidget> wallpaper, panel;
    bool backgroundPainted = false, panelPainted = false, queued = false;
};

void publishAfterPaint(QWidget *wallpaper, QWidget *panel)
{
    if (wallpaper && panel)
        new FirstFrame(wallpaper, panel);
}
}
