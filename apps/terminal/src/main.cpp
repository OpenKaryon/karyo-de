// SPDX-License-Identifier: GPL-3.0-or-later
// karyo-terminal [-w DIR] [-e COMMAND [ARGS...]]
#include "terminalwindow.h"

#include <karyo/ui/style.h>

#include <QApplication>
#include <QByteArrayList>
#include <QDir>
#include <QLibraryInfo>
#include <QLocale>
#include <QTranslator>

int main(int argc, char **argv)
{
    // x-terminal-emulator conventions: -w/--workdir, -e/-x and everything after it.
    // Qt removes the options it knows (-style, --session) from argv, so the
    // command is split off before QApplication sees it.
    const char *workdir = nullptr;
    QByteArrayList command;
    for (int i = 1; i < argc; ++i) {
        const QByteArray arg(argv[i]);
        if ((arg == "-w" || arg == "--workdir") && i + 1 < argc) {
            workdir = argv[++i];
        } else if (arg == "-e" || arg == "-x" || arg == "--execute") {
            for (int j = i + 1; j < argc; ++j)
                command.append(argv[j]);
            argv[i] = nullptr;
            argc = i;
        }
    }

    QApplication app(argc, argv);
    QApplication::setApplicationName(QStringLiteral("karyo-terminal"));
    QApplication::setOrganizationName(QStringLiteral("openkaryon"));
    // Public Wayland app_id; the Karyo session uses client-side decorations.
    QApplication::setDesktopFileName(QStringLiteral("karyo-terminal"));
    Karyo::Ui::applyStyle();

    QTranslator translator;
    if (translator.load(QLocale(), QStringLiteral("karyo-terminal"), QStringLiteral("_"),
                        QStringLiteral(":/i18n")))
        QApplication::installTranslator(&translator);

    // Launchers often start in /; only an explicit -w / means the root directory.
    QString directory = QDir::currentPath();
    if (workdir)
        directory = QString::fromLocal8Bit(workdir);
    else if (directory == QLatin1String("/"))
        directory = QDir::homePath();

    QString program;
    QStringList args;
    if (command.size() == 1 && command.first().contains(' ')) {
        program = QStringLiteral("/bin/sh");
        args = {QStringLiteral("-c"), QString::fromLocal8Bit(command.first())};
    } else if (!command.isEmpty()) {
        program = QString::fromLocal8Bit(command.takeFirst());
        for (const QByteArray &arg : command)
            args.append(QString::fromLocal8Bit(arg));
    }

    TerminalWindow window;
    window.newTab(directory, program, args);
    window.show();
    return QApplication::exec();
}
