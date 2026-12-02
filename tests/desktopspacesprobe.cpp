// SPDX-License-Identifier: GPL-3.0-or-later
#include "desktopspaces.h"
#include <QApplication>
#include <QWidget>
#include <QPalette>
#include <QImage>
#include <QProcess>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QTextStream>
#include <QTimer>

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    const bool reopen = app.arguments().contains(QStringLiteral("--reopen"));
    const QString output = app.arguments().value(1);
    DesktopSpaces spaces(nullptr, app.arguments().value(2));
    QWidget window;
    window.setWindowTitle(QStringLiteral("Native window on first desktop"));
    window.resize(320, 220);
    window.setAutoFillBackground(true);
    QPalette palette = window.palette();
    palette.setColor(QPalette::Window, QColor(20,105,191));
    window.setPalette(palette);
    int stage = 0;
    quint64 first = 0, second = 0;
    auto capture = [&](const QString &name, bool visible) {
        const QString path = output + QLatin1Char('/') + name + QStringLiteral(".png");
        if (QProcess::execute(QStringLiteral("grim"), {path}) != 0) return false;
        QImage image(path);
        if (image.isNull()) return false;
        int blue = 0;
        for (int y=0;y<image.height();++y)
            for (int x=0;x<image.width();++x)
                if (image.pixelColor(x,y).rgb() == QColor(20,105,191).rgb()) ++blue;
        return visible ? blue > 10000 : blue < 100;
    };
    QObject::connect(&spaces, &DesktopSpaces::changed, &app, [&] {
        const auto entries = spaces.entries();
        if (!spaces.available()) return;
        if (reopen) {
            if (stage) return;
            if (entries.size() != 2 || entries[1].name != QLatin1String("Native second")) { app.exit(12); return; }
            stage = 1;
            QTextStream(stdout) << "{\"status\":\"passed\",\"reopened_desktops\":2}\n";
            app.quit(); return;
        }
        if (stage == 0 && entries.size() == 1) {
            first = entries[0].token;stage=1;window.show();
            QTimer::singleShot(600, &app, [&] {
                if (!capture(QStringLiteral("first-visible"), true) || !spaces.create(QStringLiteral("Native second"))) app.exit(13);
            });
        } else if (stage == 1 && entries.size() == 2) {
            second = entries[1].token;stage=2;
            if (!spaces.activate(second)) app.exit(14);
        } else if (stage == 2 && entries.size() == 2 && entries[1].active) {
            stage=3;
            QTimer::singleShot(600, &app, [&] {
                if (!capture(QStringLiteral("second-hidden"), false) || !spaces.activate(first)) app.exit(15);
            });
        } else if (stage == 3 && !entries.isEmpty() && entries[0].active) {
            stage=4;
            QTimer::singleShot(600, &app, [&] {
                if (!capture(QStringLiteral("first-restored"), true)) { app.exit(16); return; }
                stage=5;
                if (QProcess::execute(QStringLiteral("wtype"), {QStringLiteral("-M"), QStringLiteral("logo"),
                        QStringLiteral("-k"), QStringLiteral("Tab"), QStringLiteral("-m"), QStringLiteral("logo")})) app.exit(18);
            });
        } else if (stage == 5 && entries.size() == 2 && entries[1].active) {
            stage=6;
            QTimer::singleShot(400, &app, [&] {
                if (!capture(QStringLiteral("shortcut-next-hidden"), false)) { app.exit(19); return; }
                if (QProcess::execute(QStringLiteral("wtype"), {QStringLiteral("-M"), QStringLiteral("logo"),
                        QStringLiteral("-M"), QStringLiteral("shift"), QStringLiteral("-k"), QStringLiteral("Tab"),
                        QStringLiteral("-m"), QStringLiteral("shift"), QStringLiteral("-m"), QStringLiteral("logo")})) app.exit(20);
            });
        } else if (stage == 6 && !entries.isEmpty() && entries[0].active) {
            stage=7;
            QTimer::singleShot(400, &app, [&] {
                if (!capture(QStringLiteral("shortcut-previous-restored"), true)) { app.exit(21); return; }
                QTextStream(stdout) << "{\"status\":\"passed\",\"created_desktops\":2,\"window_hidden_and_restored\":true,\"native_shortcuts\":true}\n";
                app.quit();
            });
        }
    });
    QTimer::singleShot(15000, &app, [&] { app.exit(17); });
    return app.exec();
}
