// SPDX-License-Identifier: GPL-3.0-or-later
// Native-only. Use an isolated compositor with synthetic installed viewers.
#include "toplevels.h"
#include <QGuiApplication>
#include <QTimer>
#include <QPainter>
#include <QRasterWindow>
#include <QDebug>

class Fixture : public QRasterWindow
{
    void paintEvent(QPaintEvent *) override
    {
        QPainter(this).fillRect(QRect(QPoint(), size()), Qt::darkCyan);
    }
};

int main(int argc, char **argv)
{
    QGuiApplication app(argc, argv);
    if (app.platformName() != QStringLiteral("wayland"))
        return 2;
    const QString id = QStringLiteral("org.example.Viewer");
    const QString label = QStringLiteral("Viewer · Linux");
    if (app.arguments().contains(QStringLiteral("--window"))) {
        app.setDesktopFileName(id);
        Fixture window;
        window.setTitle(label);
        window.resize(320, 180);
        window.show();
        QTimer::singleShot(30000, &app, &QCoreApplication::quit);
        return app.exec();
    }

    ToplevelManager manager;
    const bool legacy = app.arguments().contains(QStringLiteral("--legacy"));
    QObject::connect(&manager, &ToplevelManager::toplevelAdded, &app, [&] {
        int local = 0, linuxCount = 0, windowsCount = 0;
        for (auto *window : manager.toplevels()) {
            if (window->appId() != id || window->title() != label)
                continue;
            switch (window->viewer()) {
            case Toplevel::Viewer::Unknown: ++local; break;
            case Toplevel::Viewer::Linux: ++linuxCount; break;
            case Toplevel::Viewer::Windows: ++windowsCount; break;
            }
        }
        qInfo() << "Unmarked" << local << "Linux" << linuxCount << "Windows" << windowsCount;
        if (legacy ? local == 3 : (local == 1 && linuxCount == 1 && windowsCount == 1))
            app.quit();
    });
    QTimer::singleShot(10000, &app, [] { QCoreApplication::exit(1); });
    return app.exec();
}
