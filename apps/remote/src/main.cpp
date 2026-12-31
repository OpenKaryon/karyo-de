// SPDX-License-Identifier: GPL-3.0-or-later
#include "remotewindow.h"
#include <karyo/ui/style.h>
#include <QApplication>
#include <QIcon>
#include <QLocale>
#include <QTranslator>

int main(int argc, char **argv) {
    QApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("karyo-remote"));
    app.setOrganizationName(QStringLiteral("Karyo"));
    app.setDesktopFileName(QStringLiteral("karyo-remote"));
    app.setWindowIcon(QIcon::fromTheme(QStringLiteral("computer")));
    Karyo::Ui::applyStyle();
    QTranslator translator;
    if (translator.load(QLocale(), QStringLiteral("karyo-remote"), QStringLiteral("_"), QStringLiteral(":/i18n")))
        app.installTranslator(&translator);
    RemoteWindow window;
    window.show();
    const auto args = app.arguments();
    if (args.value(1) == QStringLiteral("--local-display")) {
        if (args.size() != 3 || args.at(2).isEmpty()) return 2;
        RemoteOptions options;
        options.host = options.localDisplay = args.at(2);
        if (!window.connectTo(options)) return 2;
    }
    return app.exec();
}
