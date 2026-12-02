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
    return app.exec();
}
